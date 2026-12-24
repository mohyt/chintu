"""Run the jobs: prepare their sources, render each prompt, run one agent per job, write its report, merge.

Each job is one agent run under the `routine` profile (chintu_adapters.routine), which limits it to
the folders, connectors and web access in `defaults/flow.yaml`. A job that fails is reported and never
stops the others, and the merge always runs, so there is a board every day.

Run reports are `run-HHMM.md` in the state folder, where the merge and the dashboard read them.
"""

import fcntl
import json
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from importlib import resources
from pathlib import Path

import yaml

from . import board, delivery, health as healths, profile as profiles, sources, templates, vault as okf

SLOTS = ("morning", "midday")
RESULTS = ("ok", "partial", "failed")
PUBLIC = {"FEEDS"}    # prepared sources with nothing private in them: all a job with web search may read
PARALLEL = 3


class Busy(RuntimeError):
    pass


def flow():
    return yaml.safe_load(resources.files("chintu_ataria").joinpath("defaults/flow.yaml").read_text())["jobs"]


def closing_json(text):
    """The run's closing message: the last JSON object with a `result` in the agent's reply, or None."""
    decoder = json.JSONDecoder()
    for start in reversed([m.start() for m in re.finditer(r"\{", text or "")]):
        try:
            value, _ = decoder.raw_decode(text[start:])
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("result") in RESULTS:
            return value
    return None


def clean_health(values):
    return healths.clean(values)


class Runner:
    def __init__(self, profile, v, home, run_agent=None, say=print, run_command=subprocess.run, which=shutil.which):
        profile = profiles.with_news(profile)
        self.profile, self.v, self.home = profile, v, Path(home)
        self.flow = {name: self.configured(name, step) for name, step in flow().items()}
        self._run_agent = run_agent
        self._run_command, self._which = run_command, which    # for the sign-in checks and `gh`; replaced in tests
        self._say = say
        self._print_lock = threading.Lock()

    def configured(self, name, step):
        """The bundled step with the owner's own times, limit and connectors. Folders are never configurable here."""
        job = (self.profile.get("jobs") or {}).get(name) or {}
        own = {key: job[key] for key in ("slots", "minutes", "connectors") if key in job}
        return {**step, **own}

    def say(self, text):
        with self._print_lock:
            self._say(text)

    # --- what runs ---
    def enabled(self, slot=None):
        jobs = self.profile.get("jobs") or {}
        return [name for name, step in self.flow.items()
                if (jobs.get(name) or {}).get("enabled") and (slot is None or slot in step["slots"])]

    @contextmanager
    def lock(self):
        """One flow at a time on this computer, started by hand or by the schedule."""
        self.v.data.mkdir(parents=True, exist_ok=True)
        with open(self.v.data / ".lock-flow", "w") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Busy("Ataria is already running its jobs on this computer.") from None
            yield

    # --- folders ---
    def report_dir(self, name, now):
        base = {"google": "inbox/google/runs", "interviews": "meetings"}.get(name, name)
        return okf.day_dir(self.v.data / base, now)

    def lane_dir(self, name):
        folder = self.flow[name]["folder"]
        # Google's two extract folders share a parent in both layouts.
        return self.v.path("inbox/google/personal").parent if folder == "inbox/google" else self.v.path(folder)

    def last_ok(self, name):
        try:
            return (self.v.data / ".last-ok" / name).read_text().strip()
        except OSError:
            return "never"

    def prepare(self, names, now):
        """The folders the engine prepares, and the health of the sources it read itself.

        Sign-ins are checked first: a source waiting on the owner is reported as `needs_you` and is
        not fetched, so neither the engine nor the agent spends the run on it.
        """
        ready = {"NOTES": sources.notes_folder(self.profile, self.home, self.v.home),
                 "STATEMENTS": sources.statements_folder(self.profile)}
        health = healths.prerun(self.profile, names, run=self._run_command, which=self._which)
        waiting = {(job, h["name"]) for job, entries in health.items() for h in entries}
        for job, key, load in (("news", "FEEDS", lambda: sources.fetch_feeds(self.profile, self.v, now)),
                               ("work", "GITHUB", lambda: sources.github_snapshot(self.profile, self.v, self._run_command, self._which))):
            if job in names and (job, key.lower()) not in waiting:
                try:
                    ready[key], found = load()
                except Exception as error:
                    ready.pop(key, None)
                    found = [{"name": key.lower(), "status": "failed", "note": type(error).__name__}]
                health[job] = healths.clean(health.get(job, []) + found)
        # An empty statements folder is the owner's to fill, not a source that broke: say so once, for the agent too.
        folder = ready["STATEMENTS"]
        if folder is not None and not (folder.is_dir() and any(f.is_file() and not f.name.startswith(".") for f in folder.rglob("*"))):
            for job in ("finance", "ledger"):
                if job in names:
                    health[job] = healths.clean(health.get(job, []) + [
                        {"name": "statements", "status": "skipped", "note": "the statements folder is empty"}])
        return ready, health

    def job_folders(self, name, ready):
        step = self.flow[name]
        read = [ready.get(r) if r.isupper() else self.v.path(r) for r in step.get("reads", ())]
        return [self.v.path(w) for w in step.get("writes", ())], [r for r in read if r and r.is_dir()]

    def may_search(self, name):
        """Whether a job may search the web. Raises when a web job could also see something private.

        Its pages and feeds are written by strangers, and a search sends words out, so it must hold
        nothing worth sending. Codex's sandbox can read any file on the computer, so only Claude, which
        is held to the job's folders, gets the web.
        """
        step, job = self.flow[name], self.profile["jobs"][name]
        if not step.get("web"):
            return False
        mine = self.lane_dir(name).resolve()
        others = [self.v.path(p).resolve() for p in okf.VAULT_HOMES if p != step["folder"]]
        if (step.get("connectors") or step.get("writes") or set(step.get("reads", ())) - PUBLIC
                or any(mine == other or mine.is_relative_to(other) or other.is_relative_to(mine) for other in others)):
            raise ValueError(f"the {name} job may search the web, so it needs a folder of its own and may read only public news")
        return job["agent"] == "claude" and job.get("web_search", True)

    def runtime(self, name, slot, now, ready):
        lane = self.lane_dir(name)
        previous = now.replace(day=1) - timedelta(days=1)
        missing = "(not available today)"
        google = lambda part: self.v.path(f"inbox/google/{part}") if "google" in self.enabled() else missing
        return {
            "LANE": name, "AGENT": self.profile["jobs"][name]["agent"], "RUN_TYPE": slot, "NOW": self.v.iso(now),
            "LAST_OK": self.last_ok(name), "LANE_DIR": lane, "DAY_DIR": okf.day_dir(lane, now),
            "MONTH_DIR": lane / f"{now:%Y/%m}", "LAST_MONTH_DIR": lane / f"{previous:%Y/%m}",
            "DONE_DIR": missing if self.flow[name].get("web") else self.v.path("app/done"),
            "FEEDS_DIR": ready.get("FEEDS") or missing, "GITHUB_DIR": ready.get("GITHUB") or missing,
            "NOTES_DIR": ready.get("NOTES") or missing, "STATEMENTS_DIR": ready.get("STATEMENTS") or missing,
            "GOOGLE_PERSONAL_DIR": google("personal"), "GOOGLE_FINANCE_DIR": google("finance"),
            "FINANCE_DIR": self.v.path("finance"),
            "LANE_DIRS": "\n".join(f"- `{self.v.path(w)}`" for w in self.flow[name].get("writes", ())),
        }

    def prompt(self, name, slot, now=None, ready=None):
        now = now or self.v.now()
        base = templates.defaults_dir()
        # A file of the same name in this computer's prompts folder replaces the bundled one.
        mine = Path((self.profile.get("engine") or {}).get("prompts_dir") or self.v.data / "prompts").expanduser()
        files = [mine / part if (mine / part).is_file() else base / part
                 for part in ("agents/common.md", "skills/core.md", f"jobs/{name}.md")]
        text = "\n\n".join(f.read_text(encoding="utf-8").strip() for f in files) + "\n"
        text = templates.render_text(text, self.profile, self.runtime(name, slot, now, ready or {}), base)
        own = (self.profile["jobs"][name].get("instructions") or "").strip()
        # Added after rendering: the owner's words are text, never a template.
        return text + (f"\n## {self.owner()}'s own instructions for this job\n\n{own}\n" if own else "")

    def owner(self):
        return self.profile["owner"]["name"]

    # --- one job ---
    def run_agent(self, spec):
        if self._run_agent is not None:
            return self._run_agent(spec)
        try:
            from chintu_adapters import routine
        except ImportError:
            raise RuntimeError("the chintu-adapters package is not installed") from None
        return routine.run(spec)

    def spec(self, name, slot, now, ready):
        from chintu_adapters.routine import RoutineSpec
        step, job = self.flow[name], self.profile["jobs"][name]
        lane = self.lane_dir(name)
        for folder in (lane, okf.day_dir(lane, now)):
            folder.mkdir(parents=True, exist_ok=True)
        write, read = self.job_folders(name, ready)
        for folder in write:
            folder.mkdir(parents=True, exist_ok=True)
        if not step.get("web"):       # the names of the ticks tell what the other jobs found
            done = self.v.path("app/done")
            done.mkdir(parents=True, exist_ok=True)
            read.append(done)
        return RoutineSpec(
            agent=job["agent"], prompt=self.prompt(name, slot, now, ready), cwd=lane, write=tuple(write), read=tuple(read),
            connectors=tuple(step.get("connectors", ())), web_search=self.may_search(name),
            model=job.get("model") or None, timeout_seconds=step["minutes"] * 60)

    def run_job(self, name, slot, ready=None, health=()):
        started = self.v.now()
        self.say(f"{name}: started ({self.profile['jobs'][name]['agent']})")
        error, closing, refused, signed_out = None, None, [], []
        try:
            outcome = self.run_agent(self.spec(name, slot, started, ready or {}))
            error, refused = outcome.error, list(outcome.refused)
            # Connectors the agent runtime found waiting on a sign-in, when the adapter reports them.
            signed_out = [{"name": str(n)[:60], "status": "needs_you", "action": healths.action_for(n),
                           "note": "the connector asks to be signed in again"}
                          for n in (getattr(outcome, "needs_sign_in", None) or ())[:10]]
            closing = closing_json(outcome.text)
            if error is None and closing is None:
                error = "The agent did not send its closing report"
        except (templates.TemplateError, RuntimeError, ValueError, OSError, ImportError) as problem:
            error = str(problem)[:300]
        closing = closing or {}
        result = "failed" if error else closing["result"]
        sources_health = healths.merge(healths.clean(list(health) + signed_out), healths.clean(closing.get("sources_health")))[:20]
        if result == "ok" and healths.troubled(sources_health):     # needs_you is not trouble: the lane ran
            result = "partial"
        finished = self.v.now()
        front = {"type": "Run", "title": f"{name} {slot} run", "lane": name, "run_type": slot,
                 "agent": self.profile["jobs"][name]["agent"], "started_at": self.v.iso(started), "finished_at": self.v.iso(finished),
                 "result": result, "error": error or "", "sources_health": sources_health,
                 "counts": closing.get("counts") if isinstance(closing.get("counts"), dict) else {}, "refused_tools": sorted(set(refused))}
        prefix = "run-interviews-" if name == "interviews" else "run-"
        okf.write(self.report_dir(name, started) / f"{prefix}{started:%H%M%S}.md", front, str(closing.get("notes") or "")[:2000])
        if result != "failed":
            mark = self.v.data / ".last-ok" / name
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(self.v.iso(started) + "\n")
        self.say(f"{name}: {result}" + (f" ({error})" if error else ""))
        return front

    # --- the flow ---
    def unfinished(self, names, since):
        """The jobs among `names` that have not succeeded since then, with the jobs that build on them."""
        again = set()
        for name in self.flow:                      # in order, so a job comes after those it builds on
            if name in names:
                try:
                    good = datetime.fromisoformat(self.last_ok(name)) >= since
                except (ValueError, TypeError):
                    good = False
                if not good or again & set(self.flow[name].get("after", ())):
                    again.add(name)
        return [name for name in self.flow if name in again]

    def run(self, slot=None, only=None, outbox=True):
        """Run a slot's jobs (or just `only`; an empty list only merges), then merge. Returns {job: report frontmatter}."""
        slot = slot or ("morning" if self.v.now().hour < 12 else "midday")
        names = self.enabled(slot)
        if only is not None:
            unknown = [n for n in only if n not in self.flow]
            off = [n for n in only if n in self.flow and n not in self.enabled()]
            if unknown or off:
                raise ValueError("; ".join([f"no job called {n}" for n in unknown] + [f"the {n} job is switched off in ataria.json" for n in off]))
            names = [n for n in self.flow if n in only]
        with self.lock():
            ready, health = self.prepare(names, self.v.now())
            reports, waiting = {}, list(names)
            with ThreadPoolExecutor(max_workers=(self.profile.get("engine") or {}).get("parallel_jobs", PARALLEL)) as pool:
                while waiting:
                    # Each wave holds the jobs whose predecessors (among those running today) have finished.
                    wave = [n for n in waiting if not set(self.flow[n].get("after", ())) & set(waiting)]
                    futures = {n: pool.submit(self.run_job, n, slot, ready, health.get(n, ())) for n in wave}
                    reports.update({n: f.result() for n, f in futures.items()})
                    waiting = [n for n in waiting if n not in wave]
            merger = board.Merge(self.profile, self.v)
            out, front = merger.run(None, slot, outbox=outbox)
            if outbox and slot == "morning":
                merger.month_review()
            self.say(f"merge: {self.v.logical(out)} · {front['summary']}")
        if outbox:
            try:
                delivery.Delivery(self.profile, self.v, self.say).send()
            except Exception as error:     # the board is written; a message must never undo a run
                self.say(f"delivery: {type(error).__name__}: {error}")
        return reports

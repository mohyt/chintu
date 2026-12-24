"""Feeds, the job runner and the schedule, with a fake agent and a fictional owner."""

import json
import sqlite3
import tempfile
import threading
import time
import types
import unittest
from contextlib import closing as closing_db
from datetime import datetime, timedelta
from pathlib import Path

from chintu_ataria import profile as profiles, runner, scheduler, sources, vault as okf

ROOT = Path(__file__).resolve().parents[1]
SAM = json.loads((ROOT / "examples/profile.sam.json").read_text())
RSS = """<?xml version="1.0"?><rss><channel>
<item><title>New &lt;b&gt;chip&lt;/b&gt;</title><link>https://example.com/a</link><pubDate>{at}</pubDate><description>&lt;p&gt;Fast&lt;/p&gt;</description></item>
<item><title>Bad link</title><link>javascript:alert(1)</link></item>
<item><title>Old</title><link>https://example.com/o</link><pubDate>Mon, 02 Nov 2020 10:00:00 GMT</pubDate></item>
</channel></rss>"""


def closing(result="ok", **extra):
    return "All done.\n```json\n" + json.dumps({"result": result, "sources_health": [], "counts": {"new": 1}, "notes": "fine", **extra}) + "\n```"


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        (self.home / "vault").mkdir()
        self.profile = json.loads(json.dumps(SAM))
        self.profile["vault"] = str(self.home / "vault")
        self.profile["personal"]["sources"]["feeds"]["enabled"] = False
        self.profile["work"]["sources"]["github"]["enabled"] = False
        self.path = self.home / "ataria.json"
        self.save()
        self.ran = []

    def save(self):
        profiles.save(self.profile, self.path)
        self.v = okf.Vault(self.profile, self.path)

    def runner(self, text=None, error=None):
        def agent(spec):
            self.ran.append(spec)
            return types.SimpleNamespace(text=text or closing(), error=error, refused=[])
        return runner.Runner(self.profile, self.v, self.home, run_agent=agent, say=lambda text: None)


class SourceTests(Case):
    def test_feeds(self):
        now = self.v.now()
        self.profile["personal"]["sources"]["feeds"] = {"enabled": True, "packs": ["ai"], "urls": ["https://example.com/own.xml", "http://example.com/no"]}
        data = RSS.format(at=now.strftime("%a, %d %b %Y %H:%M:%S %z")).encode()

        def fetch(url):
            if "openai" in url:
                raise OSError("down")
            return data
        folder, health = sources.fetch_feeds(self.profile, self.v, now, fetch)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["ai.md", "own.md"])
        text = (folder / "own.md").read_text()
        self.assertIn("**New chip**", text)
        self.assertIn("Fast", text)
        for absent in ("javascript", "Old", "<p>"):
            self.assertNotIn(absent, text)
        self.assertEqual((health[0]["status"], "OpenAI" in health[0]["note"]), ("partial", True))
        with self.assertRaises(ValueError):
            sources.parse_feed(b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', self.v)

    def test_bundled_packs_match_setup(self):
        import yaml
        from chintu_ataria import setup
        packs = yaml.safe_load((ROOT / "src/chintu_ataria/defaults/feeds.yaml").read_text())
        self.assertEqual(set(packs), set(setup.FEED_PACKS))
        self.assertEqual(set(runner.flow()), {job[0] for job in setup.JOBS})

    def test_notes_folder_follows_the_phone(self):
        find = lambda: sources.notes_folder(self.profile, self.home, self.v.home)
        (self.home / "data").mkdir()
        (self.home / "gateway.local.json").write_text(json.dumps({"database": "data/c.sqlite3", "notes_dir": "notes"}))
        self.assertEqual(find(), self.home / "notes")
        db = sqlite3.connect(self.home / "data/c.sqlite3")
        db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
        db.execute("INSERT INTO settings VALUES ('notes_folder', ?)", (str(self.home / "chosen"),))
        db.commit()
        db.close()
        self.assertEqual(find(), self.home / "chosen")
        self.profile["personal"]["sources"]["chintu_notes"]["folder"] = str(self.home / "mine")
        self.assertEqual(find(), self.home / "mine")

    def test_github_snapshot(self):
        self.profile["work"]["sources"]["github"]["enabled"] = True
        rows = [{"repository": {"nameWithOwner": "example-systems/app"}, "number": 7, "title": "Fix it", "url": "https://example.com/7",
                 "updatedAt": "2026-11-22T00:00:00Z", "author": {"login": "priya"}, "isDraft": False}]
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(rows))
        folder, health = sources.github_snapshot(self.profile, self.v, run, lambda name: "/bin/gh")
        self.assertIn("example-systems/app#7 Fix it by priya", (folder / "snapshot.md").read_text())
        self.assertEqual((health[0]["status"], calls[0][calls[0].index("--owner") + 1]), ("ok", "example-systems"))


class RunnerTests(Case):
    def test_a_morning(self):
        reports = self.runner().run("morning")
        self.assertEqual(set(reports), {"google", "work", "meetings", "notes", "personal", "news", "finance", "ledger", "review"})
        order = [spec.prompt.split("Lane `")[1].split("`")[0] for spec in self.ran]
        for first, then in (("google", "personal"), ("google", "finance"), ("finance", "ledger"), ("ledger", "review")):
            self.assertLess(order.index(first), order.index(then))
        specs = dict(zip(order, self.ran))
        # Only the news job reaches the web, and it sees nothing but its own folder and the feeds.
        self.assertEqual([name for name, spec in specs.items() if spec.web_search], ["news"])
        self.assertEqual([p for p in specs["news"].readable() if "feeds" not in p.parts], [self.v.path("news")])
        self.assertNotIn("Robin", specs["news"].prompt)
        self.assertNotIn(str(self.v.path("app")), specs["news"].prompt)
        self.assertFalse(specs["personal"].connectors)
        self.assertEqual(specs["google"].connectors, ("gmail", "google_calendar"))
        # The work job never sees finance or family folders.
        private = [str(self.v.path(p)) for p in ("finance", "personal", "ledger")]
        self.assertFalse([p for p in specs["work"].readable() if str(p).startswith(tuple(private))])
        for spec in self.ran:
            self.assertNotIn("{{", spec.prompt)
        board = okf.read(okf.day_dir(self.v.path("app"), self.v.now()) / "today.md")[0]
        self.assertEqual((board["lanes"]["work"]["result"], board["lanes"]["interviews"]["result"]), ("ok", "off"))
        self.assertNotIn("Needs a look", board["summary"])
        self.assertNotEqual(self.runner().last_ok("work"), "never")

    def test_the_web_stays_away_from_private_folders(self):
        self.profile["jobs"]["news"]["agent"] = "codex"        # its sandbox can read every file
        self.assertFalse(self.runner().may_search("news"))
        self.profile["jobs"]["news"]["agent"] = "claude"
        self.assertTrue(self.runner().may_search("news"))
        for step in ({"reads": ["FEEDS", "inbox/google/personal"]}, {"connectors": ["gmail"]}, {"writes": ["personal"]}):
            run = self.runner()
            run.flow["news"] = {**run.flow["news"], **step}
            with self.assertRaisesRegex(ValueError, "only public news"):
                run.may_search("news")
        self.profile["engine"] = {"folders": {"news": "70-Home/Ataria/personal/news"}}
        self.save()
        self.assertEqual(self.runner().run("midday", ["news"])["news"]["result"], "failed")
        self.assertEqual(self.ran, [])

    def test_a_profile_from_before_the_news_job_keeps_its_digest(self):
        del self.profile["jobs"]["news"]
        self.save()
        self.assertEqual(profiles.load(self.path)["jobs"]["news"], {"enabled": True, "agent": "codex", "model": "gpt-6.1-sol"})
        self.assertIn("news", self.runner().enabled("morning"))
        self.profile["jobs"]["personal"]["enabled"] = False
        self.assertNotIn("news", self.runner().enabled("morning"))

    def test_failures_are_reported_and_the_board_is_still_built(self):
        reports = self.runner(text="I forgot the report").run("midday", ["work"])
        self.assertEqual((reports["work"]["result"], self.runner().last_ok("work")), ("failed", "never"))
        board = okf.read(okf.day_dir(self.v.path("app"), self.v.now()) / "today.md")[0]
        self.assertEqual(board["lanes"]["work"]["result"], "failed")
        health = [{"name": "teams", "status": "failed", "note": "x"}]
        self.assertEqual(self.runner(text=closing(sources_health=health)).run("midday", ["work"])["work"]["result"], "partial")
        self.profile["jobs"]["google"]["enabled"] = False
        self.assertIn("mail and calendar: `(not available today)`", self.runner().prompt("personal", "morning"))
        with self.assertRaisesRegex(ValueError, "switched off"):
            self.runner().run("morning", ["interviews"])
        with self.assertRaisesRegex(ValueError, "no job called"):
            self.runner().run("morning", ["nope"])

    def test_an_empty_statements_folder_is_not_trouble(self):
        folder = self.home / "statements"
        folder.mkdir()
        self.profile["personal"]["finance"].update(enabled=True, statements_folder=str(folder))
        self.save()
        said = closing(sources_health=[{"name": "statements", "status": "partial", "note": "Unavailable: folder is empty"}])
        report = self.runner(said).run("morning", only=["finance"])["finance"]
        self.assertEqual((report["result"], report["sources_health"][0]["status"]), ("ok", "skipped"))
        (folder / "november.pdf").write_bytes(b"x")
        self.assertEqual(self.runner(said).run("morning", only=["finance"])["finance"]["result"], "partial")

    def test_jobs_asked_for_by_the_gateway(self):
        from chintu_ataria import server
        gate, started = threading.Event(), []

        def jobs(names):
            started.append(names)
            gate.wait(5)
            if names == ["nope"]:
                raise ValueError("no job called nope")
            if names == ["busy"]:
                raise runner.Busy("x")
            return {"google": {"result": "ok", "sources_health": [{"name": "c", "status": "needs_you", "action": "sign in to mail"}]}}
        runs = server.Runs(jobs)

        def ended(run_id):
            for _ in range(500):
                found = runs.ask(run_id, [], False)
                if found["state"] != "running":
                    return found
                time.sleep(.01)
        self.assertEqual(runs.ask("a", ["google"], False)["state"], "unknown")
        self.assertEqual(runs.ask("a", ["google"], True)["state"], "running")
        self.assertEqual(runs.ask("a", ["google"], True)["state"], "running")     # the same id never starts twice
        self.assertEqual(runs.ask("b", ["news"], True)["state"], "busy")
        gate.set()
        self.assertEqual(ended("a"), {"state": "ok", "summary": "google: ok (needs you: sign in to mail)"})
        self.assertEqual(started, [["google"]])
        runs.ask("c", ["nope"], True)
        self.assertEqual(ended("c"), {"state": "failed", "summary": "no job called nope"})
        runs.ask("d", ["busy"], True)
        self.assertEqual(ended("d")["state"], "busy")
        self.assertEqual(runs.ask("d", ["busy"], False)["state"], "unknown")      # may be started again

    def test_one_run_at_a_time(self):
        first = self.runner()
        with first.lock(), self.assertRaises(runner.Busy):
            self.runner().run("morning", ["work"])

    def test_closing_json(self):
        self.assertEqual(runner.closing_json('{"a": 1} then {"result": "partial", "counts": {"new": 2}}')["result"], "partial")
        self.assertIsNone(runner.closing_json('{"result": "great"}'))


class ConfigTests(Case):
    def test_each_machine_configures_its_jobs(self):
        self.profile["jobs"]["work"].update(slots=["midday"], minutes=5, connectors=["gsuite"], instructions="Ask {{ nobody }} first.")
        self.profile["engine"] = {"folders": {"work": "Job/Inbox"}, "prompts_dir": str(self.home / "mine")}
        self.save()
        mine = self.home / "mine/jobs/notes.md"
        mine.parent.mkdir(parents=True)
        mine.write_text("My own notes prompt for {{ owner.name }}")
        job = self.runner()
        self.assertNotIn("work", job.enabled("morning"))
        job.run("midday", ["work", "notes"])
        work, notes = sorted(self.ran, key=lambda s: "My own notes" in s.prompt)
        self.assertEqual((work.connectors, work.timeout_seconds), (("gsuite",), 300))
        self.assertEqual(work.cwd, self.home / "vault/Job/Inbox")
        self.assertIn("Ask {{ nobody }} first.", work.prompt)
        self.assertIn("My own notes prompt for Sam", notes.prompt)
        for bad in ("/etc", "../x", "a/../../b"):
            with self.assertRaises(profiles.ProfileError):
                profiles.validate({**self.profile, "engine": {"folders": {"work": bad}}})

    def test_own_feed_packs(self):
        feeds = self.profile["personal"]["sources"]["feeds"]
        local = {"name": "Local", "url": "https://example.com/l"}
        feeds.update(enabled=True, packs=["ai", "regional"],
                     custom_packs={"regional": [local], "ai": [{"name": "X", "url": "file:///etc/passwd"}]})
        self.assertEqual(sources.feed_packs(self.profile), {"regional": [local]})


class ScheduleTests(Case):
    def scheduler(self, hour, minute=0, day=20):
        self.calls = getattr(self, "calls", [])
        fake = types.SimpleNamespace(run=lambda slot: self.calls.append(slot) or {"work": {"result": "ok"}}, enabled=lambda slot: ["work"])
        return scheduler.Scheduler(self.path, say=lambda text: None, make_runner=lambda value, v: fake,
                                   clock=lambda: datetime(2026, 11, day, hour, minute, tzinfo=self.v.tz))

    def test_each_slot_runs_once(self):
        self.assertIsNone(self.scheduler(6, 59).tick())
        self.assertEqual(self.scheduler(7, 1).tick(), "morning")
        self.assertIsNone(self.scheduler(7, 2).tick())
        self.assertEqual(self.scheduler(13, 31).tick(), "midday")
        self.assertEqual(self.scheduler(7, 1, day=21).tick(), "morning")
        self.assertIn("2026-11-20 morning: ok", "\n".join(self.scheduler(8).status()))

    def test_catch_up(self):
        self.assertEqual(self.scheduler(10).tick(), "morning")          # woke at 10:00
        self.assertIsNone(self.scheduler(23, day=21).tick())            # too late for midday
        self.profile["schedule"]["catch_up"] = False
        self.save()
        self.assertIsNone(self.scheduler(10, day=22).tick())

    def test_off_unless_enabled(self):
        del self.profile["schedule"]["enabled"]
        self.save()
        self.assertIsNone(self.scheduler(7, 1).tick())

    def flaky(self, hour, minute, results, day=20):
        """A scheduler over a real runner whose jobs succeed or fail by name."""
        real = self.runner()
        self.calls = getattr(self, "calls", [])

        def run(slot, only=None):
            names = real.enabled(slot) if only is None else only
            self.calls.append((slot, names))
            at = datetime(2026, 11, day, hour, minute, tzinfo=self.v.tz)
            for name in names:
                if results.get(name, "ok") == "ok":
                    mark = self.v.data / ".last-ok" / name
                    mark.parent.mkdir(parents=True, exist_ok=True)
                    mark.write_text(self.v.iso(at))
            return {name: {"result": results.get(name, "ok")} for name in names}
        fake = types.SimpleNamespace(run=run, enabled=real.enabled, unfinished=real.unfinished)
        s = scheduler.Scheduler(self.path, say=lambda text: None, make_runner=lambda value, v: fake,
                                clock=lambda: datetime(2026, 11, day, hour, minute, tzinfo=self.v.tz))
        return s

    def finish(self, at):
        with closing_db(scheduler.Scheduler(self.path)._open(self.v)) as db, db:
            db.execute("UPDATE slots SET finished_at=? WHERE finished_at IS NOT NULL", (at,))

    def test_only_the_jobs_that_failed_run_again(self):
        self.assertEqual(self.flaky(7, 0, {"google": "failed"}).tick(), "morning")
        self.finish("2026-11-20T07:05:00+08:00")
        self.assertIsNone(self.flaky(7, 20, {}).tick())                     # not yet
        self.assertEqual(self.flaky(7, 26, {"google": "failed"}).tick(), "morning")
        again = self.calls[1][1]
        self.assertIn("google", again)
        self.assertIn("personal", again)                                    # builds on google
        self.assertNotIn("work", again)
        self.finish("2026-11-20T07:30:00+08:00")
        self.assertIsNone(self.flaky(8, 0, {}).tick())                      # waits longer before the third
        self.assertEqual(self.flaky(8, 11, {"google": "failed"}).tick(), "morning")
        self.finish("2026-11-20T08:15:00+08:00")
        self.assertIsNone(self.flaky(11, 0, {}).tick())                     # three tries are enough
        self.assertIn("3 tries", "\n".join(self.flaky(11, 0, {}).status()))

    def test_a_missed_morning_runs_with_midday(self):
        self.assertEqual(self.flaky(14, 0, {}).tick(), "midday")
        self.assertIn("finance", self.calls[0][1])                          # a morning-only job
        self.assertIsNone(self.flaky(14, 30, {}).tick())
        self.assertIn("morning: ran with midday", "\n".join(self.flaky(15, 0, {}).status()))

    def test_an_interrupted_run_is_tried_again_later(self):
        s = self.flaky(7, 5, {})
        with closing_db(s._open(self.v)) as db, db:
            db.execute("INSERT INTO slots(day, slot, started_at, result) VALUES ('2026-11-20','morning','2026-11-20T07:00:00+08:00','running')")
        s.recover(self.v)
        self.assertIsNone(s.tick())
        self.assertIn("interrupted", "\n".join(s.status()))
        self.assertEqual(self.flaky(7, 21, {}).tick(), "morning")

    def test_a_database_of_an_earlier_release_still_opens(self):
        self.v.data.mkdir(parents=True, exist_ok=True)
        with closing_db(sqlite3.connect(self.v.data / "engine.sqlite3")) as db, db:
            db.execute("CREATE TABLE slots(day TEXT, slot TEXT, started_at TEXT NOT NULL, finished_at TEXT, result TEXT NOT NULL, PRIMARY KEY(day, slot))")
        self.assertEqual(self.scheduler(7, 1).tick(), "morning")


if __name__ == "__main__":
    unittest.main()

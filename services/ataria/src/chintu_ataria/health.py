"""Source health in run reports, and the sign-ins a job needs, checked before it runs.

A source in a run report is `{name, status, note}`, and a source that waits on the owner also has
an `action`: `{"name": "github", "status": "needs_you", "action": "sign in to GitHub CLI", "note": ...}`.
`needs_you` means a sign-in or an authorisation is missing or has expired. It is not a failure: the
lane still counts as having run, and the board lists the action under "Needs you" instead of
"Needs a look".

Pre-run checks are cheap, local and bounded. Each source kind may register one in `CHECKS`; a check
returns a `needs_you` entry, or None when the sign-in looks fine or cannot be judged (a timeout or a
network error is never reported as the owner's job).
"""

import json
import re
import os
import socket
import shutil
import subprocess
from importlib import resources

from jsonschema import Draft202012Validator

STATUSES = ("ok", "partial", "failed", "skipped", "needs_you")
TROUBLE = ("failed", "partial")          # what turns an ok run into a partial one
CHECK_SECONDS = 10

# Words that say a source wants a sign-in, not that it broke. Kept narrow on purpose: a plain
# "403" or "permission denied" may be a real refusal, so it stays a failure.
_SIGN_IN = re.compile(
    r"\b(not (signed|logged) in|sign(ed)?[- ]?in (is )?(required|needed|again|expired)|needs? (a )?sign[- ]?in"
    r"|log[- ]?in (is )?(required|needed|again|expired)|re-?auth\w*|re-?log[- ]?in|re-?sign[- ]?in"
    r"|unauthori[sz]ed|unauthenticated|not authenticated|authenticat\w* (failed|required|needed|expired)"
    r"|auth (failed|required|needed|expired)|needs? (an? )?(authori[sz]ation|auth\b|consent)"
    r"|authori[sz]ation (is )?(required|needed|missing|expired|revoked)|(token|session|credentials?|login|sign[- ]?in)"
    r" (has |have |is |are )?(expired|revoked|missing|invalid)|(expired|invalid|missing) (token|session|credentials?)"
    r"|(lacks?|missing|insufficient) (the )?(required |necessary |needed )?(\w+ )?(permissions?|scopes?)"
    r"|needs-auth|oauth (sign[- ]?in|consent|authori[sz]ation) (is )?(required|needed|expired|revoked))\b", re.I)
_NETWORK = re.compile(r"\b(time[d]? ?out|timeout|network|could not resolve|connection (refused|reset)|unreachable|offline)\b", re.I)

# How a source is named in an action. Anything else is named as the job reported it.
LABELS = {
    "github": "GitHub CLI", "gh": "GitHub CLI", "outlook": "the work mail connector", "microsoft365": "the work mail connector",
    "teams": "the Teams connector", "jira": "the Jira connector", "atlassian": "the Atlassian connector",
    "gmail": "the mail connector", "google_calendar": "the calendar connector", "calendar": "the calendar connector",
    "transcripts": "the meeting-notes connector",
}


def action_for(name):
    label = LABELS.get(str(name).lower())
    return f"sign in to {label or str(name)}"[:120]


def is_sign_in(text):
    """Whether a source's note says it needs a sign-in rather than that it broke."""
    text = str(text or "")
    return bool(_SIGN_IN.search(text)) and not _NETWORK.search(text)


def entry(value):
    """One cleaned health entry, or None. A failed or partial source whose note says a sign-in is
    missing becomes `needs_you`, so older prompts and agents that ignore the rule still read right."""
    if not isinstance(value, dict) or not value.get("name"):
        return None
    name = str(value["name"])[:60]
    status = value.get("status") if value.get("status") in STATUSES else "partial"
    note = str(value.get("note") or "")[:300]
    action = str(value.get("action") or "").strip()[:120]
    if status in TROUBLE and is_sign_in(f"{note} {action}"):
        status = "needs_you"
    out = {"name": name, "status": status, "note": note}
    if status == "needs_you":
        out["action"] = action or action_for(name)
    return out


def clean(values):
    out = [e for e in (entry(v) for v in (values if isinstance(values, list) else [])) if e]
    return out[:20]


def merge(first, then):
    """The engine's own entries win over what the agent reported for the same source."""
    known = {h["name"] for h in first}
    return list(first) + [h for h in then if h["name"] not in known]


def troubled(health):
    return any(h.get("status") in TROUBLE for h in health)


def actions(lanes):
    """[{lane, name, action}] for every source waiting on the owner, one per distinct action."""
    out, seen = [], set()
    for lane, report in (lanes or {}).items():
        for h in clean((report or {}).get("sources_health")):
            if h["status"] == "needs_you" and h["action"].lower() not in seen:
                seen.add(h["action"].lower())
                out.append({"lane": lane, "name": h["name"], "action": h["action"]})
    return out


# --- the run report's schema ---

_VALIDATOR = None


def report_schema():
    return json.loads(resources.files("chintu_ataria").joinpath("schema/run-report.schema.json").read_text())


def report_errors(front):
    """Problems with a run report's frontmatter, as text; empty when it is valid."""
    global _VALIDATOR
    if _VALIDATOR is None:
        _VALIDATOR = Draft202012Validator(report_schema())
    return [f"{'.'.join(str(p) for p in e.absolute_path) or '(top level)'}: {e.message}"
            for e in sorted(_VALIDATOR.iter_errors(front), key=lambda e: list(e.absolute_path))]


# --- checks before a run ---

def _source(profile, area, name):
    return ((profile.get(area) or {}).get("sources") or {}).get(name) or {}


def _resolves(host):
    """True when the host's name resolves: a quick way to tell "offline" from "signed out"."""
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def check_github(run=subprocess.run, which=shutil.which, env=None, resolves=None):
    """`gh auth status` for the one host the GitHub search uses (`GH_HOST`, else github.com), bounded by a timeout.

    Only that host is checked, so a stale token for another host or account does not stop the run. gh reports a
    failed name lookup as an invalid token, so when the host does not resolve the check cannot tell and stays silent.
    """
    gh = which("gh")
    if not gh:
        return None                     # not installed: the snapshot reports it as skipped
    host = (os.environ if env is None else env).get("GH_HOST") or "github.com"
    try:
        done = run([gh, "auth", "status", "--hostname", host], capture_output=True, text=True, timeout=CHECK_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode == 0:
        return None
    said = f"{done.stdout or ''} {done.stderr or ''}"
    if _NETWORK.search(said) or not (resolves or _resolves)(host):
        return None                     # could not tell; let the run try
    return {"name": "github", "status": "needs_you", "action": action_for("github"),
            "note": "gh is not signed in or its token has expired; run `gh auth login`"}


# source kind -> (profile area, source key, the jobs that read it, the check)
CHECKS = {
    "github": ("work", "github", ("work",), check_github),
}


def prerun(profile, names, run=subprocess.run, which=shutil.which):
    """{job: [needs_you entries]} for the sources of the jobs in `names` whose sign-in is missing."""
    out = {}
    for kind, (area, key, jobs, check) in CHECKS.items():
        if not set(jobs) & set(names) or not _source(profile, area, key).get("enabled"):
            continue
        try:
            found = check(run=run, which=which)
        except Exception:               # a check must never stop a run
            found = None
        if found:
            for job in jobs:
                if job in names:
                    out.setdefault(job, []).append(dict(found))
    return out

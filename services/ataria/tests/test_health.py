"""Sources that wait on a sign-in: the `needs_you` status, the checks before a run, and the board."""

import json
import os
import subprocess
import types
import unittest
from unittest import mock

from chintu_ataria import board, health, leaks, runner, vault as okf

from test_runner import Case, closing

GH = lambda name: "/bin/gh" if name == "gh" else None


def gh_says(returncode, stderr="", calls=None, raises=None):
    def run(argv, **kwargs):
        if calls is not None:
            calls.append((argv, kwargs))
        if raises:
            raise raises
        return types.SimpleNamespace(returncode=returncode, stdout="", stderr=stderr)
    return run


class ReportSchemaTests(unittest.TestCase):
    def report(self, *sources):
        return {"type": "Run", "lane": "work", "run_type": "morning", "result": "ok", "sources_health": list(sources)}

    def test_needs_you_needs_an_action(self):
        self.assertEqual(health.report_errors(self.report({"name": "github", "status": "needs_you", "action": "sign in to GitHub CLI", "note": ""})), [])
        self.assertTrue(health.report_errors(self.report({"name": "github", "status": "needs_you"})))
        self.assertTrue(health.report_errors(self.report({"name": "github", "status": "failed", "action": "sign in"})))
        self.assertTrue(health.report_errors(self.report({"name": "github", "status": "broken"})))

    def test_old_reports_stay_valid(self):
        old = self.report({"name": "outlook", "status": "ok", "note": "OK"}, {"name": "jira", "status": "skipped", "note": ""})
        self.assertEqual(health.report_errors(old), [])


class ClassifyTests(unittest.TestCase):
    def test_sign_in_words(self):
        for note in ("Unavailable: connector needs authorisation", "gh auth failed", "The token has expired",
                     "401 Unauthorized", "Not signed in to Teams", "MCP server status needs-auth", "Please re-authenticate",
                     "Unavailable: connection lacks required Calendar permissions.", "calendar discovery unavailable due to missing scope"):
            self.assertTrue(health.is_sign_in(note), note)
        for note in ("OK", "Unavailable: timed out", "403 permission denied on the channel", "Unavailable: the GitHub search did not answer",
                     "Unavailable: is `gh auth status` fine?", "authentication failed: network unreachable", ""):
            self.assertFalse(health.is_sign_in(note), note)

    def test_clean(self):
        cleaned = health.clean([
            {"name": "outlook", "status": "failed", "note": "Connector needs authorization"},
            {"name": "jira", "status": "needs_you", "action": "sign in to the Jira connector again"},
            {"name": "transcripts", "status": "needs_you"},
            {"name": "teams", "status": "failed", "note": "Timeout"},
            {"name": "x", "status": "weird", "action": "ignored"},
            {"status": "ok"}, "nonsense"])
        self.assertEqual([(h["name"], h["status"], h.get("action")) for h in cleaned], [
            ("outlook", "needs_you", "sign in to the work mail connector"),
            ("jira", "needs_you", "sign in to the Jira connector again"),
            ("transcripts", "needs_you", "sign in to the meeting-notes connector"),
            ("teams", "failed", None), ("x", "partial", None)])
        self.assertFalse(health.troubled(cleaned[:3]))
        self.assertTrue(health.troubled(cleaned))
        self.assertEqual(runner.clean_health(cleaned), cleaned)


class PrerunTests(Case):
    def setUp(self):
        super().setUp()
        self.profile["work"]["sources"]["github"]["enabled"] = True
        resolves = health._resolves
        health._resolves = lambda host: True              # no real name lookups in tests
        self.addCleanup(setattr, health, "_resolves", resolves)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("GH_HOST", None)

    def test_github_check(self):
        calls = []
        found = health.prerun(self.profile, ["work", "news"], run=gh_says(1, "You are not logged into any GitHub hosts.", calls), which=GH)
        self.assertEqual(found, {"work": [{"name": "github", "status": "needs_you", "action": "sign in to GitHub CLI",
                                           "note": "gh is not signed in or its token has expired; run `gh auth login`"}]})
        argv, kwargs = calls[0]
        self.assertEqual((argv, kwargs["timeout"]), (["/bin/gh", "auth", "status", "--hostname", "github.com"], health.CHECK_SECONDS))

    def test_nothing_to_report(self):
        cases = [
            (gh_says(0), GH, ["work"]),                                            # signed in
            (gh_says(1, "error connecting to api: network is unreachable"), GH, ["work"]),   # cannot tell
            (gh_says(0, raises=subprocess.TimeoutExpired("gh", 10)), GH, ["work"]),
            (gh_says(0, raises=OSError("gone")), GH, ["work"]),
            (gh_says(1), lambda name: None, ["work"]),                             # not installed: the snapshot says skipped
            (gh_says(1), GH, ["news"]),                                            # no job that reads GitHub
        ]
        for run, which, names in cases:
            self.assertEqual(health.prerun(self.profile, names, run=run, which=which), {})
        self.profile["work"]["sources"]["github"]["enabled"] = False
        self.assertEqual(health.prerun(self.profile, ["work"], run=gh_says(1), which=GH), {})

    def test_only_the_search_host_and_never_when_offline(self):
        calls = []
        found = health.check_github(run=gh_says(1, "The token in keyring is invalid", calls), which=GH,
                                    env={"GH_HOST": "git.example.com"}, resolves=lambda host: True)
        self.assertEqual(found["status"], "needs_you")
        self.assertEqual(calls[0][0], ["/bin/gh", "auth", "status", "--hostname", "git.example.com"])
        # gh calls a failed name lookup an invalid token: offline is not a sign-in to ask for.
        self.assertIsNone(health.check_github(run=gh_says(1, "The token in keyring is invalid"), which=GH, env={},
                                              resolves=lambda host: False))

    def test_a_broken_check_never_stops_the_run(self):
        def boom(**kwargs):
            raise RuntimeError("bug")
        kind = health.CHECKS["github"]
        health.CHECKS["github"] = (*kind[:3], boom)
        self.addCleanup(health.CHECKS.__setitem__, "github", kind)
        self.assertEqual(health.prerun(self.profile, ["work"]), {})

    def run_work(self, gh, text=None):
        calls = []

        def agent(spec):
            self.ran.append(spec)
            return types.SimpleNamespace(text=text or closing(), error=None, refused=[])

        def command(argv, **kwargs):
            calls.append(argv)
            return gh(argv, **kwargs)
        run = runner.Runner(self.profile, self.v, self.home, run_agent=agent, say=lambda t: None, run_command=command, which=GH)
        return run.run("midday", ["work"])["work"], calls

    def test_signed_out_github_is_not_fetched_and_the_lane_is_ok(self):
        front, calls = self.run_work(gh_says(1, "not logged in"),
                                     closing(sources_health=[{"name": "github", "status": "failed", "note": "no snapshot"},
                                                             {"name": "outlook", "status": "ok", "note": "OK"}]))
        self.assertEqual(calls, [["/bin/gh", "auth", "status", "--hostname", "github.com"]])           # no `gh search`
        self.assertEqual(front["result"], "ok")
        self.assertEqual([(h["name"], h["status"]) for h in front["sources_health"]], [("github", "needs_you"), ("outlook", "ok")])
        self.assertIn("(not available today)", self.ran[0].prompt)
        self.assertEqual(health.report_errors(front), [])
        today = okf.read(okf.day_dir(self.v.path("app"), self.v.now()) / "today.md")
        lanes = today[0]["lanes"]
        self.assertEqual(today[0]["needs_you"], [{"lane": "work", "name": "github", "action": "sign in to GitHub CLI"}])
        self.assertNotIn("work", " ".join(board.needs_look(lanes)))
        self.assertIn("Needs you: sign in to GitHub CLI.", today[0]["summary"])
        self.assertNotIn("work", today[0]["summary"].split("Needs you")[0])
        self.assertIn("## Needs you\n\n- sign in to GitHub CLI (work/github)", today[1])

    def test_signed_in_github_is_fetched(self):
        def gh(argv, **kwargs):
            out = "[]" if argv[1] == "search" else ""
            return types.SimpleNamespace(returncode=0, stdout=out, stderr="")
        front, calls = self.run_work(gh)
        self.assertEqual([c[1] for c in calls], ["auth", "search", "search"])
        self.assertEqual((front["result"], front["sources_health"][0]["status"]), ("ok", "ok"))

    def test_the_agent_reports_a_connector_sign_in(self):
        self.profile["work"]["sources"]["github"]["enabled"] = False
        front, _ = self.run_work(gh_says(0), closing(sources_health=[{"name": "outlook", "status": "failed", "note": "connector needs authorisation"}]))
        self.assertEqual((front["result"], front["sources_health"][0]["status"]), ("ok", "needs_you"))

    def test_the_adapter_reports_a_connector_sign_in(self):
        self.profile["work"]["sources"]["github"]["enabled"] = False
        def agent(spec):
            return types.SimpleNamespace(text=closing(), error=None, refused=[], needs_sign_in=["teams"])
        run = runner.Runner(self.profile, self.v, self.home, run_agent=agent, say=lambda t: None)
        front = run.run("midday", ["work"])["work"]
        self.assertEqual((front["result"], front["sources_health"]),
                         ("ok", [{"name": "teams", "status": "needs_you", "note": "the connector asks to be signed in again",
                                  "action": "sign in to the Teams connector"}]))


class BoardTests(unittest.TestCase):
    def lanes(self):
        return {
            "work": {"result": "ok", "sources_health": [{"name": "github", "status": "needs_you", "action": "sign in to GitHub CLI"},
                                                        {"name": "jira", "status": "failed", "note": "500"}]},
            "meetings": {"result": "ok", "sources_health": [{"name": "transcripts", "status": "needs_you", "action": "sign in to GitHub CLI"}]},
            "google": {"result": "ok", "sources_health": [{"name": "gmail", "status": "failed", "note": "needs authorisation"}]},
            "notes": {"result": "ok", "sources_health": [{"name": "notes", "status": "ok"}]},     # an old report: no action key
        }

    def test_failures_and_needs_you_stay_apart(self):
        lanes = self.lanes()
        self.assertEqual(board.needs_look(lanes), ["work/jira", "google/gmail"])
        self.assertEqual(health.actions(lanes), [{"lane": "work", "name": "github", "action": "sign in to GitHub CLI"},
                                                 {"lane": "google", "name": "gmail", "action": "sign in to the mail connector"}])
        c = {"open": 0, "P0": 0, "P1": 0, "P2": 0, "P3": 0, "done_today": 0}
        line = board.summary_line(c, lanes)
        self.assertIn("Needs a look: work/jira, google/gmail.", line)
        self.assertIn("Needs you: sign in to GitHub CLI; sign in to the mail connector.", line)
        text = board.me_text([], c, lanes, "morning", [], "", None)
        self.assertIn("Needs you: sign in to GitHub CLI", text)
        body = board.today_body([], lanes, __import__("datetime").datetime(2026, 12, 21))
        self.assertIn("- work: ok (sources: jira)", body)

    def test_only_needs_you_is_not_a_look(self):
        lanes = {"work": {"result": "ok", "sources_health": [{"name": "github", "status": "needs_you", "action": "sign in to GitHub CLI"}]}}
        self.assertEqual(board.needs_look(lanes), [])

    def test_dashboard_knows_the_status(self):
        from pathlib import Path
        web = Path(health.__file__).parent / "defaults/web"
        app = (web / "app.js").read_text()
        self.assertIn('"needs_you"', app)
        self.assertIn('id="needs"', (web / "index.html").read_text())
        common = (web.parent / "agents/common.md").read_text()
        self.assertIn("needs_you", common)


class LeakTests(unittest.TestCase):
    def test_the_new_files_hold_nothing_personal(self):
        from pathlib import Path
        root = Path(health.__file__).parent
        for path in (root / "health.py", root / "schema/run-report.schema.json"):
            self.assertEqual(leaks.scan_text(path.read_text()), [], path.name)
        self.assertEqual(json.loads((root / "schema/run-report.schema.json").read_text())["$defs"]["source"]["properties"]["status"]["enum"],
                         list(health.STATUSES))


if __name__ == "__main__":
    unittest.main()

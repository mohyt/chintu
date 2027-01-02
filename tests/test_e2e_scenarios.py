"""The scenario files are complete and honest: they load, name real requirements, and reach every route of the contract."""

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))

import run  # noqa: E402
import steps  # noqa: E402


class ScenarioFileTests(unittest.TestCase):
    def test_every_scenario_names_real_requirements(self):
        known = set(re.findall(r"(?m)^\| ((?:FR|NFR)-\d+) \|", (ROOT / "docs/01-requirements.md").read_text()))
        for item in run.load() + run.load("devices"):
            with self.subTest(item["name"]):
                self.assertEqual(set(item["covers"]) - known, set())

    def test_the_scenarios_use_every_route_of_the_contract(self):
        used = set()

        def note(call):
            method, _, path = call.partition(" ")
            used.add((method.lower(), steps.route_of(method, re.sub(r"\$\{[^}]+\}", "x", path))))
        for item in run.load():
            for step in item["steps"]:
                if "call" in step:
                    note(step["call"])
                if "at_once" in step:
                    note(step["at_once"]["call"])
                if "ask" in step:
                    note("POST /api/v1/tasks")
                if "stream" in step:
                    note("GET " + step["stream"])
        routes = {(method, path) for path, methods in steps.SPEC["paths"].items() for method in methods
                  if method in ("get", "post", "put", "patch", "delete")}
        self.assertEqual(routes - used, set())

    def test_mistakes_in_a_step_are_errors(self):
        for step in ({}, {"call": "GET /health", "expect": 200}, {"call": "GET /health", "ask": "x"}, {"gateway": "pause"}):
            with self.subTest(step), self.assertRaises(ValueError):
                steps.kind_of(step)


class RunnerTests(unittest.TestCase):
    def test_checks_fail_when_they_should(self):
        value = {"cards": [{"title": "One", "done": False}, {"title": "Two"}], "text": "hello"}
        steps.compare(value, {"cards.*.title": ["One", "Two"], "cards.-1.title": "Two", "cards": {"length": 2},
                              "text": {"contains": "ell", "lacks": "x", "matches": "^h"}, "gone": {"there": False}})
        for wrong in ({"cards.0.title": "Two"}, {"cards.5.title": "One"}, {"gone": None}, {"gone": {"lacks": "x"}}, {"gone": {"not": None}},
                      {"text": {"contains": "ell", "lacks": "ello"}}, {"cards": {"length": 1}}):
            with self.subTest(wrong), self.assertRaises(steps.Failed):
                steps.compare(value, wrong)
        with self.assertRaises(steps.Failed):
            steps.keeps_contract("GET", "/health", 200, {"status": "fine"})
        with self.assertRaises(steps.Failed):
            steps.keeps_contract("GET", "/api/v1/made-up", 200, {})

    def test_a_failing_scenario_is_reported_and_cleaned_up(self):
        before = set(Path(tempfile.gettempdir()).glob("chintu-e2e-*"))
        passed, _, problem = run.run({"computer": {}, "steps": [{"call": "GET /health", "as": "nobody", "check": {"status": "broken"}}]})
        self.assertFalse(passed)
        self.assertIn("step 1", problem)
        self.assertIn('status should be "broken", but is "ok"', problem)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("chintu-e2e-*")) - before, set())

    def test_device_answers_are_saved(self):
        answers = iter(["maybe", "y", "n", "The sound was missing", "q"])
        with tempfile.TemporaryDirectory() as folder:
            said = []
            self.assertEqual(run.devices(["android"], said.append, lambda _: next(answers), Path(folder)), 1)
            saved = json.loads(next(Path(folder).iterdir()).read_text())
        self.assertEqual([r["result"] for r in saved["results"]], ["passed", "failed"])
        self.assertEqual(saved["results"][1]["note"], "The sound was missing")


if __name__ == "__main__":
    unittest.main()

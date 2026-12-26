"""What agents used, what cards may use in a day, trust, and the skills and connectors picked for one card."""

import dataclasses
import json
import unittest
from unittest.mock import patch

from chintu_adapters.types import usage
from chintu_gateway import board as boards, coding

import test_board
from test_board import uid


class CountedAdapter(test_board.BoardAdapter):
    used = usage(100, 50, 20, 0.25)
    offered = {"skills": ["notes", "tone"], "connectors": {
        "claude.ai Mail": {"read": ["mcp__claude_ai_Mail__search"], "write": ["mcp__claude_ai_Mail__send", "mcp__claude_ai_Mail__label"]},
        "Printer": {"read": [], "write": ["mcp__Printer__print"]}}}

    async def run(self, command):
        async for event in super().run(command):
            yield dataclasses.replace(event, usage=self.used) if event.kind == "succeeded" else event

    async def picks(self, project_path):
        if self.offered is None:
            raise TimeoutError
        return self.offered


class AgentTests(test_board.BoardApiTests):
    def setUp(self):
        with patch.object(test_board, "BoardAdapter", CountedAdapter):
            super().setUp()
        self.board = self.app.state.board

    def stats(self, **query):
        return self.call("GET", "/agents" + "".join("?%s=%s" % q for q in query.items()), schema="AgentStatistics")

    def draft(self, title="Answer Ann", **fields):
        return self.card(title, "reply", fields={"message": "Hi", **fields}, assign_to_agent=True)["card_id"]

    def answer(self, card_id, answer="approve", kind="accept_result"):
        found = next(d for d in self.call("GET", "/decisions")["decisions"] if d["kind"] == kind and d["card_id"] == card_id)
        return self.call("POST", "/decisions/%s/answer" % found["decision_id"], {"answer": answer, "unlocked": True, "note": "x"})

    def test_what_an_agent_used_is_counted_and_unknown_is_not_zero(self):
        self.assertEqual(self.stats()["agents"], [])
        self.wait_card(self.draft(), "review")
        self.adapter.used = None
        self.wait_card(self.card("Failing [fail]", assign_to_agent=True)["card_id"], "failed")
        found = self.stats()
        agent, = found["agents"]
        self.assertEqual({k: agent[k] for k in ("agent", "runs", "succeeded", "failed", "input_tokens", "output_tokens", "cost_usd", "unreported")},
                         {"agent": "scripted", "runs": 2, "succeeded": 1, "failed": 1, "input_tokens": 100, "output_tokens": 20, "cost_usd": .25, "unreported": 1})
        self.assertEqual((found["limits"]["runs_today"], found["limits"]["tokens_today"], found["limits"]["reached"]), (2, 120, False))

    def test_a_session_total_counts_each_turn_once(self):
        store = self.app.state.store
        def turn(task, session, total, resumed):
            store.run_started(task, "codex", None)
            store.run_ended(task, None if total is None else {**usage(total, 0, total), "session_total": True}, session, resumed)
            with store.connection() as db:
                return db.execute("SELECT input_tokens FROM runs WHERE task_id=?", (task,)).fetchone()[0]
        self.assertEqual([turn("a", "s", 10, False), turn("b", "s", None, True), turn("c", "s", 25, True)], [10, None, 15])
        self.assertEqual([turn("d", "from-a-terminal", 900, True), turn("e", "from-a-terminal", 950, True)], [None, 50])

    def test_the_daily_limit_holds_cards_but_never_the_owners_tasks(self):
        self.board.config = dataclasses.replace(self.board.config, runs_per_day=1)
        self.wait_card(self.draft(), "review")
        waiting = self.draft("Answer Bob")
        self.wait_notice()
        self.assertEqual(self.call("GET", "/cards/" + waiting)["status"], "backlog")
        self.assertTrue(self.stats()["limits"]["reached"])
        self.board.tick()
        self.assertEqual(len(self.call("GET", "/notices?after=0")["notices"]), 1, "said once a day")
        self.board.config = dataclasses.replace(self.board.config, runs_per_day=5, tokens_per_day=100)
        self.board.tick()
        self.assertEqual(self.call("GET", "/cards/" + waiting)["status"], "backlog")
        self.board.config = dataclasses.replace(self.board.config, tokens_per_day=None)
        self.wait_card(waiting, "review")

    def wait_notice(self):
        import time
        for _ in range(200):
            if self.call("GET", "/notices?after=0")["notices"]:
                return
            time.sleep(.02)
        self.fail("no notice")

    def test_trust_is_earned_by_accepted_results_and_lost_with_one_bad_one(self):
        with patch.object(boards, "TRUST_AFTER", 2):
            for n in range(2):
                card_id = self.draft("Draft %d" % n)
                self.wait_card(card_id, "review")
                self.answer(card_id)
            self.assertEqual(self.stats()["trust"][0]["accepted_in_a_row"], 2)
            question = next(d for d in self.call("GET", "/decisions", schema="DecisionsPage")["decisions"] if d["kind"] == "trust_label")
            self.assertTrue(question["policy"]["needs_unlock"])
            self.wait_card(self.draft("Before the answer"), "review")
            self.answer(None, kind="trust_label")
            done = self.wait_card(self.draft("After it"), "done")
            self.assertTrue(self.stats()["trust"][0]["trusted"])
            # The owner is not happy with it: the board asks again, and counts from zero.
            self.call("PATCH", "/cards/" + done["card_id"], {"expected_version": done["version"], "status": "backlog", "assign_to_agent": False})
            row, = self.stats()["trust"]
            self.assertEqual((row["trusted"], row["accepted_in_a_row"]), (False, 0))
            self.wait_card(self.draft("Later"), "review")

    def test_the_owner_can_only_take_trust_away(self):
        body = {"label": "reply", "agent": "scripted", "trusted": True}
        self.call("POST", "/agents/trust", body, 422, "Error")
        self.call("POST", "/agents/trust", {**body, "trusted": False}, schema="AgentStatistics")

    def test_picked_skills_and_connectors_reach_the_run_by_exact_name(self):
        self.labels.write_text(json.dumps({"labels": {"reply": {"skills": ["tone", "gone"], "write_tools": ["mcp__claude_ai_Mail__label"]}}}))
        labels = {v["label"]: {f["name"]: f["choices"] for f in v["fields"]} for v in self.call("GET", "/labels", schema="Labels")["labels"]}
        self.assertEqual((labels["reply"]["skills"], labels["reply"]["connectors"]), (["notes", "tone"], ["claude.ai Mail"]))
        for label in ("invest", "code", "code-review", "bill"):
            self.assertFalse({"skills", "connectors"} & set(labels[label]), label)
        self.wait_card(self.draft(skills=["notes"], connectors=["claude.ai Mail"]), "review")
        self.assertEqual(self.adapter.commands[-1].skills, ("notes", "tone"))
        self.assertEqual(self.adapter.commands[-1].grants, ("mcp__claude_ai_Mail__search", "mcp__claude_ai_Mail__label"))
        self.card("x", "reply", 422, fields={"message": "Hi", "connectors": ["Printer"]})

    def test_a_connector_that_is_gone_stops_the_card(self):
        self.board.can_run = lambda profile: False
        self.call("GET", "/labels")
        card_id = self.draft(connectors=["claude.ai Mail"])
        self.adapter.offered, self.board._catalog_at = None, -1e9
        self.board.can_run = lambda profile: True
        self.assertIn("could not list", self.wait_card(card_id, "failed")["history"][-1]["text"])
        self.assertEqual(self.adapter.commands, [])

    def test_an_agent_cannot_pick_connectors_for_its_own_card(self):
        with self.assertRaisesRegex(ValueError, "Only the owner"):
            self.board.from_agent(uid(), {"title": "x", "label": "task", "fields": {"connectors": ["claude.ai Mail"]}})


class TrustedCodeTests(test_board.CodeCardTests):
    verdicts = ["VERDICT: approve\nFine."] * 2

    def trust(self):
        with self.app.state.store.transaction() as db:
            db.execute("INSERT INTO trust(label, agent, since) VALUES ('code', 'scripted', '2026-01-01T00:00:00.000000Z')")

    def test_a_trusted_agents_reviewed_change_becomes_a_branch_without_asking(self):
        self.trust()
        card = self.wait_card(self.code(), "done")
        self.assertIn("Accepted without asking", str(card["history"]))
        self.assertIn("chintu/", self.git("branch", "--list"))
        self.assertEqual(self.call("GET", "/decisions")["decisions"], [])

    def test_a_guarded_file_is_still_shown(self):
        self.trust()
        with patch.object(coding, "guarded", return_value=True):
            self.wait_card(self.code(), "review")


class ObjectionTests(test_board.CodeCardTests):
    verdicts = ["VERDICT: changes\nNo."] * 2

    def test_a_change_the_reviewer_rejects_is_still_shown(self):
        TrustedCodeTests.trust(self)
        self.wait_card(self.code(), "review")


class GuardedChangeTests(unittest.TestCase):
    def test_some_changes_are_always_shown(self):
        diff = "diff --git a/%s b/%s\n--- a/%s\n+++ b/%s\n@@ -1 +1 @@\n-a\n+b\n"
        for path in (".github/workflows/x.yml", "sub/package.json", "Makefile", "AGENTS.md", "app/build.gradle.kts", "Dockerfile.dev", "uv.lock"):
            self.assertTrue(coding.guarded(diff % ((path,) * 4)), path)
        for path in ("src/app.py", "docs/makefile-notes.md", "src/lockers.py"):
            self.assertFalse(coding.guarded(diff % ((path,) * 4)), path)
        self.assertTrue(coding.guarded(diff % (("a.py",) * 4) + "+x\n" * 401))
        self.assertTrue(coding.guarded("diff --git a/x b/x\nnew file mode 120000\n"))
        self.assertTrue(coding.guarded("diff --git a/x.png b/x.png\nBinary files a/x.png and b/x.png differ\n"))


if __name__ == "__main__":
    unittest.main()

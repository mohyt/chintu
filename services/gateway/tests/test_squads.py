"""Squad cards: members here and on a second, real gateway; who is asleep is left out; the answers are merged."""

import dataclasses
import io
import json
import tempfile
import time
import unittest
import urllib.error
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import isolated  # noqa: F401 - never the owner's own vault
from chintu_adapters import ScriptedAdapter
from chintu_gateway import Settings, create_app, helpers, squads
from fastapi.testclient import TestClient

import test_board

URL = "https://mac.example.ts.net"


HERE = "scripted/claude-opus-5-5"


class MacAdapter(test_board.BoardAdapter):
    def capabilities(self):
        return dataclasses.replace(super().capabilities(), provider="codex", models=("gpt-a", "gpt-b"))

    async def run(self, command):
        self.commands.append(command)
        async for event in ScriptedAdapter.run(self, dataclasses.replace(
                command, model=None, instruction="[wait]" if "[wait]" in command.instruction else command.instruction)):
            yield event


class Wire:
    """Carries a helper's requests to the second gateway, or nowhere while it sleeps."""

    def __init__(self, client):
        self.client, self.asleep, self.paths = client, False, []

    def open(self, request, timeout):
        if self.asleep:
            raise urllib.error.URLError("asleep")
        path = request.full_url.removeprefix(URL)
        self.paths.append(request.method + " " + path)
        answer = self.client.request(request.method, path, content=request.data, headers=dict(request.header_items()))
        if answer.status_code >= 400:
            raise urllib.error.HTTPError(request.full_url, answer.status_code, "no", {}, io.BytesIO(answer.content))
        return io.BytesIO(answer.content)


class SquadTests(test_board.BoardApiTests):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.mac_adapter = MacAdapter()
        with patch("chintu_gateway.app.check_agent"):   # a fake has no evidence to show
            self.mac = create_app(Settings(self.home / "mac.sqlite3"), adapter=self.mac_adapter)
        client = TestClient(self.mac).__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.wire, self.said = Wire(client), []
        self.assertEqual(self.helper("add", "Mac", json.dumps({"chintu": 1, "url": URL, "secret": self.mac.state.store.create_enrollment()})), 0, self.said)
        self.board = self.app.state.board
        self.board.squads.helpers = helpers.load(self.home, self.wire)

    def helper(self, action, name=None, code=None):
        self.said = []
        return helpers.main(action, self.home, name, code, say=self.said.append, opener=self.wire)

    def ask(self, question="Why is it slow?", **fields):
        return self.card("Slow page", "squad", fields={"details": question, **fields}, assign_to_agent=True)["card_id"]

    def test_members_here_and_there_answer_and_the_main_agent_merges(self):
        labels = {v["label"]: v for v in self.call("GET", "/labels", schema="Labels")["labels"]}
        choices = next(f["choices"] for f in labels["squad"]["fields"] if f["name"] == "members")
        self.assertEqual((choices[0], choices[-2:]), (HERE, ["Mac: codex/gpt-a", "Mac: codex/gpt-b"]))
        self.assertEqual(self.board.squads.usual()[:2], [HERE, "Mac: codex/gpt-a"], "each agent once before a second model")
        choices = [HERE, *choices[-2:]]
        card = self.wait_card(self.ask(members=choices), "done", 15)
        there = [c for c in self.mac_adapter.commands]
        self.assertEqual({(c.execution_profile, c.model) for c in there}, {("inspect", "gpt-a"), ("inspect", "gpt-b")})
        self.assertIn("Why is it slow?", there[0].instruction)
        merge = self.adapter.commands[-1].instruction
        for who in choices:
            self.assertIn("Answer of %s:" % who, merge)
        self.assertIn("What each one said", card["result"])
        self.assertEqual(self.call("GET", "/notices?after=0")["notices"][-1]["kind"], "done")

    def test_a_sleeping_helper_is_left_out(self):
        self.wire.asleep = True
        card = self.wait_card(self.ask(members=[HERE, "Mac: codex/gpt-a"]), "done")
        self.assertIn("Not there now: Mac: codex/gpt-a", str(card["history"]))
        self.assertIn("Only %s answered" % HERE, card["history"][-1]["text"])
        card = self.wait_card(self.ask(members=["Mac: codex/gpt-a"]), "failed")
        self.assertIn("None of the chosen agents", card["history"][-1]["text"])

    def test_a_helper_that_falls_asleep_while_working_is_given_up_after_a_while(self):
        card_id = self.ask("[wait]", members=["Mac: codex/gpt-a"])
        self.wait_for(lambda: any("POST /api/v1/tasks" == p for p in self.wire.paths))
        self.wire.asleep = True
        self.board.wake()
        time.sleep(.2)
        self.assertEqual(self.call("GET", "/cards/" + card_id)["status"], "running")
        moment = self.board.now
        self.board.now = lambda: moment() + timedelta(seconds=squads.GIVE_UP_SECONDS + 5)
        self.board.wake()
        self.assertIn("No member answered", self.wait_card(card_id, "failed", 8)["history"][-1]["text"])

    def test_moving_the_card_away_stops_every_member(self):
        card_id = self.ask("[wait]", members=[HERE, "Mac: codex/gpt-a"])
        self.wait_for(lambda: len(self.mac_adapter.commands) == 1 and len(self.adapter.commands) == 1)
        self.wait_for(lambda: self.call("GET", "/cards/" + card_id)["status"] == "running")
        self.call("PATCH", "/cards/" + card_id, {"expected_version": self.call("GET", "/cards/" + card_id)["version"], "status": "done"})
        self.wait_for(lambda: self.states(self.app) == {"cancelled"} and self.states(self.mac) == {"cancelled"},
                      lambda: (self.states(self.app), self.states(self.mac), self.wire.paths[-6:]))

    def states(self, app):
        with app.state.store.connection() as db:
            return {row["state"] for row in db.execute("SELECT state FROM tasks")}

    def wait_for(self, check, say=lambda: ""):
        deadline = time.monotonic() + 8
        while not check():
            self.assertLess(time.monotonic(), deadline, say())
            time.sleep(.02)

    def test_at_most_four(self):
        self.card("x", "squad", 422, fields={"details": "x", "members": list("abcde")})
        self.card("x", "squad", 422, fields={"details": "x", "members": ["a", "a"]})

    def test_the_pairing_is_private_and_can_be_ended(self):
        path = self.home / helpers.FILE
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.helper("list"), 0)
        self.assertEqual(self.said, ["Mac (mac.example.ts.net): codex"])
        self.assertEqual(self.helper("add", "Mac", '{"url": "http://mac", "secret": "x"}'), 1)
        self.assertEqual(self.helper("remove", "Mac"), 0)
        self.assertIn("no longer trusts", self.said[0])
        with self.assertRaisesRegex(helpers.HelperError, "paired again"):
            self.board.squads.helpers["Mac"].offers()
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            helpers.load(self.home)


if __name__ == "__main__":
    unittest.main()

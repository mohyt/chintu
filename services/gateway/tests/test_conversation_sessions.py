"""Conversation choices and session continuity: model, tags, restart with recap or fresh, forking a saved session."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

import isolated  # noqa: F401 - never the owner's own vault
from chintu_adapters import AdapterCapabilities
from chintu_gateway import Settings, create_app
from chintu_gateway.sessions import encode_folder
from starlette.testclient import TestClient

from test_gateway import CountingAdapter

SAVED = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def uid():
    return str(uuid4())


class AgentLikeAdapter(CountingAdapter):
    """The scripted fixture presented as the claude-agent runtime, whose saved sessions can be forked."""

    def capabilities(self):
        caps = super().capabilities()
        return AdapterCapabilities("claude-agent", True, caps.execution_profiles, True, True, False, False, False,
                                   models=caps.models, fork=True)


class Harness(unittest.TestCase):
    adapter_class = CountingAdapter
    provider = "scripted"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.home = base / "home"
        self.root = self.home / "work"
        (self.root / "app").mkdir(parents=True)
        self.adapter = self.adapter_class()
        self.app = create_app(Settings(base / "gateway.sqlite3", home=self.home, projects={
            "home": {"display_name": "Home", "path": self.root, "execution_profiles": ["inspect", "develop"]}}),
            adapter=self.adapter)
        self.client = TestClient(self.app).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        paired = self.client.post("/api/v1/pair", headers={"X-Chintu-Protocol": "1"}, json={
            "enrollment_secret": self.app.state.store.create_enrollment(), "client_name": "Phone"}).json()
        self.headers = {"X-Chintu-Protocol": "1", "Authorization": "Bearer " + paired["token"]}

    def call(self, method, route, expected=200, schema=None, **kwargs):
        response = self.client.request(method, route, headers=self.headers, **kwargs)
        self.assertEqual(response.status_code, expected, response.text)
        if response.content and schema is not None:
            self.app.state.contract.validate("Error" if expected >= 400 else schema, response.json())
        return response.json() if response.content else None

    def create(self, expected=201, **overrides):
        value = {"conversation_id": uid(), "project_id": "home", "provider": self.provider,
                 "execution_profile": "inspect", "working_directory": "app", **overrides}
        return value["conversation_id"], self.call("POST", "/api/v1/conversations", expected, "ConversationCreated",
                                                   json=value)

    def turn(self, conversation_id, instruction, expected=202, **extra):
        value = {"submission_key": uid(), "project_id": "home", "provider": self.provider, "execution_profile": "inspect",
                 "instruction": instruction, "conversation_id": conversation_id, **extra}
        return self.call("POST", "/api/v1/tasks", expected, "TaskAccepted", json=value)

    def done(self, task_id):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            snapshot = self.call("GET", "/api/v1/tasks/" + task_id, schema="TaskSnapshot")
            if snapshot["state"] in ("succeeded", "failed", "interrupted", "cancelled"):
                return snapshot
            time.sleep(.01)
        self.fail("Turn did not finish")

    def conversation(self, conversation_id):
        return self.call("GET", "/api/v1/conversations/" + conversation_id, schema="Conversation")


class ModelAndTagTests(Harness):
    def test_tags_route_counts_every_tag_beyond_the_first_page(self):
        for index in range(3):
            self.create(tags=["release", "r%d" % index])
        archived, _ = self.create(tags=["gone"])
        self.call("DELETE", "/api/v1/conversations/" + archived, 204)
        found = self.call("GET", "/api/v1/tags", schema="ConversationTags")["tags"]
        self.assertEqual(found, [{"name": "r0", "conversations": 1}, {"name": "r1", "conversations": 1},
                                 {"name": "r2", "conversations": 1}, {"name": "release", "conversations": 3}])

    def test_each_task_names_the_current_notes_folder(self):
        conversation_id, _ = self.create()
        self.done(self.turn(conversation_id, "first")["task"]["task_id"])
        self.call("POST", "/api/v1/notes/settings", json={"folder": "Documents/Inbox"})
        self.done(self.turn(conversation_id, "second")["task"]["task_id"])
        first, second = self.adapter.commands[-2:]
        self.assertTrue(first.notes_dir)
        self.assertEqual(second.notes_dir, str((self.home / "Documents" / "Inbox").resolve()))

    def test_capabilities_offer_models_and_the_default_is_kept(self):
        providers = {p["provider"]: p for p in self.call("GET", "/api/v1/capabilities")["providers"]}
        self.assertEqual(providers["scripted"]["models"], ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"])
        self.assertEqual(providers["claude"]["models"], [])
        conversation_id, created = self.create()
        self.assertEqual(created["conversation"]["model"], "claude-opus-5-5")
        chosen_id, chosen = self.create(model="claude-haiku-5-5")
        self.assertEqual(chosen["conversation"]["model"], "claude-haiku-5-5")
        task = self.done(self.turn(chosen_id, "hello")["task"]["task_id"])
        self.assertEqual(task["model"], "claude-haiku-5-5")
        self.assertEqual(self.adapter.commands[-1].model, "claude-haiku-5-5")
        refused = self.create(422, model="gpt-9")[1]
        self.assertEqual(refused["error"]["details"]["models"][0], "claude-opus-5-5")
        # A turn cannot change the model, and a replay with another model is a conflict.
        self.turn(chosen_id, "faster please", 409, model="claude-sonnet-5-5")
        self.call("POST", "/api/v1/conversations", 409, json={
            "conversation_id": chosen_id, "project_id": "home", "provider": "scripted",
            "execution_profile": "inspect", "working_directory": "app", "model": "claude-sonnet-5-5"})

    def test_tags_group_and_filter_conversations(self):
        tagged, created = self.create(tags=["release", "infra"])
        self.assertEqual(created["conversation"]["tags"], ["infra", "release"])
        plain, _ = self.create()
        listed = self.call("GET", "/api/v1/conversations?tag=release", schema="ConversationsPage")["conversations"]
        self.assertEqual([c["conversation_id"] for c in listed], [tagged])
        updated = self.call("PATCH", "/api/v1/conversations/" + plain, schema="Conversation", json={"tags": ["release"]})
        self.assertEqual(updated["tags"], ["release"])
        listed = self.call("GET", "/api/v1/conversations?tag=release", schema="ConversationsPage")["conversations"]
        self.assertEqual({c["conversation_id"] for c in listed}, {tagged, plain})
        renamed = self.call("PATCH", "/api/v1/conversations/" + plain, schema="Conversation", json={"title": "Ship it"})
        self.assertEqual((renamed["title"], renamed["tags"]), ("Ship it", ["release"]))
        self.call("GET", "/api/v1/conversations?tag=Bad%20Tag", 422)
        self.call("PATCH", "/api/v1/conversations/" + plain, 422, json={"tags": ["UPPER"]})
        self.call("PATCH", "/api/v1/conversations/" + plain, 422, json={})


class RestartTests(Harness):
    def test_missing_session_asks_then_restarts_with_a_recap(self):
        conversation_id, _ = self.create()
        first = self.done(self.turn(conversation_id, "Name three release blockers")["task"]["task_id"])
        self.assertTrue(self.conversation(conversation_id)["session_available"])
        self.app.state.store.session_saved = lambda provider, folder, session: False
        view = self.conversation(conversation_id)
        self.assertEqual((view["session_available"], view["session_reason"]), (False, "session_missing"))
        refused = self.turn(conversation_id, "Which is worst?", 409)
        self.assertEqual(refused["error"]["code"], "session_unavailable")
        self.assertEqual(refused["error"]["details"]["reason"], "session_missing")
        self.assertEqual(len(self.adapter.commands), 1)
        task = self.done(self.turn(conversation_id, "Which is worst?", restart="recap")["task"]["task_id"])
        command = self.adapter.commands[-1]
        self.assertIsNone(command.provider_session_id)
        self.assertIn("Owner: Name three release blockers", command.instruction)
        self.assertIn("You: " + first["result"]["summary"], command.instruction)
        self.assertTrue(command.instruction.endswith("The owner now says:\nWhich is worst?"))
        self.assertEqual(task["instruction"], "Which is worst?")  # the thread shows the owner's words only
        self.assertNotEqual(task["provider_session_id"], first["provider_session_id"])
        self.app.state.store.session_saved = None
        self.done(self.turn(conversation_id, "And the next?")["task"]["task_id"])
        self.assertEqual(self.adapter.commands[-1].provider_session_id, task["provider_session_id"])
        self.assertEqual(self.conversation(conversation_id)["turns"], 3)

    def test_fresh_restart_sends_only_the_owners_words(self):
        conversation_id, _ = self.create()
        self.done(self.turn(conversation_id, "First")["task"]["task_id"])
        self.done(self.turn(conversation_id, "Start over", restart="fresh")["task"]["task_id"])
        command = self.adapter.commands[-1]
        self.assertEqual((command.instruction, command.provider_session_id), ("Start over", None))

    def test_an_interrupted_turn_needs_a_restart(self):
        conversation_id, _ = self.create()
        self.done(self.turn(conversation_id, "First")["task"]["task_id"])
        self.done(self.turn(conversation_id, "[interrupt]")["task"]["task_id"])
        self.assertEqual(self.conversation(conversation_id)["session_reason"], "interrupted")
        self.assertEqual(self.turn(conversation_id, "again", 409)["error"]["details"]["reason"], "interrupted")

    def test_a_failed_first_turn_is_not_a_question(self):
        conversation_id, _ = self.create()
        with self.app.state.store.transaction() as db:  # a turn that failed before the agent started a session
            db.execute("UPDATE conversations SET provider_session_id=NULL WHERE conversation_id=?", (conversation_id,))
        self.done(self.turn(conversation_id, "[fail]")["task"]["task_id"])
        with self.app.state.store.transaction() as db:
            db.execute("UPDATE conversations SET provider_session_id=NULL WHERE conversation_id=?", (conversation_id,))
        self.assertTrue(self.conversation(conversation_id)["session_available"])
        self.turn(conversation_id, "try again")


class ForkTests(Harness):
    adapter_class = AgentLikeAdapter
    provider = "claude-agent"

    def save(self, session_id, text, folder=None):
        directory = self.home / ".claude" / "projects" / encode_folder((folder or self.root / "app").resolve())
        directory.mkdir(parents=True, exist_ok=True)
        lines = [{"type": "user", "message": {"role": "user", "content": text}},
                 {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}}]
        (directory / (session_id + ".jsonl")).write_text("\n".join(json.dumps(line) for line in lines) + "\n")

    def test_saved_sessions_are_listed_and_forked_without_touching_the_original(self):
        self.save(SAVED, "Plan the migration")
        original = (self.home / ".claude" / "projects" / encode_folder((self.root / "app").resolve()) / (SAVED + ".jsonl"))
        before = original.read_bytes()
        listed = self.call("GET", "/api/v1/sessions?project_id=home&working_directory=app", schema="SavedSessions")
        self.assertEqual([(s["provider"], s["session_id"], s["title"], s["available"]) for s in listed["sessions"]],
                         [("claude-agent", SAVED, "Plan the migration", True)])
        conversation_id, created = self.create(from_session={"provider": "claude-agent", "session_id": SAVED})
        self.assertEqual(created["conversation"]["forked_from"],
                         {"provider": "claude-agent", "session_id": SAVED, "title": "Plan the migration"})
        first = self.done(self.turn(conversation_id, "Where were we?")["task"]["task_id"])
        command = self.adapter.commands[-1]
        self.assertEqual((command.provider_session_id, command.fork), (SAVED, True))
        self.assertNotEqual(first["provider_session_id"], SAVED)
        self.save(first["provider_session_id"], "Where were we?")  # what the real runtime would leave on disk
        self.done(self.turn(conversation_id, "Continue")["task"]["task_id"])
        command = self.adapter.commands[-1]
        self.assertEqual((command.provider_session_id, command.fork), (first["provider_session_id"], False))
        self.assertEqual(original.read_bytes(), before)

    def test_only_a_listed_session_of_the_same_agent_can_be_forked(self):
        self.save(SAVED, "Elsewhere", folder=self.root)
        self.create(422, from_session={"provider": "claude-agent", "session_id": SAVED})
        self.save(SAVED, "Here")
        self.create(422, from_session={"provider": "codex", "session_id": SAVED})
        self.create(422, from_session={"provider": "claude-agent", "session_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"})
        self.call("GET", "/api/v1/sessions?project_id=home&working_directory=../..", 422)


if __name__ == "__main__":
    unittest.main()

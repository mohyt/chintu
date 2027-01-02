import json
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

from unittest.mock import patch

from fastapi.testclient import TestClient

import isolated  # noqa: F401
from chintu_adapters import keychain
from chintu_adapters.agent_sdk import final_result
from chintu_adapters.types import AdapterCapabilities, AdapterEvent
from chintu_gateway import Settings, create_app, screen_setup
from chintu_gateway.config import SCREEN, chintu_folder, load_config, old_key_file, screen_config

DIGEST = "a" * 64


class AskingAdapter:
    """Asks once, like a screen task, and reports the answer."""

    def __init__(self, seconds=30):
        self.approve, self.seconds, self.answers = None, seconds, []

    def capabilities(self):
        return AdapterCapabilities("scripted", True, ("inspect",), True, True, True, False, False)

    async def run(self, command):
        yield AdapterEvent("started", {}, "session")
        self.answers.append(await self.approve(command.task_id, command.attempt_id, "Press “Send”\nTo: sam@example.com", DIGEST, self.seconds))
        yield AdapterEvent("cancelled" if self.answers[-1] is False and self.seconds == 30 else "succeeded", final_result("done"), "session")

    async def cancel(self, attempt_id):
        pass


class ListeningAdapter(AskingAdapter):
    """Repeats what it hears, until the owner ends it."""

    def capabilities(self):
        return AdapterCapabilities("scripted", True, ("inspect", "screen"), True, True, True, False, False)

    async def run(self, command):
        yield AdapterEvent("started", {}, "session")
        while command.words is not None and (part := await command.words.ready.get()) is not None:
            self.answers.append(part)
        yield AdapterEvent("succeeded", final_result("done"), "session")


class LiveTest(unittest.TestCase):
    pair, until = (lambda self, name: ApprovalTest.pair(self, name)), (lambda self, *a: ApprovalTest.until(self, *a))

    def setUp(self):
        self.adapter, folder = ListeningAdapter(), tempfile.mkdtemp()
        app = create_app(Settings(Path(folder) / "db.sqlite3", projects={"home": {"path": folder, "display_name": "Home", "execution_profiles": ["inspect", "screen"]}}),
                         adapter=self.adapter)
        self.store, self.client = app.state.store, TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.phone = self.pair("phone")

    def submit(self, profile="screen", **more):
        return self.client.post("/api/v1/tasks", headers=self.phone, json={"submission_key": str(uuid4()), "project_id": "home", "provider": "scripted",
                                                                          "instruction": "Live", "execution_profile": profile, **more})

    def say(self, task, headers=None, **words):
        return self.client.post("/api/v1/tasks/%s/words" % task["task_id"], headers=headers or self.phone, json=words)

    def test_words_reach_the_task_until_the_end(self):
        self.assertEqual(self.client.get("/api/v1/info", headers=self.phone).json()["features"], ["live"])
        task = self.submit(live=True).json()["task"]
        self.assertTrue(task["live"])
        self.assertEqual(self.say(task, utterance=1, seq=1, text="open files and then open").json(), {"heard": True})
        self.assertEqual(self.say(task, utterance=1, seq=1, text="open files and then open").json(), {"heard": False})
        self.assertEqual(self.say(task, self.pair("tablet"), utterance=1, seq=2, text="delete it").status_code, 404)
        self.say(task, utterance=1, seq=2, text="open files and then open notes", final=True)
        self.say(task, utterance=2, seq=1, text="", end=True)
        self.until(task["task_id"], "succeeded")
        self.assertEqual(self.adapter.answers, ["open files", "open notes"])
        self.assertEqual(self.say(task, utterance=3, seq=1, text="more").status_code, 409)

    def test_only_screen_control_listens(self):
        self.assertEqual(self.submit("inspect", live=True).status_code, 422)
        task = self.submit("inspect").json()["task"]
        self.assertNotIn("live", task)
        self.assertEqual(self.say(task, utterance=1, seq=1, text="hello").status_code, 409)


class ApprovalTest(unittest.TestCase):
    def start(self, seconds=30):
        self.adapter = AskingAdapter(seconds)
        app = create_app(Settings(Path(tempfile.mkdtemp()) / "db.sqlite3"), adapter=self.adapter)
        self.store = app.state.store
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.phone = self.pair("phone")
        task = self.client.post("/api/v1/tasks", headers=self.phone, json={
            "submission_key": str(uuid4()), "project_id": "fixture", "provider": "scripted", "instruction": "x", "execution_profile": "inspect"}).json()["task"]
        return self.until(task["task_id"], "waiting_for_input")

    def pair(self, name):
        answer = self.client.post("/api/v1/pair", headers={"X-Chintu-Protocol": "1"},
                                  json={"enrollment_secret": self.store.create_enrollment(), "client_name": name}).json()
        return {"X-Chintu-Protocol": "1", "Authorization": "Bearer " + answer["token"]}

    def until(self, task_id, *states):
        for _ in range(300):
            task = self.client.get("/api/v1/tasks/" + task_id, headers=self.phone).json()
            if task["state"] in states:
                return task
            time.sleep(.01)
        self.fail("still " + task["state"])

    def answer(self, task, headers=None, **change):
        pending = task["pending_input"]
        value = {"message_id": str(uuid4()), "expected_task_version": task["task_version"], "attempt_id": pending["attempt_id"],
                 "action_digest": pending["action_digest"], "decision": "allow", "unlocked": True, **change}
        return self.client.post(f"/api/v1/tasks/{task['task_id']}/approvals/{pending['request_id']}/decision", headers=headers or self.phone, json=value)

    def test_a_yes_reaches_the_task_once_and_the_question_is_forgotten(self):
        task = self.start()
        self.assertEqual(task["pending_input"]["question"], "Press “Send”\nTo: sam@example.com")
        key = str(uuid4())
        self.assertEqual(self.answer(task, message_id=key).status_code, 200)
        self.assertTrue(self.answer(task, message_id=key).json()["replayed"])
        self.assertEqual(self.answer(task).status_code, 410)
        done = self.until(task["task_id"], "succeeded")
        self.assertIsNone(done["pending_input"])
        self.assertEqual(self.adapter.answers, [True])
        events = self.client.get("/api/v1/events", headers=self.phone, params={"task_id": task["task_id"]}).json()["events"]
        self.assertIn("approval_resolved", [e["kind"] for e in events])
        with self.store.connection() as db:
            self.assertNotIn("sam@example.com", "\n".join(db.iterdump()))

    def test_a_no(self):
        task = self.start()
        self.assertEqual(self.answer(task, decision="deny", unlocked=False).status_code, 200)
        self.until(task["task_id"], "cancelled")
        self.assertEqual(self.adapter.answers, [False])

    def test_wrong_answers_change_nothing(self):
        task = self.start()
        other = self.pair("another device")
        self.assertEqual(self.answer(task, other).status_code, 404)
        for change, status in (({"action_digest": "b" * 64}, 409), ({"attempt_id": str(uuid4())}, 409), ({"unlocked": False}, 409),
                               ({"expected_task_version": 9999}, 409), ({"decision": "always"}, 422)):
            self.assertEqual(self.answer(task, **change).status_code, status, change)
        locked = {k: v for k, v in {"unlocked": None}.items()}
        self.assertEqual(self.answer(task, **locked).status_code, 422)
        self.assertEqual(self.adapter.answers, [])
        self.assertEqual(self.until(task["task_id"], "waiting_for_input")["pending_input"], task["pending_input"])

    def test_no_answer_in_time_is_a_no(self):
        task = self.start(seconds=.3)
        self.until(task["task_id"], "succeeded")
        self.assertEqual(self.adapter.answers, [False])
        self.assertEqual(self.answer(task).status_code, 410)

    def test_a_short_command_ends_without_a_session(self):
        class Instant(AskingAdapter):
            def capabilities(self):
                return AdapterCapabilities("scripted", True, ("screen",), True, True, True, False, False)

            async def run(self, command):
                yield AdapterEvent("succeeded", final_result("I scrolled down."), None)
        folder = Path(tempfile.mkdtemp())
        app = create_app(Settings(folder / "db.sqlite3", projects={"fixture": {
            "display_name": "Screen", "path": folder, "execution_profiles": ["screen"]}}), adapter=Instant())
        self.store = app.state.store
        with TestClient(app) as self.client:
            self.phone = self.pair("phone")
            chat = str(uuid4())
            made = self.client.post("/api/v1/conversations", headers=self.phone, json={
                "conversation_id": chat, "project_id": "fixture", "provider": "scripted", "execution_profile": "screen"})
            self.assertIn(made.status_code, (200, 201), made.text)
            for _ in range(2):   # the chat goes on afterwards
                made = self.client.post("/api/v1/tasks", headers=self.phone, json={"submission_key": str(uuid4()), "project_id": "fixture",
                    "provider": "scripted", "instruction": "Scroll down", "execution_profile": "screen", "conversation_id": chat})
                self.assertIn("task", made.json(), made.text)
                task = self.until(made.json()["task"]["task_id"], "succeeded", "failed", "interrupted")
                self.assertEqual(task["result"]["summary"], "I scrolled down.")

    def test_stopping_answers_no(self):
        task = self.start()
        self.assertEqual(self.client.post(f"/api/v1/tasks/{task['task_id']}/cancel", headers=self.phone, json={"message_id": str(uuid4())}).status_code, 200)
        self.until(task["task_id"], "cancelled")
        self.assertEqual(self.adapter.answers, [False])
        self.assertEqual(self.answer(task).status_code, 410)


class SwitchTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.path = self.folder / "chintu.json"
        work = self.folder / "work"
        work.mkdir()
        self.path.write_text(json.dumps({"version": 1, "database": "db.sqlite3", "projects": [
            {"project_id": "work", "display_name": "Work", "path": str(work), "execution_profiles": ["inspect"]}], "runtimes": {"claude-agent": {
                "enabled": True, "executable": "claude", "model": "claude-opus-5-5", "profiles": ["inspect"], "load_user_settings": False}}}))

    def test_the_permission_is_kept_where_the_gateway_looks(self):
        asked = []
        screen_setup.main("on", self.path, asked.append, lambda: None, load_config, lambda file, say, pictures: asked.append(file))
        file = asked[-2]
        self.assertEqual(file, load_config(self.path).screen.permission)
        file.write_text("token")
        self.switch("off")
        self.assertFalse(file.exists())

    def test_the_decision_key_goes_to_the_keychain_only(self):
        kept, said, key = [], [], "sk-" + "a" * 20
        main = lambda action, typed="", **more: screen_setup.main(action, self.path, said.append, lambda: None, load_config, read=lambda _: typed, **more)

        def save(value):
            if not keychain.KEY.fullmatch(value):
                raise ValueError
            kept[:] = [value]
        with patch.multiple(keychain, save=save, read=lambda: kept[0] if kept else None, delete=kept.clear):
            self.assertEqual(main("on", "hunter2", decisions=True), 1)
            self.assertIsNone(load_config(self.path).screen)
            self.assertEqual(main("on", key, decisions=True), 0)
            self.assertEqual(load_config(self.path).screen.decisions.read_key(), key)
            self.assertFalse([f for f in self.path.parent.rglob("*") if f.is_file() and b"aaaa" in f.read_bytes()])
            self.assertNotIn("aaaa", "".join(said))
            self.assertEqual(main("on"), 0)
            self.assertEqual((kept, load_config(self.path).screen.decisions), ([], None))
            old = old_key_file(chintu_folder(self.path))
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_text(key)
            self.assertEqual(main("on", decisions=True), 0, "the key rc3 kept in a file moves")
            self.assertEqual((kept, old.exists()), ([key], False))
            main("off")
            self.assertEqual(kept, [])
        with patch.object(keychain, "save", side_effect=keychain.KeychainError("Install it")), patch.object(keychain, "read", return_value=None):
            self.assertEqual(main("on", key, decisions=True), 1)
        self.assertIn("Install it", said[-1])

    def switch(self, action, trouble=None):
        said = []
        return screen_setup.main(action, self.path, said.append, lambda: trouble, load_config), "\n".join(said)

    def test_off_unless_switched_on_here(self):
        self.assertNotIn(SCREEN, load_config(self.path).settings.projects)
        code, said = self.switch("on")
        self.assertEqual(code, 0)
        self.assertIn("goes to Claude", said)
        config = load_config(self.path)
        self.assertEqual(config.settings.projects[SCREEN]["execution_profiles"], ["screen"])
        self.assertEqual(config.screen.max_steps, 40)
        self.assertFalse(config.screen.pictures)
        screen_setup.main("on", self.path, lambda _: None, lambda: None, load_config, pictures=True)
        self.assertTrue(load_config(self.path).screen.pictures)
        self.switch("on")
        self.assertFalse(load_config(self.path).screen.pictures)
        self.switch("off")
        self.assertIsNone(load_config(self.path).screen)
        self.assertNotIn(SCREEN, load_config(self.path).settings.projects)

    def test_a_missing_part_leaves_it_off_and_signing_in_later_is_fine(self):
        before = self.path.read_text()
        self.assertEqual(self.switch("on", "Install the accessibility library")[0], 1)
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.switch("on", "Nobody is signed in to this computer's desktop.")[0], 0)

    def test_the_profile_cannot_be_given_to_a_project_or_runtime(self):
        value = json.loads(self.path.read_text())
        for change in (lambda v: v["projects"][0].update(execution_profiles=["screen"]), lambda v: v["runtimes"]["claude-agent"].update(profiles=["inspect", "screen"])):
            changed = json.loads(json.dumps(value))
            change(changed)
            self.path.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                load_config(self.path)

    def test_settings_are_checked(self):
        self.assertEqual(screen_config({"enabled": True, "blocked_apps": ["Mail"], "max_minutes": 5}).rules.blocked, ("Mail",))
        for bad in ({}, {"enabled": 1}, {"enabled": True, "gate": "off"}, {"enabled": True, "max_steps": 0}, {"enabled": True, "max_minutes": 31},
                    {"enabled": True, "blocked_apps": "Mail"}, {"enabled": True, "allowed_apps": [""]}):
            with self.assertRaises(ValueError, msg=bad):
                screen_config(bad)


if __name__ == "__main__":
    unittest.main()

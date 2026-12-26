"""/chintu-control: a terminal hands its session over, and the phone waits until that terminal has ended."""

import fcntl
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import isolated  # noqa: F401 - never the owner's own vault
from chintu_gateway import handover
from chintu_gateway.sessions import codex_locked, codex_session_folder, encode_folder

from test_conversation_sessions import SAVED, AgentLikeAdapter, Harness, uid

THEN = "Thu Dec 24 10:52:37 2026"


class InUseTests(unittest.TestCase):
    def used(self, *rows, own=9):
        return handover.in_use(SAVED, 30, THEN, list(rows), own)

    def test_the_terminal_itself_and_a_later_resume_hold_the_session(self):
        self.assertTrue(self.used((30, 1, THEN, "claude")))
        self.assertFalse(self.used((30, 1, "Thu Dec 24 11:00:00 2026", "vim")), "a reused process number")
        self.assertFalse(self.used())
        self.assertTrue(self.used((31, 1, THEN, f"claude --resume {SAVED}")))
        self.assertTrue(self.used((31, 1, THEN, f"/usr/bin/claude --resume={SAVED}")))
        self.assertFalse(self.used((31, 1, THEN, f"grep --resume {SAVED}")))
        self.assertFalse(self.used((31, 9, THEN, f"claude --resume {SAVED}")), "the gateway's own agent")
        self.assertTrue(handover.in_use(SAVED, 30, THEN, None))
        self.assertFalse(handover.in_use(SAVED, None, None, None), "nobody handed it over")
        self.assertTrue(handover.in_use(SAVED, None, None, [(31, 1, THEN, f"claude --resume {SAVED}")], 9))
        self.assertTrue(handover.background_service(5, [(5, 1, THEN, "/x/codex app-server --listen unix://")]))
        self.assertTrue(self.used((31, 1, THEN, f"node /usr/bin/codex resume {SAVED}")))
        self.assertFalse(self.used((31, 1, THEN, f"/opt/codex exec --json resume {SAVED} -")), "a run the gateway started")

    def test_the_real_process_list_is_read(self):
        table = handover.process_table()
        self.assertIsNotNone(handover.started(os.getpid(), table))


class CodexFolderTests(unittest.TestCase):
    def test_the_folder_comes_from_the_saved_session(self):
        with tempfile.TemporaryDirectory() as home:
            day = Path(home) / ".codex/sessions/2026/12/26"
            day.mkdir(parents=True)
            (day / f"rollout-2026-12-26T10-00-00-{SAVED}.jsonl").write_text(json.dumps(
                {"type": "session_meta", "payload": {"id": SAVED, "cwd": "/srv/app"}}) + "\n")
            self.assertEqual(codex_session_folder(home, SAVED), "/srv/app")
            self.assertIsNone(codex_session_folder(home, SAVED.replace("a", "b")))
            self.assertIsNone(codex_session_folder(home, "../x"))
            lock = Path(home) / ".codex/thread-writer-locks" / (SAVED + ".lock")
            self.assertFalse(codex_locked(home, SAVED))
            lock.parent.mkdir()
            with open(lock, "wb") as service:
                self.assertFalse(codex_locked(home, SAVED))
                fcntl.flock(service, fcntl.LOCK_EX)
                self.assertTrue(codex_locked(home, SAVED))
            self.assertFalse(codex_locked(home, SAVED))


class HandoverTests(Harness):
    adapter_class = AgentLikeAdapter
    provider = "claude-agent"

    def setUp(self):
        super().setUp()
        self.terminal = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.close_terminal)

    def close_terminal(self):
        self.terminal.kill()
        self.terminal.wait()

    def save(self, folder=None, text="Plan the migration"):
        folder = (folder or self.root / "app").resolve()
        directory = self.home / ".claude" / "projects" / encode_folder(folder)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (SAVED + ".jsonl")).write_text(json.dumps(
            {"type": "user", "cwd": str(folder), "message": {"role": "user", "content": text}}) + "\n")

    def hand_over(self, expected=200, pid=None, session=SAVED, **headers):
        proof = {"X-Chintu-Local": self.app.state.local_secret, "Host": "127.0.0.1", **headers}
        with self.local() as client:
            response = client.post(f"/local/handover/{session}?pid={pid or self.terminal.pid}", headers=proof)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def local(self):
        from starlette.testclient import TestClient
        client = TestClient(self.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
        class Open:
            def __enter__(self): return client
            def __exit__(self, *_): return False
        return Open()

    def listed(self):
        return self.call("GET", "/api/v1/sessions?project_id=home&working_directory=app", schema="SavedSessions")["sessions"][0]

    def test_the_phone_continues_the_same_session_after_the_terminal_ends(self):
        self.save()
        self.assertNotIn("handover", self.listed())
        same = {"provider": "claude-agent", "session_id": SAVED, "same": True}
        self.create(422, from_session=same)  # not handed over
        self.assertEqual(self.hand_over(), {"session_id": SAVED, "project_id": "home", "working_directory": "app"})
        self.assertEqual(self.listed()["handover"], "open")
        conversation_id, created = self.create(from_session=same)
        self.assertTrue(created["conversation"]["forked_from"]["same"])
        refused = self.turn(conversation_id, "Go on", 409)
        self.assertEqual(refused["error"]["code"], "session_in_use")
        self.assertEqual(self.adapter.commands, [])
        self.close_terminal()
        self.assertEqual(self.listed()["handover"], "ready")
        self.done(self.turn(conversation_id, "Go on")["task"]["task_id"])
        command = self.adapter.commands[-1]
        self.assertEqual((command.provider_session_id, command.fork), (SAVED, False))

    def test_refusals(self):
        self.hand_over(404)
        self.save()
        self.hand_over(422, pid=2 ** 30)
        self.hand_over(403, **{"X-Chintu-Local": "nope"})
        (self.home / ".claude" / "projects" / encode_folder((self.root / "app").resolve()) / (SAVED + ".jsonl")).unlink()
        self.save(self.home)
        self.assertIn("outside the folders", self.hand_over(409)["error"]["message"])

    def resume(self, conversation_id, expected=200, pid=None, **headers):
        proof = {"X-Chintu-Local": self.app.state.local_secret, "Host": "127.0.0.1", **headers}
        with self.local() as client:
            response = client.post(f"/local/conversations/{conversation_id}/resume?pid={pid or self.terminal.pid}", headers=proof)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def chats(self):
        with self.local() as client:
            response = client.get("/local/conversations", headers={"X-Chintu-Local": self.app.state.local_secret, "Host": "127.0.0.1"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["conversations"]

    def test_a_terminal_opens_a_phone_chat_and_the_phone_waits(self):
        conversation_id, _ = self.create()
        self.resume(conversation_id, 409)  # nothing said yet
        self.assertEqual(self.chats(), [])
        task = self.done(self.turn(conversation_id, "Hello")["task"]["task_id"])
        session = self.conversation(conversation_id)["provider_session_id"]
        self.resume(conversation_id, 409)  # its saved session is gone
        self.app.state.store.session_saved = lambda *_: True
        self.assertEqual([(c["conversation_id"], c["session_id"], c["state"]) for c in self.chats()],
                         [(conversation_id, session, "idle")])
        opened = self.resume(conversation_id)
        self.assertEqual((opened["session_id"], opened["path"]), (session, str((self.root / "app").resolve())))
        self.resume(conversation_id)  # the same terminal may ask again
        other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.assertEqual(self.resume(conversation_id, 409, pid=other.pid)["error"]["code"], "session_in_use")
        self.assertEqual(self.turn(conversation_id, "More", 409)["error"]["code"], "session_in_use")
        follow = self.call("POST", f"/api/v1/tasks/{task['task_id']}/messages", 409, json={
            "message_id": uid(), "expected_task_version": task["task_version"], "instruction": "More"})
        self.assertEqual(follow["error"]["code"], "session_in_use")
        self.close_terminal()
        self.done(self.turn(conversation_id, "More")["task"]["task_id"])
        self.assertEqual(self.adapter.commands[-1].provider_session_id, session)

    def test_a_chat_that_is_working_or_unknown_is_not_opened(self):
        self.app.state.store.session_saved = lambda *_: True
        conversation_id, _ = self.create()
        self.done(self.turn(conversation_id, "Hello")["task"]["task_id"])
        with self.app.state.store.transaction() as db:
            db.execute("UPDATE tasks SET state='running'")
        self.assertIn("still working", self.resume(conversation_id, 409)["error"]["message"])
        self.assertEqual(self.chats()[0]["state"], "working")
        self.resume(uid(), 404)
        self.resume(conversation_id, 422, pid=2 ** 30)
        self.resume(conversation_id, 403, **{"X-Chintu-Local": "nope"})


if __name__ == "__main__":
    unittest.main()

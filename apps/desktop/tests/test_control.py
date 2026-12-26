"""`chintu-desktop control`: which session, which process, what the owner is told, and the skill file."""

import json
import tempfile
import unittest
from pathlib import Path

from chintu_desktop import control, local

SESSION = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TABLE = {50: (40, "chintu-desktop"), 40: (30, "bash"), 30: (20, "claude"), 20: (1, "bash"), 60: (1, "bash")}


class Client:
    def __init__(self, error=None):
        self.error, self.paths = error, []

    def post_json(self, path):
        self.paths.append(path)
        if self.error:
            raise self.error
        return {"session_id": SESSION, "project_id": "home", "working_directory": "app"}


class ControlTests(unittest.TestCase):
    def run_it(self, client=None, environ=None, pid=50):
        client, lines = client or Client(), []
        environ = {"CLAUDE_CODE_SESSION_ID": SESSION} if environ is None else environ
        code = control.run(client, environ, TABLE, pid, "/home/sam", lines.append, lines.append)
        return code, "\n".join(lines), client

    def test_hands_over_the_session_of_the_claude_above(self):
        code, text, client = self.run_it()
        self.assertEqual((code, client.paths), (0, ["/local/handover/%s?pid=30" % SESSION]))
        self.assertIn("/exit", text)
        self.assertIn("claude --resume " + SESSION, text)

    def test_says_why_it_cannot(self):
        for environ, pid, words in (({}, 50, "inside a Claude Code session"),
                                    ({"CLAUDE_CODE_SESSION_ID": "x; rm"}, 50, "inside a Claude Code session"),
                                    ({"CLAUDE_CODE_SESSION_ID": SESSION, "CLAUDE_CONFIG_DIR": "/home/sam/.claude-b"}, 50, "another Claude Code profile"),
                                    (None, 60, "could not find")):
            code, text, client = self.run_it(environ=environ, pid=pid)
            self.assertEqual((code, client.paths), (1, []))
            self.assertIn(words, text)
        self.assertEqual(self.run_it(environ={"CLAUDE_CODE_SESSION_ID": SESSION, "CLAUDE_CONFIG_DIR": "/home/sam/.claude"})[0], 0)
        refused = local.HttpError(409, json.dumps({"error": {"message": "Outside the folders."}}).encode())
        self.assertIn("Outside the folders.", self.run_it(Client(refused))[1])
        self.assertEqual(self.run_it(Client(local.Unreachable("no gateway")))[0], 1)

    def test_a_codex_session_is_handed_over_too(self):
        table = {50: (40, "chintu-desktop"), 40: (30, "codex"), 30: (20, "node"), 20: (1, "bash")}
        lines, client = [], Client()
        environ = {"CODEX_THREAD_ID": SESSION}
        self.assertEqual(control.run(client, environ, table, 50, "/home/sam", lines.append, lines.append), 0)
        self.assertEqual(client.paths, ["/local/handover/%s?pid=40&provider=codex" % SESSION])
        self.assertIn("codex resume " + SESSION, lines[-1])
        environ["CODEX_HOME"] = "/home/sam/.codex-b"
        self.assertEqual(control.run(client, environ, table, 50, "/home/sam", lines.append, lines.append), 1)
        self.assertIn("another Codex profile", lines[-1])

    def test_the_skill_is_written_and_never_replaces_another(self):
        with tempfile.TemporaryDirectory() as home:
            path, resume = control.install("/Applications/My Chintu.app/x", home)
            self.assertIn("!`'/Applications/My Chintu.app/x' resume --in-claude $ARGUMENTS`", resume.read_text())
            self.assertIn("!`'/Applications/My Chintu.app/x' control`", path.read_text())
            control.install("/usr/bin/chintu-desktop", home)
            self.assertIn("!`/usr/bin/chintu-desktop control`", path.read_text())
            path.write_text("mine")
            with self.assertRaises(ValueError):
                control.install("/usr/bin/chintu-desktop", home)
            self.assertEqual(Path(path).read_text(), "mine")

    def test_nothing_is_written_when_one_of_the_two_files_is_not_ours(self):
        with tempfile.TemporaryDirectory() as home:
            path = control.skill_path(home, "chintu-resume")
            path.parent.mkdir(parents=True)
            path.write_text("mine")
            with self.assertRaises(ValueError):
                control.install("/usr/bin/chintu-desktop", home)
            self.assertFalse(control.skill_path(home).exists())


def chat(number, title, path="/srv/app", state="idle"):
    return {"conversation_id": "c%d" % number, "title": title, "project_id": "home", "path": path,
            "updated_at": "2026-12-24T13:39:45.069888Z", "session_id": SESSION, "state": state}


class ChatClient:
    def __init__(self, chats, error=None):
        self.chats, self.error, self.paths = chats, error, []

    def get_json(self, path):
        return {"conversations": self.chats}

    def post_json(self, path):
        self.paths.append(path)
        if self.error:
            raise self.error
        return {"session_id": SESSION, "path": "/srv/app", "title": "x"}


class ResumeTests(unittest.TestCase):
    CHATS = [chat(1, "Fix the build"), chat(2, "Fix the \x1b[2Jdocs", "/srv/docs", "working")]

    def run_it(self, words="", answer=None, error=None, chats=None, **options):
        client, lines, started = ChatClient(self.CHATS if chats is None else chats, error), [], []
        code = control.resume(client, words, environ=options.pop("environ", {}), home="/home/sam", out=lines.append,
                              err=lines.append, ask=(lambda _: answer) if answer is not None else None,
                              launch=lambda *call: started.append(call), table=TABLE, pid=50, **options)
        return code, "\n".join(lines), client.paths, started

    def test_lists_asks_and_opens_the_chosen_chat(self):
        code, text, paths, started = self.run_it(answer="1")
        self.assertEqual((code, paths), (0, ["/local/conversations/c1/resume?pid=50"]))
        self.assertEqual(started, [("/srv/app", ["claude", "--resume", SESSION])])
        self.assertIn("1. ", text)
        self.assertIn("still working", text)
        self.assertNotIn("\x1b", text)
        self.assertEqual(self.run_it(answer="")[2:], ([], []))

    def test_opens_by_title_and_refuses_what_is_not_clear(self):
        self.assertEqual(len(self.run_it("BUILD")[3]), 1)
        for words in ("fix", "nothing like it", "0", "3"):
            code, _, paths, started = self.run_it(words)
            self.assertEqual((code, paths, started), (1, [], []), words)
        self.assertEqual(self.run_it("1", chats=[])[0], 1)

    def test_a_copy_leaves_the_phone_chat_alone(self):
        _, _, paths, started = self.run_it("1", copy=True)
        self.assertEqual((paths, started[0][1][-1]), ([], "--fork-session"))

    def test_a_codex_chat_opens_in_codex(self):
        chats = [{**chat(1, "Fix the build"), "provider": "codex"}]
        self.assertEqual(self.run_it("1", chats=chats)[3], [("/srv/app", ["codex", "--no-daemon", "resume", SESSION])])
        self.assertEqual(self.run_it("1", chats=chats, copy=True)[3], [("/srv/app", ["codex", "--no-daemon", "fork", SESSION])])
        self.assertIn("chintu-desktop resume 1", self.run_it("1", chats=chats, in_claude=True, cwd="/srv/app")[1])
        self.assertIn("Codex", self.run_it(answer="", chats=chats)[1])

    def test_a_refusal_opens_nothing(self):
        refused = local.HttpError(409, json.dumps({"error": {"message": "Still working."}}).encode())
        code, text, _, started = self.run_it("1", error=refused)
        self.assertEqual((code, started), (1, []))
        self.assertIn("Still working.", text)

    def test_inside_claude_the_owner_types_resume(self):
        code, text, paths, started = self.run_it("1", in_claude=True, cwd="/srv/app")
        self.assertEqual((code, paths, started), (0, ["/local/conversations/c1/resume?pid=30"], []))
        self.assertIn("/resume " + SESSION, text)
        self.assertIn("/chintu-resume and a number", self.run_it(in_claude=True)[1])

    def test_inside_claude_another_folder_or_profile_needs_a_new_start(self):
        for options in ({"cwd": "/srv/other"}, {"cwd": "/srv/app", "environ": {"CLAUDE_CONFIG_DIR": "/home/sam/.claude-b"}}):
            code, text, paths, _ = self.run_it("1", in_claude=True, **options)
            self.assertEqual((code, paths), (0, []))
            self.assertIn("chintu-desktop resume 1", text)


if __name__ == "__main__":
    unittest.main()

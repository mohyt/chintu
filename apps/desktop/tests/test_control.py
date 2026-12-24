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
                                    ({"CLAUDE_CODE_SESSION_ID": SESSION, "CLAUDE_CONFIG_DIR": "/home/sam/.claude-b"}, 50, "another Claude profile"),
                                    (None, 60, "could not find")):
            code, text, client = self.run_it(environ=environ, pid=pid)
            self.assertEqual((code, client.paths), (1, []))
            self.assertIn(words, text)
        self.assertEqual(self.run_it(environ={"CLAUDE_CODE_SESSION_ID": SESSION, "CLAUDE_CONFIG_DIR": "/home/sam/.claude"})[0], 0)
        refused = local.HttpError(409, json.dumps({"error": {"message": "Outside the folders."}}).encode())
        self.assertIn("Outside the folders.", self.run_it(Client(refused))[1])
        self.assertEqual(self.run_it(Client(local.Unreachable("no gateway")))[0], 1)

    def test_the_skill_is_written_and_never_replaces_another(self):
        with tempfile.TemporaryDirectory() as home:
            path = control.install("/Applications/My Chintu.app/x", home)
            self.assertIn("!`'/Applications/My Chintu.app/x' control`", path.read_text())
            control.install("/usr/bin/chintu-desktop", home)
            self.assertIn("!`/usr/bin/chintu-desktop control`", path.read_text())
            path.write_text("mine")
            with self.assertRaises(ValueError):
                control.install("/usr/bin/chintu-desktop", home)
            self.assertEqual(Path(path).read_text(), "mine")


if __name__ == "__main__":
    unittest.main()

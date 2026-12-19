import asyncio
import os
import tempfile
import types
import unittest
from pathlib import Path

from chintu_adapters import routine
from chintu_adapters.routine import RoutineSpec, connector_allowed, decide


class RoutineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        for name in ("lane", "inbox", "private"):
            (self.base / name).mkdir()

    def spec(self, agent="claude", **kwargs):
        return RoutineSpec(agent, "Do it", self.base / "lane", read=(self.base / "inbox",), **kwargs)

    def allowed(self, tool, spec=None, **tool_input):
        return decide(spec or self.spec(), tool, tool_input)[0]

    def test_files(self):
        self.assertTrue(self.allowed("Read", file_path=str(self.base / "inbox/a.md")))
        self.assertTrue(self.allowed("Write", file_path="items/a.md"))
        self.assertTrue(self.allowed("Grep", pattern="x"))
        self.assertFalse(self.allowed("Read", file_path=str(self.base / "private/a.md")))
        self.assertFalse(self.allowed("Write", file_path=str(self.base / "inbox/a.md")))
        self.assertFalse(self.allowed("Write", file_path="items/a.sh"))
        self.assertFalse(self.allowed("Write", file_path="../private/a.md"))
        self.assertFalse(self.allowed("Glob", pattern="../private/*"))
        os.symlink(self.base / "private", self.base / "lane/link")
        self.assertFalse(self.allowed("Read", file_path="link/a.md"))
        for tool in ("Bash", "WebFetch", "Agent", "WebSearch", "NotebookEdit"):
            self.assertFalse(self.allowed(tool, command="ls", url="https://example.com"))
        self.assertTrue(self.allowed("WebSearch", self.spec(web_search=True), query="news"))

    def test_connectors_only_read(self):
        for name in ("mcp__claude_ai_Gmail__search_threads", "mcp__claude_ai_Gmail__get_thread",
                     "mcp__claude_ai_Gmail__list_drafts"):
            self.assertTrue(connector_allowed(name, ("gmail",)), name)
        self.assertTrue(connector_allowed("mcp__Atlassian__searchJiraIssuesUsingJql", ("atlassian",)))
        self.assertTrue(connector_allowed("mcp__claude_ai_Google_Calendar__list_events", ("google_calendar",)))
        for name in ("mcp__claude_ai_Gmail__send_message", "mcp__claude_ai_Gmail__create_draft",
                     "mcp__claude_ai_Gmail__get_and_delete", "mcp__claude_ai_Gmail__mystery",
                     "mcp__claude_ai_Slack__search_messages", "mcp__Atlassian__transitionJiraIssue", "gmail__get"):
            self.assertFalse(connector_allowed(name, ("gmail",)), name)

    def test_web_and_connectors_never_mix(self):
        with self.assertRaises(ValueError):
            self.spec(web_search=True, connectors=("gmail",))

    def test_codex_command(self):
        argv = routine.codex_argv(self.spec("codex", model="m"))
        self.assertIn("--strict-config", argv)
        self.assertEqual(argv[argv.index("--sandbox") + 1], "workspace-write")
        self.assertIn('web_search="disabled"', argv)
        self.assertIn("apps._default.destructive_enabled=false", argv)
        self.assertEqual(argv[argv.index("--disable") + 1], "apps")
        self.assertNotIn("Do it", argv)
        self.assertNotIn("--disable", routine.codex_argv(self.spec("codex", connectors=("gmail",))))

    def fake_codex(self, script):
        path = self.base / "codex"
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)
        return str(path)

    def test_codex_run(self):
        good = self.fake_codex('cat >/dev/null\necho \'{"type":"item.completed","item":{"type":"agent_message","text":"done"}}\'\n'
                               'echo \'{"type":"turn.completed"}\'\n')
        outcome = routine.run(self.spec("codex", executable=good))
        self.assertEqual((outcome.text, outcome.error), ("done", None))
        outcome = routine.run(self.spec("codex", executable=self.fake_codex("cat >/dev/null\nexit 3\n")))
        self.assertIn("exit code 3", outcome.error)
        slow = self.fake_codex("exec sleep 20\n")
        self.assertIn("Stopped after", routine.run(self.spec("codex", executable=slow, timeout_seconds=0.3)).error)

    def test_claude_run_uses_the_hook(self):
        seen = {}

        class Result:
            is_error, subtype, result = False, "success", '{"result": "ok"}'

        class Client:
            def __init__(self, options):
                seen["options"] = options

            async def connect(self): pass
            async def query(self, text): seen["prompt"] = text
            async def disconnect(self): seen["closed"] = True

            async def receive_response(self):
                hook = seen["options"].hooks["PreToolUse"][0].hooks[0]
                answer = await hook({"tool_name": "Bash", "tool_input": {"command": "ls"}}, None, None)
                seen["bash"] = answer["hookSpecificOutput"]["permissionDecision"]
                yield Result()

        sdk = types.SimpleNamespace(
            ClaudeAgentOptions=lambda **kw: types.SimpleNamespace(**kw), HookMatcher=lambda hooks: types.SimpleNamespace(hooks=hooks),
            ResultMessage=Result, ClaudeSDKClient=Client, PermissionResultDeny=lambda message: message)
        outcome = asyncio.run(routine.run_async(self.spec(), sdk))
        self.assertEqual((outcome.error, outcome.refused, seen["bash"], seen["closed"]), (None, ["Bash"], "deny", True))
        self.assertEqual((seen["options"].permission_mode, seen["options"].setting_sources), ("dontAsk", []))


if __name__ == "__main__":
    unittest.main()

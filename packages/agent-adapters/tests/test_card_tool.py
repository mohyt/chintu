"""The create_card tool: present only with a card sink, allowed in every profile, able only to call the sink."""

from pathlib import Path
import tempfile
import threading
import unittest

from chintu_adapters import ClaudeAgentAdapter, TaskCommand
from chintu_adapters.agent_sdk import CARD_HINT, card_handler
from chintu_adapters.confinement import CARD_TOOL, decide, workspace_hook

import fake_agent_sdk as fake

PROFILES = ("inspect", "develop", "desktop")


class CardToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.executable = self.root / "claude"
        self.executable.write_text("#!/bin/sh\nexit 0\n")
        self.executable.chmod(0o700)
        self.calls = []

    def sink(self, task_id, request):
        self.calls.append((task_id, request, threading.current_thread()))
        if request.get("label") == "nope":
            raise ValueError("Unknown label nope.")
        return {"card_id": "c1", "title": request["title"], "label": request["label"], "status": "waiting"}

    def adapter(self, **kwargs):
        return ClaudeAgentAdapter(str(self.executable), sdk=fake, sandbox=True, profiles=PROFILES, **kwargs)

    def options(self, adapter, profile):
        command = TaskCommand("task-7", "attempt", str(self.root), "hello", execution_profile=profile)
        return adapter.build_options(command, self.root).kwargs

    def test_without_a_sink_nothing_changes(self):
        adapter = self.adapter()
        for profile in PROFILES:
            with self.subTest(profile=profile):
                options = self.options(adapter, profile)
                self.assertNotIn("mcp_servers", options)
                self.assertEqual(options["allowed_tools"], [])
                self.assertNotIn(CARD_HINT.strip(), options["system_prompt"]["append"])

    def test_with_a_sink_every_profile_gets_the_one_tool(self):
        adapter = self.adapter(card_sink=self.sink)
        for profile in PROFILES:
            with self.subTest(profile=profile):
                options = self.options(adapter, profile)
                self.assertEqual(list(options["mcp_servers"]), ["chintu"])
                server = options["mcp_servers"]["chintu"]
                self.assertEqual(server["name"], "chintu")
                self.assertEqual([tool.name for tool in server["instance"]], ["create_card"])
                schema = server["instance"][0].input_schema
                self.assertEqual(schema["required"], ["title", "label"])
                self.assertEqual(set(schema["properties"]), {"title", "label", "fields", "assign_to_agent", "due"})
                # Exactly the card tool is allowed; nothing else is widened.
                self.assertEqual(options["allowed_tools"], [CARD_TOOL])
                self.assertEqual(CARD_TOOL, "mcp__chintu__create_card")
                self.assertTrue(options["system_prompt"]["append"].endswith(CARD_HINT))
        inspect = self.options(adapter, "inspect")
        self.assertEqual(inspect["tools"], ["Read", "Glob", "Grep"])

    def test_the_hint_is_there_without_a_persona(self):
        options = self.options(self.adapter(card_sink=self.sink, persona=None), "inspect")
        self.assertEqual(options["system_prompt"]["append"], CARD_HINT.strip())
        self.assertNotIn("system_prompt", self.options(self.adapter(persona=None), "inspect"))

    async def test_the_hook_lets_the_card_tool_through_only_when_it_is_present(self):
        for profile in ("inspect", "develop"):
            with self.subTest(profile=profile):
                allowed, _ = decide(self.root, profile, CARD_TOOL, {"title": "x", "label": "task"},
                                    extra_tools=(CARD_TOOL,))
                self.assertTrue(allowed)
                # Without the sink the name is just another unlisted tool.
                self.assertFalse(decide(self.root, profile, CARD_TOOL, {"title": "x", "label": "task"})[0])
                # The exception names one tool only: other MCP tools stay refused.
                self.assertFalse(decide(self.root, profile, "mcp__chintu__other", {}, extra_tools=(CARD_TOOL,))[0])
                hook = workspace_hook(self.root, profile, extra_tools=(CARD_TOOL,))
                answer = await hook({"tool_name": CARD_TOOL, "tool_input": {"title": "/etc/passwd", "label": "task"}},
                                    "id", None)
                self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "allow")
        adapter = self.adapter(card_sink=self.sink)
        for profile in ("inspect", "develop"):
            hook = self.options(adapter, profile)["hooks"]["PreToolUse"][0].hooks[0]
            answer = await hook({"tool_name": CARD_TOOL, "tool_input": {"title": "x", "label": "task"}}, "id", None)
            self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "allow")
            refused = await hook({"tool_name": "Write", "tool_input": {"file_path": "/etc/x"}}, "id", None)
            self.assertEqual(refused["hookSpecificOutput"]["permissionDecision"], "deny")

    async def test_the_handler_calls_the_sink_and_reads_the_card_back(self):
        adapter = self.adapter(card_sink=self.sink)
        handler = self.options(adapter, "develop")["mcp_servers"]["chintu"]["instance"][0].handler
        reply = await handler({"title": "Review the api repo", "label": "code-review",
                               "fields": {"repos": ["example-org/api"]}, "assign_to_agent": True, "due": "2027-01-04"})
        task_id, request, thread = self.calls[-1]
        self.assertEqual(task_id, "task-7")
        self.assertEqual(request, {"title": "Review the api repo", "label": "code-review",
                                   "fields": {"repos": ["example-org/api"]}, "assign_to_agent": True, "due": "2027-01-04"})
        self.assertIsNot(thread, threading.main_thread())
        self.assertNotIn("is_error", reply)
        text = reply["content"][0]["text"]
        self.assertIn("Review the api repo", text)
        self.assertIn("code-review", text)
        self.assertIn("confirms it on the phone", text)
        # Optional arguments the model left out are not invented.
        await handler({"title": "Call the plumber", "label": "task"})
        self.assertEqual(self.calls[-1][1], {"title": "Call the plumber", "label": "task"})

    async def test_a_refused_request_becomes_an_error_result(self):
        reply = await card_handler(self.sink, "task-8")({"title": "x", "label": "nope"})
        self.assertTrue(reply["is_error"])
        self.assertIn("Unknown label nope.", reply["content"][0]["text"])

        def broken(task_id, request):
            raise RuntimeError("database at a private path is locked")

        reply = await card_handler(broken, "task-8")({"title": "x", "label": "task"})
        self.assertTrue(reply["is_error"])
        self.assertNotIn("private path", reply["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()

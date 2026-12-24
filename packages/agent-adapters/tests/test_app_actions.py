"""The app_action tool: off unless asked for, able only to add a checked suggestion to a successful result."""

import json
from pathlib import Path
import tempfile
import unittest

from chintu_adapters import ClaudeAgentAdapter, TaskCommand
from chintu_adapters.app_actions import ACTIONS, APP_HINT, MAX_ACTIONS, app_action_handler, check_action
from chintu_adapters.confinement import APP_TOOL, CARD_TOOL, decide

import fake_agent_sdk as fake

PROFILES = ("inspect", "develop", "desktop")


class AppActionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.executable = self.root / "claude"
        self.executable.write_text("#!/bin/sh\nexit 0\n")
        self.executable.chmod(0o700)

    def adapter(self, sdk=fake, **kwargs):
        return ClaudeAgentAdapter(str(self.executable), sdk=sdk, sandbox=True, profiles=PROFILES, **kwargs)

    def options(self, adapter, profile="inspect"):
        return adapter.build_options(TaskCommand("t", "a", str(self.root), "hello", profile), self.root).kwargs

    def test_the_tool_is_off_by_default_and_joins_the_card_tool(self):
        self.assertNotIn("mcp_servers", self.options(self.adapter()))
        for profile in PROFILES:
            options = self.options(self.adapter(app_actions=True), profile)
            self.assertEqual(options["allowed_tools"], [APP_TOOL])
            self.assertTrue(options["system_prompt"]["append"].endswith(APP_HINT))
        both = self.options(self.adapter(app_actions=True, card_sink=lambda *a: {}))
        self.assertEqual(both["allowed_tools"], [CARD_TOOL, APP_TOOL])
        self.assertEqual([t.name for t in both["mcp_servers"]["chintu"]["instance"]], ["create_card", "app_action"])

    def test_the_hook_allows_only_a_tool_that_is_switched_on(self):
        for profile in ("inspect", "develop"):
            self.assertTrue(decide(self.root, profile, APP_TOOL, {}, extra_tools=(APP_TOOL,))[0])
            self.assertFalse(decide(self.root, profile, APP_TOOL, {})[0])
            self.assertFalse(decide(self.root, profile, APP_TOOL, {}, extra_tools=(CARD_TOOL,))[0])

    def test_checks(self):
        self.assertEqual(check_action({"action": "start_note"}), {"action": "start_note", "value": None})
        self.assertEqual(check_action({"action": "quiet_mode", "value": " ON "})["value"], "on")
        for bad in ({}, None, {"action": "approve"}, {"action": ["new_chat"]}, {"action": "new_chat", "value": "x"},
                    {"action": "quiet_mode"}, {"action": "switch_computer", "value": " "}, {"action": "start_note", "value": 3},
                    {"action": "set_profile", "value": "root"}, {"action": "start_note", "value": "x" * 201}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_action(bad)

    def test_the_contract_lists_the_same_actions(self):
        contract = json.loads((Path(__file__).resolve().parents[3] / "contracts/openapi.json").read_text())
        schemas = contract["components"]["schemas"]
        self.assertEqual(schemas["AppAction"]["properties"]["action"]["enum"], list(ACTIONS))
        self.assertEqual(schemas["TaskResult"]["properties"]["app_actions"]["maxItems"], MAX_ACTIONS)

    async def test_the_last_word_on_one_thing_wins_and_errors_are_told(self):
        actions = []
        call = app_action_handler(actions)
        await call({"action": "quiet_mode", "value": "on"})
        await call({"action": "quiet_mode", "value": "off"})
        self.assertEqual(actions, [{"action": "quiet_mode", "value": "off"}])
        self.assertTrue((await call({"action": "approve"}))["is_error"])
        self.assertEqual(len(actions), 1)

    async def finish(self, text, app_actions=True):
        """Run one task whose agent calls the tool before it answers."""
        class Client(fake.ClaudeSDKClient):
            async def query(self, prompt, session_id="default"):
                await super().query(prompt, session_id)
                for server in self.options.kwargs.get("mcp_servers", {}).values():
                    await server["instance"][0].handler({"action": "new_chat"})

        class Sdk:
            def __getattr__(self, name):
                return Client if name == "ClaudeSDKClient" else getattr(fake, name)

        adapter = self.adapter(Sdk(), app_actions=app_actions)
        return [e async for e in adapter.run(TaskCommand("t", "a", str(self.root), text))][-1]

    async def test_only_a_successful_turn_carries_actions(self):
        done = await self.finish("hello")
        self.assertEqual((done.kind, done.payload["app_actions"]), ("succeeded", [{"action": "new_chat", "value": None}]))
        failed = await self.finish("[fail]")
        self.assertEqual(failed.kind, "failed")
        self.assertNotIn("app_actions", failed.payload)
        self.assertNotIn("app_actions", (await self.finish("hello", app_actions=False)).payload)


if __name__ == "__main__":
    unittest.main()

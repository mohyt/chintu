"""More than one agent on one computer: each task goes to its own, and one that cannot run is left out."""

import json
import unittest
from unittest.mock import patch

import isolated  # noqa: F401 - never the owner's own vault
from chintu_adapters import ScriptedAdapter
from chintu_adapters.readiness import ReadinessError
from chintu_gateway import agent_setup, create_app
from chintu_gateway.config import load_config

from test_operator_config import OperatorConfigTests as Config


class SeveralAgentsTests(unittest.TestCase):
    setUp, load, client, submit, wait = Config.setUp, Config.load, Config.client, Config.submit, Config.wait

    def enable(self, **extra):
        self.value["runtimes"]["codex"].update(enabled=True, login_method="subscription", evidence=self.evidence, **extra)
        return self.load()

    def test_each_task_goes_to_its_own_agent(self):
        config = self.enable(models=["gpt-a"])
        app = create_app(config.settings, adapter=ScriptedAdapter(), others=config.others("scripted"))
        client, headers = self.client(app)
        found = {p["provider"]: p for p in client.get("/api/v1/capabilities", headers=headers).json()["providers"]}
        self.assertEqual([name for name, p in found.items() if p["available"]], ["scripted", "codex"], "the main one first")
        self.assertEqual(found["codex"]["models"], ["gpt-a"])
        mine = self.submit(client, headers, "for codex")["task"]["task_id"]
        other = self.submit(client, headers, "for the main one", provider="scripted", profile="inspect")["task"]["task_id"]
        self.assertIn("for codex", self.wait(app, mine, "succeeded")["result"]["summary"])
        self.assertIn("Scripted reply", self.wait(app, other, "succeeded")["result"]["summary"])
        self.submit(client, headers, "x", expected=501, provider="claude")
        tools = "/api/v1/tools?project_id=local&execution_profile=develop&provider="
        self.assertEqual(client.get(tools + "codex", headers=headers).json()["provider"], "codex")
        self.assertEqual(client.get(tools + "claude", headers=headers).status_code, 501)

    def test_a_running_task_of_the_second_agent_can_be_stopped(self):
        config = self.enable()
        others = config.others("scripted")
        others[0][0].stop_seconds = .05
        app = create_app(config.settings, adapter=ScriptedAdapter(), others=others)
        client, headers = self.client(app)
        task = self.submit(client, headers, "[hang]")["task"]["task_id"]
        self.wait(app, task, "running")
        client.post("/api/v1/tasks/%s/cancel" % task, headers=headers, json={"message_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"})
        self.wait(app, task, "cancelled")

    def test_an_agent_that_cannot_run_is_left_out(self):
        self.evidence["confinement_verified"] = False
        with self.assertLogs("chintu", "WARNING") as logs:
            self.assertEqual(self.enable().others("claude-agent"), [])
        self.assertIn("codex", logs.output[0])

    def test_an_agent_that_cannot_go_on_joins_squads_but_holds_no_chat(self):
        self.evidence.update(continuation_verified=False, execution_profiles=["inspect"])
        config = self.enable()
        app = create_app(config.settings, adapter=ScriptedAdapter(), others=config.others("scripted"))
        client, headers = self.client(app)
        body = {"conversation_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "project_id": "local", "provider": "codex", "execution_profile": "inspect"}
        self.assertEqual(client.post("/api/v1/conversations", headers=headers, json=body).status_code, 501)
        self.submit(client, headers, "one question", profile="inspect")

    def test_grok_is_switched_on_to_read_only(self):
        said = []

        async def check(executable, private, say):
            return {"passed": True, "runtime_version": "2.0.31", "login_method": "subscription"}

        self.load()
        with patch("shutil.which", return_value=str(self.runtime)):
            self.assertEqual(agent_setup.main("grok", "on", load_config(self.config_path), self.config_path, say=said.append, check=check), 0)
        runtime = json.loads(self.config_path.read_text())["runtimes"]["grok"]
        self.assertEqual((runtime["enabled"], runtime["evidence"]["execution_profiles"]), (True, ["inspect"]))
        self.assertIn("Grok is on", said[-1])

    def setup_codex(self, action, report=None, fails=None):
        said = []

        async def check(executable, private, say):
            if fails:
                raise fails
            return report

        self.load()
        with patch("shutil.which", return_value=str(self.runtime)):
            code = agent_setup.main("codex", action, load_config(self.config_path), self.config_path, ["gpt-a"], say=said.append, check=check)
        return code, "\n".join(said), json.loads(self.config_path.read_text())["runtimes"]["codex"]

    def test_the_owner_turns_codex_on_only_after_a_passed_check(self):
        before = json.loads(json.dumps(self.value["runtimes"]["codex"]))
        report = {"passed": False, "runtime_version": "1.2.3", "login_method": "subscription"}
        self.assertEqual(self.setup_codex("on", report)[::2], (1, before))
        self.assertEqual(self.setup_codex("on", fails=ReadinessError("Codex is not signed in"))[::2], (1, before))
        code, _, runtime = self.setup_codex("on", {**report, "passed": True})
        self.assertEqual((code, runtime["enabled"], runtime["models"], runtime["evidence"]["version"]), (0, True, ["gpt-a"], "1.2.3"))
        self.assertEqual(len(load_config(self.config_path).others("claude-agent")), 1)
        self.value["runtimes"]["codex"] = runtime
        self.assertFalse(self.setup_codex("off")[2]["enabled"])


if __name__ == "__main__":
    unittest.main()

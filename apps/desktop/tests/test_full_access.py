"""The per-computer Full access switch: pure config edits, the atomic file update and the CLI."""

import contextlib
import copy
import importlib.util
import io
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import isolated  # noqa: F401 - never the owner's home folder
from chintu_desktop import app as desktop_app
from chintu_desktop import full_access
from chintu_desktop.layout import Layout, default_config

REPO_ROOT = Path(__file__).resolve().parents[3]


def _config(project_profiles=(("inspect", "develop"),), agent_profiles=("inspect", "develop")):
    config = default_config(Layout("installed", Path("/data"), ("/venv/bin/chintu-gateway",), None))
    config["projects"] = [{"project_id": "p%d" % index, "display_name": "Project %d" % index,
                           "path": "/work/p%d" % index, "execution_profiles": list(profiles)}
                          for index, profiles in enumerate(project_profiles)]
    config["runtimes"]["claude-agent"]["profiles"] = list(agent_profiles)
    return config


class PureFunctionTests(unittest.TestCase):
    def test_on_adds_desktop_everywhere_in_order(self):
        config = _config(project_profiles=[["develop", "inspect"], ["inspect"]])
        self.assertFalse(full_access.status(config))
        result = full_access.apply(config, True)
        self.assertTrue(full_access.status(result))
        self.assertEqual(result["runtimes"]["claude-agent"]["profiles"], ["inspect", "develop", "desktop"])
        self.assertEqual([p["execution_profiles"] for p in result["projects"]],
                         [["inspect", "develop", "desktop"], ["inspect", "desktop"]])

    def test_input_is_not_mutated_and_other_keys_are_kept(self):
        config = _config()
        config["notes_dir"] = "~/Notes"
        config["runtimes"]["claude-agent"]["persona"] = "Chintu"
        config["runtimes"]["claude-agent"]["models"] = ["claude-opus-5-5"]
        config["extra"] = {"keep": [1, 2]}
        before = copy.deepcopy(config)
        result = full_access.apply(config, True)
        self.assertEqual(config, before)
        for key in ("version", "database", "queue_limit", "token_ttl_days", "notes_dir", "extra"):
            self.assertEqual(result[key], before[key])
        self.assertEqual(result["runtimes"]["claude"], before["runtimes"]["claude"])
        agent, old = result["runtimes"]["claude-agent"], before["runtimes"]["claude-agent"]
        self.assertEqual({k: v for k, v in agent.items() if k != "profiles"},
                         {k: v for k, v in old.items() if k != "profiles"})
        self.assertEqual([{k: v for k, v in p.items() if k != "execution_profiles"} for p in result["projects"]],
                         [{k: v for k, v in p.items() if k != "execution_profiles"} for p in before["projects"]])

    def test_on_and_off_are_idempotent_and_round_trip(self):
        config = _config(project_profiles=[["inspect", "develop"], ["inspect"]])
        on = full_access.apply(config, True)
        self.assertEqual(full_access.apply(on, True), on)
        off = full_access.apply(on, False)
        self.assertEqual(off, config)
        self.assertEqual(full_access.apply(off, False), off)
        self.assertFalse(full_access.status(off))

    def test_off_never_leaves_an_empty_profile_list(self):
        config = _config(project_profiles=[["desktop"]], agent_profiles=["desktop"])
        self.assertTrue(full_access.status(config))
        off = full_access.apply(config, False)
        self.assertEqual(off["runtimes"]["claude-agent"]["profiles"], ["inspect"])
        self.assertEqual(off["projects"][0]["execution_profiles"], ["inspect"])
        self.assertFalse(full_access.status(off))

    def test_status_needs_the_runtime_and_every_project(self):
        self.assertFalse(full_access.status(_config(project_profiles=[["inspect", "desktop"]])))
        self.assertFalse(full_access.status(_config(project_profiles=[["inspect", "desktop"], ["inspect"]],
                                                    agent_profiles=["inspect", "desktop"])))
        self.assertFalse(full_access.status({}))
        self.assertFalse(full_access.status([]))

    def test_config_without_agent_runtime_is_refused(self):
        with self.assertRaises(ValueError):
            full_access.apply({"version": 1, "runtimes": {}, "projects": []}, True)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "gateway.local.json"

    def test_update_writes_atomically_with_mode_0600(self):
        self.path.write_text(json.dumps(_config()))
        self.path.chmod(0o644)
        self.assertTrue(full_access.update_file(self.path, True))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertTrue(full_access.read_status(self.path))
        self.assertFalse(full_access.update_file(self.path, True))  # already on: nothing rewritten
        self.assertTrue(full_access.update_file(self.path, False))
        self.assertFalse(full_access.read_status(self.path))
        self.assertEqual(json.loads(self.path.read_text()), _config())
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["gateway.local.json"])

    def test_bad_json_is_refused_and_left_alone(self):
        for text in ("{not json", "[1, 2]"):
            self.path.write_text(text)
            with self.subTest(text=text), self.assertRaises(ValueError):
                full_access.update_file(self.path, True)
            self.assertEqual(self.path.read_text(), text)
            self.assertFalse(full_access.read_status(self.path))
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["gateway.local.json"])

    def test_missing_file_reads_as_off(self):
        self.assertFalse(full_access.read_status(self.path))
        with self.assertRaises(OSError):
            full_access.update_file(self.path, True)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "data"
        self.layout = Layout("installed", self.home, ("/venv/bin/chintu-gateway",), None)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = desktop_app.main(["--home", str(self.home), "--port", "1", *argv])
        return code, out.getvalue(), err.getvalue()

    def test_parser_accepts_on_off_status_and_shared_options(self):
        parser = desktop_app.build_parser()
        for action in ("on", "off", "status"):
            args = parser.parse_args(["full-access", action])
            self.assertEqual((args.command, args.action), ("full-access", action))
        args = parser.parse_args(["full-access", "on", "--home", "/data", "--port", "8790"])
        self.assertEqual((args.action, args.home, args.port), ("on", Path("/data"), 8790))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["full-access", "maybe"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["full-access"])

    def test_on_status_off_through_main(self):
        with patch.object(desktop_app.Layout, "detect", return_value=self.layout):
            self.assertEqual(self.run_cli("full-access", "status")[:2], (0, "off\n"))
            code, out, _ = self.run_cli("full-access", "on")
            self.assertEqual(code, 0)
            self.assertEqual(out.splitlines()[0], "Warning: " + full_access.WARNING)
            self.assertIn("Full access is now on", out)
            self.assertIn("applies when the gateway next starts", out)
            self.assertEqual(stat.S_IMODE(self.layout.config.stat().st_mode), 0o600)
            self.assertEqual(self.run_cli("full-access", "status")[1], "on\n")
            self.assertIn("already on", self.run_cli("full-access", "on")[1])
            code, out, _ = self.run_cli("full-access", "off")
            self.assertNotIn("Warning", out)
            self.assertIn("Full access is now off", out)
            self.assertEqual(self.run_cli("full-access", "status")[1], "off\n")

    def test_listening_gateway_gets_the_restart_hint(self):
        out = []
        with patch.object(desktop_app.daemon, "port_is_listening", return_value=True):
            self.assertEqual(desktop_app._full_access(self.layout, "on", 8765, out=out.append), 0)
        self.assertIn("restarts the gateway it manages", out[-1])

    def test_bad_config_fails_without_writing(self):
        self.layout.ensure_home()
        self.layout.config.write_text("{oops")
        err = []
        self.assertEqual(desktop_app._full_access(self.layout, "on", 1, out=lambda line: None, err=err.append), 1)
        self.assertIn("not valid JSON", err[0])
        self.assertEqual(self.layout.config.read_text(), "{oops")

    def test_checkout_without_config_is_an_error(self):
        with tempfile.TemporaryDirectory() as repo:
            layout = Layout.for_repo(repo)
            layout.home.mkdir()
            err = []
            self.assertEqual(desktop_app._full_access(layout, "on", 1, out=lambda line: None, err=err.append), 1)
            self.assertIn("no operator config", err[0])
            self.assertFalse(layout.config.exists())


@unittest.skipUnless(importlib.util.find_spec("chintu_gateway"), "the gateway package is not installed")
class GatewayAcceptsAppliedConfigTests(unittest.TestCase):
    """What the switch writes must still load in the gateway, with the desktop profile offered."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        executable = self.root / "claude"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o700)
        spec = importlib.util.spec_from_file_location(
            "fake_agent_sdk", REPO_ROOT / "packages/agent-adapters/tests/fake_agent_sdk.py")
        fake = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fake)
        patcher = patch.dict(sys.modules, {"claude_agent_sdk": fake})
        patcher.start()
        self.addCleanup(patcher.stop)
        config = _config()
        config["projects"][0]["path"] = str(self.root)
        config["runtimes"]["claude-agent"]["executable"] = str(executable)
        self.path = self.root / "gateway.local.json"
        self.path.write_text(json.dumps(config))

    def test_load_config_accepts_on_and_off(self):
        from chintu_gateway.config import load_config
        full_access.update_file(self.path, True)
        _, adapter = load_config(self.path).selected("claude-agent")
        self.assertEqual(adapter.capabilities().execution_profiles, ("inspect", "develop", "desktop"))
        full_access.update_file(self.path, False)
        _, adapter = load_config(self.path).selected("claude-agent")
        self.assertEqual(adapter.capabilities().execution_profiles, ("inspect", "develop"))


if __name__ == "__main__":
    unittest.main()

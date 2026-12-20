import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from chintu_desktop import full_access, setup_questions
from chintu_desktop.layout import Layout, data_home

from chintu_gateway.config import load_config

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi.json"


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.env = {"HOME": str(self.home)}
        patcher = mock.patch.dict("os.environ", {"HOME": str(self.home)})   # the default work folder is made there
        patcher.start()
        self.addCleanup(patcher.stop)
        self.code = self.home / "Code Work"
        self.code.mkdir()
        self.said = []

    def layout(self):
        return Layout("installed", data_home(env=self.env, platform="linux"), ("/opt/chintu/venv/bin/chintu-gateway",), CONTRACT)

    def run_setup(self, answers, **kwargs):
        """Answer the questions whose text contains each key; Enter for every other one."""
        def ask(prompt):
            for key, value in answers.items():
                if key in prompt:
                    if isinstance(value, list):
                        value = value.pop(0)
                    if isinstance(value, type):
                        raise value
                    return value
            return ""
        return setup_questions.run(self.layout(), env=self.env, ask=ask, say=self.said.append, platform="linux", **kwargs)

    def test_answers_become_a_config_the_gateway_accepts(self):
        vault, chosen, logins = self.home / "vault", self.home / "My Chintu", []
        layout = self.run_setup({"CHINTU_HOME": "~/My Chintu", "Markdown vault": "~/vault", "Folders the agent": str(self.code),
                                 "Choose": ["2"], "Full access": "y", "Days a": ["0", "90"]}, login_item=logins.append)
        self.assertEqual(layout.home, chosen)
        self.assertEqual(logins, [layout])
        self.assertTrue(vault.is_dir())
        self.assertEqual(stat.S_IMODE(layout.config.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(chosen.stat().st_mode), 0o700)
        config = json.loads(layout.config.read_text())
        self.assertNotIn("notes_dir", config)  # so the gateway uses the vault's inbox
        self.assertEqual(config["token_ttl_days"], 90)
        self.assertTrue(full_access.status(config))
        self.assertEqual([(p["project_id"], p["path"]) for p in config["projects"]], [("code-work", str(self.code))])
        load_config(layout.config, CONTRACT)
        self.assertEqual(config["vault"], str(vault))
        self.assertFalse((self.home / ".config/ataria").exists())  # nothing to keep in step
        # Found again without CHINTU_HOME, and CHINTU_HOME still wins.
        self.assertEqual(data_home(env=self.env, platform="linux"), chosen)
        self.assertEqual(data_home(env=dict(self.env, CHINTU_HOME="/else"), platform="linux"), Path("/else").resolve())

    def test_pressing_enter_keeps_the_defaults_and_full_access_off(self):
        layout = self.run_setup({"Folders the agent": str(self.code)})
        config = json.loads(layout.config.read_text())
        self.assertEqual(layout.home, self.home / "chintu")
        self.assertFalse(full_access.status(config))
        self.assertEqual(config["projects"][0]["execution_profiles"], ["inspect", "develop"])
        self.assertNotIn("notes_dir", config)
        self.assertEqual(config["vault"], "vaults/main")
        self.assertTrue((layout.home / "vaults/main").is_dir())
        self.assertFalse((layout.home / "notes").exists())
        self.assertFalse((self.home / ".config").exists())
        load_config(layout.config, CONTRACT)

    def test_a_new_install_gets_a_folder_of_its_own_and_no_internet(self):
        layout = self.run_setup({})
        config = json.loads(layout.config.read_text())
        self.assertEqual([p["path"] for p in config["projects"]], [str(self.home / "chintu" / "work")])
        self.assertTrue((self.home / "chintu" / "work").is_dir())
        self.assertNotIn("allowed_domains", config["runtimes"]["claude-agent"])
        self.run_setup({"Internet domains": ["not a domain", "github.com, *.npmjs.org"], "Folders the agent": str(self.home)})
        config = json.loads(layout.config.read_text())
        self.assertEqual(config["runtimes"]["claude-agent"]["allowed_domains"], ["github.com", "*.npmjs.org"])
        self.assertIn("Not a domain: not a domain", self.said)
        self.assertTrue(any("whole home folder" in line for line in self.said))
        load_config(layout.config, CONTRACT)

    def test_nothing_is_written_before_confirmation(self):
        for answer in ("n", EOFError, KeyboardInterrupt):
            with self.subTest(answer=answer), self.assertRaises(setup_questions.Cancelled):
                self.run_setup({"CHINTU_HOME": "~/new", "Markdown vault": "~/vault", "Folders the agent": str(self.code), "Save these": answer})
        self.assertEqual([path.name for path in self.home.iterdir()], ["Code Work"])

    def test_running_again_keeps_ids_other_settings_and_other_lines(self):
        layout = self.run_setup({"Folders the agent": str(self.code)})
        config = json.loads(layout.config.read_text())
        config["queue_limit"] = 7
        config["projects"][0].update(project_id="mine", display_name="Mine")
        layout.config.write_text(json.dumps(config))
        self.run_setup({})
        self.assertEqual(json.loads(layout.config.read_text()), config)
        env_file = self.home / ".config/ataria/data.env"
        env_file.parent.mkdir(parents=True)
        env_file.write_text("OTHER=1\nDATA_HOME=%s\n" % self.code)
        other = self.home / "other"
        other.mkdir()
        self.run_setup({"Markdown vault": str(other), "Folders the agent": "%s, %s" % (self.code, other), "Choose": ["1"]})
        saved = json.loads(layout.config.read_text())
        self.assertEqual([p["project_id"] for p in saved["projects"]], ["mine", "other"])
        self.assertEqual([p["execution_profiles"] for p in saved["projects"]], [["inspect"], ["inspect"]])
        self.assertEqual(saved["queue_limit"], 7)
        self.assertEqual((saved["vault"], env_file.read_text()), (str(other), "OTHER=1\nDATA_HOME=%s\n" % other))

    def test_a_vault_the_computer_already_has_is_suggested(self):
        env_file = self.home / ".config/ataria/data.env"
        env_file.parent.mkdir(parents=True)
        env_file.write_text("DATA_HOME='%s'\n" % self.code)
        layout = self.run_setup({})
        self.assertEqual(json.loads(layout.config.read_text())["vault"], str(self.code))
        self.assertEqual(env_file.read_text(), "DATA_HOME='%s'\n" % self.code)
        self.assertFalse((layout.home / "vaults").exists())

    def test_notes_kept_elsewhere_stay_until_the_owner_says(self):
        layout = self.run_setup({})
        config = dict(json.loads(layout.config.read_text()), notes_dir="notes")
        layout.config.write_text(json.dumps(config))
        self.run_setup({})
        self.assertEqual(json.loads(layout.config.read_text())["notes_dir"], "notes")
        self.run_setup({"Choose": ["1", "2"]})
        self.assertNotIn("notes_dir", json.loads(layout.config.read_text()))

    def test_refuses_the_home_folder_relative_paths_and_a_checkout(self):
        self.run_setup({"CHINTU_HOME": ["~", "relative", "~/ok"], "Folders the agent": ["/no/such/folder", str(self.code)]})
        self.assertEqual(data_home(env=self.env, platform="linux"), self.home / "ok")
        self.assertIn("Not a folder: /no/such/folder", self.said)
        with self.assertRaises(ValueError):
            setup_questions.run(Layout.for_repo(self.home), env=self.env, ask=lambda _: "", say=self.said.append)


if __name__ == "__main__":
    unittest.main()

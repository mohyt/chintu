import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from chintu_desktop import services

NOW = 1_800_000_000


def ran(out="", code=0):
    return lambda command: SimpleNamespace(returncode=code, stdout=out)


class CheckTests(unittest.TestCase):
    def test_systemd(self):
        timer = {"name": "vault-sync", "title": "Vault syncer", "systemd": "vault-pull.timer"}
        found = services.check(timer, ran("LoadState=loaded\nActiveState=active\nResult=success\nActiveEnterTimestamp=@1800000000\n"
                                          "LastTriggerUSec=@1800000100\n"))
        self.assertEqual((found["status"], found["managed_by"]), ("running", "you"))
        self.assertEqual((found["started_at"], found["last_run"]), (services.stamp(NOW), services.stamp(NOW + 100)))
        found = services.check(timer, ran("LoadState=loaded\nActiveState=failed\nResult=exit-code\nMainPID=0\n"))
        self.assertEqual((found["status"], found["last_error"]), ("failed", "exit-code"))
        self.assertNotIn("pid", found)
        self.assertEqual(services.check(timer, ran("LoadState=not-found\nActiveState=inactive\n"))["status"], "not installed")

        def missing(command):
            raise FileNotFoundError
        self.assertEqual(services.check(timer, missing)["status"], "unknown")

    def test_launchd_and_ports(self):
        agent = {"name": "sync", "launchd": "com.example.sync", "port": 9000}
        found = services.check(agent, ran('{\n\t"LastExitStatus" = 0;\n\t"PID" = 42;\n};'), lambda port: False)
        self.assertEqual((found["status"], found["pid"], found["last_error"]), ("running", 42, "nothing answers on port 9000"))
        self.assertEqual(services.check(agent, ran('"LastExitStatus" = 256;'), lambda port: False)["status"], "failed")
        self.assertEqual(services.check(agent, ran(code=113), lambda port: False)["status"], "not installed")
        bridge = {"name": "whatsapp", "port": 8790}
        self.assertEqual([services.check(bridge, listening=lambda port, up=up: up)["status"] for up in (True, False)], ["running", "stopped"])

    def test_only_well_named_entries_count(self):
        config = {"services": [{"name": "ok"}, {"name": "../x"}, {"name": "gateway"}, "text"]}
        self.assertEqual(services.named(config), [{"name": "ok"}])
        self.assertEqual(services.named({"services": "x"}), [])


class RegisterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder, self.now = Path(temp.name) / "services", NOW
        self.register = services.Register(self.folder, lambda: self.now)

    def test_one_file_each_rewritten_on_change_or_once_a_minute(self):
        gateway = {"name": "gateway", "title": "Chintu gateway", "status": "running", "pid": 7, "port": 8765, "last_error": None}
        self.register.write([gateway, {"name": "vault-sync", "status": "running"}])
        path = self.folder / "gateway.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        first = path.read_text()
        self.assertNotIn("last_error", first)
        self.now += 5
        self.register.write([gateway])
        self.assertEqual(path.read_text(), first)
        self.register.write([dict(gateway, status="failed", pid=None)])
        self.assertEqual(json.loads(path.read_text())["status"], "failed")
        self.now += 60
        self.register.write([gateway])                       # the syncer is not named any more
        self.assertEqual([p.name for p in self.folder.iterdir()], ["gateway.json"])

    def test_reading_says_when_nobody_checks_any_more(self):
        self.register.write([{"name": "vault-sync", "status": "running"}, {"name": "tray", "title": "Chintu tray", "status": "running", "pid": 5}])
        self.assertEqual([r["name"] for r in services.read(self.folder, NOW + 10)], ["tray", "vault-sync"])
        old = services.read(self.folder, NOW + 600)[0]
        self.assertEqual(old["status"], "unknown")
        self.assertNotIn("pid", old)
        out = io.StringIO()
        services.main(SimpleNamespace(services=self.folder), out=out)
        self.assertIn("Chintu tray", out.getvalue())
        self.assertIn("Nothing recorded", services.table([]))


if __name__ == "__main__":
    unittest.main()

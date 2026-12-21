import dataclasses
import io
import re
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from chintu_desktop import background, pairing, status
from chintu_desktop.layout import Layout


class FakeChild:
    def __init__(self, running=True, code=None):
        self.running, self._process = running, SimpleNamespace(returncode=code, pid=40)
        self.started = 0

    def child_running(self):
        return self.running

    def enabled(self):
        return True

    def start(self):
        self.started += 1
        self.running = True
        return "Started (pid 41)"


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.layout = Layout("installed", Path(temp.name) / "chintu", ("/opt/chintu/venv/bin/chintu-gateway",), None)
        self.lines, self.now = [], 1000.0
        args = SimpleNamespace(port=8765, layout=self.layout, gateway_args=None, interval=60, mono=False)
        self.app = background.Background(args, out=self.lines.append, clock=lambda: self.now)

    def test_says_each_change_once(self):
        self.app._say("one")
        self.app._say("one")
        self.app._say("two")
        self.assertEqual(self.lines, ["one", "two"])
        same = dataclasses.replace(self.app.state)
        self.app._apply_state(same)
        self.assertEqual(len(self.lines), 2)                # nothing changed: nothing said
        self.app._apply_state(dataclasses.replace(same, presence=status.Presence.AWAY))
        self.assertEqual(len(self.lines), 3)
        self.app._quiet_until = self.now + 30               # starting: "not running" waits
        self.app._apply_state(dataclasses.replace(same, presence=status.Presence.DOWN))
        self.assertEqual(len(self.lines), 3)
        self.now += 31
        self.app._apply_state(dataclasses.replace(same, presence=status.Presence.DOWN))
        self.assertEqual(len(self.lines), 4)

    def test_a_program_that_stops_is_started_again_later_and_later(self):
        gateway = self.app.supervisor = FakeChild(running=False, code=1)
        self.app.engine = FakeChild()
        waits = []
        for _ in range(5):
            self.app._keep_running()                    # notices, and says when
            waits.append(int(re.search(r"again in (\d+) s", self.lines[-1]).group(1)))
            self.now += waits[-1]
            self.app._keep_running()                    # starts it then
            self.assertTrue(gateway.running)
            gateway.running = False
        self.assertEqual(waits, [5, 15, 60, 300, 300])
        self.assertEqual(gateway.started, 5)
        self.assertEqual(self.app.engine.started, 0)
        gateway.running = True
        self.now += background.STEADY_SECONDS
        self.app._keep_running()                        # up long enough: the next stop waits 5 s again
        gateway.running = False
        self.app._keep_running()
        self.assertIn("in 5 s", self.lines[-1])

    def test_a_program_started_elsewhere_is_left_alone(self):
        self.app.supervisor._process = None
        self.app.engine = FakeChild(running=False)
        self.app.engine._process = None
        self.app._keep_running()
        self.assertEqual(self.lines, [])

    def test_its_record_names_the_service(self):
        self.layout.ensure_home()
        self.app._record_services(status.derive_state(None, "stopped"))
        row = json.loads((self.layout.services / "background.json").read_text())
        self.assertEqual((row["title"], row["pid"], row["log"]), ("Chintu background service", os.getpid(),
                                                                  str(self.layout.logs / "background.log")))
        self.assertFalse((self.layout.services / "tray.json").exists())


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.layout = Layout("installed", self.home / "chintu", ("/opt/chintu/venv/bin/chintu-gateway",), None)
        self.calls, self.lines = [], []

    def runner(self, linger="no", fail=None):
        def run(command, **kwargs):
            self.calls.append(command)
            failed = fail and command[-1] == fail
            return SimpleNamespace(returncode=1 if failed else 0, stdout="Linger=%s\n" % linger if command[0] == "loginctl" else "",
                                   stderr="denied" if failed else "")
        return run

    def install(self, **kwargs):
        runner = kwargs.pop("runner", None) or self.runner()
        return background.install_service(self.layout, platform="linux", home=self.home, runner=runner,
                                          which=lambda name: "/usr/bin/" + name, out=self.lines.append, **kwargs)

    def test_install_writes_enables_and_starts(self):
        self.assertEqual(self.install(serve=True), 0)
        unit = background.unit_path(self.home).read_text()
        self.assertIn('ExecStart="/opt/chintu/venv/bin/chintu-desktop" --home "%s" background --tailscale-serve' % self.layout.home, unit)
        self.assertIn("KillMode=mixed", unit)
        self.assertIn("StandardOutput=append:%s" % (self.layout.logs / "background.log"), unit)
        self.assertEqual([c[2] for c in self.calls if c[0] == "systemctl"], ["daemon-reload", "enable", "restart"])
        self.assertIn("sudo loginctl enable-linger", self.lines[-1])
        self.calls.clear()
        self.lines.clear()
        self.assertEqual(self.install(runner=self.runner(linger="yes")), 0)
        self.assertNotIn("--tailscale-serve", background.unit_path(self.home).read_text())
        self.assertNotIn("linger", self.lines[-1])

    def test_install_reports_a_failure_and_refuses_a_mac(self):
        self.assertEqual(self.install(runner=self.runner(fail=background.UNIT_NAME)), 1)
        self.assertIn("denied", self.lines[-1])
        self.assertEqual(background.install_service(self.layout, platform="darwin", out=self.lines.append), 2)
        self.assertEqual(background.install_service(self.layout, platform="linux", which=lambda name: None,
                                                    out=self.lines.append), 2)

    def test_uninstall(self):
        self.install()
        self.calls.clear()
        self.assertEqual(background.uninstall_service(self.home, self.runner(), self.lines.append), 0)
        self.assertFalse(background.unit_path(self.home).exists())
        self.assertEqual(self.calls[0], ["systemctl", "--user", "disable", "--now", background.UNIT_NAME])
        self.assertEqual(background.uninstall_service(self.home, self.runner(), self.lines.append), 0)
        self.assertIn("Nothing to remove", self.lines[-1])


class PairTests(unittest.TestCase):
    def test_prints_a_code_or_the_reason(self):
        out = io.StringIO()
        code = pairing.PairingCode(payload="chintu://pair?x=1", url="", name="office", expires_in=600)
        self.assertEqual(background.pair(8765, None, out, request=lambda port, layout: code), 0)
        self.assertIn("office, one use, expires in 10:00", out.getvalue())
        self.assertIn("\u2588", out.getvalue())

        def refused(port, layout):
            raise pairing.PairingError("Tailscale is not connected on this computer.")
        with mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(background.pair(8765, None, io.StringIO(), request=refused), 1)
        self.assertIn("Tailscale", err.getvalue())


if __name__ == "__main__":
    unittest.main()

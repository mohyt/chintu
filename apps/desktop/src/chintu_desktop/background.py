"""Chintu without a desktop: `chintu-desktop background`, and the service that starts it.

A computer that nobody logs in to (a server, or Linux at the login screen) cannot show the
tray, but it can run everything the tray supervises. `background` does exactly what the tray
does, with the same code: put the folder in order, start the Ataria engine and the gateway,
apply Full access switched with `chintu-desktop full-access`, and keep `services/` current.
It also starts a gateway or engine again when one stops by itself, and it writes what the
tray would show in its menu to its output instead.

`install-service` writes a systemd user unit that runs it at boot (with lingering on, so no
login is needed) and starts it now; `uninstall-service` removes it. Both are Linux only: a
Mac has a menu bar, and the login item covers it.

Pairing a phone needs no window either: `chintu-desktop pair` prints the QR code in the
terminal.
"""

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import pairing, status, tailscale
from .app import DesktopApp, _call_directly

UNIT_NAME = "chintu.service"
# Waits before starting a program again that stopped by itself, one after the other; it runs
# again at the last one until it has stayed up for STEADY_SECONDS.
RETRY_DELAYS = (5, 15, 60, 300)
STEADY_SECONDS = 600
STARTING_SECONDS = 30


class _NoTray:
    """Stands in for pystray: the icon and its menu exist, and nothing is shown."""

    class Icon:
        def __init__(self, name, icon=None, title=None, menu=None):
            self.name, self.icon, self.title, self.menu, self.visible = name, icon, title, menu, False

        def update_menu(self):
            pass

        def stop(self):
            pass

    class Menu:
        SEPARATOR = None

        def __init__(self, *items):
            self.items = items

    class MenuItem:
        def __init__(self, *args, **kwargs):
            pass


class Background(DesktopApp):
    """The tray without the icon. `out` receives one line per event (the service's log)."""

    ROLE = ("background", "Chintu background service", "background.log")

    def __init__(self, args, out=None, clock=time.monotonic, serve=False):
        super().__init__(_NoTray, args, call_on_main=_call_directly)
        self.out = out or (lambda line: print(line, flush=True))
        self.clock = clock
        self.want_serve = serve
        self.stopping = threading.Event()
        self._last_line = None
        self._retry = {}        # name -> (tries, not_before)
        self._started = {}      # name -> when it was started by us
        self._quiet_until = 0   # no "not running" lines while the programs are still starting

    # --- what the tray shows, written out instead ----------------------------------------

    def _say(self, message):
        self.notice = message
        if message and message != self._last_line:
            self._last_line = message
            self.out(message)

    def _apply_state(self, new_state):
        previous, self.state = self.state, new_state
        if not new_state.daemon_running and self.clock() < self._quiet_until:
            self.state = previous           # said once it is due, not while it starts
            return
        if previous.presence is not new_state.presence or previous.fault_kind != new_state.fault_kind:
            self._say(status.tooltip(new_state).replace("\n", "; "))

    def _refresh_tailscale(self):
        super()._refresh_tailscale()
        if self.want_serve and self.tailscale.installed and not self.serve.enabled and self.state.daemon_running:
            ok, message = tailscale.enable_serve(self.port, self.tailscale_binary)
            self._say(message if ok else "Tailscale Serve: %s" % message)
            self.serve = tailscale.serve_status(self.port, self.tailscale_binary)
            self.want_serve = ok and not self.serve.enabled

    # --- keep both programs running -----------------------------------------------------

    def _on_state(self, new_state):
        super()._on_state(new_state)
        if not self.stopping.is_set():
            self._keep_running()

    def _keep_running(self):
        now = self.clock()
        for name, child, wanted in (("gateway", self.supervisor, True), ("ataria", self.engine, self.engine.enabled())):
            if not wanted or child._process is None:
                continue            # never started here: started elsewhere, or not set up
            if child.child_running():
                if now - self._started.get(name, now) >= STEADY_SECONDS:
                    self._retry.pop(name, None)
                continue
            tries, not_before = self._retry.get(name, (0, None))
            if not_before is None:
                delay = RETRY_DELAYS[min(tries, len(RETRY_DELAYS) - 1)]
                self._retry[name] = (tries, now + delay)
                self._say("The %s stopped (exit code %s); starting it again in %d s."
                          % ("gateway" if name == "gateway" else "Ataria engine", child._process.returncode, delay))
            elif now >= not_before:
                self._retry[name] = (tries + 1, None)
                self._started[name] = now
                self._say(child.start())

    # --- lifecycle ----------------------------------------------------------------------

    def run(self):
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(number, lambda *_: self.stopping.set())
        if self.notice:
            self.out(self.notice)
        self._say("Chintu runs in the background: folder %s, gateway port %d." % (self.layout.home, self.port))
        self._start_both()      # also from a checkout given --home: this command is asked for outright
        now = self.clock()
        self._started = {"gateway": now, "ataria": now}
        self._quiet_until = now + STARTING_SECONDS
        self.poller.start()
        while not self.stopping.wait(1.0):
            pass
        self._say("Stopping.")
        self._quit(self.icon, None)
        self._say("Stopped.")
        return 0


# --- the systemd user service ------------------------------------------------------------

def unit_path(home=None):
    return Path(home or Path.home()) / ".config" / "systemd" / "user" / UNIT_NAME


def render_unit(layout, serve):
    """The unit: our own stop first (KillMode=mixed), then whatever is left."""
    command = '"%s" --home "%s" background%s' % (layout.desktop_executable, layout.home, " --tailscale-serve" if serve else "")
    return """[Unit]
Description=Chintu: the gateway and the Ataria engine, without the tray
Documentation=file://%s
Wants=network-online.target
After=network-online.target

[Service]
ExecStart=%s
Restart=on-failure
RestartSec=10
KillMode=mixed
TimeoutStopSec=40
StandardOutput=append:%s
StandardError=inherit

[Install]
WantedBy=default.target
""" % (layout.home, command, layout.logs / "background.log")


def _run(command, runner):
    try:
        result = runner(command, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    return result.returncode == 0, ((result.stdout or "") + (result.stderr or "")).strip()


def lingering(user=None, runner=subprocess.run):
    """Whether this user's services start at boot without a login (`loginctl enable-linger`)."""
    ok, output = _run(["loginctl", "show-user", user or os.environ.get("USER", ""), "--property=Linger"], runner)
    return ok and output.strip() == "Linger=yes"


def install_service(layout, serve=False, platform=None, home=None, runner=subprocess.run, which=shutil.which, out=print):
    """Write, enable and start the unit. Returns an exit code."""
    if (platform or sys.platform) != "linux":
        out("chintu-desktop: the background service is for Linux; on a Mac the menu bar app starts at login.")
        return 2
    if which("systemctl") is None:
        out("chintu-desktop: systemctl not found; run `chintu-desktop background` under your own service manager.")
        return 2
    layout.ensure_home()
    path = unit_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_unit(layout, serve))
    for command in (["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", UNIT_NAME],
                    ["systemctl", "--user", "restart", UNIT_NAME]):
        ok, output = _run(command, runner)
        if not ok:
            out("chintu-desktop: %s failed: %s" % (" ".join(command), output or "no output"))
            return 1
    out("Chintu runs in the background now (%s); log: %s" % (path, layout.logs / "background.log"))
    if not lingering(runner=runner):
        out("It starts at boot only after this, once: sudo loginctl enable-linger %s" % os.environ.get("USER", "$USER"))
    return 0


def uninstall_service(home=None, runner=subprocess.run, out=print):
    path = unit_path(home)
    if not path.exists():
        out("Nothing to remove at %s" % path)
        return 0
    _run(["systemctl", "--user", "disable", "--now", UNIT_NAME], runner)
    path.unlink()
    _run(["systemctl", "--user", "daemon-reload"], runner)
    out("Stopped and removed %s" % path)
    return 0


# --- pairing in a terminal ---------------------------------------------------------------

def pair(port, layout, out=None, request=pairing.request_pairing_code, web=False):
    """Print a one-time pairing QR code, made the same way as the tray's window: for the Android app, or for
    the web app on an iPhone, an iPad or in any browser."""
    out = out or sys.stdout
    try:
        code = request(port, layout)
    except pairing.PairingError as error:
        print("chintu-desktop: %s" % error, file=sys.stderr)
        return 1
    import segno

    out.write("Scan this with %s (%s, one use, %s):\n\n"
              % ("the device's camera and open the link" if web else "Chintu on your phone",
                 code.name, pairing.countdown_text(code.expires_in).lower()))
    segno.make(pairing.web_link(code) if web else code.payload, error="m").terminal(out=out, compact=True, border=2)
    if web:
        out.write("\nOr open this link there:\n%s\n" % pairing.web_link(code))
    out.write("\nThe %s needs Tailscale on, on the same tailnet as this computer.\n" % ("device" if web else "phone"))
    out.flush()
    return 0

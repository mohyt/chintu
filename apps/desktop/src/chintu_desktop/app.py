"""Chintu Desktop entry point: the tray icon, its menu, and the CLI subcommands.

Threading model: pystray owns the main thread (`icon.run()` must be called there
on every backend). A daemon thread polls the gateway. The pairing QR window is a
separate `chintu-desktop qr-window` process so tkinter gets a main thread of its
own; see pairing.py.
"""

import argparse
import functools
import json
import os
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import asdict

from . import __version__, autostart, daemon, engine, full_access, local, notify, pairing, remote, services, \
    setup_questions, status, tailscale
from .layout import Layout

SERVE_REFRESH_EVERY_POLLS = 6  # with a 5 s poll that is every 30 s
CONFIRM_WINDOW_SECONDS = 60    # a "Confirm ..." menu item disappears again after this long

SERVE_WARNING = "Tailscale Serve exposes the gateway to every device on your tailnet."


def _tray_backend_missing(error):
    """Print a readable hint instead of a traceback when pystray cannot start."""
    lines = ["chintu-desktop: no tray backend is available (%s)." % error]
    if sys.platform.startswith("linux"):
        lines += ["On Ubuntu/GNOME install the AppIndicator bindings:",
                  "  sudo apt install gir1.2-ayatanaappindicator3-0.1 python3-gi",
                  "and create the virtualenv with --system-site-packages (or symlink gi into it),",
                  "then enable the GNOME extension 'AppIndicator and KStatusNotifierItem Support'."]
    elif sys.platform == "darwin":
        lines += ["pystray needs pyobjc's AppKit on macOS; reinstall with:",
                  "  uv pip install --python .venv/bin/python -e apps/desktop"]
    print("\n".join(lines), file=sys.stderr)


def _display_available():
    if sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _call_directly(function, *args):
    function(*args)


def main_thread_caller():
    """Return `caller(function, *args)` that runs the function on the UI thread.

    pystray's GTK/AppIndicator backend already marshals icon updates onto the GLib
    loop, but its AppKit backend mutates the NSStatusItem on the calling thread and
    recent macOS releases trap (SIGTRAP in `-[NSStatusItem setMenu:]`) when that is
    not the main thread. pyobjc ships with pystray on macOS and `AppHelper.callAfter`
    queues the call onto the running NSApplication loop.
    """
    if sys.platform == "darwin":
        try:
            from PyObjCTools import AppHelper
            return AppHelper.callAfter
        except ImportError:
            pass
    return _call_directly


class DesktopApp:
    """Owns the tray icon, the gateway supervisor, the poller and the QR window process."""

    ROLE = ("tray", "Chintu tray", "desktop.log")   # its record in services/: name, title, log

    def __init__(self, pystray, args, call_on_main=None):
        self.pystray = pystray
        self._call_on_main = call_on_main or main_thread_caller()
        self.port = args.port
        self.layout = args.layout
        self.supervisor = daemon.GatewaySupervisor(self.layout, self.port, args.gateway_args)
        self.engine = engine.AtariaSupervisor(self.layout)
        self.local = local.LocalClient(self.layout, self.port)
        self.poller = status.Poller(self.port, self.layout, args.interval, on_state=self._on_state)
        self.state = self.poller.state
        self.register, self._others = services.Register(self.layout.services), []
        self.serve = tailscale.ServeStatus(False, False, None, "not checked yet")
        self.tailscale = tailscale.Installation(False, None, None, "Tailscale: not checked yet", None)
        self.tailscale_binary = tailscale.find_binary()
        self._poll_count = 0
        self._qr_process = None
        self._setup_process = None
        self._lock = threading.Lock()
        self.notice = getattr(args, "port_notice", None)  # last action result, shown as a menu line
        self.no_daemon = bool(getattr(args, "no_daemon", False))
        self._pending = None  # (kind, target, asked_at): an action awaiting its "Confirm" click
        # Full access as last read from chintu.json; the lock keeps the menu switch and the
        # poll-time watcher (which notices `chintu-desktop full-access on|off`) from both restarting.
        self._full_access_lock = threading.Lock()
        self.full_access = full_access.read_status(self.layout.config)
        # A Full access change waits to restart the gateway while tasks run: a restart would interrupt them.
        self._restart_waiting = False

        from .icons import icon_set
        self.images = icon_set(size=64, mono=args.mono)
        self.icon = pystray.Icon("chintu-desktop", self.images[status.Presence.DOWN], status.tooltip(self.state),
                                 menu=pystray.Menu(self._menu_items))
        self._notify = None  # created lazily: the Linux notifier needs the session bus

    # --- polling -------------------------------------------------------------------

    def _on_state(self, new_state):
        """Runs on the poller thread: do the slow probe here, touch the icon on the UI thread."""
        self._poll_count += 1
        if self._poll_count % SERVE_REFRESH_EVERY_POLLS == 1:
            self._refresh_tailscale()
        self._check_full_access(new_state.active_tasks)
        self._record_services(new_state)
        self._call_on_main(self._apply_state, new_state)

    def _record_services(self, state, stopped=False):
        """Keep `services/` in the Chintu folder current; a checkout's var/ has none."""
        if not self.layout.owns_config or not self.layout.home.is_dir():
            return
        try:
            if stopped or self.register.due() or not self._others:
                try:
                    config = json.loads(self.layout.config.read_text())
                except (OSError, ValueError):
                    config = {}
                self._others = [services.check(entry) for entry in services.named(config)]
            name, title, log = self.ROLE
            own = [{"name": name, "title": title, "managed_by": "chintu", "status": "stopped" if stopped else "running",
                    "pid": None if stopped else os.getpid(), "started_at": None if stopped else self.register.started(name, os.getpid()),
                    "log": str(self.layout.logs / log)}]
            for name, title, child, port, answers, uses in (
                    ("gateway", "Chintu gateway", self.supervisor, self.port, state.daemon_running, True),
                    ("ataria", "Ataria engine", self.engine, None, None, self.engine.enabled())):
                if not uses:
                    continue
                port = port or self.engine.port()
                pid = child._process.pid if child.child_running() else None
                running = pid is not None or (answers if answers is not None else daemon.port_is_listening(port))
                process = child._process
                code = process.returncode if process is not None and pid is None else None
                row = {"name": name, "title": title, "managed_by": "chintu", "port": port, "pid": pid, "log": str(child.log_path),
                       "status": "running" if running else "failed" if code not in (None, 0, -15) else "stopped",
                       "started_at": self.register.started(name, pid) if pid else None,
                       "last_error": "exited with code %d" % code if not running and code not in (None, 0, -15) else None}
                if name == "ataria":
                    plan = (engine.read_profile(self.layout) or {}).get("schedule") or {}
                    row["schedule"] = "at %s and %s" % (plan.get("morning") or "07:00", plan.get("midday") or "13:30") \
                        if plan.get("enabled") else "only when you run them"
                own.append(row)
            self.register.write(own + self._others)
        except OSError as error:
            print("chintu-desktop: services/ could not be written: %s" % error, file=sys.stderr)

    def _refresh_tailscale(self):
        """Re-discover the CLI each time: installing Tailscale while the tray runs must be noticed."""
        self.tailscale_binary = tailscale.find_binary()
        self.tailscale = tailscale.installation(self.tailscale_binary)
        if self.tailscale.installed:
            self.serve = tailscale.serve_status(self.port, self.tailscale_binary)
        else:
            self.serve = tailscale.ServeStatus(False, False, None, "Tailscale is not installed")
            if self.notice is None:
                self.notice = self.tailscale.hint

    def _apply_state(self, new_state):
        previous = self.state
        self.state = new_state
        if previous.presence is not new_state.presence:
            self.icon.icon = self.images[new_state.presence]
        self.icon.title = status.tooltip(new_state)
        self.icon.update_menu()

    # --- menu -----------------------------------------------------------------------

    def _menu_items(self):
        MenuItem, Menu = self.pystray.MenuItem, self.pystray.Menu
        state = self.state
        listening = self.supervisor.listening()
        yield MenuItem(lambda item: status.phone_line(self.state), None, enabled=False)
        yield MenuItem(self._gateway_line(listening), None, enabled=False)
        if listening and not state.daemon_running and not self.supervisor.child_running():
            # F8: a listener that did not prove itself gets nothing but Retry and Quit.
            yield MenuItem(self._fault_line(), None, enabled=False)
            yield Menu.SEPARATOR
            yield MenuItem("Retry", self._retry)
            if self.notice:
                yield MenuItem(lambda item: self.notice or "", None, enabled=False)
            yield Menu.SEPARATOR
            yield MenuItem("Quit Chintu Desktop", self._quit)
            return
        yield MenuItem(lambda item: status.tasks_line(self.state), None, enabled=False)
        if state.interrupted:
            yield MenuItem("Interrupted work (%d)" % len(state.interrupted), Menu(self._interrupted_items))
        yield MenuItem(lambda item: status.gateway_url_line(self.state), None, enabled=False)
        yield MenuItem(lambda item: self.tailscale.message, None, enabled=False)
        if not self.tailscale.installed:
            yield MenuItem("Install Tailscale\u2026", self._install_tailscale)
        elif not self.tailscale.connected and self.tailscale.hint:
            yield MenuItem(lambda item: self.tailscale.hint, None, enabled=False)
        if self.tailscale.installed:
            yield MenuItem(lambda item: self._serve_line(), None, enabled=False)
        if self.serve.available and not self.serve.enabled:
            if self._pending_is("serve"):
                yield MenuItem("Confirm: expose the gateway to the whole tailnet", self._enable_serve_confirmed)
                yield MenuItem("Cancel", self._cancel_pending)
            else:
                yield MenuItem("Enable Tailscale Serve\u2026", self._ask_enable_serve)
        yield Menu.SEPARATOR
        yield MenuItem("Show pairing QR", self._show_qr, enabled=state.daemon_running, default=True)
        yield MenuItem("Open pairing page in browser", self._open_pair_page, enabled=state.daemon_running)
        yield MenuItem("Open console", self._open_console, enabled=state.daemon_running)
        # A computer that shows another one's board is not offered a second Ataria.
        if self.engine.enabled() or not remote.remote_file(self.layout).is_file():
            yield MenuItem("Change Ataria settings\u2026" if self.engine.enabled() else "Set up Ataria\u2026", self._show_setup)
        dashboard = self._dashboard_title(state)
        if dashboard:
            yield MenuItem(dashboard, self._open_ataria)
        if state.daemon_running:
            yield MenuItem(self._phones_title(), Menu(self._phones_items))
        if self.layout.config.is_file():
            if self._pending_is("full_access"):
                yield MenuItem("Confirm: allow Full access", self._allow_full_access_confirmed)
                yield MenuItem("Cancel", self._cancel_pending)
            else:
                yield MenuItem("Allow Full access", self._toggle_full_access, checked=lambda item: self.full_access)
        yield Menu.SEPARATOR
        if self.supervisor.child_running():
            yield MenuItem("Stop daemon", self._stop_daemon)
        elif not state.daemon_running and not listening:
            # Offered only when nothing answers on the port, so a stale pre-poll menu cannot start a second gateway.
            yield MenuItem("Start daemon", self._start_daemon)
        yield MenuItem("Open daemon log", self._open_log, enabled=self.supervisor.log_path.exists())
        engine_line = self.engine.describe()
        if engine_line:
            yield MenuItem(engine_line, None, enabled=False)
            if self.engine.child_running():
                yield MenuItem("Stop Ataria engine", self._stop_engine)
            elif not engine_line.endswith("(started elsewhere)"):
                yield MenuItem("Start Ataria engine", self._start_engine)
        yield MenuItem("Open Chintu folder", self._open_folder)
        if self.notice:
            yield MenuItem(lambda item: self.notice or "", None, enabled=False)
        yield Menu.SEPARATOR
        yield MenuItem("Quit Chintu Desktop", self._quit)

    def _gateway_line(self, listening):
        state = self.state
        if state.daemon_running or self.supervisor.child_running() or not listening:
            return self.supervisor.describe(verified=state.daemon_running)
        if state.fault_kind == "no_secret":
            return "Gateway: not running, or not started from this Chintu folder"
        return self.supervisor.describe(verified=False)

    def _fault_line(self):
        state = self.state
        if state.fault_kind == "no_secret":
            return "Port %d is in use but %s is missing" % (self.port, self.layout.secret)
        if state.fault_kind == "refused":
            return "It refused the local proof (HTTP 403)"
        return state.error or "It did not answer like the gateway"

    def _serve_line(self):
        if not self.serve.available:
            return "Tailscale Serve: %s" % (self.serve.message or "unavailable")
        if self.serve.enabled:
            return "Tailscale Serve: on (%s)" % self.serve.url
        return "Tailscale Serve: off"

    # --- paired phones submenu ------------------------------------------------------------

    def _phones_title(self):
        count = self.state.paired_count
        if count == 0:
            return "Paired phones: none"
        return "Paired phones (%d)" % count

    def _client_text(self, client, now=None):
        parts = ["connected" if client.connected else "away"]
        expiry = local.expiry_text(client.expires_at, time.time() if now is None else now)
        if expiry:
            parts.append(expiry)
        return "%s: %s" % (client.name, ", ".join(parts))

    def _phones_items(self):
        MenuItem, Menu = self.pystray.MenuItem, self.pystray.Menu
        clients = self.state.clients
        if not clients:
            yield MenuItem("No phone is paired yet", None, enabled=False)
            return
        for client in clients:
            yield MenuItem(self._client_text(client), Menu(functools.partial(self._client_items, client)))
        yield Menu.SEPARATOR
        if self._pending_is("revoke", "*"):
            yield MenuItem("Confirm revoke all %d phone%s" % (len(clients), "" if len(clients) == 1 else "s"),
                           self._revoke_all_confirmed)
            yield MenuItem("Cancel", self._cancel_pending)
        else:
            yield MenuItem("Revoke all phones\u2026", functools.partial(self._ask_revoke, "*", "all phones"))

    def _client_items(self, client):
        MenuItem = self.pystray.MenuItem
        if self._pending_is("revoke", client.client_id):
            yield MenuItem("Confirm revoke %s" % client.name,
                           functools.partial(self._revoke_confirmed, client.client_id, client.name))
            yield MenuItem("Cancel", self._cancel_pending)
        else:
            yield MenuItem("Revoke %s\u2026" % client.name,
                           functools.partial(self._ask_revoke, client.client_id, client.name))

    # --- two-step confirmations -----------------------------------------------------------

    def _pending_is(self, kind, target=None):
        pending = self._pending
        if pending is None:
            return False
        if time.time() - pending[2] > CONFIRM_WINDOW_SECONDS:
            self._pending = None
            return False
        return pending[0] == kind and pending[1] == target

    def _ask(self, kind, target, message):
        self._pending = (kind, target, time.time())
        self._say(message)

    def _cancel_pending(self, icon, item):
        self._pending = None
        self._say("Cancelled.")

    # --- actions (run on the tray's UI thread; anything slow goes to a thread) ----------

    def _say(self, message):
        self.notice = message
        self._call_on_main(self.icon.update_menu)
        try:
            if self._notify is None:
                self._notify = notify.notifier_for(self.icon) or (lambda message: None)
            self._notify(message)
        except Exception:  # noqa: BLE001 - notifications are best effort
            pass

    def _in_background(self, work):
        threading.Thread(target=work, name="chintu-desktop-action", daemon=True).start()

    def _start_daemon(self, icon, item):
        self._say(self.supervisor.start())
        self.poller.poll_soon()

    def _start_engine(self, icon, item):
        self._in_background(lambda: self._say(self.engine.start()))

    def _stop_engine(self, icon, item):
        self._in_background(lambda: self._say(self.engine.stop()))

    def _stop_daemon(self, icon, item):
        def work():
            self._say(self.supervisor.stop())
            self.poller.poll_soon()
        self._in_background(work)

    def _retry(self, icon, item):
        self.notice = None
        self.poller.poll_soon()

    def _ask_enable_serve(self, icon, item):
        self._ask("serve", None, SERVE_WARNING + " Open the menu again and choose Confirm to go ahead.")

    def _enable_serve_confirmed(self, icon, item):
        if not self._pending_is("serve"):
            self._say("That confirmation expired; choose Enable Tailscale Serve again.")
            return
        self._pending = None

        def work():
            ok, message = tailscale.enable_serve(self.port, self.tailscale_binary)
            self.serve = tailscale.serve_status(self.port, self.tailscale_binary)
            self._say(message if ok else "Tailscale Serve: %s" % message)
        self._in_background(work)

    # --- Full access: switched only here or with `chintu-desktop full-access`, never from the phone ---

    def _toggle_full_access(self, icon, item):
        if self.full_access:
            self._in_background(lambda: self._set_full_access(False))
        else:
            self._ask("full_access", None, full_access.WARNING + " Open the menu again and choose Confirm.")

    def _allow_full_access_confirmed(self, icon, item):
        if not self._pending_is("full_access"):
            self._say("That confirmation expired; choose Allow Full access again.")
            return
        self._pending = None
        self._in_background(lambda: self._set_full_access(True))

    def _set_full_access(self, enabled):
        """Write the config and restart the gateway this tray supervises; runs on a worker thread."""
        with self._full_access_lock:
            try:
                full_access.update_file(self.layout.config, enabled)
            except (OSError, ValueError) as error:
                self._say("Could not switch Full access: %s" % error)
                return
            self.full_access = enabled
            restarted = self._restart_when_idle(self.state.active_tasks)
        self._say("Full access is %s. %s" % ("on" if enabled else "off", restarted))
        self.poller.poll_soon()

    def _restart_when_idle(self, active_tasks):
        """Restart the gateway now, or note that it restarts once the running tasks finish."""
        if active_tasks:
            self._restart_waiting = True
            return ("The gateway restarts to apply it when the %d running task%s finish%s."
                    % (active_tasks, "" if active_tasks == 1 else "s", "es" if active_tasks == 1 else ""))
        self._restart_waiting = False
        return self.supervisor.restart()

    def _check_full_access(self, active_tasks=0):
        """Runs on the poller thread: apply a switch made with the CLI, and a restart left waiting for tasks."""
        if not self._full_access_lock.acquire(blocking=False):
            return
        try:
            current = full_access.read_status(self.layout.config)
            if current == self.full_access:
                if not self._restart_waiting or active_tasks:
                    return
                self._restart_waiting = False
                message = "Full access is %s now. %s" % ("on" if current else "off", self.supervisor.restart())
            else:
                self.full_access = current
                message = "Full access was turned %s. %s" % ("on" if current else "off", self._restart_when_idle(active_tasks))
        finally:
            self._full_access_lock.release()
        self._say(message)

    # --- interrupted tasks: the owner looks at the folder, then lets work go on there ---

    def _interrupted_items(self):
        MenuItem, Menu = self.pystray.MenuItem, self.pystray.Menu
        for task_id, folder in self.state.interrupted:
            yield MenuItem("%s: I checked it, continue" % folder, functools.partial(self._release, task_id, folder))
        yield Menu.SEPARATOR
        yield MenuItem("A task stopped midway there. Look at what it changed first.", None, enabled=False)

    def _release(self, task_id, folder, icon, item):
        def work():
            try:
                self.local.release(task_id)
                self._say("Chintu can work in %s again. The interrupted task is not run again." % folder)
            except (local.LocalError, ValueError) as error:
                self._say("Could not continue in %s: %s" % (folder, error))
            self.poller.poll_soon()
        self._in_background(work)

    def _ask_revoke(self, client_id, name, icon, item):
        self._ask("revoke", client_id, "Revoking %s signs the phone out of this computer for good. Open Paired "
                                       "phones again and choose Confirm." % name)

    def _revoke_confirmed(self, client_id, name, icon, item):
        if not self._pending_is("revoke", client_id):
            self._say("That confirmation expired; choose Revoke again.")
            return
        self._pending = None
        self._in_background(lambda: self._revoke([(client_id, name)]))

    def _revoke_all_confirmed(self, icon, item):
        if not self._pending_is("revoke", "*"):
            self._say("That confirmation expired; choose Revoke all phones again.")
            return
        self._pending = None
        targets = [(client.client_id, client.name) for client in self.state.clients]
        self._in_background(lambda: self._revoke(targets))

    def _revoke(self, targets):
        """POST the revoke endpoint for each `(client_id, name)`; runs on a worker thread."""
        done, failed = [], []
        for client_id, name in targets:
            try:
                self.local.revoke(client_id)
                done.append(name)
            except (local.LocalError, ValueError) as error:
                failed.append("%s (%s)" % (name, error))
        if failed:
            self._say("Could not revoke %s" % "; ".join(failed))
        elif done:
            self._say("Revoked %s." % ", ".join(done))
        else:
            self._say("No phone to revoke.")
        self.poller.poll_soon()

    def _show_qr(self, icon, item):
        with self._lock:
            if self._qr_process is not None and self._qr_process.poll() is None:
                try:
                    self._qr_process.send_signal(signal.SIGUSR1)  # raise the existing window
                except OSError:
                    pass
                return
            command = qr_window_command(self.layout, self.port)
            try:
                self._qr_process = subprocess.Popen(command, cwd=str(self.layout.home), stdin=subprocess.DEVNULL)
            except OSError as error:
                self._say("Could not open the pairing window: %s" % error)

    def _show_setup(self, icon, item):
        with self._lock:
            if self._setup_process is not None and self._setup_process.poll() is None:
                self._say("The Ataria setup window is already open.")
                return
            command = window_command(self.layout, self.port, "setup-window")
            try:
                self._setup_process = subprocess.Popen(command, cwd=str(self.layout.home), stdin=subprocess.DEVNULL)
            except OSError as error:
                self._say("Could not open the Ataria setup: %s" % error)

    def _open_pair_page(self, icon, item):
        # Built here from the port and the layout's local.secret; a URL from the server is never trusted.
        try:
            url = self.local.pair_url()
        except local.SecretMissing as error:
            self._say(str(error))
            return
        self._open(url)

    def _open_console(self, icon, item):
        # The gateway has no separate console yet; the pairing page is the operator page for now.
        self._open_pair_page(icon, item)

    def _dashboard_title(self, state):
        # The dashboard comes from the computer that runs Ataria: this one, else the paired one.
        if state.ataria:
            return "Open Ataria dashboard"
        name = remote.connected_name(self.layout)
        return "Open Ataria dashboard (%s)" % name if name else None

    def _open_ataria(self, icon, item):
        local_ataria = self.state.ataria

        def work():
            try:
                url = remote.dashboard_url(self.layout, self.local, local_ataria)
            except (remote.RemoteError, local.LocalError) as error:
                self._say(str(error))
                return
            if url:
                self._open(url)
        self._in_background(work)

    def _open(self, url):
        webbrowser.open(url)

    def _install_tailscale(self, icon, item):
        """Open the download page; the hint stays in the menu until Tailscale answers."""
        self._say(self.tailscale.hint or tailscale.install_hint())
        self._open(tailscale.INSTALL_URL)

    def _open_log(self, icon, item):
        self._open(self.supervisor.log_path.resolve().as_uri())

    def _open_folder(self, icon, item):
        """Reveal the Chintu folder (config, database, secret, logs) in Finder / the file manager."""
        try:
            self.layout.ensure_home()
            self._open_path(self.layout.home)
        except OSError as error:
            self._say("Could not open %s: %s" % (self.layout.home, error))

    def _open_path(self, path):
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)

    def _quit(self, icon, item):
        self.poller.stop()
        if self.supervisor.child_running():
            self.supervisor.stop()
        if self.engine.child_running():
            self.engine.stop()
        self._record_services(status.derive_state(None, "stopped", port=self.port), stopped=True)
        with self._lock:
            if self._qr_process is not None and self._qr_process.poll() is None:
                self._qr_process.terminate()
        icon.stop()

    # --- lifecycle --------------------------------------------------------------------

    def run(self):
        def show(icon):
            icon.visible = True

        def setup(icon):
            # pystray runs `setup` on a helper thread; showing the item is an AppKit mutation too.
            self._call_on_main(show, icon)
            self.autostart_daemon()
            self.poller.start()
        self.icon.run(setup=setup)

    def autostart_daemon(self):
        """An installed Chintu brings its daemon up with the tray; a checkout leaves that to the developer.

        Nothing is started when something already listens on the port: the poller then proves
        (or refuses) whatever is there, exactly as for a manual start.
        """
        if self.layout.kind == "repo" or getattr(self, "no_daemon", False):
            return False
        return self._start_both()

    def _start_both(self):
        try:
            self.layout.migrate()      # before either program opens its files
        except OSError as error:
            self._say("Could not tidy the Chintu folder: %s" % error)
        # The engine first: preparing it can add the gateway's `ataria` block, read when the gateway starts.
        if self.engine.enabled() and not self.engine.child_running():
            self._say(self.engine.start())
        if self.supervisor.listening() or self.supervisor.child_running():
            return False
        self._say(self.supervisor.start())
        return True


# --- CLI ----------------------------------------------------------------------------

def is_frozen():
    """True inside a PyInstaller bundle, where this executable is also the gateway."""
    return bool(getattr(sys, "frozen", False))


def qr_window_command(layout, port, frozen=None, executable=None):
    return window_command(layout, port, "qr-window", frozen, executable)


def window_command(layout, port, window, frozen=None, executable=None):
    """The child process that shows a window, resolving the same layout as the tray."""
    frozen = is_frozen() if frozen is None else frozen
    executable = executable or sys.executable
    command = [executable] if frozen else [executable, "-m", "chintu_desktop.app"]
    command += ["--port", str(port)]
    if layout.kind == "repo":
        command += ["--repo", str(layout.repo)]
    if layout.owns_config:
        command += ["--home", str(layout.home)]
    return command + [window]


def _shared_options(parser, defaults):
    """`--port/--repo/--home/--gateway-args`, accepted before or after the subcommand.

    The subparsers get `SUPPRESS` defaults so a value given before the subcommand is kept.
    """
    parser.add_argument("--port", type=int, default=defaults.get("port", argparse.SUPPRESS),
                        help="loopback port of the gateway (default: the port saved in <home>/state/desktop.json, "
                             "else %d; the tray moves to a free port and saves it when another program "
                             "holds that one)" % status.DEFAULT_PORT)
    parser.add_argument("--repo", type=_path, default=defaults.get("repo", argparse.SUPPRESS),
                        help="force the repository layout: a checkout holding .venv/bin/chintu-gateway, "
                             "contracts/ and var/ (default: CHINTU_REPO, or detected from this package)")
    parser.add_argument("--home", type=_path, default=defaults.get("home", argparse.SUPPRESS),
                        help="Chintu folder for settings, data, keys and logs "
                             "(default: CHINTU_HOME, the folder chosen in setup, else ~/chintu; "
                             "<repo>/var in the repository layout unless given)")
    parser.add_argument("--gateway-args", default=defaults.get("gateway_args", argparse.SUPPRESS),
                        help="arguments for chintu-gateway when starting it, as one shell-quoted string "
                             "(default: --config <home>/config/chintu.json serve --provider claude-agent, or the "
                             "scripted fixture when that config file does not exist)")


def build_parser():
    parser = argparse.ArgumentParser(prog="chintu-desktop",
                                     description="Menu bar / top panel companion for the local Chintu gateway")
    parser.add_argument("--version", action="version", version="chintu-desktop %s" % __version__)
    _shared_options(parser, dict(port=None, repo=None, home=None, gateway_args=None))
    parser.add_argument("--interval", type=float, default=status.POLL_INTERVAL_SECONDS,
                        help="status poll interval in seconds (default %(default)s)")
    parser.add_argument("--mono", action="store_true", help="monochrome icon for light macOS menu bars")
    parser.add_argument("--no-daemon", action="store_true",
                        help="do not start the gateway with the tray (installed layouts start it automatically)")
    commands = parser.add_subparsers(dest="command")
    for name, help_text in (("run", "show the tray icon (default)"),
                            ("status", "print one status snapshot as JSON and exit (no tray)"),
                            ("qr-window", "open the pairing QR window on its own (used by the tray)"),
                            ("setup-window", "open the Ataria setup window on its own (used by the tray)"),
                            ("pairing-code", "print a one-time code that pairs another computer with this one "
                                             "(for `chintu-desktop ataria connect` there)"),
                            ("init", "create the Chintu folder and its default config/chintu.json when missing, "
                                     "then print the config path (no tray)"),
                            ("setup", "ask for the Chintu folder, vault, notes, agent folders and permissions, "
                                      "then write them (no tray)"),
                            ("uninstall-service", "stop and remove the background service (Linux)"),
                            ("install-autostart", "install the login item for this user"),
                            ("uninstall-autostart", "remove the login item for this user")):
        _shared_options(commands.add_parser(name, help=help_text), {})
    command = commands.add_parser("pair", help="print a one-time QR code that pairs a phone, in the terminal (no window)")
    _shared_options(command, {})
    command.add_argument("--web", action="store_true",
                         help="for the web app on an iPhone, an iPad or in any browser: scan it with the camera")
    for name, help_text in (("background", "run the gateway and the Ataria engine without the tray, for a computer "
                                           "nobody logs in to; stops on SIGTERM"),
                            ("install-service", "run `background` as a systemd user service now and at every boot (Linux)")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--tailscale-serve", action="store_true",
                             help="also share the gateway on your tailnet with Tailscale Serve, as the tray's "
                                  "Enable Tailscale Serve does")
        _shared_options(command, {})
    listing = commands.add_parser("services", help="list what runs for Chintu on this computer, as recorded in "
                                                   "services/ in the Chintu folder")
    listing.add_argument("--json", action="store_true", help="print the records as JSON")
    _shared_options(listing, {})
    control = commands.add_parser("control", help="hand the Claude Code session this runs in to the phone; "
                                                   "--install adds /chintu-control and /chintu-resume to Claude Code")
    control.add_argument("--install", action="store_true", help="write the two skills to ~/.claude/skills")
    _shared_options(control, {})
    resume = commands.add_parser("resume", help="list the phone's chats and open one in this terminal")
    resume.add_argument("chat", nargs="*", help="its number in the list, or part of its title")
    resume.add_argument("--copy", action="store_true", help="open a copy, so the phone can go on with its own chat")
    resume.add_argument("--in-claude", action="store_true", help=argparse.SUPPRESS)
    _shared_options(resume, {})
    helper = commands.add_parser("helper", help="other computers whose agents may join a squad of your cards")
    helper.add_argument("action", choices=("add", "remove", "list"))
    helper.add_argument("name", nargs="?", help="a short name for the other computer, such as Mac")
    _shared_options(helper, {})
    github = commands.add_parser("github", help="let accepted code cards open draft pull requests with this computer's gh sign-in")
    github.add_argument("action", choices=("on", "off", "status"))
    github.add_argument("--app", action="store_true", help="use a GitHub App of your own instead, and explain how to make it")
    github.add_argument("--app-id", help="the App ID GitHub shows")
    github.add_argument("--key", help="the private key file GitHub gave you")
    _shared_options(github, {})
    codex = commands.add_parser("codex", help="let Chintu use Codex beside Claude, after checking on this computer "
                                              "that Codex keeps to its limits")
    codex.add_argument("action", choices=("on", "off", "status"))
    codex.add_argument("--models", default="", help="models a chat may choose, separated by commas, the default first")
    _shared_options(codex, {})
    grok = commands.add_parser("grok", help="let Grok join the squads of your cards, only to read, after checking on this "
                                            "computer that it keeps to its limits (Linux)")
    grok.add_argument("action", choices=("on", "off", "status"))
    grok.add_argument("--models", default="", help="models a squad may choose, separated by commas, the default first")
    _shared_options(grok, {})
    screen = commands.add_parser("screen", help="let chats on your paired devices see and use this computer's screen, "
                                                "or stop it (off by default)")
    screen.add_argument("action", choices=("on", "off", "status"))
    screen.add_argument("--pictures", action="store_true", help="also let Claude see pictures of the screen, for what has no readable text")
    screen.add_argument("--decisions", action="store_true", help="ask OpenAI's Decisions API about steps the rules don't know, with your own key")
    _shared_options(screen, {})
    switch = commands.add_parser("full-access", help="allow or forbid Full access (the desktop profile) on this "
                                                     "computer, or print whether it is allowed")
    switch.add_argument("action", choices=("on", "off", "status"))
    _shared_options(switch, {})
    return parser


def _path(value):
    from pathlib import Path
    return Path(value).expanduser().resolve()


def _snapshot(args):
    layout = args.layout
    payload, error = status.fetch_status(args.port, layout)
    clients = None
    if payload is not None:
        clients, _ = status.fetch_clients(args.port, layout)
    state = status.derive_state(payload, error, port=args.port, clients=clients)
    install = tailscale.installation()
    serve = tailscale.serve_status(args.port) if install.installed else tailscale.ServeStatus(
        False, False, None, "Tailscale is not installed")
    supervisor = daemon.GatewaySupervisor(layout, args.port, args.gateway_args)
    data = asdict(state)
    data["presence"] = state.presence.value
    data["layout"] = layout.describe()
    data["secret_file"] = str(local.secret_path(layout))
    data["gateway_line"] = supervisor.describe(verified=state.daemon_running)
    data["gateway_command"] = supervisor.command()
    data["tailscale"] = asdict(install)
    data["tailscale_serve"] = asdict(serve)
    return data


def _is_our_gateway(layout, port, attempts=3, delay=1.0):
    """True when the listener on `port` answers `/local/status` with this layout's secret.

    A listener that is still starting up can refuse the first connection, so `unreachable`
    is retried; any other answer (wrong secret, not a gateway, no secret here) is final.
    """
    for attempt in range(attempts):
        payload, error = status.fetch_status(port, layout)
        if payload is not None:
            return True
        if getattr(error, "kind", None) != "unreachable" or attempt == attempts - 1:
            return False
        time.sleep(delay)
    return False


def _init(layout):
    """`chintu-desktop init`: what "Start daemon" prepares, headless, for installers and smoke tests.

    Creates the Chintu folder (0700) and the default `config/chintu.json` (0600) when missing;
    a repository checkout never gets a generated config. Returns the config path either way.
    """
    layout.ensure_home()
    layout.migrate()
    layout.ensure_config()
    return layout.config


def _setup(layout):
    """`chintu-desktop setup`. Exit code 0 saved, 1 refused, 3 left without saving."""
    on_mac = layout.kind == "bundle" and sys.platform == "darwin"
    try:
        layout.migrate()
        setup_questions.run(layout, login_item=autostart.install if on_mac else None)
    except setup_questions.Cancelled:
        print("\nNothing was saved.")
        return 3
    except (OSError, ValueError) as error:
        print("chintu-desktop: %s" % error, file=sys.stderr)
        return 1
    return 0


def _full_access(layout, action, port, out=None, err=None):
    """`chintu-desktop full-access on|off|status`. Returns the exit code.

    The CLI cannot reach the tray's child process; the tray notices the changed config on its
    next poll and restarts the gateway it supervises (`DesktopApp._check_full_access`).
    """
    out = out or (lambda line: print(line))
    err = err or (lambda line: print(line, file=sys.stderr))
    if action == "status":
        out("on" if full_access.read_status(layout.config) else "off")
        return 0
    enabled = action == "on"
    try:
        layout.ensure_config()  # an installed Chintu gets its default config; a checkout's var/ never does
        if not layout.config.is_file():
            err("chintu-desktop: no operator config at %s; create it first." % layout.config)
            return 1
        changed = full_access.update_file(layout.config, enabled)
    except (OSError, ValueError) as error:
        err("chintu-desktop: %s" % error)
        return 1
    if enabled:
        out("Warning: " + full_access.WARNING)
    if not changed:
        out("Full access was already %s in %s." % (action, layout.config))
        return 0
    out("Full access is now %s in %s." % (action, layout.config))
    if daemon.port_is_listening(port):
        out("The Chintu tray restarts the gateway it manages within a few seconds; a gateway started "
            "elsewhere must be restarted to apply this.")
    else:
        out("It applies when the gateway next starts.")
    return 0


def _run_gateway(argv):
    """`chintu-desktop gateway ...` is the gateway CLI; the frozen bundle starts its daemon this way."""
    from chintu_gateway.cli import main as gateway_main
    sys.argv = ["chintu-gateway"] + list(argv)
    return gateway_main()


def _run_ataria(argv):
    """`chintu-desktop ataria ...` is the Ataria CLI (setup, checks, templates), the same in every layout.

    The profile lives in this layout's Chintu folder unless ATARIA_PROFILE names another file.
    """
    import os
    if argv and argv[0] in ("connect", "disconnect", "dashboard"):
        return _ataria_remote(list(argv))
    from chintu_ataria.cli import main as ataria_main
    if not os.environ.get("ATARIA_PROFILE"):
        os.environ["ATARIA_PROFILE"] = str(Layout.detect().ataria_profile)
    return ataria_main(list(argv))


def _ataria_remote(argv):
    """`chintu-desktop ataria connect|disconnect|dashboard`: reach the dashboard of the computer running Ataria."""
    parser = argparse.ArgumentParser(prog="chintu-desktop ataria")
    commands = parser.add_subparsers(dest="command", required=True)
    connect = commands.add_parser("connect", help="pair with the computer that runs Ataria")
    connect.add_argument("code", help="the code `chintu-desktop pairing-code` printed there, or - to read it from stdin")
    commands.add_parser("disconnect", help="revoke this computer there and forget it")
    dashboard = commands.add_parser("dashboard", help="open the dashboard in the browser (or print its link)")
    dashboard.add_argument("--print", action="store_true", help="print the one-time link instead of opening it")
    args = parser.parse_args(argv)
    layout = Layout.detect()
    try:
        if args.command == "connect":
            code = sys.stdin.read() if args.code == "-" else args.code
            url, name = remote.connect(layout, code)
            print("Paired with %s (%s). Open the dashboard from the tray or with `chintu-desktop ataria dashboard`."
                  % (name or url, url))
            return 0
        if args.command == "disconnect":
            print("Disconnected." if remote.disconnect(layout) else "Not connected to another computer.")
            return 0
        port = daemon.resolve_port(layout, None)
        client = local.LocalClient(layout, port)
        try:
            local_ataria = client.status().get("ataria") is True
        except local.LocalError:
            local_ataria = False
        url = remote.dashboard_url(layout, client, local_ataria)
    except (remote.RemoteError, local.LocalError) as error:
        print("chintu-desktop: %s" % error, file=sys.stderr)
        return 1
    if url is None:
        print("chintu-desktop: Ataria does not run on this computer and none is connected; "
              "see `chintu-desktop ataria connect --help`.", file=sys.stderr)
        return 1
    if args.print:
        print(url)
    else:
        webbrowser.open(url)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "gateway":
        return _run_gateway(argv[1:])
    if argv == ["screen-helper"]:   # started by the gateway of the Mac app, for one task of screen control
        from chintu_adapters.screen_mac import main as screen_helper
        return screen_helper()
    if argv and argv[0] == "ataria":
        return _run_ataria(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    args.layout = Layout.detect(repo=args.repo, home=args.home)
    command = args.command or "run"
    explicit_port = args.port
    args.port = daemon.resolve_port(args.layout, explicit_port)

    if command == "status":
        print(json.dumps(_snapshot(args), indent=2, default=str))
        return 0
    if command == "init":
        print(_init(args.layout))
        return 0
    if command == "setup":
        return _setup(args.layout)
    if command == "services":
        return services.main(args.layout, args.json)
    if command == "full-access":
        return _full_access(args.layout, args.action, args.port)
    if command == "control":
        from . import control
        if args.install:
            try:
                print("Installed %s\nIn Claude Code, /chintu-control continues a session on the phone and "
                      "/chintu-resume opens a phone chat."
                      % " and ".join(map(str, control.install(control.own_command()))))
            except (OSError, ValueError) as error:
                print("chintu-desktop: %s" % error, file=sys.stderr)
                return 1
            return 0
        return control.run(local.LocalClient(args.layout, args.port, timeout=10))
    if command == "helper":
        return subprocess.run([*args.layout.gateway_command, "--config", str(args.layout.config), "helper", args.action,
                               *([args.name] if args.name else [])]).returncode
    if command == "github":
        extra = [part for name, value in (("--app-id", args.app_id), ("--key", args.key)) if value for part in (name, value)] + (["--app"] if args.app else [])
        return subprocess.run([*args.layout.gateway_command, "--config", str(args.layout.config), "github", args.action,
                               *extra]).returncode
    if command == "screen":
        return subprocess.run([*args.layout.gateway_command, "--config", str(args.layout.config), "screen", args.action,
                               *(["--pictures"] if args.pictures else []), *(["--decisions"] if args.decisions else [])]).returncode
    if command in ("codex", "grok"):
        done = subprocess.run([*args.layout.gateway_command, "--config", str(args.layout.config), command, args.action,
                               "--models", args.models])
        return done.returncode
    if command == "resume":
        from . import control
        return control.resume(local.LocalClient(args.layout, args.port, timeout=10), " ".join(args.chat),
                              args.copy, args.in_claude)
    if command == "pairing-code":
        try:
            value = local.LocalClient(args.layout, args.port).post_json("/local/pairing-code")
        except local.LocalError as error:
            print("chintu-desktop: %s" % error, file=sys.stderr)
            return 1
        if not isinstance(value, dict) or "payload" not in value:
            message = (value or {}).get("error", {}).get("message") if isinstance(value, dict) else None
            print("chintu-desktop: %s" % (message or "the gateway did not return a pairing code"), file=sys.stderr)
            return 1
        print(value["payload"])
        return 0
    if command in ("background", "install-service", "uninstall-service", "pair"):
        from . import background
        if command == "pair":
            return background.pair(args.port, args.layout, web=args.web)
        if command == "uninstall-service":
            return background.uninstall_service()
        if not args.layout.owns_config:
            print("chintu-desktop: a checkout's own var/ is for development; give --home or CHINTU_HOME.",
                  file=sys.stderr)
            return 2
        if command == "install-service":
            return background.install_service(args.layout, serve=args.tailscale_serve)
        if explicit_port is None:
            args.port, args.port_notice = daemon.relocate_if_taken(
                args.layout, args.port, lambda port: _is_our_gateway(args.layout, port))
        return background.Background(args, serve=args.tailscale_serve).run()
    if command == "install-autostart":
        target, hint = autostart.install(args.layout)
        print("Installed %s\n%s" % (target, hint))
        return 0
    if command == "uninstall-autostart":
        target, removed = autostart.uninstall()
        print("Removed %s" % target if removed else "Nothing to remove at %s" % target)
        return 0
    if command == "setup-window":
        if not _display_available():
            print("chintu-desktop: no display available; use `chintu-desktop ataria init`.", file=sys.stderr)
            return 2
        from . import engine, setup_window
        setup_window.show_window(engine.profile_path(args.layout))
        return 0
    if command == "qr-window":
        if not _display_available():
            print("chintu-desktop: no display available for the pairing window.", file=sys.stderr)
            return 2
        pairing.show_window(args.port, args.layout)
        return 0

    if not _display_available():
        print("chintu-desktop: no display found (DISPLAY/WAYLAND_DISPLAY unset); the tray needs a desktop session.",
              file=sys.stderr)
        return 2
    try:
        import pystray
    except ImportError as error:
        _tray_backend_missing(error)
        return 2
    if explicit_port is None and args.layout.kind != "repo" and not args.no_daemon:
        args.port, args.port_notice = daemon.relocate_if_taken(
            args.layout, args.port, lambda port: _is_our_gateway(args.layout, port))
    DesktopApp(pystray, args).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())

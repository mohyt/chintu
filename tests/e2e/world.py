"""One scenario's own computer: a throwaway home folder, a real gateway process on loopback, and the paired phones.

Nothing of the owner's is used: no vault, no configuration, no tailnet. `tailscale` is a stand-in that prints a
fictional network. Only a scenario that needs a real agent (`needs: [claude]`) runs with the owner's home, for the sign-in.
"""

import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = [ROOT / "services/gateway/src", ROOT / "services/ataria/src", ROOT / "packages/agent-adapters/src"]
TAILNET = {"BackendState": "Running",
           "Self": {"HostName": "test-box", "DNSName": "test-box.example.ts.net.", "OS": "linux", "Online": True},
           "Peer": {"a": {"HostName": "sams-mac", "DNSName": "sams-mac.example.ts.net.", "OS": "macOS", "Online": False}}}


class Failed(Exception):
    """A scenario's expectation was not met."""


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def merged(base, extra):
    """`extra` laid over `base`; objects are joined, everything else is replaced."""
    if not isinstance(base, dict) or not isinstance(extra, dict):
        return extra
    return {**base, **{key: merged(base.get(key), value) for key, value in extra.items()}}


class World:
    def __init__(self, setup, needs=()):
        self.setup, self.needs = setup, set(needs)
        self.temp = Path(tempfile.mkdtemp(prefix="chintu-e2e-")).resolve()
        self.home = self.temp / "home"
        self.folder = self.home / "chintu"
        self.work = self.folder / "work"
        self.config = self.folder / "config" / "chintu.json"
        self.port, self.process, self.engine = free_port(), None, None
        self.values = {"home": str(self.home), "folder": str(self.folder), "work": str(self.work),
                       "today": datetime.now(timezone.utc).date().isoformat()}
        self.tokens = {}
        try:
            self._build()
        except BaseException:
            self.close()
            raise

    # --- what is on the computer ---
    def _build(self):
        for path in (self.work, self.config.parent, self.folder / "secrets", self.folder / "vaults/main", self.temp / "bin"):
            path.mkdir(parents=True)
        for name, text in (self.setup.get("files") or {}).items():
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        fake = self.temp / "bin" / "tailscale"
        fake.write_text("#!/bin/sh\nexit 1\n" if self.setup.get("tailscale") == "off"
                        else "#!/bin/sh\ncat <<'END'\n%s\nEND\n" % json.dumps(TAILNET))
        fake.chmod(0o755)
        profiles = ["inspect", "develop"]
        config = {"version": 1, "database": "data/chintu.sqlite3", "vault": "vaults/main", "runtimes": {},
                  "projects": [{"project_id": "work", "display_name": "Work", "path": str(self.work),
                                "execution_profiles": profiles}]}
        if "claude" in self.needs:
            config["runtimes"]["claude-agent"] = {"enabled": True, "executable": shutil.which("claude") or "claude", "model": "claude-haiku-5-5",
                                                  "profiles": profiles, "load_user_settings": False, "timeout_seconds": 120}
        if "ataria" in self.needs:
            self._ataria(config)
        self.config.write_text(json.dumps(merged(config, self.setup.get("config") or {}), indent=2))

    def _ataria(self, config):
        token, port = secrets.token_urlsafe(48), free_port()
        (self.folder / "secrets/ataria.token").touch(mode=0o600)   # the gateway refuses a token that others can read
        (self.folder / "secrets/ataria.token").write_text(token)
        (self.folder / "secrets/engine.sha256").write_text(hashlib.sha256(token.encode()).hexdigest())
        vault, self.profile = self.folder / "vaults/main", self.folder / "config/ataria.json"
        self.profile.touch(mode=0o600)
        self.profile.write_text(json.dumps({
            "schema": 1, "vault": str(vault), "owner": {"name": "Sam", "timezone": "UTC", "locale": "en-GB"},
            "personal": {"family": []}, "work": {"enabled": True}, "schedule": {"morning": "07:00", "midday": "13:30"},
            "engine": {"state_dir": str(self.folder / "data/ataria"), "token_sha256_file": str(self.folder / "secrets/engine.sha256")}}))
        now = datetime.now(timezone.utc)
        item = vault / "20-Work/Ataria/work" / now.strftime("%Y/%m/%d") / "items/release.md"
        item.parent.mkdir(parents=True)
        item.write_text("---\ntype: Item\nid: release\np: P1\ntitle: Ship the release\ntt: Release\n"
                        "first_seen: '%s'\nupdated_at: '%s'\n---\n\nWhy it matters.\n" % (now.date(), now.isoformat(timespec="seconds")))
        config["ataria"] = {"url": "http://127.0.0.1:%d/ataria/api/v1" % port, "token_file": "secrets/ataria.token"}
        self._ataria_cli("merge", "--no-outbox")
        self.engine_port = port
        self.start_engine()

    def _ataria_cli(self, *args):
        done = subprocess.run([sys.executable, "-m", "chintu_ataria.cli", *args, "--profile", str(self.profile)],
                              env=self.env(), capture_output=True, text=True, timeout=30)
        if done.returncode:
            raise Failed("the Ataria engine could not prepare its board: " + (done.stderr or done.stdout)[-600:])

    def start_engine(self):
        self.engine = self._run("engine.log", "chintu_ataria.cli", "serve", "--no-schedule", "--profile", self.profile,
                                "--port", self.engine_port)
        self._wait_for_port(self.engine, self.engine_port, "engine.log")

    def env(self):
        real = "claude" in self.needs
        kept = {k: v for k, v in os.environ.items() if real and not re.match(r"(ANTHROPIC|CLAUDE|CODEX|OPENAI|DATA_HOME|CHINTU)", k)}
        return {**kept, "HOME": os.environ["HOME"] if real else str(self.home), "LANG": "C.UTF-8", "TMPDIR": str(self.temp),
                "PATH": str(self.temp / "bin") + os.pathsep + (os.environ["PATH"] if real else "/usr/bin:/bin"),
                "PYTHONPATH": os.pathsep.join(map(str, SOURCES)), "PYTHONDONTWRITEBYTECODE": "1"}

    # --- the gateway ---
    def gateway(self, *args, **options):
        return subprocess.run([sys.executable, "-m", "chintu_gateway.cli", "--config", str(self.config), *args],
                              env=self.env(), cwd=self.temp, capture_output=True, text=True, timeout=30, **options)

    def start(self):
        agent = ["--provider", "claude-agent"] if "claude" in self.needs else [] if self.setup.get("agent") == "none" else ["--scripted"]
        self.process = self._run("gateway.log", "chintu_gateway.cli", "--config", self.config, "serve", "--port", self.port, *agent)
        self._wait_for_port(self.process, self.port, "gateway.log")

    def start_second(self):
        """Another gateway on the same folder, as when the tray and the service start together: it must give up."""
        done = self.gateway("serve", "--port", str(self.port), "--scripted")
        if done.returncode == 0 or "Another gateway worker owns this database" not in done.stderr + done.stdout:
            raise Failed("the second gateway ended with %d: %s" % (done.returncode, (done.stderr or done.stdout)[-600:]))

    def _run(self, log, module, *args):
        with (self.temp / log).open("ab") as output:
            return subprocess.Popen([sys.executable, "-m", module, *map(str, args)], env=self.env(), cwd=self.temp,
                                    stdout=output, stderr=subprocess.STDOUT, start_new_session=True)

    def _wait_for_port(self, process, port, log):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                return
            except OSError:
                time.sleep(.05)
        raise Failed("it did not start:\n" + self.log(log))

    def log(self, name="gateway.log", size=1500):
        try:
            return (self.temp / name).read_text(errors="replace")[-size:]
        except OSError:
            return ""

    def stop(self, kill=False):
        if self.process is None:
            return
        if kill:
            os.killpg(self.process.pid, signal.SIGKILL)
        elif self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(15)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(5)
            raise Failed("the gateway did not stop within 15 seconds")
        finally:
            self.process = None

    def stop_engine(self):
        if self.engine is not None:
            self.engine.kill()
            self.engine.wait(5)
            self.engine = None

    def close(self):
        try:
            self.stop()
        finally:
            self.stop_engine()
            if "claude" in self.needs:   # the sessions Claude Code saved for this scenario's own folder, and only those
                name = re.sub(r"[^A-Za-z0-9]", "-", str(self.temp))
                for found in (Path.home() / ".claude/projects").glob(name + "*"):
                    shutil.rmtree(found, ignore_errors=True)
            shutil.rmtree(self.temp, ignore_errors=True)

    # --- requests ---
    def headers(self, who):
        if who == "nobody":
            return {"X-Chintu-Protocol": "1"}
        if who == "owner at the computer":
            return {"X-Chintu-Local": (self.folder / "secrets/local.secret").read_text().strip()}
        if who not in self.tokens:
            raise Failed("no device called %r is paired in this scenario" % who)
        return {"X-Chintu-Protocol": "1", "Authorization": "Bearer " + self.tokens[who]}

    def request(self, method, path, who="phone", body=None, headers=None, raw=None, timeout=15):
        """(status, headers, parsed JSON or text)"""
        data = raw.encode() if raw is not None else None if body is None else json.dumps(body).encode()
        sent = {**self.headers(who), **({"Content-Type": "application/json"} if data is not None else {})}
        for key, value in (headers or {}).items():
            sent = {k: v for k, v in sent.items() if k.lower() != key.lower()}
            if value is not None:
                sent[key] = str(value)
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            link.request(method, path, data, sent)
            answer = link.getresponse()
            content = answer.read()
            kind = answer.headers.get("content-type", "")
            value = json.loads(content) if content and "json" in kind and "manifest" not in kind else content.decode("utf-8", "replace")
            return answer.status, {k.lower(): v for k, v in answer.headers.items()}, value
        except OSError as error:
            raise Failed("%s %s got no answer: %s" % (method, path, error)) from None
        finally:
            link.close()

    def events(self, path, who, last, timeout):
        """Events of the live stream, up to the first of kind `last`."""
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        found = []
        try:
            link.request("GET", path, headers={**self.headers(who), "Accept": "text/event-stream"})
            answer = link.getresponse()
            if answer.status != 200:
                raise Failed("the stream answered %d" % answer.status)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                line = answer.readline().decode().strip()
                if line.startswith("data:") and "event_id" in (event := json.loads(line[5:] or "{}")):
                    found.append(event)
                    if event["kind"] == last:
                        return found
        except OSError:
            pass
        finally:
            link.close()
        raise Failed("no %r event came within %s s; seen: %s" % (last, timeout, [e.get("kind") for e in found]))

    def pair(self, name, previous=None):
        done = self.gateway("enroll")
        if done.returncode:
            raise Failed("no pairing code: " + done.stderr[-400:])
        body = {"enrollment_secret": done.stdout.strip(), "client_name": name}
        if previous:
            body["previous_token"] = previous
        status, _, answer = self.request("POST", "/api/v1/pair", "nobody", body)
        if status != 200:
            raise Failed("pairing answered %d: %s" % (status, answer))
        self.tokens[name] = answer["token"]
        self.values[name + ".id"], self.values[name + ".token"] = answer["client_id"], answer["token"]
        return answer

    def value(self, name):
        if name == "local.secret":   # new at every start of the gateway
            return (self.folder / "secrets/local.secret").read_text().strip()
        if name not in self.values and name.startswith("new:"):   # the same new ID wherever the scenario names it
            self.values[name] = str(uuid.uuid4())
        if name not in self.values:
            raise Failed("nothing was saved as ${%s}" % name)
        return self.values[name]

    def fill(self, thing):
        """`${name}` replaced everywhere; a text that is only `${name}` keeps the saved value's type."""
        if isinstance(thing, dict):
            return {key: self.fill(value) for key, value in thing.items()}
        if isinstance(thing, list):
            return [self.fill(value) for value in thing]
        if not isinstance(thing, str):
            return thing
        whole = re.fullmatch(r"\$\{([^}]+)\}", thing)
        return self.value(whole[1]) if whole else re.sub(r"\$\{([^}]+)\}", lambda m: str(self.value(m[1])), thing)

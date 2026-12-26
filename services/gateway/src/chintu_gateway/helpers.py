"""Other computers whose agents may join a squad.

This gateway is paired with each one like a phone, over Tailscale. The pairing is kept in `secrets/helpers.json`,
which no agent may read. A helper that sleeps or is gone is simply not part of the squad.

`chintu-gateway helper add|remove|list` manages them.
"""

import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

FILE = "secrets/helpers.json"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}")
MAX_HELPERS = 3
SECONDS = 8


class HelperError(Exception):
    """`status` is the other gateway's answer; None means it could not be reached."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None   # the token must not follow to another address


def check_url(url):
    parts = urlsplit(url if isinstance(url, str) else "")
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment \
            or parts.path not in ("", "/"):
        raise HelperError("The code must name an https gateway address, such as https://box.tailnet.ts.net.")
    return "https://" + parts.netloc


class Helper:
    def __init__(self, name, url, token=None, opener=None):
        self.name, self.url, self.token = name, url, token
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def call(self, method, path, body=None):
        request = urllib.request.Request(self.url + "/api/v1" + path, None if body is None else json.dumps(body).encode(), {
            "X-Chintu-Protocol": "1", "Content-Type": "application/json", "Accept": "application/json",
            **({"Authorization": "Bearer " + self.token} if self.token else {})}, method=method)
        try:
            with self.opener.open(request, timeout=SECONDS) as answer:
                value = json.loads(answer.read(2_000_000) or b"{}")
        except urllib.error.HTTPError as error:
            error.close()
            raise HelperError("%s must be paired again." % self.name if error.code == 401 else
                              "%s refused (%d)." % (self.name, error.code), error.code) from None
        except (OSError, ValueError):
            raise HelperError("%s could not be reached." % self.name) from None
        if not isinstance(value, dict):
            raise HelperError("%s gave an unexpected answer." % self.name)
        return value

    def offers(self):
        """[(provider, model or None)] of the agents that may read there, and the workspace they would read in."""
        project = next((p["project_id"] for p in self.call("GET", "/projects")["projects"] if "inspect" in p["execution_profiles"]), None)
        if project is None:
            return None, []
        found = []
        for agent in self.call("GET", "/capabilities")["providers"]:
            if agent["available"] and "inspect" in agent["execution_profiles"] and agent["provider"] != "scripted":
                found += [(agent["provider"], model) for model in agent.get("models") or [None]]
        return project, found

    def submit(self, key, project, provider, model, prompt, title):
        return self.call("POST", "/tasks", {
            "submission_key": key, "project_id": project, "provider": provider, "instruction": prompt,
            "execution_profile": "inspect", "title": title[:120], **({"model": model} if model else {})})["task"]

    def task(self, task_id):
        return self.call("GET", "/tasks/" + task_id)

    def cancel(self, task_id, message_id):
        self.call("POST", "/tasks/%s/cancel" % task_id, {"message_id": message_id})


def load(folder, opener=None):
    """{name: Helper}; none when the file is missing. A damaged or shared file raises ValueError."""
    path = Path(folder) / FILE
    if not path.exists():
        return {}
    if path.stat().st_mode & 0o077:
        raise ValueError("%s must be readable only by you (chmod 600)" % path.name)
    try:
        return {name: Helper(name, check_url(entry["url"]), entry["token"], opener)
                for name, entry in list(json.loads(path.read_text()).items())[:MAX_HELPERS] if NAME.fullmatch(name)}
    except (ValueError, KeyError, TypeError, AttributeError, HelperError):
        raise ValueError("%s is damaged; remove it and add the helpers again" % path.name) from None


def _save(folder, found):
    path = Path(folder) / FILE
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=str(path.parent))   # readable by the owner only
    with os.fdopen(fd, "w") as handle:
        json.dump({name: {"url": h.url, "token": h.token} for name, h in found.items()}, handle, indent=2)
    os.replace(temporary, path)


def main(action, folder, name=None, code=None, say=print, opener=None, host="Chintu board"):
    try:
        found = load(folder, opener)
        if action == "list":
            for helper in found.values():
                try:
                    agents = ", ".join(sorted({provider for provider, _ in helper.offers()[1]})) or "no agent may read there"
                except HelperError as error:
                    agents = str(error)
                say("%s (%s): %s" % (helper.name, urlsplit(helper.url).hostname, agents))
            if not found:
                say("No helper computers. On the other computer run `chintu-desktop pairing-code`, then here: "
                    "chintu-desktop helper add NAME")
            return 0
        if not name or not NAME.fullmatch(name):
            raise HelperError("Give the helper a short name, such as Mac.")
        if action == "remove":
            helper = found.pop(name, None)
            if helper is None:
                raise HelperError("There is no helper called %s." % name)
            try:
                helper.call("DELETE", "/clients/me")
                there = "It no longer trusts this computer."
            except HelperError:
                there = "It could not be told; revoke this computer there under Paired devices."
            _save(folder, found)
            say("%s is removed. %s Restart Chintu to apply it." % (name, there))
            return 0
        if name not in found and len(found) >= MAX_HELPERS:
            raise HelperError("There can be at most %d helpers." % MAX_HELPERS)
        try:
            value = json.loads(code or "")
            url, secret = check_url(value["url"]), value["secret"]
        except (ValueError, KeyError, TypeError):
            raise HelperError("That is not a pairing code. Run `chintu-desktop pairing-code` on the other computer.") from None
        paired = Helper(name, url, None, opener).call("POST", "/pair", {"enrollment_secret": secret, "client_name": host[:120]})
        found[name] = Helper(name, url, paired["token"], opener)
        _save(folder, found)
        say("%s is added. Restart Chintu to apply it." % name)
        return 0
    except (HelperError, ValueError, KeyError, OSError) as error:
        say(str(error) if isinstance(error, (HelperError, ValueError)) else "That did not work; nothing was changed.")
        return 1

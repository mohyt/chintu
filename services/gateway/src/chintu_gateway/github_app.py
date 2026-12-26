"""Draft pull requests, with the owner's `gh` sign-in (GhLogin) or as a GitHub App of the owner's own (GitHubApp).

Only the gateway holds either one; the agents have no network and never see them. The App may write code and pull requests in the repositories the owner installed it on, and nothing else. Each use asks
GitHub for a token for one repository. Chintu pushes only a card's own `chintu/…` branch, never with force, and there is
no code here that merges, approves or closes anything.
"""

import base64
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import coding
from .reviews import PreparationError

API = "https://api.github.com"
KEY = "secrets/github-app.pem"
PERMISSIONS = {"contents": "write", "pull_requests": "write"}
ORIGIN = re.compile(r"(?:https://(?:[^/@]+@)?github\.com/|(?:ssh://)?git@github\.com[:/])([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?")
BRANCH = re.compile(r"chintu/[0-9a-f]{8}")
SECONDS = 20
MAX_ANSWER = 5_000_000


def _part(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None   # a token must not follow to another address


class GitHubApp:
    def __init__(self, app_id, key, opener=None):
        self.app_id, self.key = str(app_id), Path(key)
        self.opener = opener or urllib.request.build_opener(NoRedirect())

    def _jwt(self):
        now = int(time.time())
        text = _part(b'{"alg":"RS256","typ":"JWT"}') + b"." + _part(json.dumps(
            {"iat": now - 60, "exp": now + 540, "iss": self.app_id}).encode())
        try:
            done = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(self.key)], input=text, capture_output=True, timeout=SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            raise PreparationError("openssl did not answer on this computer.") from None
        if done.returncode:
            raise PreparationError("The GitHub App's key could not be used.")
        return (text + b"." + _part(done.stdout)).decode()

    def call(self, method, path, token, body=None):
        """GitHub's answer, or None for 404. Errors never carry GitHub's own text."""
        request = urllib.request.Request(API + path, None if body is None else json.dumps(body).encode(), {
            "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json", "User-Agent": "chintu",
            "X-GitHub-Api-Version": "2026-03-10"}, method=method)
        try:
            with self.opener.open(request, timeout=SECONDS) as answer:
                return json.loads(answer.read(MAX_ANSWER))
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == 404:
                return None
            raise PreparationError("GitHub refused the request (%d)." % error.code) from None
        except (OSError, ValueError):
            raise PreparationError("GitHub could not be reached.") from None

    def about(self):
        return self.call("GET", "/app", self._jwt())

    @staticmethod
    def origin(source):
        try:
            match = ORIGIN.fullmatch(coding.git("remote", "get-url", "origin", cwd=Path(source)).strip())
        except PreparationError:
            return None
        return "%s/%s" % match.groups() if match else None

    def repository(self, source):
        """`owner/name` when the folder's origin is on GitHub and the App is installed there, else None."""
        name = self.origin(source)
        return name if name and self.call("GET", "/repos/%s/installation" % name, self._jwt()) else None

    def _token(self, name):
        found = self.call("GET", "/repos/%s/installation" % name, self._jwt())
        if found is None:
            raise PreparationError("The GitHub App is not installed on %s." % name)
        return self.call("POST", "/app/installations/%d/access_tokens" % found["id"], self._jwt(),
                         {"repositories": [name.split("/")[1]], "permissions": PERMISSIONS})["token"]

    def open_pull(self, name, shop, title, body):
        """Push the card's branch and open a draft pull request; returns its address. Safe to repeat."""
        if not BRANCH.fullmatch(shop.branch):
            raise PreparationError("Only a card's own branch can be sent.")
        token = self._token(name)
        about = self.call("GET", "/repos/" + name, token)
        if about is None:
            raise PreparationError("GitHub does not show %s to this sign-in." % name)
        base, start = about["default_branch"], shop.start()
        compared = self.call("GET", "/repos/%s/compare/%s...%s" % (name, urllib.request.quote(base, safe=""), start), token)
        if compared is None or compared.get("status") not in ("identical", "behind"):
            # Pushing would also publish the owner's own commits.
            raise PreparationError("The change starts from commits that are not in %s on GitHub yet." % base)
        shop.push("https://github.com/%s.git" % name, token)
        head = "%s:%s" % (name.split("/")[0], shop.branch)
        found = self.call("GET", "/repos/%s/pulls?state=all&head=%s" % (name, urllib.request.quote(head, safe="")), token)
        pull = found[0] if found else self.call("POST", "/repos/%s/pulls" % name, token, {
            "title": title[:200], "head": shop.branch, "base": base, "draft": True, "body": body[:20000]})
        if not pull:
            raise PreparationError("GitHub did not open the pull request.")
        return "https://github.com/%s/pull/%d" % (name, pull["number"])


class GhLogin(GitHubApp):
    """The same, with the `gh` sign-in this computer already has. Pull requests are then the owner's own."""

    def __init__(self, program="gh", opener=None):
        super().__init__("", "", opener)
        self.program = program

    def _token(self, name=None):
        try:
            done = subprocess.run([self.program, "auth", "token", "--hostname", "github.com"], capture_output=True, text=True,
                                  timeout=SECONDS, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            raise PreparationError("The gh program did not answer on this computer.") from None
        if done.returncode or not done.stdout.strip():
            raise PreparationError("gh is not signed in on this computer. Run `gh auth login` there.")
        return done.stdout.strip()

    def about(self):
        return self.call("GET", "/user", self._token())

    def repository(self, source):
        """`owner/name` when the folder's origin is on GitHub and the owner may push there, else None."""
        name = self.origin(source)
        found = self.call("GET", "/repos/" + name, self._token()) if name else None
        return name if found and (found.get("permissions") or {}).get("push") else None

"""Draft pull requests: what is sent, when nothing is, and that only the owner's yes sends anything."""

import base64
import io
import json
import subprocess
import tempfile
import unittest
import unittest.mock
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import isolated  # noqa: F401 - never the owner's own vault
from chintu_gateway import coding, github_setup
from chintu_gateway.github_app import PERMISSIONS, GhLogin, GitHubApp
from chintu_gateway.reviews import PreparationError

import test_board


class GitHub:
    """Answers like api.github.com; `calls` is what was asked."""

    def __init__(self, **answers):
        self.calls, self.answers = [], {
            "GET /app": {"permissions": {**PERMISSIONS, "metadata": "read"}, "installations_count": 1},
            "GET /repos/example/app/installation": {"id": 7}, "POST /app/installations/7/access_tokens": {"token": "ghs_secret"},
            "GET /repos/example/app": {"default_branch": "main"}, "GET /repos/example/app/compare": {"status": "behind"},
            "GET /repos/example/app/pulls": [], "POST /repos/example/app/pulls": {"number": 5}, **answers}

    def open(self, request, timeout):
        path = request.full_url.removeprefix("https://api.github.com")
        self.calls.append((request.method + " " + path, request.headers["Authorization"], json.loads(request.data or b"null")))
        key = request.method + " " + path.split("?")[0]
        answer = self.answers.get("GET /repos/example/app/compare" if "/compare/" in key else key)
        if answer is None or isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer or 404, "no", {}, io.BytesIO(b"private words"))
        return io.BytesIO(json.dumps(answer).encode())


class Keyed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.pem = Path(folder.name) / "app.pem"
        subprocess.run(["openssl", "genrsa", "-out", str(cls.pem), "2048"], check=True, capture_output=True)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class PullTests(Keyed):
    def shop(self):
        self.sent = []
        return SimpleNamespace(branch="chintu/0a1b2c3d", start=lambda: "c" * 40, push=lambda *a: self.sent.append(a))

    def test_the_key_signs_a_short_lived_token_openssl_can_verify(self):
        head, claims, signature = GitHubApp("12", self.pem)._jwt().split(".")
        pad = lambda text: base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        value = json.loads(pad(claims))
        self.assertEqual((value["iss"], value["exp"] - value["iat"]), ("12", 600))
        (self.root / "sig").write_bytes(pad(signature))
        public = subprocess.run(["openssl", "rsa", "-in", str(self.pem), "-pubout"], capture_output=True).stdout
        (self.root / "pub").write_bytes(public)
        subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(self.root / "pub"), "-signature", str(self.root / "sig")],
                       input=(head + "." + claims).encode(), check=True, capture_output=True)

    def test_a_draft_is_opened_with_a_token_for_that_repository_only(self):
        github = GitHub()
        address = GitHubApp("12", self.pem, github).open_pull("example/app", self.shop(), "Add it", "Body")
        self.assertEqual(address, "https://github.com/example/app/pull/5")
        self.assertEqual(self.sent, [("https://github.com/example/app.git", "ghs_secret")])
        calls = {name.split("?")[0]: value for name, _, value in github.calls}
        self.assertEqual(calls["POST /app/installations/7/access_tokens"], {"repositories": ["app"], "permissions": PERMISSIONS})
        self.assertEqual(calls["POST /repos/example/app/pulls"],
                         {"title": "Add it", "head": "chintu/0a1b2c3d", "base": "main", "draft": True, "body": "Body"})

    def test_nothing_is_pushed_when_it_would_publish_the_owners_commits_or_github_says_no(self):
        for answers, words in (({"GET /repos/example/app/compare": None}, "not in main"), ({"GET /repos/example/app/compare": {"status": "ahead"}}, "not in main"),
                               ({"GET /repos/example/app/installation": None}, "not installed"), ({"GET /repos/example/app": 403}, r"refused the request \(403\)")):
            with self.assertRaisesRegex(PreparationError, words) as caught:
                GitHubApp("12", self.pem, GitHub(**answers)).open_pull("example/app", self.shop(), "x", "y")
            self.assertNotIn("private words", str(caught.exception))
            self.assertEqual(self.sent, [])
        shop = self.shop()
        shop.branch = "main"
        with self.assertRaises(PreparationError):
            GitHubApp("12", self.pem, GitHub()).open_pull("example/app", shop, "x", "y")

    def test_a_second_try_finds_the_same_pull_request(self):
        github = GitHub(**{"GET /repos/example/app/pulls": [{"number": 9}]})
        self.assertTrue(GitHubApp("12", self.pem, github).open_pull("example/app", self.shop(), "x", "y").endswith("/pull/9"))
        self.assertNotIn("POST /repos/example/app/pulls", [name for name, _, _ in github.calls])

    def test_only_a_github_origin_with_the_app_installed_counts(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        app = GitHubApp("12", self.pem, GitHub())
        self.assertIsNone(app.repository(self.root))
        for address, wanted in (("git@github.com:example/app.git", "example/app"), ("https://github.com/example/app", "example/app"),
                                ("ssh://git@github.com/example/app.git", "example/app"), ("https://github.com/example/other.git", None),
                                ("https://github.com.evil.example/example/app", None), ("/srv/app.git", None)):
            subprocess.run(["git", "-C", str(self.root), "config", "remote.origin.url", address], check=True)
            self.assertEqual(app.repository(self.root), wanted, address)

    def test_push_sends_one_branch_and_keeps_the_token_off_the_command_line(self):
        source, there = self.root / "source", self.root / "there.git"
        source.mkdir()
        (source / "a.txt").write_text("a")
        for arguments in (["init", "-q", "-b", "main", str(source)], ["init", "-q", "--bare", str(there)], ["-C", str(source), "add", "."],
                          ["-C", str(source), "-c", "user.name=S", "-c", "user.email=s@example.com", "commit", "-q", "-m", "x"]):
            subprocess.run(["git", *arguments], check=True)
        shop = coding.Workshop(self.root / "card", "0a1b2c3d-x")
        shop.open(source)
        (shop.work / "new.txt").write_text("x")
        shop.save("Add it")
        seen, run = [], subprocess.run
        with unittest.mock.patch("subprocess.run", side_effect=lambda *a, **k: seen.append((a[0], k.get("env"))) or run(*a, **k)):
            shop.push(str(there), "ghs_secret")
        self.assertNotIn("ghs_secret", str(seen[0][0]))
        self.assertNotIn(base64.b64encode(b"x-access-token:ghs_secret").decode(), str(seen[0][0]))
        self.assertIn("Basic", seen[0][1]["GIT_CONFIG_VALUE_0"])
        self.assertEqual(run(["git", "-C", str(there), "branch", "--list"], capture_output=True, text=True).stdout.split(), ["chintu/0a1b2c3d"])


class SetupTests(Keyed):
    def run_it(self, action="on", github=None, **arguments):
        path = self.root / "chintu.json"
        if not path.exists():
            path.write_text('{"board": {"enabled": true}}')
        said = []
        code = github_setup.main(action, SimpleNamespace(directory=self.root), path, say=said.append,
                                 app=lambda i, k: GitHubApp(i, k, github or GitHub()), **arguments)
        return code, "\n".join(said), json.loads(path.read_text())["board"]

    def test_gh_is_used_unless_an_app_is_asked_for(self):
        program = self.root / "gh"
        program.write_text("#!/bin/sh\necho gho_secret\n")
        program.chmod(0o700)
        github = GitHub(**{"GET /user": {"login": "sam"}, "GET /repos/example/app": {"default_branch": "main", "permissions": {"push": True}}})
        with unittest.mock.patch("shutil.which", return_value=str(program)):
            code, said, board = self.run_it(login=lambda p: GhLogin(p, github))
        self.assertEqual((code, board["github"]), (0, {"gh": str(program)}))
        self.assertIn("as sam", said)
        login = GhLogin(str(program), github)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "remote.origin.url", "git@github.com:example/app.git"], check=True)
        self.assertEqual(login.repository(self.root), "example/app")
        sent = []
        shop = SimpleNamespace(branch="chintu/0a1b2c3d", start=lambda: "c" * 40, push=lambda *a: sent.append(a))
        self.assertTrue(login.open_pull("example/app", shop, "x", "y").endswith("/pull/5"))
        self.assertEqual(sent, [("https://github.com/example/app.git", "gho_secret")])
        github.answers["GET /repos/example/app"] = {"permissions": {"push": False}}
        self.assertIsNone(login.repository(self.root), "a repository the owner may only read")
        program.write_text("#!/bin/sh\nexit 1\n")
        with self.assertRaisesRegex(PreparationError, "gh auth login"):
            login.about()

    def test_steps_then_on_then_off(self):
        code, said, board = self.run_it(own_app=True)
        self.assertIn("contents=write&pull_requests=write", said)
        self.assertNotIn("github", board)
        code, said, board = self.run_it(app_id="12", key=str(self.pem))
        self.assertEqual((code, board), (0, {"enabled": True, "github": {"app_id": "12"}}))
        key = self.root / "secrets" / "github-app.pem"
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_it("off")[2], {"enabled": True})
        self.assertEqual(list((self.root / "secrets").iterdir()), [])

    def test_an_app_that_may_do_more_is_refused(self):
        github = GitHub(**{"GET /app": {"permissions": {**PERMISSIONS, "administration": "write"}}})
        code, said, board = self.run_it(github=github, app_id="12", key=str(self.pem))
        self.assertEqual((code, board), (1, {"enabled": True}))
        self.assertEqual(list((self.root / "secrets").iterdir()), [])


class Pulls:
    def __init__(self, fails=None):
        self.opened, self.fails = [], fails

    def repository(self, source):
        return "example/app"

    def open_pull(self, name, shop, title, body):
        if self.fails:
            raise self.fails
        self.opened.append((name, shop.branch, title, body))
        return "https://github.com/example/app/pull/5"


class PullCardTests(test_board.CodeCardTests):
    verdicts = ["VERDICT: approve\nFine."] * 2

    def pulls(self, **kwargs):
        import dataclasses
        board = self.app.state.board
        board.config = dataclasses.replace(board.config, pulls=Pulls(**kwargs))
        return board.config.pulls

    def test_the_owner_is_told_and_only_accepting_sends_it(self):
        pulls = self.pulls()
        card_id = self.code()
        self.wait_card(card_id, "review")
        self.assertIn("draft pull request in example/app", self.call("GET", "/decisions")["decisions"][0]["detail"])
        self.assertEqual(pulls.opened, [])
        self.decide("approve")
        self.assertIn("https://github.com/example/app/pull/5", self.wait_card(card_id, "done")["history"][-1]["text"])
        self.assertEqual(pulls.opened[0][2], "Add a file")

    def test_a_failure_keeps_the_branch(self):
        for error in (PreparationError("No."), KeyError("x")):
            self.pulls(fails=error)
            card_id = self.code()
            self.wait_card(card_id, "review")
            self.decide("approve")
            self.assertIn("was not opened", self.wait_card(card_id, "done")["history"][-1]["text"])
            self.assertIn("chintu/" + card_id[:8], self.git("branch", "--list"))
            self.adapter.verdicts[:] = ["VERDICT: approve\nFine."]

    def test_trust_never_sends_anything_out(self):
        pulls = self.pulls()
        with self.app.state.store.transaction() as db:
            db.execute("INSERT INTO trust(label, agent, since) VALUES ('code', 'scripted', '2026-01-01T00:00:00.000000Z')")
        self.assertIn("Nothing was pushed", self.wait_card(self.code(), "done")["history"][-1]["text"])
        self.assertEqual(pulls.opened, [])


if __name__ == "__main__":
    unittest.main()

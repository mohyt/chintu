"""Git for a `code` card. Only the gateway runs git; the agents get plain files.

A card has one private folder: ``repo.git``, a bare copy of the owner's repository, and ``work``, its files without
any ``.git``. The coding agent can write only in ``work``, so nothing it leaves there (hooks, settings, a planted
``.git``) can reach the git that the gateway runs. The owner's repository is only read, until the owner accepts:
then the result is added to it as one new branch. Nothing is pushed, merged or checked out.
"""

import base64
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .reviews import PreparationError

SECONDS = 120
MAX_REPOSITORIES = 200
DEPTH = 3
SKIP = {"node_modules", "vendor", "venv", "target", "build", "dist"}
MAX_DIFF = 400_000
# What running tests leaves behind; files the repository already tracks are not affected.
LEFTOVERS = "__pycache__/\n*.pyc\n.pytest_cache/\nnode_modules/\n.venv/\n.gradle/\n"
SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "protocol.ext.allow=never",
        "-c", "user.name=Chintu", "-c", "user.email=chintu@localhost", "-c", "commit.gpgsign=false")


def git(*arguments, cwd=None, settings=None):
    """Run git without the owner's hooks or prompts. Raises PreparationError, never with git's own output."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1")
    # Settings that hold a secret go through the environment: other programs can read a command line.
    for number, (name, value) in enumerate((settings or {}).items()):
        env.update({"GIT_CONFIG_COUNT": str(number + 1), "GIT_CONFIG_KEY_%d" % number: name, "GIT_CONFIG_VALUE_%d" % number: value})
    try:
        done = subprocess.run(["git", *SAFE, *map(str, arguments)], cwd=cwd, env=env, capture_output=True, text=True,
                              errors="replace", timeout=SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        raise PreparationError("Git did not answer on this computer.") from None
    if done.returncode:
        raise PreparationError("Git could not %s for this card." % next((a for a in arguments if str(a).isalpha()), "run"))
    return done.stdout


# Files that decide what runs elsewhere, with whose rights, or who must approve: the owner always looks at these.
GUARDED = re.compile(r"(?:^|/)(?:\.github|\.gitlab-ci\.yml|\.circleci|\.husky|\.gitmodules|\.gitattributes|CODEOWNERS|Jenkinsfile|"
                     r"Dockerfile[^/]*|Makefile|AGENTS\.md|CLAUDE\.md|\.claude|\.codex|\.mcp\.json|"
                     r"package(?:-lock)?\.json|pyproject\.toml|setup\.py|requirements[^/]*\.txt|[^/]*\.lock|[^/]*\.gradle(?:\.kts)?)(?:/|$)")
MAX_UNSEEN = 400


def guarded(diff):
    """Whether a change must be shown to the owner even when the agent is trusted: it touches such a file, it is long,
    or it holds something the diff cannot show."""
    lines = diff.splitlines()
    names = [line[4:].split("\t")[0].strip('"') for line in lines if line.startswith(("--- ", "+++ "))]
    names += [part for line in lines if line.startswith("diff --git ") for part in line[11:].split(" ")]
    changed = sum(line[:1] in "+-" and not line.startswith(("+++ ", "--- ")) for line in lines if line)
    return (changed > MAX_UNSEEN or len(diff) >= MAX_DIFF or any(line.startswith(("Binary files", "GIT binary", "new mode", "new file mode 12"))
            for line in lines) or any(GUARDED.search(re.sub(r"^[ab]/", "", name)) for name in names if name != "/dev/null"))


def repositories(projects):
    """{choice: folder} for the git repositories in the workspaces where an agent may both read and write."""
    found = {}
    for key, project in projects.items():
        if not {"inspect", "develop"} <= set(project["execution_profiles"]):
            continue
        root = Path(project["path"]).resolve()
        level = [root]
        for depth in range(DEPTH + 1):
            below = []
            for folder in level:
                if (folder / ".git").exists():
                    found[key if folder == root else "%s/%s" % (key, folder.relative_to(root))] = folder
                    if len(found) >= MAX_REPOSITORIES:
                        return found
                elif depth < DEPTH:
                    try:
                        below += [f for f in sorted(folder.iterdir()) if f.is_dir() and not f.is_symlink()
                                  and not f.name.startswith(".") and f.name not in SKIP]
                    except OSError:
                        continue
            level = below[:2000]
    return found


class Workshop:
    """The private folder of one card."""

    def __init__(self, folder, card_id):
        self.folder = Path(folder)
        self.repo, self.work = self.folder / "repo.git", self.folder / "work"
        self.branch = "chintu/" + card_id[:8]

    def _git(self, *arguments):
        return git("--git-dir=%s" % self.repo, "--work-tree=%s" % self.work, *arguments, cwd=self.folder)

    def open(self, source):
        """Copy the repository's last commit, unless this card already has its files."""
        if (self.folder / "ready").is_file():
            return
        shutil.rmtree(self.folder, ignore_errors=True)
        self.work.mkdir(parents=True)
        self.folder.chmod(0o700)
        git("clone", "--bare", "--no-local", "--quiet", Path(source), self.repo)
        (self.repo / "info").mkdir(exist_ok=True)
        (self.repo / "info" / "exclude").write_text(LEFTOVERS)
        self._git("branch", "--force", "base", "HEAD")
        self._git("symbolic-ref", "HEAD", "refs/heads/" + self.branch)
        self._git("update-ref", "refs/heads/" + self.branch, "base")
        self._git("checkout", "--force", "--quiet", self.branch, "--", ".")
        (self.folder / "ready").write_text("%d\n" % time.time())

    def save(self, title):
        """Commit what the agent left and write the whole change to ``change.diff``. Returns (diff, summary of files)."""
        # A repository planted inside the files would have its own settings, which git obeys when it looks inside.
        for place, folders, files in os.walk(self.work):
            for name in [n for n in folders + files if n.lower() == ".git"]:
                planted = Path(place) / name
                if planted.is_dir() and not planted.is_symlink():
                    shutil.rmtree(planted)
                else:
                    planted.unlink()
            folders[:] = [n for n in folders if n.lower() != ".git"]
        self._git("add", "--all")
        if self._git("status", "--porcelain").strip():
            self._git("commit", "--quiet", "--message", title[:200])
        diff = self._git("diff", "--no-ext-diff", "--no-textconv", "base", self.branch)
        stat = self._git("diff", "--no-ext-diff", "--stat=100", "base", self.branch)
        cut = "\n[The rest of this diff was cut off.]\n" if len(diff) > MAX_DIFF else ""
        (self.folder / "change.diff").write_text(diff[:MAX_DIFF] + cut)
        return diff, stat.strip()

    def deliver(self, source):
        """Add the branch to the owner's repository. Its files, index and current branch stay as they are."""
        self._git("rev-parse", "--verify", "refs/heads/" + self.branch)
        git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", self.repo, "refs/heads/%s:refs/heads/%s" % (self.branch, self.branch),
            cwd=Path(source))
        return self.branch

    def start(self):
        """The commit of the owner's repository the change starts from."""
        return self._git("rev-parse", "--verify", "refs/heads/base").strip()

    def push(self, address, token):
        """Send only this card's branch, without force, with a token no other program sees."""
        basic = base64.b64encode(("x-access-token:" + token).encode()).decode()
        git("--git-dir=%s" % self.repo, "-c", "credential.helper=", "push", "--quiet", "--no-verify", address,
            "refs/heads/%s:refs/heads/%s" % (self.branch, self.branch), cwd=self.folder,
            settings={"http.https://github.com/.extraHeader": "Authorization: Basic " + basic})


def verdict(text):
    """Whether the reviewer approved. Anything but a clear yes on the first line counts as no."""
    first = (text or "").strip().split("\n", 1)[0]
    return bool(re.fullmatch(r"\W*verdict\W+approve\W*", first, re.I))

"""What a `code-review` card reads: the open pull requests of its repositories, fetched by the gateway.

The reviewing agent has no network and no `gh`. The gateway asks the owner's own `gh` login for each repository's
open pull requests (or, when there are none, its latest commits) and writes the diffs into a private folder, which is
the only folder that run can read. Nothing here writes to GitHub.
"""

import json
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
MAX_REPOSITORIES = 10
MAX_CHANGES = 10
MAX_DIFF = 200_000
SECONDS = 30


class PreparationError(Exception):
    """Why a run cannot start, in words the owner may read."""


def _line(text, limit=200):
    return " ".join(str(text or "").split())[:limit]


def _gh(run, gh, *arguments):
    """The command's output, or None when it failed."""
    try:
        done = run([gh, *arguments], capture_output=True, text=True, errors="replace", timeout=SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _json(text):
    try:
        value = json.loads(text) if text is not None else None
    except ValueError:
        return None
    return value if isinstance(value, list) else None


def changes(run, gh, repository):
    """[(file name, heading, command that prints the diff)] for a repository, or None when GitHub did not answer."""
    pulls = _json(_gh(run, gh, "pr", "list", "--repo", repository, "--state", "open", "--limit", str(MAX_CHANGES),
                      "--json", "number,title,author,url,isDraft,baseRefName"))
    if pulls is None:
        return None
    if pulls:
        return [("pr-%d.diff" % p["number"],
                 "Pull request #%d%s: %s (by %s, into %s) %s" % (p["number"], " (draft)" if p.get("isDraft") else "", _line(p["title"]),
                                                               _line((p.get("author") or {}).get("login")), _line(p.get("baseRefName")), p["url"]),
                 ("pr", "diff", str(p["number"]), "--repo", repository)) for p in pulls]
    commits = _json(_gh(run, gh, "api", "repos/%s/commits?per_page=5" % repository))
    if commits is None:
        return None
    return [("commit-%s.diff" % c["sha"][:10], "Commit %s: %s" % (c["sha"][:10], _line(c["commit"]["message"].split("\n")[0])),
             ("api", "-H", "Accept: application/vnd.github.diff", "repos/%s/commits/%s" % (repository, c["sha"])))
            for c in commits if re.fullmatch(r"[0-9a-f]{40}", str(c.get("sha")))]


def prepare(folder, repositories, run=subprocess.run, which=shutil.which):
    """Fill ``folder`` with README.md and one diff per change. Raises PreparationError when there is nothing to read."""
    gh = which("gh")
    if not gh:
        raise PreparationError("The GitHub CLI is not installed on this computer, so there was nothing to review.")
    folder = Path(folder)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, mode=0o700)
    index, wanted, unread = ["# Changes to review", ""], [], []
    names = list(dict.fromkeys(repositories))
    good = [r for r in names if REPOSITORY.fullmatch(r) and ".." not in r][:MAX_REPOSITORIES]
    with ThreadPoolExecutor(max_workers=4) as pool:
        found = dict(zip(good, pool.map(lambda r: changes(run, gh, r), good)))
        for repository in names:
            listed = found.get(repository)
            index += ["## " + _line(repository), ""]
            if listed is None:
                unread.append(repository)
                index += ["Could not be read from GitHub.", ""]
                continue
            index += [] if listed else ["No open pull requests and no commits.", ""]
            place = folder / repository.replace("/", "__")
            place.mkdir()
            wanted += [(place / name, heading, command) for name, heading, command in listed]
            index += ["- %s: `%s/%s`" % (heading, place.name, name) for name, heading, _ in listed] + [""]
        for (path, _, _), diff in zip(wanted, pool.map(lambda w: _gh(run, gh, *w[2]), wanted)):
            text = "The diff could not be read from GitHub.\n" if diff is None else diff
            path.write_text(text if len(text) <= MAX_DIFF else text[:MAX_DIFF] + "\n[The rest of this diff was cut off.]\n")
    if len(unread) == len(names):
        raise PreparationError("None of the repositories could be read from GitHub. Check their names and `gh auth status` on the computer.")
    (folder / "README.md").write_text("\n".join(index))
    return folder

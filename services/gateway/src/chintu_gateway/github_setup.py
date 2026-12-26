"""`chintu-gateway github on|off|status`: let accepted code cards open draft pull requests through the owner's GitHub App."""

import json
import os
import secrets
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from .codex_setup import _write
from .github_app import KEY, PERMISSIONS, GitHubApp
from .reviews import PreparationError


def steps():
    address = "https://github.com/settings/apps/new?" + urlencode({
        "name": "chintu-" + secrets.token_hex(3), "url": "https://github.com/mohyt/chintu", "public": "false",
        "webhook_active": "false", **PERMISSIONS})
    return ["1. Open this page, check the form and press Create GitHub App:", "   " + address,
            "2. Note the App ID, then press Generate a private key; a .pem file is downloaded.",
            "3. Press Install App and choose only the repositories Chintu may send changes to.",
            "4. On this computer: chintu-desktop github on --app-id NUMBER --key FILE.pem"]


def _store(source, target):
    text = Path(source).expanduser().read_bytes()
    if len(text) > 20_000 or b"PRIVATE KEY-----" not in text:
        raise PreparationError("That file is not a private key.")
    target.parent.mkdir(mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=str(target.parent))   # made readable by the owner only
    with os.fdopen(fd, "wb") as handle:
        handle.write(text)
    return Path(temporary)


def main(action, config, path, app_id=None, key=None, say=print, app=GitHubApp):
    path = Path(path).resolve()
    value = json.loads(path.read_text())
    board = value.get("board") or {}
    target = config.directory / KEY
    if action == "status":
        say("Pull requests are on, as GitHub App %s." % board["github"]["app_id"] if board.get("github") else "Pull requests are off.")
        return 0
    if action == "off":
        board.pop("github", None)
        if "board" in value:
            _write(path, value)
        target.unlink(missing_ok=True)
        say("Pull requests are off and the key is removed here. Restart Chintu. To remove the App itself, delete it on GitHub.")
        return 0
    if not app_id or not key:
        for line in steps():
            say(line)
        return 0 if not app_id and not key else 1
    fresh = None
    try:
        if not str(app_id).isdigit():
            raise PreparationError("The App ID is a number.")
        fresh = _store(key, target)
        about = app(app_id, fresh).about()
        if about is None:
            raise PreparationError("GitHub does not know this App.")
        given = {k: v for k, v in (about.get("permissions") or {}).items() if k != "metadata"}
        if given != PERMISSIONS:
            raise PreparationError("The App must have exactly these permissions: Contents and Pull requests, both read and write.")
        os.replace(fresh, target)
        value["board"] = {**board, "github": {"app_id": str(app_id)}}
        _write(path, value)
    except (PreparationError, OSError) as error:
        say("Nothing was changed. %s" % (error if isinstance(error, PreparationError) else "The key file could not be read."))
        return 1
    finally:
        if fresh is not None:
            fresh.unlink(missing_ok=True)
    say("Pull requests are on. Restart Chintu to apply it. You can delete the downloaded key file.")
    if not board.get("enabled"):
        say("The board is still off on this computer, so no card can use it yet.")
    if not about.get("installations_count"):
        say("The App is not installed on any repository yet: press Install App on its GitHub page.")
    return 0

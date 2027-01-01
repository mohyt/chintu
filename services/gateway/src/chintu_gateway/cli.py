import argparse
import fcntl
import json
import os
import stat
import sys
from pathlib import Path
from uuid import UUID

from .app import DEFAULT_PORT, Settings, create_app, local_secret_path
from .contract import DEFAULT_CONTRACT
from .config import CONFIG_NAME, load_config
from .errors import ApiError
from .store import Store


def _private_log_files(log_file):
    """Owner-only operator logs: an explicit CHINTU_LOG_FILE and whatever regular file stdout points at."""
    targets = [Path(log_file)] if log_file else []
    try:
        info = os.fstat(1)
        if stat.S_ISREG(info.st_mode):
            targets.append(Path("/dev/fd/1"))
    except OSError:
        pass
    for target in targets:
        try:
            if target == Path("/dev/fd/1"):
                os.fchmod(1, 0o600)
            else:
                os.chmod(target, 0o600)
        except OSError:
            pass


MAC_TAILSCALE_APP_BINARY = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def tailscale_installed(which=None, exists=os.path.exists, platform=sys.platform):
    """The daemon is only reachable from the phone over the tailnet, so say so loudly at start when it is missing."""
    import shutil
    if (which or shutil.which)("tailscale"):
        return True
    return platform == "darwin" and exists(MAC_TAILSCALE_APP_BINARY)


def _pair_url(settings, port):
    path = local_secret_path(settings)
    try:
        secret = path.read_text().strip()
    except OSError:
        raise ValueError("The gateway is not running, or has not written its local secret yet") from None
    if not secret:
        raise ValueError("The local secret file is empty; restart the gateway")
    return f"http://127.0.0.1:{port}/pair?key={secret}"


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Private Chintu text gateway")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--database", type=Path)
    source.add_argument("--config", type=Path, help="Reviewed local operator JSON configuration "
                        "(default: $CHINTU_HOME/config/chintu.json when CHINTU_HOME is set)")
    subparsers = parser.add_subparsers(dest="command", required=True)
    enrollment = subparsers.add_parser("enroll", help="Print one local, expiring enrollment secret")
    enrollment.add_argument("--ttl", type=int, default=300)
    pair_url = subparsers.add_parser("pair-url", help="Print the owner-only pairing page link (reads the local secret)")
    pair_url.add_argument("--port", type=int, default=DEFAULT_PORT)
    revoke = subparsers.add_parser("revoke", help="Offline: revoke one paired phone, or every one")
    revoked = revoke.add_mutually_exclusive_group(required=True)
    revoked.add_argument("--client-id", type=UUID)
    revoked.add_argument("--all", action="store_true")
    serve = subparsers.add_parser("serve", help="Bind to loopback; use Tailscale Serve for private HTTPS")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    serve.add_argument("--scripted", action="store_true", help="Explicitly enable the no-I/O scripted fixture")
    serve.add_argument("--provider", choices=("claude", "codex", "claude-agent"),
                       help="Explicitly select one enabled real provider (claude-agent uses the Claude Agent SDK)")
    check = subparsers.add_parser("check-config", help="Validate config without provider probes, login checks or inference")
    check.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    helper = subparsers.add_parser("helper", help="Other computers whose agents may join a squad")
    helper.add_argument("action", choices=("add", "remove", "list"))
    helper.add_argument("name", nargs="?", help="a short name for the other computer, such as Mac")
    github = subparsers.add_parser("github", help="Let accepted code cards open draft pull requests with this computer's gh sign-in")
    github.add_argument("action", choices=("on", "off", "status"))
    github.add_argument("--app", action="store_true", help="use a GitHub App of your own instead, and explain how to make it")
    github.add_argument("--app-id", help="the App ID GitHub shows")
    github.add_argument("--key", help="the private key file GitHub gave you")
    for agent, use in (("codex", "Let Chintu use Codex beside Claude"), ("grok", "Let Grok join the squads of your cards, only to read")):
        other = subparsers.add_parser(agent, help=use + ", after checking its limits on this computer")
        other.add_argument("action", choices=("on", "off", "status"))
        other.add_argument("--models", default="", help="models to offer, separated by commas, the default first")
        other.add_argument("--executable", help="the %s program (default: the one on your PATH)" % agent)
    screen = subparsers.add_parser("screen", help="Let chats on your paired devices use this computer's screen; off by default")
    screen.add_argument("action", choices=("on", "off", "status"))
    screen.add_argument("--pictures", action="store_true", help="also let Claude see pictures of the screen, for what has no readable text")
    screen.add_argument("--decisions", action="store_true", help="ask OpenAI's Decisions API about steps the rules don't know, with your own key")
    reconcile = subparsers.add_parser("reconcile", help="Offline: record externally confirmed stop and clear quarantine")
    reconcile.add_argument("--task-id", required=True, type=UUID)
    reconcile.add_argument("--confirmed-stopped", required=True, action="store_true")
    reconcile.add_argument("--record", required=True, type=Path)
    args = parser.parse_args()
    if args.config is None and args.database is None:
        home = os.environ.get("CHINTU_HOME", "").strip()
        if not home:
            parser.error("one of --config or --database is required (or set CHINTU_HOME)")
        folder = Path(home).expanduser()
        flat = folder / "gateway.local.json"
        args.config = flat if flat.is_file() and not (folder / CONFIG_NAME).is_file() else folder / CONFIG_NAME
    try:
        config = load_config(args.config, getattr(args, "contract", DEFAULT_CONTRACT)) if args.config else None
        settings = config.settings if config else Settings(args.database, contract_path=getattr(args, "contract", DEFAULT_CONTRACT))
        if args.command == "check-config":
            if config is None:
                raise ValueError("check-config requires --config")
            print(json.dumps({"config_valid": True, "enabled_runtimes": [name for name, value in config.runtimes.items() if value["enabled"]],
                "projects": list(settings.projects), "provider_selected": False,
                "runtime_verified": False, "inference_performed": False}))
            return
        if args.command == "helper":
            if config is None:
                raise ValueError("helper requires --config")
            from . import helpers
            # The code holds a secret, so it is read from the terminal and never given as an argument.
            code = input("Pairing code from `chintu-desktop pairing-code` on the other computer: ") if args.action == "add" else None
            sys.exit(helpers.main(args.action, config.directory, args.name, code))
        if args.command == "github":
            if config is None:
                raise ValueError("github requires --config")
            from . import github_setup
            sys.exit(github_setup.main(args.action, config, args.config, args.app_id, args.key, args.app))
        if args.command == "screen":
            if config is None:
                raise ValueError("screen requires --config")
            from . import screen_setup
            sys.exit(screen_setup.main(args.action, args.config, check=type(config).check, ask=screen_setup.ask_permission, pictures=args.pictures, decisions=args.decisions))
        if args.command in ("codex", "grok"):
            if config is None:
                raise ValueError("%s requires --config" % args.command)
            from . import agent_setup
            sys.exit(agent_setup.main(args.command, args.action, config, args.config,
                                      [m.strip() for m in args.models.split(",") if m.strip()], args.executable))
        if args.command == "pair-url":
            print(_pair_url(settings, args.port))
            return
        if args.command == "revoke":
            if not settings.database.is_file():
                raise ValueError("Revocation requires an existing gateway database")
            store = Store(settings.database, token_ttl_days=settings.token_ttl_days)
            count = store.revoke_all() if args.all else int(store.revoke(str(args.client_id)))
            print(json.dumps({"revoked": count}))
            return
        if args.command == "reconcile":
            if not settings.database.is_file():
                raise ValueError("Reconciliation requires an existing gateway database")
            store = Store(settings.database)
            with open(str(store.path) + ".worker.lock", "a+") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError("Stop the gateway before recording local reconciliation") from None
                snapshot = store.reconcile(str(args.task_id), args.record)
            print(json.dumps({"task_id": snapshot["task_id"], "state": snapshot["state"],
                              "workspace_quarantine_cleared": True, "task_relaunched": False}))
            return
        others = ()
        if args.command == "serve" and args.provider:
            if args.scripted or config is None:
                raise ValueError("--provider requires --config and cannot be combined with --scripted")
            settings, adapter = config.selected(args.provider)
            others = config.others(args.provider)
        else:
            from chintu_adapters import ScriptedAdapter
            adapter = ScriptedAdapter() if getattr(args, "scripted", False) else None
    except (ValueError, OSError, ApiError) as error:
        # Validation exceptions must not dump configuration contents or credentials.
        parser.error(str(error) if isinstance(error, (ValueError, ApiError)) else "Could not access local operator configuration or record")
    if args.command == "enroll":
        print(Store(settings.database).create_enrollment(args.ttl))
        return
    import uvicorn
    try:
        app = create_app(settings, adapter=adapter, others=others)
    except (ValueError, OSError) as error:
        parser.error(str(error) if isinstance(error, ValueError) else "Could not access local workspace or evidence record")
    import logging
    # Operator log: task lifecycle, provider progress and pairing go to stdout (logs/ in the Chintu folder under the tray).
    log_file = os.environ.get("CHINTU_LOG_FILE")
    logging.basicConfig(level=logging.DEBUG if os.environ.get("CHINTU_LOG_LEVEL") == "DEBUG" else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S",
                        **({"filename": log_file} if log_file else {}))
    _private_log_files(log_file)
    logging.getLogger("chintu").info("Chintu gateway starting: provider=%s port=%s", getattr(adapter, "provider", "none"), args.port)
    if not tailscale_installed():
        logging.getLogger("chintu").warning(
            "Tailscale is not installed on this computer; the phone cannot reach the gateway until it is "
            "(https://tailscale.com/download), and Tailscale Serve is enabled for port %s", args.port)
    if sys.platform == "darwin" and config is not None and config.screen is not None:
        import asyncio
        from contextlib import suppress
        from chintu_adapters.screen import Desktop, ScreenError
        with suppress(ScreenError, OSError):   # macOS shows its question once, and to the application that wants to act
            helper = Desktop(pictures=config.screen.pictures)
            asyncio.run(helper.ask("permission", ask=True))
            helper.stop()
    # Open event streams never finish on their own; give them a few seconds, then let the restart proceed.
    uvicorn.run(app, host="127.0.0.1", port=args.port, workers=1, access_log=False, timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()

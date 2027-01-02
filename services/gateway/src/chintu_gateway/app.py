import asyncio
import os
import re
import secrets
import sqlite3
import time
from collections import deque
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from uuid import UUID, uuid4

from chintu_adapters import AdapterCapabilities, RuntimeEvidence
from chintu_adapters.live import Words
from chintu_adapters.types import tool_catalog

import logging

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from .contract import Contract, DEFAULT_CONTRACT
from .auth_env import assert_auth_environment
from .errors import ApiError, unavailable
from .manager import Manager
from .store import Store
from .systems import TailscaleDiscovery
from . import ataria as atarias, ataria_web, handover, notes, okf, pairing_page, sessions as saved_sessions, trash, web
from . import board as boards, coding
from . import workspace as workspaces
from .stream import EventHub, StreamRegistry, frame


@dataclass(frozen=True)
class Settings:
    database: Path
    projects: dict = field(default_factory=lambda: {
        "fixture": {"display_name": "Scripted fixture", "path": Path.cwd(),
                    "execution_profiles": ["inspect", "develop"]}
    })
    contract_path: Path = DEFAULT_CONTRACT
    queue_limit: int = 10
    enable_worker: bool = True
    runtime_evidence: RuntimeEvidence | None = None
    login_method: str | None = None
    notes_dir: Path | None = None
    secret_file: Path | None = None  # local.secret; beside the database when not set
    vault: Path | None = None  # the Markdown vault; notes go to its inbox unless notes_dir names a folder
    token_ttl_days: int = 30
    # The owner's home folder: saved agent sessions, the Trash and the notes folder are found under it.
    home: Path | None = None
    # Event stream: heartbeat keeps proxies and the phone's read timeout alive; streams are recycled after max seconds.
    stream_heartbeat_seconds: float = 15
    stream_max_seconds: float = 900
    stream_check_seconds: float = 5
    # Optional Ataria engine on this machine (docs/13-ataria.md); None hides the Ataria tab on the phone.
    ataria: atarias.AtariaConfig | None = None
    # The board (board.py); off unless chintu.json turns it on.
    board: boards.BoardConfig = field(default_factory=boards.BoardConfig)


DEFAULT_PORT = 8765
TAG = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
PAIR_ATTEMPTS, PAIR_WINDOW_SECONDS = 10, 60


def local_secret_path(settings: Settings) -> Path:
    """Per-start proof that a caller runs as the owner on this machine; mode 0600."""
    return settings.secret_file or Path(settings.database).resolve().parent / "local.secret"


def write_local_secret(settings: Settings, secret: str) -> None:
    path = local_secret_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, secret.encode())
    finally:
        os.close(fd)
    os.chmod(path, 0o600)


class RateLimiter:
    """Fixed in-memory budget: at most ``limit`` attempts per rolling ``window`` seconds."""

    def __init__(self, limit=PAIR_ATTEMPTS, window=PAIR_WINDOW_SECONDS):
        self.limit, self.window = limit, window
        self.attempts = deque()

    def retry_after(self, now=None):
        """0 when an attempt may proceed (and is recorded); otherwise seconds to wait."""
        now = time.monotonic() if now is None else now
        while self.attempts and now - self.attempts[0] >= self.window:
            self.attempts.popleft()
        if len(self.attempts) >= self.limit:
            return max(1, int(self.window - (now - self.attempts[0])) + 1)
        self.attempts.append(now)
        return 0


class BodyLimit:
    """Bound chunked bodies as well as Content-Length before JSON parsing."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        data = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(data) + len(chunk) > 64 * 1024:
                error = ApiError(413, "invalid_request", "Request body exceeds 64 KiB.")
                return await JSONResponse(error.body, 413)(scope, receive, send)
            data.extend(chunk)
            if not message.get("more_body", False):
                break
        delivered = False

        async def bounded_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(data), "more_body": False}
            return await receive()

        return await self.app(scope, bounded_receive, send)


# Agents with a terminal program of their own: its name, and where it keeps a session's folder.
TERMINALS = {"claude-agent": ("Claude Code", saved_sessions.claude_session_folder),
             "codex": ("Codex", saved_sessions.codex_session_folder)}


def check_agent(adapter, login_method, evidence, settings, contract):
    """Refuse an agent whose configuration, sign-in or measured limits are not in order."""
    caps = adapter.capabilities()
    contract.validate("ProviderCapabilities", {**asdict(caps), "execution_profiles": list(caps.execution_profiles),
                                              "models": list(caps.models)})
    if caps.provider == "claude-agent":
        # The SDK provider is enabled by explicit configuration; it carries no CLI protocol evidence.
        assert_auth_environment(caps.provider)
        if not caps.available or not settings.projects:
            raise ValueError("The claude-agent runtime must be available with at least one registered workspace")
        for config in settings.projects.values():
            if not Path(config["path"]).is_absolute() or not Path(config["path"]).is_dir():
                raise ValueError("A real provider requires existing, absolute registered workspace directories")
    elif caps.provider != "scripted":
        assert_auth_environment(caps.provider)
        if (caps.provider not in {"claude", "codex", "grok"} or not caps.available or evidence is None
                or getattr(adapter, "evidence", None) != evidence
                or login_method not in {"subscription", "api_key"}
                or not evidence.auth_verified or not evidence.protocol_verified
                or not evidence.confinement_verified or not evidence.cancellation_verified
                or not evidence.record.strip()):
            raise ValueError("Explicit account method and reviewed, available runtime evidence are required")
        record = Path(evidence.record)
        if not record.is_file() or record.stat().st_size > 65536 or not record.read_bytes().strip():
            raise ValueError("Runtime evidence must reference an existing, nonempty local review record")
        for config in settings.projects.values():
            if not Path(config["path"]).is_absolute() or not Path(config["path"]).is_dir():
                raise ValueError("A real provider requires existing, absolute registered workspace directories")
        if not settings.projects:
            raise ValueError("A real provider requires at least one registered workspace")


def create_app(settings: Settings, adapter=None, systems_discovery=None, others=()):
    # Protect SQLite side files. Ubuntu runs one private owner process.
    os.umask(0o077)
    contract = Contract(settings.contract_path)
    projects = []
    for project_id, config in settings.projects.items():
        projects.append(contract.validate("Project", {"project_id": project_id,
            "display_name": config["display_name"], "execution_profiles": config["execution_profiles"]}))
    contract.validate("Projects", {"projects": projects})
    # Every agent this computer may run: the main one first, then the others the owner turned on.
    adapters = {}
    for one, login_method, evidence in ([(adapter, settings.login_method, settings.runtime_evidence)] if adapter is not None else []) + list(others):
        check_agent(one, login_method, evidence, settings, contract)
        if one.capabilities().provider in adapters:
            raise ValueError("An agent may be registered once")
        adapters[one.capabilities().provider] = one
    store = Store(settings.database, settings.queue_limit,
                  project_paths={key: value["path"] for key, value in settings.projects.items()},
                  token_ttl_days=settings.token_ttl_days)
    owner_home = Path(os.path.realpath(settings.home or Path.home()))
    store.session_saved = lambda provider, folder, session_id: saved_sessions.session_saved(
        owner_home, provider, folder, session_id)
    store.session_in_use = lambda session_id, pid, started: saved_sessions.codex_locked(owner_home, session_id) or \
        handover.in_use(session_id, pid, started, handover.process_table())
    local_secret = secrets.token_urlsafe(32)   # written at startup, once this process owns the database
    hub, streams = EventHub(), StreamRegistry()
    store.listeners.append(hub.notify)
    pair_limiter = RateLimiter()
    manager = Manager(store, contract, adapters, settings.projects)
    discovery = systems_discovery if systems_discovery is not None else TailscaleDiscovery()
    board = boards.Board(store, settings.board) if settings.board.enabled else None
    board_hub = EventHub()
    if board is not None:
        board.wakeup = board_hub
        store.listeners.append(board_hub.notify)   # a task event may end a card's run
        settings.board.sink.target = board.from_agent

    def capability_of(provider=None):
        """What one agent can do; the main one's without a name. An agent that is not here can do nothing."""
        found = adapters.get(provider, adapter if provider is None else None)
        return found.capabilities() if found is not None else AdapterCapabilities(
            provider or "scripted", False, (), False, False, False, False, False, "Provider is not enabled.")

    def board_project(profile):
        """Where a card runs: the configured project, else the first registered one allowing the profile."""
        chosen = settings.board.project_id
        candidates = [chosen] if chosen is not None else list(settings.projects)
        return next((key for key in candidates if key in settings.projects
                     and profile in settings.projects[key]["execution_profiles"]), None)

    def board_can_run(profile):
        if adapter is None or manager.faulted:
            return False
        capability = adapter.capabilities()
        return capability.available and profile in capability.execution_profiles and board_project(profile) is not None

    def board_repositories():
        """Looked up again at most once a minute: finding repositories reads folders."""
        now = time.monotonic()
        if repositories_at.get("until", 0) < now:
            repositories_at.update(until=now + 60, found=coding.repositories(settings.projects))
        return repositories_at["found"]

    repositories_at = {}

    def board_start(key, profile, prompt, title, project=None, provider=None):
        """Run a card as an ordinary task, owned by the board; the key makes a resubmission a replay."""
        project = project or board_project(profile)
        if adapter is None or project is None:
            raise unavailable()
        value = contract.request("SubmitTask", {
            "submission_key": key, "project_id": project, "provider": provider or adapter.capabilities().provider,
            "instruction": prompt, "execution_profile": profile, "title": " ".join(title.split())[:120]})
        snapshot, _ = store.submit(boards.BOARD_CLIENT, value, validate_capability)
        manager.wakeup.set()
        return snapshot

    if board is not None:
        board.start_task, board.can_run = board_start, board_can_run
        manager.prepare = board.prepare_run
        board.repositories = board_repositories
        if hasattr(adapter, "picks"):
            async def board_picks():
                project = board_project("inspect")
                return await adapter.picks(settings.projects[project]["path"]) if project else None
            board.picks = board_picks
        board.squads.readers = lambda: [(name, caps.models) for name, caps in ((n, a.capabilities()) for n, a in adapters.items())
                                        if caps.available and "inspect" in caps.execution_profiles]
        board.squads.stop = lambda task_id: stop_board_task(task_id)
        board.agents = lambda: [(name, caps.models) for name, caps in ((n, a.capabilities()) for n, a in adapters.items())
                                if caps.available and set(boards.CODE_STAGES.values()) <= set(caps.execution_profiles)]

    @asynccontextmanager
    async def lifespan(app):
        hub.bind(asyncio.get_running_loop())
        runner = None
        if settings.enable_worker:
            await manager.start()
        try:
            # Only now: a second gateway has given up above, and must not replace the running one's secret.
            write_local_secret(settings, local_secret)
            if settings.enable_worker and board is not None:
                runner = boards.started(board, board_hub)
            yield
        finally:
            if runner is not None:
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner
            if settings.enable_worker:
                await manager.close()

    app = FastAPI(title="Chintu gateway", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimit)
    app.state.store, app.state.manager, app.state.contract = store, manager, contract
    app.state.local_secret = local_secret
    app.state.hub, app.state.streams = hub, streams
    app.state.board = board

    @app.exception_handler(ApiError)
    async def api_error(request, error):
        return JSONResponse(error.body, error.status)

    @app.exception_handler(sqlite3.Error)
    async def storage_error(request, error):
        return JSONResponse(ApiError(503, "storage_unavailable", "Storage is unavailable.", retryable=True).body, 503)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        return JSONResponse(ApiError(422, "invalid_request", "Invalid request.").body, 422)

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        return JSONResponse(ApiError(error.status_code, "not_found" if error.status_code == 404 else "invalid_request",
                                     "Route not found." if error.status_code == 404 else "Invalid request.").body, error.status_code)

    def protocol(request: Request):
        if request.headers.get("X-Chintu-Protocol") != "1":
            raise ApiError(426, "protocol_mismatch", "X-Chintu-Protocol: 1 is required.")

    def identity(request: Request):
        protocol(request)
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer ") or not 32 <= len(authorization[7:]) <= 512:
            raise ApiError(401, "unauthorized", "A valid client credential is required.")
        request.state.client_id = store.authenticate(authorization[7:])

    async def body(request, schema):
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise ApiError(422, "invalid_request", "Content-Type must be application/json.")
        try:
            value = await request.json()
        except (ValueError, UnicodeError):
            raise ApiError(422, "invalid_request", "Invalid JSON body.") from None
        value = contract.request(schema, value)
        for key in ("submission_key", "message_id", "conversation_id", "attempt_id"):
            if value.get(key) is not None:
                value[key] = str(UUID(value[key]))
        return value

    def identifier(value):
        try:
            if len(value) != 36:
                raise ValueError
            return str(UUID(value))
        except ValueError:
            raise ApiError(422, "invalid_request", "Invalid resource ID.") from None

    def integer(value, minimum=0, maximum=9007199254740991):
        try:
            number = int(value)
            if not minimum <= number <= maximum:
                raise ValueError
            return number
        except (TypeError, ValueError):
            raise ApiError(422, "invalid_request", "Invalid numeric query parameter.") from None

    def providers():
        found = {name: asdict(one.capabilities()) for name, one in adapters.items()}
        for value in found.values():
            value.update(execution_profiles=list(value["execution_profiles"]), models=list(value["models"]))
        return [found.get(name) or {"provider": name, "available": False, "execution_profiles": [],
                 "continuation": False, "cancellation": False, "approvals": False,
                 "active_steering": False, "session_recovery": False,
                 "reason": "Provider is not enabled in this phase.", "models": [], "fork": False}
                # The main agent first: a phone without a remembered choice takes the first one that is available.
                for name in dict.fromkeys((*adapters, "claude", "codex", "claude-agent", "scripted"))]

    def validate_capability(value):
        if manager.faulted:
            raise ApiError(503, "storage_unavailable", "Worker storage needs operator recovery.", retryable=True)
        if value["project_id"] not in settings.projects:
            raise ApiError(404, "not_found", "Registered project not found.")
        capability = capability_of(value["provider"])
        if (not capability.available
                or value["execution_profile"] not in capability.execution_profiles
                or value["execution_profile"] not in settings.projects[value["project_id"]]["execution_profiles"]):
            raise unavailable()
        if value.get("live") and value["execution_profile"] != "screen":
            raise ApiError(422, "invalid_request", "Only screen control can act while you speak.")
        if value.get("model") is not None and value["model"] not in capability.models:
            raise ApiError(422, "invalid_request", "That model is not offered on this computer.",
                           details={"models": list(capability.models)})

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/v1/info")
    async def info():
        value = {"service": "chintu", "protocol_version": 1, "api_version": contract.version}
        features = [name for name, on in (("board", board is not None), ("live", any("screen" in one.capabilities().execution_profiles for one in adapters.values()))) if on]
        if features:
            value["features"] = features
        return value

    def local_only(request: Request, presented=None):
        """Every local endpoint needs loopback peer, clean headers, loopback Host and the local proof."""
        host = request.client.host if request.client else None
        server = request.scope.get("server") or (None, DEFAULT_PORT)
        port = server[1] if isinstance(server, (tuple, list)) and len(server) > 1 and server[1] else DEFAULT_PORT
        if presented is None:
            presented = request.headers.get(pairing_page.LOCAL_HEADER)
        return pairing_page.is_local_request(host, request.headers.items(), port, local_secret, presented)

    def refuse_local():
        # One generic answer: which check failed is not disclosed.
        return ApiError(403, "forbidden", "This endpoint is only available to the owner on this machine.")

    @app.get("/pair", include_in_schema=False)
    async def pair_page(request: Request):
        # Operator-only: a QR code with a fresh enrollment secret, shown on this machine's own screen.
        # A browser cannot set headers, so the proof travels as ?key= from the printed pair-url.
        if not local_only(request, request.query_params.get("key") or ""):
            return HTMLResponse(pairing_page.refused_page(), status_code=403)
        found = await discovery.discover()
        own = next((item for item in found.get("systems", []) if item.get("is_self")), None)
        if own is None:
            return HTMLResponse(pairing_page.unavailable_page(found.get("reason", "Tailscale is not connected.")), status_code=503)
        ttl = 600
        secret = store.create_enrollment(ttl)
        return HTMLResponse(pairing_page.render(own["gateway_url"], pairing_page.default_name(own["gateway_url"]), secret, ttl),
                            headers={"Cache-Control": "no-store"})

    @app.get("/local/status", include_in_schema=False)
    async def local_status(request: Request):
        # Operator-only presence summary for the desktop companion.
        if not local_only(request):
            raise refuse_local()
        found = await discovery.discover()
        own = next((item for item in found.get("systems", []) if item.get("is_self")), None)
        status = store.local_status()
        status.update({
            "service": "chintu",
            "provider": next((item["provider"] for item in providers() if item.get("available")), None),
            "tailscale": {"status": found.get("status"), "reason": found.get("reason"),
                          "gateway_url": own["gateway_url"] if own else None, "name": own["name"] if own else None},
            "pair_url": "http://127.0.0.1:%d/pair" % (request.url.port or DEFAULT_PORT),
            "ataria": settings.ataria is not None,
            "interrupted": store.interruptions(),
        })
        return status

    @app.get("/local/clients", include_in_schema=False)
    async def local_clients(request: Request):
        if not local_only(request):
            raise refuse_local()
        return {"clients": store.clients()}

    @app.post("/local/clients/{client_id}/revoke", include_in_schema=False)
    async def local_revoke(request: Request, client_id: str):
        if not local_only(request):
            raise refuse_local()
        if not store.revoke(identifier(client_id)):
            raise ApiError(404, "not_found", "Client not found.")
        logging.getLogger("chintu.pair").info("revoked client %s locally", client_id[:8])
        return {"client_id": client_id, "revoked": True}

    @app.post("/local/interrupted/{task_id}/release", include_in_schema=False)
    async def local_release(request: Request, task_id: str):
        # The owner checked an interrupted task at this computer (the tray's menu).
        if not local_only(request):
            raise refuse_local()
        task_id = identifier(task_id)
        released = store.release(task_id, "owner:tray")
        logging.getLogger("chintu.task").info("task %s interruption checked at this computer", task_id[:8])
        manager.wakeup.set()
        return {"task_id": task_id, "released": released}

    @app.post("/local/handover/{session_id}", include_in_schema=False)
    async def local_handover(request: Request, session_id: str):
        # `/chintu-control` in a terminal: the phone may continue this session once `pid` ends.
        if not local_only(request):
            raise refuse_local()
        pid = integer(request.query_params.get("pid", ""), 2, 2 ** 31)
        provider = request.query_params.get("provider", "claude-agent")
        if provider not in TERMINALS:
            raise ApiError(422, "invalid_request", "Unknown agent.")
        name, folder_of = TERMINALS[provider]
        if not capability_of(provider).available:
            raise ApiError(409, "invalid_state", "%s isn't enabled for Chintu on this computer." % name)
        table = await asyncio.to_thread(handover.process_table)
        begun = handover.started(pid, table or [])
        if begun is None:
            raise ApiError(422, "invalid_request", "That terminal session is not running.")
        if handover.background_service(pid, table):
            pid, begun = 0, "service"   # it outlives the terminal; Codex's own lock tells when the session is free
        folder = await asyncio.to_thread(folder_of, owner_home, session_id)
        if folder is None:
            raise ApiError(404, "not_found", "%s has not saved this session yet. Send it a message first." % name)
        folder = os.path.realpath(folder)
        found = [(name, root) for name, root in store.project_paths.items()
                 if not root.startswith("project:") and workspaces.inside(root, folder)]
        if not found:
            raise ApiError(409, "invalid_state", "This folder is outside the folders Chintu may work in. "
                           "Add it with chintu-desktop setup.")
        name, root = max(found, key=lambda item: len(item[1]))  # the closest workspace
        store.hand_over(session_id, folder, pid, begun)
        relative = os.path.relpath(folder, root)
        return {"session_id": session_id, "project_id": name, "working_directory": "" if relative == "." else relative}

    @app.get("/local/conversations", include_in_schema=False)
    async def local_conversations(request: Request):
        # `chintu-desktop resume`: the chats a terminal on this computer can open.
        if not local_only(request):
            raise refuse_local()
        return {"conversations": store.resumable(tuple(TERMINALS))}

    @app.post("/local/conversations/{conversation_id}/resume", include_in_schema=False)
    async def local_resume(request: Request, conversation_id: str):
        # The terminal process `pid` takes a chat's session; the phone waits until it ends (D47).
        if not local_only(request):
            raise refuse_local()
        pid = integer(request.query_params.get("pid", ""), 2, 2 ** 31)
        begun = handover.started(pid, await asyncio.to_thread(handover.process_table) or [])
        if begun is None:
            raise ApiError(422, "invalid_request", "That terminal is not running.")
        return store.open_in_terminal(identifier(conversation_id), tuple(TERMINALS), pid, begun)

    @app.post("/local/pairing-code", include_in_schema=False)
    async def local_pairing_code(request: Request):
        # Operator-only: the desktop companion renders this payload as a QR in its own window.
        if not local_only(request):
            raise refuse_local()
        found = await discovery.discover()
        own = next((item for item in found.get("systems", []) if item.get("is_self")), None)
        if own is None:
            raise ApiError(503, "unavailable", found.get("reason") or "Tailscale is not connected.")
        ttl = 600
        secret = store.create_enrollment(ttl)
        name = pairing_page.default_name(own["gateway_url"])
        return {"payload": pairing_page.pairing_payload(own["gateway_url"], name, secret),
                "url": own["gateway_url"], "name": name, "expires_in": ttl}

    # --- The Ataria dashboard in a browser (ataria_web.py). ---
    dashboard = ataria_web.Sessions()
    pages = ataria_web.Pages(settings.ataria) if settings.ataria is not None else None

    @app.post("/local/ataria/link", include_in_schema=False)
    async def local_ataria_link(request: Request):
        # The tray on this machine opens the dashboard at http://127.0.0.1:<port> + path.
        if not local_only(request):
            raise refuse_local()
        if pages is None:
            raise ApiError(503, "ataria_unavailable", "Ataria is not set up on this computer.")
        return dashboard.link(ataria_web.LOCAL)

    def page(status, text):
        return HTMLResponse(pairing_page.message_page("Ataria", text), status_code=status, headers=ataria_web.HEADERS)

    @app.get("/ataria/open", include_in_schema=False)
    async def ataria_open(request: Request):
        if pages is None:
            return page(503, "Ataria is not set up on this computer.")
        token = dashboard.open(request.query_params.get("code"))
        if token is None:
            return page(401, "This link has expired or was already used. Open the dashboard again from Chintu.")
        # A page that moves on by itself rather than a redirect: opened from an app, the browser counts the
        # visit as coming from another site and leaves out a SameSite=Strict cookie on a redirect; the
        # page's own move to /ataria/ comes from this site, so the cookie goes with it.
        response = HTMLResponse(ataria_web.ONWARD_PAGE, headers=ataria_web.HEADERS)
        response.set_cookie(ataria_web.COOKIE, token, max_age=ataria_web.SESSION_SECONDS, path="/ataria/",
                            httponly=True, samesite="strict", secure=ataria_web.secure_cookie(request.headers.get("host")))
        return response

    @app.get("/ataria", include_in_schema=False)
    async def ataria_root():
        return RedirectResponse("/ataria/", status_code=307)

    @app.api_route("/ataria/{path:path}", methods=["GET", "POST", "DELETE"], include_in_schema=False)
    async def ataria_page(request: Request, path: str):
        if pages is None:
            return page(503, "Ataria is not set up on this computer.")
        owner = dashboard.owner(request.cookies.get(ataria_web.COOKIE))
        if owner is not None and owner != ataria_web.LOCAL and not store.client_active(owner):
            dashboard.end(owner)
            owner = None
        if owner is None and not (request.method == "GET" and path in ataria_web.PUBLIC):
            return page(401, "Open the Ataria dashboard from the Chintu app or the Chintu tray icon.")
        if request.method != "GET" and request.headers.get("X-Ataria") != "1":
            return page(403, "This request is missing the X-Ataria header.")
        target = ataria_web.web_path(path)
        query = request.url.query
        if target is None or len(query) > 2000:
            return page(404, "Not found.")
        data = await request.body() if request.method == "POST" else None
        status, kind, raw = await pages.fetch(request.method, target, query, data, request.headers.get("content-type"))
        return Response(raw, status_code=status, media_type=kind, headers=ataria_web.HEADERS)

    # --- The web app for iPhone, iPad and browsers (web.py). ---
    @app.get("/app", include_in_schema=False)
    async def web_root():
        return RedirectResponse("/app/", status_code=307)

    @app.get("/app/{name:path}", include_in_schema=False)
    async def web_app(name: str):
        found = web.find(name)
        if found is None:
            raise HTTPException(404)
        return Response(found[0], media_type=found[1], headers=web.HEADERS)

    @app.post("/api/v1/pair", dependencies=[Depends(protocol)])
    async def pair(request: Request):
        wait = pair_limiter.retry_after()
        if wait:
            error = ApiError(429, "rate_limited", "Too many pairing attempts; try again later.", retryable=True)
            return JSONResponse(error.body, 429, headers={"Retry-After": str(wait)})
        value = await body(request, "PairRequest")
        paired = store.pair(value["enrollment_secret"], value["client_name"], value.get("previous_token"))
        logging.getLogger("chintu.pair").info("paired client %r (%s)", value["client_name"], paired["client_id"][:8])
        return paired

    api = APIRouter(prefix="/api/v1", dependencies=[Depends(identity)])

    @api.delete("/clients/me", status_code=204)
    async def revoke(request: Request):
        store.revoke(request.state.client_id)
        return Response(status_code=204)

    # Notes: the folder the owner set from the phone, else the operator config's, else the OKF default.
    configured_notes = okf.notes_folder(settings.notes_dir, settings.database, vault=settings.vault)

    def notes_dir():
        chosen = store.setting("notes_folder")
        return Path(chosen) if chosen else Path(configured_notes)

    manager.notes_folder = notes_dir

    def note_trash(folder, name):
        found = trash.note_file(folder, name)
        return trash.move_to_trash(found, owner_home) if found is not None else ""

    @api.post("/notes", status_code=201)
    async def create_note(request: Request):
        value = await body(request, "NoteCreate")
        return contract.validate("NoteCreated", store.note_create(request.state.client_id, notes_dir(), value.get("title")))

    @api.get("/notes")
    async def list_notes(request: Request):
        limit = integer(request.query_params.get("limit", "20"), 1, 100)
        state = request.query_params.get("state", "all")
        if state not in ("open", "all"):
            raise ApiError(422, "invalid_request", "state must be open or all.")
        cursor = request.query_params.get("cursor")
        return contract.validate("NotesPage", store.notes_page(request.state.client_id, limit, cursor,
                                                               state == "open", configured_notes))

    @api.get("/notes/settings")
    async def notes_settings():
        return contract.validate("NotesSettings", notes.describe(notes_dir(), owner_home))

    @api.post("/notes/settings")
    async def set_notes_settings(request: Request):
        value = await body(request, "NotesSettingsUpdate")
        folder = notes.resolve_inside_home(value["folder"], owner_home)
        store.set_setting("notes_folder", str(folder))
        logging.getLogger("chintu.note").info("notes folder set to %s", folder)
        return contract.validate("NotesSettings", notes.describe(folder, owner_home))

    @api.post("/notes/{note_id}/chunks")
    async def append_note(note_id: str, request: Request):
        value = await body(request, "NoteChunk")
        return contract.validate("NoteProgress", store.note_append(identifier(note_id), request.state.client_id,
                                                                   value["text"], configured_notes))

    @api.post("/notes/{note_id}/finish")
    async def finish_note(note_id: str, request: Request):
        await body(request, "NoteFinish")
        saved = store.note_finish(identifier(note_id), request.state.client_id, configured_notes)
        logging.getLogger("chintu.note").info("note %s finished as %s (%d words)", note_id[:8], saved["file"], saved["words"])
        return contract.validate("NoteSaved", saved)

    @api.post("/notes/{note_id}/reopen")
    async def reopen_note(note_id: str, request: Request):
        await body(request, "NoteFinish")
        return contract.validate("Note", store.note_reopen(identifier(note_id), request.state.client_id, configured_notes))

    @api.delete("/notes/{note_id}")
    async def delete_note(note_id: str, request: Request):
        deleted = store.note_delete(identifier(note_id), request.state.client_id, note_trash, configured_notes)
        logging.getLogger("chintu.note").info("note %s deleted (trashed=%s)", note_id[:8], bool(deleted["trashed"]))
        return contract.validate("NoteDeleted", deleted)

    @api.get("/projects")
    async def list_projects():
        return {"projects": projects}

    @api.get("/capabilities")
    async def capabilities():
        return {"providers": providers()}

    # --- Ataria: the phone's Today board, passed to the separate Ataria engine on loopback. ---
    engine = atarias.Engine(settings.ataria, contract) if settings.ataria is not None else None
    if board is not None and engine is not None:
        board.ataria_board, board.ataria_run = engine.board, engine.run

    def ataria_engine():
        if engine is None:
            raise ApiError(503, "ataria_unavailable", "Ataria is not set up on this computer.")
        return engine

    @api.get("/ataria")
    async def ataria_status():
        if engine is None:
            return contract.validate("AtariaStatus", {"enabled": False, "reachable": False, "latest_date": None,
                                                      "reason": "Ataria is not set up on this computer."})
        return await engine.status()

    @api.get("/ataria/today")
    async def ataria_board(request: Request):
        return await ataria_engine().board(request.query_params.get("date"))

    @api.post("/ataria/done")
    async def ataria_done(request: Request):
        value = await body(request, "AtariaDoneRequest")
        return await ataria_engine().done(value)

    @api.post("/ataria/link")
    async def ataria_link(request: Request):
        # A one-time link that opens the dashboard in a browser, signed in as this device.
        ataria_engine()
        return contract.validate("AtariaDashboardLink", dashboard.link(request.state.client_id))

    @api.get("/systems")
    async def systems():
        return contract.validate("Systems", await discovery.discover())

    @api.post("/echo")
    async def echo(request: Request):
        value = await body(request, "EchoRequest")
        return {"text": value["text"], "mode": "echo"}

    @api.post("/tasks")
    async def submit(request: Request):
        value = await body(request, "SubmitTask")
        snapshot, replayed = store.submit(request.state.client_id, value, validate_capability)
        if snapshot.get("live") and not replayed:
            manager.live[snapshot["task_id"]] = Words()   # before the task runs, so that no word is lost
        manager.wakeup.set()
        return JSONResponse({"task": snapshot, "replayed": replayed}, 200 if replayed else 202)

    @api.get("/tasks")
    async def list_tasks(request: Request):
        limit = integer(request.query_params.get("limit", "20"), 1, 100)
        cursor = request.query_params.get("cursor")
        if cursor is not None and len(cursor) > 512:
            raise ApiError(422, "invalid_request", "Task cursor is too long.")
        return store.tasks_page(limit, cursor, request.state.client_id)

    @api.get("/tasks/{task_id}")
    async def get_task(request: Request, task_id: str):
        return store.get(identifier(task_id), request.state.client_id)

    # --- Conversations: voice and chat share one agent session and working directory per conversation. ---
    @api.post("/conversations")
    async def create_conversation(request: Request):
        value = await body(request, "ConversationCreate")
        validate_capability(value)
        capability = capability_of(value["provider"])
        if not capability.continuation:
            raise ApiError(501, "unsupported_capability", "This agent answers single questions, such as a squad's. It cannot hold a chat.")
        if value.get("model") is None and capability.models:
            # The conversation keeps the default of the day it started, whatever the config says later.
            value["model"] = capability.models[0]
        source = value.pop("from_session", None)
        if source is not None:
            value["forked_from"] = saved_session(value, source, capability)
        conversation, replayed = store.create_conversation(request.state.client_id, value, validate_capability)
        result = contract.validate("ConversationCreated", {"conversation": conversation, "replayed": replayed})
        return JSONResponse(result, 200 if replayed else 201)

    @api.get("/conversations")
    async def list_conversations(request: Request):
        limit = integer(request.query_params.get("limit", "20"), 1, 100)
        cursor = request.query_params.get("cursor")
        if cursor is not None and len(cursor) > 512:
            raise ApiError(422, "invalid_request", "Conversation cursor is too long.")
        tag = request.query_params.get("tag")
        if tag is not None and not TAG.fullmatch(tag):
            raise ApiError(422, "invalid_request", "Invalid tag.")
        return contract.validate("ConversationsPage", store.conversations_page(request.state.client_id, limit, cursor, tag))

    @api.get("/conversations/{conversation_id}")
    async def get_conversation(request: Request, conversation_id: str):
        return contract.validate("Conversation", store.conversation(request.state.client_id, identifier(conversation_id)))

    @api.patch("/conversations/{conversation_id}")
    async def rename_conversation(request: Request, conversation_id: str):
        conversation_id = identifier(conversation_id)
        value = await body(request, "ConversationUpdate")
        if "title" in value and not value["title"].strip():
            raise ApiError(422, "invalid_request", "A conversation title cannot be blank.")
        return contract.validate("Conversation", store.update_conversation(
            request.state.client_id, conversation_id, value.get("title"), value.get("tags")))

    @api.delete("/conversations/{conversation_id}", status_code=204)
    async def archive_conversation(request: Request, conversation_id: str):
        store.archive_conversation(request.state.client_id, identifier(conversation_id))
        return Response(status_code=204)

    @api.get("/conversations/{conversation_id}/tasks")
    async def conversation_tasks(request: Request, conversation_id: str):
        conversation_id = identifier(conversation_id)
        store.conversation(request.state.client_id, conversation_id)
        limit = integer(request.query_params.get("limit", "20"), 1, 100)
        cursor = request.query_params.get("cursor")
        if cursor is not None and len(cursor) > 512:
            raise ApiError(422, "invalid_request", "Task cursor is too long.")
        return store.tasks_page(limit, cursor, request.state.client_id, conversation_id)

    def registered_root(project_id):
        if not isinstance(project_id, str) or project_id not in settings.projects:
            raise ApiError(404, "not_found", "Registered project not found.")
        return store.project_paths.get(project_id, "project:" + project_id)

    def saved_session(value, source, capability):
        """`{provider, session_id, title}` of a saved session the new conversation may fork, else 422."""
        if source["provider"] != value["provider"] or not capability.fork:
            raise ApiError(422, "invalid_request", "That session belongs to an agent this conversation does not use.")
        _, path = workspaces.resolve(registered_root(value["project_id"]), value.get("working_directory", ""))
        found = saved_sessions.list_sessions(owner_home, path, saved_sessions.availability([capability]), limit=200)
        for item in found:
            if (item["provider"], item["session_id"]) == (source["provider"], source["session_id"]):
                if not item["available"]:
                    raise ApiError(422, "invalid_request", item["reason"])
                chosen = {"provider": item["provider"], "session_id": item["session_id"], "title": item["title"]}
                if source.get("same"):
                    if item["session_id"] not in store.handovers(os.path.realpath(path)):
                        raise ApiError(422, "invalid_request", "That session was not handed to Chintu. Type /chintu-control in it first.")
                    chosen["same"] = True
                return chosen
        raise ApiError(422, "invalid_request", "That session is not saved for this folder.")

    @api.get("/tags")
    async def conversation_tags(request: Request):
        return contract.validate("ConversationTags", store.conversation_tags(request.state.client_id))

    @api.get("/sessions")
    async def list_saved_sessions(request: Request):
        project_id = request.query_params.get("project_id")
        relative, path = workspaces.resolve(registered_root(project_id), request.query_params.get("working_directory", ""))
        found = saved_sessions.list_sessions(owner_home, path, saved_sessions.availability(
            [one.capabilities() for one in adapters.values()]))
        given = store.handovers(os.path.realpath(path))
        if given:
            table = await asyncio.to_thread(handover.process_table)
            for item in found:
                held = given.get(item["session_id"])
                if held:
                    item["handover"] = "open" if saved_sessions.codex_locked(owner_home, item["session_id"]) or handover.in_use(
                        item["session_id"], held["pid"], held["started"], table) else "ready"
        return contract.validate("SavedSessions", {"project_id": project_id, "working_directory": relative,
                                                   "sessions": found})

    @api.get("/directories")
    async def directories(request: Request):
        project_id = request.query_params.get("project_id")
        root = registered_root(project_id)
        found = workspaces.listing(root, request.query_params.get("path", ""))
        return contract.validate("Directories", {"project_id": project_id, **found})

    @api.get("/tools")
    async def tools(request: Request):
        project_id, profile = request.query_params.get("project_id"), request.query_params.get("execution_profile")
        root = registered_root(project_id)
        provider = request.query_params.get("provider")
        capability, chosen = capability_of(provider), adapters.get(provider, adapter)
        if (not capability.available or profile not in capability.execution_profiles
                or profile not in settings.projects[project_id]["execution_profiles"]):
            raise unavailable()
        _, path = workspaces.resolve(root, request.query_params.get("working_directory", ""))
        if hasattr(chosen, "tools"):
            catalog = await chosen.tools(str(path), profile)
        else:
            catalog = tool_catalog("static", reason="This agent does not report its tools.")
        return contract.validate("ToolCatalog", {"provider": capability.provider, "project_id": project_id,
                                                 "execution_profile": profile, **catalog})

    @api.get("/agents")
    async def agents(request: Request):
        days = integer(request.query_params.get("days", "30"), 1, 365)
        value = board.statistics(days) if board is not None else boards.agent_statistics(
            store.agent_runs(time.time() - days * 86400), days)
        return contract.validate("AgentStatistics", value)

    @api.post("/agents/trust")
    async def agent_trust(request: Request):
        found, value = board_on(), await body(request, "AgentTrust")
        return contract.validate("AgentStatistics", found.set_trust(value["label"], value["agent"], value["trusted"]))

    @api.get("/events")
    async def events(request: Request):
        after = integer(request.query_params.get("after", "0"))
        limit = integer(request.query_params.get("limit", "100"), 1, 100)
        task_id = request.query_params.get("task_id")
        return store.events_page(after, limit, identifier(task_id) if task_id is not None else None,
                                 request.state.client_id)

    @api.get("/events/stream")
    async def event_stream(request: Request):
        """Server-sent events: replay after the cursor, then push each event as it commits."""
        client_id = request.state.client_id
        token = request.headers.get("Authorization", "")[7:]
        # Last-Event-ID is the standard SSE resume point and wins over the query cursor.
        resume = request.headers.get("Last-Event-ID")
        after = integer(resume if resume is not None else request.query_params.get("after", "0"))
        task_id = request.query_params.get("task_id")
        task_id = identifier(task_id) if task_id is not None else None
        lifetime = settings.stream_max_seconds
        if request.query_params.get("max_seconds") is not None:
            lifetime = min(lifetime, integer(request.query_params["max_seconds"], 1, 86400))
        heartbeat = settings.stream_heartbeat_seconds
        store.events_page(after, 1, task_id, client_id)  # An impossible cursor fails here, before the 200.
        ticket = streams.open(client_id)
        hub.bind(asyncio.get_running_loop())

        async def body():
            loop = asyncio.get_running_loop()
            cursor, started = after, loop.time()
            last_frame = last_auth = started
            try:
                yield frame(comment="chintu event stream", retry=2000) + frame(event="ready", data={
                    "cursor": cursor, "heartbeat_seconds": heartbeat, "max_seconds": lifetime})
                while not ticket.evicted:
                    now = loop.time()
                    if now - started >= lifetime:
                        break  # Recycle: the client reconnects at once from its last event ID.
                    if now - last_auth >= heartbeat:
                        try:
                            store.authenticate(token)  # A revoked or expired phone loses its stream too.
                        except ApiError:
                            break
                        last_auth = now
                    mark = hub.mark()
                    page = store.events_page(cursor, 100, task_id, client_id)
                    for event in page["events"]:
                        yield frame(event=event["kind"], data=event, event_id=event["event_id"])
                    cursor = page["next_cursor"]
                    if page["events"]:
                        last_frame = now
                        if page["has_more"]:
                            continue
                    elif now - last_frame >= heartbeat:
                        yield frame(comment="keepalive")
                        last_frame = now
                    # Commits in this process wake the stream at once; the timeout catches other writers.
                    await hub.wait(min(settings.stream_check_seconds, heartbeat - (now - last_frame),
                                       lifetime - (now - started)), mark)
            finally:
                streams.close(ticket)

        return StreamingResponse(body(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def mutation(request, task_id, operation, schema):
        task_id = identifier(task_id)
        value = await body(request, schema)
        # Idempotency lookup must precede current capability and stale-version checks.
        capability = capability_of(store.provider_of(task_id))
        snapshot, replayed, signal = store.mutate(request.state.client_id, task_id, operation,
                                                 value, capability)
        manager.wakeup.set()
        if signal:
            try:
                await manager.cancel(signal)
            except Exception:
                # Request is already committed. Poll for reconciled outcome.
                pass
        return {"task": snapshot, "replayed": replayed}

    @api.post("/tasks/{task_id}/messages")
    async def followup(request: Request, task_id: str):
        return await mutation(request, task_id, "followup", "FollowUp")

    @api.post("/tasks/{task_id}/cancel")
    async def cancel(request: Request, task_id: str):
        return await mutation(request, task_id, "cancel", "CancelTask")

    @api.post("/tasks/{task_id}/words")
    async def words(request: Request, task_id: str):
        value = await body(request, "LiveWords")
        task_id = store.get(identifier(task_id), request.state.client_id)["task_id"]   # only the device that opened it
        heard = manager.hear(task_id, value)
        if heard is None:
            raise ApiError(409, "invalid_state", "This task is not listening any more.")
        return contract.validate("LiveHeard", {"heard": heard})

    @api.post("/tasks/{task_id}/release")
    async def release(request: Request, task_id: str):
        # Any paired device may say so: they all belong to the owner, and the folder is shared between them.
        task_id = identifier(task_id)
        released = store.release(task_id, "owner:" + request.state.client_id)
        logging.getLogger("chintu.task").info("task %s interruption checked from a phone", task_id[:8])
        manager.wakeup.set()
        return contract.validate("TaskReleased", {"task_id": task_id, "released": released})

    @api.post("/tasks/{task_id}/inputs/{request_id}/answer")
    async def answer(request: Request, task_id: str, request_id: str):
        identifier(request_id)
        await body(request, "AnswerInput")
        store.get(identifier(task_id), request.state.client_id)
        raise unavailable()

    @api.post("/tasks/{task_id}/approvals/{request_id}/decision")
    async def decision(request: Request, task_id: str, request_id: str):
        identifier(request_id)
        value = await body(request, "ApprovalDecision")
        snapshot, replayed = store.answer_approval(request.state.client_id, identifier(task_id), identifier(request_id), value)
        if not replayed:
            manager.answered(identifier(request_id), value["decision"] == "allow")
        return contract.validate("TaskAccepted", {"task": snapshot, "replayed": replayed})

    # --- The board (board.py): cards, recurring cards and the owner's decisions. ---
    def board_on():
        if board is None:
            raise ApiError(404, "board_disabled", "The board is turned off on this computer.")
        return board

    def who(request):
        return store.client_name(request.state.client_id) or "owner"

    def query_choice(request, name, allowed, default=None):
        value = request.query_params.get(name, default)
        if value is not None and value not in allowed:
            raise ApiError(422, "invalid_request", "Invalid %s." % name)
        return value

    @api.get("/labels")
    async def list_labels():
        found = board_on()
        await asyncio.gather(found.catalog(), found.squads.look())
        return contract.validate("Labels", found.labels())

    @api.get("/cards")
    async def list_cards(request: Request):
        found = board_on()
        status = query_choice(request, "status", boards.STATUSES)
        label = request.query_params.get("label")
        if label is not None and not TAG.fullmatch(label):
            raise ApiError(422, "invalid_request", "Invalid label.")
        template_id = request.query_params.get("template_id")
        cursor = request.query_params.get("cursor")
        if cursor is not None and len(cursor) > 512:
            raise ApiError(422, "invalid_request", "Card cursor is too long.")
        page = found.cards_page(integer(request.query_params.get("limit", "50"), 1, 200), cursor, status, label,
                                identifier(template_id) if template_id is not None else None)
        return contract.validate("CardsPage", page)

    @api.post("/cards")
    async def create_card(request: Request):
        found = board_on()
        value = await body(request, "CardCreate")
        if value.get("parent_card_id") is not None:
            value["parent_card_id"] = identifier(value["parent_card_id"])
        card, replayed = found.create_card(value, who(request))
        return JSONResponse(contract.validate("Card", card), 200 if replayed else 201)

    @api.get("/cards/{card_id}")
    async def get_card(card_id: str):
        return contract.validate("Card", board_on().card(identifier(card_id)))

    @api.patch("/cards/{card_id}")
    async def update_card(request: Request, card_id: str):
        found = board_on()
        card_id = identifier(card_id)
        value = await body(request, "CardUpdate")
        card, cancel = found.update_card(card_id, value, who(request))
        if cancel is not None and not await stop_board_task(cancel):
            # The card has moved, but its task is still going: say so on the card instead of claiming it stopped,
            # and untick it, so no agent claims it for a second run while the first one may still be going.
            card = found.note(card_id, "board", "Its run could not be stopped; task %s may still finish. "
                              "Unticked so it does not run twice" % cancel[:8], untick=True)
        return contract.validate("Card", card)

    async def stop_board_task(task_id):
        """The owner moved a card that was running: cancel its task like a phone's cancel would.

        False when the cancel was refused (for example, the agent runtime is unavailable), so the task goes on.
        """
        capability = capability_of(store.provider_of(task_id))
        try:
            _, _, signal = store.mutate(boards.BOARD_CLIENT, task_id, "cancel", {"message_id": str(uuid4())}, capability)
        except Exception as error:
            logging.getLogger("chintu.board").warning("could not stop task %s: %s", task_id[:8], error.__class__.__name__)
            return False
        manager.wakeup.set()
        if signal:
            try:
                await manager.cancel(signal)
            except Exception:
                pass   # The cancel is committed; the worker reconciles the outcome, as for a phone's cancel.
        return True

    @api.get("/templates")
    async def list_templates():
        return contract.validate("Templates", board_on().templates())

    @api.post("/templates")
    async def create_template(request: Request):
        found = board_on()
        value = await body(request, "TemplateCreate")
        template, replayed = found.create_template(value)
        return JSONResponse(contract.validate("Template", template), 200 if replayed else 201)

    @api.patch("/templates/{template_id}")
    async def update_template(request: Request, template_id: str):
        found = board_on()
        template_id = identifier(template_id)
        value = await body(request, "TemplateUpdate")
        return contract.validate("Template", found.update_template(template_id, value))

    @api.delete("/templates/{template_id}")
    async def delete_template(template_id: str):
        return contract.validate("Template", board_on().delete_template(identifier(template_id)))

    @api.get("/decisions")
    async def list_decisions(request: Request):
        found = board_on()
        state = query_choice(request, "state", ("pending", "all"), "pending")
        page = found.decisions_page(state, integer(request.query_params.get("after", "0")),
                                    integer(request.query_params.get("limit", "50"), 1, 200))
        return contract.validate("DecisionsPage", page)

    @api.get("/notices")
    async def list_notices(request: Request):
        page = board_on().notices_page(integer(request.query_params.get("after", "0")),
                                       integer(request.query_params.get("limit", "50"), 1, 200))
        return contract.validate("NoticesPage", page)

    @api.post("/decisions/{decision_id}/answer")
    async def answer_decision(request: Request, decision_id: str):
        found = board_on()
        decision_id = identifier(decision_id)
        value = await body(request, "DecisionAnswer")
        return contract.validate("Decision", found.answer(decision_id, value, who(request)))

    @api.get("/artifacts/{artifact_id}")
    async def artifact(artifact_id: str):
        identifier(artifact_id)
        raise unavailable()

    app.include_router(api)
    return app

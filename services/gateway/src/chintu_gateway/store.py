import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from . import notes
from .errors import ApiError
from . import workspace as workspaces


TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}
# A restarted session's recap of earlier turns: newest turns kept, at most this many characters.
RECAP_LIMIT = 6000
ACTIVE = {"running", "waiting_for_input", "cancelling"}
DEFAULT_TOKEN_TTL_DAYS = 30
MAX_OPEN_ENROLLMENTS = 5
# The pseudo-client that owns the tasks the board runs for cards (board.py). Every paired phone belongs to the
# owner, so each may read such a task and its events by ID, as it reads the card that names it.
BOARD_CLIENT = "board"


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def verifier(value):
    return hashlib.sha256(value.encode()).hexdigest()


SESSION_REASONS = {
    "interrupted": "The last turn was interrupted, so its session may be in an unknown state.",
    "no_session": "The agent never started a session for this conversation.",
    "session_missing": "The agent's saved session is no longer on this computer.",
}


def result(summary, code=None, *, partial_effects=False):
    return {"summary": summary, "speech_text": summary[:2000], "artifact_ids": [],
            "partial_effects": ["Effects may have occurred before execution stopped; review the workspace."] if partial_effects else [],
            "error": None if code is None else
            {"code": code, "message": summary, "retryable": False, "details": {}}}


class Store:
    """Short SQLite transactions keep snapshots, cursors, and operation keys atomic."""

    def __init__(self, path, queue_limit=10, project_paths=None, token_ttl_days=DEFAULT_TOKEN_TTL_DAYS):
        self.path = Path(path).resolve()
        self.project_paths = {key: str(Path(value).resolve()) for key, value in (project_paths or {}).items()}
        self.queue_limit = queue_limit
        if queue_limit < 1:
            raise ValueError("queue_limit must be positive")
        if type(token_ttl_days) is not int or not 1 <= token_ttl_days <= 365:
            raise ValueError("token_ttl_days must be an integer between 1 and 365")
        self.token_ttl_seconds = token_ttl_days * 86400
        # Called after a transaction that stored events commits (the event stream's wake-up); never inside it.
        self.listeners = []
        # `(provider, folder, session_id) -> bool`: whether a saved agent session can still be resumed.
        # The gateway sets it to look on disk; without it every recorded session is assumed resumable.
        self.session_saved = None
        # `(session_id, pid, started) -> bool`: whether a terminal has the session open. `pid` is the one it was handed
        # over from, or None.
        self.session_in_use = None
        self.card_runs = 1   # board cards that may run at once; set by the board
        self._local = threading.local()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # umask must also protect WAL/SHM and worker-lock files at runtime.
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(self.path, 0o600)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS enrollments(
                    verifier TEXT PRIMARY KEY, expires REAL NOT NULL, consumed INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS clients(
                    client_id TEXT PRIMARY KEY, name TEXT NOT NULL, verifier TEXT UNIQUE NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS tasks(
                    task_id TEXT PRIMARY KEY, snapshot TEXT NOT NULL, state TEXT NOT NULL,
                    project_id TEXT NOT NULL, instruction TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS operations(
                    client_id TEXT NOT NULL, operation TEXT NOT NULL, key TEXT NOT NULL,
                    digest TEXT NOT NULL, task_id TEXT NOT NULL,
                    PRIMARY KEY(client_id, operation, key));
                CREATE TABLE IF NOT EXISTS events(
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, envelope TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS event_task ON events(task_id, event_id);
                CREATE TABLE IF NOT EXISTS runs(
                    task_id TEXT PRIMARY KEY, provider TEXT NOT NULL, model TEXT, started REAL NOT NULL, seconds REAL,
                    input_tokens INTEGER, cached_tokens INTEGER, output_tokens INTEGER, cost_usd REAL,
                    session_id TEXT, totals TEXT);
                CREATE INDEX IF NOT EXISTS run_started ON runs(started);
                CREATE TABLE IF NOT EXISTS task_workspaces(task_id TEXT PRIMARY KEY, path TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS workspace_blocks(
                    task_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, path TEXT NOT NULL,
                    attempt_id TEXT, created_at TEXT NOT NULL, cleared_at TEXT, review_record TEXT);
            """)
            db.executescript("""
                CREATE TABLE IF NOT EXISTS notes(
                    note_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, created_at TEXT NOT NULL,
                    finished_at TEXT, file TEXT);
                CREATE TABLE IF NOT EXISTS note_chunks(
                    note_id TEXT NOT NULL, seq INTEGER NOT NULL, text TEXT NOT NULL, PRIMARY KEY(note_id, seq));
            """)
            # Presence columns for the local console; additive so older databases keep working.
            columns = {row["name"] for row in db.execute("PRAGMA table_info(clients)")}
            if "paired_at" not in columns:
                db.execute("ALTER TABLE clients ADD COLUMN paired_at REAL")
            if "last_seen" not in columns:
                db.execute("ALTER TABLE clients ADD COLUMN last_seen REAL")
            if "expires_at" not in columns:
                # Credentials paired before expiry existed get the configured lifetime from now.
                db.execute("ALTER TABLE clients ADD COLUMN expires_at REAL")
                db.execute("UPDATE clients SET expires_at=? WHERE expires_at IS NULL",
                           (time.time() + self.token_ttl_seconds,))
            task_columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "client_id" not in task_columns:
                # Tasks are private to the pairing client; rows from before this column have no owner
                # and stay invisible to every phone (the worker and operator tools still see them).
                db.execute("ALTER TABLE tasks ADD COLUMN client_id TEXT")
            if "conversation_id" not in task_columns:
                db.execute("ALTER TABLE tasks ADD COLUMN conversation_id TEXT")
            db.executescript("""
                CREATE INDEX IF NOT EXISTS task_conversation ON tasks(conversation_id);
                CREATE TABLE IF NOT EXISTS conversations(
                    conversation_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, project_id TEXT NOT NULL,
                    provider TEXT NOT NULL, execution_profile TEXT NOT NULL, working_directory TEXT NOT NULL,
                    path TEXT NOT NULL, title TEXT, provider_session_id TEXT, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS conversation_activity ON conversations(client_id, updated_at);
                CREATE TABLE IF NOT EXISTS handovers(
                    session_id TEXT PRIMARY KEY, path TEXT NOT NULL, pid INTEGER NOT NULL, started TEXT NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            # Additive columns: model, tags and forks per conversation; titled, reopenable notes.
            conversation_columns = {row["name"] for row in db.execute("PRAGMA table_info(conversations)")}
            for name, kind in (("model", "TEXT"), ("tags", "TEXT NOT NULL DEFAULT '[]'"), ("forked_from", "TEXT"),
                               ("fork_pending", "INTEGER NOT NULL DEFAULT 0")):
                if name not in conversation_columns:
                    db.execute(f"ALTER TABLE conversations ADD COLUMN {name} {kind}")
            note_columns = {row["name"] for row in db.execute("PRAGMA table_info(notes)")}
            for name, kind in (("title", "TEXT"), ("folder", "TEXT"), ("updated_at", "TEXT"),
                               ("deleted", "INTEGER NOT NULL DEFAULT 0"), ("breaks", "TEXT NOT NULL DEFAULT '{}'")):
                if name not in note_columns:
                    db.execute(f"ALTER TABLE notes ADD COLUMN {name} {kind}")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._local.events = False
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                wrote, self._local.events = self._local.events, False
        if wrote:
            for listener in self.listeners:
                listener()

    def create_enrollment(self, ttl_seconds=300):
        if not 1 <= ttl_seconds <= 900:
            raise ValueError("Enrollment expiry must be between 1 and 900 seconds")
        secret = secrets.token_urlsafe(32)
        with self.transaction() as db:
            db.execute("DELETE FROM enrollments WHERE consumed=1 OR expires<=?", (time.time(),))
            # Bound the pool of live secrets: the newest MAX_OPEN_ENROLLMENTS survive, oldest go.
            db.execute("DELETE FROM enrollments WHERE consumed=0 AND verifier NOT IN "
                       "(SELECT verifier FROM enrollments WHERE consumed=0 ORDER BY expires DESC LIMIT ?)",
                       (MAX_OPEN_ENROLLMENTS - 1,))
            db.execute("INSERT INTO enrollments(verifier, expires) VALUES (?, ?)",
                       (verifier(secret), time.time() + ttl_seconds))
        return secret

    def open_enrollments(self):
        with self.connection() as db:
            return db.execute("SELECT COUNT(*) AS n FROM enrollments WHERE consumed=0 AND expires>?",
                              (time.time(),)).fetchone()["n"]

    def pair(self, secret, name, previous=None):
        """Use up an enrollment secret and issue a credential.

        `previous` is the credential the same phone held before, expired or revoked. It proves who is
        pairing, so the phone keeps its client ID and with it its chats, tasks and notes; the old
        credential stops working. Without it, or when it is unknown, the phone starts as a new client.
        """
        token, client_id = secrets.token_urlsafe(48), str(uuid4())
        with self.transaction() as db:
            changed = db.execute(
                "UPDATE enrollments SET consumed=1 WHERE verifier=? AND consumed=0 AND expires>?",
                (verifier(secret), time.time())).rowcount
            if changed != 1:
                raise ApiError(401, "unauthorized", "Enrollment secret is invalid or expired.")
            known = None if previous is None else db.execute(
                "SELECT client_id FROM clients WHERE verifier=?", (verifier(previous),)).fetchone()
            if known is not None:
                stamp = time.time()
                db.execute("UPDATE clients SET name=?, verifier=?, revoked=0, paired_at=?, last_seen=?, expires_at=? "
                           "WHERE client_id=?", (name, verifier(token), stamp, stamp, stamp + self.token_ttl_seconds,
                                                 known["client_id"]))
                return {"client_id": known["client_id"], "token": token, "token_type": "Bearer"}
            db.execute("INSERT INTO clients(client_id,name,verifier,paired_at,last_seen,expires_at) VALUES (?,?,?,?,?,?)",
                       (client_id, name, verifier(token), time.time(), time.time(), time.time() + self.token_ttl_seconds))
        return {"client_id": client_id, "token": token, "token_type": "Bearer"}

    def authenticate(self, token):
        with self.connection() as db:
            current = time.time()
            row = db.execute("SELECT client_id, last_seen, expires_at FROM clients WHERE verifier=? AND revoked=0 AND expires_at>?",
                             (verifier(token), current)).fetchone()
            renewed = current + self.token_ttl_seconds
            if row and renewed - row["expires_at"] > self.token_ttl_seconds / 10:
                # The lifetime counts from the last use, so only a device left unused for that long must pair
                # again. The same conditions as above: a revocation in between must win.
                db.execute("UPDATE clients SET expires_at=? WHERE client_id=? AND verifier=? AND revoked=0 AND expires_at>?",
                           (renewed, row["client_id"], verifier(token), current))
            if row and (row["last_seen"] is None or time.time() - row["last_seen"] > 5):
                # Coarse presence stamp; throttled so polling doesn't turn every request into a write.
                db.execute("UPDATE clients SET last_seen=? WHERE client_id=?", (time.time(), row["client_id"]))
        if not row:
            raise ApiError(401, "unauthorized", "A valid client credential is required.")
        return row["client_id"]

    # --- Voice notes: chunks stream in while the owner talks; finishing writes one Markdown file. ---
    # --- Notes: dictation sessions written through to one OKF file each (notes.py). ---
    def setting(self, key, default=None):
        with self.connection() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row is not None else default

    def set_setting(self, key, value):
        with self.transaction() as db:
            db.execute("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, value))

    def note_create(self, client_id, folder, title=None):
        """A new open note in `folder`; its file appears with the first words."""
        note_id, stamp = str(uuid4()), now()
        local = datetime.now().astimezone()
        title = " ".join(title.split()) if title and title.strip() else notes.default_title(local)
        name = notes.file_name(local, note_id)
        with self.transaction() as db:
            db.execute("INSERT INTO notes(note_id, client_id, created_at, updated_at, title, folder, file) "
                       "VALUES (?,?,?,?,?,?,?)", (note_id, client_id, stamp, stamp, title, str(folder), name))
        return {"note_id": note_id, "created_at": stamp, "title": title, "file": name}

    def _note(self, db, note_id, client_id):
        row = db.execute("SELECT * FROM notes WHERE note_id=?", (note_id,)).fetchone()
        if row is None or row["client_id"] != client_id or row["deleted"]:
            raise ApiError(404, "not_found", "Note not found.")
        return row

    @staticmethod
    def _note_row(row, legacy_folder):
        """Notes from before titles had no title, folder or file name until they were finished."""
        value = dict(row)
        created = datetime.fromisoformat(value["created_at"].replace("Z", "+00:00")).astimezone()
        value["title"] = value["title"] or notes.default_title(created)
        value["file"] = value["file"] or notes.file_name(created, value["note_id"])
        value["folder"] = value["folder"] or str(legacy_folder)
        value["updated_at"] = value["updated_at"] or value["finished_at"] or value["created_at"]
        return value

    def _note_chunks(self, db, note_id):
        return [r["text"] for r in db.execute("SELECT text FROM note_chunks WHERE note_id=? ORDER BY seq", (note_id,))]

    def _note_write(self, db, row, chunks, client_id, finished_at=None, written=None):
        if not any(chunk.strip() for chunk in chunks):
            return ""
        client = db.execute("SELECT name FROM clients WHERE client_id=?", (client_id,)).fetchone()
        try:
            return notes.write(row["folder"], row, chunks, json.loads(row["breaks"] or "{}"),
                               client["name"] if client else None, finished_at, written)
        except (ValueError, OSError):
            # A file replaced by a link, or a folder that cannot be written: the chunk is not kept either.
            raise ApiError(409, "note_file_unavailable",
                           "This note's file can't be written any more; start a new note.") from None

    def _note_view(self, row, chunks):
        preview = " ".join(" ".join(chunks).split())
        return {"note_id": row["note_id"], "title": row["title"], "file": row["file"] if chunks else "",
                "state": "finished" if row["finished_at"] else "open", "chunks": len(chunks),
                "words": notes.words(chunks), "created_at": row["created_at"], "updated_at": row["updated_at"],
                "finished_at": row["finished_at"], "preview": preview[-300:] if len(preview) > 300 else preview}

    def note_append(self, note_id, client_id, text, legacy_folder=None):
        """Store the chunk and rewrite the note's file, so the file is current after every phrase."""
        with self.transaction() as db:
            row = self._note_row(self._note(db, note_id, client_id), legacy_folder)
            if row["finished_at"]:
                raise ApiError(409, "conflict", "This note is already finished.")
            count = db.execute("SELECT COUNT(*) AS n FROM note_chunks WHERE note_id=?", (note_id,)).fetchone()["n"]
            if count >= 500:
                raise ApiError(409, "conflict", "This note is full; finish it and start another.")
            db.execute("INSERT INTO note_chunks(note_id, seq, text) VALUES (?,?,?)", (note_id, count + 1, text.strip()))
            row["updated_at"] = now()
            db.execute("UPDATE notes SET updated_at=?, title=?, folder=?, file=? WHERE note_id=?",
                       (row["updated_at"], row["title"], row["folder"], row["file"], note_id))
            chunks = self._note_chunks(db, note_id)
            self._note_write(db, row, chunks, client_id, written=count)
        return {"note_id": note_id, "chunks": count + 1, "words": notes.words(chunks)}

    def note_finish(self, note_id, client_id, legacy_folder=None):
        with self.transaction() as db:
            row = self._note_row(self._note(db, note_id, client_id), legacy_folder)
            chunks = self._note_chunks(db, note_id)
            if not row["finished_at"]:
                row["finished_at"] = row["updated_at"] = now()
                local = datetime.now().astimezone().isoformat(timespec="seconds")
                written = self._note_write(db, row, chunks, client_id, local)
                db.execute("UPDATE notes SET finished_at=?, updated_at=?, title=?, folder=?, file=? WHERE note_id=?",
                           (row["finished_at"], row["updated_at"], row["title"], row["folder"],
                            written or row["file"], note_id))
            return {"note_id": note_id, "title": row["title"], "file": row["file"] if chunks else "",
                    "words": notes.words(chunks), "finished_at": row["finished_at"],
                    "text": "\n\n".join(chunks)[:4000]}

    def note_reopen(self, note_id, client_id, legacy_folder=None):
        """Open a finished note again; the next chunk lands under a "Continued" heading in the same file."""
        with self.transaction() as db:
            row = self._note_row(self._note(db, note_id, client_id), legacy_folder)
            chunks = self._note_chunks(db, note_id)
            if row["finished_at"]:
                breaks = json.loads(row["breaks"] or "{}")
                if chunks:
                    breaks[str(len(chunks) + 1)] = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
                row.update(finished_at=None, updated_at=now(), breaks=encode(breaks))
                db.execute("UPDATE notes SET finished_at=NULL, updated_at=?, breaks=?, title=?, folder=?, file=? "
                           "WHERE note_id=?", (row["updated_at"], row["breaks"], row["title"], row["folder"],
                                               row["file"], note_id))
                self._note_write(db, row, chunks, client_id)
            return self._note_view(row, chunks)

    def notes_page(self, client_id, limit, cursor=None, open_only=False, legacy_folder=None):
        """Open notes first, then the most recently changed; the cursor is an offset."""
        offset = 0
        if cursor is not None:
            if not cursor.isdigit() or len(cursor) > 9:
                raise ApiError(400, "invalid_cursor", "Invalid note cursor.")
            offset = int(cursor)
        query = "SELECT * FROM notes WHERE client_id=? AND deleted=0"
        if open_only:
            query += " AND finished_at IS NULL"
        with self.connection() as db:
            rows = db.execute(query + " ORDER BY finished_at IS NOT NULL, coalesce(updated_at, finished_at, created_at) DESC,"
                              " note_id LIMIT ? OFFSET ?", (client_id, limit + 1, offset)).fetchall()
            views = [self._note_view(self._note_row(row, legacy_folder), self._note_chunks(db, row["note_id"]))
                     for row in rows[:limit]]
        return {"notes": views, "next_cursor": str(offset + limit) if len(rows) > limit else None}

    def note_delete(self, note_id, client_id, trash, legacy_folder=None):
        """Finish the note, hand its file to `trash(folder, name) -> trashed name`, and hide it.

        Deleting again answers the same with an empty `trashed`; chunks, finish and reopen then 404.
        """
        with self.transaction() as db:
            row = db.execute("SELECT * FROM notes WHERE note_id=?", (note_id,)).fetchone()
            if row is None or row["client_id"] != client_id:
                raise ApiError(404, "not_found", "Note not found.")
            if row["deleted"]:
                return {"note_id": note_id, "deleted": True, "trashed": ""}
            value = self._note_row(row, legacy_folder)
            trashed = trash(value["folder"], value["file"]) or ""
            db.execute("UPDATE notes SET deleted=1, finished_at=coalesce(finished_at, ?), updated_at=? WHERE note_id=?",
                       (now(), now(), note_id))
        return {"note_id": note_id, "deleted": True, "trashed": trashed}

    def clients(self, presence_seconds=120):
        """Operator-facing client list; verifiers never leave the database."""
        current = time.time()
        with self.connection() as db:
            return [{"client_id": row["client_id"], "name": row["name"],
                     "paired_at": row["paired_at"], "last_seen": row["last_seen"], "expires_at": row["expires_at"],
                     "connected": row["last_seen"] is not None and current - row["last_seen"] <= presence_seconds
                     and row["expires_at"] > current}
                    for row in db.execute("SELECT client_id,name,paired_at,last_seen,expires_at FROM clients "
                                          "WHERE revoked=0 AND expires_at>? ORDER BY paired_at", (current,))]

    def local_status(self, presence_seconds=120):
        """Operator-facing summary for the desktop companion; no secrets, no task text."""
        clients = self.clients(presence_seconds)
        with self.connection() as db:
            active = db.execute("SELECT COUNT(*) AS n FROM tasks WHERE state IN ('running','cancelling','waiting_for_input')").fetchone()["n"]
            total = db.execute("SELECT COUNT(*) AS n FROM tasks").fetchone()["n"]
        return {"clients": clients, "phone_connected": any(c["connected"] for c in clients),
                "active_tasks": active, "total_tasks": total}

    def client_active(self, client_id):
        """True while the client is paired: not revoked and not expired."""
        with self.connection() as db:
            return db.execute("SELECT 1 FROM clients WHERE client_id=? AND revoked=0 AND expires_at>?",
                              (client_id, time.time())).fetchone() is not None

    def client_name(self, client_id):
        """The name a phone paired with, for the board's history; None when unknown."""
        with self.connection() as db:
            row = db.execute("SELECT name FROM clients WHERE client_id=?", (client_id,)).fetchone()
        return row["name"] if row else None

    def revoke(self, client_id):
        """True when a live client was revoked; revoking again or an unknown ID is False."""
        with self.transaction() as db:
            return db.execute("UPDATE clients SET revoked=1 WHERE client_id=? AND revoked=0", (client_id,)).rowcount == 1

    def revoke_all(self):
        with self.transaction() as db:
            return db.execute("UPDATE clients SET revoked=1 WHERE revoked=0").rowcount

    def _get(self, db, task_id, client_id=None):
        """Snapshot by ID; with ``client_id`` another client's task is indistinguishable from none."""
        row = db.execute("SELECT snapshot, client_id FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None or (client_id is not None and row["client_id"] not in (client_id, BOARD_CLIENT)):
            raise ApiError(404, "not_found", "Task not found.")
        return json.loads(row["snapshot"])

    def get(self, task_id, client_id=None):
        with self.connection() as db:
            return self._get(db, task_id, client_id)

    def workspace_for_task(self, task_id):
        with self.connection() as db:
            snapshot = self._get(db, task_id)
            return self._workspace(db, task_id, snapshot["project_id"])

    def _event(self, db, snapshot, kind, payload):
        snapshot["task_version"] += 1
        snapshot["updated_at"] = now()
        envelope = {"task_id": snapshot["task_id"], "attempt_id": snapshot["attempt_id"],
                    "kind": kind, "timestamp": snapshot["updated_at"],
                    "task_version": snapshot["task_version"], "payload": payload}
        cursor = db.execute("INSERT INTO events(task_id,envelope) VALUES (?,?)",
                            (snapshot["task_id"], encode(envelope)))
        envelope["event_id"] = cursor.lastrowid
        db.execute("UPDATE events SET envelope=? WHERE event_id=?", (encode(envelope), cursor.lastrowid))
        self._local.events = True
        db.execute("UPDATE tasks SET snapshot=?,state=? WHERE task_id=?",
                   (encode(snapshot), snapshot["state"], snapshot["task_id"]))
        # A read-only task changed nothing, and a card writes only in its own copy, so neither leaves anything
        # to check in the workspace before the next task.
        if (snapshot["state"] == "interrupted" and snapshot["provider"] != "scripted"
                and snapshot["execution_profile"] != "inspect" and db.execute(
                    "SELECT 1 FROM tasks WHERE task_id=? AND client_id=?", (snapshot["task_id"], BOARD_CLIENT)).fetchone() is None):
            self._block(db, snapshot)

    def _workspace(self, db, task_id, project_id):
        row = db.execute("SELECT path FROM task_workspaces WHERE task_id=?", (task_id,)).fetchone()
        return row["path"] if row else self.project_paths.get(project_id, "project:" + project_id)

    def _block(self, db, snapshot):
        db.execute("INSERT OR IGNORE INTO workspace_blocks VALUES (?,?,?,?,?,NULL,NULL)",
                   (snapshot["task_id"], snapshot["project_id"],
                    self._workspace(db, snapshot["task_id"], snapshot["project_id"]),
                    snapshot["attempt_id"], now()))

    def _blocked(self, db, path):
        """A quarantined path blocks every working directory that contains it or lies inside it."""
        return any(workspaces.overlaps(row["path"], path)
                   for row in db.execute("SELECT path FROM workspace_blocks WHERE cleared_at IS NULL"))

    def _workspace_check(self, db, path, client_id=None):
        """Refuse work where an interrupted task may have left something half done, naming those tasks.

        The owner looks, then releases each one (`release`); nothing is ever retried by itself.
        """
        found = [item for item in self._interruptions(db, client_id) if workspaces.overlaps(item["path"], path)]
        if found:
            tasks = [{key: item[key] for key in ("task_id", "folder", "interrupted_at", "instruction")} for item in found]
            raise ApiError(409, "workspace_interrupted",
                           "A task in %s was interrupted. Check what it changed, then continue." % found[0]["folder"],
                           details={"tasks": tasks[:20]})

    def _interruptions(self, db, client_id=None):
        """Tasks whose interruption nobody has checked yet. Another client's words are left out."""
        out = []
        for row in db.execute("SELECT b.task_id, b.project_id, b.path, b.created_at, t.client_id, t.snapshot FROM workspace_blocks b "
                              "LEFT JOIN tasks t ON t.task_id=b.task_id WHERE b.cleared_at IS NULL ORDER BY b.created_at"):
            own = client_id is not None and row["client_id"] == client_id
            out.append({"task_id": row["task_id"], "path": row["path"], "folder": Path(row["path"]).name or row["path"],
                        "interrupted_at": row["created_at"],
                        "instruction": self._title(json.loads(row["snapshot"])["instruction"], 300) if own else None})
        return out

    def interruptions(self):
        """For the tray: folder names and times, no task text."""
        with self.connection() as db:
            return [{key: item[key] for key in ("task_id", "folder", "interrupted_at")} for item in self._interruptions(db)]

    def release(self, task_id, by):
        """The owner checked an interrupted task: its folder takes work again. The task itself is not run again.

        `by` says who checked, for the record. Releasing again answers the same, with False.
        """
        with self.transaction() as db:
            row = db.execute("SELECT cleared_at FROM workspace_blocks WHERE task_id=?", (task_id,)).fetchone()
            if row is None:
                raise ApiError(404, "not_found", "No interrupted task with that ID is waiting to be checked.")
            return db.execute("UPDATE workspace_blocks SET cleared_at=?, review_record=? WHERE task_id=? AND cleared_at IS NULL",
                              (now(), by, task_id)).rowcount == 1

    def _within_project(self, path, project_id):
        root = self.project_paths.get(project_id, "project:" + project_id)
        return path == root or (not root.startswith("project:") and workspaces.inside(root, path))

    def _replay(self, db, client_id, operation, key, content):
        row = db.execute("SELECT digest,task_id FROM operations WHERE client_id=? AND operation=? AND key=?",
                         (client_id, operation, key)).fetchone()
        if row:
            if row["digest"] != digest(content):
                raise ApiError(409, "idempotency_conflict", "Operation key was used with different content.")
            return self._get(db, row["task_id"])
        return None

    def _record(self, db, client_id, operation, key, content, task_id):
        db.execute("INSERT INTO operations VALUES (?,?,?,?,?)",
                   (client_id, operation, key, digest(content), task_id))

    def _queue_check(self, db):
        count = db.execute("SELECT count(*) FROM tasks WHERE state='queued'").fetchone()[0]
        if count >= self.queue_limit:
            raise ApiError(429, "queue_full", "Task queue is full.", retryable=True)

    def submit(self, client_id, body, validate_capability):
        body = {"conversation_id": None, "title": None, **body}
        with self.transaction() as db:
            existing = self._replay(db, client_id, "submit", body["submission_key"], body)
            if existing is not None:
                return existing, True
            validate_capability(body)
            session, path = None, self.project_paths.get(body["project_id"], "project:" + body["project_id"])
            model, prompt = body.get("model"), body["instruction"]
            if body["conversation_id"] is not None:
                conversation = self._turn_conversation(db, client_id, body)
                session, path, model = conversation["provider_session_id"], conversation["path"], conversation["model"]
                restart = body.get("restart")
                if restart is None:
                    self._refuse_open_session(db, session)
                    reason = self._session_problem(db, conversation)
                    if reason is not None:
                        raise ApiError(409, "session_unavailable", SESSION_REASONS[reason], details={"reason": reason})
                else:
                    # A new agent session in the same conversation; later turns resume the one it starts.
                    if restart == "recap":
                        prompt = self._recap(db, conversation["conversation_id"]) + prompt
                    session = None
                    db.execute("UPDATE conversations SET provider_session_id=NULL, fork_pending=0 WHERE conversation_id=?",
                               (conversation["conversation_id"],))
            self._workspace_check(db, path, client_id)
            self._queue_check(db)
            stamp, task_id = now(), str(uuid4())
            snapshot = {k: body[k] for k in ("project_id", "provider", "instruction",
                         "execution_profile", "conversation_id", "title")}
            snapshot.update(task_id=task_id, attempt_id=None, provider_session_id=session, model=model,
                            state="queued", task_version=0, created_at=stamp, updated_at=stamp,
                            result=None, pending_input=None, **({"live": True} if body.get("live") else {}))
            # The agent receives `prompt` (the owner's words, after any recap); the snapshot keeps their words only.
            db.execute("INSERT INTO tasks(task_id,snapshot,state,project_id,instruction,client_id,conversation_id) "
                       "VALUES (?,?,?,?,?,?,?)", (task_id, encode(snapshot), "queued", body["project_id"],
                                                  prompt, client_id, body["conversation_id"]))
            db.execute("INSERT INTO task_workspaces VALUES (?,?)", (task_id, path))
            self._event(db, snapshot, "task_accepted", {"state": "queued"})
            self._record(db, client_id, "submit", body["submission_key"], body, task_id)
        return snapshot, False

    def mutate(self, client_id, task_id, operation, body, capabilities):
        content = {"task_id": task_id, **body}
        signal = None
        with self.transaction() as db:
            existing = self._replay(db, client_id, operation, body["message_id"], content)
            if existing is not None:
                return existing, True, None
            snapshot = self._get(db, task_id, client_id)
            if operation != "cancel" and client_id != BOARD_CLIENT and db.execute(
                    "SELECT 1 FROM tasks WHERE task_id=? AND client_id=?", (task_id, BOARD_CLIENT)).fetchone():
                # A card's run belongs to the board: a phone may open or cancel it, never send it new work.
                raise ApiError(404, "not_found", "Task not found.")
            if operation == "followup":
                if body["expected_task_version"] != snapshot["task_version"]:
                    raise ApiError(409, "stale_task_version", "Task changed; refresh before sending new work.")
                if not capabilities.continuation:
                    raise ApiError(501, "unsupported_capability", "Session continuation is unavailable.")
                if snapshot["state"] in ACTIVE and not capabilities.active_steering:
                    raise ApiError(501, "unsupported_capability", "Active session steering is unavailable.")
                if snapshot["state"] != "succeeded" or not snapshot["provider_session_id"]:
                    raise ApiError(409, "invalid_state", "Follow-up requires a completed, idle provider session.")
                if snapshot["provider"] != capabilities.provider or not capabilities.available:
                    raise ApiError(501, "unsupported_capability", "Task provider is not currently enabled.")
                if snapshot["execution_profile"] not in capabilities.execution_profiles:
                    raise ApiError(501, "unsupported_capability", "Task execution profile is not currently enabled.")
                path = self._workspace(db, task_id, snapshot["project_id"])
                if not self._within_project(path, snapshot["project_id"]):
                    raise ApiError(409, "invalid_state", "Registered workspace changed after task acceptance.")
                self._refuse_open_session(db, snapshot["provider_session_id"])
                self._workspace_check(db, path, client_id)
                self._queue_check(db)
                snapshot.update(state="queued", result=None, pending_input=None, attempt_id=None)
                db.execute("UPDATE tasks SET instruction=? WHERE task_id=?", (body["instruction"], task_id))
                self._event(db, snapshot, "task_accepted", {"state": "queued"})
            elif operation == "cancel":
                if snapshot["state"] not in TERMINAL:
                    if snapshot["state"] == "queued":
                        snapshot.update(state="cancelled", result=result("Task cancelled before execution."))
                        self._event(db, snapshot, "cancelled", snapshot["result"])
                    elif snapshot["state"] != "cancelling":
                        if (not capabilities.cancellation or not capabilities.available
                                or snapshot["provider"] != capabilities.provider):
                            raise ApiError(501, "unsupported_capability", "Cancellation is unavailable.")
                        snapshot.update(state="cancelling", pending_input=None)
                        self._forget_question(db, task_id)
                        self._event(db, snapshot, "cancellation_requested", {"state": "cancelling"})
                        signal = snapshot["attempt_id"]
            self._record(db, client_id, operation, body["message_id"], content, task_id)
        return snapshot, False, signal

    # --- Conversations: one agent session and working directory shared by voice and chat turns. ---
    @staticmethod
    def _title(text, limit=60):
        line = " ".join(str(text).split())
        return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"

    def _conversation_row(self, db, conversation_id, client_id):
        row = db.execute("SELECT * FROM conversations WHERE conversation_id=?", (conversation_id,)).fetchone()
        if row is None or row["client_id"] != client_id:
            raise ApiError(404, "not_found", "Conversation not found.")
        return row

    def _conversation_view(self, db, row):
        counts = db.execute("SELECT count(*) AS turns, coalesce(sum(state NOT IN ('succeeded','failed','cancelled',"
                            "'interrupted')), 0) AS open FROM tasks WHERE conversation_id=?",
                            (row["conversation_id"],)).fetchone()
        last = db.execute("SELECT task_id, snapshot FROM tasks WHERE conversation_id=? ORDER BY rowid DESC LIMIT 1",
                          (row["conversation_id"],)).fetchone()
        text = None
        if last is not None:
            snapshot = json.loads(last["snapshot"])
            text = (snapshot["result"] or {}).get("summary") or snapshot["instruction"]
            text = self._title(text, 300) or None
        reason = self._session_problem(db, row) if not counts["open"] else None
        return {"conversation_id": row["conversation_id"], "title": row["title"], "project_id": row["project_id"],
                "provider": row["provider"], "execution_profile": row["execution_profile"],
                "working_directory": row["working_directory"], "provider_session_id": row["provider_session_id"],
                "state": "working" if counts["open"] else "idle", "turns": counts["turns"],
                "last_task_id": last["task_id"] if last is not None else None, "last_text": text,
                "created_at": row["created_at"], "updated_at": row["updated_at"],
                "model": row["model"], "tags": json.loads(row["tags"] or "[]"),
                "forked_from": json.loads(row["forked_from"]) if row["forked_from"] else None,
                "session_available": reason is None, "session_reason": reason}

    def _session_problem(self, db, row):
        """Why the next turn cannot continue this conversation's agent session, or None when it can.

        An unfinished turn is never a problem: a turn queued behind it resumes whatever session it leaves.
        """
        last = db.execute("SELECT state FROM tasks WHERE conversation_id=? ORDER BY rowid DESC LIMIT 1",
                          (row["conversation_id"],)).fetchone()
        if last is None or last["state"] not in TERMINAL:
            return None
        if last["state"] == "interrupted" and not row["fork_pending"]:
            return "interrupted"
        if not row["provider_session_id"]:
            if row["execution_profile"] == "screen":   # short commands there are done without the agent, so there is nothing to lose
                return None
            # Only context the owner had is worth asking about: with no successful turn there is none.
            had = db.execute("SELECT 1 FROM tasks WHERE conversation_id=? AND state='succeeded' LIMIT 1",
                             (row["conversation_id"],)).fetchone()
            return "no_session" if had else None
        check = self.session_saved
        if check is not None and not row["path"].startswith("project:") and not check(
                row["provider"], row["path"], row["provider_session_id"]):
            return "session_missing"
        return None

    def _recap(self, db, conversation_id):
        """Earlier turns as plain text for a new session: each instruction and its result, newest kept.

        Built from stored turns, never generated, so it costs nothing and cannot invent context.
        """
        turns = []
        for row in db.execute("SELECT snapshot FROM tasks WHERE conversation_id=? ORDER BY rowid", (conversation_id,)):
            snapshot = json.loads(row["snapshot"])
            reply = (snapshot.get("result") or {}).get("summary") or "(no reply)"
            turns.append("Owner: " + " ".join(snapshot["instruction"].split()) + "\nYou: " + " ".join(reply.split()))
        kept, size = [], 0
        for turn in reversed(turns):
            if size + len(turn) > RECAP_LIMIT:
                if not kept:
                    kept.append(turn[-RECAP_LIMIT:])
                break
            kept.append(turn)
            size += len(turn) + 2
        if not kept:
            return ""
        return ("This conversation continues in a new session. Earlier turns, oldest first"
                + (" (older ones left out)" if len(kept) < len(turns) else "") + ":\n\n"
                + "\n\n".join(reversed(kept)) + "\n\nThe owner now says:\n")

    def create_conversation(self, client_id, body, validate_capability):
        """Idempotent on the client's conversation ID; the working directory is fixed for the session's life."""
        body = {"working_directory": "", "title": None, "model": None, "tags": [], "forked_from": None, **body}
        validate_capability(body)
        root = self.project_paths.get(body["project_id"], "project:" + body["project_id"])
        relative, path = workspaces.resolve(root, body["working_directory"])
        # The title and tags are left out: a turn or an update may change them, and a retry must still replay.
        fork = body["forked_from"]
        fields = (body["project_id"], body["provider"], body["execution_profile"], relative, body["model"],
                  encode(fork) if fork else None)
        with self.transaction() as db:
            row = db.execute("SELECT * FROM conversations WHERE conversation_id=?", (body["conversation_id"],)).fetchone()
            if row is not None:
                if row["client_id"] != client_id or fields != (row["project_id"], row["provider"],
                        row["execution_profile"], row["working_directory"], row["model"],
                        encode(json.loads(row["forked_from"])) if row["forked_from"] else None):
                    raise ApiError(409, "idempotency_conflict", "Conversation ID was used with different content.")
                return self._conversation_view(db, row), True
            stamp = now()
            db.execute("INSERT INTO conversations(conversation_id,client_id,project_id,provider,execution_profile,"
                       "working_directory,model,forked_from,path,title,tags,provider_session_id,fork_pending,"
                       "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (body["conversation_id"], client_id, *fields, path, body["title"], encode(sorted(set(body["tags"]))),
                        fork["session_id"] if fork else None, 1 if fork and not fork.get("same") else 0, stamp, stamp))
            return self._conversation_view(db, self._conversation_row(db, body["conversation_id"], client_id)), False

    @staticmethod
    def _handover(db, session_id):
        return db.execute("SELECT * FROM handovers WHERE session_id=?", (session_id,)).fetchone() if session_id else None

    def hand_over(self, session_id, path, pid, started):
        """Let the phone continue this very session, kept under `path`, once process `pid` has ended."""
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO handovers VALUES (?,?,?,?,?)", (session_id, path, pid, started, now()))

    def _held(self, db, session_id):
        """Whether a terminal has the session open now, handed over or not."""
        if not session_id or self.session_in_use is None:
            return False
        held = self._handover(db, session_id)
        return self.session_in_use(session_id, held["pid"] if held else None, held["started"] if held else None)

    def _refuse_open_session(self, db, session_id):
        if not self._session_busy(db, session_id) and self._held(db, session_id):
            raise ApiError(409, "session_in_use", "This session is still open in a terminal. "
                           "Exit it there, then send your message again.")

    @staticmethod
    def _session_busy(db, session_id):
        """Whether the gateway has an unfinished turn on the session itself. Two chats can share one session."""
        return db.execute("SELECT 1 FROM tasks JOIN conversations USING (conversation_id) WHERE provider_session_id=? AND "
                          "state NOT IN ('succeeded','failed','cancelled','interrupted') LIMIT 1", (session_id,)).fetchone() is not None

    def provider_of(self, task_id):
        """The agent of a task, or None when there is no such task; for looking up what that agent can do."""
        with self.connection() as db:
            row = db.execute("SELECT snapshot FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return json.loads(row["snapshot"])["provider"] if row else None

    def resumable(self, providers, limit=20):
        """The newest chats of every phone whose own agent session a terminal could open."""
        with self.connection() as db:
            rows = db.execute("SELECT * FROM conversations WHERE provider IN (%s) AND archived=0 AND "
                              "fork_pending=0 AND provider_session_id IS NOT NULL ORDER BY updated_at DESC, conversation_id "
                              "DESC LIMIT ?" % ",".join("?" * len(providers)), (*providers, limit)).fetchall()
            return [{**{key: row[key] for key in ("conversation_id", "title", "project_id", "path", "updated_at", "provider")},
                     "session_id": row["provider_session_id"], "state": self._conversation_view(db, row)["state"]}
                    for row in rows]

    def open_in_terminal(self, conversation_id, providers, pid, started):
        """Give a chat's session to process `pid`; the phone's turns are refused until that process has ended."""
        with self.transaction() as db:
            row = db.execute("SELECT * FROM conversations WHERE conversation_id=?", (conversation_id,)).fetchone()
            if row is None or row["archived"] or row["provider"] not in providers:
                raise ApiError(404, "not_found", "Chat not found.")
            session = row["provider_session_id"]
            if not session or row["fork_pending"]:
                raise ApiError(409, "invalid_state", "This chat has no session of its own yet.")
            if self._session_busy(db, session):
                raise ApiError(409, "invalid_state", "Chintu is still working in this chat. Wait for its reply, or stop it.")
            if not Path(row["path"]).is_dir() or (self.session_saved is not None and not self.session_saved(
                    row["provider"], row["path"], session)):
                raise ApiError(409, "session_unavailable", "This chat's folder or saved session is gone.")
            held = self._handover(db, session)
            if (held is None or (held["pid"], held["started"]) != (pid, started)) and self._held(db, session):
                raise ApiError(409, "session_in_use", "This chat is already open in another terminal.")
            db.execute("INSERT OR REPLACE INTO handovers VALUES (?,?,?,?,?)",
                       (session, os.path.realpath(row["path"]), pid, started, now()))
            return {"session_id": session, "path": row["path"], "title": row["title"], "provider": row["provider"]}

    def handovers(self, path):
        """`session_id -> row` of the sessions handed over in one folder."""
        with self.connection() as db:
            return {row["session_id"]: dict(row) for row in db.execute("SELECT * FROM handovers WHERE path=?", (path,))}

    def _turn_conversation(self, db, client_id, body):
        """The conversation a new task joins; an unknown ID starts one at the workspace root."""
        row = db.execute("SELECT * FROM conversations WHERE conversation_id=?", (body["conversation_id"],)).fetchone()
        if row is None:
            stamp = now()
            db.execute("INSERT INTO conversations(conversation_id,client_id,project_id,provider,execution_profile,"
                       "working_directory,path,title,model,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (body["conversation_id"], client_id, body["project_id"], body["provider"],
                        body["execution_profile"], "", self.project_paths.get(body["project_id"], "project:" + body["project_id"]),
                        body["title"] or self._title(body["instruction"]), body.get("model"), stamp, stamp))
        row = self._conversation_row(db, body["conversation_id"], client_id)
        if row["archived"]:
            raise ApiError(409, "invalid_state", "This conversation was archived; start a new one.")
        if (row["project_id"], row["provider"], row["execution_profile"]) != (
                body["project_id"], body["provider"], body["execution_profile"]) or (
                body.get("model") is not None and body["model"] != row["model"]):
            raise ApiError(409, "invalid_state",
                           "This conversation uses a different workspace, agent, permission profile or model; start a new one.")
        path = row["path"]
        if not self._within_project(path, row["project_id"]) or (not path.startswith("project:") and not Path(path).is_dir()):
            raise ApiError(409, "invalid_state", "This conversation's working directory is no longer available; start a new one.")
        db.execute("UPDATE conversations SET updated_at=?, title=coalesce(title, ?) WHERE conversation_id=?",
                   (now(), self._title(body["instruction"]), row["conversation_id"]))
        return dict(row)

    def conversation(self, client_id, conversation_id):
        with self.connection() as db:
            return self._conversation_view(db, self._conversation_row(db, conversation_id, client_id))

    def conversations_page(self, client_id, limit, cursor=None, tag=None):
        """Most recently active first, optionally only those tagged ``tag``; the cursor is the last row's
        ``updated_at|conversation_id``."""
        query, args = "SELECT * FROM conversations WHERE client_id=? AND archived=0", [client_id]
        if tag is not None:
            query += " AND EXISTS (SELECT 1 FROM json_each(conversations.tags) WHERE value=?)"
            args.append(tag)
        if cursor is not None:
            stamp, _, last = cursor.partition("|")
            if not stamp or len(last) != 36:
                raise ApiError(400, "invalid_cursor", "Invalid conversation cursor.")
            query += " AND (updated_at<? OR (updated_at=? AND conversation_id<?))"
            args += [stamp, stamp, last]
        with self.connection() as db:
            rows = db.execute(query + " ORDER BY updated_at DESC, conversation_id DESC LIMIT ?", (*args, limit + 1)).fetchall()
            views = [self._conversation_view(db, row) for row in rows[:limit]]
        return {"conversations": views,
                "next_cursor": rows[limit - 1]["updated_at"] + "|" + rows[limit - 1]["conversation_id"]
                if len(rows) > limit else None}

    def conversation_tags(self, client_id):
        """Every tag on the client's conversations that are not archived, with its count, by name."""
        with self.connection() as db:
            rows = db.execute("SELECT tag.value AS name, COUNT(*) AS n FROM conversations, json_each(conversations.tags) AS tag "
                              "WHERE client_id=? AND archived=0 GROUP BY tag.value ORDER BY tag.value LIMIT 1000",
                              (client_id,)).fetchall()
        return {"tags": [{"name": row["name"], "conversations": row["n"]} for row in rows]}

    def update_conversation(self, client_id, conversation_id, title=None, tags=None):
        """Rename and/or replace the tag set; neither changes the agent session."""
        with self.transaction() as db:
            row = self._conversation_row(db, conversation_id, client_id)
            if row["archived"]:
                raise ApiError(404, "not_found", "Conversation not found.")
            if title is not None:
                db.execute("UPDATE conversations SET title=? WHERE conversation_id=?", (title.strip(), conversation_id))
            if tags is not None:
                db.execute("UPDATE conversations SET tags=? WHERE conversation_id=?",
                           (encode(sorted(set(tags))), conversation_id))
            return self._conversation_view(db, self._conversation_row(db, conversation_id, client_id))

    def rename_conversation(self, client_id, conversation_id, title):
        return self.update_conversation(client_id, conversation_id, title=title)

    def archive_conversation(self, client_id, conversation_id):
        with self.transaction() as db:
            row = self._conversation_row(db, conversation_id, client_id)
            if self._conversation_view(db, row)["state"] == "working":
                raise ApiError(409, "invalid_state", "This conversation still has work in progress.")
            db.execute("UPDATE conversations SET archived=1 WHERE conversation_id=?", (conversation_id,))

    def claim(self, provider=None):
        """Start the next task of `provider`: one name, several, or any when None."""
        providers = (provider,) if isinstance(provider, str) else provider
        with self.transaction() as db:
            # The phone's tasks run one at a time, which prevents workspace collisions. Beside them run up to
            # `card_runs` board cards: those only read, or write in a folder of their own.
            running = [row["client_id"] == BOARD_CLIENT for row in db.execute(
                "SELECT client_id FROM tasks WHERE state IN ('running','cancelling','waiting_for_input')")]
            free = {True: running.count(True) < self.card_runs, False: not running.count(False)}
            rows = [row for row in db.execute("SELECT task_id,instruction,project_id,snapshot,client_id FROM tasks "
                                              "WHERE state='queued' ORDER BY rowid") if free[row["client_id"] == BOARD_CLIENT]]
            row = None
            for candidate in rows:
                snapshot = json.loads(candidate["snapshot"])
                if providers is not None and snapshot["provider"] not in providers:
                    continue
                workspace = self._workspace(db, candidate["task_id"], candidate["project_id"])
                if self._blocked(db, workspace):
                    continue
                row = candidate
                break
            if row is None:
                return None
            snapshot = self._get(db, row["task_id"])
            snapshot.update(state="running", attempt_id=str(uuid4()))
            if snapshot.get("conversation_id"):
                # A turn resumes the conversation's latest session, which earlier turns may have set after submission.
                found = db.execute("SELECT provider_session_id FROM conversations WHERE conversation_id=?",
                                   (snapshot["conversation_id"],)).fetchone()
                if found is not None and found["provider_session_id"]:
                    snapshot["provider_session_id"] = found["provider_session_id"]
            self._event(db, snapshot, "started", {"state": "running"})
            return snapshot, row["instruction"]

    # --- what the agents used ---
    def run_started(self, task_id, provider, model):
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO runs(task_id, provider, model, started) VALUES (?,?,?,?)",
                       (task_id, provider, model, time.time()))

    def run_ended(self, task_id, used=None, session_id=None, resumed=False):
        """`used` is an adapter's report, where None means "not reported"; that is kept, never turned into zero.

        With `session_total` the numbers are the whole session's. What its last run reported is taken off; a session
        that began elsewhere has no such run, so its first turn here stays unknown.
        """
        keys = ("input_tokens", "cached_tokens", "output_tokens", "cost_usd")
        used, totals = dict(used or {}), None
        with self.transaction() as db:
            if used.pop("session_total", False):
                totals = encode({k: used.get(k) for k in keys})
                last = db.execute("SELECT totals FROM runs WHERE session_id=? AND totals IS NOT NULL ORDER BY started DESC, rowid DESC "
                                  "LIMIT 1", (session_id,)).fetchone()
                if last is not None or resumed:
                    before = json.loads(last["totals"]) if last is not None else {}
                    used = {k: used[k] - before[k] if None not in (used.get(k), before.get(k)) and used[k] >= before[k] else None
                            for k in keys}
            db.execute("UPDATE runs SET seconds=max(0, ?-started), input_tokens=?, cached_tokens=?, output_tokens=?, cost_usd=?, "
                       "session_id=?, totals=? WHERE task_id=?", (time.time(), *(used.get(k) for k in keys), session_id, totals, task_id))

    def card_use(self, since):
        """(runs, tokens) of the board's cards since a moment. Runs that reported no tokens add none."""
        with self.connection() as db:
            row = db.execute("SELECT count(*) AS n, coalesce(sum(coalesce(input_tokens,0)+coalesce(output_tokens,0)),0) AS tokens "
                             "FROM runs JOIN tasks USING (task_id) WHERE client_id=? AND started>=?", (BOARD_CLIENT, since)).fetchone()
        return row["n"], row["tokens"]

    def agent_runs(self, since):
        """{provider: counts} of every run since a moment."""
        with self.connection() as db:
            rows = db.execute("SELECT provider, count(*) AS runs, sum(state='succeeded') AS succeeded, "
                              "sum(state IN ('failed','interrupted')) AS failed, sum(state='cancelled') AS stopped, "
                              "avg(CASE WHEN state='succeeded' THEN seconds END) AS average_seconds, "
                              "sum(input_tokens) AS input_tokens, sum(cached_tokens) AS cached_tokens, "
                              "sum(output_tokens) AS output_tokens, sum(cost_usd) AS cost_usd, "
                              "sum(seconds IS NOT NULL AND output_tokens IS NULL) AS unreported "
                              "FROM runs JOIN tasks USING (task_id) WHERE started>=? GROUP BY provider ORDER BY runs DESC, provider",
                              (since,)).fetchall()
        return {row["provider"]: {k: row[k] for k in row.keys() if k != "provider"} for row in rows}

    def turn_fork(self, snapshot):
        """Whether a claimed turn must fork its session: the conversation started from a saved one
        and no turn has reported its own session yet. Execution is serialized, so this cannot race."""
        if not snapshot.get("conversation_id") or not snapshot.get("provider_session_id"):
            return False
        with self.connection() as db:
            row = db.execute("SELECT fork_pending, provider_session_id FROM conversations WHERE conversation_id=?",
                             (snapshot["conversation_id"],)).fetchone()
        return bool(row and row["fork_pending"] and row["provider_session_id"] == snapshot["provider_session_id"])

    def workspace_blocks(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM workspace_blocks WHERE cleared_at IS NULL ORDER BY created_at")]

    def reconcile(self, task_id, review_record):
        """Record an operator's externally checked stop; never re-launch the interrupted task."""
        record = Path(review_record).resolve()
        if not record.is_file() or record.stat().st_size > 65536 or not record.read_bytes().strip():
            raise ValueError("Reconciliation requires a nonempty local review file of at most 64 KiB")
        with self.transaction() as db:
            snapshot = self._get(db, task_id)
            if snapshot["state"] != "interrupted":
                raise ApiError(409, "invalid_state", "Only interrupted execution can be reconciled locally.")
            row = db.execute("SELECT * FROM workspace_blocks WHERE task_id=?", (task_id,)).fetchone()
            if row is None:
                raise ApiError(409, "invalid_state", "No uncertain real execution is quarantined for this task.")
            if row["cleared_at"] is None:
                db.execute("UPDATE workspace_blocks SET cleared_at=?,review_record=? WHERE task_id=?",
                           (now(), str(record), task_id))
        return snapshot

    # --- approvals: a running task waits for the owner's yes to one exact action ---
    @staticmethod
    def _forget_question(db, task_id):
        """What an approval showed is private and of no use once answered: only that there was a question stays."""
        for row in db.execute("SELECT event_id, envelope FROM events WHERE task_id=?", (task_id,)).fetchall():
            envelope = json.loads(row["envelope"])
            if envelope["kind"] == "approval_requested" and envelope["payload"]["question"] != "Answered.":
                envelope["payload"]["question"] = "Answered."
                db.execute("UPDATE events SET envelope=? WHERE event_id=?", (encode(envelope), row["event_id"]))

    def ask_approval(self, task_id, attempt_id, question, action_digest, seconds):
        """Record the question; its request ID, or None when the task no longer runs."""
        with self.transaction() as db:
            snapshot = self._get(db, task_id)
            if snapshot["attempt_id"] != attempt_id or snapshot["state"] != "running":
                return None
            expires = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
            snapshot["pending_input"] = {"request_id": str(uuid4()), "attempt_id": attempt_id, "kind": "approval", "question": question,
                                         "action_digest": action_digest, "scope": [], "expires_at": expires}
            snapshot["state"] = "waiting_for_input"
            self._event(db, snapshot, "approval_requested", snapshot["pending_input"])
            return snapshot["pending_input"]["request_id"]

    def answer_approval(self, client_id, task_id, request_id, body):
        """The owner's answer, once and only for what was asked. Returns (snapshot, replayed)."""
        content = {"task_id": task_id, "request_id": request_id, **body}
        with self.transaction() as db:
            existing = self._replay(db, client_id, "approval", body["message_id"], content)
            if existing is not None:
                return existing, True
            snapshot = self._get(db, task_id, client_id)
            pending = snapshot["pending_input"]
            if snapshot["state"] != "waiting_for_input" or not pending or pending["request_id"] != request_id:
                raise ApiError(410, "expired", "This question was already answered or has expired.")
            if (pending["attempt_id"] != body["attempt_id"] or pending["action_digest"] != body["action_digest"]
                    or body["expected_task_version"] > snapshot["task_version"]):
                raise ApiError(409, "stale_task_version", "This is not the action that was asked about.")
            if datetime.fromisoformat(pending["expires_at"]) <= datetime.now(timezone.utc):
                raise ApiError(410, "expired", "This question has expired; nothing was done.")
            if body["decision"] == "allow" and body.get("unlocked") is not True:
                raise ApiError(409, "needs_unlock", "Unlock the phone to allow this.")
            self._end_approval(db, snapshot)
            self._record(db, client_id, "approval", body["message_id"], content, task_id)
        return snapshot, False

    def _end_approval(self, db, snapshot):
        snapshot.update(state="running", pending_input=None)
        self._forget_question(db, snapshot["task_id"])
        self._event(db, snapshot, "approval_resolved", {"state": "running"})

    def expire_approval(self, task_id, request_id):
        with self.transaction() as db:
            snapshot = self._get(db, task_id)
            if snapshot["state"] == "waiting_for_input" and (snapshot["pending_input"] or {}).get("request_id") == request_id:
                self._end_approval(db, snapshot)

    def adapter_event(self, task_id, attempt_id, kind, payload, session_id=None):
        with self.transaction() as db:
            snapshot = self._get(db, task_id)
            if snapshot["attempt_id"] != attempt_id or snapshot["state"] in TERMINAL:
                return False
            if session_id:
                snapshot["provider_session_id"] = session_id
            if snapshot.get("conversation_id") and (session_id or kind in TERMINAL):
                # A reported session is the conversation's own from now on, so a pending fork is done.
                db.execute("UPDATE conversations SET provider_session_id=coalesce(?, provider_session_id), updated_at=?, "
                           "fork_pending=CASE WHEN ? IS NULL THEN fork_pending ELSE 0 END "
                           "WHERE conversation_id=?", (session_id, now(), session_id, snapshot["conversation_id"]))
            if kind == "started":
                # Persist session identity with an event; claim already recorded running.
                self._event(db, snapshot, "started", {"state": snapshot["state"]})
            elif kind in {"progress", "output", "output_delta"}:
                self._event(db, snapshot, kind, payload)
            elif kind in TERMINAL:
                snapshot.update(state=kind, result=payload, pending_input=None)
                self._forget_question(db, task_id)
                self._event(db, snapshot, "completed" if kind == "succeeded" else kind, payload)
            else:
                raise ValueError("Unsupported adapter event")
        return True

    def recover(self):
        with self.transaction() as db:
            ids = db.execute("SELECT task_id FROM tasks WHERE state IN ('running','cancelling','waiting_for_input')").fetchall()
            for row in ids:
                snapshot = self._get(db, row["task_id"])
                self._forget_question(db, row["task_id"])
                snapshot.update(state="interrupted", pending_input=None, result=result(
                    "Chintu stopped before this task finished. It was not run again.", "worker_lost",
                    partial_effects=snapshot["provider"] != "scripted"))
                self._event(db, snapshot, "interrupted", snapshot["result"])

    def tasks_page(self, limit, cursor=None, client_id=None, conversation_id=None):
        """Tasks visible to ``client_id``, optionally one conversation's turns; ``None`` is the operator's unscoped view."""
        after = 0
        if cursor is not None:
            try:
                after = int(cursor)
                if after < 0 or str(after) != cursor:
                    raise ValueError
            except ValueError:
                raise ApiError(400, "invalid_cursor", "Invalid task cursor.") from None
        query, args = "SELECT rowid,snapshot FROM tasks WHERE rowid>?", [after]
        if client_id is not None:
            query += " AND client_id=?"
            args.append(client_id)
        if conversation_id is not None:
            query += " AND conversation_id=?"
            args.append(conversation_id)
        with self.connection() as db:
            rows = db.execute(query + " ORDER BY rowid LIMIT ?", (*args, limit + 1)).fetchall()
        return {"tasks": [json.loads(r["snapshot"]) for r in rows[:limit]],
                "next_cursor": str(rows[limit - 1]["rowid"]) if len(rows) > limit else None}

    def events_page(self, after, limit, task_id=None, client_id=None):
        with self.connection() as db:
            maximum = db.execute("SELECT coalesce(max(event_id),0) FROM events").fetchone()[0]
            if after > maximum:
                raise ApiError(400, "invalid_cursor", "Event cursor is ahead of the server.")
            query = "SELECT envelope FROM events WHERE event_id>?"
            args = [after]
            if task_id is not None:
                query += " AND task_id=?"
                args.append(task_id)
            if client_id is not None:
                # A board task's events are readable by ID, never mixed into a phone's own stream.
                query += " AND task_id IN (SELECT task_id FROM tasks WHERE client_id IN (?, ?))" if task_id is not None \
                    else " AND task_id IN (SELECT task_id FROM tasks WHERE client_id=?)"
                args += [client_id, BOARD_CLIENT] if task_id is not None else [client_id]
            rows = db.execute(query + " ORDER BY event_id LIMIT ?", (*args, limit + 1)).fetchall()
        events = [json.loads(row["envelope"]) for row in rows[:limit]]
        return {"events": events, "next_cursor": events[-1]["event_id"] if events else after,
                "has_more": len(rows) > limit}

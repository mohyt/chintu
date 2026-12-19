"""The engine's own schedule: the morning and midday runs, started inside `chintu-ataria serve`.

It runs only when `schedule.enabled` is true in the profile, so a computer that still runs the jobs
another way never runs them twice. Each slot is claimed once per day in `engine.sqlite3`, before it
starts. A slot missed while the computer slept runs once on wake when `catch_up` is on, up to `catch_up_hours`
(six) late; only the newest missed slot runs. A run cut short by a stop or restart is marked interrupted and
is not repeated by itself: use `chintu-desktop ataria run`.
"""

import sqlite3
import threading
from contextlib import closing
from datetime import timedelta

from . import delivery, profile as profiles, vault
from .runner import SLOTS, Busy, Runner

ON_TIME = timedelta(minutes=10)
CATCH_UP_HOURS = 6
DEFAULTS = {"morning": "07:00", "midday": "13:30", "evening": "20:00"}


def slots_of(value):
    """The day's slots. The evening one runs no jobs: it rebuilds the board for those who get an evening digest."""
    delivery = value.get("delivery") or {}
    evening = delivery.get("enabled") and any("evening" in (r.get("digests") or []) for r in delivery.get("recipients") or [])
    return SLOTS + (("evening",) if evening else ())


class Scheduler:
    def __init__(self, path, say=print, make_runner=None, clock=None):
        self.path, self.say = path, say
        self.make_runner = make_runner or (lambda value, v: Runner(value, v, self.path.parent, say=say))
        self.clock = clock
        self._stop = threading.Event()
        self._warned = None

    def _open(self, v):
        v.data.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(v.data / "engine.sqlite3", timeout=10)
        db.execute("CREATE TABLE IF NOT EXISTS slots(day TEXT, slot TEXT, started_at TEXT NOT NULL, finished_at TEXT, "
                   "result TEXT NOT NULL, PRIMARY KEY(day, slot))")
        return db

    @staticmethod
    def slot_time(value, slot, now):
        hour, minute = ((value.get("schedule") or {}).get(slot) or DEFAULTS[slot]).split(":")
        return now.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)

    def due(self, value, v, now):
        """The slot to run now, or None."""
        schedule = value.get("schedule") or {}
        if not schedule.get("enabled"):
            return None
        passed = [(self.slot_time(value, slot, now), slot) for slot in slots_of(value) if self.slot_time(value, slot, now) <= now]
        if not passed:
            return None
        at, slot = max(passed)
        if now - at > (timedelta(hours=schedule.get("catch_up_hours", CATCH_UP_HOURS)) if schedule.get("catch_up", True) else ON_TIME):
            return None
        with closing(self._open(v)) as db:
            taken = db.execute("SELECT 1 FROM slots WHERE day=? AND slot=?", (f"{now:%Y-%m-%d}", slot)).fetchone()
        return None if taken else slot

    def recover(self, v):
        """After a restart: what was running is not running any more."""
        with closing(self._open(v)) as db, db:
            db.execute("UPDATE slots SET result='interrupted' WHERE result='running'")

    def tick(self):
        """Run what is due. Returns the slot that ran, or None."""
        value = profiles.load(self.path)
        v = vault.Vault(value, self.path)
        now = self.clock() if self.clock else v.now()
        slot = self.due(value, v, now)
        if slot is None:
            self.resend(value, v)
            return None
        day = f"{now:%Y-%m-%d}"
        with closing(self._open(v)) as db, db:
            if not db.execute("INSERT OR IGNORE INTO slots VALUES (?,?,?,NULL,'running')", (day, slot, v.iso(now))).rowcount:
                return None
        self.say(f"schedule: {slot} run started")
        try:
            reports = self.make_runner(value, v).run(slot)
            bad = [n for n, r in reports.items() if r["result"] == "failed"]
            result = "failed: " + ", ".join(bad) if bad else "ok"
        except Busy:
            result = "skipped: another run was in progress"
        except Exception as error:
            result = f"failed: {type(error).__name__}"
        with closing(self._open(v)) as db, db:
            db.execute("UPDATE slots SET finished_at=?, result=? WHERE day=? AND slot=?", (v.iso(v.now()), result, day, slot))
        self.say(f"schedule: {slot} run {result}")
        return slot

    def resend(self, value, v):
        """Between runs: messages that could not go out earlier."""
        if (value.get("schedule") or {}).get("enabled"):
            delivery.Delivery(value, v, self.say).send()

    def status(self):
        value = profiles.load(self.path)
        v = vault.Vault(value, self.path)
        now = self.clock() if self.clock else v.now()
        schedule = value.get("schedule") or {}
        lines = ["schedule: " + ("on" if schedule.get("enabled") else "off (set schedule.enabled, or run: chintu-desktop ataria init)")]
        runner = self.make_runner(value, v)
        for slot in slots_of(value):
            jobs = "the evening digest" if slot == "evening" else ", ".join(runner.enabled(slot)) or "no jobs"
            lines.append(f"{slot} {self.slot_time(value, slot, now):%H:%M}: {jobs}")
        with closing(self._open(v)) as db:
            for day, slot, started, _, result in db.execute("SELECT * FROM slots ORDER BY started_at DESC LIMIT 6"):
                lines.append(f"{day} {slot}: {result} (started {started[11:16]})")
        return lines

    def _loop(self, seconds):
        try:
            self.recover(vault.Vault(profiles.load(self.path), self.path))
        except Exception as error:
            self.say(f"schedule: {error}")
        while not self._stop.wait(seconds):
            try:
                self.tick()
                self._warned = None
            except Exception as error:
                # A broken profile is said once, not every half minute.
                if str(error) != self._warned:
                    self._warned = str(error)
                    self.say(f"schedule: {error}")

    def start(self, seconds=30):
        threading.Thread(target=self._loop, args=(seconds,), name="ataria-schedule", daemon=True).start()
        return self

    def stop(self):
        self._stop.set()

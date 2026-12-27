import asyncio
import dataclasses
import fcntl
import logging
import sqlite3
from contextlib import suppress
from pathlib import Path

from chintu_adapters import TaskCommand
from chintu_adapters.live import Words

from .auth_env import assert_auth_environment
from .reviews import PreparationError
from .store import TERMINAL, encode, result

log = logging.getLogger("chintu.task")
# Per-attempt budget for progress, output and streamed output deltas; a streamed reply needs many small events.
OUTPUT_EVENT_LIMIT = 1500
OUTPUT_BYTE_LIMIT = 512 * 1024
TEXT_KINDS = {"progress", "output", "output_delta"}


def _preview(text, limit=200):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def _words(text):
    return len(str(text or "").split())


class Manager:
    """Runs what the store lets it claim, with conservative real-runtime recovery quarantine."""

    def __init__(self, store, contract, adapters, projects, notes_folder=None):
        # `adapters` is {provider: adapter}: every agent this computer may run.
        self.store, self.contract, self.adapters, self.projects = store, contract, adapters, projects
        # Returns the current voice-notes folder; the phone can change it while the gateway runs.
        self.notes_folder = notes_folder
        # async (task_id) -> TaskCommand fields the board sets for a card's run: its own folder, or the web.
        self.prepare = None
        self.approvals = {}   # request ID -> (attempt ID, future of the owner's answer)
        for adapter in adapters.values():
            if hasattr(adapter, "approve"):
                adapter.approve = self.approve
        self.live = {}   # task ID -> the words of a live task that has not ended
        self.wakeup = asyncio.Event()
        self.scheduler = None
        self.lock = None
        self.faulted = False

    async def start(self):
        self.lock = open(str(self.store.path) + ".worker.lock", "a+")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            self.lock = None
            raise RuntimeError("Another gateway worker owns this database") from None
        try:
            self.store.recover()
            self.scheduler = asyncio.create_task(self._schedule())
        except BaseException:
            self.lock.close()
            self.lock = None
            raise

    async def close(self):
        try:
            if self.scheduler:
                self.scheduler.cancel()
                with suppress(asyncio.CancelledError):
                    await self.scheduler
            # Shutdown does not assert that a task was intentionally cancelled.
            self.store.recover()
        finally:
            if self.lock:
                self.lock.close()
                self.lock = None

    async def approve(self, task_id, attempt_id, question, action_digest, seconds):
        """Ask the owner about one exact action of a running task. Only their yes in time is True."""
        request_id = self.store.ask_approval(task_id, attempt_id, question, action_digest, seconds)
        if request_id is None:
            return False
        answer = asyncio.get_running_loop().create_future()
        self.approvals[request_id] = (attempt_id, answer)
        try:
            return await asyncio.wait_for(answer, seconds) is True
        except asyncio.TimeoutError:
            return False
        finally:
            del self.approvals[request_id]
            self.store.expire_approval(task_id, request_id)

    def hear(self, task_id, words):
        """What the owner is saying to a live task; None when it is not listening."""
        heard = self.live.get(task_id)
        return None if heard is None else heard.hear(**words)

    def answered(self, request_id, allow):
        _, answer = self.approvals.get(request_id, (None, None))
        if answer is not None and not answer.done():
            answer.set_result(allow)

    async def cancel(self, attempt_id):
        for asked, answer in list(self.approvals.values()):
            if asked == attempt_id and not answer.done():
                answer.set_result(False)
        if attempt_id is not None:
            for adapter in self.adapters.values():   # one of them knows this attempt; the others do nothing
                await adapter.cancel(attempt_id)

    async def _schedule(self):
        """Start every task the store allows now, then wait for new work or for a run to end."""
        runs = set()
        try:
            while True:
                self.wakeup.clear()
                for run in [run for run in runs if run.done()]:
                    runs.discard(run)
                    run.result()   # raises what the run could not record
                claimed = self.store.claim(tuple(self.adapters)) if self.adapters else None
                if claimed is None:
                    await self.wakeup.wait()
                    continue
                run = asyncio.create_task(self._execute(*claimed))
                runs.add(run)
                run.add_done_callback(lambda _: self.wakeup.set())
        except sqlite3.Error:
            # Fail closed on worker storage loss. Operator restart reconciles active work.
            self.faulted = True
        finally:
            for run in runs:
                run.cancel()
            await asyncio.gather(*runs, return_exceptions=True)

    async def _execute(self, snapshot, instruction):
        task_id, attempt_id = snapshot["task_id"], snapshot["attempt_id"]
        output_bytes, output_events = 0, 0
        terminal, counted = False, False
        iterator = None
        try:
            if snapshot["project_id"] not in self.projects:
                raise ValueError("Project registration removed")
            adapter = self.adapters[snapshot["provider"]]
            caps = adapter.capabilities()
            assert_auth_environment(caps.provider)
            project = self.projects[snapshot["project_id"]]
            if (not caps.available or snapshot["provider"] != caps.provider
                    or snapshot["execution_profile"] not in caps.execution_profiles
                    or snapshot["execution_profile"] not in project["execution_profiles"]):
                raise ValueError("Queued task no longer has an available execution profile")
            workspace = self.store.workspace_for_task(task_id)
            # A conversation may narrow the run to a folder inside the workspace, never anywhere else.
            root = Path(project["path"]).resolve()
            if (str(Path(workspace).resolve()) != workspace or not Path(workspace).is_dir()
                    or not Path(workspace).is_relative_to(root)):
                raise ValueError("Registered workspace changed after task acceptance")
            command = TaskCommand(task_id, attempt_id, workspace, instruction,
                                  snapshot["execution_profile"], snapshot["provider_session_id"],
                                  model=snapshot.get("model"), fork=self.store.turn_fork(snapshot),
                                  notes_dir=str(self.notes_folder()) if self.notes_folder else None,
                                  words=self.live.setdefault(task_id, Words()) if snapshot.get("live") else None)
            if self.prepare is not None:
                command = dataclasses.replace(command, **await self.prepare(task_id))
            # INFO carries identifiers and sizes only; instruction/progress/output text is DEBUG.
            log.info("task %s start provider=%s profile=%s project=%s conversation=%s resume=%s instruction_words=%d",
                     task_id[:8], snapshot["provider"], snapshot["execution_profile"], snapshot["project_id"],
                     (snapshot.get("conversation_id") or "-")[:8], bool(snapshot["provider_session_id"]), _words(instruction))
            log.debug("task %s instruction=%r", task_id[:8], _preview(instruction, 160))
            self.store.run_started(task_id, snapshot["provider"], command.model)
            iterator = adapter.run(command)
            async for event in iterator:
                if event.kind == "started":
                    log.info("task %s session %s", task_id[:8], (event.provider_session_id or "")[:36])
                elif event.kind in {"progress", "output"}:
                    # Deltas are too frequent for INFO; their text reaches the log only as the finished output.
                    log.info("task %s %s words=%d", task_id[:8], event.kind, _words(event.payload.get("text")))
                    log.debug("task %s %s: %s", task_id[:8], event.kind, _preview(event.payload.get("text")))
                elif event.kind in TERMINAL:
                    log.info("task %s %s words=%d", task_id[:8], event.kind, _words(event.payload.get("summary")))
                    log.debug("task %s %s: %s", task_id[:8], event.kind, _preview(event.payload.get("summary")))
                if event.kind == "started":
                    if not event.provider_session_id or len(event.provider_session_id) > 512:
                        raise ValueError("Missing or oversized provider session")
                    payload = {}
                elif event.kind in TEXT_KINDS:
                    self.contract.validate("TextPayload", event.payload)
                    payload = event.payload
                    output_bytes += len(encode(payload).encode())
                    output_events += 1
                    if output_bytes > OUTPUT_BYTE_LIMIT or output_events > OUTPUT_EVENT_LIMIT:
                        raise ValueError("Adapter output budget exceeded")
                elif event.kind in TERMINAL:
                    self.contract.validate("TaskResult", event.payload)
                    payload = event.payload
                else:
                    raise ValueError("Unsupported adapter control event")
                if len(encode(payload).encode()) > 16 * 1024:
                    raise ValueError("Adapter event budget exceeded")
                if event.kind in TERMINAL:   # before the task counts as finished, so the statistics are never behind it
                    self.store.run_ended(task_id, event.usage, event.provider_session_id, bool(snapshot["provider_session_id"]))
                    counted = True
                self.store.adapter_event(task_id, attempt_id, event.kind, payload, event.provider_session_id)
                # An early cancellation can precede adapter registration. Deliver it
                # again after started, when the fixture can confirm execution stop.
                if event.kind == "started" and self.store.get(task_id)["state"] == "cancelling":
                    await self.cancel(attempt_id)
                if event.kind in TERMINAL:
                    terminal = True
                    break
            if not terminal:
                self.store.adapter_event(task_id, attempt_id, "interrupted", result(
                    "The agent ended without saying whether it finished.", "worker_lost",
                    partial_effects=snapshot["provider"] != "scripted"))
        except asyncio.CancelledError:
            raise
        except PreparationError as failure:
            # Nothing was started, and the words were written for the owner.
            self.store.adapter_event(task_id, attempt_id, "failed", result(str(failure), "preparation_failed", partial_effects=False))
        except Exception as failure:
            # The local log may name the failure class; the phone-facing result stays generic.
            log.warning("task %s worker failure: %s", task_id[:8], failure.__class__.__name__)
            with suppress(Exception):
                await self.cancel(attempt_id)
            # Never expose exceptions containing prompts, credentials, or host paths.
            self.store.adapter_event(task_id, attempt_id, "interrupted", result(
                "This task stopped without saying whether it finished.", "worker_lost",
                partial_effects=snapshot["provider"] != "scripted"))
        finally:
            self.live.pop(task_id, None)
            if not counted:
                with suppress(sqlite3.Error):
                    self.store.run_ended(task_id)
            if iterator is not None and hasattr(iterator, "aclose"):
                with suppress(Exception):
                    await iterator.aclose()

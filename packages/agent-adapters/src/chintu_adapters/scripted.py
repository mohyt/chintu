"""Deterministic no-I/O fixture; instructions are never executed."""

import asyncio
import uuid
from typing import AsyncIterator

from .types import AdapterCapabilities, AdapterEvent, TaskCommand, bounded_text, result, tool_catalog


# The same choices the Agent SDK runtime offers by default, so the phone's model picker can be exercised.
SCRIPTED_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")


class ScriptedAdapter:
    def __init__(self) -> None:
        self._running: dict[str, asyncio.Event] = {}
        self.commands: list[TaskCommand] = []  # what each attempt was asked, for tests

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities("scripted", True, ("inspect", "develop"), True, True,
                                   False, False, False, models=SCRIPTED_MODELS, fork=True)

    async def run(self, command: TaskCommand) -> AsyncIterator[AdapterEvent]:
        if command.execution_profile not in self.capabilities().execution_profiles:
            yield AdapterEvent("failed", result("Unsupported execution profile.", error="unsupported_capability"))
            return
        if command.attempt_id in self._running:
            yield AdapterEvent("failed", result("Attempt already running.", error="invalid_state"))
            return
        if command.model is not None and command.model not in SCRIPTED_MODELS:
            yield AdapterEvent("failed", result("Model is not enabled for this runtime.", error="unsupported_capability"))
            return
        self.commands.append(command)
        signal = asyncio.Event()
        self._running[command.attempt_id] = signal
        # A fork gets a new session derived from the attempt; the saved one is never reported back.
        session = None if command.fork else command.provider_session_id
        session = session or str(uuid.uuid5(uuid.NAMESPACE_URL, "chintu-scripted:" + (
            command.attempt_id if command.fork else command.task_id)))
        try:
            yield AdapterEvent("started", {}, session)
            yield AdapterEvent("progress", {"text": "Running scripted fixture; no tools or filesystem access."}, session)
            if command.instruction.strip() == "[wait]":
                await signal.wait()
            else:
                await asyncio.sleep(0)
            if signal.is_set():
                yield AdapterEvent("cancelled", result("Scripted task cancelled; no effects occurred."), session)
            elif command.instruction.strip() == "[fail]":
                yield AdapterEvent("failed", result("Scripted fixture failure.", error="fixture_failure"), session)
            elif command.instruction.strip() == "[interrupt]":
                yield AdapterEvent("interrupted", result("Scripted fixture interrupted.", error="fixture_interruption"), session)
            else:
                summary = "Scripted reply: " + command.instruction
                yield AdapterEvent("output", {"text": bounded_text(summary[:2000])}, session)
                yield AdapterEvent("succeeded", result(summary), session)
        finally:
            self._running.pop(command.attempt_id, None)

    async def tools(self, project_path: str, execution_profile: str) -> dict:
        return tool_catalog("static", reason="The scripted fixture has no tools; it only echoes instructions.")

    async def cancel(self, attempt_id: str) -> None:
        signal = self._running.get(attempt_id)
        if signal is not None:
            signal.set()

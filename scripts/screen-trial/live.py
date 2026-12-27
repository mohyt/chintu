"""Speak to a private desktop word by word, with real Claude, and see when things happen. Run it through desktop.sh; it costs a little usage."""

import asyncio
import os
import sys
import time

from chintu_adapters import screen
from chintu_adapters.agent_sdk import ClaudeAgentAdapter
from chintu_adapters.live import Words
from chintu_adapters.types import TaskCommand

SPEECH = {
    "letter": [("write to sam@example.com and then write see you at five as the message and then send it", 4), ],
    "stop": [("type the numbers one to nine into the message one after another as nine separate steps", 3), ("stop", 3), ("write only hello as the message", 4)],
}
WORD = .3   # seconds, an ordinary speaking speed


async def main(name):
    start = time.monotonic()
    say = lambda *what: print("%5.1f" % (time.monotonic() - start), *what, flush=True)

    async def yes(task, attempt, question, digest, seconds):
        say("   ASKED:", " | ".join(question.splitlines()))
        return True

    adapter = ClaudeAgentAdapter(model=sys.argv[2] if len(sys.argv) > 2 else "claude-opus-5-6", screen_config=screen.ScreenConfig(), profiles=("inspect",), timeout_seconds=60)
    adapter.approve = yes
    words = Words()

    async def speak():
        await asyncio.sleep(1)
        for number, (text, pause) in enumerate(SPEECH[name], 1):
            parts = text.split()
            for count, word in enumerate(parts, 1):
                await asyncio.sleep(WORD)
                say(word)
                words.hear(number, count, " ".join(parts[:count]))
            await asyncio.sleep(1.5)
            words.hear(number, len(parts) + 1, text, final=True)
            await asyncio.sleep(pause)
        words.hear(99, 1, end=True)
        say("(end)")

    speaking = asyncio.create_task(speak())
    async for event in adapter.run(TaskCommand("t", "t", os.environ["D"], "Live", screen.PROFILE, words=words)):
        if event.kind != "output_delta":
            say("  ", event.kind, event.payload.get("text") or event.payload.get("summary") or "")
    speaking.cancel()
    with open(os.path.join(os.environ["D"], "log")) as handle:
        print("".join(handle.readlines()[-4:]))


asyncio.run(main(sys.argv[1]))

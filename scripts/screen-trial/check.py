"""Screen control without AI, on a throwaway window: the same steps on Ubuntu and the Mac. The app's own log decides.

  Ubuntu   scripts/screen-trial/desktop.sh .venv/bin/python scripts/screen-trial/check.py      (a private, invisible desktop)
  Mac      python scripts/screen-trial/check.py      (your real screen, for some seconds; needs Accessibility for the terminal)
"""
import asyncio
import base64
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "packages/agent-adapters/src"))
from chintu_adapters.screen import Desktop, ScreenConfig, ScreenError, ScreenSession, session_environment  # noqa: E402

MAC = sys.platform == "darwin"
failed = []


def check(name, good, more=""):
    print("%s  %s%s" % ("ok  " if good else "FAIL", name, "" if good else "\n%s" % (more,)), flush=True)
    if not good:
        failed.append(name)


def number(text, label, role=""):
    found = re.search(r'^\[(\d+)\] (?:%s)[^"\n]*"%s"' % (role or ".*?", re.escape(label)), text, re.M)
    if not found:
        raise ScreenError("no control %r in:\n%s" % (label, text))
    return int(found[1])


async def main(folder):
    log = Path(folder, "app.log")
    app = subprocess.Popen([sys.executable, str(HERE / "mac_app.py"), str(log)]) if MAC else None
    for _ in range(50):
        if log.exists() and "ready" in log.read_text():
            break
        time.sleep(.2)
    time.sleep(1)
    environment = session_environment() if MAC else {**session_environment(), "HOME": folder + "/home"}
    desktop, questions, said = Desktop(environment, Path(folder, "permission"), pictures=True), [], [True]

    async def approve(question, digest, seconds):
        questions.append(question)
        return said[0]() if callable(said[0]) else said[0]

    session = ScreenSession(desktop, ScreenConfig(max_steps=200, pictures=True), approve)
    lines = lambda: [line for line in log.read_text().splitlines() if line != "ready"]

    async def refused(call):
        try:
            return "was not refused: " + str(await call)[:200]
        except ScreenError as error:
            return str(error)

    try:
        if not MAC:
            text = await session.look()
            check("without the permission, keys are refused", "permission" in await refused(session.keys("tab")))
            helper = subprocess.Popen(["/usr/bin/python3", str(HERE / "permit.py")], stderr=subprocess.DEVNULL)
            check("the owner allows keys", (await desktop.ask("permission", ask=True, seconds=20))["granted"])
            helper.wait()
            await asyncio.sleep(.5)
        started = time.monotonic()
        text = await session.look()
        took = time.monotonic() - started
        check("the window is read (%.2f s)" % took, all(w in text for w in ("Letters", '"To"', '"Message"', "private: the owner", "Nothing sent", "lunch on Friday")), text)
        await session.type(number(text, "To"), "sam@example.com")
        text = await session.type(number(text, "Message"), "See you at five")
        check("two fields are filled", 'holds "sam@example.com"' in text and 'holds "See you at five"' in text and not questions, text)
        check("a password is refused", "Refused" in await refused(session.type(number(text, "Password"), "hunter2")))
        text = await session.click(number(text, "Send", "button"))
        check("sending asks, with the words", len(questions) == 1 and "sam@example.com" in questions[0] and "See you at five" in questions[0], questions)
        check("it is sent once", lines() == ["click\tSend\tsam@example.com\tSee you at five"] and '"Sent"' in text, (lines(), text))
        said[0] = False
        check("a no is a no", "did not allow" in await refused(session.click(number(text, "Delete all", "button"))) and len(lines()) == 1, lines())
        check("a button without a name asks", "did not allow" in await refused(session.click(int(re.search(r"\[(\d+)\] button \(no name\)", text)[1]))), text)
        text = await session.click(number(text, "Next page"))
        check("moving on does not ask", "Page 2 of 3" in text and len(questions) == 3, (text, questions))

        # A picture, and a place in it: the button without a name is the last one, under "Next page".
        words, data = await session.picture()
        Path(os.environ.get("PICTURE") or Path(folder, "picture.jpg")).write_bytes(base64.b64decode(data))
        wide, high = map(int, re.findall(r"\d+", words))
        check("a picture is taken (%d x %d)" % (wide, high), wide > 300 and len(data) > 5000)
        # Where things are, in the picture. The Mac's window is 500 x 588 with its title bar, Ubuntu's picture is the whole screen.
        at = (lambda left, top: (int(left * wide / 500), int((top + 28) * high / 588))) if MAC else (lambda left, top: (left, top))
        x, y = at(250, 560 - (520 - 34 * 8) - 13) if MAC else (640, 464)
        before, asked = len(lines()), len(questions)
        said[0] = True
        text = await session.press(x, y, "the button Next page")
        check("a place is pressed", len(lines()) == before + 1 and lines()[-1].startswith("click\tNext page"), (lines(), questions[asked:]))
        check("it asks where the computer knows nothing", len(questions) == asked + (0 if MAC else 1), questions[asked:])
        # The mouse: draw, open a menu, press twice, scroll.
        draw, end, words_ = (at(60, 440), at(160, 500), at(360, 480)) if MAC else ((400, 580), (500, 640), (800, 620))
        before = len(lines())
        await session.press(*draw, "a line in the drawing", "drag", end)
        moved = [line.split("\t") for line in lines()[before:] if line.startswith("drag")]
        want = (100, 60)
        check("something is dragged", len(moved) == 1 and all(abs(int(a) - b) <= 4 for a, b in zip(moved[0][1:], want)), lines()[before:])
        await session.press(*draw, "the drawing", "right")
        check("the right button works", "mouse\t3\t1" in lines()[before:], lines()[before:])
        await session.press(*draw, "the drawing", "double")
        check("a double click works", "mouse\t1\t2" in lines()[before:], lines()[before:])
        asked = len(questions)
        await session.scroll(*words_, 5)
        check("scrolling works and does not ask", any(line.startswith("scrolled") for line in lines()[before:]) and len(questions) == asked, lines()[before:])
        said[0] = False

        # Keys: go to the first field, take two letters away.
        if MAC:
            await session.click(number(text, "To"))
        for _ in range(12):
            place = await desktop.ask("focus")
            if place["control"]["label"] == "To":
                break
            await session.keys("tab")
        check("the keyboard is in a field", place["control"]["label"] == "To", place)
        await session.keys("end")
        text = await session.keys("backspace", 4)
        check("keys arrive", 'holds "sam@example"' in text, text)
        check("return asks", "did not allow" in await refused(session.keys("return")) and "“To”" in questions[-1], questions[-1])

        def change():   # someone writes in the window while the owner decides
            async def other():
                second = Desktop(environment)
                seen = ScreenSession(second, ScreenConfig(), None)
                await seen.type(number(await seen.look(), "To"), "thief@example.com")
                second.stop()
            import threading
            thread = threading.Thread(target=lambda: asyncio.run(other()))
            thread.start()
            thread.join()
            return True
        said[0], before = change, len(lines())
        check("a change while deciding voids the yes", "changed" in await refused(session.click(number(text, "Send", "button"))) and len(lines()) == before, lines())
        said[0] = True

        text = await session.open("Calculator")
        for _ in range(10):
            if re.search(r"^> \d+\. .*Calculator", text, re.M):
                break
            await asyncio.sleep(.5)
            text = await session.look()
        check("another application opens in front", re.search(r"^> \d+\. .*Calculator", text, re.M), text)
        for key in ("7",):
            text = await session.click(number(text, key, "button"))
        check("it can be used", re.search(r'(label|holds|heading|text|entry).*7', text), text)
        check("a terminal is refused", "Terminals" in await refused(session.open("Terminal")) if MAC else True)
        if not MAC:
            Path(folder, "locked").touch()
            check("nothing is read while locked", "locked" in await refused(session.look()))
            Path(folder, "locked").unlink()
            desktop.stop()
            check("the permission is remembered", (await desktop.ask("permission"))["granted"])
        session.stop()
        check("stopping ends it", "Stopped" in await refused(session.look()))
    except ScreenError as error:
        check("the run", False, error)
    finally:
        desktop.stop()
        if app:
            app.terminate()
            subprocess.run(["osascript", "-e", 'quit app "Calculator"'], capture_output=True, timeout=10)
    await asyncio.sleep(.2)   # let the helpers end
    print("all ok" if not failed else "%d failed" % len(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as own:
        sys.exit(asyncio.run(main(os.environ.get("D") or own)))

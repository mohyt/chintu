import asyncio
import time
import unittest

from chintu_adapters.live import Words
from chintu_adapters.screen import Desktop


class HelperTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_cancelled_request_does_not_shift_the_answers(self):
        class Slow(Desktop):
            running = 0

            async def _ask(self, order, seconds, values):
                self.running += 1
                assert self.running == 1
                await asyncio.sleep(.05)
                self.running -= 1
                return order
        desktop = Slow()
        first = asyncio.create_task(desktop.ask("one"))
        await asyncio.sleep(.01)
        first.cancel()
        self.assertEqual(await desktop.ask("two"), "two")


class WordsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 0.0

    def words(self):
        return Words(lambda: self.now)

    def said(self, words):
        return [words.ready.get_nowait() for _ in range(words.ready.qsize())]

    def grow(self, words, text, utterance=1):
        """The words as a recogniser reports them, one more each time."""
        parts = text.split()
        for count in range(1, len(parts) + 1):
            words.hear(utterance, count, " ".join(parts[:count]))
        return len(parts)

    async def test_a_part_goes_when_the_next_begins(self):
        words = self.words()
        self.grow(words, "open the calculator and then type twelve")
        self.assertEqual(self.said(words), ["open the calculator"])
        words.hear(1, 99, "open the calculator and then type twelve times twelve", final=True)
        self.assertEqual(self.said(words), ["type twelve times twelve"])

    async def test_and_alone_does_not_cut(self):
        words = self.words()
        self.grow(words, "send it to Ana and Bob, the usual people")
        self.assertEqual(self.said(words), [])

    async def test_endless_connecting_words_take_no_time(self):
        words, start = self.words(), time.perf_counter()
        words.hear(1, 1, "and then " * 440 + "x")
        words.hear(1, 2, "and " * 990 + "x")
        self.assertLess(time.perf_counter() - start, 1)

    async def test_changed_words_are_corrected(self):
        words = self.words()
        self.grow(words, "write to Anna then open the calendar")
        self.said(words)
        words.hear(1, 50, "write to Hannah then open the calendar", final=True)
        self.assertEqual(self.said(words), ["Correction. All of what I said was: write to Hannah then open the calendar"])

    async def test_capitals_and_commas_are_no_change(self):
        words = self.words()
        self.grow(words, "open files then open notes")
        words.hear(1, 50, "Open Files, then open Notes.", final=True)
        self.assertEqual(self.said(words), ["open files", "open Notes."])

    async def test_old_and_repeated_messages_are_ignored(self):
        words = self.words()
        self.assertTrue(words.hear(1, 2, "scroll down", final=True))
        self.assertFalse(words.hear(1, 2, "scroll down", final=True))
        self.assertFalse(words.hear(1, 1, "scroll"))
        self.assertEqual(self.said(words), ["scroll down"])
        self.assertTrue(words.hear(2, 1, "scroll down", final=True))
        self.assertEqual(self.said(words), ["scroll down"])

    async def test_a_lost_final_message_loses_no_words(self):
        words = self.words()
        words.hear(1, 1, "scroll down")
        words.hear(2, 1, "next")
        self.assertEqual(self.said(words), ["scroll down"])

    async def test_the_end(self):
        words = self.words()
        words.hear(1, 1, "scroll down")
        self.assertTrue(words.hear(1, 2, end=True))
        self.assertFalse(words.hear(1, 3, "more"))
        self.assertEqual(self.said(words), ["scroll down", None])

    async def test_pauses(self):
        words = Words()
        task = asyncio.create_task(words.watch())
        try:
            words.hear(1, 1, "write a letter to")   # clearly not finished
            await asyncio.sleep(.9)
            self.assertEqual(self.said(words), [])
            words.hear(1, 2, "write a letter to Sam")
            await asyncio.sleep(.9)
            self.assertEqual(self.said(words), ["write a letter to Sam"])
            words.hear(2, 1, "stop")
            await asyncio.sleep(.4)
            self.assertEqual(self.said(words), ["stop"])
        finally:
            task.cancel()


if __name__ == "__main__":
    unittest.main()

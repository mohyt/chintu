import tempfile
import unittest
from pathlib import Path

from chintu_desktop import setup_window


class SetupWindowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.path = self.base / "ataria.json"
        self.seen = []

    def answer(self, question):
        """Every default, a name, a vault, and no to lists that would go on."""
        self.seen.append(question)
        if "call you" in question.text:
            return "Sam" if question.problem else ""
        if question.text == "Timezone":
            return "Asia/Singapore"
        if question.text == "Vault folder":
            return str(self.base / "vault")
        if question.text.startswith("Add "):
            return "No"
        return question.current

    def test_the_same_interview_saves_a_profile(self):
        self.assertIn("Saved.", setup_window.run_setup(self.path, self.answer))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertIn('"Sam"', self.path.read_text())
        self.assertIn("This one is needed.", [q.problem for q in self.seen])
        self.assertTrue(any(q.part.startswith("C. ") for q in self.seen))
        # Editing again shows the saved answers.
        self.seen.clear()
        setup_window.run_setup(self.path, self.answer)
        self.assertEqual(next(q for q in self.seen if q.text == "Timezone").current, "Asia/Singapore")

    def test_closing_the_window_saves_nothing(self):
        self.assertEqual(setup_window.run_setup(self.path, lambda question: None), "Nothing was saved.")
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()

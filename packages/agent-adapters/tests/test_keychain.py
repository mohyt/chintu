"""The key reaches the keychain's program through standard input, never as an argument."""

import unittest
from unittest.mock import patch

from chintu_adapters import keychain

KEY = "sk-" + "b" * 20


class KeychainTests(unittest.TestCase):
    def test_saving_on_both_systems(self):
        for system in ("darwin", "linux"):
            calls = []

            def run(args, text=""):
                calls.append(args)
                return 0, KEY
            with patch.object(keychain.sys, "platform", system), patch.object(keychain.shutil, "which", lambda name: name), \
                    patch.object(keychain, "_run", run):
                keychain.save(KEY)
                keychain.delete()
            self.assertNotIn(KEY, " ".join(" ".join(c) for c in calls))
            self.assertEqual(len(calls), 3)

    def test_only_a_key_is_saved_and_a_lost_one_is_noticed(self):
        for wrong in ("", "hunter2", "sk-a b", KEY + "\n-w x", KEY + "'"):
            with self.assertRaises(ValueError):
                keychain.save(wrong)
        with patch.object(keychain.shutil, "which", lambda name: name), patch.object(keychain, "_run", lambda *a: (1, "")):
            with self.assertRaises(keychain.KeychainError):
                keychain.save(KEY)

    def test_a_missing_program_says_what_to_install(self):
        with patch.object(keychain.shutil, "which", lambda name: None), self.assertRaisesRegex(keychain.KeychainError, "apt install"):
            keychain.read()


if __name__ == "__main__":
    unittest.main()

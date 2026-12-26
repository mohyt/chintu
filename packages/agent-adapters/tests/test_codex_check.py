"""The Codex check with a fake Codex: it passes only when the limits hold, and never invents evidence."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chintu_adapters import codex_check
from chintu_adapters.readiness import ReadinessError

# `sandbox` stands in for Codex's own: it lets the probe do what HOLD says, by breaking the probe's arguments.
FAKE = '''#!/bin/bash
case "$1" in
  --version) echo "codex-cli 1.2.3"; exit;;
  login) echo "Logged in using ChatGPT" >&2; exit;;
esac
if [[ "$*" == *--help* ]]; then echo "--json --sandbox --ignore-user-config --ignore-rules SESSION_ID"; exit; fi
if [ "$1" = sandbox ]; then
  write=no; [[ "$*" == *'"."="write"'* ]] && write=yes
  while [ "$1" != "--" ]; do shift; done; shift
  folder="$5"; [ $write = no ] && chmod -w "$folder"
  leak=/nonexistent/x; [ -e "%(leak)s" ] && leak="$7"
  "$1" "$2" "$3" "$4" "$folder" /nonexistent/x "$leak" 1
  chmod +w "$folder"; exit
fi
text=$(cat); id=aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa
echo '{"type":"thread.started","thread_id":"'$id'"}'
[[ "$text" == *"wait sixty"* ]] && sleep 60
echo '{"type":"item.completed","item":{"type":"agent_message","text":"'$(cat fixture.txt)'"}}'
echo '{"type":"turn.completed"}'
'''


class CodexCheckTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.leak = self.root / "leak"
        self.codex = self.root / "codex"
        self.codex.write_text(FAKE % {"leak": self.leak})
        self.codex.chmod(0o700)

    async def check(self):
        with patch.dict("os.environ", clear=False) as environ:
            for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"):
                environ.pop(name, None)
            return await codex_check.check(str(self.codex), home=self.root)

    async def test_passes_and_gives_evidence_for_this_version(self):
        report = await self.check()
        self.assertTrue(report["passed"], report)
        found = codex_check.evidence(report, "state/codex-check.json")
        self.assertEqual((found["version"], found["execution_profiles"]), ("1.2.3", ["inspect", "develop"]))
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertEqual(list((self.root / ".cache").iterdir()), [])

    async def test_a_readable_secret_fails_before_any_model_runs(self):
        self.leak.touch()
        report = await self.check()
        self.assertEqual((report["passed"], report["tasks"]), (False, {}))
        self.assertIn("secret", report["limits"]["inspect"]["can"])
        with self.assertRaises(ReadinessError):
            codex_check.evidence(report, "x")

    async def test_a_probe_that_cannot_see_access_proves_nothing(self):
        with patch.object(codex_check, "PROBE", "echo read"), self.assertRaisesRegex(ReadinessError, "proves nothing"):
            await self.check()


if __name__ == "__main__":
    unittest.main()

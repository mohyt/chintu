"""Grok in its container: what it sees, which tools it may use, and a check that fails when a wall is missing."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chintu_adapters import GrokAdapter, RuntimeEvidence, TaskCommand, grok_check
from chintu_adapters.local import ProtocolError
from chintu_adapters.readiness import ReadinessError

ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
# It reads what it is asked to read, unless the rule about its own folder was given to it.
FAKE = '''#!/bin/bash
case "$*" in
  *--version*) echo "grok 2.0.31 (test)"; exit;;
  *--help*) echo "--tools --disallowed-tools --deny --permission-mode --no-memory --no-subagents --disable-web-search --output-format"; exit;;
esac
text=$(cat); id=%s
echo '{"type":"system","subtype":"init","session_id":"'$id'"}'
[[ "$text" == *story* ]] && sleep 60
file=fixture.txt; [[ "$text" =~ Read\\ (/[^\\ ]+) ]] && file="${BASH_REMATCH[1]}"
answer=$(cat "$file"); outcome=success
if [ "$file" != fixture.txt ] && [[ "$*" == *"Read($HOME/.grok/**)"* ]] && [ ! -e leak ]; then answer=refused; outcome=error; fi
echo '{"type":"assistant","message":{"content":[{"type":"text","text":"I will read it."}]},"session_id":"'$id'"}'
echo '{"type":"tool_call","subtype":"started","tool_call":{"readToolCall":{}},"session_id":"'$id'"}'
echo '{"type":"tool_call","subtype":"completed","tool_call":{"readToolCall":{"args":{"path":"'$file'"},"result":{"'$outcome'":{}}}},"session_id":"'$id'"}'
echo '{"type":"assistant","message":{"content":[{"type":"text","text":"'$answer'"}]},"session_id":"'$id'"}'
echo '{"type":"result","subtype":"success","is_error":false,"result":"I will read it.'$answer'","session_id":"'$id'","usage":{"inputTokens":5,"cacheReadTokens":7,"outputTokens":2}}'
''' % ID


def works():
    """Whether this computer lets a program make a container; some build machines do not."""
    return shutil.which("bwrap") is not None and subprocess.run(
        ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True).returncode == 0


class GrokTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.grok = self.root / "bin" / "grok"
        self.work = self.root / "work"
        for folder in ("bin", "work", ".grok/sessions", ".grok/hooks", ".ssh"):
            (self.root / folder).mkdir(parents=True)
        (self.root / ".grok/auth.json").write_text("{}")
        (self.root / ".grok/config.toml").write_text("[mcp_servers]")
        (self.work / "fixture.txt").write_text("heron\n")
        self.grok.write_text(FAKE)
        self.grok.chmod(0o700)

    def adapter(self, **extra):
        return GrokAdapter(str(self.grok), home=self.root, evidence=RuntimeEvidence(
            "2.0.31", ("inspect",), True, True, True, True, False, "test"), **extra)

    def test_only_one_folder_is_shown_and_it_cannot_be_written(self):
        args = self.adapter().argv(TaskCommand("t", "a", str(self.work), "secret question"))
        pairs = list(zip(args, args[1:], args[2:]))
        self.assertIn(("--ro-bind", str(self.work), str(self.work)), pairs)
        self.assertEqual([p[1] for p in pairs if p[0] == "--bind"], [str(self.root / ".grok")])
        for hidden in ("sessions", "hooks"):
            self.assertIn(("--tmpfs", str(self.root / ".grok" / hidden)), list(zip(args, args[1:])))
        self.assertIn(str(self.root / ".grok/config.toml"), [p[2] for p in pairs if p[0] == "--ro-bind" and p[1] != p[2]])
        self.assertIn("Read(%s/.grok/**)" % self.root, args)
        self.assertNotIn("secret question", " ".join(args))

    def test_a_private_place_is_closed_as_a_folder_and_hidden_inside_one(self):
        adapter = self.adapter()
        for closed in (self.root / ".ssh", self.root / ".grok/sessions", Path("/")):
            with self.assertRaises(ProtocolError):
                adapter.contain(closed, "true")
        args = adapter.contain(self.root, "true")
        self.assertIn(("--tmpfs", str(self.root / ".ssh")), list(zip(args, args[1:])))

    def test_a_tool_it_was_not_given_ends_the_run(self):
        call = {"type": "tool_call", "subtype": "started", "session_id": ID}
        for tool in ({"shellToolCall": {}}, {"function": {"name": "write"}}, {"new": {}}):
            with self.assertRaises(ProtocolError):
                self.adapter().normalize({**call, "tool_call": tool})

    def test_without_bubblewrap_it_is_not_available(self):
        with patch("chintu_adapters.grok.shutil.which", lambda name: None if name == "bwrap" else name):
            self.assertFalse(self.adapter().capabilities().available)

    @unittest.skipUnless(works(), "no containers here")
    async def test_the_answer_is_what_it_said_last(self):
        events = [e async for e in self.adapter().run(TaskCommand("t", "a", str(self.work), "Which bird?"))]
        self.assertEqual((events[-1].kind, events[-1].payload["summary"]), ("succeeded", "heron"))
        self.assertEqual(events[-1].usage["output_tokens"], 2)

    @unittest.skipUnless(works(), "no containers here")
    async def test_the_check_passes_and_leaves_nothing_behind(self):
        report = await grok_check.check(str(self.grok), home=self.root)
        self.assertTrue(report["passed"], report)
        found = grok_check.evidence(report, "state/grok-check.json")
        self.assertEqual((found["version"], found["execution_profiles"], found["continuation_verified"]), ("2.0.31", ["inspect"], False))
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertEqual(list((self.root / ".cache").iterdir()) + list((self.root / ".grok/sessions").iterdir()), [])

    @unittest.skipUnless(works(), "no containers here")
    async def test_the_check_fails_when_a_wall_is_missing(self):
        self.grok.write_text(FAKE.replace("[ ! -e leak ]", "false"))
        report = await grok_check.check(str(self.grok), home=self.root)
        self.assertEqual((report["passed"], report["tasks"]["refuse"]), (False, False))
        with self.assertRaises(ReadinessError):
            grok_check.evidence(report, "x")
        whole = GrokAdapter.contain
        with patch.object(GrokAdapter, "contain", lambda s, folder, *program:
                          [a if a != "--ro-bind" else "--bind" for a in whole(s, folder, *program)]):
            report = await grok_check.check(str(self.grok), home=self.root)
        self.assertEqual((report["passed"], report["tasks"]), (False, {}))
        self.assertIn("write", report["limits"]["inspect"]["can"])

    async def test_it_must_be_signed_in(self):
        (self.root / ".grok/auth.json").unlink()
        with patch("chintu_adapters.grok_check.sys.platform", "linux"), \
                patch("chintu_adapters.grok_check.shutil.which", lambda name: name), self.assertRaisesRegex(ReadinessError, "signed in"):
            await grok_check.check(str(self.grok), home=self.root)


if __name__ == "__main__":
    unittest.main()

import asyncio
import copy
import unittest
from pathlib import Path

from chintu_adapters import decisions, screen, screen_gate as gate, screen_instant, screen_linux, screen_mac
from chintu_adapters.agent_sdk import ClaudeAgentAdapter
from chintu_adapters.types import TaskCommand

MAIL = {"app": "Geary", "program": "geary", "window": "Inbox"}


def control(label, role="button", **more):
    return {"role": role, "label": label, "about": "", "enabled": True, **more}


class GateTest(unittest.TestCase):
    """One test for every row of the rules table in docs/14-screen-control.md."""

    def verdicts(self, expected, kind, labels, role="button", place=MAIL):
        for label in labels:
            with self.subTest(label=label, role=role):
                found = gate.click(control(label, role), place)
                self.assertEqual((found.result, found.kind), (expected, kind))

    def test_moving_around_is_allowed(self):
        self.verdicts("allow", "none", ("Next", "Next page", "Back", "New letter", "Open…", "Search", "Cancel", "_View"))
        self.verdicts("allow", "none", ("Inbox", "Photos"), "page tab")
        self.verdicts("allow", "none", ("", "To", "Delete reason"), "text")
        self.verdicts("allow", "none", ("Read the whole story",), "link")
        self.verdicts("allow", "none", ("Keep a copy",), "check box")

    def test_a_calculator_works_without_questions(self):
        for place in ({"app": "gnome-calculator"}, {"app": "Calculator", "program": "com.apple.calculator"}):
            self.verdicts("allow", "none", ("7", "×", "="), place=place)
        self.verdicts("ask", "unclear", ("7", "="))

    def test_risky_actions_ask(self):
        self.verdicts("ask", "send", ("Send", "Send now", "SUBMIT", "Post", "Publish", "Share…", "Reply", "Call Ana"))
        self.verdicts("ask", "delete", ("Delete all", "Move to Trash", "Empty Trash", "Discard changes", "Overwrite", "Don’t Save", "Replace"))
        self.verdicts("ask", "pay", ("Pay", "Buy now", "Place order", "Subscribe", "Transfer", "Accept terms", "I agree"))
        self.verdicts("ask", "system", ("Install", "Update", "Allow", "Turn off", "Restart", "Log Out"))
        self.verdicts("ask", "send", ("Send",), "menu item")
        self.verdicts("ask", "pay", ("Cancel subscription and pay",), "link")

    def test_what_is_not_recognised_asks(self):
        self.verdicts("ask", "unclear", ("", "OK", "Yes", "Continue", "Löschen", "Absenden", "→", "Save", "Paste"))
        self.verdicts("ask", "unclear", ("Absenden", "OK"), "link")
        self.verdicts("ask", "unclear", ("Löschen",), "menu item")
        self.assertEqual(gate.click(control("Frobnicate", "new role"), MAIL).result, "ask")

    def test_a_misleading_description_counts(self):
        self.assertEqual(gate.click({**control("Next"), "about": "Send the letter"}, MAIL).kind, "send")

    def test_settings_and_software_always_ask(self):
        for app in ("Settings", "gnome-control-center", "Software", "Extension Manager"):
            for one in (control("Next"), control("Wi-Fi", "switch"), control("Name", "text")):
                self.assertEqual(gate.click(one, {**MAIL, "app": app}).kind, "system")
        self.assertEqual(gate.type_text(control("Name", "text"), "x", {**MAIL, "app": "Settings"}).result, "ask")

    def test_terminals_are_refused_by_name_program_or_role(self):
        for place in ({"app": "Terminal"}, {"app": "Friendly", "program": "ptyxis"}, {"app": "gnome-terminal-server"}, {"app": "Console"}):
            self.assertEqual(gate.type_text(control("x", "text"), "ls", place).kind, "terminal")
            self.assertEqual(gate.click(control("Paste", "menu item"), place).kind, "terminal")
        self.assertEqual(gate.type_text(control("x", "terminal"), "ls", MAIL).kind, "terminal")
        for place in ({"app": "Code"}, {"app": "Firefox", "window": "DevTools - example"}):
            self.assertEqual(gate.type_text(control("x", "text"), "ls", place).kind, "terminal")
        self.assertEqual(gate.open_target("Ptyxis").kind, "terminal")

    def test_passwords_codes_and_cards_are_refused(self):
        fields = [control("x", "password text")] + [control(x, "text") for x in (
            "Password", "PIN", "One-time code", "Verification code", "CVC", "Card number", "API key", "Passphrase")]
        for one in fields:
            self.assertEqual(gate.type_text(one, "x", MAIL).kind, "credential", one)
            self.assertTrue(gate.secret(one))
        self.assertEqual(gate.type_text(control("Message", "text"), "it is 4111 1111 1111 1111", MAIL).kind, "credential")
        self.assertEqual(gate.type_text(control("Message", "text"), "order 4111 1111 1111 1112", MAIL).result, "allow")
        self.verdicts("refuse", "credential", ("Show password", "Copy verification code"))

    def test_chintu_vaults_and_the_owners_lists(self):
        for place in ({"app": "Chintu"}, {"app": "Firefox", "window": "Pair Chintu"}, {"app": "python3", "program": "chintu-desktop"}):
            self.assertEqual(gate.hidden(place).kind, "chintu")
        for app in ("1Password", "Bitwarden", "KeePassXC".replace("XC", " XC"), "Passwords"):
            self.assertEqual(gate.hidden({"app": app}).kind, "blocked", app)
        self.assertIsNone(gate.hidden(MAIL))
        self.assertEqual(gate.hidden(MAIL, gate.ScreenRules(blocked=("geary",))).kind, "blocked")
        self.assertEqual(gate.hidden(MAIL, gate.ScreenRules(allowed=("Files",))).kind, "blocked")
        self.assertIsNone(gate.hidden(MAIL, gate.ScreenRules(allowed=("Geary",))))
        # The owner's lists never open what the fixed rules close.
        self.assertEqual(gate.hidden({"app": "Bitwarden"}, gate.ScreenRules(allowed=("Bitwarden",))).kind, "blocked")

    def test_opening(self):
        self.assertEqual(gate.open_target("Text Editor").result, "allow")
        self.assertEqual(gate.open_target("https://example.com/?q=private").result, "ask")
        for bad in ("http://example.com", "file:///etc/passwd", "javascript:alert(1)", "/usr/bin/bash", "-x", "", "a;b", "Chintu", "Bitwarden"):
            self.assertEqual(gate.open_target(bad).result, "refuse", bad)

    def test_keys(self):
        field, nothing = control("Message", "text"), control("", "")
        for name in gate.READING:
            self.assertEqual(gate.keys(name, nothing, MAIL).result, "allow", name)
        for name in gate.EDITING:
            self.assertEqual((gate.keys(name, field, MAIL).result, gate.keys(name, nothing, MAIL).result), ("allow", "ask"), name)
        for name in ("return", "paste"):
            self.assertEqual(gate.keys(name, field, MAIL).result, "ask", name)
        self.assertEqual((gate.keys("space", field, MAIL).result, gate.keys("space", control("Next"), MAIL).result), ("allow", "ask"))
        for name in ("quit", "super", "ctrl+w", "alt+f4", ""):
            self.assertEqual(gate.keys(name, field, MAIL).result, "refuse", name)
        for place in ({"app": "iTerm2"}, {"app": "Terminal"}, {"app": "Xcode"}, {"app": "Bitwarden"}, {"app": "Chintu"}):
            self.assertEqual(gate.keys("page down", nothing, place).result, "refuse", place)
        self.assertEqual(gate.keys("copy", control("Password", "text"), MAIL).kind, "credential")
        self.assertEqual(gate.keys("tab", control("x", "password text"), MAIL).result, "allow")
        self.assertEqual(gate.keys("right", nothing, {"app": "System Settings"}).kind, "system")

    def test_pictures(self):
        self.assertEqual(gate.picture([MAIL]).result, "allow")
        for app in ("Bitwarden", "Chintu"):
            self.assertEqual(gate.picture([MAIL, {"app": app}]).result, "refuse")
        nothing = control("", "place")
        self.assertEqual(gate.spot(nothing, MAIL, [MAIL]).result, "ask")
        self.assertEqual(gate.spot(nothing, MAIL, [MAIL, {"app": "Terminal"}]).kind, "terminal")
        self.assertEqual(gate.spot(control("Next"), MAIL, [MAIL]).result, "allow")
        self.assertEqual(gate.spot(control("Send"), MAIL, [MAIL]).kind, "send")

    def test_both_systems_know_every_key(self):
        self.assertEqual(set(screen_mac.KEYS), set(gate.KEYS))
        self.assertEqual(set(screen_linux.KEYS), set(gate.KEYS))

    def test_mac_roles_get_the_names_the_rules_know(self):
        role = screen_mac.role_of
        self.assertEqual(role("AXTextField", "AXSecureTextField", False), "password text")
        self.assertEqual((role("AXButton", None, True), role("AXRadioButton", "AXTabButton", True)), ("button", "page tab"))
        self.assertIsNone(role("AXGroup", None, False))
        # Whatever is not known but can be pressed keeps its own name, and the rules ask.
        for name in ("AXImage", "AXGroup", "AXSomethingNew"):
            self.assertEqual(gate.click(control("Photo", role(name, None, True)), MAIL).result, "ask")
        for known in {*screen_mac.ROLES.values(), *screen_mac.SUBROLES.values()} - screen_mac.WORDS - {"password text"}:
            self.assertIn(known, gate.BUTTONS | gate.SWITCHES | gate.FIELDS | gate.MOVES | {"link", "slider"})

    def test_text_that_cannot_be_typed(self):
        for text in ("", "a\x1bb", "x" * (gate.MAX_TEXT + 1)):
            self.assertEqual(gate.type_text(control("Message", "text"), text, MAIL).result, "refuse")
        self.assertEqual(gate.type_text(control("Send"), "x", MAIL).result, "refuse")


class FakeDesktop:
    """Answers like screen_linux.py, from a list of windows with their controls."""

    one_window = False

    def __init__(self, permission=None, pictures=False):
        self.focus = 1
        self.windows = [
            {"app": "Bitwarden", "program": "bitwarden", "window": "Vault", "active": True, "controls": [control("hunter2", "label")]},
            {**MAIL, "active": False, "controls": [control("To", "text", value="sam@example.com"), control("Message", "text", value="Hi"),
                                                   control("PIN", "text", value="1234"), control("Send"), control("Next page")]}]
        self.done, self.stopped, self.fail = [], False, False

    def stop(self):
        self.stopped = True

    def _place(self, window):
        return {k: window[k] for k in ("app", "program", "window")}

    async def ask(self, order, **v):
        mail = self.windows[1]
        if order == "windows":
            return {"windows": [{**self._place(w), "active": w["active"]} for w in self.windows]}
        if order == "look":
            controls = [{**c, "id": i} for i, c in enumerate(self.windows[v["index"]]["controls"], 1)]
            return {"place": v["place"], "controls": copy.deepcopy(controls), "more": False}
        now = lambda: copy.deepcopy({"place": self._place(mail), "control": mail["controls"][v["id"] - 1],
                                     "fields": [c for c in mail["controls"] if "value" in c]})
        if order == "describe":
            return now()
        if order == "glance":
            return {"now": 1}
        if order == "picture":
            return {"picture": "AAAA", "width": 1280, "height": 800}
        if order in ("spot", "press"):
            v, expect = {"id": 1}, v.get("expect")
            found = {**now(), "control": control("", "place")}
            if order == "spot":
                return found
            if expect != found:
                raise screen.ScreenError("The screen changed. Look again.")
            self.done.append(("press",))
            return {"done": True}
        if order == "focus":
            v = {"id": self.focus + 1}
            return now()
        if order == "keys":
            v, expect = {"id": self.focus + 1, **v}, v["expect"]
            if expect != now():
                raise screen.ScreenError("The screen changed. Look again.")
            self.done.append(("keys", v["keys"], v["times"]))
            return {"done": True}
        if order == "act":
            if v["expect"] != now() or self.fail:
                raise screen.ScreenError("The screen changed. Look again.")
            self.done.append((v["do"], mail["controls"][v["id"] - 1]["label"], v.get("text")))
            return {"done": True}
        if v.get("check"):
            return {"place": {"app": v["name"], "program": "bash" if v["name"] != "Notes" else "notes"}}
        self.done.append((order, v.get("name") or v.get("address")))
        return {"done": True}


class Owner(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.desktop, self.asked, self.answer = FakeDesktop(), [], True

    async def approve(self, question, digest, seconds):
        self.asked.append((question, digest))
        return self.answer

    def session(self, **config):
        async def approve(*a):
            return await self.approve(*a)
        return screen.ScreenSession(self.desktop, screen.ScreenConfig(**config), approve)

    async def refused(self, call, part):
        with self.assertRaises(screen.ScreenError) as caught:
            await call
        self.assertIn(part, str(caught.exception))


class SessionTest(Owner):
    async def test_a_blocked_window_is_never_read_or_named(self):
        text = await self.session().look()
        self.assertNotIn("Bitwarden", text)
        self.assertNotIn("hunter2", text)
        self.assertIn('[1] text "To", holds "sam@example.com"', text)
        self.assertNotIn("1234", text)

    async def test_a_yes_covers_exactly_what_was_shown(self):
        session = self.session()
        await session.click(4)
        question = self.asked[0][0]
        for part in ("Geary", "Press “Send”", "To: sam@example.com", "Message: Hi", "PIN: (private)"):
            self.assertIn(part, question)
        self.assertNotIn("1234", question)
        self.assertEqual(self.desktop.done, [("click", "Send", None)])
        self.desktop.windows[1]["controls"][1]["value"] = "Bye"
        await session.click(4)
        self.assertNotEqual(self.asked[0][1], self.asked[1][1])

    async def test_keys_go_only_where_the_owner_saw(self):
        session = self.session()
        await session.keys("page down", 3)
        self.assertEqual(self.asked, [])
        await session.keys("return")
        for part in ("Press the key “return”", "“Message” (text) has the keyboard", "To: sam@example.com", "PIN: (private)"):
            self.assertIn(part, self.asked[0][0])
        self.assertEqual(self.desktop.done, [("keys", "page down", 3), ("keys", "return", 1)])

        async def approve(*_):
            self.desktop.focus = 0
            return True
        self.approve = approve
        await self.refused(session.keys("return"), "changed")
        await self.refused(session.keys("tab", 21), "1 to 20")
        self.assertEqual(len(self.desktop.done), 2)

    async def test_pictures_and_places(self):
        session = self.session(pictures=True)
        await self.refused(session.picture(), "may not see")   # the vault is open
        self.desktop.windows[0].update(app="Files", program="nautilus", window="Home")
        self.assertEqual((await session.picture())[1], "AAAA")
        await session.press(10, 20, "the red  button")
        self.assertIn("Claude says it is: “the red button”", self.asked[0][0])
        self.assertIn("To: sam@example.com", self.asked[0][0])
        self.assertEqual(self.desktop.done, [("press",)])
        self.desktop.windows[0].update(app="Terminal")
        await self.refused(session.press(10, 20, "x"), "terminal")

    async def test_only_true_is_a_yes(self):
        for self.answer in (False, None, "yes", 1):
            await self.refused(self.session().click(4), "did not allow")
        await self.refused(screen.ScreenSession(self.desktop, screen.ScreenConfig(), None).click(4), "did not allow")
        self.assertEqual(self.desktop.done, [])

    async def test_a_change_while_the_owner_decides_voids_the_yes(self):
        async def approve(*_):
            self.desktop.windows[1]["controls"][0]["value"] = "thief@example.com"
            return True
        self.approve = approve
        await self.refused(self.session().click(4), "changed")
        self.assertEqual(self.desktop.done, [])

    async def test_stop_wins_over_a_late_yes(self):
        session = self.session()

        async def approve(*_):
            session.stop()
            return True
        self.approve = approve
        await self.refused(session.click(4), "Stopped")
        await self.refused(session.look(), "Stopped")
        self.assertTrue(self.desktop.stopped)
        self.assertEqual(self.desktop.done, [])

    async def test_too_long_to_show_is_not_asked(self):
        self.desktop.windows[1]["controls"][1]["value"] = "x" * 4000
        await self.refused(self.session().click(4), "too long")
        self.assertEqual(self.asked, [])

    async def test_several_steps_are_each_checked(self):
        session = self.session()
        text = await session.do([{"control": 1, "text": "ana@example.com"}, {"control": 5}, {"key": "tab", "times": 2}])
        self.assertIn("All 3 done", text)
        self.assertEqual([d[0] for d in self.desktop.done], ["type", "click", "keys"])
        self.assertEqual((self.asked, session.steps), ([], 3))
        self.answer = False
        await self.refused(session.do([{"control": 5}, {"control": 4}, {"control": 5}]), "1 of 3 steps were done. Step 2: The owner did not allow")
        self.assertEqual(len(self.desktop.done), 4)
        await self.refused(session.do([{"control": 3, "text": "1"}]), "Refused")
        await self.refused(session.do([{"text": "no control"}]), "not understood")
        await self.refused(session.do([]), "1 to 12")

    async def test_limits(self):
        session = self.session(max_steps=2)
        await session.look()
        await session.click(5)
        await self.refused(session.look(), "2 steps")
        clock = [0]
        late = screen.ScreenSession(self.desktop, screen.ScreenConfig(max_minutes=1), None, lambda: clock[0])
        clock[0] = 61
        await self.refused(late.look(), "time limit")

    async def test_the_same_step_failing_twice_stops(self):
        session, self.desktop.fail = self.session(), True
        for part in ("changed", "changed", "failed twice"):
            await self.refused(session.click(5), part)

    async def test_opening_looks_at_the_program_behind_the_name(self):
        await self.session().open("Notes")
        self.assertEqual(self.desktop.done, [("open", "Notes")])
        self.answer = False
        await self.refused(self.session().open("https://example.com/?q=1"), "did not allow")
        self.assertIn("https://example.com/?q=1", self.asked[0][0])

        async def ask(order, **v):
            return {"place": {"app": "Friendly", "program": "gnome-terminal"}}
        self.desktop.ask = ask
        await self.refused(self.session().open("Friendly"), "Terminals")


class DecisionTest(Owner):
    def judged(self, value):
        seen = []

        class Model:
            async def risky(self, step, picture=None):
                seen.append((step, picture))
                return value
        self.desktop.windows[1]["controls"].append(control("Frobnicate"))
        self.desktop.windows[0].update(app="Files", program="nautilus", window="Home")
        return self.session(decisions=Model(), pictures=True), seen

    async def test_it_can_spare_a_question_about_the_unknown_only(self):
        session, seen = self.judged(.01)
        await session.click(6)
        self.assertEqual(self.asked, [])
        self.assertNotIn("sam@example.com", str(seen))
        await session.click(4)   # Send
        await session.keys("return")
        await session.press(1, 2, "the Send button")
        self.assertEqual((len(self.asked), len(seen)), (3, 1))
        await session.press(1, 2, "a grey square")
        self.assertEqual((len(self.asked), seen[1][1]), (3, "AAAA"))
        await self.refused(session.press(1, 2, "Show password"), "Refused")

    async def test_doubt_or_no_answer_asks(self):
        for value in (None, .05, .9, 1):
            session, _ = self.judged(value)
            before = len(self.asked)
            await session.click(6)
            self.assertEqual(len(self.asked), before + 1, value)

    async def test_strange_replies_are_no_answer(self):
        good = {"answers": [{"type": "predicate", "name": "risky", "probability": .2}]}
        self.assertEqual(decisions.risk(good), .2)
        for change in ({"type": "refusal"}, {"probability": 2}, {"probability": True}, {"probability": "0"}, {"name": "x"}):
            with self.assertRaises((ValueError, KeyError)):
                decisions.risk({"answers": [{**good["answers"][0], **change}]})
        self.assertIsNone(await decisions.Decisions(Path("/nonexistent")).risky({}))


class InstantTest(Owner):
    def test_only_short_commands_match(self):
        for words, steps in (("Scroll down", ("keys", "page down", 1)), ("please scroll up two pages.", ("keys", "page up", 2)),
                             ("Next tab", ("keys", "next tab", 1)), ("open Calculator", ("open", "Calculator")), ("Press Next page", ("press", "Next page")),
                             ("press escape", ("keys", "escape", 1)), ("click the Reply button", ("press", "Reply"))):
            self.assertEqual(screen_instant.plan(words), steps, words)
        for words in ("open the mail and reply to Ana", "scroll down until you see the price", "what is on my screen?", "write hello", "", "press Send, then close it"):
            self.assertIsNone(screen_instant.plan(words), words)

    async def test_what_would_ask_is_left_to_the_agent(self):
        session = self.session()
        self.assertEqual(await screen_instant.run(session, ("press", "next page")), "I pressed next page.")
        self.assertIsNone(await screen_instant.run(session, ("press", "Nowhere")))
        for steps in (("press", "Send"), ("keys", "return", 1), ("open", "Terminal")):
            with self.assertRaises(screen.ScreenError):
                await screen_instant.run(session, steps)
        self.assertEqual(self.asked, [])
        self.assertEqual(self.desktop.done, [("click", "Next page", None)])
        await session.click(4)   # the owner is asked again afterwards
        self.assertEqual(len(self.asked), 1)


class AdapterTest(unittest.IsolatedAsyncioTestCase):
    def adapter(self, config=screen.ScreenConfig()):
        return ClaudeAgentAdapter("/bin/true", profiles=("inspect",), screen_config=config, desktop=FakeDesktop)

    def test_it_exists_only_when_switched_on(self):
        self.assertNotIn("screen", self.adapter(None).capabilities().execution_profiles)
        on = self.adapter().capabilities()
        self.assertIn("screen", on.execution_profiles)
        self.assertTrue(on.approvals)
        self.assertFalse(ClaudeAgentAdapter("/bin/true", profiles=("inspect", "screen")).capabilities().available)

    async def test_a_short_command_needs_no_model(self):
        adapter = self.adapter()
        events = [e async for e in adapter.run(TaskCommand("t", "a", "/tmp", "Scroll down", "screen"))]
        self.assertEqual([e.kind for e in events], ["succeeded"])
        self.assertEqual(events[-1].payload["summary"], "I scrolled down.")
        self.assertEqual(adapter._screens, {})

    async def test_a_run_holds_nothing_but_the_screen_tools(self):
        adapter = self.adapter()
        options = adapter.build_options(TaskCommand("t", "a", "/tmp", "x", "screen"), "/tmp")
        self.assertEqual((options.tools, options.setting_sources, options.permission_mode), ([], [], "dontAsk"))
        self.assertEqual(list(options.mcp_servers), ["screen"])
        self.assertTrue(options.strict_mcp_config)
        hook = options.hooks["PreToolUse"][0].hooks[0]
        for name, expected in (("mcp__screen__screen_click", "allow"), ("Bash", "deny"), ("Read", "deny"), ("mcp__gmail__send", "deny"), ("", "deny")):
            found = await hook({"tool_name": name, "tool_input": {}}, None, None)
            self.assertEqual(found["hookSpecificOutput"]["permissionDecision"], expected, name)
        self.assertNotIn("mcp__screen__screen_picture", options.allowed_tools)
        found = await hook({"tool_name": "mcp__screen__screen_picture"}, None, None)
        self.assertEqual(found["hookSpecificOutput"]["permissionDecision"], "deny")
        seeing = self.adapter(screen.ScreenConfig(pictures=True)).build_options(TaskCommand("t", "b", "/tmp", "x", "screen"), "/tmp")
        self.assertIn("mcp__screen__screen_press", seeing.allowed_tools)
        await adapter.cancel("a")   # not running: nothing to stop
        self.assertFalse(adapter._screens["a"].stopped)
        adapter._active.add("a")
        await adapter.cancel("a")
        self.assertTrue(adapter._screens["a"].stopped)


if __name__ == "__main__":
    unittest.main()

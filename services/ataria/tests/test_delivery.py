import io
import json
import os
import smtplib
import time
import types
import unittest
import urllib.error

from chintu_ataria import board, delivery, profile as profiles, scheduler, vault as okf
from test_engine import EngineCase


class DeliveryTests(EngineCase):
    def setUp(self):
        super().setUp()
        self.token = self.base / "token"
        self.token.write_text("t" * 32)
        os.chmod(self.token, 0o600)
        sam, alex = self.profile["delivery"]["recipients"]
        sam.update(address="+15550001111", areas=["work", "personal", "finance"])
        alex.update(address="alex@example.com", channel="email")
        self.profile["secrets"] = {"w": {"store": "file", "ref": str(self.token)}, "m": {"store": "file", "ref": str(self.token)}}
        self.profile["delivery"].update(enabled=True, whatsapp={"secret": "w"},
                                        email={"host": "smtp.example.com", "username": "sam@example.com", "secret": "m"})
        profiles.validate(self.profile)
        self.v = okf.Vault(self.profile, self.base / "ataria.json")
        self.sent, self.fail = [], None
        self.today = self.v.now()

    def post(self):
        def channel(name):
            def send(settings, secret, address, *rest):
                if self.fail:
                    raise self.fail
                self.sent.append((name, address, rest[-1]))
            return send
        return delivery.Delivery(self.profile, self.v, lambda text: None, email=channel("email"), whatsapp=channel("whatsapp"))

    def merge_now(self, slot="morning", tt="School fees"):
        folder = okf.day_dir(self.v.path("personal"), self.today) / "items"
        okf.write(folder / "fees.md", {"type": "Item", "id": "fees", "title": tt, "tt": tt, "p": "P1", "state": "open", "tags": ["kids"],
                                       "pillar": "personal", "updated_at": self.v.iso(self.today)}, tt)
        board.Merge(self.profile, self.v).run(self.today, slot)

    def test_each_person_gets_each_digest_once(self):
        self.merge_now()
        self.assertEqual(set(self.post().send().values()), {"sent"})
        self.assertEqual(sorted(s[:2] for s in self.sent), [("email", "alex@example.com"), ("whatsapp", "+15550001111")])
        self.assertEqual(self.post().send(again=True), {})
        self.profile["delivery"]["enabled"] = False
        self.merge_now("midday")
        self.assertEqual(self.post().send(), {})
        self.assertEqual(len(self.sent), 2)

    def test_retry_only_when_certainly_not_sent(self):
        self.merge_now()
        self.fail = delivery.NotSent("down")
        self.assertEqual(set(self.post().send().values()), {"retry"})
        self.assertEqual(self.post().send(), {})           # not yet due
        self.fail = TimeoutError()
        self.assertEqual(set(self.post().send(again=True).values()), {"unsure"})
        self.fail = None
        self.assertEqual(self.post().send(again=True), {})
        self.assertEqual(self.sent, [])
        self.assertIn("unsure", "\n".join(self.post().status()))

    def test_deny_list_holds_messages_to_others(self):
        deny = self.base / "deny.txt"
        deny.write_text("school fees\n")
        self.profile["privacy"] = {"deny_patterns_file": str(deny)}
        self.merge_now()
        self.post().send()
        self.assertEqual([s[0] for s in self.sent], ["whatsapp"])
        deny.unlink()
        self.assertEqual(list(self.post().send(again=True).values()), ["failed"])

    def test_owner_digest_keeps_to_its_areas(self):
        self.profile["delivery"]["recipients"][0]["areas"] = ["work"]
        self.merge_now()
        self.post().send()
        text = next(s[2] for s in self.sent if s[0] == "whatsapp")
        self.assertNotIn("School fees", text)
        self.assertIn("School fees", (okf.day_dir(self.v.path("outbox"), self.today) / "morning-me.md").read_text())

    def test_old_messages_are_not_sent(self):
        self.merge_now()
        self.profile["delivery"]["max_age_hours"] = 0.1
        path = next(okf.day_dir(self.v.path("outbox"), self.today).glob("*.md"))
        post = self.post()
        real = self.v.now
        self.v.now = lambda: self.today + __import__("datetime").timedelta(minutes=10)
        self.addCleanup(setattr, self.v, "now", real)
        self.assertTrue(path.exists())
        self.assertEqual(post.waiting(), [])

    def test_evening_slot_only_when_somebody_wants_it(self):
        self.assertEqual(scheduler.slots_of(self.profile), ("morning", "midday"))
        self.profile["delivery"]["recipients"][1]["digests"] = ["evening"]
        self.assertEqual(scheduler.slots_of(self.profile)[-1], "evening")

    def test_secrets(self):
        os.chmod(self.token, 0o644)
        with self.assertRaisesRegex(delivery.Refused, "readable by others"):
            delivery.read_secret({"store": "file", "ref": str(self.token)})
        run = lambda command, **_: types.SimpleNamespace(returncode=0, stdout="pw\n", command=command)
        self.assertEqual(delivery.read_secret({"store": "keychain", "ref": "x"}, run), "pw")

    def test_whatsapp_answers(self):
        calls = []

        def opener(code=None, reason=None):
            def call(request, timeout):
                calls.append(request)
                if reason:
                    raise urllib.error.URLError(reason)
                if code:
                    raise urllib.error.HTTPError(request.full_url, code, "x", {}, io.BytesIO())
                return io.BytesIO(b"{}")
            return call
        go = lambda **k: delivery.send_whatsapp({}, "tok", "+1555", "key", "hi", opener(**k))
        go()
        self.assertEqual(json.loads(calls[0].data), {"to": "+1555", "text": "hi", "id": "key"})
        self.assertEqual(calls[0].get_header("Authorization"), "Bearer tok")
        for error, k in ((delivery.NotSent, {"code": 503}), (delivery.Refused, {"code": 403}),
                         (urllib.error.HTTPError, {"code": 502}), (delivery.NotSent, {"reason": ConnectionRefusedError()}),
                         (urllib.error.URLError, {"reason": TimeoutError()})):
            with self.assertRaises(error):
                go(**k)
        with self.assertRaises(delivery.Refused):
            delivery.send_whatsapp({"url": "http://example.com/send"}, "t", "+1555", "k", "hi", opener())

    def test_email_is_encrypted_before_the_password(self):
        steps = []

        class Server:
            def __init__(self, *_): pass
            def starttls(self, context): steps.append("tls")
            def login(self, user, password): steps.append("login")
            def send_message(self, message): steps.append(message)
            def close(self): pass
        settings = {"host": "smtp.example.com", "username": "sam@example.com"}
        delivery.send_email(settings, "pw", "alex@example.com", "Line\nbreak", "Grüße", Server)
        self.assertEqual(steps[:2], ["tls", "login"])
        self.assertEqual((steps[2]["Subject"], steps[2]["To"]), ("Line break", "alex@example.com"))

        class NoTls(Server):
            def starttls(self, context): raise smtplib.SMTPNotSupportedError()
        steps.clear()
        with self.assertRaises(delivery.Refused):
            delivery.send_email(settings, "pw", "alex@example.com", "s", "t", NoTls)
        self.assertEqual(steps, [])


if __name__ == "__main__":
    unittest.main()

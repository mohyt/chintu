"""Send the outbox: one message per recipient and digest, by WhatsApp or email.

The merge writes messages to `outbox/YYYY/MM/DD/<digest>-<to>.md`; this module sends today's to the
people in `delivery.recipients` and to nobody else. It is off until `delivery.enabled` is true, so a
computer where another setup still sends them never sends them twice.

Each message is recorded in `engine.sqlite3` before it is sent. When it is certain that nothing left
the computer (no connection, WhatsApp signed out), it is tried again later. When that is unclear (the
connection broke after the text was handed over), it is marked `unsure` and never repeated: a missing
digest is on the board anyway, a doubled one is noise.

- Email goes to the owner's own mail server, always encrypted and with the certificate checked.
- WhatsApp goes to a small bridge on this computer (whatsmcp's `POST /send`), never to another host.
- Messages to anyone but the owner are checked against the owner's deny list first, and held if it
  matches or cannot be read.
"""

import hashlib
import json
import re
import smtplib
import sqlite3
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import timedelta
from email.message import EmailMessage
from pathlib import Path

from . import leaks, vault as okf

CHANNELS = ("whatsapp", "email")
BRIDGE = "http://127.0.0.1:8790/send"
TRIES, WAIT_MINUTES, MAX_AGE_HOURS = 5, 5, 6
OWNER_AREAS = {"work", "personal", "finance"}


class NotSent(Exception):
    """Certainly nothing was sent; trying again can help."""


class Refused(Exception):
    """Certainly nothing was sent, and the settings must change first."""


# --- who gets what (the merge uses these too) ---
def is_owner(recipient, owner):
    return recipient.get("name", "").strip().lower() == owner.strip().lower()


def owner_areas(recipient):
    """The areas in an owner's digest; None means everything."""
    areas = set(recipient.get("areas") or OWNER_AREAS) - {"family"}
    return None if not areas or areas >= OWNER_AREAS else areas


def message_to(recipient, owner):
    """The `to` of the messages this recipient gets: `me`, `me-work`, or their name."""
    if is_owner(recipient, owner):
        areas = owner_areas(recipient)
        return "me" + ("-" + "-".join(sorted(areas)) if areas else "")
    return re.sub(r"[^\w-]+", "-", recipient["name"].strip().lower()).strip("-") or "someone"


def wants(recipient, slot):
    digests = recipient.get("digests")
    return not digests or ("month" if slot.startswith("monthly") else slot) in digests


# --- secrets ---
def read_secret(reference, run=subprocess.run):
    store, ref = reference["store"], reference["ref"]
    if store == "file":
        path = Path(ref).expanduser()
        try:
            if path.stat().st_mode & 0o077:
                raise Refused("the password file is readable by others; make it mode 600")
            return path.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise Refused(f"the password file cannot be read ({type(error).__name__})") from None
    command = (["/usr/bin/security", "find-generic-password", "-s", ref, "-w"] if store == "keychain"
               else ["secret-tool", "lookup", "service", ref])
    try:
        done = run(command, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as error:
        raise NotSent(f"the credential store did not answer ({type(error).__name__})") from None
    if done.returncode or not done.stdout.strip():
        raise Refused("the password is not in the credential store under that name")
    return done.stdout.strip()


# --- channels: return normally when sent, NotSent or Refused when certainly not, anything else when unsure ---
def send_email(settings, password, address, subject, text, smtp=None):
    host, secure = settings["host"], settings.get("security", "starttls")
    port = settings.get("port") or (465 if secure == "ssl" else 587)
    message = EmailMessage()
    message["Subject"] = " ".join(subject.split())
    message["From"] = settings.get("from") or settings["username"]
    message["To"] = address
    message.set_content(text + "\n")
    context = ssl.create_default_context()
    try:
        if smtp:
            client = smtp(host, port)
        elif secure == "ssl":
            client = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
        else:
            client = smtplib.SMTP(host, port, timeout=30)
    except (OSError, smtplib.SMTPException) as error:
        raise NotSent(f"the mail server did not answer ({type(error).__name__})") from None
    try:
        try:
            if secure != "ssl":
                client.starttls(context=context)       # raises when the server has no encryption
            client.login(settings["username"], password)
        except smtplib.SMTPAuthenticationError:
            raise Refused("the mail server refused the user name or password") from None
        except smtplib.SMTPNotSupportedError:
            raise Refused("the mail server does not offer encryption or sign-in") from None
        except (OSError, smtplib.SMTPException) as error:
            raise NotSent(f"could not sign in to the mail server ({type(error).__name__})") from None
        try:
            client.send_message(message)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused):
            raise Refused("the mail server refused the sender or the recipient") from None
        except smtplib.SMTPDataError as error:
            raise (NotSent if 400 <= error.smtp_code < 500 else Refused)(f"the mail server refused the message ({error.smtp_code})") from None
    finally:
        client.close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def send_whatsapp(settings, token, address, key, text, opener=None):
    url = settings.get("url") or BRIDGE
    if urllib.parse.urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise Refused("the WhatsApp bridge must be on this computer")
    request = urllib.request.Request(url, method="POST", data=json.dumps({"to": address, "text": text, "id": key}).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open
    try:
        with opener(request, timeout=30):
            return
    except urllib.error.HTTPError as error:
        if error.code == 503:
            raise NotSent("WhatsApp is not connected; check the bridge") from None
        if error.code in (400, 401, 403, 404, 405, 415):
            raise Refused({401: "the bridge refused the token", 403: "the number is not on the bridge's list",
                           404: "the bridge cannot send; start it with --send-token-file"}.get(error.code, "the bridge refused the message")) from None
        raise
    except urllib.error.URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            raise NotSent("the WhatsApp bridge is not running") from None
        raise


class Delivery:
    def __init__(self, profile, v, say=print, email=send_email, whatsapp=send_whatsapp, secret=read_secret):
        self.profile, self.v, self.say = profile, v, say
        self.email, self.whatsapp, self.secret = email, whatsapp, secret
        self.settings = profile.get("delivery") or {}
        self.owner = (profile.get("owner") or {}).get("name") or ""

    def recipients(self):
        return [r for r in self.settings.get("recipients") or [] if r.get("channel") in CHANNELS]

    def _open(self):
        self.v.data.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.v.data / "engine.sqlite3", timeout=10)
        db.execute("CREATE TABLE IF NOT EXISTS deliveries(key TEXT PRIMARY KEY, day TEXT NOT NULL, message TEXT NOT NULL, "
                   "name TEXT NOT NULL, channel TEXT NOT NULL, status TEXT NOT NULL, tries INTEGER NOT NULL, at REAL NOT NULL, "
                   "note TEXT NOT NULL)")
        return db

    def waiting(self):
        """[(key, message id, recipient, text, subject)] for today's messages that are still fresh."""
        now = self.v.now()
        oldest = now - timedelta(hours=self.settings.get("max_age_hours", MAX_AGE_HOURS))
        out = []
        for path in sorted(okf.day_dir(self.v.data / "outbox", now).glob("*.md")):
            try:
                front, text = okf.read(path)
                made = self.v.parse_dt(front["generated"]["at"])
                to, slot = front["to"], front["slot"]
            except (ValueError, KeyError, TypeError, OSError):
                continue
            if not made or made < oldest or not text.strip():
                continue
            for r in self.recipients():
                if message_to(r, self.owner) == to and wants(r, slot):
                    day = f"{now:%Y-%m-%d}"
                    who = hashlib.sha256(f"{r['name']}|{r['channel']}|{r.get('address')}".encode()).hexdigest()[:12]
                    title = "month in review" if slot.startswith("monthly") else slot
                    out.append((f"{day}.{path.stem}.{who}"[-120:], path.stem, r, text.strip(), f"Ataria {title}, {now.day} {now:%B}"))
        return out

    def _transmit(self, r, key, subject, text):
        address = r.get("address")
        if not address:
            raise Refused(f"{r['name']} has no number or email address")
        if not is_owner(r, self.owner):
            try:
                deny = leaks.deny_list((self.profile.get("privacy") or {}).get("deny_patterns_file"))
            except OSError:
                raise Refused("held: the deny list cannot be read") from None
            if any(leak.kind == "deny-list entry" for leak in leaks.scan_text(text, deny=deny)):
                raise Refused("held: the text has a name on your deny list")
        settings = self.settings.get(r["channel"]) or {}
        reference = (self.profile.get("secrets") or {}).get(settings.get("secret") or "")
        if reference is None or (r["channel"] == "email" and not (settings.get("host") and settings.get("username"))):
            raise Refused(f"{r['channel']} is not set up (chintu-desktop ataria init)")
        secret = self.secret(reference)
        if r["channel"] == "email":
            self.email(settings, secret, address, subject, text)
        else:
            self.whatsapp(settings, secret, address, key, text)

    def send(self, again=False):
        """Send what is waiting. `again` also retries what was refused, after a settings change. Returns {key: status}."""
        if not self.settings.get("enabled"):
            return {}
        results = {}
        with closing(self._open()) as db:
            with db:    # a send cut short by a stop: nobody knows whether it went out
                db.execute("UPDATE deliveries SET status='unsure', note='interrupted while sending' WHERE status='sending' AND at < ?",
                           (time.time() - 300,))
            for key, message, r, text, subject in self.waiting():
                row = db.execute("SELECT status, tries, at FROM deliveries WHERE key=?", (key,)).fetchone()
                status, tries, at = row or ("new", 0, 0)
                due = status == "new" or (status == "retry" and (again or time.time() - at >= WAIT_MINUTES * 60 * tries)) or (status == "failed" and again)
                if not due:
                    continue
                with db:    # claim it, so that two processes never send the same message
                    if row is None:
                        claimed = db.execute("INSERT OR IGNORE INTO deliveries VALUES (?,?,?,?,?,'sending',1,?,'')",
                                             (key, key[:10], message, r["name"], r["channel"], time.time())).rowcount
                    else:
                        claimed = db.execute("UPDATE deliveries SET status='sending', tries=tries+1, at=? WHERE key=? AND status=? AND tries=?",
                                             (time.time(), key, status, tries)).rowcount
                if not claimed:
                    continue
                try:
                    self._transmit(r, key, subject, text)
                    status, note = "sent", ""
                except NotSent as error:
                    status, note = ("retry" if tries + 1 < TRIES else "failed"), str(error)
                except Refused as error:
                    status, note = "failed", str(error)
                except Exception as error:
                    status, note = "unsure", f"no confirmation ({type(error).__name__}); not sent again"
                with db:
                    db.execute("UPDATE deliveries SET status=?, at=?, note=? WHERE key=?", (status, time.time(), note, key))
                results[key] = status
                self.say(f"delivery: {message} to {r['name']} by {r['channel']}: {status}" + (f" ({note})" if note else ""))
        return results

    def test(self, name):
        """One short message to a recipient, whatever `enabled` says. Raises when it was not sent."""
        chosen = [r for r in self.recipients() if r["name"].lower() == name.lower()]
        if not chosen:
            raise ValueError(f"nobody called {name} gets messages by WhatsApp or email")
        for r in chosen:
            try:
                self._transmit(r, f"test.{int(time.time())}", "Ataria test", "This is a test message from Ataria. Digests will arrive here.")
            except (NotSent, Refused) as error:
                raise RuntimeError(f"not sent to {r['name']} by {r['channel']}: {error}") from None
            self.say(f"delivery: test sent to {r['name']} by {r['channel']}")

    def status(self):
        lines = ["delivery: " + ("on" if self.settings.get("enabled") else "off (set delivery.enabled, or run: chintu-desktop ataria init)")]
        with closing(self._open()) as db:
            for row in db.execute("SELECT day, message, name, channel, status, note FROM deliveries ORDER BY at DESC LIMIT 8"):
                lines.append(f"{row[0]} {row[1]} to {row[2]} by {row[3]}: {row[4]}" + (f" ({row[5]})" if row[5] else ""))
        return lines

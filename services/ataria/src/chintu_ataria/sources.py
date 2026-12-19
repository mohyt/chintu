"""What the engine itself prepares for the jobs, without any agent: news feeds, the GitHub snapshot,
and where the owner's dictated notes and statements are.

Feed text is written by strangers. Only plain text and http(s) links are kept, files with a DOCTYPE or
entity declarations are refused, and each download is bounded.
"""

import html
import json
import re
import shutil
import sqlite3
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
from email.utils import parsedate_to_datetime
from importlib import resources
from pathlib import Path
from urllib.parse import urlparse
from xml.etree import ElementTree

import yaml

from . import vault as okf

MAX_FEED_BYTES = 8 * 1024 * 1024
FEED_AGE_HOURS = 36
PER_FEED = 12
_TAGS = re.compile(r"<[^>]*>")


def _source(profile, area, name):
    return ((profile.get(area) or {}).get("sources") or {}).get(name) or {}


def _plain(value, limit):
    return " ".join(_TAGS.sub(" ", html.unescape(_TAGS.sub(" ", value or ""))).split())[:limit]


def _link(value):
    value = (value or "").strip()
    return value if urlparse(value).scheme in ("http", "https") and not re.search(r"\s", value) else ""


def parse_feed(data, v):
    """RSS or Atom bytes to [{title, link, at, summary}]."""
    if re.search(rb"<!(DOCTYPE|ENTITY)", data[:65536], re.I) or b"<!ENTITY" in data:
        raise ValueError("feed declares a DOCTYPE or entities")
    out = []
    for node in ElementTree.fromstring(data).iter():
        if node.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        found = {}
        for child in node:
            name, text = child.tag.rsplit("}", 1)[-1], "".join(child.itertext())
            if name == "link":
                if child.get("rel", "alternate") == "alternate":
                    found.setdefault("link", _link(child.get("href") or text))
            elif name in ("pubDate", "published", "updated", "date"):
                if "at" not in found or name in ("pubDate", "published"):
                    try:
                        at = parsedate_to_datetime(text) if name == "pubDate" else v.parse_dt(text.strip())
                    except (ValueError, TypeError):
                        at = None
                    found["at"] = at.replace(tzinfo=at.tzinfo or timezone.utc) if at else None
            elif name == "title":
                found["title"] = _plain(text, 200)
            elif name in ("description", "summary"):
                found["summary"] = _plain(text, 400)
        if found.get("title") and found.get("link"):
            out.append(found)
    return out


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; feed reader)"})
    with urllib.request.urlopen(request, timeout=15) as response:
        data = response.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("feed is too large")
    return data


def feed_packs(profile):
    """{pack: [{name, url}]} for the packs and feeds in the profile; the owner's `custom_packs` win over the bundled ones."""
    settings = _source(profile, "personal", "feeds")
    if not settings.get("enabled"):
        return {}
    bundled = yaml.safe_load(resources.files("chintu_ataria").joinpath("defaults/feeds.yaml").read_text())
    own_packs = settings.get("custom_packs") or {}
    packs = {name: own_packs.get(name) or bundled.get(name) or [] for name in settings.get("packs") or []}
    packs = {name: [f for f in feeds if str(f.get("url", "")).startswith("https://") and f.get("name")] for name, feeds in packs.items()}
    own = [{"name": urlparse(u).hostname or u, "url": u} for u in settings.get("urls") or []
           if isinstance(u, str) and u.startswith("https://")]
    if own:
        packs["own"] = own
    return {name: feeds for name, feeds in packs.items() if feeds}


def fetch_feeds(profile, v, now=None, fetch=download):
    """Write today's `inbox/feeds/<day>/<pack>.md` files. Returns (folder, sources_health)."""
    now = now or v.now()
    folder = okf.day_dir(v.path("inbox/feeds"), now)
    folder.mkdir(parents=True, exist_ok=True)
    settings = _source(profile, "personal", "feeds")
    age, most = timedelta(hours=settings.get("max_age_hours", FEED_AGE_HOURS)), settings.get("per_feed", PER_FEED)
    packs = feed_packs(profile)
    feeds = [(pack, feed) for pack, listed in packs.items() for feed in listed]

    def load(entry):
        try:
            return parse_feed(fetch(entry[1]["url"]), v)
        except Exception as error:
            return error

    with ThreadPoolExecutor(max_workers=6) as pool:
        loaded = list(pool.map(load, feeds))
    lines, failed = {}, []
    for (pack, feed), stories in zip(feeds, loaded):
        if isinstance(stories, Exception):
            failed.append(f"{feed['name']} ({type(stories).__name__})")
            continue
        recent = sorted((s for s in stories if s.get("at") and now - s["at"] <= age), key=lambda s: s["at"], reverse=True)
        lines.setdefault(pack, []).append(f"## {feed['name']}\n")
        lines[pack] += [f"- **{s['title']}** ({v.iso(s['at'])})\n  {s['link']}\n  {s.get('summary', '')}" for s in recent[:most]]
    for pack, body in lines.items():
        okf.write(folder / f"{pack}.md", {"type": "Reference", "title": f"Feeds: {pack}", "fetched_at": v.iso(now)}, "\n".join(body))
    if not feeds:
        return folder, []
    status = "ok" if not failed else "failed" if len(failed) == len(feeds) else "partial"
    return folder, [{"name": "feeds", "status": status, "note": "OK" if not failed else "Unavailable " + ", ".join(failed)[:300]}]


def github_snapshot(profile, v, run=subprocess.run, which=shutil.which):
    """Open pull requests that involve the owner, through their own `gh` login. Returns (folder, health)."""
    folder = v.path("inbox/github")
    if not _source(profile, "work", "github").get("enabled"):
        return folder, []
    gh = which("gh")
    if not gh:
        return folder, [{"name": "github", "status": "skipped", "note": "gh is not installed"}]
    orgs = [part for org in (profile["work"].get("github_orgs") or []) for part in ("--owner", org)]
    parts, failed = [], False
    for title, query in (("Waiting for your review", "--review-requested=@me"), ("Your open pull requests", "--author=@me")):
        try:
            done = run([gh, "search", "prs", query, "--state=open", "--limit", "50", *orgs, "--json",
                        "repository,number,title,url,updatedAt,author,isDraft"], capture_output=True, text=True, timeout=60)
            rows = json.loads(done.stdout) if done.returncode == 0 else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            rows = None
        if rows is None:
            failed = True
            continue
        parts.append(f"## {title}\n")
        parts += [f"- {r['repository']['nameWithOwner']}#{r['number']} {_plain(r['title'], 200)}{' (draft)' if r.get('isDraft') else ''} "
                  f"by {r['author']['login']}, updated {r['updatedAt']}\n  {r['url']}" for r in rows] or ["None.\n"]
    if parts:
        okf.write(folder / "snapshot.md", {"type": "Reference", "title": "GitHub snapshot", "fetched_at": v.iso(v.now())}, "\n".join(parts))
    return folder, [{"name": "github", "status": "failed" if not parts else "partial" if failed else "ok",
                     "note": "Unavailable: is `gh auth status` fine?" if failed else "OK"}]


def notes_folder(profile, home, vault_home):
    """Where Chintu saves dictated notes: the profile's folder, else the one chosen on the phone,
    else the gateway's configured one, else the vault's notes inbox. `home` is the Chintu folder."""
    settings = _source(profile, "personal", "chintu_notes")
    if not settings.get("enabled", True):
        return None
    if settings.get("folder"):
        return Path(settings["folder"]).expanduser()
    home = Path(home)
    try:
        config = json.loads((home / "gateway.local.json").read_text())
    except (OSError, ValueError):
        config = {}
    database = home / Path(config.get("database") or "data/chintu.sqlite3").expanduser()
    if database.is_file():
        try:
            connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
            try:
                row = connection.execute("SELECT value FROM settings WHERE key='notes_folder'").fetchone()
            finally:
                connection.close()
            if row and row[0]:
                return Path(row[0]).expanduser()
        except sqlite3.Error:
            pass
    if config.get("notes_dir"):
        return home / Path(config["notes_dir"]).expanduser()
    inbox = Path(vault_home) / "00-Inbox" / "Notes"
    return inbox if inbox.is_dir() else database.parent / "notes"


def statements_folder(profile):
    finance = (profile.get("personal") or {}).get("finance") or {}
    folder = finance.get("statements_folder") if finance.get("enabled") else None
    return Path(folder).expanduser() if folder else None

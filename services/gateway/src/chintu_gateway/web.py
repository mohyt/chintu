"""The Chintu web app, served at /app/ for iPhone, iPad and any browser (docs/16-iphone-and-ipad.md).

Only the files listed here exist, and they are the same for everyone who can reach the gateway: they hold
no data and no secret. The page pairs like the phone app, and every request it then makes needs its token.
"""

from pathlib import Path

FOLDER = Path(__file__).resolve().parent / "web"
TYPES = {"index.html": "text/html", "app.css": "text/css", "app.js": "text/javascript", "core.js": "text/javascript",
         "manifest.webmanifest": "application/manifest+json", "icon-180.png": "image/png", "icon-512.png": "image/png"}
HEADERS = {
    # Checked again on every visit, so an update of the computer is an update of the app.
    "Cache-Control": "no-cache",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # Nothing from elsewhere runs, and the page can talk to this gateway only.
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; "
                               "connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}


def find(name):
    """(bytes, media type) of one of the app's files, or None."""
    name = name or "index.html"
    return ((FOLDER / name).read_bytes(), TYPES[name]) if name in TYPES else None


def pairing_link(url, secret):
    """What the device's own camera opens. The secret is after the #, which a browser never sends to a server."""
    return f"{url}/app/#pair={secret}"

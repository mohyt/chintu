import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import isolated  # noqa: F401
from chintu_gateway import Settings, create_app, pairing_page, web

HERE = Path(__file__).resolve().parent


class WebAppTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(Settings(Path(tempfile.mkdtemp()) / "db.sqlite3"), adapter=None))

    def test_every_file_is_served_with_the_strict_policy(self):
        self.assertEqual(set(web.TYPES), {path.name for path in web.FOLDER.iterdir()})
        for name in ("", *web.TYPES):
            with self.subTest(name=name):
                answer = self.client.get("/app/" + name)
                self.assertEqual(answer.status_code, 200)
                self.assertTrue(answer.headers["content-type"].startswith(web.TYPES[name or "index.html"]))
                self.assertIn("default-src 'none'; script-src 'self';", answer.headers["content-security-policy"])
                self.assertEqual(answer.headers["cache-control"], "no-cache")
        self.assertEqual(str(self.client.get("/app").url).rsplit("/app", 1)[1], "/")

    def test_nothing_else_is_reachable(self):
        for name in ("../web.py", "%2e%2e/web.py", "..%2fweb.py", "x.js", "app.js/", "/etc/passwd"):
            self.assertEqual(self.client.get("/app/" + name).status_code, 404, name)

    def test_the_page_loads_nothing_from_elsewhere_and_builds_no_html_from_text(self):
        for path in web.FOLDER.iterdir():
            if path.suffix != ".png":
                text = path.read_text()
                self.assertNotRegex(text, r"https?://|innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(", path.name)
        self.assertNotRegex((web.FOLDER / "index.html").read_text(), r"<script(?![^>]*src=)|\son\w+=")

    def test_the_pairing_page_offers_the_link_without_printing_the_secret(self):
        self.assertEqual(web.pairing_link("https://mac.tail.ts.net", "s" * 43), "https://mac.tail.ts.net/app/#pair=" + "s" * 43)
        page = pairing_page.render("https://mac.tail.ts.net", "Mac", "s" * 43, 600)
        self.assertEqual(page.count("<svg"), 2)
        self.assertNotIn("s" * 43, re.sub(r"<svg.*?</svg>", "", page, flags=re.S))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_core_logic(self):
        done = subprocess.run(["node", "--test", str(HERE / "web_core.test.mjs")], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()

"""Notes as sessions: titled, current on disk after every phrase, reopenable, listed, deletable to the Trash,
and kept in a per-computer folder that must stay inside the home folder."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

import isolated  # noqa: F401 - never the owner's own vault
from chintu_gateway import Settings, create_app


def frontmatter(path):
    text = Path(path).read_text()
    end = text.index("\n---\n", 3)
    return yaml.safe_load(text[4:end]), text[end + 5:].lstrip("\n")


class NoteSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(os.path.realpath(self.temp.name))
        self.home = base / "home"
        self.home.mkdir()
        self.folder = self.home / "Chintu" / "notes"
        self.app = create_app(Settings(base / "db.sqlite3", home=self.home, notes_dir=self.folder))
        self.client = TestClient(self.app)
        secret = self.app.state.store.create_enrollment(60)
        paired = self.client.post("/api/v1/pair", json={"enrollment_secret": secret, "client_name": "Pixel"},
                                  headers={"X-Chintu-Protocol": "1"}).json()
        self.headers = {"X-Chintu-Protocol": "1", "Authorization": "Bearer " + paired["token"]}

    def call(self, method, route, expected=200, schema=None, **kwargs):
        response = self.client.request(method, route, headers=self.headers, **kwargs)
        self.assertEqual(response.status_code, expected, response.text)
        if schema:
            self.app.state.contract.validate(schema, response.json())
        return response.json()

    def say(self, note_id, text, expected=200):
        return self.call("POST", f"/api/v1/notes/{note_id}/chunks", expected, json={"text": text})

    def test_a_titled_note_is_current_after_every_phrase_and_reopens_into_the_same_file(self):
        created = self.call("POST", "/api/v1/notes", 201, "NoteCreated", json={"title": "Standup"})
        note_id, path = created["note_id"], self.folder / created["file"]
        self.assertEqual(created["title"], "Standup")
        self.assertFalse(path.exists())  # nothing dictated yet, no file
        self.say(note_id, "Shipped the layout.")
        meta, body = frontmatter(path)
        self.assertEqual((meta["title"], meta["state"], meta["words"]), ("Standup", "open", 3))
        self.assertNotIn("finished_at", meta)
        self.assertEqual(body, "# Standup\n\nShipped the layout.\n")
        self.say(note_id, "Next: notes.")
        self.assertIn("Next: notes.", path.read_text())
        saved = self.call("POST", f"/api/v1/notes/{note_id}/finish", schema="NoteSaved", json={})
        self.assertEqual((saved["file"], saved["title"], saved["words"]), (created["file"], "Standup", 5))
        meta, _ = frontmatter(path)
        self.assertEqual(meta["state"], "finished")
        self.say(note_id, "late", 409)
        reopened = self.call("POST", f"/api/v1/notes/{note_id}/reopen", schema="Note", json={})
        self.assertEqual((reopened["state"], reopened["chunks"]), ("open", 2))
        self.say(note_id, "Also the release.")
        meta, body = frontmatter(path)
        self.assertEqual((meta["state"], meta["words"]), ("open", 8))
        self.assertRegex(body, r"Next: notes\.\n\n## Continued \d{4}-\d\d-\d\d \d\d:\d\d\n\nAlso the release\.\n$")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), sorted([created["file"], "index.md", "log.md"]))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_list_puts_open_notes_first(self):
        finished = self.call("POST", "/api/v1/notes", 201, json={"title": "Groceries"})["note_id"]
        self.say(finished, "milk")
        self.call("POST", f"/api/v1/notes/{finished}/finish", json={})
        open_note = self.call("POST", "/api/v1/notes", 201, json={})["note_id"]
        page = self.call("GET", "/api/v1/notes", schema="NotesPage")
        self.assertEqual([(n["note_id"], n["state"]) for n in page["notes"]],
                         [(open_note, "open"), (finished, "finished")])
        self.assertEqual(page["notes"][1]["preview"], "milk")
        self.assertTrue(page["notes"][0]["title"].startswith("Note "))
        only_open = self.call("GET", "/api/v1/notes?state=open", schema="NotesPage")
        self.assertEqual([n["note_id"] for n in only_open["notes"]], [open_note])
        first = self.call("GET", "/api/v1/notes?limit=1", schema="NotesPage")
        self.assertEqual(first["next_cursor"], "1")
        self.call("GET", "/api/v1/notes?cursor=x", 400)
        self.call("GET", "/api/v1/notes?state=closed", 422)

    def test_delete_moves_the_file_to_the_trash_and_hides_the_note(self):
        note_id = self.call("POST", "/api/v1/notes", 201, json={"title": "Secret"})["note_id"]
        self.say(note_id, "a thought")
        name = self.call("GET", "/api/v1/notes")["notes"][0]["file"]
        deleted = self.call("DELETE", f"/api/v1/notes/{note_id}", schema="NoteDeleted")
        self.assertFalse((self.folder / name).exists())
        trash = self.home / ".Trash" if sys.platform == "darwin" else self.home / ".local" / "share" / "Trash" / "files"
        self.assertEqual(deleted["trashed"], name)
        self.assertIn("a thought", (trash / name).read_text())
        self.assertEqual(self.call("DELETE", f"/api/v1/notes/{note_id}")["trashed"], "")
        self.say(note_id, "more", 404)
        self.call("POST", f"/api/v1/notes/{note_id}/reopen", 404, json={})
        self.assertEqual(self.call("GET", "/api/v1/notes")["notes"], [])

    def test_a_note_file_swapped_for_a_link_is_never_trashed_or_written(self):
        note_id = self.call("POST", "/api/v1/notes", 201, json={})["note_id"]
        self.say(note_id, "first")
        name = self.call("GET", "/api/v1/notes")["notes"][0]["file"]
        outside = self.home.parent / "outside.md"
        outside.write_text("keep me")
        (self.folder / name).unlink()
        (self.folder / name).symlink_to(outside)
        response = self.client.post(f"/api/v1/notes/{note_id}/chunks", json={"text": "second"}, headers=self.headers)
        self.assertGreaterEqual(response.status_code, 400)
        self.assertEqual(self.call("DELETE", f"/api/v1/notes/{note_id}")["trashed"], "")
        self.assertEqual(outside.read_text(), "keep me")

    def test_notes_folder_is_set_from_the_phone_inside_home_only(self):
        current = self.call("GET", "/api/v1/notes/settings", schema="NotesSettings")
        self.assertEqual((current["folder"], current["home"]), ("Chintu/notes", str(self.home)))
        chosen = self.call("POST", "/api/v1/notes/settings", schema="NotesSettings", json={"folder": "Documents/Inbox"})
        self.assertEqual((chosen["folder"], chosen["path"]), ("Documents/Inbox", str(self.home / "Documents" / "Inbox")))
        self.assertTrue((self.home / "Documents" / "Inbox").is_dir())
        created = self.call("POST", "/api/v1/notes", 201, json={})
        self.say(created["note_id"], "lands in the new folder")
        self.assertTrue((self.home / "Documents" / "Inbox" / created["file"]).is_file())
        (self.home / "link").symlink_to(self.home.parent)
        (self.home / "file.txt").write_text("x")
        for bad in ("../elsewhere", "/tmp", "~/x", "link/escape", "file.txt", "a/../../b"):
            self.call("POST", "/api/v1/notes/settings", 422, json={"folder": bad})
        self.assertEqual(self.call("GET", "/api/v1/notes/settings")["folder"], "Documents/Inbox")


if __name__ == "__main__":
    unittest.main()

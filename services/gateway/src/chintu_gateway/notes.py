"""Voice notes as OKF files that are current while the owner speaks.

A note is a session: every chunk rewrites its file atomically, finishing only marks it finished, and a
reopened note keeps appending to the same file under a "Continued" heading. The file is rebuilt from
the stored chunks, so a crash between writes never leaves a half-written note, unless somebody edited
it: then their text is kept and only new chunks are added.

The notes folder is per computer. It is the folder the owner set from the phone, which must lie inside
this computer's home folder, else the operator config's `notes_dir`, else the OKF default.
"""

import os
from datetime import datetime
from pathlib import Path
from uuid import UUID

from . import okf
from .errors import ApiError

BUNDLE_TITLE = "Chintu Notes"
BUNDLE_DESCRIPTION = "Voice notes dictated to Chintu, one OKF file per note."


KEYS = {"type", "id", "title", "state", "created_at", "updated_at", "finished_at", "words", "generated", "sources"}


def file_name(created, note_id):
    """`YYYY-MM-DD-HHMM-<id prefix>.md`, from the parsed UUID, never from request text."""
    return created.strftime("%Y-%m-%d-%H%M") + "-" + UUID(note_id).hex[:8] + ".md"


def default_title(created):
    return "Note " + created.strftime("%Y-%m-%d %H:%M")


def words(chunks):
    return sum(len(chunk.split()) for chunk in chunks)


def parts(chunks, breaks, after=0):
    """The paragraphs for the chunks after number `after`, with a heading where the note was reopened.

    `breaks` maps a chunk number (1-based) to the local time the note was reopened before it.
    """
    found = []
    for seq, text in enumerate(chunks, 1):
        if seq > after:
            if str(seq) in breaks:
                found.append("## Continued " + breaks[str(seq)])
            found.append(text)
    return found


def body(title, chunks, breaks):
    """The Markdown body: the title, then one paragraph per chunk."""
    return "\n\n".join(["# " + title] + parts(chunks, breaks))


def write(folder, row, chunks, breaks, client_name, finished_at=None, written=None):
    """Write the note's file; returns its name.

    `written` is how many chunks the file already holds. When the file still says what Chintu wrote, it
    is rewritten. When somebody edited it since, for example in Obsidian, their text stays and only the
    new chunks are added below it. Frontmatter keys that are not Chintu's, and a changed title, stay too.
    """
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    frontmatter = {
        "type": "Chintu Note", "id": row["file"][:-3], "title": row["title"],
        "state": "finished" if finished_at else "open",
        "created_at": row["created_at"], "updated_at": stamp,
    }
    if finished_at:
        frontmatter["finished_at"] = finished_at
    frontmatter.update({
        "words": words(chunks),
        "generated": {"by": "process:chintu-gateway", "at": stamp},
        "sources": [{"resource": "chintu://note/" + row["note_id"], "title": "Voice note from " + (client_name or "phone")}],
    })
    written = len(chunks) if written is None else written
    text, extra = body(row["title"], chunks, breaks), ""
    current = okf.read_in(folder, row["file"]) if written else None
    if current is not None:
        blocks, found = current
        if found.strip() != body(row["title"], chunks[:written], breaks).strip():
            text = "\n\n".join([found.strip()] + parts(chunks, breaks, written)).strip()
        if "title" in blocks and blocks["title"].strip() != okf.dump({"title": row["title"]}).split("\n")[1]:
            extra = blocks["title"]
            del frontmatter["title"]
        extra += "".join(block for key, block in blocks.items() if key not in KEYS)
    okf.ensure_bundle(folder, BUNDLE_TITLE, BUNDLE_DESCRIPTION)
    okf.write_in(folder, row["file"], frontmatter, text, extra=extra)
    return row["file"]


def home_folder():
    return Path(os.path.realpath(Path.home()))


def resolve_inside_home(folder, home=None):
    """The absolute folder for a path the phone sent, which must stay inside home; created when missing.

    Absolute paths, `~`, `..` and links that lead out of home are refused with 422.
    """
    home = Path(os.path.realpath(home or home_folder()))
    text = str(folder).strip()
    parts = Path(text).parts
    if not text or "\x00" in text or Path(text).is_absolute() or text.startswith("~") or ".." in parts:
        raise ApiError(422, "invalid_request", "Choose a folder inside your home folder, like Documents/Notes.")
    target = home.joinpath(*parts)
    # Resolve the longest existing prefix (following links), then check the whole path stays inside home.
    resolved = Path(os.path.realpath(target))
    if resolved != home and not resolved.is_relative_to(home):
        raise ApiError(422, "invalid_request", "That folder leads outside your home folder.")
    if resolved.exists() and not resolved.is_dir():
        raise ApiError(422, "invalid_request", "That path is a file, not a folder.")
    try:
        resolved.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        raise ApiError(422, "invalid_request", "That folder could not be created.") from None
    # A link swapped in between the check and the mkdir would show up here.
    final = Path(os.path.realpath(resolved))
    if final != home and not final.is_relative_to(home):
        raise ApiError(422, "invalid_request", "That folder leads outside your home folder.")
    return final


def describe(folder, home=None):
    """`{folder, path, home}` for the settings screen; `folder` is relative to home when inside it."""
    home = Path(os.path.realpath(home or home_folder()))
    path = Path(os.path.realpath(folder))
    relative = str(path.relative_to(home)) if path == home or path.is_relative_to(home) else str(path)
    return {"folder": "" if relative == "." else relative, "path": str(path), "home": str(home)}

"""Move a deleted note's file to the computer's Trash, so the owner can still recover it.

macOS uses `~/.Trash`; Linux uses the freedesktop.org trash in `~/.local/share/Trash` with a
`.trashinfo` record, which is what Files (GNOME) shows and restores from.
"""

import errno
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote


def candidate_names(name, limit=1000):
    """`a.md`, `a 2.md`, `a 3.md`, … as Finder and Files name duplicates."""
    stem, suffix = os.path.splitext(name)
    yield name
    for number in range(2, limit):
        yield f"{stem} {number}{suffix}"


def _make_private_dir(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)


def _move_exclusive(source, target):
    """Move without ever replacing an existing file; FileExistsError if `target` is taken."""
    try:
        os.link(source, target)  # Fails if target exists, unlike rename.
    except OSError as error:
        if error.errno == errno.EEXIST:
            raise FileExistsError(target) from None
        if error.errno not in (errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.EMLINK):
            raise
        with open(source, "rb") as reader, open(target, "xb") as writer:
            while chunk := reader.read(1 << 20):
                writer.write(chunk)
        os.chmod(target, 0o600)
    os.unlink(source)


def trash_mac(source, home):
    folder = Path(home) / ".Trash"
    _make_private_dir(folder)
    for name in candidate_names(source.name):
        try:
            _move_exclusive(source, folder / name)
            return name
        except FileExistsError:
            continue
    raise OSError("No free name in the Trash.")


def trash_freedesktop(source, home, now=None):
    base = Path(home) / ".local" / "share" / "Trash"
    files, info = base / "files", base / "info"
    for folder in (base, files, info):
        _make_private_dir(folder)
    stamp = (now or datetime.now()).strftime("%Y-%m-%dT%H:%M:%S")
    record = f"[Trash Info]\nPath={quote(str(source))}\nDeletionDate={stamp}\n"
    for name in candidate_names(source.name):
        info_path = info / (name + ".trashinfo")
        try:
            # The info file is created first and exclusively: it reserves the name (freedesktop spec).
            descriptor = os.open(info_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(record)
        try:
            _move_exclusive(source, files / name)
            return name
        except FileExistsError:
            info_path.unlink(missing_ok=True)
        except OSError:
            info_path.unlink(missing_ok=True)
            raise
    raise OSError("No free name in the Trash.")


def move_to_trash(source, home, platform=None, now=None):
    """Trash `source` and return its name in the Trash."""
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        return trash_mac(Path(source), home)
    return trash_freedesktop(Path(source), home, now)


def note_file(folder, name):
    """The note's file if it is a regular file directly inside its notes folder, else None.
    A link is never followed: a note file replaced by a link is left where it is."""
    if not folder or not name or "/" in name or "\x00" in name or name in (".", ".."):
        return None
    path = Path(folder) / name
    if path.is_symlink() or not path.is_file():
        return None
    return path

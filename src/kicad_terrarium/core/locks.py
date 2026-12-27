"""Whether KiCad has a file open, going by the lock file that it puts beside it."""

from __future__ import annotations

import getpass
import json
import os
import platform
import re
import socket
import struct
import subprocess
import time
from pathlib import Path, PureWindowsPath

_A_WEEK = 7 * 24 * 60 * 60
_GITS_OWN = re.compile(rb"> (\d+) [+-]\d{4}\t(?:(clone)|checkout|pull|merge|rebase|reset)\b")
_WINDOW = re.compile(r"(?!kicad-(?:cli|terrarium))(?:kicad|eeschema|pcbnew|pl_editor)", re.I)


def lock_of(file: Path) -> Path:
    """The lock file that KiCad writes when it opens this file, and deletes afterwards."""
    return file.with_name(f"~{file.name}.lck")


def is_left_behind(lock: Path) -> bool:
    """Whether KiCad has ended without deleting its lock file, as after a crash.

    KiCad itself goes on if the same user on the same computer left it and no other KiCad runs.
    A lock from elsewhere has to be a week old, or as somebody has committed it to Git.
    """
    try:
        is_old = time.time() - lock.stat().st_mtime > _A_WEEK
        if not (is_old or _is_ours(lock) or _is_committed(lock)):
            return False
    except (OSError, ValueError):
        return False
    return not _kicad_may_run()


def _is_ours(lock: Path) -> bool:
    try:
        owner = json.loads(lock.read_text(encoding="utf-8"))
        written = [str(owner[key]).casefold() for key in ("username", "hostname")]
        return written == [getpass.getuser().casefold(), socket.gethostname().casefold()]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _is_committed(lock: Path) -> bool:
    """Whether Git put the file there and nobody has touched it since.

    Somebody has added it to the project by mistake then. KiCad writes a lock anew each time. Git's
    index has the time, 54 bytes before the name of the file. That alone isn't enough, because
    ``git status`` sets it anew for a file with the same content. So the lock also has to be from
    the moment when Git wrote the files of a clone, a pull or another branch, going by its log.
    Only a clone writes them after its line there. After any other line it was KiCad.
    """
    lock = lock.resolve()
    folder = next((folder for folder in lock.parents if (folder / ".git").exists()), None)
    if folder is None:
        return False
    git = folder / ".git"
    if git.is_file():
        git = folder / git.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
    index = (git / "index").read_bytes()
    name = lock.relative_to(folder).as_posix().encode()
    place = index.find(struct.pack(">H", len(name)) + name + b"\0") + 2
    written = int(lock.stat().st_mtime)
    if index[max(place - 54, 0) : max(place - 50, 0)] != struct.pack(">I", written):
        return False
    moments = _GITS_OWN.findall((git / "logs/HEAD").read_bytes())
    return any(-2 <= written - int(moment) <= 10 * bool(clone) for moment, clone in moments)


def _kicad_may_run() -> bool:
    """Whether a window of KiCad is open on this computer, or there is no telling.

    Linux inside Windows doesn't see the programs of Windows.
    """
    if "microsoft" in platform.release().casefold():
        return True
    windows = os.name == "nt"
    command = ["tasklist", "/nh", "/fo", "csv"] if windows else ["ps", "-A", "-o", "comm="]
    try:
        listed = subprocess.run(
            command, capture_output=True, text=True, errors="replace", timeout=10, check=True
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return True
    programs = (line.strip().lstrip('"').partition('"')[0] for line in listed)
    return any(_WINDOW.match(PureWindowsPath(program).name) for program in programs)

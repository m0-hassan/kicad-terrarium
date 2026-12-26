"""Whether KiCad has a file open, going by the lock file that it puts beside it."""

from __future__ import annotations

import getpass
import json
import os
import platform
import re
import socket
import subprocess
import time
from pathlib import Path, PureWindowsPath

_A_WEEK = 7 * 24 * 60 * 60
_WINDOW = re.compile(r"(?!kicad-(?:cli|terrarium))(?:kicad|eeschema|pcbnew|pl_editor)", re.I)


def lock_of(file: Path) -> Path:
    """The lock file that KiCad writes when it opens this file, and deletes afterwards."""
    return file.with_name(f"~{file.name}.lck")


def is_left_behind(lock: Path) -> bool:
    """Whether KiCad has ended without deleting its lock file, as after a crash.

    KiCad itself goes on if the same user on the same computer left it and no other KiCad runs.
    A lock from elsewhere has to be a week old.
    """
    try:
        if time.time() - lock.stat().st_mtime < _A_WEEK and not _is_ours(lock):
            return False
    except OSError:
        return False
    return not _kicad_may_run()


def _is_ours(lock: Path) -> bool:
    try:
        owner = json.loads(lock.read_text(encoding="utf-8"))
        written = [str(owner[key]).casefold() for key in ("username", "hostname")]
        return written == [getpass.getuser().casefold(), socket.gethostname().casefold()]
    except (OSError, ValueError, KeyError, TypeError):
        return False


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

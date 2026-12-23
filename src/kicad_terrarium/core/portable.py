"""Find project files the way another computer would.

A path can work here and still break in a fresh clone: most Mac and Windows disks
ignore upper and lower case, links can point at this computer's folders, and a
variable can be defined only here. This module follows a path as it is written
and stops at the first step that would not work somewhere else.
"""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path, PureWindowsPath

PROJECT_PREFIXES = ("${KIPRJMOD}", "$(KIPRJMOD)")
_LFS_HEADER = b"version https://git-lfs.github.com/spec/"
_MOST_LINKS = 40


class PathError(ValueError):
    """A written path that won't work on every computer, or doesn't work at all."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def path_in_project(written: str) -> str:
    """The part of a table or model path that follows the project folder."""
    prefix = next((item for item in PROJECT_PREFIXES if written.startswith(item)), None)
    tail = written[len(prefix) :] if prefix is not None else ""
    if prefix is None or (tail and not tail.startswith("/")):
        raise PathError(
            "nonportable-path", f"{written} doesn't start with ${{KIPRJMOD}}/, the project folder"
        )
    if "$" in tail:
        raise PathError(
            "nonportable-path", f"{written} uses a path variable that other computers don't have"
        )
    return tail.strip("/")


def content_problem(path: Path) -> str | None:
    """Why a file has nothing useful in it, or None when it looks real."""
    with path.open("rb") as handle:
        start = handle.read(len(_LFS_HEADER))
    if not start:
        return "is empty"
    if start == _LFS_HEADER:
        return "is a Git LFS placeholder, not the file itself; run 'git lfs pull'"
    return None


def _same_letters(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def are_twins(first: str, second: str) -> bool:
    """Whether two names differ only in case, so that most Mac and Windows disks can't hold both."""
    composed = {unicodedata.normalize("NFC", name) for name in (first, second)}
    return len(composed) == 2 and len(set(map(_same_letters, composed))) == 1


class ProjectFiles:
    """Lookups below one project folder, which must already be resolved."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.links: list[Path] = []
        self._names: dict[Path, frozenset[str]] = {}

    def names(self, folder: Path) -> frozenset[str]:
        """Entries of a folder exactly as they are spelled on disk."""
        if folder not in self._names:
            try:
                self._names[folder] = frozenset(os.listdir(folder))
            except OSError:
                self._names[folder] = frozenset()
        return self._names[folder]

    def _twin(self, folder: Path, name: str) -> str | None:
        """An entry that differs only in case or in how accents are stored, always the same one."""
        wanted = _same_letters(name)
        return min(
            (item for item in self.names(folder) if _same_letters(item) == wanted), default=None
        )

    def find(self, written: str, start: Path | None = None) -> Path:
        """The file or folder a relative path leads to on any computer.

        ``start`` is the folder the path is relative to, by default the project's.
        Links are followed as long as they stay inside the project.
        """
        if written.startswith("/") or PureWindowsPath(written).is_absolute():
            raise PathError("absolute-path", f"{written} only exists on this computer")
        if "\\" in written:
            raise PathError("backslash-path", f"{written} uses a backslash; use / instead")
        current = start or self.folder
        steps = written.split("/")
        links = 0
        while steps:
            step = steps.pop(0)
            if step in {"", "."}:
                continue
            if step == "..":
                if current == self.folder:
                    raise PathError("external-path", f"{written} leaves the project folder")
                current = current.parent
                continue
            if step not in self.names(current):
                twin = self._twin(current, step)
                if twin is None:
                    raise PathError("missing-path", f"{written} does not exist")
                raise PathError(
                    "wrong-spelling",
                    f"{written} is spelled {twin!r} on disk, so it can't be found on computers "
                    "that tell upper and lower case apart",
                )
            place = current / step
            if not place.is_symlink():
                current = place
                continue
            links += 1
            self.links.append(place)
            target = os.readlink(place)
            if os.path.isabs(target):
                raise PathError(
                    "external-path", f"{written} goes through {step}, a link to {target}"
                )
            if links > _MOST_LINKS:
                raise PathError("missing-path", f"{written} goes through links in a circle")
            steps = [*target.split("/"), *steps]
        return current

    def spelled(self, path: Path) -> str:
        """A resolved path below the project folder, spelled the way it is on disk."""
        current = self.folder
        for step in path.relative_to(self.folder).parts:
            name = step if step in self.names(current) else self._twin(current, step) or step
            current = current / name
        return current.relative_to(self.folder).as_posix()


def existing_spelling(folder: Path, path: Path) -> Path:
    """A path below ``folder`` in the spelling of what is there already.

    A Mac finds an existing ``Library`` as ``library``. On Linux a second folder would be
    created, and a copy of the project on a Mac or on Windows can't have both.
    """
    return folder / ProjectFiles(folder).spelled(path)

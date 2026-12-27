"""Find project files the way another computer would.

A path can work here and still break in a fresh clone: most Mac and Windows disks
ignore upper and lower case, links can point at this computer's folders, and a
variable can be defined only here. This module follows a path as it is written
and stops at the first step that would not work somewhere else.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path, PureWindowsPath

_VARIABLE = re.compile(r"\$(?:\{([\w:]*)\}|\(([\w:]*)\)|([\w:]+))", re.ASCII)
_PROJECT = re.compile(r"\$(?:\{KIPRJMOD\}|\(KIPRJMOD\)|KIPRJMOD)(?:/|$)")
_DEEPEST_NESTING = 10
_LFS_HEADER = b"version https://git-lfs.github.com/spec/"
PLACEHOLDER = "is a Git LFS placeholder, not the file itself; run 'git lfs pull'"
_MOST_LINKS = 40
_NOT_THERE = {"missing-path", "external-path"}


class PathError(ValueError):
    """A written path that won't work on every computer, or doesn't work at all."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def fill_in(written: str, value_of: Callable[[str], str | None]) -> str:
    """A path with its variables filled in, and then those inside their values.

    A variable without a value stays as it is written.
    """

    def value(match: re.Match[str]) -> str:
        found = value_of(match[1] or match[2] or match[3] or "")
        return match[0] if found is None else found

    for _depth in range(_DEEPEST_NESTING):
        written = _VARIABLE.sub(value, written)
    return written


def named_after(library: str) -> str:
    """The name for a file or folder of a library. KiCad would take a dollar sign for a variable."""
    return library.replace("$", "_")


def content_problem(path: Path) -> str | None:
    """Why a file has nothing useful in it, or None when it looks real."""
    with path.open("rb") as handle:
        start = handle.read(len(_LFS_HEADER))
    if not start:
        return "is empty"
    if start == _LFS_HEADER:
        return PLACEHOLDER
    return None


def _same_letters(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def are_twins(first: str, second: str) -> bool:
    """Whether two names differ only in case, so that most Mac and Windows disks can't hold both."""
    composed = {unicodedata.normalize("NFC", name) for name in (first, second)}
    return len(composed) == 2 and len(set(map(_same_letters, composed))) == 1


def repository_of(folder: Path) -> Path | None:
    """The top of the Git repository around a folder, which everybody gets who clones it.

    One around the whole home folder isn't about the project.
    """
    home = Path.home().resolve()
    for place in (folder, *folder.parents):
        if place == home:
            return None
        if (place / ".git").exists():
            return place
    return None


class ProjectFiles:
    """Lookups below one project folder, which must already be resolved.

    ``variables`` are the project's own. They travel with it, so a path can use them. A path may
    also lead out of the project folder, but not out of its ``repository`` if there is one.
    ``outside`` has the paths that did so, as they are written.
    """

    def __init__(
        self,
        folder: Path,
        variables: Mapping[str, str] | None = None,
        repository: Path | None = None,
    ) -> None:
        self.folder = folder
        self.variables = variables or {}
        self.links: list[Path] = []
        self.outside: dict[str, Path] = {}
        self._top = repository or folder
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
        Links are followed as long as they stay inside the project, or its repository.
        """
        if written.startswith("/") or PureWindowsPath(written).is_absolute():
            raise PathError("absolute-path", f"{written} only exists on this computer")
        if "\\" in written:
            raise PathError("backslash-path", f"{written} uses a backslash; use / instead")
        current = start or self.folder
        steps = written.split("/")
        links, has_left = 0, False
        while steps:
            step = steps.pop(0)
            if step in {"", "."}:
                continue
            if step == "..":
                if current == self._top:
                    raise PathError("external-path", f"{written} leaves the project folder")
                has_left |= current == self.folder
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
            steps = [*Path(target).parts, *steps]
        if has_left and not current.is_relative_to(self.folder):
            self.outside[written] = current
        return current

    def find_written(self, written: str, *starts: Path) -> Path:
        """The file or folder behind a path as KiCad's files have it.

        It starts at the project folder, with ``${KIPRJMOD}`` or a variable of the project. If
        there are ``starts``, a relative path is fine too. Each of them is tried in turn.
        """
        text = fill_in(written, self.variables.get)
        project = _PROJECT.match(text)
        tail = text[project.end() :].lstrip("/") if project is not None else text
        if "$" in tail:
            raise PathError(
                "nonportable-path",
                f"{written} uses a path variable that other computers don't have",
            )
        if project is not None:
            return self.find(tail)
        if not starts or written.startswith(("${", "$(")):
            raise PathError(
                "nonportable-path",
                f"{written} doesn't start with ${{KIPRJMOD}}/, the project folder",
            )
        for start in starts[:-1]:
            try:
                return self.find(tail, start)
            except PathError as error:
                if error.code not in _NOT_THERE:
                    raise
        return self.find(tail, starts[-1])

    def find_model(self, written: str, beside: Path | None = None) -> Path:
        """The file that KiCad loads for the path of a 3D model on any computer.

        A relative path starts at the project folder or, if nothing is there, at ``beside``, the
        folder of the footprint's library. Here KiCad reads a backslash as a slash everywhere.
        """
        starts = (self.folder,) if beside is None else (self.folder, beside)
        return self.find_written(written.replace("\\", "/"), *starts)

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

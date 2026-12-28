"""The user's downloads, for a footprint or a 3D model that is found nowhere else."""

from __future__ import annotations

import os
import re
from collections import deque
from collections.abc import Iterator
from contextlib import suppress
from functools import cached_property
from itertools import islice
from pathlib import Path

from kicad_terrarium.core.formats import read_module
from kicad_terrarium.core.model_files import MOST_ENTRIES, ModelsByName, model_format
from kicad_terrarium.core.project import has_everything
from kicad_terrarium.core.sexpr import SExprError

_FOOTPRINT = ".kicad_mod"
_ON_LINUX = re.compile(r'^\s*XDG_DOWNLOAD_DIR="(?:\$HOME/)?(.*)"', re.MULTILINE)


def downloads_folder() -> Path:
    """Where browsers put files. On Linux this folder has a name in the user's language."""
    settings = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    with suppress(OSError, ValueError):
        named = _ON_LINUX.search(Path(settings, "user-dirs.dirs").read_text(encoding="utf-8"))
        if named is not None:
            return Path.home() / named[1]
    return Path.home() / "Downloads"


def _entries_below(folder: Path) -> Iterator[Path]:
    """Everything in a folder, the nearest first, without what is hidden and without links."""
    waiting = deque([folder])
    while waiting:
        with suppress(OSError), os.scandir(waiting.popleft()) as entries:
            for entry in sorted(entries, key=lambda entry: entry.name):
                if entry.name.startswith(".") or entry.is_symlink():
                    continue
                yield Path(entry.path)
                if entry.is_dir():
                    waiting.append(Path(entry.path))


class Downloads:
    """The footprints and 3D models among the user's downloads.

    kt only reads them if something is lost, because macOS asks people for their permission when a
    program does that for the first time. A name counts if there is one file of it, or several that
    are the same.
    """

    def __init__(self) -> None:
        self.folder = downloads_folder()
        self._models = ModelsByName(self.folder, lambda _folder: self._files)

    @cached_property
    def is_closed(self) -> bool:
        """Whether the folder is there, but kt isn't allowed to look into it."""
        try:
            os.scandir(self.folder).close()
        except OSError as error:
            return isinstance(error, PermissionError)
        return False

    @cached_property
    def _files(self) -> list[Path]:
        if has_everything(self.folder):
            return []
        return [
            path
            for path in islice(_entries_below(self.folder), MOST_ENTRIES)
            if (path.suffix == _FOOTPRINT or model_format(path.name))
            and path.is_file()
            and os.access(path, os.R_OK)
        ]

    def _versions(self, footprint: str) -> dict[bytes, Path]:
        """The different footprints of this name, without files that KiCad can't read."""
        found: dict[bytes, Path] = {}
        for file in self._files:
            if file.name != f"{footprint}{_FOOTPRINT}":
                continue
            with suppress(OSError, SExprError, ValueError):
                content = file.read_bytes()
                read_module(content.decode("utf-8"))
                found.setdefault(content, file)
        return found

    def footprint(self, name: str) -> Path | None:
        """The file of a footprint, whichever library it is from."""
        versions = self._versions(name)
        return next(iter(versions.values())) if len(versions) == 1 else None

    def why_not(self, footprint: str) -> str:
        """The reason why there is no file for a footprint."""
        if self.is_closed:
            return "kt isn't allowed to read Downloads"
        if self._versions(footprint):
            return (
                "Downloads has several different ones; copy the right one into the project's "
                "folder, and seal again"
            )
        return "Downloads has none either"

    def model(self, path: str) -> Path | None:
        """The file that the lost path of a 3D model means."""
        return self._models.find(path)

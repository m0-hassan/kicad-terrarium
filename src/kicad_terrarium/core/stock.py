"""Which symbols, footprints and 3D models KiCad itself ships, by release.

The lists come from KiCad's official library repositories and are part of kt, so the
answer is the same on every computer, with or without KiCad, and doesn't depend on
libraries that somebody changed inside their own installation. Each part is listed with
its name and with the fingerprints of its versions, see ``core.fingerprints``. Of a 3D
model only the name is known.
"""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from typing import Any, Literal

from kicad_terrarium.core.fingerprints import FINGERPRINT_LENGTH
from kicad_terrarium.core.models import LibraryEntry
from kicad_terrarium.core.tables import KICAD_TYPE

StockKind = Literal["symbols", "footprints"]
KICAD_VERSIONS = (10, 11)
OLDER_SYMBOLS = "symbols-before-10.json.gz"
_MODEL = re.compile(r"([^/]+)\.3dshapes/([^/]+?)\.(?:step|stp|wrl|stpz|step\.gz|wrz)")

_STOCK_ROW = re.compile(
    r"\$\{KICAD\d+_(?:SYMBOL_DIR\}/(?P<symbols>[^/\\]+)\.kicad_sym"
    r"|FOOTPRINT_DIR\}/(?P<footprints>[^/\\]+)\.pretty)"
)


def stock_row_name(uri: str) -> str | None:
    """The library a table row means when it points into KiCad's own folder.

    KiCad ships each symbol library as one file. A row with any other ending finds nothing there.
    """
    match = _STOCK_ROW.fullmatch(uri)
    return match[1] or match[2] if match else None


def _model_name(path: str) -> tuple[str, str] | None:
    """The folder and the name of a 3D model below KiCad's model folder, without its format.

    KiCad ships only STEP files now, but takes one for the same model in another format.
    """
    match = _MODEL.fullmatch(re.sub("/+", "/", path))
    return (match[1], match[2]) if match else None


def stock_name(nickname: str, entry: LibraryEntry | None) -> str | None:
    """The library of KiCad's own that other computers find under a nickname.

    ``entry`` is the project's own row for it, which travels along. Without one they look
    the nickname up in their own tables.
    """
    if entry is None:
        return nickname
    usable = entry.enabled and entry.library_type == KICAD_TYPE
    return stock_row_name(entry.uri) if usable else None


@dataclass(frozen=True)
class StockLibraries:
    """Everything the releases of one KiCad version ship, oldest release first."""

    releases: tuple[str, ...]
    content: dict[str, Any]

    @property
    def newest(self) -> str:
        return self.releases[-1]

    def has_library(self, kind: StockKind, library: str) -> bool:
        listed = self.content[kind]
        return library in listed["steady"] or any(
            name.startswith(f"{library}:") for name in listed["changed"]
        )

    def has_part(self, kind: StockKind, name: str) -> bool:
        """Whether any library of any release has a part of this name."""
        listed = self.content[kind]
        return any(name in names for names in listed["steady"].values()) or any(
            part.partition(":")[2] == name for part in listed["changed"]
        )

    def has_model(self, path: str) -> bool:
        """Whether any release has this 3D model below its model folder."""
        model = _model_name(path)
        if model is None:
            return False
        library, name = model
        listed = self.content["models"]
        return name in listed["steady"].get(library, ()) or f"{library}:{name}" in listed["changed"]

    def knows_model(self, path: str) -> bool:
        """Whether KiCad has a name for this 3D model, even if no release has the file.

        Nearly half of KiCad's footprints ask for a model that nobody has drawn yet, mostly one
        with the footprint's own name. Models that only an older KiCad had count as well, and
        so does everything in a folder that only KiCad 4 had.
        """
        model = _model_name(path)
        if model is None:
            return False
        library, name = model
        listed = self.content["models"]
        return (
            library in listed["kicad_4"]
            or name in listed["named"].get(library, ())
            or self.releases_with("footprints", library, name) is not None
        )

    def always_has(self, kind: StockKind, library: str, names: Iterable[str]) -> bool:
        """Whether every release ships all of these parts in this library."""
        every = (self.releases[0], self.newest)
        return all(self.releases_with(kind, library, name) == every for name in names)

    def releases_with(self, kind: StockKind, library: str, name: str) -> tuple[str, str] | None:
        """The first and last release that ship a part, or None when none does."""
        listed = self.content[kind]
        if name in listed["steady"].get(library, ()):
            return self.releases[0], self.newest
        span = listed["changed"].get(f"{library}:{name}")
        return (self.releases[span[0]], self.releases[span[1]]) if span else None

    def fingerprints(self, kind: StockKind, library: str, name: str) -> set[str]:
        """Every version of a part that a release ships, or nothing for an unknown part."""
        listed = self.content[kind]
        found = listed["other_fingerprints"].get(f"{library}:{name}", "")
        names = listed["steady"].get(library, [])
        if name in names:
            place = names.index(name) * FINGERPRINT_LENGTH
            found += listed["fingerprints"][library][place : place + FINGERPRINT_LENGTH]
        return _single(found)


def _single(fingerprints: str) -> set[str]:
    """The fingerprints of one part, which are written without anything between them."""
    return {
        fingerprints[place : place + FINGERPRINT_LENGTH]
        for place in range(0, len(fingerprints), FINGERPRINT_LENGTH)
    }


def read_list(name: str) -> dict[str, Any] | None:
    file = resources.files("kicad_terrarium") / f"data/{name}"
    return json.loads(gzip.decompress(file.read_bytes())) if file.is_file() else None


@lru_cache(maxsize=len(KICAD_VERSIONS))
def stock_libraries(kicad: int) -> StockLibraries | None:
    """The list for one major version, or None when this version of kt has none."""
    content = read_list(f"kicad-{kicad}.json.gz")
    return StockLibraries(tuple(content["releases"]), content) if content is not None else None


@lru_cache(maxsize=1)
def _older_symbols() -> dict[str, str]:
    return read_list(OLDER_SYMBOLS) or {}


def symbol_fingerprints(library: str, name: str) -> set[str]:
    """All pins that KiCad's symbol ever had since version 8, because a sheet keeps old ones."""
    lists = filter(None, map(stock_libraries, KICAD_VERSIONS))
    older = _single(_older_symbols().get(f"{library}:{name}", ""))
    return older.union(*(listed.fingerprints("symbols", library, name) for listed in lists))

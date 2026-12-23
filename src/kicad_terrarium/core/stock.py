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
_MODEL = re.compile(r"([^/]+)\.3dshapes/([^/]+?)\.(?:step|stp|wrl|stpz|step\.gz|wrz)")

_STOCK_ROW = re.compile(
    r"\$\{KICAD\d+_(?:SYMBOL|FOOTPRINT)_DIR\}/([^/\\]+)\.(?:kicad_sym|kicad_symdir|pretty)"
)


def stock_row_name(uri: str) -> str | None:
    """The library a table row means when it points into KiCad's own folder."""
    match = _STOCK_ROW.fullmatch(uri)
    return match[1] if match else None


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
        """Whether any release has this 3D model below its model folder.

        KiCad ships only STEP files now, but takes one for the same model in another format.
        """
        match = _MODEL.fullmatch(path)
        if match is None:
            return False
        listed = self.content["models"]
        return (
            match[2] in listed["steady"].get(match[1], ())
            or ":".join(match.groups()) in (listed["changed"])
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
        return {
            found[place : place + FINGERPRINT_LENGTH]
            for place in range(0, len(found), FINGERPRINT_LENGTH)
        }


@lru_cache(maxsize=2)
def stock_libraries(kicad: int) -> StockLibraries | None:
    """The list for one major version, or None when this version of kt has none."""
    file = resources.files("kicad_terrarium") / f"data/kicad-{kicad}.json.gz"
    if not file.is_file():
        return None
    content = json.loads(gzip.decompress(file.read_bytes()))
    return StockLibraries(tuple(content["releases"]), content)

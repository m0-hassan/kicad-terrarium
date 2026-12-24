"""KiCad's own libraries as they are on this computer, where somebody may have changed them."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from statistics import median_low

from kicad_terrarium.core.extract import SymbolDefinition, pluck_symbols, symbol_definitions
from kicad_terrarium.core.fingerprints import footprint_fingerprint, symbol_fingerprint
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.kinds import LibraryKind
from kicad_terrarium.core.library import symbol_files
from kicad_terrarium.core.models import ResolutionResult, TableRow
from kicad_terrarium.core.recover import FootprintCopies
from kicad_terrarium.core.stock import StockLibraries, stock_libraries, stock_name

_CLEARLY_LATER = 3600


def kicads_own(
    setup: KicadSetup, kind: LibraryKind, nickname: str, row: TableRow | None
) -> str | None:
    """The library of KiCad itself that a nickname means here and on other computers.

    ``row`` is the one that decides here. A library of the user's own behind the same name,
    or behind a folder variable that was changed here, is not what others would find. That
    KiCad isn't installed here, or that the user switched its library off, changes nothing.
    """
    if row is None:
        return nickname
    library = stock_name(nickname, row.entry if row.entry.scope == "project" else None)
    if library is None:
        return None
    folder = setup.share / kind.stock
    shipped = {
        (folder / f"{library}{suffix}").resolve() for suffix in (kind.suffix, kind.unpacked_suffix)
    }
    return library if row.path is not None and row.path.resolve() in shipped else None


def _saved(path: Path) -> float:
    """When a file or folder was last changed. One that isn't there counts as very old."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


@dataclass(frozen=True)
class InstalledLibraries:
    """KiCad's own libraries of one kind, by the names that a project has for them here."""

    setup: KicadSetup
    kind: LibraryKind
    visible: ResolutionResult
    read_text: Callable[[Path], str] = read_utf8

    def original(self, nickname: str) -> str | None:
        """The library of KiCad itself behind a nickname. See ``kicads_own``."""
        return kicads_own(self.setup, self.kind, nickname, self.visible.rows.get(nickname))

    def edited(
        self,
        wanted: Mapping[str, Collection[str]],
        stock: StockLibraries,
        documents: Collection[str],
    ) -> dict[str, list[str]]:
        """Used parts that somebody changed in KiCad's own libraries, by library.

        Only files that were saved clearly after KiCad was installed are compared with the
        releases, so an untouched KiCad is never read. ``stock`` is for the KiCad that the
        project needs, and the one that is installed here may be another.

        ``documents`` are the sheets or the board. While they hold KiCad's own version of a
        part, the project doesn't need the changed one, and everybody has what it uses.
        """
        installed = self._installation_time()
        if installed is None:
            return {}
        edited: dict[str, list[str]] = {}
        for nickname, names in wanted.items():
            library = self.original(nickname)
            if library is None or nickname not in self.visible.libraries:
                continue
            later = self._saved_later(nickname, names, installed + _CLEARLY_LATER)
            for name, fingerprint in sorted(later.items()):
                released = self._released(stock, library, name)
                if not released or fingerprint in released:
                    continue
                part = f"{nickname}:{name}"
                copies = {item for text in documents for item in self.kind.copies(text, part)}
                if not copies or not copies <= released:
                    edited.setdefault(nickname, []).append(name)
        return edited

    def was_edited(self, nickname: str, name: str) -> bool:
        """Whether somebody changed this part of KiCad's own library here."""
        stock = stock_libraries(self.setup.version.major)
        return stock is not None and bool(self.edited({nickname: {name}}, stock, ()))

    def drifted(
        self, wanted: Mapping[str, Collection[str]], copies: FootprintCopies
    ) -> dict[str, list[str]]:
        """Footprints that the board has with other pads or holes than KiCad's library here.

        Somebody changed them on the board, or KiCad has since. Either way, no library has the
        design's version. One that was changed in KiCad's library is left to ``edited``.
        """
        found: dict[str, list[str]] = {}
        for nickname, names in wanted.items():
            library = self.visible.libraries.get(nickname)
            if library is None or self.original(nickname) is None:
                continue
            for name in sorted(names):
                part = [f"{nickname}:{name}"]
                with suppress(OSError, ValueError):
                    text = self.read_text(library.path / f"{name}.kicad_mod")
                    if (
                        copies.prefer_own(part, text)
                        and copies.own_version(name, part) is not None
                        and not self.was_edited(nickname, name)
                    ):
                        found.setdefault(nickname, []).append(name)
        return found

    def _installation_time(self) -> float | None:
        """When KiCad was installed here. Its files are all about equally old."""
        suffixes = {self.kind.suffix, self.kind.unpacked_suffix}
        folder = self.setup.share / self.kind.stock
        saved = [_saved(path) for path in folder.glob("*") if path.suffix in suffixes]
        return median_low(saved) if saved else None

    def _saved_later(self, nickname: str, names: Collection[str], since: float) -> dict[str, str]:
        """The fingerprints of the parts whose file was saved after ``since``."""
        path = self.visible.libraries[nickname].path
        try:
            if self.kind.is_folder:
                return self._later_footprints(path, names, since)
            return self._later_symbols(path, names, since)
        except (OSError, ValueError):
            return {}

    def _later_footprints(
        self, folder: Path, names: Collection[str], since: float
    ) -> dict[str, str]:
        modules = {name: folder / f"{name}.kicad_mod" for name in names}
        return {
            name: footprint_fingerprint(self.read_text(module))
            for name, module in modules.items()
            if _saved(module) > since
        }

    def _later_symbols(self, path: Path, names: Collection[str], since: float) -> dict[str, str]:
        """A symbol counts as changed later if the file of one it is derived from was."""
        files = symbol_files(path) if path.is_dir() else (path,)
        later = {file for file in files if _saved(file) > since}
        definitions: dict[str, SymbolDefinition] = {}
        for file in files if later else ():
            definitions.update(symbol_definitions(self.read_text(file), file))
        found: dict[str, str] = {}
        for name in names:
            parts, missing = pluck_symbols(definitions, {name})
            if not missing and any(part.origin in later for part in parts.values()):
                found[name] = symbol_fingerprint(part.block for part in parts.values())
        return found

    def _released(self, stock: StockLibraries, library: str, name: str) -> set[str]:
        """The fingerprints a part had in any release, those of the KiCad here included."""
        lists = (stock, stock_libraries(self.setup.version.major) or stock)
        return {
            fingerprint
            for listed in lists
            for fingerprint in listed.fingerprints(self.kind.stock, library, name)
        }


def edited_parts(
    setup: KicadSetup,
    kind: LibraryKind,
    visible: ResolutionResult,
    wanted: Mapping[str, Collection[str]],
    stock: StockLibraries,
    documents: Collection[str],
) -> dict[str, list[str]]:
    """``InstalledLibraries.edited`` as one call, for ``core.audit``."""
    return InstalledLibraries(setup, kind, visible).edited(wanted, stock, documents)

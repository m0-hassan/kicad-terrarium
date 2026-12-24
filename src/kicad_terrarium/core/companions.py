"""What a symbol brings along when it is copied: its footprint and the 3D models of that.

A symbol only has the name of its footprint. kt finds the file behind the name and copies it
into the footprint library with the same name as the symbol library that the symbol goes into.
The copied symbol then asks for it there, and nothing else in the symbol changes.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

from kicad_terrarium.core.definitions import asking_for, own_footprint, same_part
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.footprints import is_stock_model_path, rewrite_model_paths
from kicad_terrarium.core.installed import kicads_own
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import OLDEST_SUPPORTED, find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS
from kicad_terrarium.core.library import LibrarySource
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.portable import are_twins
from kicad_terrarium.core.project import root_sheet_of
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.seal_models import ModelCopies, Origin
from kicad_terrarium.core.sexpr import SExprError
from kicad_terrarium.core.sources import WorkflowError
from kicad_terrarium.core.stock import stock_libraries
from kicad_terrarium.core.tables import validate_library_nickname


class State(str, Enum):
    """What became of a footprint that a copied symbol asks for."""

    COPIED = "copied"
    KICADS = "kicad"
    MISSING = "missing"


@dataclass(frozen=True)
class Companion:
    """The footprint of one copied symbol, which asks for ``name`` afterwards.

    ``models`` are the paths to the 3D models that came along, as the footprint has them now.
    ``kicad_models`` come with KiCad, and ``missing_models`` lead to no file here.
    """

    symbol: str
    asked: str
    state: State
    name: str
    models: tuple[str, ...] = ()
    kicad_models: tuple[str, ...] = ()
    missing_models: tuple[str, ...] = ()


def _named(asked: str) -> tuple[str, str] | None:
    """The library and the footprint in a symbol's field. Many downloads leave the library out.

    None if the field has something else in it, such as "N/A".
    """
    library, colon, name = asked.partition(":")
    if not colon:
        library, name = "", asked
    if name in {"", "~", ".", ".."} or "/" in name or "\\" in name:
        return None
    try:
        return (validate_library_nickname(library) if colon else ""), name
    except ValueError:
        return None


def _project_around(folder: Path) -> Path | None:
    """The project file in this folder, or in the nearest one above that has one."""
    for place in (folder, *folder.parents):
        for project_file in sorted(place.glob("*.kicad_pro")):
            return project_file
    return None


class FootprintFinder:
    """Finds the footprints that the symbols of one library ask for.

    ``kicad`` is the version that the copies are for. Without one it is the version that the
    library is used with.
    """

    def __init__(
        self, library: LibrarySource, plan: OperationPlan, kicad: int | None = None
    ) -> None:
        file = library.files[0].resolve()
        self.library = library
        self.folder = file.parent.parent if library.unpacked else file.parent
        project = _project_around(self.folder)
        sheet = library.used_in or (root_sheet_of(project) if project is not None else None)
        setup = find_setup(sheet or self.folder / "none.kicad_sch")
        self.origin = Origin(setup, in_project=sheet is not None)
        self.tables = resolve_library_details(self.origin.setup, table_name=FOOTPRINTS.table_name)
        plan.expect(self.tables.inputs)
        self.kicad = kicad or self.origin.setup.version.major

    def comes_with_kicad(self, library: str, name: str) -> bool:
        """Whether everybody who has KiCad has this footprint already."""
        stock = stock_libraries(self.kicad) or stock_libraries(OLDEST_SUPPORTED)
        row = self.tables.rows.get(library)
        original = kicads_own(self.origin.setup, FOOTPRINTS, library, row) if library else None
        return (
            stock is not None
            and original is not None
            and stock.releases_with(FOOTPRINTS.stock, original, name) is not None
        )

    def find(self, library: str, name: str) -> Path | None:
        """The file of a footprint, or None if it isn't here. Only its exact name counts."""
        files = (folder / f"{name}.kicad_mod" for folder in self._folders(library))
        return next((file for file in files if file.is_file()), None)

    def _folders(self, library: str) -> Iterator[Path]:
        """Where a footprint library can be, the best place first.

        A project says so itself, or has kt's copy of the library. In a vault, and in what
        converters write, the footprints are beside the symbols, or one folder up. Part
        websites offer loose files, or a folder with this name. The user's own list comes last.
        """
        known = self.tables.libraries
        if library and self.origin.in_project:
            rows = [known.get(name) for name in (library, TERRARIUM_LIBRARY_PREFIX + library)]
            yield from (row.path for row in rows if row and row.entry.scope == "project")
        name = library or self.library.nickname
        for folder in (self.folder, self.folder.parent):
            yield folder / f"{name}.pretty"
            yield folder / name
        yield self.folder
        if not library:
            yield self.folder / "footprints.pretty"
        if library in known:
            yield known[library].path


def _alike(first: str, second: str) -> bool:
    """Whether two files say the same, whatever their line endings."""
    return first.replace("\r\n", "\n") == second.replace("\r\n", "\n")


class Companions:
    """Brings the footprints of copied symbols into one library at their new place.

    ``nickname`` is what this library is called there, and ``folder`` is its ``.pretty``
    folder. ``registered`` are the footprint libraries that a project has already, and
    ``way_out`` says what helps if another footprint has the name. ``found`` says for each
    symbol what became of its footprint.
    """

    def __init__(
        self,
        nickname: str,
        folder: Path,
        finder: FootprintFinder,
        models: ModelCopies,
        plan: OperationPlan,
        *,
        registered: Mapping[str, Path] | None = None,
        way_out: str = "rename one of the two, or delete the one that nothing needs",
    ) -> None:
        self.nickname = nickname
        self.folder = folder
        self.finder = finder
        self.models = models
        self.plan = plan
        self.registered = registered or {}
        self.way_out = way_out
        self.found: list[Companion] = []
        self._texts: dict[Path, str] = {}

    @property
    def needed(self) -> bool:
        """Whether the library has a footprint for one of the symbols."""
        names = (item.name for item in self.found if item.state is State.COPIED)
        return any(name.partition(":")[0] == self.nickname for name in names)

    @property
    def changed(self) -> bool:
        """Whether the library gets a new footprint, or another text for one."""
        return bool(self._texts)

    def bring(
        self, symbol: str, definition: SymbolDefinition, held: SymbolDefinition | None
    ) -> SymbolDefinition:
        """The symbol as it goes into its new library, with its footprint beside it.

        ``held`` is what that library has under this name. It can have the footprint already,
        from a computer where it could still be found.
        """
        asked = own_footprint(definition)
        named = _named(asked)
        if named is None:
            return definition
        library, name = named
        new = f"{self.nickname}:{name}"
        here = asking_for(definition, new)
        if held is not None and self._sealed(held, definition):
            self.found.append(Companion(symbol, asked, State.COPIED, own_footprint(held)))
            return held
        if self.finder.comes_with_kicad(library, name):
            self.found.append(Companion(symbol, asked, State.KICADS, asked))
            return definition
        file = self.finder.find(library, name)
        if file is not None:
            self.found.append(self._copy(file, Companion(symbol, asked, State.COPIED, new)))
            return here
        if held is not None and held.same_as(here):
            there = (self.folder / f"{name}.kicad_mod").is_file()
            state = State.COPIED if there else State.MISSING
            self.found.append(Companion(symbol, asked, state, new))
            return here
        self.found.append(Companion(symbol, asked, State.MISSING, asked))
        return definition

    def _sealed(self, held: SymbolDefinition, definition: SymbolDefinition) -> bool:
        """Whether the project has this very symbol, and its footprint in another library.

        ``seal`` keeps the libraries of footprints apart as they were before.
        """
        library, _colon, name = own_footprint(held).partition(":")
        return (
            library != self.nickname
            and library in self.registered
            and (self.registered[library] / f"{name}.kicad_mod").is_file()
            and same_part(held, definition)
        )

    def _copy(self, file: Path, footprint: Companion) -> Companion:
        """Get one footprint ready, and say what becomes of its 3D models."""
        paths: dict[str, str] = {}

        def portable(model: str) -> str:
            paths[model] = self.models.portable_path(model, beside=file.parent, group=self.nickname)
            return paths[model]

        original = self.plan.read_text(file)
        try:
            text = rewrite_model_paths(original, portable)
        except SExprError as error:
            raise WorkflowError(f"cannot read the footprint {file}: {error}") from error
        self._put(self.folder / file.name, original, text, file)
        missing = tuple(old for old in paths if old in self.models.missing)
        found = [new for old, new in paths.items() if old not in missing]
        kicads = [path for path in found if is_stock_model_path(path)]
        return replace(
            footprint,
            models=tuple(path for path in found if path not in kicads),
            kicad_models=tuple(path for path in kicads if self.models.comes_with_kicad(path)),
            missing_models=missing,
        )

    def _put(self, place: Path, original: str, text: str, file: Path) -> None:
        """Remember a footprint for its new place, unless it is there already.

        One that is there word for word as at its source came without its 3D models, so it
        gets the new paths. Any other text is another footprint.
        """
        others = [*self.plan.list_folder(self.folder, "*.kicad_mod"), *self._texts]
        twin = next((path for path in others if are_twins(path.name, place.name)), None)
        before = self._texts.get(place)
        if before is None and place.is_file():
            before = self.plan.read_text(place)
        if twin or not (before is None or _alike(before, text) or _alike(before, original)):
            raise WorkflowError(
                f"{twin or place} is another footprint than {file}; {self.way_out}, and try again"
            )
        if before is None or not _alike(before, text):
            self._texts[place] = text

    def write(self) -> None:
        """Plan the new footprints and their 3D models."""
        for place, text in self._texts.items():
            self.plan.write(place, text, f"bring the footprint {place.stem} along")
        self.models.write()

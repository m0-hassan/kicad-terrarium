"""What a symbol brings along when it is copied: its footprint and the 3D models of that.

A symbol only has the name of its footprint. kt finds the file behind the name and copies it
into the footprint library with the same name as the symbol library that the symbol goes into.
The copied symbol then asks for it there, and nothing else in the symbol changes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from enum import Enum
from functools import cached_property
from pathlib import Path

from kicad_terrarium.core.definitions import (
    asking_for,
    footprint_name,
    own_footprint,
    same_part,
    stands_alone,
)
from kicad_terrarium.core.discover import placed_symbols
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.footprints import (
    is_embedded_model_path,
    is_stock_model_path,
    model_words,
    pad_names,
    read_footprint,
    rewrite_model_paths,
    same_footprint,
)
from kicad_terrarium.core.formats import BOARD_VERSIONS, kicad_needed, read_module
from kicad_terrarium.core.installed import edited_parts, kicads_own
from kicad_terrarium.core.io import OperationPlan, read_utf8
from kicad_terrarium.core.kicad import OLDEST_SUPPORTED, find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS
from kicad_terrarium.core.library import LibrarySource
from kicad_terrarium.core.model_files import StockModel
from kicad_terrarium.core.portable import are_twins, existing_spelling
from kicad_terrarium.core.project import project_files, read_sheet_tree, root_sheet_of
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.seal_models import ModelCopies, Origin, SealedModels
from kicad_terrarium.core.sexpr import Node, SExprError, apply_replacements
from kicad_terrarium.core.sources import WorkflowError
from kicad_terrarium.core.stock import stock_libraries
from kicad_terrarium.core.tables import validate_library_nickname

FindFootprint = Callable[[str, str], Path | None]


class State(str, Enum):
    """What became of the footprint of a copied symbol. ``NONE`` if the symbol names none."""

    COPIED = "copied"
    KICADS = "kicad"
    MISSING = "missing"
    NONE = "none"


@dataclass(frozen=True)
class Companion:
    """The footprint of one copied symbol, which asks for ``name`` afterwards.

    ``asked`` is what the symbol asked for before. ``in_design`` is what its project gives it
    everywhere, if that is something else. ``models`` are the paths to the 3D models that came
    along, as the footprint has them now. ``kicad_models`` come with KiCad, and
    ``missing_models`` lead to no file here.
    """

    symbol: str
    asked: str
    state: State
    name: str
    models: tuple[str, ...] = ()
    kicad_models: tuple[str, ...] = ()
    missing_models: tuple[str, ...] = ()
    in_design: str = ""

    @property
    def is_from_design(self) -> bool:
        """Whether the symbol asks for what its project uses, and not for what it named."""
        return footprint_name(self.in_design) == footprint_name(self.name) != ""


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
        for project_file in project_files(place):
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
        files = (library.files[0].absolute(), library.files[0].resolve())
        self.library = library
        self.path = files[1].parent if library.unpacked else files[1]
        folders = (file.parent.parent if library.unpacked else file.parent for file in files)
        self.places = tuple(dict.fromkeys(folders))
        project = _project_around(self.places[-1])
        self.sheet = library.used_in or (root_sheet_of(project) if project is not None else None)
        setup = find_setup(self.sheet or self.places[-1] / "none.kicad_sch")
        self.origin = Origin(setup, in_project=self.sheet is not None)
        self.tables = resolve_library_details(setup, table_name=FOOTPRINTS.table_name)
        plan.expect(self.tables.inputs)
        self.kicad = kicad or setup.version.major
        self.names = self._names()
        self.inside = library.used_in is None and self.path.is_relative_to(setup.project_dir)

    def _names(self) -> set[str]:
        """What the project calls the library, or nothing if it isn't part of the project.

        It can be a vault that only lies somewhere below the project's folder.
        """
        setup = self.origin.setup
        if self.library.used_in is not None:
            return {self.library.nickname}
        if self.sheet is None:
            return set()
        rows = resolve_library_details(setup, table_name=SYMBOLS.table_name).libraries
        names = {name for name, row in rows.items() if row.path.resolve() == self.path}
        folder = existing_spelling(setup.project_dir, setup.project_dir / "library")
        return names or ({self.library.nickname} if self.path.is_relative_to(folder) else set())

    @cached_property
    def _in_design(self) -> dict[str, set[str]]:
        """Which footprints the project gives the symbols of this library."""
        found: dict[str, set[str]] = {}
        if self.sheet is not None and self.names and self.sheet.is_file():
            for sheet in read_sheet_tree(self.sheet).sheets:
                for item in placed_symbols(read_utf8(sheet)):
                    if item.footprint and item.symbol_id.library in self.names:
                        found.setdefault(item.symbol_id.name, set()).add(item.footprint)
        return found

    def in_design(self, symbol: str) -> str:
        """The footprint that the project gives a symbol wherever it places it, or nothing."""
        used = self._in_design.get(symbol, set())
        named = _named(next(iter(used))) if len(used) == 1 else None
        return ":".join(named) if named else ""

    def from_design(self, symbol: str, asked: str) -> str:
        """The footprint of the design, if a copy of the symbol has to ask for that one.

        Otherwise the one that somebody drew for this part would stay behind. One that comes
        with KiCad is no part of the symbol, and everybody has it. One that the symbol names
        itself comes first, unless KiCad has that one or it isn't here.
        """
        used, named = _named(self.in_design(symbol)), _named(asked)
        if used is None or self.comes_with_kicad(self.first_name(used[0]), used[1]):
            return ""
        if named is not None:
            has_its_own = not self.comes_with_kicad(*named) and self.find(*named) is not None
            if has_its_own or self.find(*used) is None:
                return ""
        return ":".join(used)

    def first_name(self, library: str) -> str:
        """What a library was called before kt sealed it."""
        return self.origin.setup.original(library)

    def is_copy(self, library: str) -> bool:
        """Whether a library's name is one that kt gives a copy."""
        return self.first_name(library) != library

    def comes_with_kicad(self, library: str, name: str) -> bool:
        """Whether everybody who has KiCad has this footprint already, and has the same one."""
        return self.kicads_library(library, name) is not None

    def kicads_library(self, library: str, name: str) -> str | None:
        """What KiCad calls the library of a footprint that comes with it.

        A project can have another name for it, which means nothing anywhere else.
        """
        stock = stock_libraries(self.kicad) or stock_libraries(OLDEST_SUPPORTED)
        row = self.tables.rows.get(library)
        original = kicads_own(self.origin.setup, FOOTPRINTS, library, row) if library else None
        if stock is None or original is None:
            return None
        if stock.releases_with(FOOTPRINTS.stock, original, name) is None:
            return None
        wanted = {library: {name}}
        edited = edited_parts(self.origin.setup, FOOTPRINTS, self.tables, wanted, stock, ())
        return None if edited else original

    def find(self, library: str, name: str) -> Path | None:
        """The file of a footprint, or None if it isn't here. Only its exact name counts."""
        files = (folder / f"{name}.kicad_mod" for folder in self._folders(library))
        return next((file for file in files if file.is_file()), None)

    def _folders(self, library: str) -> Iterator[Path]:
        """Where a footprint library can be, the best place first.

        A project says so itself. In a vault, and in what converters write, the footprints are
        beside the symbols, or one folder up. Part websites offer loose files, or a folder with
        this name. Then comes the user's own list. kt's copy of a library is what the project
        uses, but it can be older than the original. So it only comes first for a symbol of the
        project's own.
        """
        known = self.tables.libraries if library else {}
        copy = known.get(self.origin.setup.prefix + library) if self.names else None
        registered = known.get(library)
        if registered and registered.entry.scope == "project" and self.names:
            yield registered.path
        if copy and self.inside:
            yield copy.path
        name = library or self.library.nickname
        for place in self.places:
            for folder in (place, place.parent):
                yield folder / f"{name}.pretty"
                yield folder / name
            yield place
            if not library:
                yield place / "footprints.pretty"
        if registered:
            yield registered.path
        if copy:
            yield copy.path


@dataclass(frozen=True)
class Preview:
    """What would come along with a symbol that nobody has copied yet.

    ``pads`` counts each number once, like the pins of a symbol. It is None if there is no
    file to count in. ``model`` says the same about the 3D model as ``footprint`` about the
    footprint.
    """

    footprint: State
    name: str = ""
    pads: int | None = None
    model: State = State.NONE


class Previews:
    """Looks up what the symbols of one library would bring along, one symbol at a time."""

    def __init__(self, library: LibrarySource) -> None:
        plan = OperationPlan(library.files[0].parent)
        self.finder = FootprintFinder(library, plan)
        self.models = SealedModels(self.finder.origin, plan, self.finder.kicad)

    def look(self, symbol: str, asked: str) -> Preview:
        """What is behind the footprint that a symbol or its parent asks for."""
        named = _named(self.finder.from_design(symbol, asked) or asked)
        if named is None:
            return Preview(State.NONE)
        library, name = named
        if self.finder.comes_with_kicad(library, name):
            known = self.finder.tables.libraries.get(library)
            if known is None:
                return Preview(State.KICADS, name, None, State.KICADS)
            return self._read(State.KICADS, known.path / f"{name}.kicad_mod")
        file = self.finder.find(library, name)
        return Preview(State.MISSING, name) if file is None else self._read(State.COPIED, file)

    def _read(self, state: State, file: Path) -> Preview:
        footprint = read_footprint(read_utf8(file))
        model = self._model(footprint, file.parent)
        return Preview(state, file.stem, len(pad_names(footprint)), model)

    def _model(self, footprint: Node, beside: Path) -> State:
        """What would become of the 3D models. One that isn't here matters more than the others.

        KiCad 11 can draw a body itself, which is a model without a file.
        """
        models = [word.text for word in model_words(footprint)]
        if any(self.models.is_lost(model, beside) for model in models):
            return State.MISSING
        kicads = [self.models.kicads_own(model, beside) for model in models]
        if None in kicads or len(models) < len(footprint.all("model")):
            return State.COPIED
        classes = {self.models.stock.classify(model) for model in kicads if model is not None}
        return State.KICADS if classes - {StockModel.NAMED} else State.NONE


def _alike(first: str, second: str) -> bool:
    """Whether two files say the same, whatever their line endings."""
    return first.replace("\r\n", "\n") == second.replace("\r\n", "\n")


class Companions:
    """Brings the footprints of copied symbols into one library at their new place.

    ``nickname`` is what this library is called there, ``folder`` is its ``.pretty`` folder, and
    ``kicad`` the version that has to read it. ``at_home`` finds the footprints that the symbols
    there ask for already, ``is_kicads`` says whether a library name means KiCad's own there, and
    ``is_copy`` whether it is one that kt gives a copy there.
    ``way_out`` says what helps if another footprint has the name, and
    ``newer_first`` what helps if a part needs a newer version. ``found`` says for each symbol
    what became of its footprint.
    """

    def __init__(
        self,
        nickname: str,
        folder: Path,
        finder: FootprintFinder,
        models: ModelCopies,
        plan: OperationPlan,
        *,
        kicad: int,
        at_home: FindFootprint,
        is_kicads: Callable[[str], bool] = lambda _library: True,
        is_copy: Callable[[str], bool] | None = None,
        way_out: str = "rename one of the two, or delete the one that nothing needs",
        newer_first: str = "",
    ) -> None:
        self.nickname = nickname
        self.folder = folder
        self.finder = finder
        self.models = models
        self.plan = plan
        self.kicad = kicad
        self.at_home = at_home
        self.is_kicads = is_kicads
        self.is_copy = is_copy or finder.is_copy
        self.way_out = way_out
        self.newer_first = newer_first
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
        self,
        symbol: str,
        definition: SymbolDefinition,
        held: SymbolDefinition | None,
        chosen: str = "",
    ) -> SymbolDefinition:
        """The symbol as it goes into its new library, with its footprint beside it.

        ``held`` is what that library has under this name. It can have the footprint already,
        from a computer where it could still be found. ``chosen`` is the footprint of the design
        that the copy has to ask for, whatever the symbol names.
        """
        asked = own_footprint(definition)
        wanted = asking_for(definition, chosen) if chosen else definition
        named = _named(own_footprint(wanted))
        if named is None:
            if asked not in {"", "~"} or stands_alone(definition):
                self.found.append(Companion(symbol, asked, State.NONE, ""))
            return definition
        library, name = named
        kicads = self.finder.kicads_library(library, name)
        if kicads is not None and not self.is_kicads(kicads):
            kicads = None
        file = self.finder.find(library, name) if kicads is None else None
        elsewhere = self._elsewhere(held, wanted)
        if held is not None and elsewhere is not None:
            text = self.plan.read_text(elsewhere)
            if file is not None:
                self._compare(elsewhere, text, file)
            brought = Companion(symbol, asked, State.COPIED, own_footprint(held))
            self.found.append(self._with_models(brought, text, elsewhere))
            return held
        if kicads is not None:
            there = f"{kicads}:{name}"
            self.found.append(Companion(symbol, asked, State.KICADS, there))
            return definition if there == asked else asking_for(definition, there)
        new = f"{self.nickname}:{name}"
        here = asking_for(wanted, new)
        if file is not None:
            self.found.append(self._copy(file, Companion(symbol, asked, State.COPIED, new)))
            return here
        if held is not None and (held.same_as(here) or self.came_without(held, wanted)):
            there = own_footprint(held)
            is_here = there == new and (self.folder / f"{name}.kicad_mod").is_file()
            state = State.COPIED if is_here else State.MISSING
            self.found.append(Companion(symbol, asked, state, there))
            return held
        self.found.append(Companion(symbol, asked, State.MISSING, chosen or asked))
        return definition

    def note_design(self, symbol: str) -> None:
        """Remember what the project uses for a copied symbol, if the symbol named another one."""
        used = self.finder.in_design(symbol)
        for number, item in enumerate(self.found):
            asked = _named(item.asked) or ("", "")
            if used and item.symbol == symbol and used != ":".join(asked):
                library, _colon, name = used.partition(":")
                if (self.finder.first_name(library), name) != asked:
                    self.found[number] = replace(item, in_design=used)

    def came_without(self, held: SymbolDefinition, original: SymbolDefinition) -> bool:
        """Whether a symbol is there already, but its footprint isn't.

        It can still ask for the footprint where the original does, or in a copy of kt's that
        the project doesn't have any more.
        """
        if held.same_as(original):
            return True
        named = _named(own_footprint(held))
        return (
            named is not None
            and self.is_copy(named[0])
            and same_part(held, original)
            and self.at_home(*named) is None
        )

    def _elsewhere(self, held: SymbolDefinition | None, wanted: SymbolDefinition) -> Path | None:
        """The footprint of the very same symbol, if it has one in another library there.

        ``seal`` keeps the libraries of footprints apart as they were before, and so do many
        people in their own collection.
        """
        named = _named(own_footprint(held)) if held is not None else None
        if held is None or named is None or named[0] == self.nickname:
            return None
        return self.at_home(*named) if same_part(held, wanted) else None

    def _copy(self, file: Path, footprint: Companion) -> Companion:
        """Get one footprint ready, and say what becomes of its 3D models."""
        original = self.plan.read_text(file)
        place = self.folder / file.name
        try:
            _module, version = read_module(original)
        except SExprError as error:
            raise WorkflowError(f"cannot read the footprint {file}: {error}") from error
        self.refuse_newer(file.name, kicad_needed(version, BOARD_VERSIONS))
        others = [*self.plan.list_folder(self.folder, "*.kicad_mod"), *self._texts]
        twin = next((path for path in others if are_twins(path.name, place.name)), None)
        if twin is not None:
            raise self._conflict(twin, file, "is another footprint")
        before = self._texts.get(place)
        if before is None and place.is_file():
            before = self.plan.read_text(place)
        if before is None:
            text = rewrite_model_paths(original, lambda model: self._path_for(model, file))
        else:
            text = self._compare(place, before, file, repair=True)
        if before is None or not _alike(before, text):
            self._texts[place] = text
        return self._with_models(footprint, text, place)

    def refuse_newer(self, part: str, needed: int) -> None:
        """Raise for a part that the KiCad at the new place can't read."""
        if needed > self.kicad:
            advice = f"; {self.newer_first.format(kicad=needed)}" if self.newer_first else ""
            raise WorkflowError(
                f"{part} needs KiCad {needed}, and KiCad {self.kicad} couldn't open the library "
                f"{self.nickname} any more with it{advice}"
            )

    def _path_for(self, model: str, file: Path) -> str:
        return self.models.portable_path(model, beside=file.parent, group=self.nickname)

    def _conflict(self, place: Path, file: Path, what: str) -> WorkflowError:
        return WorkflowError(f"{place} {what} than {file}; {self.way_out}, and try again")

    def _compare(self, place: Path, before: str, file: Path, *, repair: bool = False) -> str:
        """The footprint that is there already, now that it comes from its source again.

        It stays as it is. With ``repair``, it gets the 3D models that it couldn't bring along
        the first time. Raises if the source has another footprint, or another 3D model for it.
        """
        original = self.plan.read_text(file)
        if not same_footprint(before, original):
            raise self._conflict(place, file, "is another footprint")
        repaired = []
        both = zip(
            model_words(read_footprint(before)), model_words(read_footprint(original)), strict=True
        )
        for there, source in both:
            kept = self.models.content_at_home(there.text, place.parent)
            if kept is None and repair:
                path = self._path_for(source.text, file)
                if source.text not in self.models.missing:
                    repaired.append(there.replaced_by(path))
            elif kept is not None:
                model = self.models.content_at_source(source.text, file.parent)
                if model not in {None, kept}:
                    raise self._conflict(place, file, "has another 3D model")
        return apply_replacements(before, repaired)

    def _with_models(self, footprint: Companion, text: str, place: Path) -> Companion:
        """The same with the 3D models that the footprint has at its new place."""
        paths = [word.text for word in model_words(read_footprint(text))]
        kicads = [path for path in paths if is_stock_model_path(path)]
        missing = [
            path
            for path in paths
            if path not in kicads
            and not is_embedded_model_path(path)
            and self.models.content_at_home(path, place.parent) is None
        ]
        return replace(
            footprint,
            models=tuple(path for path in paths if path not in {*kicads, *missing}),
            kicad_models=tuple(path for path in kicads if self.models.comes_with_kicad(path)),
            missing_models=tuple(missing),
        )

    def write(self) -> None:
        """Plan the new footprints and their 3D models."""
        for place, text in self._texts.items():
            self.plan.write(place, text, f"bring the footprint {place.stem} along")
        self.models.write()

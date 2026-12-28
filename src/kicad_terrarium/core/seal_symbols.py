"""The symbol half of ``kt seal``: libraries, their table, and the sheets' links to them."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from contextlib import suppress
from pathlib import Path

from kicad_terrarium.core.definitions import (
    asking_for,
    default_footprint,
    own_footprint,
    same_part,
)
from kicad_terrarium.core.discover import find_lib_ids
from kicad_terrarium.core.extract import (
    FormatVersionError,
    SymbolConflictError,
    SymbolDefinition,
    assemble_library,
    extends_closure,
    merge_symbols,
    pluck_symbols,
    shared_version,
)
from kicad_terrarium.core.formats import check_part, unsupported_feature
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.kinds import SYMBOLS
from kicad_terrarium.core.library import registered_library, source_definitions
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.matching import shortened
from kicad_terrarium.core.models import SymbolId, by_library
from kicad_terrarium.core.neighbours import Neighbours
from kicad_terrarium.core.recover import RecoveryError, SymbolCopies
from kicad_terrarium.core.repoint import (
    CacheConflictError,
    repoint_default_footprints,
    repoint_libraries,
)
from kicad_terrarium.core.sexpr import SExprError
from kicad_terrarium.core.sources import (
    SealedLibrary,
    SealGroup,
    SourceCase,
    SourceTables,
    UsedLibrary,
    WorkflowError,
    plan_sources,
    refuse_shared_change,
)
from kicad_terrarium.core.stock import StockLibraries
from kicad_terrarium.core.tables import validate_library_nickname

Definitions = Mapping[str, SymbolDefinition]


def refuse_unsupported(definitions: Definitions, action: str) -> None:
    """Raise when a library with these symbols in it wouldn't work in KiCad."""
    for name, definition in definitions.items():
        try:
            check_part(definition.block)
        except SExprError as error:
            place = definition.origin or "the schematic"
            raise WorkflowError(f"cannot {action} {name} from {place}: {error}") from error
        feature = unsupported_feature(definition.block)
        if feature is not None:
            raise WorkflowError(f"{name} uses {feature}, which kt can't {action} safely yet")


def used_symbols(sheets: Mapping[Path, str]) -> list[str]:
    """The IDs of the placed symbols, once kt is sure that it understands each sheet.

    One that names no library stays as it is. KiCad draws it from the sheet on every computer.
    """
    ids: list[str] = []
    for sheet, text in sheets.items():
        feature = unsupported_feature(text)
        if feature is not None:
            raise WorkflowError(f"{sheet.name} uses {feature}, which kt can't seal safely yet")
        ids += [name for name in find_lib_ids(text) if ":" in name]
    for value in ids:
        try:
            validate_library_nickname(SymbolId.parse(value).library)
        except ValueError as error:
            raise WorkflowError(str(error)) from error
    return ids


def _asked_for(name: str, wanted: Mapping[str, set[str]]) -> list[str]:
    """The IDs of a symbol, from every library that the project takes it from."""
    return sorted(f"{library}:{name}" for library, names in wanted.items() if name in names)


class SymbolSeal:
    """Everything about a project's symbols that ``kt seal`` changes, step by step.

    ``wanted`` has the names of the used symbols by library, without those in ``left``, which stay
    as they are. An earlier plan found them ``lost``, for the reason that is given there. This one
    adds more. With ``stock``, the libraries that KiCad itself ships stay outside. ``name_after``
    says what a footprint is called after the seal, and ``is_nowhere`` whether its library is
    neither here nor in KiCad. ``neighbours`` has what other projects in the folder use.
    """

    def __init__(
        self,
        sheets: Mapping[Path, str],
        used: Collection[str],
        plan: OperationPlan,
        setup: KicadSetup,
        stock: StockLibraries | None,
        lost: Mapping[str, str],
        name_after: Callable[[str], str],
        is_nowhere: Callable[[str], bool],
        neighbours: Neighbours,
    ) -> None:
        self.sheets = sheets
        self.lost, self.left = dict(lost), dict(lost)
        self.wanted = by_library(symbol for symbol in used if symbol not in self.left)
        self.plan = plan
        self.name_after = name_after
        self.is_nowhere = is_nowhere
        self.neighbours = neighbours
        self.tables = SourceTables(SYMBOLS, setup, plan)
        needed = {*neighbours.symbols, *by_library(self.left)}
        needed |= self.wanted.keys() if neighbours.unknown else set()
        self.sources = plan_sources(self.tables, self.wanted, stock, sheets.values(), (), needed)
        self.copies = SymbolCopies(sheets)
        self.asked: dict[str, str] = {}

    def write_libraries(self) -> list[SealedLibrary]:
        """Plan every library that the project needs inside, the user's own ones first."""
        libraries = [self._keep(used) for used in self.sources.owned]
        return libraries + [self._build(group) for group in self.sources.groups.values()]

    def _keep(self, used: UsedLibrary) -> SealedLibrary:
        """Keep a user's library where it is, and only bring in the used symbols it lacks."""
        assert used.path is not None
        wanted = self.wanted[used.nickname]
        definitions = self._read(used.nickname, used.path)
        own = self._from_sheets(wanted, definitions, {used.nickname: wanted})
        added = {name: item for name, item in own.items() if name not in definitions}
        if added:
            try:
                self._add(used.nickname, used.path, added)
            except (FormatVersionError, WorkflowError) as error:
                self.lost |= {f"{used.nickname}:{name}": str(error) for name in added}
        everything = {**definitions, **added}
        here = self._complete(used.nickname, wanted, everything, f"looked in {used.path}")
        refuse_unsupported(pluck_symbols(everything, here)[0], "seal")
        return SealedLibrary(
            SYMBOLS,
            used.nickname,
            len(wanted),
            len(everything),
            bool(added) or used.nickname in self.sources.table.rows,
            (used.nickname,),
            recovered=tuple(f"{used.nickname}:{name}" for name in added),
            registered=used.path if used.case is SourceCase.UNREGISTERED else None,
            stays=True,
        )

    def _add(self, nickname: str, library: Path, added: Definitions) -> None:
        """Give a library that the user keeps in the project the used symbols it lacks."""
        if library.is_dir():
            raise WorkflowError(
                f"{library} doesn't have it and is an unpacked library, which kt can't add to. In "
                "KiCad, choose Edit with Symbol Editor on a part that uses it, save the symbol to "
                "this library with File > Save Copy As..., and seal again"
            )
        refuse_shared_change(library, self.tables.other_users(library, ignoring={nickname}))
        text = merge_symbols(self.plan.read_text(library), added, library)
        self.plan.write(library, text, f"add what {nickname} lacks")

    def _complete(
        self, nickname: str, names: Collection[str], available: Definitions, whereabouts: str
    ) -> set[str]:
        """The symbols that are here with everything they are derived from. The others are lost.

        ``whereabouts`` says where kt looked for them.
        """
        if not pluck_symbols(available, set(names))[1]:
            return set(names)
        absent = {name: pluck_symbols(available, {name})[1] for name in names}
        for name, lacks in absent.items():
            if name in lacks:
                reason = f"{whereabouts}; the sheets have no copy of it either"
            elif lacks:
                parents = ", ".join(sorted(lacks))
                reason = f"it is derived from {parents}, which is missing; {whereabouts}"
            else:
                continue
            self.lost.setdefault(f"{nickname}:{name}", reason)
        return {name for name, lacks in absent.items() if not lacks}

    def _build(self, group: SealGroup) -> SealedLibrary:
        """Build a library of kt's own with exactly the symbols that the project uses.

        Another project in the folder keeps those that it uses, and a missing sheet all.
        """
        exists = group.destination.exists()
        current = self._read(group.nickname, group.destination) if exists else {}
        pools = {
            member.nickname: self._read(member.nickname, member.path) if member.path else {}
            for member in group.members
        }
        chosen, recovered, different = self._choose(group, current, pools)
        chosen |= self._for_neighbours(group.nickname, chosen, current)
        refuse_unsupported(chosen, "seal")
        for member in group.members:
            for name in self.wanted[member.nickname]:
                self.asked[f"{member.nickname}:{name}"] = default_footprint(chosen, name) or ""
        if recovered:
            self.sources.offer(group.nickname)
        rebuilt = current.keys() != chosen.keys() or any(
            not current[name].same_as(definition) for name, definition in chosen.items()
        )
        if rebuilt:
            group.refuse_change()
            text = assemble_library(chosen)
            self.plan.write(group.destination, text, f"seal {group.nickname}")
        renamed = any(self.sources.renamed.get(name) == group.nickname for name in group.sources)
        replaced = (
            name
            for name, item in chosen.items()
            if name in current and not same_part(current[name], item)
        )
        return SealedLibrary(
            SYMBOLS,
            group.nickname,
            len(set().union(*(self.wanted[member.nickname] for member in group.members))),
            len(chosen),
            rebuilt or renamed,
            group.sources,
            origins=group.origins,
            dropped=tuple(sorted(group.dropped)),
            edited=tuple(group.edited),
            recovered=tuple(recovered),
            different=tuple(different),
            removed=tuple(sorted(set(current) - set(chosen))),
            replaced=tuple(sorted(replaced)),
        )

    def _for_neighbours(
        self, library: str, chosen: Definitions, current: Definitions
    ) -> dict[str, SymbolDefinition]:
        """What else a library of kt's own has to keep, for others or for a missing sheet."""
        used = self.neighbours.symbols.get(library, set()) & current.keys()
        needed = current if self.neighbours.unknown else pluck_symbols(current, used)[0]
        shared = needed.keys() & chosen.keys()
        changed = [name for name in shared if not same_part(chosen[name], needed[name])]
        self.neighbours.refuse_change(library, changed)
        kept = current if self.neighbours.keeps_copies else needed
        return {name: item for name, item in kept.items() if name not in chosen}

    def _choose(
        self, group: SealGroup, current: Definitions, pools: Mapping[str, Definitions]
    ) -> tuple[dict[str, SymbolDefinition], list[str], list[str]]:
        """Take each used symbol from the library that was asked for it.

        The other sources of the group only fill gaps, and the sheets' own copies only those
        that are left then. Their IDs are the second result. The third are KiCad's own symbols
        that the design has in an older version. One that nobody has is lost. When two libraries
        are both asked for one name and define it differently, neither is right for every
        placement, so nothing is chosen. The library that a footprint is in makes no such
        difference: the project's own copy keeps the one that it names, as long as the project has
        it.
        """
        wanted = {member.nickname: self.wanted[member.nickname] for member in group.members}
        chosen: dict[str, SymbolDefinition] = {}
        recovered: list[str] = []
        outdated: list[str] = []
        clashes: set[str] = set()
        for member in group.members:
            available = dict(pools[member.nickname])
            for other in (current, *pools.values()):
                available = {**other, **available}
            names = wanted[member.nickname]
            unlike = self._unlike(member.nickname, names - pools[member.nickname].keys(), available)
            for name in unlike.keys() - current.keys():
                del available[name]
            lost = unlike.keys() & current.keys()
            self.lost |= {f"{member.nickname}:{name}": unlike[name] for name in lost}
            own = {} if member.switched_off else self._from_sheets(names - lost, available, wanted)
            available |= own
            here = self._complete(member.nickname, names - lost, available, group.whereabouts)
            if member.switched_off and here != names:
                raise WorkflowError(
                    f"{', '.join(group.sources)}: cannot seal missing definition(s): "
                    f"{', '.join(sorted(names - here))}; {group.whereabouts}"
                )
            older = {}
            if self.tables.installed.original(member.nickname) is not None:
                asked = {name: _asked_for(name, wanted) for name in here - own.keys()}
                older = self._older(member.nickname, asked, available, current)
            needed, _none = pluck_symbols({**available, **older}, here)
            recovered += [f"{member.nickname}:{name}" for name in own]
            outdated += [f"{member.nickname}:{name}" for name in older]
            for name, found in needed.items():
                definition = self._for_project(found, current.get(name))
                if not same_part(chosen.setdefault(name, definition), definition):
                    clashes.add(name)
        if clashes:
            raise SymbolConflictError(
                f"{' and '.join(group.sources)} define {', '.join(sorted(clashes))} differently, "
                "and the project uses both. In KiCad, use Edit > Change Symbols... to move every "
                "placement to one of them, save, and seal again"
            )
        everything = {name for names in wanted.values() for name in names}
        ordered, _ = extends_closure(everything, {name: d.block for name, d in chosen.items()})
        return {name: chosen[name] for name in ordered}, recovered, outdated

    def _unlike(
        self, nickname: str, gaps: Collection[str], available: Definitions
    ) -> dict[str, str]:
        """The symbols that this library lacks, and that have other pins elsewhere.

        ``gaps`` are those that it lacks. An update from the other version would take wires off
        their pins. If the project's own copy is that version, they are lost, because it can't have
        both. The result has the reason for that.
        """
        found = {}
        for name in sorted(gaps & available.keys()):
            blocks = [item.block for item in pluck_symbols(available, {name})[0].values()]
            outdated = self.copies.outdated([f"{nickname}:{name}"], blocks)
            if outdated is not None:
                parts = shortened([*outdated.parts])
                found[name] = (
                    f"no library here has it, and the project's own copy has other pins than "
                    f"{parts}. In KiCad, give {parts} that copy with Edit > Change Symbols..., or "
                    "save the symbol under another name, and seal again"
                )
        return found

    def _older(
        self,
        nickname: str,
        asked: Mapping[str, list[str]],
        available: Definitions,
        current: Definitions,
    ) -> dict[str, SymbolDefinition]:
        """The design's versions of KiCad's own symbols that have other pins there by now.

        With KiCad's version, the next update from the library would take wires off their pins.
        One that somebody changed in KiCad's library stays as it is there, and so does one that
        the sheets themselves have in several versions. ``asked`` has the IDs that the design
        has for each symbol. A symbol can be derived from another one, so each version that is
        taken can change what others are.
        """
        found: dict[str, SymbolDefinition] = {}
        while True:
            more: dict[str, SymbolDefinition] = {}
            for name in sorted(asked.keys() - found.keys()):
                needed, missing = pluck_symbols({**available, **found}, {name})
                blocks = [definition.block for definition in needed.values()]
                if (
                    missing
                    or self.copies.outdated(asked[name], blocks) is None
                    or self.tables.installed.was_edited(nickname, name)
                ):
                    continue
                copy = self._as_drawn(asked[name], current.get(name))
                if copy is not None:
                    more[name] = copy
            if not more:
                return found
            found |= more

    def _as_drawn(
        self, symbols: list[str], held: SymbolDefinition | None
    ) -> SymbolDefinition | None:
        """The design's version of a symbol: the project's copy if it fits, or else the sheets'."""
        if held is not None and self.copies.outdated(symbols, [held.block]) is None:
            return held
        with suppress(RecoveryError):
            return self.copies.library_part(symbols)
        return None

    def _for_project(
        self, found: SymbolDefinition, held: SymbolDefinition | None
    ) -> SymbolDefinition:
        """A copied symbol that asks for its footprint by the name that this has after the seal.

        ``held`` is the project's own copy. If it only names another library for the footprint,
        it stays as it is, as long as this project or another one in the folder has that footprint.
        Two projects that share the symbol would change it in turns otherwise.
        """
        asked = own_footprint(found)
        if held is not None and same_part(held, found):
            kept = own_footprint(held)
            library, _colon, name = kept.partition(":")
            is_shared = name in self.neighbours.footprints.get(library, ())
            is_here = is_shared or self.name_after(kept) == kept
            is_ours = library.startswith(TERRARIUM_LIBRARY_PREFIX)
            if is_here and (is_ours or self.is_nowhere(asked)):
                return held
        return asking_for(found, self.name_after(asked)) if asked else found

    def _read(self, nickname: str, library: Path) -> dict[str, SymbolDefinition]:
        """Every definition in a packed file or an unpacked library folder."""
        if library.is_dir():
            self.plan.list_folder(library, "*.kicad_sym")
        return source_definitions(registered_library(nickname, library), self.plan.read_text)

    def _from_sheets(
        self, names: set[str], available: Definitions, wanted: Mapping[str, set[str]]
    ) -> dict[str, SymbolDefinition]:
        """The sheets' own copies of the symbols that no library here has, or not completely.

        ``wanted`` has the names by the libraries that the project takes them from. One whose
        copies can't become one library part is lost. One that only lacks its parent comes last,
        because that can be among the others. If it isn't the symbol of the design with that, its
        own copy is taken as well.
        """
        if not pluck_symbols(available, names)[1]:
            return {}
        found: dict[str, SymbolDefinition] = {}
        for name in sorted(names, key=lambda name: (name in available, name)):
            symbols = _asked_for(name, wanted)
            needed, missing = pluck_symbols({**available, **found}, {name})
            if not missing and (found.keys().isdisjoint(needed) or self._fits(symbols, needed)):
                continue
            try:
                copy = self.copies.library_part(symbols)
            except RecoveryError as error:
                if missing:
                    self.lost |= dict.fromkeys(symbols, f"no library here has it, and {error}")
                continue
            if copy is not None:
                found[name] = copy
        return found

    def _fits(self, symbols: Collection[str], needed: Definitions) -> bool:
        """Whether a symbol and its parents can share a library, and have the design's pins."""
        try:
            shared_version(needed)
        except FormatVersionError:
            return False
        blocks = [definition.block for definition in needed.values()]
        return self.copies.outdated(symbols, blocks) is None

    def write_table(self) -> None:
        self.sources.table.write(self.plan, "register the copied symbol libraries")

    def repointed_sheets(self) -> dict[Path, str]:
        """The sheets with the new names of the symbol libraries.

        Their copies of the sealed symbols change like the ones in the libraries. That comes
        first, because two copies that differ can't get the same name.
        """
        texts: dict[Path, str] = {}
        for sheet, text in self.sheets.items():
            text = repoint_default_footprints(text, self.asked)
            try:
                texts[sheet] = repoint_libraries(text, self.sources.renamed, self.left)
            except CacheConflictError as error:
                raise WorkflowError(
                    f"{sheet.name}: {error}. In KiCad, use Tools > Update Symbols from "
                    "Library..., save, and seal again"
                ) from error
        return texts

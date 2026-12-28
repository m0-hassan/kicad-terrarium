"""The footprint half of ``kt seal``: libraries, 3D models, the board, and its design rules."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from contextlib import suppress
from pathlib import Path

from kicad_terrarium.core.discover import footprint_words
from kicad_terrarium.core.downloads import Downloads
from kicad_terrarium.core.footprints import (
    board_footprint_ids,
    model_words,
    read_footprint,
    repoint_schematic_footprints,
    rewrite_board_assets,
    rewrite_model_paths,
    same_footprint,
)
from kicad_terrarium.core.formats import (
    BOARD_VERSIONS,
    kicad_for_sheets,
    kicad_needed,
    read_module,
)
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.kinds import FOOTPRINTS
from kicad_terrarium.core.managed import first_name
from kicad_terrarium.core.model_files import model_name
from kicad_terrarium.core.models import by_library
from kicad_terrarium.core.naming import (
    OF_THE_BOARD,
    free_name,
    full_names,
    is_made_up,
    loose_footprints,
    name_alone,
    name_in_sheet,
    name_on_board,
    why_unreadable,
)
from kicad_terrarium.core.neighbours import Neighbours
from kicad_terrarium.core.portable import PathError, ProjectFiles
from kicad_terrarium.core.project import component_class_rules, project_file_of
from kicad_terrarium.core.recover import FootprintCopies, RecoveryError
from kicad_terrarium.core.repoint import (
    NewNames,
    RuleError,
    check_component_classes,
    repoint_rules,
)
from kicad_terrarium.core.seal_models import Origin, SealedModels
from kicad_terrarium.core.sexpr import SExprError
from kicad_terrarium.core.sources import (
    SealedLibrary,
    SealGroup,
    SourceCase,
    SourceTables,
    UsedLibrary,
    WorkflowError,
    plan_sources,
)
from kicad_terrarium.core.stock import StockLibraries, stock_libraries


def _used_footprints(sheets: Mapping[Path, str], board: str | None) -> list[str]:
    """The names of the footprints that the sheets and the board use."""
    ids = [word.text for text in sheets.values() for word in footprint_words(text)]
    return ids + (board_footprint_ids(board) if board is not None else [])


def _file_of(folder: Path | None, footprint: str) -> Path | None:
    """The file of a footprint in a library, if both are there."""
    if folder is None or not folder.is_dir():
        return None
    file = folder / f"{footprint}.kicad_mod"
    if not file.resolve().is_relative_to(folder.resolve()):
        raise WorkflowError(f"footprint path escapes its source library: {file}")
    return file if file.is_file() else None


def _refuse_case_twins(wanted: Collection[str], current: Mapping[str, Path]) -> None:
    """Raise for names that are one file on a disk that ignores upper and lower case.

    Writing ``widget.kicad_mod`` over ``Widget.kicad_mod`` keeps the old spelling
    there, and KiCad takes a footprint's name from its file name.
    """
    spelling: dict[str, str] = {}
    for name in [*wanted, *current]:
        twin = spelling.setdefault(name.casefold(), name)
        if twin == name:
            continue
        advice = (
            "rename one of them in its library and update the project"
            if name in wanted
            else f"the project no longer uses {name}, so delete {current[name]} and try again"
        )
        raise WorkflowError(
            f"the footprints {twin} and {name} differ only in upper and lower case, which most "
            f"Mac and Windows disks can't store side by side; {advice}"
        )


class FootprintSeal:
    """Everything about a project's footprints that ``kt seal`` changes, step by step.

    ``wanted`` has the names of the used footprints by library, without those in ``left``, which
    stay as they are. They name no library, or an earlier plan found them ``lost``, for the reason
    that is given there. This one adds more. ``named`` has the full name of each that the design
    names without a library, and ``sheets`` and ``board`` have it already. ``found`` has the files
    in the project's folder or the ``downloads`` that kt took because no library and no board had
    the footprint. With ``stock``, the libraries that KiCad itself ships stay outside.
    ``neighbours`` has what other projects in the folder use.
    """

    def __init__(
        self,
        root: Path,
        sheets: Mapping[Path, str],
        plan: OperationPlan,
        setup: KicadSetup,
        stock: StockLibraries | None,
        lost: Mapping[str, str],
        neighbours: Neighbours,
        downloads: Downloads,
    ) -> None:
        self.plan = plan
        self.neighbours = neighbours
        self.downloads = downloads
        self.project_file = project_file_of(root)
        self.board_file = self.project_file.with_suffix(".kicad_pcb")
        plan.guard(self.board_file)
        self.board = plan.read_text(self.board_file) if self.board_file.is_file() else None
        self.tables = SourceTables(FOOTPRINTS, setup, plan)
        self.lost = dict(lost)
        self.found: dict[str, Path] = {}
        self._loose = loose_footprints(setup.project_dir)
        folders = {name: library.path for name, library in self.tables.visible.libraries.items()}
        try:
            own = free_name(OF_THE_BOARD, {*folders, *self.tables.visible.problems})
            self.named = full_names(
                sheets, self.board, folders, setup.original, self._loose_file, self.lost, own
            )
            self._unnamed = {full for full in self.named.values() if full.startswith(f"{own}:")}
            if self.board is not None:
                self.board = name_on_board(self.board, self.named, own)
            self.sheets = {sheet: name_in_sheet(text, self.named) for sheet, text in sheets.items()}
            used = _used_footprints(self.sheets, self.board)
        except SExprError as error:
            raise WorkflowError(f"cannot read {self.board_file.name}: {error}") from error
        unreadable = {name: reason for name in used if (reason := why_unreadable(name))}
        self.left = unreadable | self.lost
        self._unclear = {name for left in self.left if (name := name_alone(left))}
        self._unclear |= neighbours.without_library
        self.wanted = by_library(name for name in used if name not in self.left)
        self.copies = FootprintCopies(self.board)
        boards = [self.board] if self.board is not None else []
        drifted = self.tables.installed.drifted(self.wanted, self.copies) if stock else {}
        needed = {*neighbours.footprints, *self._maybe_meant(folders), *by_library(self.left)}
        needed |= self.wanted.keys() if neighbours.may_need_more else set()
        self.sources = plan_sources(self.tables, self.wanted, stock, boards, drifted, needed)
        self._kicad = kicad_for_sheets(sheets.values())
        self._stock = stock_libraries(self._kicad)
        self.models = SealedModels(Origin(setup), plan, self._kicad, downloads=downloads)
        self._texts: dict[str, str] = {}
        self._models_on_board: set[str] = set()

    def _loose_file(self, name: str, *, anywhere: bool = True) -> Path | None:
        """The file of a footprint that is in no library, if there is no doubt which one is meant.

        What the project's folder has comes first. ``anywhere`` allows the downloads after that, but
        if there are several different ones in the project, none of theirs would be the right one.
        """
        here = self._loose.get(name, [])
        if not here and anywhere:
            return self.downloads.footprint(name)
        return here[0] if len(here) == 1 else None

    def _arriving(self, name: str) -> dict[str, Path]:
        """What the board gives the user's own libraries under this name, and where that will be.

        The next seal would find it there as a file, so it counts in this one already.
        """
        arriving: dict[str, Path] = {}
        for used in self.sources.owned:
            if used.path is None or name not in self.wanted[used.nickname]:
                continue
            if _file_of(used.path, name) is None:
                with suppress(RecoveryError):
                    text = self.copies.library_part(name, [f"{used.nickname}:{name}"])
                    if text is not None:
                        arriving.setdefault(text, used.path / f"{name}.kicad_mod")
        return arriving

    def _problem_with(self, file: Path) -> str:
        """Why a loose file can't go into a library of the project, or nothing if it can."""
        try:
            needed = kicad_needed(read_module(self.plan.read_text(file))[1], BOARD_VERSIONS)
        except (SExprError, UnicodeError) as error:
            return f"{file} can't be read: {error}"
        if needed <= self._kicad:
            return ""
        return (
            f"{file} needs KiCad {needed}, and KiCad {self._kicad} couldn't open the project's "
            "library any more with it"
        )

    def _maybe_meant(self, folders: Mapping[str, Path]) -> set[str]:
        """The libraries that have a footprint which a part names without saying from where.

        They stay in the table. Without one of them, the next seal would take the other for it.
        """
        return {
            library
            for library, folder in folders.items()
            if any((folder / f"{name}.kicad_mod").is_file() for name in self._unclear)
        }

    def write_libraries(self) -> list[SealedLibrary]:
        """Plan every library that the project needs inside, sorted by name."""
        libraries = [self._keep(used) for used in self.sources.owned]
        libraries += [self._build(group) for group in self.sources.groups.values()]
        return sorted(libraries, key=lambda library: library.nickname)

    def _keep(self, used: UsedLibrary) -> SealedLibrary:
        """Keep a user's library where it is, and only bring in what it lacks and its models."""
        if used.path is None or not used.path.is_dir():
            raise WorkflowError(f"{used.nickname}: project footprint library is not a directory")
        wanted = self.wanted[used.nickname]
        changed = used.nickname in self.sources.table.rows
        recovered: list[str] = []
        added: list[str] = []
        for name in sorted(wanted):
            file = _file_of(used.path, name)
            try:
                ProjectFiles(used.path.resolve()).find(f"{name}.kicad_mod")
            except PathError as error:
                if file is not None or error.code != "missing-path":
                    raise WorkflowError(f"{used.nickname}: {error}") from error
            if file is None:
                whereabouts = f"looked in {used.path}"
                lost = self._from_project(
                    name, [used.nickname], whereabouts, used.nickname, used.path
                )
                if lost is None:
                    continue
                text, from_board = lost
                place = used.path / f"{name}.kicad_mod"
                self._texts[f"{used.nickname}:{name}"] = text
                self.plan.write(place, text, f"add what {used.nickname} lacks")
                recovered += from_board
                added.append(name)
                continue
            text = self._read(file, used.nickname, stays=True)
            self._texts[f"{used.nickname}:{name}"] = text
            if text != self.plan.read_text(file):
                self.plan.write(file, text, "make footprint 3D models portable")
                changed = True
        _refuse_case_twins(added, {})
        return SealedLibrary(
            FOOTPRINTS,
            used.nickname,
            len(wanted),
            len(list(used.path.glob("*.kicad_mod"))) + len(added),
            changed or bool(added),
            (used.nickname,),
            recovered=tuple(recovered),
            found=tuple(name for name in added if f"{used.nickname}:{name}" not in recovered),
            registered=used.path if used.case is SourceCase.UNREGISTERED else None,
            stays=True,
        )

    def _build(self, group: SealGroup) -> SealedLibrary:
        """Build a library of kt's own with the footprints that the project uses."""
        elsewhere = self.neighbours.footprints.get(group.nickname, set())
        names = sorted(set().union(*(self.wanted[member.nickname] for member in group.members)))
        current = {
            path.name.removesuffix(".kicad_mod"): path
            for path in self.plan.list_folder(group.destination, "*.kicad_mod")
        }
        _refuse_case_twins(names, current)
        replaced: list[str] = []
        recovered: list[str] = []
        different: list[str] = []
        changed = any(self.sources.renamed.get(name) == group.nickname for name in group.sources)
        for name in names:
            choice = self._choose(group, name)
            if choice is None:
                continue
            text, lost, drifted = choice
            self._texts[f"{group.nickname}:{name}"] = text
            recovered += lost
            different += drifted
            file = group.destination / f"{name}.kicad_mod"
            before = self.plan.read_bytes(file) if file.is_file() else None
            if before == text.encode("utf-8"):
                continue
            group.refuse_change(adding=before is None)
            if before is not None and (name in elsewhere or self.neighbours.unknown):
                kept = before.decode("utf-8", errors="replace")
                stays = same_footprint(kept, text) and self._keeps_models(kept, text, file.parent)
                self.neighbours.refuse_change(group.nickname, [] if stays else [name])
            self.plan.write(file, text, f"seal {group.nickname}:{name}")
            changed = True
            if before is not None:
                replaced.append(name)
        staying = {*names, *self._staying(group, current)}
        removed = [name for name in current if name not in staying]
        if removed:
            group.refuse_change()
        for name in removed:
            self.plan.delete(current[name], f"remove unused footprint from {group.nickname}")
        if recovered or different:
            self.sources.offer(group.nickname)
        return SealedLibrary(
            FOOTPRINTS,
            group.nickname,
            len(names),
            len({*names, *current} - {*removed}),
            changed or bool(removed),
            group.sources,
            origins=group.origins,
            dropped=tuple(sorted(group.dropped)),
            edited=tuple(group.edited),
            recovered=tuple(recovered),
            different=tuple(different),
            removed=tuple(removed),
            replaced=tuple(replaced),
        )

    def _keeps_models(self, kept: str, text: str, beside: Path) -> bool:
        """Whether a footprint has the same 3D models as before, apart from lost ones."""
        before, after = (
            [
                self.models.content_at_home(word.text, beside)
                for word in model_words(read_footprint(version))
            ]
            for version in (kept, text)
        )
        return all(old is None or old == new for old, new in zip(before, after, strict=True))

    def _staying(self, group: SealGroup, current: Collection[str]) -> set[str]:
        """What a library of kt's own keeps, if it has it, although no sheet here uses it.

        Another project in the folder does, or a part may mean it that names no library, or a
        missing sheet may use it.
        """
        if self.neighbours.may_need_more:
            return set(current)
        return self._unclear | self.neighbours.footprints.get(group.nickname, set())

    def _choose(self, group: SealGroup, name: str) -> tuple[str, list[str], list[str]] | None:
        """One footprint's sealed text, taken from the library that was asked for it.

        The group's other sources only fill gaps, and the board's own copy the last one. Then
        the second result has the footprint's IDs. The third has them if the board has other
        pads or holes than KiCad's version, so that the board's was taken. Two libraries that are
        both asked for one name have to agree on it, except for its 3D models. There is no result if
        the footprint is lost.
        """
        texts: dict[str, str] = {}
        without: list[str] = []
        drifted: list[str] = []
        for member in group.members:
            if name not in self.wanted[member.nickname]:
                continue
            places = [member.path, group.destination, *(other.path for other in group.members)]
            files = (_file_of(place, name) for place in places)
            file = next((file for file in files if file is not None), None)
            if file is not None:
                text = self._read(file, group.nickname)
                designed = self._as_designed(group, member.nickname, name, text)
                texts[member.nickname] = designed or text
                if designed:
                    drifted.append(f"{member.nickname}:{name}")
            elif member.switched_off:
                raise WorkflowError(
                    f"{', '.join(group.sources)}: cannot seal missing footprint {name}; "
                    f"{group.whereabouts}"
                )
            else:
                without.append(member.nickname)
        recovered: list[str] = []
        if without:
            lost = self._from_project(name, without, group.whereabouts, group.nickname)
            if lost is None:
                return None
            text, recovered = lost
            texts |= dict.fromkeys(without, text)
        first, *others = texts.values()
        if not all(same_footprint(first, other) for other in others):
            raise WorkflowError(
                f"{' and '.join(sorted(texts))} define the footprint {name} differently, and the "
                "project uses both. In KiCad, use Edit > Change Footprints... on the board and "
                "check the Footprint field in the schematic so that only one is used, then seal "
                "again"
            )
        newest = sorted(texts, key=lambda library: library == group.nickname)
        text = min((texts[library] for library in newest), key=self._count_missing)
        return text, recovered, drifted

    def _count_missing(self, text: str) -> int:
        """How many of a footprint's 3D models are still missing."""
        words = model_words(read_footprint(text)) if self.models.missing else []
        return sum(word.text in self.models.missing for word in words)

    def _as_designed(self, group: SealGroup, nickname: str, name: str, text: str) -> str | None:
        """The design's version of one of KiCad's own footprints, if the pads or holes differ.

        With KiCad's version, the next update from the library would move them, or take a pad off
        its net. The project's own copy comes first, and then the board's. A footprint that
        somebody changed in KiCad's library stays as it is there, and so does one that the board
        itself has in several versions.
        """
        installed = self.tables.installed
        if installed.original(nickname) is None:
            return None
        used = [
            f"{member.nickname}:{name}"
            for member in group.members
            if name in self.wanted[member.nickname]
        ]
        if not self.copies.prefer_own(used, text) or installed.was_edited(nickname, name):
            return None
        held = _file_of(group.destination, name)
        kept = self._read(held, group.nickname) if held is not None else ""
        if kept and self.copies.agree_with(used, kept):
            return kept
        own = self.copies.own_version(name, used)
        if own is None:
            return None
        return self._with_portable_models(own, self.tables.project_dir, group.nickname)

    def _read(self, file: Path, group: str, *, stays: bool = False) -> str:
        """A library's footprint, with model paths that work for everybody."""
        try:
            text = self.plan.read_text(file)
            read_module(text)
            return self._with_portable_models(text, file.parent, group, stays=stays)
        except SExprError as error:
            raise WorkflowError(f"cannot read the footprint {file}: {error}") from error

    def _with_portable_models(
        self, text: str, beside: Path, group: str, *, stays: bool = False
    ) -> str:
        path = self.models.kept_path if stays else self.models.portable_path
        return rewrite_model_paths(text, lambda model: path(model, beside=beside, group=group))

    def _from_project(
        self,
        name: str,
        libraries: Collection[str],
        whereabouts: str,
        group: str,
        home: Path | None = None,
    ) -> tuple[str, list[str]] | None:
        """A footprint that no library here has, from the board or a loose file.

        ``libraries`` are those that the project takes it from, and ``whereabouts`` says where
        kt looked for them. It goes into ``home`` if that is a library of the user. The second
        result has its IDs if it comes from the board. Without a copy that would do, the footprint
        is lost. If the board has one that kt can't take, no download replaces it, and a file in
        the project only does if it has the same pads and holes.
        """
        footprints = [f"{library}:{name}" for library in libraries]
        reason = ""
        try:
            text = self.copies.library_part(name, footprints)
        except RecoveryError as error:
            text, reason = None, f"no library here has it, and {error}"
        if text is not None:
            beside = home or self.tables.project_dir
            text = self._with_portable_models(text, beside, group, stays=home is not None)
            return text, footprints

        def fits(text: str) -> bool:
            return not reason or self.copies.agree_with(footprints, text)

        arriving = self._arriving(name) if name not in self._loose else {}
        arriving = {text: place for text, place in arriving.items() if fits(text)}
        if len(arriving) == 1:
            [(text, place)] = arriving.items()
            self.found |= dict.fromkeys(footprints, place)
            return self._with_portable_models(text, place.parent, group), []
        file = self._loose_file(name, anywhere=not (reason or arriving))
        problem = self._problem_with(file) if file is not None else ""
        if file is not None and not problem and fits(self.plan.read_text(file)):
            self.found |= dict.fromkeys(footprints, file)
            return self._read(file, group), []
        if problem:
            reason = f"no library here has it, and {problem}"
        elif not reason:
            nowhere = self.downloads.why_not(name)
            if name in self._loose or arriving:
                nowhere = "the project's folder has several different ones; keep only the right one"
                nowhere += ", and seal again"
            reason = f"{whereabouts}; the board has no copy of it, and {nowhere}"
        self.lost |= dict.fromkeys(footprints, reason)
        return None

    def name_after(self, footprint: str) -> str:
        """What a footprint is called after the seal.

        That is the name of the project's copy, if it has one then. A copy that nothing uses any
        more leaves the project, so the footprint has its first name again. A symbol from the web
        often names a library that nobody has. Then the only used footprint of that name is meant.
        """
        library, _colon, name = footprint.partition(":")
        if self.is_nowhere(footprint):
            name = name_alone(footprint) or name
            used = [place for place, names in self.wanted.items() if name in names]
            meant = {self.name_after(f"{place}:{name}") for place in used}
            if len(meant) == 1:
                return meant.pop()
        source = self.tables.setup.original(library)
        moved = self.sources.renamed.get(library)
        for place in (moved,) if moved else (library, self.tables.setup.prefix + source):
            if self._will_have(place, name):
                return f"{place}:{name}"
        if source == library:
            return footprint
        row = self.tables.row(library)
        return f"{first_name(source, row.entry if row is not None else None)}:{name}"

    def is_nowhere(self, footprint: str) -> bool:
        """Whether a footprint names no library, or one that neither this computer nor KiCad has.

        One that a seal has copied before still counts, under the name that it had then. Otherwise
        the next seal would see it in another way than the one that copied it.
        """
        if name_alone(footprint) is not None:
            return True
        library = footprint.partition(":")[0]
        visible = self.tables.visible
        known = {*self.wanted, *visible.libraries, *visible.problems, *self.neighbours.footprints}
        known |= set(map(self.tables.setup.original, known))
        ships = self._stock is not None and self._stock.has_library(FOOTPRINTS.stock, library)
        return library not in known and not ships

    def _will_have(self, library: str, name: str) -> bool:
        """Whether a library in the project has a footprint after the seal.

        One of kt's own gets the used footprints. If nothing uses it, it stays as it is.
        """
        group = self.sources.groups.get(library)
        if group is not None:
            is_there = _file_of(group.destination, name) is not None
            stays = is_there and name in self._staying(group, {name})
            return stays or any(name in self.wanted[used.nickname] for used in group.members)
        seen = self.tables.visible.libraries.get(library)
        if seen is None or not seen.path.resolve().is_relative_to(self.tables.project_dir):
            return False
        return name in self.wanted.get(library, ()) or _file_of(seen.path, name) is not None

    def repointed_sheets(self, sheets: Mapping[Path, str]) -> dict[Path, str]:
        """These sheets with the new names of the footprint libraries."""
        return {
            sheet: repoint_schematic_footprints(text, self.sources.renamed, self.left)
            for sheet, text in sheets.items()
        }

    def write_board(self) -> None:
        """Give the board the new library names, and its models the paths of the copies."""
        if self.board is None:
            return
        visible = self.tables.visible.libraries
        folders = {name: visible[name].path for name in self.wanted if name in visible}
        folders = {name: path for name, path in folders.items() if path.is_dir()}
        folders |= {used.nickname: used.path for used in self.sources.owned if used.path}

        def portable_path(footprint: str, model: str) -> str:
            library, _colon, part = footprint.partition(":")
            library = "" if why_unreadable(footprint) else library
            name = self.sources.renamed.get(library, library)
            name = library if footprint in self.left else name
            beside = folders.get(library, self.tables.project_dir)
            if self.models.is_lost(model, beside):
                found = self._found_again(f"{name}:{part}", model)
                if found is not None:
                    return found
            copied = name in self.sources.groups
            path = self.models.portable_path if copied else self.models.kept_path
            return path(model, beside=beside, group=name or "Board")

        def noted(footprint: str, model: str) -> str:
            path = portable_path(footprint, model)
            self._models_on_board.add(path)
            return path

        text = rewrite_board_assets(self.board, self.sources.renamed, noted, self.left)
        self.plan.write(self.board_file, text, "use the copied footprints and 3D models")

    def missing_models(self) -> set[str]:
        """The paths to missing 3D models that a footprint still has after the seal."""
        missing = self.models.still_missing()
        texts = self._texts.values() if missing else ()
        paths = {word.text for text in texts for word in model_words(read_footprint(text))}
        return missing & (paths | self._models_on_board)

    def _found_again(self, footprint: str, lost: str) -> str | None:
        """The path to a lost 3D model of the board in the library's copy of the same footprint.

        The library can have got it after the part was placed. ``footprint`` is its new ID.
        """
        text = self._texts.get(footprint)
        words = model_words(read_footprint(text)) if text is not None else []
        paths = (word.text for word in words if model_name(word.text) == model_name(lost))
        found = (path for path in paths if path != lost and path not in self.models.missing)
        return next(found, None)

    def write_rules(self) -> None:
        """Let the design rules follow a library to its new name.

        Component classes can name footprints too, but they are in the project file, which kt
        never changes. A sealed library had its original's name before. A library of the
        project that has this name now is another one, and the rules mean that. Footprints that had
        no library never had such a name.
        """
        rules = self.project_file.with_suffix(".kicad_dru")
        self.plan.guard(rules)
        owned = {used.nickname for used in self.sources.owned}
        renamed = self.sources.renamed
        earlier = {
            old: name
            for name in self.wanted
            if (old := self.tables.setup.original(name)) != name
            and old not in owned
            and not is_made_up(old)
        }
        if not renamed and not earlier:
            return
        used = [
            f"{library}:{name}" for library in self.wanted for name in sorted(self.wanted[library])
        ]
        used += self.left
        file = self.project_file
        try:
            names = NewNames(renamed, used, earlier, self.left, self._unnamed)
            check_component_classes(component_class_rules(file), names)
            if rules.is_file():
                file = rules
                text = repoint_rules(self.plan.read_text(rules), names)
                self.plan.write(rules, text, "use the copied footprints in the design rules")
        except RuleError as error:
            option = self.tables.setup.option
            again = f" with{option}" if option else ""
            raise WorkflowError(f"{file.name}: {error}{again}") from error

    def write_table(self) -> None:
        self.sources.table.write(self.plan, "register the copied footprint libraries")

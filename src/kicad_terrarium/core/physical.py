"""The footprint half of a seal plan: libraries, the board, and its design rules."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.discover import footprint_words, parts_by_field
from kicad_terrarium.core.footprints import (
    board_footprint_ids,
    repoint_schematic_footprints,
    rewrite_board_assets,
    rewrite_model_paths,
)
from kicad_terrarium.core.formats import kicad_for_sheets
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.matching import number_order, shortened
from kicad_terrarium.core.models import FootprintId, by_library
from kicad_terrarium.core.portable import PathError, ProjectFiles
from kicad_terrarium.core.project import component_class_rules, project_file_of
from kicad_terrarium.core.recover import FootprintCopies, RecoveryError
from kicad_terrarium.core.repoint import RuleError, check_component_classes, repoint_rules
from kicad_terrarium.core.seal_models import SealedModels
from kicad_terrarium.core.sexpr import SExprError
from kicad_terrarium.core.sources import (
    FOOTPRINTS,
    SealedLibrary,
    SealGroup,
    SealSources,
    SourceCase,
    SourceTables,
    UsedLibrary,
    WorkflowError,
    plan_sources,
)
from kicad_terrarium.core.stock import StockLibraries
from kicad_terrarium.core.tables import validate_library_nickname


@dataclass(frozen=True)
class PhysicalSealResult:
    sheets: dict[Path, str]
    libraries: list[SealedLibrary]
    left_out: list[str]
    model_files: int
    changed_model_files: int
    missing_models: tuple[str, ...]


def _module(directory: Path | None, footprint: str) -> Path | None:
    if directory is None or not directory.is_dir():
        return None
    candidate = directory / f"{footprint}.kicad_mod"
    resolved = candidate.resolve()
    if not resolved.is_relative_to(directory.resolve()):
        raise WorkflowError(f"footprint path escapes its source library: {candidate}")
    return candidate if candidate.is_file() else None


def _used_footprints(sheets: dict[Path, str], board_text: str | None) -> dict[str, set[str]]:
    """The footprints that the sheets and the board use, by library."""
    ids = [word.text for text in sheets.values() for word in footprint_words(text)]
    if board_text is not None:
        ids += board_footprint_ids(board_text)
    for value in ids:
        advice = "choose another footprint or none"
        try:
            library = FootprintId.parse(value).library
            advice = "take that footprint from a library without characters like / in its name"
            validate_library_nickname(library)
        except ValueError as error:
            parts = parts_by_field(sheets.values(), "footprint").get(value, [])
            named = shortened(sorted(parts, key=number_order)) if parts else "the board"
            raise WorkflowError(
                f"{named} {'have' if len(parts) > 1 else 'has'} an {error}. In KiCad, {advice}, "
                "and seal again"
            ) from error
    return by_library(ids)


def _portable(text: str, folder: Path, group: str, models: SealedModels) -> str:
    """A footprint's text with every custom model path made portable.

    Relative paths can start at ``folder`` too, which is that of the footprint's library.
    """
    return rewrite_model_paths(
        text, lambda model: models.portable_path(model, beside=folder, group=group)
    )


def _portable_module(module: Path, group: str, models: SealedModels, plan: OperationPlan) -> str:
    try:
        return _portable(plan.read_text(module), module.parent, group, models)
    except SExprError as error:
        raise WorkflowError(f"cannot read the footprint {module}: {error}") from error


class _LostFootprints:
    """Footprints that no library here has, taken from the board."""

    def __init__(self, sheets: Mapping[Path, str], board: str | None) -> None:
        self.sheets = sheets
        self.copies = FootprintCopies(board)

    def library_part(self, name: str, libraries: Collection[str], whereabouts: str) -> str:
        """The file for a footprint, which the project takes from these libraries."""
        footprints = [f"{library}:{name}" for library in libraries]
        place = ", ".join(libraries)
        try:
            text = self.copies.library_part(name, footprints)
        except RecoveryError as error:
            raise WorkflowError(
                f"{place}: cannot seal the footprint {name}. No library here has it, and {error}"
            ) from error
        if text is not None:
            return text
        used = parts_by_field(self.sheets.values(), "footprint")
        parts = [part for footprint in footprints for part in used.get(footprint, [])]
        named = shortened(sorted(parts, key=number_order)) if parts else "its parts"
        raise WorkflowError(
            f"{place}: cannot seal missing footprint {name}; {whereabouts}; the board has no copy "
            f"of it either. If you can't get it back, give {named} another footprint or none in "
            "KiCad, and seal again"
        )


def _seal_owned_footprints(
    used: UsedLibrary,
    wanted: set[str],
    sources: SealSources,
    models: SealedModels,
    lost: _LostFootprints,
    plan: OperationPlan,
) -> SealedLibrary:
    """Keep a user's library where it is, and only bring in what it lacks and outside models."""
    if used.path is None or not used.path.is_dir():
        raise WorkflowError(f"{used.nickname}: project footprint library is not a directory")
    changed = used.nickname in sources.table.rows
    recovered: list[str] = []
    for name in sorted(wanted):
        module = _module(used.path, name)
        try:
            ProjectFiles(used.path.resolve()).find(f"{name}.kicad_mod")
        except PathError as error:
            if module is not None or error.code != "missing-path":
                raise WorkflowError(f"{used.nickname}: {error}") from error
        if module is None:
            text = lost.library_part(name, [used.nickname], f"looked in {used.path}")
            output = _portable(text, used.path, used.nickname, models)
            plan.write(used.path / f"{name}.kicad_mod", output, f"add what {used.nickname} lacks")
            recovered.append(name)
            continue
        output = _portable_module(module, used.nickname, models, plan)
        if output != plan.read_text(module):
            plan.write(module, output, "make footprint 3D models portable")
            changed = True
    _refuse_case_twins(recovered, {})
    return SealedLibrary(
        FOOTPRINTS,
        used.nickname,
        len(wanted),
        len(list(used.path.glob("*.kicad_mod"))) + len(recovered),
        changed or bool(recovered),
        (used.nickname,),
        recovered=tuple(f"{used.nickname}:{name}" for name in recovered),
        registered=used.path if used.case is SourceCase.UNREGISTERED else None,
    )


def _choose_footprint(
    group: SealGroup,
    name: str,
    wanted: Mapping[str, set[str]],
    models: SealedModels,
    lost: _LostFootprints,
    plan: OperationPlan,
) -> tuple[str, list[str]]:
    """One footprint's sealed text, taken from the library that was asked for it.

    The group's other sources only fill gaps, and the board's own copy the last one. Then the
    second result has the footprint's IDs. Two libraries that are both asked for one name have
    to agree on it, once their model paths are comparable.
    """
    texts: dict[str, str] = {}
    without: list[str] = []
    for member in group.members:
        if name not in wanted[member.nickname]:
            continue
        places = [member.path, group.destination, *(other.path for other in group.members)]
        module = next(
            (found for place in places if (found := _module(place, name)) is not None), None
        )
        if module is not None:
            texts[member.nickname] = _portable_module(module, group.nickname, models, plan)
        elif member.switched_off:
            raise WorkflowError(
                f"{', '.join(group.sources)}: cannot seal missing footprint {name}; "
                f"{group.whereabouts}"
            )
        else:
            without.append(member.nickname)
    if without:
        text = lost.library_part(name, without, group.whereabouts)
        output = _portable(text, models.project_dir, group.nickname, models)
        texts |= dict.fromkeys(without, output)
    if len({text.replace("\r\n", "\n") for text in texts.values()}) > 1:
        raise WorkflowError(
            f"{' and '.join(sorted(texts))} define the footprint {name} differently, and the "
            "project uses both. In KiCad, use Edit > Change Footprints... on the board and check "
            "the Footprint field in the schematic so that only one is used, then seal again"
        )
    return next(iter(texts.values())), [f"{library}:{name}" for library in without]


def _refuse_case_twins(wanted: list[str], current: Mapping[str, Path]) -> None:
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


def _build_footprint_library(
    group: SealGroup,
    wanted: Mapping[str, set[str]],
    sources: SealSources,
    models: SealedModels,
    lost: _LostFootprints,
    plan: OperationPlan,
) -> SealedLibrary:
    """Plan one managed library holding exactly the footprints the project uses."""
    names = sorted(set().union(*(wanted[member.nickname] for member in group.members)))
    current = {
        path.name.removesuffix(".kicad_mod"): path
        for path in plan.list_folder(group.destination, "*.kicad_mod")
    }
    _refuse_case_twins(names, current)
    replaced: list[str] = []
    recovered: list[str] = []
    changed = any(sources.renamed.get(name) == group.nickname for name in group.sources)
    for name in names:
        output, own = _choose_footprint(group, name, wanted, models, lost, plan)
        recovered += own
        module = group.destination / f"{name}.kicad_mod"
        before = plan.read_bytes(module) if module.is_file() else None
        if before == output.encode("utf-8"):
            continue
        group.refuse_change(adding=before is None)
        plan.write(module, output, f"seal {group.nickname}:{name}")
        changed = True
        if before is not None:
            replaced.append(name)
    removed = [name for name in current if name not in names]
    if removed:
        group.refuse_change()
    for name in removed:
        plan.delete(current[name], f"remove unused footprint from {group.nickname}")
    if recovered:
        sources.offer(group.nickname)
    return SealedLibrary(
        FOOTPRINTS,
        group.nickname,
        len(names),
        len(names),
        changed or bool(removed),
        group.sources,
        origins=group.origins,
        dropped=tuple(sorted(group.dropped)),
        edited=tuple(group.edited),
        recovered=tuple(recovered),
        removed=tuple(removed),
        replaced=tuple(replaced),
    )


def _keep_rules(
    root: Path, wanted: Mapping[str, set[str]], sources: SealSources, plan: OperationPlan
) -> None:
    """Design rules and component classes can name footprints, which seal may have renamed.

    A sealed library had its original's name before. A library of the project that has this
    name now is another one, and the rules mean that.
    """
    file = project_file_of(root)
    rules = file.with_suffix(".kicad_dru")
    plan.guard(rules)
    renamed, owned = sources.renamed, {used.nickname for used in sources.owned}
    earlier = {
        old: name
        for name in wanted
        if (old := name.removeprefix(TERRARIUM_LIBRARY_PREFIX)) != name and old not in owned
    }
    if not renamed and not earlier:
        return
    used = [f"{library}:{name}" for library, names in wanted.items() for name in sorted(names)]
    try:
        check_component_classes(component_class_rules(file), renamed, used, earlier)
        if rules.is_file():
            file = rules
            output = repoint_rules(plan.read_text(rules), renamed, used, earlier)
            plan.write(rules, output, "use the copied footprints in the design rules")
    except RuleError as error:
        raise WorkflowError(f"{file.name}: {error}") from error


def extend_seal_plan(
    root: Path,
    plan: OperationPlan,
    sheets: dict[Path, str],
    setup: KicadSetup,
    stock: StockLibraries | None = None,
) -> PhysicalSealResult:
    """Add footprint and model containment to an existing seal plan.

    With ``stock``, the footprint libraries that KiCad itself ships stay outside.
    """
    project_dir = root.parent
    board = project_file_of(root).with_suffix(".kicad_pcb")
    plan.guard(board)
    board_text = plan.read_text(board) if board.is_file() else None
    try:
        wanted = _used_footprints(sheets, board_text)
    except SExprError as error:
        raise WorkflowError(f"cannot read {board.name}: {error}") from error
    tables = SourceTables(FOOTPRINTS, setup, plan)
    boards = [board_text] if board_text is not None else []
    sources = plan_sources(tables, wanted, stock, boards)

    models = SealedModels(setup, plan, kicad_for_sheets(sheets.values()))
    lost = _LostFootprints(sheets, board_text)
    results = [
        _seal_owned_footprints(used, wanted[used.nickname], sources, models, lost, plan)
        for used in sources.owned
    ]
    results += [
        _build_footprint_library(group, wanted, sources, models, lost, plan)
        for group in sources.groups.values()
    ]

    updated_sheets = {
        sheet: repoint_schematic_footprints(text, sources.renamed) for sheet, text in sheets.items()
    }

    if board_text is not None:
        folders = {
            name: library.path
            for name, library in tables.visible.libraries.items()
            if name in wanted and library.path.is_dir()
        }
        folders.update({used.nickname: used.path for used in sources.owned if used.path})

        def board_model(library: str, model: str) -> str:
            return models.portable_path(
                model,
                beside=folders.get(library, project_dir),
                group=sources.renamed.get(library, library or "Board"),
            )

        board_output = rewrite_board_assets(board_text, sources.renamed, board_model)
        plan.write(board, board_output, "use the copied footprints and 3D models")
    _keep_rules(root, wanted, sources, plan)

    table = project_dir / FOOTPRINTS.table_name
    updated_table = sources.table.apply(plan.read_text(table) if table.is_file() else None)
    if updated_table is not None:
        plan.write(table, updated_table, "register the copied footprint libraries")

    changed_model_files = models.write()
    return PhysicalSealResult(
        updated_sheets,
        sorted(results, key=lambda item: item.nickname),
        sources.left_out,
        len(models.inside),
        changed_model_files,
        tuple(sorted(models.missing)),
    )

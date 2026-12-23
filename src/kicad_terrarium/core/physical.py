"""Plan footprint-source and custom-model containment for project sealing."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.discover import footprint_words, parts_by_field
from kicad_terrarium.core.footprints import (
    board_footprint_ids,
    is_embedded_model_path,
    is_stock_model_path,
    repoint_schematic_footprints,
    rewrite_board_assets,
    rewrite_model_paths,
)
from kicad_terrarium.core.formats import kicad_for_sheets
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import KicadSetup, unresolved_variables
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_DIRECTORY, TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.matching import number_order, shortened
from kicad_terrarium.core.model_files import StockModel, StockModels
from kicad_terrarium.core.models import FootprintId, by_library
from kicad_terrarium.core.portable import (
    PathError,
    ProjectFiles,
    content_problem,
    existing_spelling,
)
from kicad_terrarium.core.project import component_class_rules, project_file_of
from kicad_terrarium.core.recover import FootprintCopies, RecoveryError
from kicad_terrarium.core.repoint import RuleError, check_component_classes, repoint_rules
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
    project_uri,
)
from kicad_terrarium.core.stock import StockLibraries
from kicad_terrarium.core.tables import validate_library_nickname

TERRARIUM_MODEL_DIRECTORY = TERRARIUM_LIBRARY_DIRECTORY / "models"
_SAFE_MODEL_STEM = re.compile(r"[^A-Za-z0-9._-]+")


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


def _model_stem(path: Path) -> str:
    stem = _SAFE_MODEL_STEM.sub("_", path.stem).strip("._-")
    return stem or "model"


class _ModelVendor:
    def __init__(self, setup: KicadSetup, plan: OperationPlan, kicad: int) -> None:
        self.setup = setup
        self.project_dir = setup.project_dir
        self.plan = plan
        self.stock = StockModels(setup, kicad)
        self.pending: dict[Path, bytes] = {}
        self.missing: set[str] = set()
        self.portable_files: set[Path] = set()

    @staticmethod
    def _family(source: Path) -> list[Path]:
        family = [source]
        if source.suffix.casefold() == ".wrl":
            for suffix in (".step", ".stp"):
                companion = source.with_suffix(suffix)
                if companion.is_file():
                    family.append(companion)
        return family

    def _destination_family(
        self,
        source: Path,
        group: str,
    ) -> tuple[Path, list[tuple[Path, bytes]]]:
        family = self._family(source)
        payloads = [(path, self.plan.read_bytes(path)) for path in family]
        digest = hashlib.sha256()
        for path, payload in payloads:
            digest.update(path.suffix.casefold().encode("ascii", errors="ignore"))
            digest.update(b"\0")
            digest.update(payload)
        destination_stem = f"{_model_stem(source)}-{digest.hexdigest()[:12]}"
        directory = existing_spelling(
            self.project_dir, self.project_dir / TERRARIUM_MODEL_DIRECTORY / group
        )
        destination = directory / f"{destination_stem}{source.suffix.casefold()}"
        outputs = [
            (directory / f"{destination_stem}{path.suffix.casefold()}", payload)
            for path, payload in payloads
        ]
        return destination, outputs

    def _find(self, original: str, base_dir: Path) -> Path | None:
        """The file KiCad loads for a model path, or None when there is none.

        KiCad looks for a relative path in the project folder first and in the
        footprint's own library second. When both hold a different file, the
        footprint's author and this board disagree about which one is meant.
        """
        places: list[Path] = []
        for folder in (self.project_dir, base_dir):
            place = self.setup.expand(original, folder).resolve()
            if place not in places:
                places.append(place)
        if unresolved_variables(places[0]):
            return None
        found = [place for place in places if place.is_file()]
        for place in places:
            if place not in found:
                self.plan.guard(place)
        if not found:
            return None
        if len(found) == 2 and self.plan.read_bytes(found[0]) != self.plan.read_bytes(found[1]):
            raise WorkflowError(
                f"3D model {original} could be either of two different files: {found[0]}, which "
                f"KiCad uses, or {found[1]}, beside the footprint. Rename or remove one of them"
            )
        problem = content_problem(found[0])
        if problem is not None:
            raise WorkflowError(f"3D model {found[0]} {problem}")
        return found[0]

    def _shipped_uri(self, original: str, base_dir: Path) -> str | None:
        """KiCad's own model behind a relative path, which KiCad tries last of all."""
        if original.startswith(("/", "$", "~")) or "\\" in original:
            return None
        if any((folder / original).is_file() for folder in (self.project_dir, base_dir)):
            return None
        written = f"${{KICAD{self.stock.kicad}_3DMODEL_DIR}}/{original}"
        kicads = {StockModel.SHIPPED, StockModel.NAMED}
        return written if self.stock.classify(written) in kicads else None

    def portable_uri(self, original: str, *, base_dir: Path, group: str) -> str:
        if is_embedded_model_path(original) or (
            is_stock_model_path(original) and self.stock.classify(original) is not StockModel.CUSTOM
        ):
            return original
        validate_library_nickname(group)
        shipped = self._shipped_uri(original, base_dir)
        if shipped is not None:
            return shipped
        source = self._find(original, base_dir)
        if source is None:
            self.missing.add(original)
            return original
        if source.is_relative_to(self.project_dir):
            self.portable_files.add(source)
            return project_uri(self.project_dir, source)

        destination, outputs = self._destination_family(source, group)
        for target, payload in outputs:
            previous = self.pending.get(target)
            if previous is not None and previous != payload:
                raise WorkflowError(f"3D model destination collision: {target}")
            self.pending[target] = payload
        self.portable_files.add(destination.resolve())
        return project_uri(self.project_dir, destination)

    def add_writes(self) -> int:
        before = len(self.plan.changes)
        for destination, payload in sorted(self.pending.items()):
            self.plan.write(destination, payload, "seal custom 3D model")
        return len(self.plan.changes) - before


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


def _portable(text: str, folder: Path, group: str, vendor: _ModelVendor) -> str:
    """A footprint's text with every custom model path made portable.

    Relative paths can start at ``folder`` too, which is that of the footprint's library.
    """
    return rewrite_model_paths(
        text, lambda model: vendor.portable_uri(model, base_dir=folder, group=group)
    )


def _portable_module(module: Path, group: str, vendor: _ModelVendor, plan: OperationPlan) -> str:
    try:
        return _portable(plan.read_text(module), module.parent, group, vendor)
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
    vendor: _ModelVendor,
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
            output = _portable(text, used.path, used.nickname, vendor)
            plan.write(used.path / f"{name}.kicad_mod", output, f"add what {used.nickname} lacks")
            recovered.append(name)
            continue
        output = _portable_module(module, used.nickname, vendor, plan)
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
    vendor: _ModelVendor,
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
            texts[member.nickname] = _portable_module(module, group.nickname, vendor, plan)
        elif member.switched_off:
            raise WorkflowError(
                f"{', '.join(group.sources)}: cannot seal missing footprint {name}; "
                f"{group.whereabouts}"
            )
        else:
            without.append(member.nickname)
    if without:
        text = lost.library_part(name, without, group.whereabouts)
        output = _portable(text, vendor.project_dir, group.nickname, vendor)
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
    vendor: _ModelVendor,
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
        output, own = _choose_footprint(group, name, wanted, vendor, lost, plan)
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
    sources = plan_sources(tables, wanted, stock, boards, plan.read_text)

    vendor = _ModelVendor(setup, plan, kicad_for_sheets(sheets.values()))
    lost = _LostFootprints(sheets, board_text)
    results = [
        _seal_owned_footprints(used, wanted[used.nickname], sources, vendor, lost, plan)
        for used in sources.owned
    ]
    results += [
        _build_footprint_library(group, wanted, sources, vendor, lost, plan)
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
            return vendor.portable_uri(
                model,
                base_dir=folders.get(library, project_dir),
                group=sources.renamed.get(library, library or "Board"),
            )

        board_output = rewrite_board_assets(board_text, sources.renamed, board_model)
        plan.write(board, board_output, "use the copied footprints and 3D models")
    _keep_rules(root, wanted, sources, plan)

    table = project_dir / FOOTPRINTS.table_name
    updated_table = sources.table.apply(plan.read_text(table) if table.is_file() else None)
    if updated_table is not None:
        plan.write(table, updated_table, "register the copied footprint libraries")

    changed_model_files = vendor.add_writes()
    return PhysicalSealResult(
        updated_sheets,
        sorted(results, key=lambda item: item.nickname),
        sources.left_out,
        len(vendor.portable_files),
        changed_model_files,
        tuple(sorted(vendor.missing)),
    )

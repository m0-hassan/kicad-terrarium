"""Results as plain data, for ``--json`` and for the MCP server.

Both use these functions, so they always agree. ``FORMAT`` goes up when a field is
removed or changes its meaning; new fields can appear at any time. ``docs/json.md``
describes the fields and the diagnostic codes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from kicad_terrarium import __version__
from kicad_terrarium.core.audit import AuditReport
from kicad_terrarium.core.circuit import CircuitReport
from kicad_terrarium.core.companions import Companion
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.library import LibrarySource
from kicad_terrarium.core.matching import number_order
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.scan import ScanReport
from kicad_terrarium.core.sizing import Rules
from kicad_terrarium.core.sources import SealedLibrary
from kicad_terrarium.core.tables import PROJECT_PREFIX
from kicad_terrarium.core.verify import VerificationReport
from kicad_terrarium.core.workflows import FitResult, SealResult, TransferResult
from kicad_terrarium.core.worklist import Worklist

FORMAT = 2
Data = dict[str, Any]


def envelope(command: str, ok: bool, data: Mapping[str, object]) -> Data:
    """What every answer starts with, whichever command gave it."""
    return {"kt": __version__, "format": FORMAT, "command": command, "ok": ok, **data}


def shown_path(path: Path, folder: Path) -> str:
    """Relative to the project where possible, so reports compare between computers."""
    try:
        return path.relative_to(folder).as_posix()
    except ValueError:
        return str(path)


def diagnostics_data(items: Iterable[Diagnostic], folder: Path) -> list[Data]:
    return [
        {
            "level": item.level,
            "code": item.code,
            "message": item.message,
            "path": shown_path(item.path, folder) if item.path is not None else None,
        }
        for item in items
    ]


def verify_data(root: Path, report: VerificationReport) -> Data:
    stopped = {"error": report.stopped} if report.stopped is not None else {}
    return {
        **stopped,
        "project": str(root),
        "level": report.level.value,
        "stock_release": report.stock_release,
        "counts": {
            "symbols": report.symbols,
            "symbol_libraries": report.libraries,
            "footprints": report.footprints,
            "footprint_libraries": report.footprint_libraries,
            "stock_libraries": report.stock_libraries,
            "custom_models": report.model_files,
        },
        "undrawn_models": list(report.undrawn_models),
        "gone_sheets": list(report.gone_sheets),
        "problems": diagnostics_data(report.diagnostics, root.parent),
    }


def audit_data(root: Path, report: AuditReport) -> Data:
    return {
        "project": str(root),
        "placed_parts": report.symbols,
        "datasheet_parts": report.datasheet_parts,
        "without_footprint": sorted(set(report.without_footprint), key=number_order),
        "unchecked_connections": report.unconnected or None,
        "gone_sheets": list(report.gone_sheets),
        "problems": diagnostics_data(report.findings, root.parent),
        "questions": diagnostics_data(report.questions, root.parent),
        "updates": diagnostics_data(report.updates, root.parent),
    }


def worklist_data(root: Path, worklist: Worklist) -> Data:
    return {
        "project": str(root),
        "parts": [
            {
                "references": list(item.references),
                "value": item.value,
                "symbol": str(item.symbol),
                "footprints": list(item.footprints),
                "part_numbers": dict(item.numbers),
                "datasheet": item.link or None,
                "reasons": list(item.reasons),
                "file": str(item.file),
                "file_exists": item.exists,
            }
            for item in worklist.candidates
        ],
        "left_out": worklist.left_out,
        "problems": diagnostics_data(worklist.problems, root.parent),
    }


def scan_data(report: ScanReport) -> Data:
    folder = report.root.parent
    return {
        "project": str(report.root),
        "sheets": [shown_path(sheet, folder) for sheet in report.sheets],
        "placements": report.placements,
        "libraries": [
            {"name": name, "placements": used.placements, "symbols": sorted(used.names)}
            for name, used in report.libraries.items()
        ],
        "gone_sheets": list(report.gone_sheets),
        "problems": diagnostics_data(report.problems, folder),
    }


def circuit_data(report: CircuitReport) -> Data:
    netlist = report.netlist
    return {
        "project": str(report.root),
        "remarks": list(report.remarks),
        "parts": [
            {
                "reference": part.reference,
                "value": part.value,
                "footprint": part.footprint,
                "symbol": part.symbol,
                "sheet": part.sheet,
                "fitted": part.fitted,
                "not_kicads": report.notes.get(part.reference),
                "pins": [
                    {
                        "number": pin.number,
                        "name": pin.name,
                        "type": pin.kind,
                        "net": pin.net or None,
                    }
                    for pin in part.pins
                ],
            }
            for part in netlist.parts.values()
            if report.shown is None or part.reference in report.shown
        ],
        "board_differences": None if report.differences is None else list(report.differences),
        "rule_check": None
        if netlist.findings is None
        else [
            {
                "code": item.kind,
                "level": item.level,
                "message": item.message,
                "places": list(item.places),
            }
            for item in netlist.findings
        ],
        "texts": list(report.written),
    }


def projects_data(projects: Iterable[Path], left_out: int, missing_roots: Iterable[Path]) -> Data:
    return {
        "projects": [{"name": item.stem, "path": str(item)} for item in projects],
        "left_out": left_out,
        "missing_roots": [str(item) for item in missing_roots],
    }


def libraries_data(
    source: Path,
    catalog: Iterable[tuple[LibrarySource, Mapping[str, SymbolDefinition]]],
    problems: Iterable[Diagnostic],
) -> Data:
    return {
        "source": str(source),
        "libraries": [
            {"name": library.selector, "symbols": sorted(definitions)}
            for library, definitions in catalog
        ],
        "problems": diagnostics_data(problems, source),
    }


def plan_data(plan: OperationPlan, folder: Path, *, dry_run: bool) -> Data:
    return {
        "dry_run": dry_run,
        "changes": [
            {
                "action": change.kind,
                "path": shown_path(change.path, folder),
                "description": change.description,
            }
            for change in plan.changes
        ],
    }


def _companion(item: Companion) -> Data:
    return {
        "symbol": item.symbol,
        "asked_for": item.asked,
        "in_design": item.in_design,
        "state": item.state.value,
        "name": item.name,
        "models": list(item.models),
        "kicad_models": list(item.kicad_models),
        "missing_models": list(item.missing_models),
    }


def transfer_data(symbol: str, result: TransferResult, *, dry_run: bool) -> Data:
    return {
        "symbol": f"{result.nickname}:{symbol}",
        "library": str(result.destination),
        "parents": result.parents,
        "footprints": [_companion(item) for item in result.footprints],
        **plan_data(result.plan, result.folder, dry_run=dry_run),
    }


def _sealed_library(item: SealedLibrary) -> Data:
    return {
        "kind": item.kind.stock,
        "name": item.nickname,
        "sources": list(item.sources),
        "copied_from": [str(path) for path in item.copied_from],
        "edited": list(item.edited),
        "newly_registered": str(item.registered) if item.registered is not None else None,
        "no_longer_registered": list(item.dropped),
        "used": item.used,
        "kept": item.kept,
        "changed": item.changed,
        "removed": list(item.removed),
        "replaced": list(item.replaced),
    }


def _taken(result: SealResult, parts: Callable[[SealedLibrary], Iterable[str]]) -> list[Data]:
    """Parts that come from the project's own sheets and board instead of a library."""
    return [
        {"kind": item.kind.stock, "library": library, "name": name}
        for item in result.libraries
        for library, _colon, name in (part.partition(":") for part in parts(item))
    ]


def seal_data(
    root: Path,
    result: SealResult,
    left: Iterable[Diagnostic],
    mistakes: Iterable[Diagnostic],
    *,
    dry_run: bool,
) -> Data:
    settings = result.setup.settings
    return {
        "project": str(root),
        "kicad": {
            "version": str(result.setup.version),
            "settings": str(settings) if settings is not None else None,
            "notes": list(result.setup.notes),
        },
        "level": result.level.value,
        "left_out": [
            {"kind": kind, "name": name}
            for kind, names in result.left_out.items()
            for name in names
        ],
        "libraries": [_sealed_library(item) for item in result.libraries],
        "missing_sheets": list(result.missing_sheets),
        "gone_sheets": list(result.gone_sheets),
        "custom_models": result.model_files,
        "missing_models": list(result.missing_models),
        "undownloaded_models": list(result.undownloaded_models),
        "found_models": [
            {
                "path": written,
                "file": path.removeprefix(PROJECT_PREFIX),
                "copied_from": str(source) if source is not None else None,
            }
            for written, path in result.found_models.items()
            for source in [result.downloaded_models.get(written)]
        ],
        "closed_downloads": result.closed_downloads,
        "left_symbols": [
            {"symbol": symbol, "parts": list(left.parts), "reason": left.reason}
            for symbol, left in result.left_symbols.items()
        ],
        "left_footprints": [
            {"footprint": footprint, "parts": list(left.parts), "reason": left.reason}
            for footprint, left in result.left_footprints.items()
        ],
        "named_footprints": [
            {"footprint": footprint, "name": name}
            for footprint, name in result.named_footprints.items()
        ],
        "found_footprints": [
            {"footprint": footprint, "file": shown_path(file, root.parent)}
            for footprint, file in result.found_footprints.items()
        ],
        "recovered": _taken(result, lambda item: item.recovered),
        "different": _taken(result, lambda item: item.different),
        **plan_data(result.plan, root.parent, dry_run=dry_run),
        "problems": diagnostics_data(left, root.parent),
        "audit_problems": diagnostics_data(mistakes, root.parent),
    }


def fit_data(root: Path, rules: Rules, result: FitResult, *, dry_run: bool) -> Data:
    return {
        "project": str(root),
        "policy": {"name": rules.name, "description": rules.description},
        "assigned": [
            {"reference": reference, "footprint": footprint}
            for reference, footprint in result.applied
        ],
        "left_unassigned": [
            {"reference": part.reference, "value": part.value, "reason": reason}
            for reason, parts in result.skipped.items()
            for part in parts
        ],
        "gone_sheets": list(result.gone_sheets),
        **plan_data(result.plan, root.parent, dry_run=dry_run),
    }

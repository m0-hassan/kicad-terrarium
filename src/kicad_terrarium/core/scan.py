"""Which libraries a project's sheets use, without judging any of it."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from kicad_terrarium.core.models import Diagnostic, SymbolId
from kicad_terrarium.core.project import (
    ProjectError,
    placed_ids,
    read_sheet_tree,
    root_to_check,
)


@dataclass
class UsedSymbols:
    """The part of one library that a project places."""

    placements: int = 0
    names: set[str] = field(default_factory=set)


@dataclass
class ScanReport:
    root: Path
    sheets: list[Path]
    libraries: dict[str, UsedSymbols]
    problems: list[Diagnostic]
    gone_sheets: list[str]

    @property
    def placements(self) -> int:
        return sum(item.placements for item in self.libraries.values())


def scan_project(root: Path) -> ScanReport:
    """Count placements by library across every reachable sheet, most used first."""
    sheet, problems = root_to_check(root)
    tree = read_sheet_tree(sheet)
    libraries: dict[str, UsedSymbols] = {}
    for value in placed_ids(tree.sheets):
        symbol = SymbolId.parse(value) if ":" in value else SymbolId("", value)
        used = libraries.setdefault(symbol.library, UsedSymbols())
        used.placements += 1
        used.names.add(symbol.name)
    if not tree.complete:
        raise ProjectError(tree.problems[-1].message)
    ordered = sorted(libraries.items(), key=lambda item: -item[1].placements)
    return ScanReport(sheet, tree.sheets, dict(ordered), problems, tree.gone)

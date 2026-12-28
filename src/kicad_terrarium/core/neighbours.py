"""What the other projects in a folder use. KiCad gives them all the same library tables."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from kicad_terrarium.core.discover import find_lib_ids, footprint_words
from kicad_terrarium.core.footprints import board_footprint_ids
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.models import by_library
from kicad_terrarium.core.naming import name_alone
from kicad_terrarium.core.project import (
    ProjectError,
    listed_sheets,
    project_schematics,
    projects_sharing_folder,
    root_sheet_of,
    top_level_sheets,
)
from kicad_terrarium.core.sources import WorkflowError

Used = Mapping[str, set[str]]


@dataclass(frozen=True)
class Neighbours:
    """The parts that other projects in the folder use, by library. A seal leaves them alone.

    ``without_library`` are the footprints that they name without saying from where. If this project
    lacks a sheet, what that uses is ``unknown``, so a seal takes nothing out of the project and
    gives no part in it another version. A top-level sheet that one of the projects only has
    ``listed`` may come back, so everything stays for it as well, but copies may change.
    """

    names: tuple[str, ...] = ()
    symbols: Used = field(default_factory=dict)
    footprints: Used = field(default_factory=dict)
    without_library: frozenset[str] = frozenset()
    unknown: bool = False
    listed: bool = False

    @property
    def may_need_more(self) -> bool:
        """Whether a sheet that isn't here may use what no other does.

        Then the copies stay in the project, and the rows of their libraries in the table.
        """
        return self.unknown or self.listed

    def refuse_change(self, library: str, parts: list[str]) -> None:
        """Raise when a seal would give another project, or a missing sheet, other parts."""
        if not parts:
            return
        if self.unknown:
            reason = "a sheet that is missing may need the old one; bring that sheet back first"
        else:
            reason = (
                f"{' or '.join(self.names)} in the same folder uses that too; give each project "
                "its own folder first"
            )
        raise WorkflowError(
            f"{library} would get another version of {', '.join(sorted(parts))}, and {reason}"
        )


def read_neighbours(
    project_file: Path, plan: OperationPlan, *, unknown: bool, listed: bool
) -> Neighbours:
    """Read the other projects in the folder. Each has to be readable, or a seal could harm it."""
    plan.list_folder(project_file.parent, "*.kicad_pro")
    symbols: list[str] = []
    footprints: list[str] = []
    others = projects_sharing_folder(project_file)
    for other in others:
        board = other.with_suffix(".kicad_pcb")
        try:
            top_level_sheets(other)
            root, sheets = root_sheet_of(other), []
            if root.is_file():
                tree = project_schematics(root, project_file=other)
                sheets, listed = tree.sheets, listed or bool(tree.gone)
            elif listed_sheets(other):
                listed = True
            plan.protect(other, *sheets)
            for sheet in sheets:
                text = plan.read_text(sheet)
                symbols += find_lib_ids(text)
                footprints += [word.text for word in footprint_words(text)]
            if board.is_file():
                footprints += board_footprint_ids(plan.read_text(board))
        except (OSError, ValueError, ProjectError) as error:
            raise WorkflowError(
                f"{project_file.name} shares its folder and library tables with {other.name}, "
                f"and kt can't tell which parts that one needs: {error}"
            ) from error
    return Neighbours(
        tuple(other.name for other in others),
        by_library(symbols),
        by_library(name for name in footprints if name_alone(name) is None),
        frozenset(name for used in footprints if (name := name_alone(used))),
        unknown,
        listed,
    )

"""Which libraries kt takes over, rebuilds, copies or leaves alone."""

import pytest

from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS
from kicad_terrarium.core.sources import (
    SourceCase,
    SourceTables,
    WorkflowError,
    plan_sources,
)

MANAGED = '(descr "Managed by kicad-terrarium; mode=sealed; source=Foo")'
SEALED = "${KIPRJMOD}/library/terrarium/Foo.kicad_sym"


def _tables(workspace, kind=SYMBOLS):
    return SourceTables(kind, find_setup(workspace.root), OperationPlan(workspace.project))


@pytest.mark.parametrize(
    ("nickname", "case"),
    [
        ("Mine", SourceCase.OWNED),
        ("Terrarium__Foo", SourceCase.SEALED),
        ("Renamed", SourceCase.OWNED),
        ("Personal", SourceCase.PROJECT_ROW),
        ("Shared", SourceCase.SHARED),
        ("Gone", SourceCase.MISSING),
        ("Unheard", SourceCase.MISSING),
    ],
)
def test_every_kind_of_source_is_recognized(workspace, nickname, case):
    library = workspace.project / "library"
    for path in (library / "Mine", library / "terrarium/Foo", library / "Renamed"):
        workspace.library(path.with_suffix(".kicad_sym"), "A")
    personal = workspace.library(workspace.machine / "Personal.kicad_sym", "A")
    shared = workspace.library(workspace.machine / "Shared.kicad_sym", "A")
    workspace.table(("Shared", shared, ""), ("Gone", shared, ""), where="global")
    workspace.table(
        ("Mine", "${KIPRJMOD}/library/Mine.kicad_sym", ""),
        ("Terrarium__Foo", SEALED, MANAGED),
        ("Renamed", "${KIPRJMOD}/library/Renamed.kicad_sym", MANAGED),
        ("Personal", personal, ""),
        ("Gone", "${KIPRJMOD}/library/Gone.kicad_sym", ""),
    )
    assert _tables(workspace).classify(nickname).case is case


def test_a_linked_library_counts_as_outside_the_project(workspace):
    real = workspace.library(workspace.machine / "Mine.kicad_sym", "A")
    (workspace.project / "library/Mine.kicad_sym").symlink_to(real)
    workspace.table(("Mine", "${KIPRJMOD}/library/Mine.kicad_sym", ""))
    assert _tables(workspace).classify("Mine").case is SourceCase.PROJECT_ROW


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (("Terrarium__Foo", SEALED, ""), "doesn't manage"),
        (("Terrarium__Foo", SEALED, MANAGED + "(disabled)"), "switched off"),
        (("Terrarium__Foo", "${KIPRJMOD}/library/terrarium", MANAGED), "doesn't manage"),
        (("Terrarium__Foo", "${NOT_SET}/Foo.kicad_sym", MANAGED), "isn't defined"),
    ],
)
def test_a_reserved_name_must_really_be_kts_own(workspace, row, message):
    workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", "A")
    shared = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", shared, ""), where="global")
    workspace.table(row)
    with pytest.raises(WorkflowError, match=message):
        plan_sources(_tables(workspace), {"Foo": {"A"}})


@pytest.mark.parametrize("extra", ["", "(disabled)"])
@pytest.mark.parametrize(
    "uri", [SEALED, "${KIPRJMOD}/library/terrarium", "${KIPRJMOD}/library/twin.kicad_sym"]
)
def test_other_rows_that_use_the_same_file_are_found(workspace, uri, extra):
    sealed = workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", "A")
    (workspace.project / "library/twin.kicad_sym").hardlink_to(sealed)
    workspace.table(("Terrarium__Foo", SEALED, MANAGED), ("Mine", uri, extra))
    plan = plan_sources(_tables(workspace), {"Terrarium__Foo": {"A"}})
    assert plan.groups["Terrarium__Foo"].other_users == ["Mine"]


def test_a_footprint_library_at_the_project_root_does_not_block_sealing(workspace):
    workspace.footprint(workspace.project, "Logo")
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Widget")
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.table(("Root", "${KIPRJMOD}", ""), kind="fp")
    plan = plan_sources(_tables(workspace, FOOTPRINTS), {"Parts": {"A"}})
    assert list(plan.groups) == ["Terrarium__Parts"]


def test_the_table_is_left_alone_when_nothing_about_it_changes(workspace):
    workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", "A")
    workspace.library(workspace.project / "library/Mine.kicad_sym", "A")
    table = workspace.table(
        ("Terrarium__Foo", SEALED, MANAGED),
        ("Mine", "${KIPRJMOD}/library/Mine.kicad_sym", ""),
    )
    plan = plan_sources(_tables(workspace), {"Mine": {"A"}, "Terrarium__Foo": {"A"}})
    assert plan.table.apply(table.read_text()) is None

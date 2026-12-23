"""Sealing either finishes correctly or refuses and leaves the project unchanged."""

import json
import os
import subprocess
import sys
from itertools import permutations

import pytest

from kicad_terrarium.core.extract import SymbolConflictError, symbol_blocks
from kicad_terrarium.core.io import MutationError
from kicad_terrarium.core.library import find_symbol_sources
from kicad_terrarium.core.models import Level
from kicad_terrarium.core.portable import ProjectFiles, existing_spelling
from kicad_terrarium.core.project import ProjectError
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import WorkflowError, plan_pluck, plan_seal, plan_sprout

MANAGED = '(descr "Managed by kicad-terrarium; mode=sealed; source=Foo")'
SEALED = "${KIPRJMOD}/library/terrarium/Foo.kicad_sym"
SEALED_PARTS = "${KIPRJMOD}/library/terrarium/footprints/Parts.pretty"


def _part(name, value="x", body=""):
    return f'(symbol "{name}" (property "Value" "{value}"){body})'


def _refused(workspace, message, error=ValueError):
    """Sealing raises this message and changes no file."""
    before = workspace.snapshot()
    with pytest.raises(error, match=message):
        plan_seal(workspace.root).plan.apply()
    assert workspace.snapshot() == before


def _sealed_project(workspace, *held, shared=()):
    """A project already sealed once, next to the shared library it came from."""
    sealed = workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", *held)
    source = workspace.library(workspace.machine / "Foo.kicad_sym", *(shared or held))
    workspace.table(("Foo", source, ""), where="global")
    workspace.table(("Terrarium__Foo", SEALED, MANAGED))
    return sealed


def test_a_child_sheet_cannot_be_sealed_on_its_own(workspace):
    child = workspace.sheet("Terrarium__Foo:A", path=workspace.project / "child.kicad_sch")
    link = '\t(sheet (property "Sheetfile" "child.kicad_sch"))\n'
    workspace.sheet("Terrarium__Foo:A", "Terrarium__Foo:B", extra=link)
    _sealed_project(workspace, "A", "B")
    before = workspace.snapshot()
    with pytest.raises(ProjectError, match="isn't the root sheet of board.kicad_pro"):
        plan_seal(child)
    assert workspace.snapshot() == before


def test_board_and_lock_go_by_the_name_of_the_project_and_not_of_its_sheet(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""))
    workspace.footprint(workspace.machine / "Parts.pretty", "Pad", '(pad "1" smd)')
    workspace.table(("Parts", workspace.machine / "Parts.pretty", ""), kind="fp")
    main = workspace.sheet("Foo:A", path=workspace.project / "main.kicad_sch")
    workspace.root.unlink()
    (workspace.project / "board.kicad_pro").write_text(
        '{"schematic": {"top_level_sheets": [{"filename": "main.kicad_sch"}]}}'
    )
    workspace.board.write_text('(kicad_pcb (footprint "Parts:Pad" (pad "1" smd)))')
    rules = workspace.project / "board.kicad_dru"
    rules.write_text("(version 1)\n(rule r (condition \"A.Library_Link == 'Parts:Pad'\"))")

    lock = workspace.project / "~board.kicad_pro.lck"
    lock.write_text("")
    with pytest.raises(MutationError, match="KiCad appears to have this file open"):
        plan_seal(main).plan.apply()
    lock.unlink()

    plan_seal(main).plan.apply()
    assert "Terrarium__Parts:Pad" in workspace.board.read_text()
    assert "Terrarium__Parts:Pad" in rules.read_text()
    assert verify_project(main).ok


def test_a_project_with_several_top_level_sheets_is_refused(workspace):
    workspace.sheet(path=workspace.project / "second.kicad_sch")
    (workspace.project / "board.kicad_pro").write_text(
        '{"schematic": {"top_level_sheets": [{"filename": "board.kicad_sch"},'
        ' {"filename": "second.kicad_sch"}]}}'
    )
    _refused(workspace, "2 top-level sheets", ProjectError)


def test_two_projects_in_one_folder_are_refused(workspace):
    workspace.sheet(path=workspace.project / "other.kicad_sch")
    (workspace.project / "other.kicad_pro").write_text("{}")
    _refused(workspace, "shares its folder and library tables with other.kicad_pro")


def test_two_used_sources_that_disagree_are_a_conflict(workspace):
    _sealed_project(workspace, _part("A", "old"), shared=[_part("A", "new")])
    workspace.sheet("Foo:A", "Terrarium__Foo:A")
    _refused(workspace, "define A differently", SymbolConflictError)


def test_moving_every_placement_to_the_new_version_replaces_the_old_copy(workspace):
    sealed = _sealed_project(workspace, _part("A", "old"), "B", shared=[_part("A", "new")])
    workspace.sheet("Foo:A")
    result = plan_seal(workspace.root)
    [library] = result.libraries
    assert (library.replaced, library.removed) == (("A",), ("B",))
    result.plan.apply()
    assert symbol_blocks(sealed.read_text()) == {"A": _part("A", "new")}


def test_parents_that_disagree_are_a_conflict_too(workspace):
    child = '(symbol "{}" (extends "Base"))'
    _sealed_project(
        workspace,
        _part("Base", "old"),
        child.format("One"),
        shared=[_part("Base", "new"), child.format("Two")],
    )
    workspace.sheet("Terrarium__Foo:One", "Foo:Two")
    _refused(workspace, "define Base differently", SymbolConflictError)


def test_a_sheet_whose_own_copies_disagree_is_refused(workspace):
    _sealed_project(workspace, "A")
    workspace.sheet("Foo:A", "Terrarium__Foo:A")
    text = workspace.root.read_text()
    workspace.root.write_text(
        text.replace('(symbol "Foo:A")', '(symbol "Foo:A" (property "Value" "edited"))', 1)
    )
    _refused(workspace, "own copies differ.*Update Symbols from Library")


def test_two_footprint_sources_that_disagree_are_a_conflict(workspace):
    old = workspace.project / "library/terrarium/footprints/Parts.pretty"
    workspace.footprint(old, "Widget", '(pad "1")')
    workspace.footprint(workspace.machine / "Parts.pretty", "Widget", '(pad "2")')
    workspace.table(("Parts", workspace.machine / "Parts.pretty", ""), kind="fp", where="global")
    workspace.table(("Terrarium__Parts", SEALED_PARTS, MANAGED), kind="fp")
    workspace.board.write_text(
        '(kicad_pcb (footprint "Parts:Widget") (footprint "Terrarium__Parts:Widget"))'
    )
    _refused(workspace, "define the footprint Widget differently")


def test_an_old_symbol_that_would_change_meaning_is_not_filed_under_a_new_version(workspace):
    folder = workspace.machine / "Foo.kicad_symdir"
    blank = '(symbol "Old" (symbol "Old_1_1" (pin (name "~") (number "1"))))'
    workspace.library(folder / "Old.kicad_sym", blank, version="20231120")
    workspace.library(folder / "New.kicad_sym", "New", version="20251024")
    workspace.table(("Foo", folder, ""), where="global")
    workspace.sheet("Foo:Old", "Foo:New")
    _refused(workspace, "kicad-cli sym upgrade")

    workspace.sheet("Foo:Old")
    plan_seal(workspace.root).plan.apply()
    sealed = workspace.project / "library/terrarium/Foo.kicad_sym"
    assert "(version 20231120)" in sealed.read_text()


def test_a_pin_map_is_refused_by_every_command_that_copies_symbols(workspace):
    mapped = _part("A", body=' (pin_maps (pin_map "x"))')
    source = workspace.library(workspace.machine / "Foo.kicad_sym", mapped)
    workspace.table(("Foo", source, ""), where="global")
    workspace.sheet("Foo:A")
    _refused(workspace, "pin map.*can't seal")
    [chosen] = find_symbol_sources(source, "A")
    with pytest.raises(WorkflowError, match="pin map"):
        plan_pluck(chosen, workspace.root)
    with pytest.raises(WorkflowError, match="pin map"):
        plan_sprout(chosen, workspace.machine / "vault")


def test_design_block_groups_keep_their_link(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""), where="global")
    group = '\t(group "Filter" (lib_id "Foo:Filter"))\n'
    workspace.sheet("Foo:A", extra=group)
    plan_seal(workspace.root).plan.apply()
    assert group in workspace.root.read_text()
    assert verify_project(workspace.root).ok


def test_a_linked_sheet_table_or_library_is_never_written_through(workspace):
    _sealed_project(workspace, "A", "B")
    workspace.sheet("Terrarium__Foo:A")
    sealed = workspace.project / "library/terrarium"
    elsewhere = workspace.project / "elsewhere"
    sealed.rename(elsewhere)
    sealed.symlink_to(elsewhere)
    _refused(workspace, "is a link to", MutationError)
    assert "B" in symbol_blocks((elsewhere / "Foo.kicad_sym").read_text())


def test_an_unused_footprint_that_is_a_link_is_not_followed(workspace):
    precious = workspace.footprint(workspace.machine / "Precious.pretty", "Old")
    folder = workspace.project / "library/terrarium/footprints/Parts.pretty"
    workspace.footprint(folder, "Widget")
    (folder / "Old.kicad_mod").symlink_to(precious)
    workspace.table(("Terrarium__Parts", SEALED_PARTS, MANAGED), kind="fp")
    workspace.board.write_text('(kicad_pcb (footprint "Terrarium__Parts:Widget"))')
    _refused(workspace, "is a link to", MutationError)
    assert precious.is_file()


@pytest.mark.parametrize("held", [["Precious"], ["A", "Precious"], [_part("A", "other")]])
def test_an_unregistered_library_in_the_way_is_not_taken_over(workspace, held):
    workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", *held)
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""), where="global")
    workspace.sheet("Foo:A")
    _refused(workspace, "sym-lib-table doesn't register it as Terrarium__Foo")


@pytest.mark.parametrize("held", [["Precious"], ["Widget", "Precious"], ["Widget changed"]])
def test_an_unregistered_footprint_folder_in_the_way_is_not_taken_over(workspace, held):
    for name in held:
        name, _, changed = name.partition(" ")
        folder = workspace.project / "library/terrarium/footprints/Parts.pretty"
        workspace.footprint(folder, name, f'(descr "{changed}")')
    workspace.footprint(workspace.machine / "Parts.pretty", "Widget", '(descr "")')
    workspace.table(("Parts", workspace.machine / "Parts.pretty", ""), kind="fp", where="global")
    workspace.board.write_text('(kicad_pcb (footprint "Parts:Widget"))')
    _refused(workspace, "fp-lib-table doesn't register it as Terrarium__Parts")


CUT_OFF = """
import os, sys
from pathlib import Path
from kicad_terrarium.core.workflows import plan_seal

plan = plan_seal(Path(sys.argv[1])).plan
left, replace = int(sys.argv[2]), os.replace


def replace_until_the_cut(*paths):
    global left
    if left == 0:
        os._exit(9)
    left -= 1
    replace(*paths)


os.replace = replace_until_the_cut
plan.apply()
"""


@pytest.mark.parametrize("replaced", range(8))
def test_a_seal_that_was_cut_off_is_finished_by_the_next_one(workspace, replaced):
    parts = _modelled_board(workspace)
    (parts / "models").mkdir()
    (parts / "models/part.step").write_text("model")
    workspace.footprint(parts, "Other")
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""), where="global")
    workspace.sheet("Foo:A", footprint="Parts:Other")
    before = workspace.snapshot()
    assert len(plan_seal(workspace.root).plan.changes) == 8

    command = [sys.executable, "-c", CUT_OFF, str(workspace.root), str(replaced)]
    assert subprocess.run(command, check=False).returncode == 9
    assert list(workspace.project.rglob(".*.tmp"))
    assert set(before.values()) <= set(workspace.snapshot().values())

    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok
    assert plan_seal(workspace.root).plan.changes == []
    assert set(before.values()) <= set(workspace.snapshot().values())
    assert os.name == "nt" or not list(workspace.project.rglob(".*.tmp"))


def test_pluck_does_not_take_over_an_unregistered_library(workspace):
    existing = workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", "Mine")
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    [chosen] = find_symbol_sources(source, "A")
    before = workspace.snapshot()
    with pytest.raises(WorkflowError, match=f"{existing} already exists"):
        plan_pluck(chosen, workspace.root)
    assert workspace.snapshot() == before


def test_a_file_with_a_second_name_is_only_refused_when_it_would_change(workspace):
    _sealed_project(workspace, "A", "B")
    workspace.table(("Terrarium__Foo", SEALED, MANAGED), ("Alias", SEALED, ""))
    workspace.sheet("Terrarium__Foo:A", "Terrarium__Foo:B", "Alias:A")
    assert plan_seal(workspace.root).plan.changes == []

    workspace.sheet("Terrarium__Foo:A", "Alias:B")
    _refused(workspace, "also registered as Alias")


def test_a_footprint_folder_with_a_second_name_is_not_pruned(workspace):
    folder = workspace.project / "library/terrarium/footprints/Parts.pretty"
    workspace.footprint(folder, "Widget")
    workspace.footprint(folder, "Other")
    workspace.table(
        ("Terrarium__Parts", SEALED_PARTS, MANAGED), ("Alias", SEALED_PARTS, ""), kind="fp"
    )
    workspace.board.write_text('(kicad_pcb (footprint "Terrarium__Parts:Widget"))')
    _refused(workspace, "also registered as Alias")


def test_a_library_that_kicad_saved_again_is_not_rewritten(workspace):
    sealed = _sealed_project(workspace, "A", "B")
    workspace.sheet("Terrarium__Foo:A", "Terrarium__Foo:B")
    sealed.write_text(sealed.read_text().replace(")", ') (generator "kicad_symbol_editor")', 1))
    assert plan_seal(workspace.root).plan.changes == []


def test_footprints_that_will_be_removed_are_named_first(workspace):
    folder = workspace.project / "library/terrarium/footprints/Parts.pretty"
    workspace.footprint(folder, "Widget")
    workspace.footprint(folder, "Unused")
    workspace.table(("Terrarium__Parts", SEALED_PARTS, MANAGED), kind="fp")
    workspace.board.write_text('(kicad_pcb (footprint "Terrarium__Parts:Widget"))')
    result = plan_seal(workspace.root)
    [library] = result.libraries
    assert library.removed == ("Unused",)
    result.plan.apply()
    assert [path.name for path in folder.glob("*.kicad_mod")] == ["Widget.kicad_mod"]


@pytest.mark.parametrize(
    ("board", "advice"),
    [
        (["Parts:widget"], "no longer uses Widget, so delete"),
        (["Parts:widget", "Terrarium__Parts:Widget"], "rename one of them"),
    ],
)
def test_footprints_that_differ_only_in_letter_case_are_refused(workspace, board, advice):
    folder = workspace.project / "library/terrarium/footprints/Parts.pretty"
    workspace.footprint(folder, "Widget", '(pad "old")')
    shared = workspace.machine / "Parts.pretty"
    workspace.footprint(shared, "widget", '(pad "new")')
    workspace.table(("Parts", shared, ""), kind="fp", where="global")
    workspace.table(("Terrarium__Parts", SEALED_PARTS, MANAGED), kind="fp")
    links = " ".join(f'(footprint "{item}")' for item in board)
    workspace.board.write_text(f"(kicad_pcb {links})")
    _refused(workspace, advice)


def _modelled_board(workspace, path="models/part.step"):
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Widget", f'(model "{path}")')
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.board.write_text(f'(kicad_pcb (footprint "Parts:Widget" (model "{path}")))')
    return parts


def test_seal_names_a_model_of_somebodys_own_that_it_cannot_find(workspace):
    """On the computer that has the file, the same path is copied."""
    path = "${KICAD10_3DMODEL_DIR}/Mine.3dshapes/mine.step"
    _modelled_board(workspace, path)
    assert plan_seal(workspace.root).missing_models == (path,)


@pytest.mark.parametrize("places", [("project",), ("library",), ("project", "library")])
def test_relative_models_are_found_where_kicad_finds_them(workspace, places):
    parts = _modelled_board(workspace)
    for place in places:
        model = (workspace.project if place == "project" else parts) / "models/part.step"
        model.parent.mkdir()
        model.write_text("same")
    plan_seal(workspace.root).plan.apply()
    expected = "models/part.step" if "project" in places else "library/terrarium/models/"
    assert f"${{KIPRJMOD}}/{expected}" in workspace.board.read_text()
    assert verify_project(workspace.root).ok


def test_two_different_models_for_one_path_are_refused(workspace):
    parts = _modelled_board(workspace)
    for folder, content in ((workspace.project, "one"), (parts, "two")):
        (folder / "models").mkdir()
        (folder / "models/part.step").write_text(content)
    _refused(workspace, "either of two different files")


def test_a_model_that_appears_before_applying_stops_the_plan(workspace):
    parts = _modelled_board(workspace)
    (parts / "models").mkdir()
    (parts / "models/part.step").write_text("beside the footprint")
    result = plan_seal(workspace.root)
    (workspace.project / "models").mkdir()
    (workspace.project / "models/part.step").write_text("now KiCad uses this one")
    before = workspace.snapshot()
    with pytest.raises(MutationError, match="run the command again"):
        result.plan.apply()
    assert workspace.snapshot() == before


@pytest.mark.parametrize("changed", ["source", "table", "settings", "project", "sheet", "neighbor"])
def test_a_seal_plan_is_dropped_when_anything_it_read_changes(workspace, changed):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    table = workspace.table(("Foo", source, ""), where="global")
    settings = workspace.settings / "kicad_common.json"
    settings.write_text("{}")
    workspace.sheet("Foo:A")
    plan = plan_seal(workspace.root).plan
    target = {
        "source": source,
        "table": table,
        "settings": settings,
        "project": workspace.project / "board.kicad_pro",
        "sheet": workspace.root,
        "neighbor": workspace.project / "new.kicad_pro",
    }[changed]
    target.write_text((target.read_text() if target.exists() else "") + " ")
    before = workspace.snapshot()
    with pytest.raises(MutationError, match="run the command again"):
        plan.apply()
    assert workspace.snapshot() == before


def test_a_second_seal_has_nothing_to_do(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B")
    own = workspace.library(workspace.project / "library/Mine.kicad_sym", "M")
    workspace.table(("Foo", source, ""), where="global")
    workspace.table(("Mine", own, ""))
    workspace.sheet("Mine:M", "Foo:B")
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok
    assert plan_seal(workspace.root).plan.changes == []


def test_sprout_refuses_vaults_it_would_break(workspace):
    source = workspace.library(workspace.project / "library/Mine.kicad_sym", "A")
    [chosen] = find_symbol_sources(source, "A")
    vault = workspace.machine / "vault"
    workspace.library(vault / "Unpacked.kicad_symdir/X.kicad_sym", "X")
    workspace.library(vault / "Passives.kicad_sym", "R")
    with pytest.raises(WorkflowError, match="unpacked library"):
        plan_sprout(chosen, vault / "Unpacked.kicad_symdir")
    with pytest.raises(WorkflowError, match="unpacked library"):
        plan_sprout(chosen, vault, library="Unpacked")
    with pytest.raises(WorkflowError, match="--library Passives to use it"):
        plan_sprout(chosen, vault, library="passives")


def test_sprout_adds_to_the_library_of_that_name_wherever_it_is(workspace):
    source = workspace.library(workspace.project / "library/sensors/Air.kicad_sym", "A")
    [chosen] = find_symbol_sources(workspace.project, "A")
    vault = workspace.machine / "vault"
    vault.mkdir()

    def destination():
        return plan_sprout(chosen, vault).destination.relative_to(vault).as_posix()

    assert destination() == "Air.kicad_sym"
    workspace.library(vault / "gas/Air.kicad_sym", "B")
    assert destination() == "gas/Air.kicad_sym"
    workspace.library(vault / "old/Air.kicad_sym", "B")
    with pytest.raises(WorkflowError, match="gas/Air, old/Air; choose one with --library"):
        destination()
    workspace.library(vault / "sensors/Air.kicad_sym", "B")
    assert destination() == "sensors/Air.kicad_sym"
    [plain] = find_symbol_sources(source, "A")
    assert plan_sprout(plain, vault, library="gas/Air").destination == vault / "gas/Air.kicad_sym"


def test_sprout_follows_a_link_the_user_configured_as_the_vault(workspace):
    source = workspace.library(workspace.project / "library/Mine.kicad_sym", "A")
    [chosen] = find_symbol_sources(source, "A")
    real = workspace.library(workspace.machine / "synced/vault.kicad_sym", "R")
    link = workspace.machine / "vault.kicad_sym"
    link.symlink_to(real)
    plan_sprout(chosen, link).plan.apply()
    assert set(symbol_blocks(real.read_text())) == {"R", "A"}
    assert link.is_symlink()


def test_a_library_in_the_project_that_no_table_lists_gets_registered(workspace):
    path = workspace.library(workspace.project / "library/Mine.kicad_sym", "A", "B")
    workspace.sheet("Mine:A")
    before = path.read_bytes()
    result = plan_seal(workspace.root)
    [library] = result.libraries
    assert (library.nickname, library.registered) == ("Mine", path)
    result.plan.apply()
    assert (
        '(uri "${KIPRJMOD}/library/Mine.kicad_sym")'
        in (workspace.project / "sym-lib-table").read_text()
    )
    assert path.read_bytes() == before
    assert verify_project(workspace.root).ok


def test_an_unregistered_footprint_library_is_registered_with_its_models(workspace):
    folder = workspace.project / "parts/Mine.pretty"
    workspace.footprint(folder, "Pad", '(model "part.step")')
    (folder / "part.step").write_text("ISO-10303-21;")
    workspace.board.write_text('(kicad_pcb (footprint "Mine:Pad" (model "part.step")))')
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).diagnostics == []
    assert "${KIPRJMOD}/parts/Mine.pretty/part.step" in workspace.board.read_text()


def test_several_unregistered_libraries_with_one_name_are_refused(workspace):
    workspace.library(workspace.project / "library/Mine.kicad_sym", "A")
    workspace.library(workspace.project / "vendor/Mine.kicad_sym", "A")
    workspace.sheet("Mine:A")
    _refused(workspace, "library/Mine.kicad_sym, vendor/Mine.kicad_sym")


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (None, "isn't registered in the project's sym-lib-table or in .*10.0/sym-lib-table"),
        ("${NOPE}/Mine.kicad_sym", "the path variable .*NOPE.* isn't defined"),
        ("/gone/Mine.kicad_sym", "at /gone/Mine.kicad_sym, which doesn't exist"),
        ("empty", "looked in .*Mine.kicad_sym"),
    ],
)
def test_a_missing_part_comes_with_the_reason(workspace, row, reason):
    if row == "empty":
        row = workspace.library(workspace.machine / "Mine.kicad_sym", "Other")
    workspace.table(*([("Mine", row, "")] if row else []), where="global")
    without_its_copy = workspace.sheet("Mine:A").read_text().replace('(symbol "Mine:A")', "")
    workspace.root.write_text(without_its_copy)
    _refused(workspace, f"missing definition.*: A; .*{reason}")


@pytest.mark.parametrize(
    ("footprint", "reason"),
    [
        ("Parts:", "invalid footprint ID: 'Parts:'. In KiCad, choose another footprint or none"),
        ("me/Parts:Pad", "unsafe library nickname: 'me/Parts'. In KiCad, take that footprint from"),
    ],
)
def test_a_footprint_that_no_file_can_be_named_after_is_refused(workspace, footprint, reason):
    symbols = [f"Foo:{name}" for name in "ABCD"]
    _sealed_project(workspace, *"ABCD")
    workspace.sheet(symbols[0], footprint=footprint)
    _refused(workspace, f"^U1 has an {reason}")
    workspace.sheet(*symbols, footprint=footprint)
    _refused(workspace, f"^U1, U2, U3 and 1 more have an {reason}")


def test_the_place_a_part_is_copied_from_is_part_of_the_result(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""), where="global")
    workspace.sheet("Foo:A")
    result = plan_seal(workspace.root)
    assert result.libraries[0].origins == (source,)
    assert str(result.setup.version) == "10.0"


def test_a_relative_path_to_a_stock_model_becomes_a_stock_path(workspace):
    model = "Resistor_SMD.3dshapes/R_0603_1608Metric.wrl"
    _modelled_board(workspace, model)
    plan_seal(workspace.root).plan.apply()
    assert f'"${{KICAD10_3DMODEL_DIR}}/{model}"' in workspace.board.read_text()
    assert verify_project(workspace.root).diagnostics == []


def test_a_model_beside_the_project_folder_is_copied_in(workspace):
    (workspace.project.parent / "shared.step").write_text("shared")
    _modelled_board(workspace, "${KIPRJMOD}/../shared.step")
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).diagnostics == []


def test_a_users_own_model_in_kicads_folder_is_copied(workspace, monkeypatch):
    share = workspace.machine / "share"
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(share))
    model = share / "3dmodels/Mine.3dshapes/mine.step"
    model.parent.mkdir(parents=True)
    model.write_text("mine")
    _modelled_board(workspace, "${KICAD10_3DMODEL_DIR}/Mine.3dshapes/mine.step")
    plan_seal(workspace.root).plan.apply()
    monkeypatch.delenv("KICAD_TERRARIUM_SHARE")
    assert "${KIPRJMOD}/library/terrarium/models/" in workspace.board.read_text()
    assert verify_project(workspace.root).diagnostics == []


def _borrowed_from_everywhere(workspace):
    """A project with a symbol, a footprint, and a 3D model that only this machine has."""
    symbols = workspace.library(workspace.machine / "Mine.kicad_sym", "A")
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Pad", f'(model "{workspace.machine}/body.step")')
    (workspace.machine / "body.step").write_text("solid")
    workspace.table(("Mine", symbols, ""))
    workspace.table(("Parts", parts, ""), kind="fp")
    workspace.sheet("Mine:A", footprint="Parts:Pad")
    return find_symbol_sources(symbols, "A")


@pytest.mark.parametrize(
    "folder", ["Library", "library/Terrarium", "LIBRARY/terrarium/Models/PARTS", "library/x"]
)
def test_kt_uses_the_folder_that_is_there_in_any_spelling(workspace, folder):
    """On Linux it would create a second one beside it, and the tables would name the first."""
    [chosen] = _borrowed_from_everywhere(workspace)
    (workspace.project / "library").rmdir()
    (workspace.project / folder).mkdir(parents=True)
    plan_seal(workspace.root).plan.apply()
    plan_pluck(chosen, workspace.root).plan.apply()
    assert verify_project(workspace.root).diagnostics == []
    assert plan_seal(workspace.root).plan.changes == []
    folders = [item for item in workspace.project.rglob("*") if item.is_dir()]
    names = [str(item.relative_to(workspace.project)) for item in folders]
    assert folder in names and len({name.casefold() for name in names}) == len(names)


def test_kt_always_takes_the_same_one_of_several_spellings(tmp_path, monkeypatch):
    """Only Linux can have them side by side, and it names them in no order."""
    for names in permutations(("Library", "LIBRARY", "LiBrary")):
        monkeypatch.setattr(ProjectFiles, "names", lambda *_, names=names: names)
        assert existing_spelling(tmp_path, tmp_path / "library") == tmp_path / "LIBRARY"


@pytest.mark.parametrize("kind", ["sym", "fp"])
@pytest.mark.parametrize("first", ["there already", "new as well"])
def test_libraries_whose_names_differ_only_in_case_are_refused(workspace, kind, first):
    """Most Mac and Windows disks would mix the two up, and Linux wouldn't."""
    for name in ("Parts", "parts"):
        folder = workspace.machine / name.replace("p", "small-p")
        workspace.library(folder / f"{name}.kicad_sym", "A")
        workspace.footprint(folder / f"{name}.pretty", name)
        source = folder / f"{name}{'.kicad_sym' if kind == 'sym' else '.pretty'}"
        table = workspace.settings / f"{kind}-lib-table"
        rows = table.read_text().splitlines()[2:-1] if table.exists() else []
        workspace.table((name, source, ""), kind=kind, where="machine")
        lines = table.read_text().splitlines()
        table.write_text("\n".join([*lines[:2], *rows, *lines[2:]]))
        if name == "Parts" and first == "there already":
            _place(workspace, kind, "Parts")
            plan_seal(workspace.root).plan.apply()
    held = "Terrarium__Parts" if first == "there already" else "Parts"
    _place(workspace, kind, held, "parts")
    _refused(workspace, "Parts.* and parts.* differ only in upper and lower case.*rename one")


def _place(workspace, kind, *libraries):
    if kind == "sym":
        workspace.sheet(*(f"{name}:A" for name in libraries))
        return
    names = (f"{name}:{name.removeprefix('Terrarium__')}" for name in libraries)
    placed = " ".join(f'(footprint "{name}")' for name in names)
    workspace.board.write_text(f"(kicad_pcb {placed})")


def _named_in_rules(workspace, rule):
    source = workspace.machine / "Parts.pretty"
    workspace.footprint(source, "Pad")
    workspace.table(("Parts", source, ""), kind="fp")
    workspace.board.write_text('(kicad_pcb (footprint "Parts:Pad"))')
    rules = workspace.root.with_suffix(".kicad_dru")
    rules.write_text(f'(version 1)\n(rule "mine" (condition "{rule}"))\n')
    return rules


def test_design_rules_follow_a_library_to_its_new_name(workspace):
    rule = "A.memberOfFootprint('{0}:Pad') || A.Library_Link == '{0}:*' || A.Reference == 'P*'"
    rules = _named_in_rules(workspace, rule.format("Parts"))
    plan_seal(workspace.root).plan.apply()
    assert rule.format("Terrarium__Parts") in rules.read_text()
    assert plan_seal(workspace.root).plan.changes == []


def test_an_apostrophe_in_a_rules_name_or_a_comment_opens_no_quote(workspace):
    """Otherwise the rule keeps the old library name, and stops working without a word."""
    rules = _named_in_rules(workspace, "")
    text = """(version 1)
  # that's what 'Parts:Pad' is for
(rule "don't crowd the sensor" (condition "A.memberOfFootprint('{0}:Pad')"))
(rule plain (condition A.Library_Link=='{0}:Pad'))
"""
    rules.write_text(text.format("Parts"))
    plan_seal(workspace.root).plan.apply()
    assert rules.read_text() == text.format("Terrarium__Parts")


@pytest.mark.parametrize("pattern", ["Par*:Pad", "parts:Pad", "Terrarium__*:Pad"])
def test_a_rule_that_would_cover_other_footprints_stops_the_seal(workspace, pattern):
    """Otherwise a board that breaks the designer's own rule would pass."""
    _named_in_rules(workspace, f"A.Library_Link == '{pattern}'")
    before = workspace.snapshot()
    with pytest.raises(WorkflowError, match="board.kicad_dru: the rule for"):
        plan_seal(workspace.root)
    assert workspace.snapshot() == before


@pytest.mark.parametrize(
    ("kind", "condition", "stays"),
    [
        ("FOOTPRINT", "Parts:Pad", False),
        ("CUSTOM", "A.memberOfFootprint('Parts:Pad')", False),
        ("FOOTPRINT-1", "*:Pad", True),
        ("FOOTPRINT", "Terrarium__Parts:Pad", True),
        ("CUSTOM", "A.Reference == 'P*'", True),
        ("FOOTPRINT_FIELD", "Parts:Pad", True),
    ],
)
def test_a_component_class_never_loses_its_parts_silently(workspace, kind, condition, stays):
    """KiCad turns the condition into a rule on the footprint's library name."""
    _named_in_rules(workspace, "A.Reference == 'P*'")
    named = {"component_class": "HOT", "conditions": {kind: {"primary": condition}}}
    settings = {"component_class_settings": {"assignments": [named]}}
    workspace.root.with_suffix(".kicad_pro").write_text(json.dumps(settings))
    before = workspace.snapshot()
    if stays:
        plan_seal(workspace.root).plan.apply()
        assert verify_project(workspace.root).ok
        return
    with pytest.raises(WorkflowError, match="the component class HOT: 'Parts:Pad' would"):
        plan_seal(workspace.root)
    assert workspace.snapshot() == before


def test_a_seal_that_was_cut_off_after_the_design_rules_can_be_finished(workspace):
    rules = _named_in_rules(workspace, "A.Library_Link == 'Parts:Pad'")
    rules.write_text(rules.read_text().replace("Parts:", "Terrarium__Parts:"))
    plan_seal(workspace.root).plan.apply()
    assert "'Terrarium__Parts:Pad'" in rules.read_text()
    assert verify_project(workspace.root).ok


def _sealed_without_its_rules(workspace, rule):
    """What kt 0.2.0 left: the library has its new name, and the design rules have the old one."""
    rules = _named_in_rules(workspace, "")
    plan_seal(workspace.root).plan.apply()
    assert plan_seal(workspace.root).plan.changes == []
    rules.write_text(f'(version 1)\n(rule "mine" (condition "{rule}"))\n')
    return rules


def test_design_rules_that_an_older_version_left_behind_catch_up(workspace):
    rule = "A.memberOfFootprint('{0}:Pad') || A.memberOfFootprint('{0}:Other')"
    rules = _sealed_without_its_rules(workspace, rule.format("Parts"))
    [change] = plan_seal(workspace.root).plan.changes
    assert change.path == rules
    plan_seal(workspace.root).plan.apply()
    assert rule.format("Terrarium__Parts") in rules.read_text()
    assert plan_seal(workspace.root).plan.changes == []


@pytest.mark.parametrize("where", ["machine", "project"])
def test_an_old_name_in_a_rule_that_is_used_again(workspace, where):
    """A new part of the old library goes to the same copy. A library of the project doesn't."""
    rules = _sealed_without_its_rules(workspace, "A.memberOfFootprint('Parts:*')")
    parts = getattr(workspace, where) / "Parts.pretty"
    workspace.footprint(parts, "Hole")
    workspace.table(("Parts", parts, ""), kind="fp", where="machine")
    workspace.board.write_text(
        '(kicad_pcb (footprint "Terrarium__Parts:Pad") (footprint "Parts:Hole"))'
    )
    plan_seal(workspace.root).plan.apply()
    expected = "Parts:*" if where == "project" else "Terrarium__Parts:*"
    assert f"'{expected}'" in rules.read_text()


@pytest.mark.parametrize(("library", "covered"), [("Resistor_SMD", False), ("*", True)])
def test_a_rule_has_to_cover_an_old_copy_beside_kicads_own_library(workspace, library, covered):
    """kt 0.2.0 copied KiCad's parts too, and new ones come from KiCad again."""
    name = "Resistor_SMD:R_0603_1608Metric"
    copies = workspace.project / "library/terrarium/footprints/Resistor_SMD.pretty"
    workspace.footprint(copies, "R_0603_1608Metric")
    row = SEALED_PARTS.replace("Parts.pretty", "Resistor_SMD.pretty")
    workspace.table(("Terrarium__Resistor_SMD", row, MANAGED), kind="fp")
    workspace.board.write_text(f'(kicad_pcb (footprint "Terrarium__{name}") (footprint "{name}"))')
    rules = workspace.root.with_suffix(".kicad_dru")
    rules.write_text(f"""(rule "r" (condition "A.memberOfFootprint('{library}:R_*')"))""")
    if covered:
        assert plan_seal(workspace.root).plan.changes == []
    else:
        _refused(workspace, r"'Resistor_SMD:R_\*' would no longer cover Resistor_SMD:R_0603")


@pytest.mark.parametrize(("pattern", "stays"), [("Par*:Pad", False), ("Terra*:Pad", True)])
def test_a_pattern_that_an_older_version_disconnected_is_named(workspace, pattern, stays):
    _sealed_without_its_rules(workspace, f"A.memberOfFootprint('{pattern}')")
    if stays:
        assert plan_seal(workspace.root).plan.changes == []
        return
    _refused(workspace, "'Par.*:Pad' would no longer cover Parts:Pad under its new name")


def test_a_component_class_that_an_older_version_emptied_is_named(workspace):
    _sealed_without_its_rules(workspace, "A.Reference == 'P*'")
    named = {"component_class": "HOT", "conditions": {"FOOTPRINT": {"primary": "Parts:Pad"}}}
    settings = {"component_class_settings": {"assignments": [named]}}
    workspace.root.with_suffix(".kicad_pro").write_text(json.dumps(settings))
    _refused(workspace, "the component class HOT: 'Parts:Pad' would no longer cover")


def test_only_copies_that_everybody_has_an_original_of_are_hidden(workspace, monkeypatch):
    """A copy of the user's own library is the only one that others can place parts from."""
    share = workspace.machine / "share"
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(share))
    stock = workspace.library(share / "symbols/Device.kicad_sym", "R")
    mine = workspace.library(workspace.machine / "Mine.kicad_sym", "A")
    workspace.table(("Device", stock, ""), ("Mine", mine, ""), where="machine")
    workspace.sheet("Device:R", "Mine:A")
    plan_seal(workspace.root, Level.SEALED).plan.apply()
    rows = (workspace.project / "sym-lib-table").read_text().splitlines()
    assert ["(hidden)" in row for row in rows if "Terrarium__Device" in row] == [True]
    assert ["(hidden)" in row for row in rows if "Terrarium__Mine" in row] == [False]


def test_a_file_that_is_not_utf8_is_named(workspace):
    source = workspace.machine / "Parts.pretty"
    workspace.footprint(source, "Pad").write_bytes(b'(footprint "Pad" (descr "10 \xb5F"))')
    workspace.table(("Parts", source, ""), kind="fp")
    workspace.board.write_text('(kicad_pcb (footprint "Parts:Pad"))')
    with pytest.raises(ValueError, match="Pad.kicad_mod isn't UTF-8 text"):
        plan_seal(workspace.root)


def test_a_broken_footprint_file_is_named(workspace):
    source = workspace.machine / "Parts.pretty"
    workspace.footprint(source, "Pad").write_text('(footprint "Pad"')
    workspace.table(("Parts", source, ""), kind="fp")
    workspace.board.write_text('(kicad_pcb (footprint "Parts:Pad"))')
    with pytest.raises(WorkflowError, match="cannot read the footprint .*Pad.kicad_mod"):
        plan_seal(workspace.root)


def test_a_library_that_leaves_the_projects_table_is_named(workspace):
    mine = workspace.library(workspace.machine / "Mine.kicad_sym", "A", "B")
    workspace.table(("Mine", mine, ""))
    workspace.sheet("Mine:A")
    assert [item.dropped for item in plan_seal(workspace.root).libraries] == [("Mine",)]
    workspace.table()
    workspace.table(("Mine", mine, ""), where="machine")
    assert [item.dropped for item in plan_seal(workspace.root).libraries] == [()]

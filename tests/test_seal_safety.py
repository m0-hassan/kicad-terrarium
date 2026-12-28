"""Sealing either finishes correctly or refuses and leaves the project unchanged."""

import json
import os
import re
import subprocess
import sys
from itertools import permutations

import pytest

from kicad_terrarium.core.audit import audit_project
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
    link = '\t(sheet (property "Sheetname" "S") (property "Sheetfile" "child.kicad_sch"))\n'
    workspace.sheet("Terrarium__Foo:A", "Terrarium__Foo:B", extra=link)
    _sealed_project(workspace, "A", "B")
    before = workspace.snapshot()
    with pytest.raises(ProjectError, match="isn't the root sheet of board.kicad_pro"):
        plan_seal(child)
    assert workspace.snapshot() == before


def test_board_and_lock_go_by_the_name_of_the_project_and_not_of_its_sheet(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""))
    workspace.footprint(workspace.machine / "Parts.pretty", "Pad", '(pad "1" smd rect)')
    workspace.table(("Parts", workspace.machine / "Parts.pretty", ""), kind="fp")
    main = workspace.sheet("Foo:A", path=workspace.project / "main.kicad_sch")
    workspace.root.unlink()
    (workspace.project / "board.kicad_pro").write_text(
        '{"schematic": {"top_level_sheets": [{"filename": "main.kicad_sch"}]}}'
    )
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Parts:Pad" (pad "1" smd rect)))'
    )
    rules = workspace.project / "board.kicad_dru"
    rules.write_text("(version 1)\n(rule r (condition \"A.Library_Link == 'Parts:Pad'\"))")

    lock = workspace.project / "~board.kicad_pro.lck"
    lock.write_text("")
    with pytest.raises(
        MutationError, match=r"KiCad appears to have board.kicad_\w+ open.*you can delete"
    ):
        plan_seal(main).plan.apply()
    lock.unlink()

    plan_seal(main).plan.apply()
    assert "Terrarium__Parts:Pad" in workspace.board.read_text()
    assert "Terrarium__Parts:Pad" in rules.read_text()
    assert verify_project(main).ok


def test_all_top_level_sheets_are_sealed_together(workspace):
    """KiCad 10 lets a project have several. A part that only the second one uses stays."""
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B", "C")
    workspace.table(("Foo", source, ""))
    workspace.sheet("Foo:A")
    second = workspace.sheet("Foo:B", path=workspace.project / "second.kicad_sch")
    workspace.list_sheets("board.kicad_sch", "second.kicad_sch")

    plan_seal(workspace.root).plan.apply()
    sealed = workspace.project / "library/terrarium/Foo.kicad_sym"
    assert symbol_blocks(sealed.read_text()).keys() == {"A", "B"}
    assert '(lib_id "Terrarium__Foo:B")' in second.read_text()
    assert verify_project(workspace.root).ok and verify_project(second).ok
    assert not plan_seal(second).plan.changes


def _second_project(workspace, *symbols, footprint=""):
    """Another project in the same folder. KiCad gives both the same library tables."""
    sheet = workspace.sheet(*symbols, path=workspace.project / "other.kicad_sch")
    sheet.with_suffix(".kicad_pro").write_text("{}")
    if footprint:
        placed = f'(footprint "{footprint}" (property "Reference" "R1") (pad "1" smd rect))'
        board = sheet.with_suffix(".kicad_pcb")
        board.write_text(f"(kicad_pcb (version 20241229) {placed})")
    return sheet


def test_two_projects_in_one_folder_are_sealed_one_after_the_other(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B", "C")
    workspace.table(("Foo", source, ""))
    parts = workspace.machine / "Parts.pretty"
    for name in ("One", "Two"):
        workspace.footprint(parts, name, '(pad "1" smd rect)')
    workspace.table(("Parts", parts, ""), kind="fp")
    both = ("Foo", "Parts")
    workspace.sheet("Foo:A", "Foo:B")
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Parts:One" (pad "1" smd rect)))'
    )
    other = _second_project(workspace, "Foo:B", "Foo:C", footprint="Parts:Two")

    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok
    tables = [workspace.project / name for name in ("sym-lib-table", "fp-lib-table")]
    assert '(name "Foo")' in tables[0].read_text() and '(name "Parts")' in tables[1].read_text()
    plan_seal(other).plan.apply()
    assert not any(f'(name "{name}")' in tables[name == "Parts"].read_text() for name in both)
    assert verify_project(workspace.root).ok and verify_project(other).ok
    sealed = workspace.project / "library/terrarium/Foo.kicad_sym"
    assert symbol_blocks(sealed.read_text()).keys() == {"A", "B", "C"}
    folder = workspace.project / "library/terrarium/footprints/Parts.pretty"
    assert {path.stem for path in folder.iterdir()} == {"One", "Two"}
    assert not plan_seal(workspace.root).plan.changes and not plan_seal(other).plan.changes

    workspace.sheet("Terrarium__Foo:A")
    plan_seal(workspace.root).plan.apply()
    assert symbol_blocks(sealed.read_text()).keys() == {"A", "B", "C"}
    workspace.sheet("Terrarium__Foo:C", path=other)
    plan_seal(workspace.root).plan.apply()
    assert symbol_blocks(sealed.read_text()).keys() == {"A", "C"}


def test_another_project_that_opens_the_same_sheet_keeps_its_parts(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B", "C")
    workspace.table(("Foo", source, ""))
    workspace.sheet("Foo:A")
    other = _second_project(workspace, "Foo:B")
    both = [{"filename": "board.kicad_sch"}, {"filename": "other.kicad_sch"}]
    other.with_suffix(".kicad_pro").write_text(
        json.dumps({"schematic": {"top_level_sheets": both}})
    )
    plan_seal(other).plan.apply()
    plan_seal(workspace.root).plan.apply()
    sealed = workspace.project / "library/terrarium/Foo.kicad_sym"
    assert symbol_blocks(sealed.read_text()).keys() == {"A", "B"}
    assert verify_project(workspace.root).ok and verify_project(other).ok
    assert not plan_seal(other).plan.changes and not plan_seal(workspace.root).plan.changes


def test_two_projects_with_two_footprints_for_one_symbol_dont_undo_each_other(workspace):
    symbol = '(symbol "S" (property "Value" "x") (property "Footprint" "Parts:One"))'
    workspace.table(("Foo", workspace.library(workspace.machine / "Foo.kicad_sym", symbol), ""))
    parts = workspace.machine / "Parts.pretty"
    for name in ("One", "Two"):
        workspace.footprint(parts, name, '(pad "1" smd rect)')
    workspace.table(("Parts", parts, ""), kind="fp")
    workspace.sheet("Foo:S", footprint="Parts:One")
    other = _second_project(workspace)
    workspace.sheet("Foo:S", footprint="Parts:Two", path=other)
    plan_seal(workspace.root).plan.apply()
    plan_seal(other).plan.apply()
    sealed = workspace.project / "library/terrarium/Foo.kicad_sym"
    assert '"Terrarium__Parts:One"' in sealed.read_text()
    assert not plan_seal(workspace.root).plan.changes and not plan_seal(other).plan.changes


def test_two_projects_with_their_own_footprints_for_one_symbol_dont_undo_each_other(workspace):
    """The symbol asks for a library that nobody has, so either of the two footprints would do."""
    symbol = '(symbol "S" (property "Value" "x") (property "Footprint" "Web:Pad"))'
    source = workspace.library(workspace.machine / "Foo.kicad_sym", symbol)
    workspace.table(("Foo", source, ""), where="global")
    for name in ("mine", "yours"):
        workspace.footprint(workspace.project / f"{name}.pretty", "Pad")
    rows = [(name, f"${{KIPRJMOD}}/{name}.pretty", "") for name in ("mine", "yours")]
    workspace.table(*rows, kind="fp")
    workspace.sheet("Foo:S", footprint="mine:Pad")
    other = _second_project(workspace)
    workspace.sheet("Foo:S", footprint="yours:Pad", path=other)
    plan_seal(workspace.root).plan.apply()
    plan_seal(other).plan.apply()
    sealed = workspace.project / "library/terrarium/Foo.kicad_sym"
    assert '"mine:Pad"' in sealed.read_text()
    assert not plan_seal(workspace.root).plan.changes and not plan_seal(other).plan.changes


def test_a_footprint_that_is_used_under_its_old_and_its_new_name_is_one(workspace):
    """The symbol only says Pad. The first seal has to see already that one Pad is meant."""
    symbol = '(symbol "S" (property "Value" "x") (property "Footprint" "Pad"))'
    source = workspace.library(workspace.machine / "Foo.kicad_sym", symbol)
    workspace.table(("Foo", source, ""), where="global")
    parts = workspace.footprint(workspace.machine / "Parts.pretty", "Pad").parent
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.footprint(workspace.project / "library/terrarium/footprints/Parts.pretty", "Pad")
    workspace.table(("Terrarium__Parts", SEALED_PARTS, MANAGED), kind="fp")
    workspace.sheet("Foo:S", footprint="Parts:Pad")
    board = '(kicad_pcb (version 20241229) (footprint "Terrarium__Parts:Pad"))'
    workspace.board.write_text(board)
    plan_seal(workspace.root).plan.apply()
    sealed = workspace.project / "library/terrarium/Foo.kicad_sym"
    assert '"Terrarium__Parts:Pad"' in sealed.read_text()
    assert not plan_seal(workspace.root).plan.changes


def test_a_kept_footprint_counts_for_both_projects(workspace):
    """The first part only says Pad, and two libraries have one, so that stays unclear."""
    symbol = '(symbol "S" (property "Value" "x") (property "Footprint" "Parts:Pad"))'
    workspace.table(("Foo", workspace.library(workspace.machine / "Foo.kicad_sym", symbol), ""))
    parts, more = workspace.machine / "Parts.pretty", workspace.machine / "More.pretty"
    for folder, name in ((parts, "Pad"), (parts, "Two"), (more, "Pad")):
        workspace.footprint(folder, name)
    workspace.table(("Parts", parts, ""), ("More", more, ""), kind="fp")
    workspace.sheet("Foo:S", footprint="Pad")
    other = _second_project(workspace)
    workspace.sheet("Foo:S", footprint="Parts:Pad", path=other)
    for project in (workspace.root, other):
        plan_seal(project).plan.apply()
    workspace.sheet("Foo:S", footprint="Parts:Two", path=other)
    for project in (other, workspace.root):
        plan_seal(project).plan.apply()
    assert not plan_seal(other).plan.changes and not plan_seal(workspace.root).plan.changes


def test_a_neighbours_footprint_without_a_library_stays_where_it_is_found(workspace):
    """Its part says only Two. If Mine left the table, nobody would find that any more."""
    workspace.table(("Foo", workspace.library(workspace.machine / "Foo.kicad_sym", "A"), ""))
    parts = workspace.machine / "Mine.pretty"
    for name in ("One", "Two"):
        workspace.footprint(parts, name)
    workspace.table(("Mine", parts, ""), kind="fp")
    workspace.sheet("Foo:A", footprint="Mine:One")
    other = _second_project(workspace)
    workspace.sheet("Foo:A", footprint="Two", path=other)
    plan_seal(workspace.root).plan.apply()
    assert plan_seal(other).named_footprints == {"Two": "Terrarium__Mine:Two"}
    plan_seal(other).plan.apply()
    copies = workspace.project / "library/terrarium/footprints/Mine.pretty"
    assert {file.stem for file in copies.iterdir()} == {"One", "Two"}
    workspace.sheet("Foo:A", footprint="Two", path=other)
    plan_seal(workspace.root).plan.apply()
    assert (copies / "Two.kicad_mod").is_file()
    assert not plan_seal(workspace.root).plan.changes


@pytest.mark.parametrize("is_neighbour", [False, True])
@pytest.mark.parametrize("ending", ["kicad_sch", "kicad_pro"])
def test_no_sheet_or_neighbour_may_be_open_in_kicad(workspace, is_neighbour, ending):
    """A window of KiCad would later save its old copy over what kt wrote."""
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B")
    workspace.table(("Foo", source, ""))
    workspace.sheet("Foo:A")
    if is_neighbour:
        _second_project(workspace, "Foo:B")
    else:
        workspace.sheet("Foo:B", path=workspace.project / "other.kicad_sch")
        workspace.list_sheets("board.kicad_sch", "other.kicad_sch")
    lock = workspace.project / f"~other.{ending}.lck"
    lock.write_text("")
    _refused(workspace, f"KiCad appears to have other.{ending} open", MutationError)
    lock.unlink()
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok


@pytest.mark.parametrize("is_top_level", [False, True])
def test_a_missing_sheet_doesnt_stop_the_seal_and_keeps_its_copies(workspace, is_top_level):
    """Nobody knows what it uses. So nothing leaves the project until it is there again."""
    pads = workspace.machine / "Pads.pretty"
    for name in "ABC":
        workspace.footprint(pads, name)
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B", "C")
    workspace.table(("Foo", source, ""), where="machine")
    workspace.table(("Pads", pads, ""), kind="fp", where="machine")
    link = '(sheet (property "Sheetname" "S") (property "Sheetfile" "second.kicad_sch"))'
    if is_top_level:
        link = ""
        workspace.list_sheets("board.kicad_sch", "second.kicad_sch")
    second = workspace.project / "second.kicad_sch"
    workspace.sheet("Foo:B", footprint="Pads:B", path=second)
    workspace.sheet("Foo:A", footprint="Pads:A", extra=link)
    copies = workspace.project / "library/terrarium"

    def seal():
        """Seal, and say which symbols and footprints are in the project afterwards."""
        result = plan_seal(workspace.root)
        result.plan.apply()
        symbols = symbol_blocks((copies / "Foo.kicad_sym").read_text())
        folder = copies / "footprints/Pads.pretty"
        return (
            result,
            "".join(sorted(symbols)),
            "".join(sorted(f.stem for f in folder.glob("*.kicad_mod"))),
        )

    assert seal()[1:] == ("AB", "AB")
    second.rename(workspace.project / "renamed.kicad_sch")
    again, *_parts = seal()
    assert not again.plan.changes
    [told] = again.gone_sheets if is_top_level else again.missing_sheets
    assert "second.kicad_sch" in told and "exist" in told
    assert len(again.gone_sheets + again.missing_sheets) == 1

    workspace.sheet("Foo:C", footprint="Pads:C", extra=link)
    assert seal()[1:] == ("ABC", "ABC")
    codes = [item.code for item in verify_project(workspace.root).diagnostics]
    assert codes == ([] if is_top_level else ["missing-path"])
    (workspace.project / "renamed.kicad_sch").rename(second)
    assert verify_project(workspace.root).ok
    assert seal()[1:] == ("BC", "BC")


def _lacks_a_sheet(workspace):
    """A sealed project without one of its sheets, whose libraries have other parts by now."""
    _sealed_project(workspace, _part("A", "old"), "B", shared=[_part("A", "new"), "B"])
    copies = workspace.project / "library/terrarium/footprints/Parts.pretty"
    pad, parts = '(pad "1" smd rect) (model "{}")', workspace.machine / "Parts.pretty"
    workspace.footprint(copies, "Same", pad.format("part.step"))
    workspace.footprint(parts, "Same", pad.format("${KIPRJMOD}/models/part.step"))
    workspace.footprint(copies, "Other", '(pad "1" smd rect)')
    workspace.footprint(parts, "Other", '(pad "2" smd rect)')
    workspace.table(("Terrarium__Parts", SEALED_PARTS, MANAGED), kind="fp")
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    (workspace.project / "models").mkdir()
    (workspace.project / "models/part.step").write_text("solid")
    return '(sheet (property "Sheetname" "S") (property "Sheetfile" "gone.kicad_sch"))'


@pytest.mark.parametrize(("symbol", "footprint"), [("A", "Same"), ("B", "Other")])
def test_a_missing_sheet_may_need_the_part_that_the_project_has(workspace, symbol, footprint):
    """With other pins or pads, the next update would take the parts of that sheet off its wires."""
    link = _lacks_a_sheet(workspace)
    workspace.sheet(f"Foo:{symbol}", footprint=f"Parts:{footprint}", extra=link)
    name = symbol if symbol == "A" else footprint
    _refused(workspace, f"another version of {name}, and a sheet that is missing may need the old")


def test_a_listed_sheet_that_is_gone_holds_no_newer_part_back(workspace):
    """Only the project's list still has it, so probably nobody needs it."""
    _lacks_a_sheet(workspace)
    workspace.list_sheets("board.kicad_sch", "gone.kicad_sch")
    workspace.sheet("Foo:A", footprint="Parts:Other")
    result = plan_seal(workspace.root)
    result.plan.apply()
    assert [name for library in result.libraries for name in library.replaced] == ["A", "Other"]
    assert not plan_seal(workspace.root).plan.changes


def _two_libraries(workspace, *, where="project"):
    """A symbol and a footprint library outside the project, with two parts each."""
    pads = workspace.machine / "Pads.pretty"
    for name in "AB":
        workspace.footprint(pads, name)
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B")
    workspace.table(("Foo", source, ""), where=where)
    workspace.table(("Pads", pads, ""), kind="fp", where=where)
    workspace.sheet("Foo:A", footprint="Pads:A")


@pytest.mark.parametrize("is_the_only_one", [True, False])
def test_a_listed_sheet_of_another_project_keeps_its_copies_too(workspace, is_the_only_one):
    """The projects of one folder share their libraries, and that sheet may come back."""
    _two_libraries(workspace)
    workspace.list_sheets("board.kicad_sch")
    extra = workspace.project / "extra.kicad_sch"
    workspace.sheet("Foo:B", footprint="Pads:B", path=extra)
    other = extra if is_the_only_one else workspace.project / "two.kicad_sch"
    if not is_the_only_one:
        workspace.sheet("Foo:A", footprint="Pads:A", path=other)
    sheets = [{"filename": name} for name in dict.fromkeys([other.name, extra.name])]
    text = json.dumps({"schematic": {"top_level_sheets": sheets}})
    (workspace.project / "two.kicad_pro").write_text(text)
    for root in (workspace.root, other):
        plan_seal(root).plan.apply()
    extra.rename(workspace.machine / "away")
    assert not plan_seal(workspace.root).plan.changes
    (workspace.machine / "away").rename(extra)
    assert verify_project(other).ok


@pytest.mark.parametrize("is_away", [True, False])
def test_a_library_stays_in_the_table_for_a_listed_sheet_that_is_away(workspace, is_away):
    """Without its row, the parts that only that sheet uses would be lost when it is back."""
    _two_libraries(workspace)
    workspace.list_sheets("board.kicad_sch", *(["extra.kicad_sch"] if is_away else []))
    plan_seal(workspace.root).plan.apply()
    tables = [workspace.project / name for name in ("sym-lib-table", "fp-lib-table")]
    rows = "".join(table.read_text() for table in tables)
    assert ('(name "Foo")' in rows, '(name "Pads")' in rows) == (is_away, is_away)
    assert verify_project(workspace.root).ok and not plan_seal(workspace.root).plan.changes
    extra = workspace.project / "extra.kicad_sch"
    workspace.sheet("Foo:B", footprint="Pads:B", path=extra)
    if is_away:
        plan_seal(workspace.root).plan.apply()
        assert verify_project(workspace.root).ok


def test_a_part_that_only_gets_its_3d_model_is_the_same_for_a_missing_sheet(workspace):
    workspace.sheet("Foo:B", footprint="Parts:Same", extra=_lacks_a_sheet(workspace))
    plan_seal(workspace.root).plan.apply()
    copy = workspace.project / "library/terrarium/footprints/Parts.pretty/Same.kicad_mod"
    assert '"${KIPRJMOD}/models/part.step"' in copy.read_text()


def test_a_library_stays_in_the_table_as_long_as_a_part_that_it_lacks_names_it(workspace):
    """Once the part is in there, the next seal copies it, and then the row can go."""
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    pads = workspace.footprint(workspace.machine / "Pads.pretty", "A").parent
    tables = workspace.table(("Foo", source, "")), workspace.table(("Pads", pads, ""), kind="fp")
    second = '(symbol (lib_id "Foo:B") (property "Footprint" "Pads:B"))'
    workspace.sheet("Foo:A", footprint="Pads:A", extra=second)

    def rows():
        result = plan_seal(workspace.root)
        result.plan.apply()
        named = [bool(re.search(r'name "(Foo|Pads)"', table.read_text())) for table in tables]
        return named, [*result.left_symbols, *result.left_footprints]

    assert rows() == rows() == ([True, True], ["Foo:B", "Pads:B"])
    workspace.library(source, "A", "B")
    workspace.footprint(pads, "B")
    assert rows() == ([False, False], [])
    assert '"Terrarium__Foo:B"' in workspace.root.read_text()


def test_a_seal_never_changes_what_another_project_in_the_folder_uses(workspace):
    sealed = _sealed_project(workspace, _part("A", "old"), shared=[_part("A", "new")])
    workspace.sheet("Foo:A")
    _second_project(workspace, "Terrarium__Foo:A")
    before = sealed.read_text()
    _refused(workspace, "another version of A, and other.kicad_pro in the same folder uses that")
    assert sealed.read_text() == before


def test_a_seal_never_takes_a_3d_model_from_another_project_in_the_folder(workspace):
    """The library is a newer one, whose model is on somebody else's computer."""
    pad = '(pad "1" smd rect) (model "{}")'
    parts = workspace.footprint(workspace.machine / "Parts.pretty", "Pad", pad.format("Red.step"))
    parts.with_name("Red.step").write_text("red")
    row = ("Parts", parts.parent, "")
    workspace.table(row, kind="fp", where="global")
    board = f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" {pad}))'
    workspace.board.write_text(board.format("Red.step"))
    plan_seal(workspace.root).plan.apply()
    other = _second_project(workspace)
    other.with_suffix(".kicad_pcb").write_text(workspace.board.read_text())
    workspace.footprint(parts.parent, "Pad", pad.format("C:/Users/kim/Red-v2.step"))
    workspace.board.write_text(board.format("C:/Users/kim/Red-v2.step"))
    _refused(workspace, "another version of Pad, and other.kicad_pro in the same folder uses that")
    assert verify_project(other).ok


def test_another_project_that_kt_cannot_read_is_a_reason_to_stop(workspace):
    _second_project(workspace).write_text("(kicad_sch")
    _refused(workspace, "board.kicad_pro shares its folder and library tables with other.kicad_pro")


@pytest.mark.parametrize("sheet", ["other.kicad_sch", "lamps.kicad_sch"])
def test_another_project_file_that_kt_cannot_read_is_a_reason_to_stop(workspace, sheet):
    """It may list sheets whose parts the seal would then delete."""
    workspace.sheet("Foo:A")
    _second_project(workspace)
    (workspace.project / "other.kicad_sch").rename(workspace.project / sheet)
    (workspace.project / "other.kicad_pro").write_text("<<<<<<< HEAD\n{}")
    _refused(workspace, "which parts that one needs: cannot read other.kicad_pro")


@pytest.mark.parametrize("where", ["machine", "project"])
def test_a_library_that_is_registered_twice_is_one(workspace, where):
    """KiCad takes the last row. With two different paths, nobody knows which one was meant."""
    source = workspace.library(getattr(workspace, where) / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""), ("Foo", source, ""))
    workspace.sheet("Foo:A")
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok
    assert plan_seal(workspace.root).plan.changes == []
    other = workspace.library(workspace.machine / "Other.kicad_sym", "A")
    workspace.table(("Foo", source, ""), ("Foo", other, ""))
    workspace.sheet("Foo:A")
    _refused(workspace, "Foo is registered more than once in sym-lib-table, with different paths")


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
    workspace.footprint(old, "Widget", '(pad "1" smd rect)')
    workspace.footprint(workspace.machine / "Parts.pretty", "Widget", '(pad "2" smd rect)')
    workspace.table(("Parts", workspace.machine / "Parts.pretty", ""), kind="fp", where="global")
    workspace.table(("Terrarium__Parts", SEALED_PARTS, MANAGED), kind="fp")
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Parts:Widget")'
        ' (footprint "Terrarium__Parts:Widget"))'
    )
    _refused(workspace, "define the footprint Widget differently")


def test_two_versions_of_a_footprint_that_only_differ_in_3d_models_are_no_conflict(workspace):
    """The library's own model is the newer one, as long as it is here."""
    old = workspace.project / "library/terrarium/footprints/Parts.pretty"
    pad, parts = '(pad "1" smd rect) (model "{}")', workspace.machine / "Parts.pretty"
    workspace.footprint(old, "Widget", pad.format("${KIPRJMOD}/old.step"))
    (workspace.project / "old.step").write_text("old")
    workspace.footprint(parts, "Widget", pad.format("new.step"))
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.table(("Terrarium__Parts", SEALED_PARTS, MANAGED), kind="fp")
    placed = '(footprint "Parts:Widget") (footprint "Terrarium__Parts:Widget")'
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")

    def model():
        plan_seal(workspace.root).plan.apply()
        return re.search(r'model "[^"]*/([^"]*)"', (old / "Widget.kicad_mod").read_text())[1]

    assert model() == "old.step"
    (parts / "new.step").write_text("new")
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")
    assert model().startswith("new-") and verify_project(workspace.root).ok


def test_an_old_symbol_that_would_change_meaning_is_not_filed_under_a_new_version(workspace):
    folder = workspace.machine / "Foo.kicad_symdir"
    blank = '(symbol "Old" (symbol "Old_1_1" (pin passive line (name "~") (number "1"))))'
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


WRONG_PIN = ' (symbol "A_1_1" (pin passiv line))'


def test_a_symbol_that_kicad_cannot_read_is_never_copied(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", _part("A", body=WRONG_PIN), "B")
    workspace.table(("Foo", source, ""), where="global")
    workspace.sheet("Foo:A")
    reason = r"A from \S+Foo\.kicad_sym: KiCad can't read 'passiv' in \(pin passiv line\)"
    _refused(workspace, f"cannot seal {reason}")
    [chosen] = find_symbol_sources(source, "A")
    with pytest.raises(WorkflowError, match=f"cannot copy {reason}"):
        plan_pluck(chosen, workspace.root)
    with pytest.raises(WorkflowError, match=f"cannot copy {reason}"):
        plan_sprout(chosen, workspace.machine / "vault")
    [other] = find_symbol_sources(source, "B")
    plan_pluck(other, workspace.root).plan.apply()


def test_nothing_is_added_to_a_library_that_kicad_cannot_read(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "B")
    vault = workspace.library(workspace.machine / "Mine.kicad_sym", _part("A", body=WRONG_PIN))
    before = vault.read_text()
    [chosen] = find_symbol_sources(source, "B")
    with pytest.raises(
        ValueError, match=r"cannot read \S+Mine\.kicad_sym: line 2: KiCad can't read"
    ):
        plan_sprout(chosen, vault)
    assert vault.read_text() == before


def test_a_footprint_that_kicad_cannot_read_is_never_sealed(workspace):
    folder = workspace.machine / "Parts.pretty"
    module = workspace.footprint(folder, "Widget", "\n(pad 1 surface rect (at 0 0) (size 1 1))")
    workspace.table(("Parts", folder, ""), kind="fp", where="global")
    symbols = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", symbols, ""), where="global")
    workspace.sheet("Foo:A", footprint="Parts:Widget")
    _refused(workspace, r"Widget\.kicad_mod: line 2: KiCad can't read 'surface' in \(pad 1 surface")
    module.write_text(module.read_text().replace("surface", "smd"))
    plan_seal(workspace.root).plan.apply()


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
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Terrarium__Parts:Widget"))'
    )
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
    workspace.board.write_text('(kicad_pcb (version 20241229) (footprint "Parts:Widget"))')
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
    with pytest.raises(WorkflowError, match=f"{re.escape(str(existing))} already exists"):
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
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Terrarium__Parts:Widget"))'
    )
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
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Terrarium__Parts:Widget"))'
    )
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
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {links})")
    _refused(workspace, advice)


def _modelled_board(workspace, path="models/part.step"):
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Widget", f'(model "{path}")')
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:Widget" (model "{path}")))'
    )
    return parts


def test_seal_names_a_model_of_somebodys_own_that_it_cannot_find(workspace):
    """On the computer that has the file, the same path is copied."""
    path = "${KICAD10_3DMODEL_DIR}/Mine.3dshapes/mine.step"
    _modelled_board(workspace, path)
    assert plan_seal(workspace.root).missing_models == (path,)


@pytest.mark.parametrize(
    ("path", "found"),
    [
        ("KEY", "unreadable-model"),
        ("${HOME}/.ssh/id_rsa", "unreadable-model"),
        ("~/.ssh/id_rsa", "unreadable-model"),
        ("${KIPRJMOD}/part.step", "external-model"),
    ],
)
def test_a_file_that_is_no_3d_model_is_never_copied(workspace, monkeypatch, path, found):
    """A stranger's footprint could name a private file of whoever seals the project."""
    key = workspace.machine / ".ssh/id_rsa"
    key.parent.mkdir()
    key.write_text("PRIVATE KEY")
    (workspace.project / "part.step").symlink_to(key)
    monkeypatch.setenv("HOME", str(workspace.machine))
    path = key.as_posix() if path == "KEY" else path
    _modelled_board(workspace, path)
    result = plan_seal(workspace.root)
    assert result.missing_models == (path,)
    assert b"PRIVATE" not in b"".join(change.content or b"" for change in result.plan.changes)
    result.plan.apply()
    assert {item.code for item in verify_project(workspace.root).diagnostics} == {found}


@pytest.mark.parametrize("ending", [".STEP", ".stpZ", ".step.gz", ".wrz", ".x3d", ".igs", ".emn"])
def test_a_copied_model_keeps_an_ending_that_kicad_reads(workspace, ending):
    model = workspace.machine / f"part{ending}"
    model.write_text("a model")
    _modelled_board(workspace, model.as_posix())
    changed = [change.path for change in plan_seal(workspace.root).plan.changes]
    [copy] = [path.name for path in changed if "models" in path.parts]
    assert re.fullmatch(rf"part-[0-9a-f]{{12}}{re.escape(ending.lower())}", copy)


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
    with pytest.raises(ValueError, match="unpacked library"):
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


@pytest.mark.parametrize(
    ("folders", "found"),
    [
        (["footprints"], "footprints"),
        (["kicad/footprints"], "kicad/footprints"),
        (["footprints", "footprints.pretty"], "footprints.pretty"),
        (["footprints", "old/footprints"], None),
    ],
)
def test_a_footprint_folder_with_any_name_counts_as_a_library(workspace, folders, found):
    """KiCad takes it as one, and then only the author's own library list knows about it."""
    for folder in folders:
        workspace.footprint(workspace.project / folder, "Pad")
    workspace.sheet("Foo:A", footprint="footprints:Pad")
    workspace.library(workspace.project / "library/Foo.kicad_sym", "A")
    workspace.table(("Foo", "${KIPRJMOD}/library/Foo.kicad_sym", ""))
    [problem] = verify_project(workspace.root).diagnostics
    assert (problem.code, problem.row) == ("unlisted-library", "footprints")
    if found is None:
        return _refused(workspace, "footprints, old/footprints; register the right one in KiCad")
    assert f"{found} is in the project, but not in its fp-lib-table" in problem.message
    sheet = workspace.root.read_text()
    pin = '(symbol "Foo:A" (symbol "A_1_1" (pin passive line (number "1"))))'
    workspace.root.write_text(sheet.replace('(symbol "Foo:A")', pin))
    [unread] = audit_project(workspace.root).findings
    assert unread.message.endswith("kt verify says what is missing")
    workspace.root.write_text(sheet)
    plan = plan_seal(workspace.root).plan
    assert [change.path.name for change in plan.changes] == ["fp-lib-table"]
    plan.apply()
    table = (workspace.project / "fp-lib-table").read_text()
    assert f'(uri "${{KIPRJMOD}}/{found}")' in table
    assert verify_project(workspace.root).ok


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


def test_an_unregistered_footprint_library_only_needs_its_row(workspace):
    """KiCad finds the model beside the footprint once it knows the library."""
    folder = workspace.project / "parts/Mine.pretty"
    workspace.footprint(folder, "Pad", '(model "part.step")')
    (folder / "part.step").write_text("ISO-10303-21;")
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Mine:Pad" (model "part.step")))'
    )
    assert verify_project(workspace.root).diagnostics != []
    plan = plan_seal(workspace.root).plan
    assert [change.path.name for change in plan.changes] == ["fp-lib-table"]
    plan.apply()
    assert verify_project(workspace.root).diagnostics == []


def _with_variable(workspace, **variables):
    settings = json.dumps({"text_variables": variables})
    workspace.root.with_suffix(".kicad_pro").write_text(settings)


@pytest.mark.parametrize(
    "written", ["models/part.step", "../part.step", "${MINE}/part.step", "models\\\\part.step"]
)
def test_a_path_that_works_for_everybody_is_left_as_it_is(workspace, written):
    """The user's own library stays the user's own, down to the way its paths are written."""
    _with_variable(workspace, MINE="${KIPRJMOD}/models")
    parts = workspace.project / "library/Parts.pretty"
    workspace.footprint(parts, "Widget", f'(model "{written}")')
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    for folder in ("models", "library"):
        (workspace.project / folder).mkdir(exist_ok=True)
        (workspace.project / folder / "part.step").write_text("solid")
    here = workspace.machine / "here.step"
    here.write_text("only here")
    workspace.board.write_text(f"""(kicad_pcb (version 20241229)
        (footprint "Parts:Widget" (model "{written}"))
        (footprint "Parts:Widget" (model "{here.as_posix()}")))""")

    plan = plan_seal(workspace.root).plan
    plan.apply()

    [board, copy] = sorted(plan.changes, key=lambda change: change.path.suffix)
    assert (board.path, copy.path.suffix) == (workspace.board, ".step")
    assert f'(model "{written}")' in workspace.board.read_text()
    assert f'(model "{written}")' in (parts / "Widget.kicad_mod").read_text()
    assert str(here) not in workspace.board.read_text()
    assert verify_project(workspace.root).diagnostics == []


@pytest.mark.parametrize("written", ["${MINE}/part.step", "$(MINE)\\\\part.step"])
def test_a_copied_footprint_no_longer_needs_the_projects_variable(workspace, written):
    _with_variable(workspace, MINE="${KIPRJMOD}/models")
    _modelled_board(workspace, written)
    (workspace.project / "models").mkdir()
    (workspace.project / "models/part.step").write_text("solid")
    plan_seal(workspace.root).plan.apply()
    [module] = (workspace.project / "library/terrarium/footprints").rglob("Widget.kicad_mod")
    for file in (module, workspace.board):
        assert '(model "${KIPRJMOD}/models/part.step")' in file.read_text()
    assert verify_project(workspace.root).diagnostics == []


def test_a_variable_can_lead_to_kicads_own_models(workspace):
    _with_variable(workspace, SHAPES="${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes")
    _modelled_board(workspace, "${SHAPES}/R_0603_1608Metric.step")
    plan_seal(workspace.root).plan.apply()
    stock = "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603_1608Metric.step"
    assert f'(model "{stock}")' in workspace.board.read_text()
    assert verify_project(workspace.root).diagnostics == []


def test_several_unregistered_libraries_with_one_name_are_refused(workspace):
    workspace.library(workspace.project / "library/Mine.kicad_sym", "A")
    workspace.library(workspace.project / "vendor/Mine.kicad_sym", "A")
    workspace.sheet("Mine:A")
    _refused(workspace, "library/Mine.kicad_sym, vendor/Mine.kicad_sym")


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (None, "isn't registered in the project's sym-lib-table or in .*10.0.sym-lib-table"),
        ("${NOPE}/Mine.kicad_sym", "the path variable .*NOPE.* isn't defined"),
        ("/gone/Mine.kicad_sym", "at .*gone.Mine.kicad_sym, which doesn't exist"),
        ("empty", "looked in .*Mine.kicad_sym"),
    ],
)
def test_a_missing_part_comes_with_the_reason(workspace, row, reason):
    if row == "empty":
        row = workspace.library(workspace.machine / "Mine.kicad_sym", "Other")
    workspace.table(*([("Mine", row, "")] if row else []), where="global")
    without_its_copy = workspace.sheet("Mine:A").read_text().replace('(symbol "Mine:A")', "")
    workspace.root.write_text(without_its_copy)
    left = plan_seal(workspace.root).left_symbols["Mine:A"]
    assert left.parts == ("U1",)
    assert re.search(f"{reason}.*; the sheets have no copy of it either$", left.reason)


@pytest.mark.parametrize("footprint", ["SOT_28", ":SOT_28", "Parts:", "Parts:a/b", "me/Parts:Pad"])
def test_a_footprint_that_no_library_can_have_does_not_stop_the_seal(workspace, footprint):
    """Everything else is sealed, and the name stays as it is, on the board too."""
    _sealed_project(workspace, *"AB")
    workspace.footprint(workspace.machine / "Parts.pretty", "Pad")
    workspace.table(("Parts", workspace.machine / "Parts.pretty", ""), kind="fp", where="global")
    (workspace.machine / "own.step").write_text("solid")
    workspace.sheet("Foo:A", "Foo:B", footprint="Parts:Pad")
    workspace.root.write_text(workspace.root.read_text().replace("Parts:Pad", footprint, 1))
    model = f'(model "{(workspace.machine / "own.step").as_posix()}")'
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "{footprint}" {model}) (footprint "Parts:Pad"))'
    )
    result = plan_seal(workspace.root)
    assert {name: left.parts for name, left in result.left_footprints.items()} == {
        footprint: ("U1",)
    }
    result.plan.apply()
    for file in (workspace.root, workspace.board):
        assert file.read_text().count(f'"{footprint}"') == 1
        assert file.read_text().count('"Terrarium__Parts:Pad"') == 1
    assert "library/terrarium/models/Board/own-" in workspace.board.read_text()
    [left] = verify_project(workspace.root).diagnostics
    assert (left.code, left.message.partition(":")[0]) == ("invalid-footprint-id", "U1")
    assert not plan_seal(workspace.root).plan.changes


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
    workspace.footprint(parts, "Pad", f'(model "{workspace.machine.as_posix()}/body.step")')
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
    names = [item.relative_to(workspace.project).as_posix() for item in folders]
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
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")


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
    workspace.board.write_text('(kicad_pcb (version 20241229) (footprint "Parts:Pad"))')
    with pytest.raises(ValueError, match="Pad.kicad_mod isn't UTF-8 text"):
        plan_seal(workspace.root)


def test_a_broken_footprint_file_is_named(workspace):
    source = workspace.machine / "Parts.pretty"
    workspace.footprint(source, "Pad").write_text('(footprint "Pad"')
    workspace.table(("Parts", source, ""), kind="fp")
    workspace.board.write_text('(kicad_pcb (version 20241229) (footprint "Parts:Pad"))')
    with pytest.raises(WorkflowError, match="cannot read the footprint .*Pad.kicad_mod"):
        plan_seal(workspace.root)


@pytest.mark.parametrize("place", ["/Users/me", "C:/Users/me", "G:\\parts", "//server/parts"])
def test_a_library_on_somebody_elses_computer_leaves_the_table(workspace, place):
    """A path with a drive letter leads out of the project on every system, not only on Windows."""
    workspace.table(("Mine", f"{place}/Mine.kicad_sym", ""))
    workspace.sheet("Mine:A")
    plan_seal(workspace.root).plan.apply()
    table = (workspace.project / "sym-lib-table").read_text()
    assert "Terrarium__Mine" in table and place not in table
    assert verify_project(workspace.root).ok
    workspace.table(("Pads", f"{place}/Pads.pretty", ""), kind="fp")
    workspace.board.write_text("(kicad_pcb)")
    workspace.sheet("Mine:A", footprint="Pads:SOT")
    shown = re.sub(r"[/\\]", lambda _slash: r"[/\\]", place)
    left = plan_seal(workspace.root).left_footprints["Pads:SOT"]
    assert re.search(rf"registers Pads at (\w:)?{shown}.Pads.pretty, which doesn't", left.reason)


def test_a_library_that_leaves_the_projects_table_is_named(workspace):
    mine = workspace.library(workspace.machine / "Mine.kicad_sym", "A", "B")
    workspace.table(("Mine", mine, ""))
    workspace.sheet("Mine:A")
    assert [item.dropped for item in plan_seal(workspace.root).libraries] == [("Mine",)]
    workspace.table()
    workspace.table(("Mine", mine, ""), where="machine")
    assert [item.dropped for item in plan_seal(workspace.root).libraries] == [()]


@pytest.mark.parametrize("others", [0, 1])
def test_a_library_with_a_dollar_sign_gets_a_file_without_one(workspace, others):
    """KiCad would take it for a variable in the library table and in the path of a 3D model."""
    model = workspace.machine / "body.step"
    model.write_text("ISO-10303-21;")
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Pad", f'(pad "1" smd rect) (model "{model.as_posix()}")')
    workspace.table(("$74", parts, ""), kind="fp")
    names = ("$74", "_74")[: 1 + others]
    libraries = [workspace.library(workspace.machine / f"{n}.kicad_sym", "A") for n in range(2)]
    workspace.table(*((name, path, "") for name, path in zip(names, libraries, strict=False)))
    workspace.sheet(*(f"{name}:A" for name in names), footprint="$74:Pad")
    if others:
        _refused(workspace, r"Terrarium___74 and Terrarium__\$74 would both be _74.kicad_sym")
        return
    plan_seal(workspace.root).plan.apply()
    assert '(lib_id "Terrarium__$74:A")' in workspace.root.read_text()
    folder = workspace.project / "library/terrarium"
    assert (folder / "_74.kicad_sym").is_file() and (folder / "footprints/_74.pretty").is_dir()
    assert len(list(folder.glob("models/Terrarium___74/body*.step"))) == 1
    assert verify_project(workspace.root).diagnostics == []
    assert plan_seal(workspace.root).plan.changes == []

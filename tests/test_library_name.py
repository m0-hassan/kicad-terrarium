"""What the libraries of the copies are called. Each project can choose that once."""

import json

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.managed import own_prefix, prefix_for
from kicad_terrarium.core.sizing import default_rules
from kicad_terrarium.core.sources import WorkflowError
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_fit, plan_seal

COPIED = '(descr "Managed by kicad-terrarium; mode=sealed; source=Foo")'
runner = CliRunner()


@pytest.fixture
def lamp(workspace):
    """A project with a symbol and a footprint from this machine, a board and a design rule."""
    workspace.table(("Foo", workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B"), ""))
    pads = workspace.footprint(workspace.machine / "Pads.pretty", "One", '(pad "1" smd rect)')
    workspace.table(("Pads", pads.parent, ""), kind="fp")
    workspace.sheet("Foo:A", footprint="Pads:One")
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Pads:One" (pad "1" smd rect)))'
    )
    workspace.board.with_suffix(".kicad_dru").write_text(
        "(version 1)\n(rule a (condition \"A.memberOfFootprint('Pads:One')\"))"
    )
    return workspace


def _texts(project):
    """Every text in the project that names a library, together."""
    return "".join(
        path.read_text()
        for path in sorted(project.rglob("*"))
        if path.is_file() and path.suffix != ".bak"
    )


def _seal(workspace, name=""):
    result = plan_seal(workspace.root, name=name)
    result.plan.apply()
    return result


def test_the_name_is_in_front_of_every_copy_and_stays_for_later_seals(lamp):
    before = _texts(lamp.project)
    assert before.count("Foo:A") == 2
    _seal(lamp, "my_board")
    after = _texts(lamp.project)
    assert "Terrarium__" not in after
    assert after.count('"my_board__Foo:A"') == 2
    assert after.count("my_board__Pads:One") == 3
    assert own_prefix(lamp.project) == find_setup(lamp.root).prefix == "my_board__"
    assert verify_project(lamp.root).ok
    assert not plan_seal(lamp.root).plan.changes
    assert not plan_seal(lamp.root, name="my_board").plan.changes

    more = lamp.library(lamp.machine / "Bar.kicad_sym", "C")
    lamp.table(("Bar", more, ""), where="global")
    lamp.sheet("my_board__Foo:A", "Bar:C", footprint="my_board__Pads:One")
    assert {item.nickname for item in _seal(lamp).libraries} == {
        "my_board__Foo",
        "my_board__Bar",
        "my_board__Pads",
    }


def test_the_files_are_where_they_always_are(lamp):
    _seal(lamp, "my_board")
    copies = lamp.project / "library/terrarium"
    assert (copies / "Foo.kicad_sym").is_file()
    assert (copies / "footprints/Pads.pretty/One.kicad_mod").is_file()


def test_a_project_that_was_sealed_before_keeps_its_name(lamp):
    _seal(lamp)
    before = lamp.snapshot()
    with pytest.raises(WorkflowError, match="are called Terrarium already, and kt can't rename"):
        plan_seal(lamp.root, name="my_board")
    assert lamp.snapshot() == before


def test_a_project_that_has_lost_its_tables_still_has_its_name(lamp):
    _seal(lamp)
    for table in lamp.project.glob("*-lib-table"):
        table.unlink()
    with pytest.raises(WorkflowError, match="are called Terrarium already"):
        plan_seal(lamp.root, name="my_board")
    assert plan_seal(lamp.root).setup.own_prefix == "Terrarium__"


@pytest.mark.parametrize("name", ["a__b", "_a", "a_", "a:b", "a/b", " a", "a.", "NUL"])
def test_a_name_has_to_work_in_kicad_and_on_every_disk(lamp, name):
    with pytest.raises(ValueError, match="name"):
        plan_seal(lamp.root, name=name)
    assert prefix_for("my board-2") == "my board-2__"


def test_the_name_comes_from_the_rows_that_kt_has_made(workspace):
    assert own_prefix(workspace.project) == ""
    rows = [("Own__Foo", "a", ""), ("Terrarium", "b", COPIED), ("x__Foo", "c", COPIED)]
    workspace.table(*rows)
    assert own_prefix(workspace.project) == "x__"
    workspace.table(("y__Foo", "d", COPIED), ("y__Bar", "e", COPIED), kind="fp")
    assert own_prefix(workspace.project) == "y__"
    (workspace.project / "sym-lib-table").write_text("(sym_lib_table")
    assert own_prefix(workspace.project) == "y__"


@pytest.mark.parametrize("name", ["Terrarium", "my_board"])
def test_fit_knows_a_copy_of_kicads_library_under_every_name(workspace, name):
    row = (f"{name}__Device", "${KIPRJMOD}/library/terrarium/Device.kicad_sym", COPIED)
    workspace.table(row)
    workspace.root.write_text(
        '(kicad_sch (version 20250114) (lib_symbols) (symbol (lib_id "'
        f'{name}__Device:R") (property "Reference" "R1") (property "Value" "10k")'
        ' (property "Footprint" "")))'
    )
    assert plan_fit(workspace.root, default_rules()).applied == [
        ("R1", "Resistor_SMD:R_0603_1608Metric")
    ]


@pytest.fixture
def asked(lamp, monkeypatch):
    """Seals the lamp with somebody at the terminal, who types this."""
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setattr("kicad_terrarium.commands.seal._can_ask", lambda: True)

    def seal(typed, *options):
        return runner.invoke(app, ["seal", str(lamp.root), *options], input=typed)

    return seal


def test_the_first_seal_asks_for_the_name_and_enter_takes_the_usual_one(asked, lamp):
    shown = asked("\n")
    assert shown.exit_code == 0
    assert "What should the project's own libraries be called in KiCad?" in shown.stdout
    assert "With Terrarium, the copy of Foo is called Terrarium__Foo." in shown.stdout
    assert "Name [Terrarium]:" in shown.stdout
    assert own_prefix(lamp.project) == "Terrarium__"
    assert "What should" not in asked("").stdout


def test_kt_asks_again_after_a_name_that_doesnt_work(asked, lamp):
    shown = asked("a__b\nmy_board\n")
    assert shown.exit_code == 0
    assert "can't have two underscores in a row" in shown.stdout
    assert "In KiCad, their libraries begin with my_board__." in shown.stdout
    assert own_prefix(lamp.project) == "my_board__"


def test_nothing_happens_if_nobody_answers(asked, lamp):
    before = lamp.snapshot()
    assert asked("").exit_code != 0
    assert lamp.snapshot() == before


@pytest.mark.parametrize("options", [["--name", "my_board"], ["--dry-run"]])
def test_kt_only_asks_if_it_needs_the_answer(asked, options):
    shown = asked("", *options)
    assert shown.exit_code == 0 and "What should" not in shown.stdout


def test_a_script_gets_no_question(lamp):
    told = json.loads(runner.invoke(app, ["seal", str(lamp.root), "--json"]).stdout)
    assert {item["name"] for item in told["libraries"]} == {"Terrarium__Foo", "Terrarium__Pads"}


def test_a_project_that_needs_no_copy_gets_no_question(asked, workspace):
    workspace.sheet()
    workspace.board.unlink()
    shown = asked("")
    assert shown.exit_code == 0 and "What should" not in shown.stdout

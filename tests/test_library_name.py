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


def _seal(workspace, name=None):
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


@pytest.mark.parametrize("name", ["Terrarium", "my_board"])
def test_a_project_that_has_lost_its_tables_still_has_its_name(lamp, name):
    _seal(lamp, name)
    for table in lamp.project.glob("*-lib-table"):
        table.unlink()
    assert own_prefix(lamp.project) == f"{name}__"
    with pytest.raises(WorkflowError, match=f"are called {name} already"):
        plan_seal(lamp.root, name="another")
    assert {item.nickname for item in _seal(lamp).libraries} == {f"{name}__Foo", f"{name}__Pads"}
    assert f'"{name}__Foo:A"' in lamp.root.read_text()
    assert verify_project(lamp.root).ok


def test_a_part_from_another_project_doesnt_give_this_one_its_name(lamp):
    """That project's libraries aren't here, so there is no copy yet whose name counts."""
    lamp.sheet("Foo:A", "Terrarium__Bar:C", footprint="Pads:One")
    assert own_prefix(lamp.project) == ""
    names = {item.nickname for item in _seal(lamp, "my_board").libraries}
    assert names == {"my_board__Foo", "my_board__Pads", "my_board__Terrarium__Bar"}
    assert own_prefix(lamp.project) == "my_board__"


def _seal_until_cut_off(lamp):
    """The libraries and the rules are written before the tables, and the sheets come last."""
    before = {path: path.read_bytes() for path in lamp.project.iterdir() if path.is_file()}
    _seal(lamp, "my_board")
    done = _texts(lamp.project)
    for path in [*lamp.project.glob("*-lib-table"), lamp.root, lamp.board]:
        path.unlink()
        if path in before:
            path.write_bytes(before[path])
    return done


def _ends_as_planned(lamp, done):
    assert own_prefix(lamp.project) == "my_board__"
    _seal(lamp)
    assert _texts(lamp.project) == done
    assert verify_project(lamp.root).ok


def test_a_seal_goes_on_with_its_name_after_it_was_cut_off(lamp):
    _ends_as_planned(lamp, _seal_until_cut_off(lamp))


@pytest.mark.parametrize("where", ["project", "global"])
def test_a_library_of_the_user_isnt_taken_for_a_copy_then(lamp, where):
    """The project has more parts of My__Foo than of Foo, whose copy is called my_board__Foo."""
    symbol = '(symbol "A" (property "Footprint" "Pads:One"))'
    foo, mine = (
        (name, lamp.library(lamp.machine / f"{name}.kicad_sym", symbol), "")
        for name in ("Foo", "My__Foo")
    )
    lamp.table(foo, *([mine] if where == "project" else []))
    lamp.table(*([mine] if where == "global" else []), where="global")
    lamp.sheet("Foo:A", *["My__Foo:A"] * 5, footprint="Pads:One")
    _ends_as_planned(lamp, _seal_until_cut_off(lamp))


def test_a_3d_model_among_the_copies_says_the_name_too(lamp):
    lamp.board.with_suffix(".kicad_dru").unlink()
    model = lamp.machine / "One.step"
    model.write_text("solid")
    pads = f'(pad "1" smd rect) (model "{model.as_posix()}")'
    lamp.footprint(lamp.machine / "Pads.pretty", "One", pads)
    _ends_as_planned(lamp, _seal_until_cut_off(lamp))


def test_a_sheet_in_a_folder_of_its_own_says_the_name_too(lamp):
    lamp.board.unlink()
    lamp.board.with_suffix(".kicad_dru").unlink()
    sheet = lamp.project / "sheets/sub.kicad_sch"
    sheet.parent.mkdir()
    lamp.sheet("Foo:A", footprint="Pads:One", path=sheet)
    link = '(sheet (property "Sheetname" "S") (property "Sheetfile" "sheets/sub.kicad_sch"))'
    lamp.sheet(extra=link)
    _seal(lamp, "my_board")
    for table in lamp.project.glob("*-lib-table"):
        table.unlink()
    assert own_prefix(lamp.project) == "my_board__"


NAMES = ["a__b", "_a", "a_", "a:b", "a/b", " a", "a.", "", "it's", "${HOME}", "my board", "a--b"]


@pytest.mark.parametrize("name", NAMES)
def test_a_name_has_to_work_in_kicad_in_every_rule_and_on_every_disk(lamp, name):
    shown = runner.invoke(app, ["seal", str(lamp.root), "--name", name])
    assert shown.exit_code == 2 and "can't be the name" in shown.stderr
    assert own_prefix(lamp.project) == ""


@pytest.mark.parametrize("name", ["my_board-2", "Ünï", "7"])
def test_letters_of_every_language_and_digits_are_fine(name):
    assert prefix_for(name) == f"{name}__"


def test_a_refusal_names_the_option_as_long_as_the_name_is_open(lamp):
    rules = lamp.board.with_suffix(".kicad_dru")
    text = rules.read_text()
    rules.write_text(text.replace("Pads:One", "P*:One"))
    with pytest.raises(WorkflowError, match="and seal again with --name Terrarium$"):
        plan_seal(lamp.root)
    with pytest.raises(WorkflowError, match="new name lamp__Pads:One.* again with --name lamp$"):
        plan_seal(lamp.root, name="lamp")
    rules.write_text(text)
    _seal(lamp, "lamp")
    rules.write_text(text.replace("Pads:One", "P*:One"))
    lamp.sheet("lamp__Foo:A", footprint="Pads:One")
    with pytest.raises(WorkflowError, match="and seal again$"):
        plan_seal(lamp.root)


def test_a_name_that_is_taken_leaves_room_for_another_one(lamp):
    taken = lamp.library(lamp.machine / "Taken.kicad_sym", "C")
    lamp.table(("Terrarium__Foo", taken, ""), where="global")
    with pytest.raises(WorkflowError, match="in use outside .*; --name gives the copies another"):
        plan_seal(lamp.root)
    assert _seal(lamp, "lamp").libraries


def test_a_pasted_part_can_have_the_name_of_the_first_copy(lamp):
    """Its project calls its copies the same, and has a library Foo as well."""
    lamp.sheet("Foo:A", "Terrarium__Foo:C", footprint="Pads:One")
    with pytest.raises(WorkflowError, match="both be called Terrarium__Foo here; --name gives"):
        plan_seal(lamp.root)
    assert _seal(lamp, "lamp").libraries


def test_a_library_of_the_user_can_begin_with_the_same_name(lamp):
    """It lies in the project and is in no table, so it only has to be added there."""
    lamp.library(lamp.project / "lib/lamp__Own.kicad_sym", "C")
    lamp.sheet("Foo:A", "lamp__Own:C", footprint="Pads:One")
    assert "lamp__Own" in {item.nickname for item in _seal(lamp, "lamp").libraries}
    assert "${KIPRJMOD}/lib/lamp__Own.kicad_sym" in (lamp.project / "sym-lib-table").read_text()
    assert not plan_seal(lamp.root).plan.changes


def test_the_name_is_part_of_the_next_step(lamp):
    shown = runner.invoke(app, ["seal", str(lamp.root), "--name", "lamp", "--dry-run"])
    assert "--name lamp writes it" in " ".join(shown.stdout.split())
    assert "--name" not in runner.invoke(app, ["seal", str(lamp.root), "--dry-run"]).stdout
    _seal(lamp, "lamp")
    lamp.sheet("lamp__Foo:A", "Foo:B", footprint="lamp__Pads:One")
    again = runner.invoke(app, ["seal", str(lamp.root), "--name", "lamp", "--dry-run"])
    assert "writes it" in again.stdout and "--name" not in again.stdout


def test_a_name_for_nothing_is_not_kept(lamp):
    lamp.sheet()
    lamp.board.unlink()
    shown = runner.invoke(app, ["seal", str(lamp.root), "--name", "lamp"])
    assert shown.exit_code == 0
    assert "No library had to be copied, so kt doesn't keep the name lamp." in shown.stdout
    assert "their libraries begin with" not in shown.stdout


def test_the_name_comes_from_the_rows_that_kt_has_made(workspace):
    assert own_prefix(workspace.project) == ""
    rows = [("Own__Foo", "a", ""), ("Terrarium", "b", COPIED), ("x__Foo", "c", COPIED)]
    workspace.table(*rows)
    assert own_prefix(workspace.project) == "x__"
    workspace.table(("y__Foo", "d", COPIED), ("y__Bar", "e", COPIED), kind="fp")
    assert own_prefix(workspace.project) == "y__"
    (workspace.project / "sym-lib-table").write_text("(sym_lib_table")
    assert own_prefix(workspace.project) == "y__"


@pytest.mark.parametrize(
    ("name", "pasted"),
    [("Terrarium", "Terrarium"), ("my_board", "my_board"), ("my_board", "Terrarium")],
)
def test_fit_knows_a_copy_of_kicads_library_under_every_name(workspace, name, pasted):
    """The part can also be pasted from another project."""
    row = (f"{name}__Device", "${KIPRJMOD}/library/terrarium/Device.kicad_sym", COPIED)
    workspace.table(row)
    workspace.root.write_text(
        '(kicad_sch (version 20250114) (lib_symbols) (symbol (lib_id "'
        f'{pasted}__Device:R") (property "Reference" "R1") (property "Value" "10k")'
        ' (property "Footprint" "")))'
    )
    assert plan_fit(workspace.root, default_rules()).applied == [
        ("R1", "Resistor_SMD:R_0603_1608Metric")
    ]


@pytest.fixture
def asked(lamp, monkeypatch):
    """Seals the lamp with somebody at the terminal, who types this."""
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setattr("kicad_terrarium.commands.seal.can_ask", lambda: True)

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
    assert "'a__b' can't be the name; take letters and digits" in shown.stdout
    assert "In KiCad, their libraries begin with my_board__." in shown.stdout
    assert own_prefix(lamp.project) == "my_board__"


def test_nothing_happens_if_nobody_answers(asked, lamp):
    before = lamp.snapshot()
    shown = asked("")
    assert shown.exit_code == 130 and "nothing was changed" in shown.stderr
    assert lamp.snapshot() == before


@pytest.mark.parametrize("options", [["--name", "my_board"], ["--dry-run"]])
def test_kt_only_asks_if_it_needs_the_answer(asked, options):
    shown = asked("", *options)
    assert shown.exit_code == 0 and "What should" not in shown.stdout


@pytest.fixture
def plucked(lamp, monkeypatch):
    """Copies a part into the lamp with somebody at the terminal, who types this."""
    monkeypatch.setattr("kicad_terrarium.commands.transfer.can_ask", lambda: True)
    source = str(lamp.machine / "Foo.kicad_sym")

    def pluck(typed, *options, part="B"):
        command = ["pluck", part, "--from", source, "--into", str(lamp.root), *options]
        return runner.invoke(app, command, input=typed)

    return pluck


def test_pluck_asks_too_if_it_makes_the_first_copy(plucked, lamp):
    shown = plucked("my_board\n")
    assert shown.exit_code == 0
    assert "What should the project's own libraries be called" in shown.stdout
    assert "in KiCad       my_board__Foo:B\n" in shown.stdout
    assert own_prefix(lamp.project) == "my_board__"
    assert "What should" not in plucked("", part="A").stdout
    names = {item.nickname for item in _seal(lamp).libraries}
    assert names == {"my_board__Foo", "my_board__Pads"}


@pytest.mark.parametrize(
    ("options", "kept"), [(["--name", "my_board"], "my_board__"), (["--dry-run"], "")]
)
def test_pluck_only_asks_if_it_needs_the_answer(plucked, lamp, options, kept):
    shown = plucked("", *options)
    assert shown.exit_code == 0 and "What should" not in shown.stdout
    assert own_prefix(lamp.project) == kept


def test_pluck_copies_nothing_if_nobody_answers(plucked, lamp):
    before = lamp.snapshot()
    shown = plucked("")
    assert shown.exit_code == 130 and "nothing was changed" in shown.stderr
    assert lamp.snapshot() == before


def test_a_script_gets_no_question(lamp):
    told = json.loads(runner.invoke(app, ["seal", str(lamp.root), "--json"]).stdout)
    assert {item["name"] for item in told["libraries"]} == {"Terrarium__Foo", "Terrarium__Pads"}


@pytest.mark.parametrize("symbols", [[], ["Terrarium__Own:C"]])
def test_a_project_that_needs_no_copy_gets_no_question(asked, workspace, symbols):
    """The user can have a library in the project that is called like a copy."""
    own = "lib/Terrarium__Own.kicad_sym"
    workspace.library(workspace.project / own, "C")
    workspace.table(("Terrarium__Own", f"${{KIPRJMOD}}/{own}", ""))
    workspace.sheet(*symbols)
    workspace.board.unlink()
    shown = asked("")
    assert shown.exit_code == 0 and "What should" not in shown.stdout

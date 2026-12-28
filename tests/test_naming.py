"""Footprints that the design names without a library."""

import pytest

from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal

PAD = '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))'


@pytest.fixture
def named(workspace):
    """A project with a part whose footprint field can say anything, on the board or not."""

    def make(*parts, board=()):
        symbols = "".join(
            f'(symbol (lib_id "Foo:A") (property "Reference" "{reference}")'
            f' (property "Footprint" "{footprint}"))'
            for reference, footprint in parts
        )
        workspace.root.write_text(
            f'(kicad_sch (version 20250114) (lib_symbols (symbol "Foo:A")) {symbols})'
        )
        placed = "".join(
            f'(footprint "{footprint}" (layer "F.Cu") (at 1 1)'
            f' (property "Reference" "{reference}") {PAD})'
            for reference, footprint in board
        )
        if board:
            workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")
        workspace.table(("Foo", workspace.library(workspace.machine / "Foo.kicad_sym", "A"), ""))

    return make


def _seal(workspace):
    result = plan_seal(workspace.root)
    result.plan.apply()
    assert plan_seal(workspace.root).plan.changes == []
    return result


@pytest.mark.parametrize("written", ["SOT", ":SOT"])
def test_the_board_says_which_library_a_footprint_is_from(workspace, named, written):
    named(("U1", written), ("U2", "Mine:SOT"), board=[("U1", "Mine:SOT"), ("U2", "Mine:SOT")])
    result = _seal(workspace)
    assert result.named_footprints == {written: "Terrarium__Mine:SOT"}
    assert not result.left_footprints
    assert workspace.root.read_text().count('"Terrarium__Mine:SOT"') == 2
    assert verify_project(workspace.root).diagnostics == []


@pytest.mark.parametrize("written", ["SOT", ":SOT"])
@pytest.mark.parametrize("placed", ["SOT", ":SOT"])
def test_a_copy_without_a_library_gets_one_of_kts_own(workspace, named, written, placed):
    named(("U1", written), board=[("U1", placed), ("H1", "LOGO")])
    result = _seal(workspace)
    assert result.named_footprints == {written: "Terrarium__Board:SOT"}
    assert '"Terrarium__Board:SOT"' in workspace.board.read_text()
    assert '(footprint "LOGO"' in workspace.board.read_text()
    assert (workspace.project / "library/terrarium/footprints/Board.pretty/SOT.kicad_mod").is_file()
    assert verify_project(workspace.root).diagnostics == []


@pytest.mark.parametrize("flag", ["", "(disabled)"])
def test_the_name_of_kts_own_library_is_never_one_of_the_users(workspace, named, flag):
    folder = workspace.machine / "board.pretty"
    workspace.footprint(folder, "SOT", PAD.replace("1 1", "9 9"))
    workspace.table(("board", folder, flag), kind="fp", where="global")
    named(("U1", "SOT"), board=[("U1", "SOT")])
    assert _seal(workspace).named_footprints == {"SOT": "Terrarium__Board_2:SOT"}
    copies = (workspace.project / "library/terrarium/footprints").rglob("*.kicad_mod")
    assert ["9 9" in copy.read_text() for copy in copies] == [False]


def test_without_a_board_the_only_library_with_that_name_is_meant(workspace, named):
    """KiCad takes the first one of any name, and that can be another one on every computer."""
    named(("U1", "SOT"), ("U2", "Both"))
    rows = []
    for library, names in {"One": ["SOT", "Both"], "Two": ["Both"]}.items():
        folder = workspace.machine / f"{library}.pretty"
        for name in names:
            workspace.footprint(folder, name)
        rows.append((library, folder, ""))
    workspace.table(*rows, kind="fp", where="global")
    result = _seal(workspace)
    assert result.named_footprints == {"SOT": "Terrarium__One:SOT"}
    assert list(result.left_footprints) == ["Both"] and '"Both"' in workspace.root.read_text()


def test_a_name_that_two_libraries_have_stays_unclear_after_a_seal(workspace, named):
    """If one of them left the table, the next seal would take the other one's footprint."""
    for library in ("Mine", "Other"):
        for name in ("SOT", "Both"):
            workspace.footprint(
                workspace.machine / f"{library}.pretty", name, f'(descr "{library}")'
            )
    workspace.table(("Other", workspace.machine / "Other.pretty", ""), kind="fp", where="global")
    workspace.table(("Mine", workspace.machine / "Mine.pretty", ""), kind="fp")
    named(("U1", "Mine:SOT"), ("U2", "Both"))
    result = _seal(workspace)
    assert [*result.left_footprints] == [*plan_seal(workspace.root).left_footprints] == ["Both"]
    assert '"Mine"' in (workspace.project / "fp-lib-table").read_text()


@pytest.mark.parametrize("others", [0, 1])
def test_a_library_and_the_projects_copy_of_it_are_one(workspace, named, others):
    """Even if another library makes the name unclear, the copy stays where a part may mean it."""
    folders = {"Pads": "PADS"} | ({"More": "MORE"} if others else {})
    for library, note in folders.items():
        for name in ("SOT", "QFN"):
            workspace.footprint(workspace.machine / f"{library}.pretty", name, f'(descr "{note}")')
    rows = [(name, workspace.machine / f"{name}.pretty", "") for name in folders]
    workspace.table(*rows, kind="fp", where="global")
    named(("U1", "Pads:SOT"), ("U2", "Pads:QFN"))
    _seal(workspace)
    text = workspace.root.read_text()
    workspace.root.write_text(text.replace("Terrarium__Pads:SOT", "SOT"))
    result = _seal(workspace)
    assert result.named_footprints == ({} if others else {"SOT": "Terrarium__Pads:SOT"})
    assert [*result.left_footprints] == ["SOT"] * others
    assert (workspace.project / "library/terrarium/footprints/Pads.pretty/SOT.kicad_mod").is_file()


@pytest.mark.parametrize(
    "board",
    [
        [("U1", "One:SOT"), ("U2", "Two:SOT")],
        [("U1", "One:SOT"), ("U2", "SOT")],
        [("U1", "One:QFN"), ("U2", "One:QFN")],
        [("U3", "One:SOT"), ("U4", "Two:SOT")],
    ],
)
def test_what_is_not_clear_stays_and_is_named(workspace, named, board):
    named(("U1", "SOT"), ("U2", "SOT"), board=board)
    result = _seal(workspace)
    assert (result.named_footprints, list(result.left_footprints)) == ({}, ["SOT"])
    assert result.left_footprints["SOT"].parts == ("U1", "U2")
    assert workspace.root.read_text().count('"SOT"') == 2


def test_a_part_that_is_not_placed_yet_gets_what_another_one_has(workspace, named):
    named(("U1", "SOT"), board=[("U3", "One:SOT")])
    assert _seal(workspace).named_footprints == {"SOT": "Terrarium__One:SOT"}
    assert verify_project(workspace.root).diagnostics == []


def test_a_copy_that_does_not_help_leaves_the_name_alone(workspace, named):
    named(("U1", "SOT"), board=[("U1", "SOT")])
    text = workspace.board.read_text()
    workspace.board.write_text(text.replace("(version 20241229)", "(version 20171130)"))
    result = _seal(workspace)
    assert (result.named_footprints, list(result.left_footprints)) == ({}, ["Board:SOT", "SOT"])
    assert '"SOT"' in workspace.root.read_text() and '"SOT"' in workspace.board.read_text()


@pytest.mark.parametrize("written", ["SOT", ":SOT", "Lost:SOT"])
def test_a_file_in_the_projects_folder_is_the_last_one_that_kt_takes(workspace, named, written):
    """Many downloads of a single part stay in the project like this, in no library table."""
    named(("U1", written))
    folder = workspace.project / "downloads/ul_MAX/footprints.pretty"
    file = workspace.footprint(folder, "SOT", PAD)
    workspace.footprint(workspace.project / "downloads/ul_TPS/footprints.pretty", "QFN", PAD)
    result = _seal(workspace)
    library = "Lost" if written == "Lost:SOT" else "Project"
    assert result.found_footprints == {f"{library}:SOT": file}
    assert not result.left_footprints and not any(item.recovered for item in result.libraries)
    assert f'"Terrarium__{library}:SOT"' in workspace.root.read_text()
    assert verify_project(workspace.root).diagnostics == []


def _own_libraries(workspace, *names):
    """Libraries that the user keeps in the project, without the footprint that is asked for."""
    folders = [workspace.project / f"library/{name}.pretty" for name in names]
    for folder in folders:
        workspace.footprint(folder, "QFN", PAD)
    rows = [(name, f"${{KIPRJMOD}}/library/{name}.pretty", "") for name in names]
    workspace.table(*rows, kind="fp")
    return folders


@pytest.mark.parametrize("libraries", [["Mine"], ["Mine", "Gone"], ["Gone", "Mine"]])
def test_a_footprint_that_comes_from_the_board_counts_as_a_file_at_once(
    workspace, named, libraries
):
    """The next seal would find its file, so without that it would still have something to do."""
    named(("U1", "Gone:SOT"), ("U2", "Mine:SOT"), board=[("U2", "Mine:SOT")])
    folders = dict(zip(libraries, _own_libraries(workspace, *libraries), strict=True))
    result = _seal(workspace)
    assert result.found_footprints == {"Gone:SOT": folders["Mine"] / "SOT.kicad_mod"}
    assert not result.left_footprints
    assert verify_project(workspace.root).diagnostics == []


@pytest.mark.parametrize("is_a_file", [True, False])
@pytest.mark.parametrize(("place", "is_the_same"), [("0 0", True), ("3 0", False)])
def test_a_file_only_replaces_what_the_board_shows_if_it_has_the_same_pads(
    workspace, named, place, is_the_same, is_a_file
):
    """kt can't take a footprint with a dimension from the board, but it sees the pads there."""
    parts = [("U1", "Gone:SOT"), ("U2", "Mine:SOT")]
    named(*parts, board=parts)
    odd = f'{PAD} (dimension (type aligned) (layer "F.Fab"))'
    text = workspace.board.read_text().replace(PAD, odd, 1)
    workspace.board.write_text(place.join(text.rsplit("0 0", 1)))
    [folder] = _own_libraries(workspace, "Mine")
    if is_a_file:
        workspace.footprint(folder, "SOT", PAD.replace("0 0", place))
    result = _seal(workspace)
    if is_the_same:
        assert result.found_footprints == {"Gone:SOT": folder / "SOT.kicad_mod"}
        assert not result.left_footprints
    else:
        assert not result.found_footprints
        [left] = result.left_footprints.values()
        assert left.parts == ("U1",) and "it has a (dimension ...) form" in left.reason


def test_two_different_ones_from_the_board_dont_say_which_is_meant(workspace, named):
    parts = [("U1", "Mine:SOT"), ("U2", "Yours:SOT")]
    named(("U3", "Gone:SOT"), *parts, board=parts)
    text = workspace.board.read_text()
    workspace.board.write_text("oval".join(text.rsplit("rect", 1)))
    _own_libraries(workspace, "Mine", "Yours")
    [left] = _seal(workspace).left_footprints.values()
    assert left.parts == ("U3",) and "several different ones" in left.reason


@pytest.mark.parametrize("bodies", [(PAD, PAD), (PAD, PAD.replace("rect", "oval"))])
def test_two_files_of_one_name_have_to_be_the_same(workspace, named, bodies):
    named(("U1", "SOT"))
    for number, body in enumerate(bodies):
        workspace.footprint(workspace.project / f"{number}/footprints.pretty", "SOT", body)
    assert list(_seal(workspace).left_footprints) == ["SOT"] * (len(set(bodies)) - 1)

import pytest

from kicad_terrarium.core.project import (
    NotRootError,
    ProjectError,
    locate_root,
    placed_ids,
    project_schematics,
    read_sheet_tree,
    require_own_root,
)

CHILD = '(sheet (property "Sheetfile" "{}"))'


def _child(workspace, name, *symbols, extra=""):
    path = workspace.project / name
    path.parent.mkdir(exist_ok=True)
    return workspace.sheet(*symbols, path=path, extra=extra)


def test_walk_finds_root_and_children_once_even_in_a_circle(workspace):
    workspace.sheet(extra=CHILD.format("sub/power.kicad_sch"))
    child = _child(workspace, "sub/power.kicad_sch", "Device:R")
    child.write_text(
        child.read_text().replace(")\n)", ")\n" + CHILD.format("../board.kicad_sch") + ")")
    )
    sheets = project_schematics(workspace.root)
    assert [sheet.name for sheet in sheets] == ["board.kicad_sch", "power.kicad_sch"]
    assert placed_ids(sheets) == ["Device:R"]


@pytest.mark.parametrize("field", ["Sheetfile", "Sheet file", "SHEETFILE"])
def test_kicad_6_and_differently_written_sheet_fields_are_followed(workspace, field):
    workspace.sheet(extra=CHILD.format("power.kicad_sch").replace("Sheetfile", field))
    _child(workspace, "power.kicad_sch", "Device:R")
    assert placed_ids(project_schematics(workspace.root)) == ["Device:R"]


def test_a_sheet_without_a_file_name_is_an_error(workspace):
    workspace.sheet(extra='(sheet (property "Sheetname" "power"))')
    with pytest.raises(ProjectError, match="no file name"):
        project_schematics(workspace.root)


def test_project_walk_rejects_a_non_schematic_document(workspace):
    workspace.root.write_text("(not_kicad)")
    with pytest.raises(ProjectError, match="invalid schematic"):
        project_schematics(workspace.root)


@pytest.mark.parametrize(
    ("written", "code"),
    [
        ("{project}/power.kicad_sch", "absolute-path"),
        ("sub\\\\power.kicad_sch", "backslash-path"),
        ("gone.kicad_sch", "missing-path"),
        ("../elsewhere.kicad_sch", "external-path"),
    ],
)
def test_a_child_that_only_opens_on_this_computer_is_reported(workspace, written, code):
    _child(workspace, "power.kicad_sch", "Device:R")
    workspace.sheet(extra=CHILD.format(written.format(project=workspace.project)))
    tree = read_sheet_tree(workspace.root)
    assert [problem.code for problem in tree.problems] == [code]
    assert tree.complete is (code == "absolute-path")
    with pytest.raises(ProjectError):
        project_schematics(workspace.root)


def _listed(workspace, *names):
    sheets = ", ".join(f'{{"filename": "{name}"}}' for name in names)
    (workspace.project / "board.kicad_pro").write_text(
        f'{{"schematic": {{"top_level_sheets": [{sheets}]}}}}'
    )


@pytest.mark.parametrize("names", [(), ("board.kicad_sch",), ("gone.kicad_sch",)])
def test_the_sheet_named_after_the_project_is_its_root(workspace, names):
    _listed(workspace, *names)
    assert require_own_root(workspace.root).sheet == workspace.root


def test_a_different_listed_root_is_not_mixed_up_with_the_project_name(workspace):
    workspace.sheet(path=workspace.project / "main.kicad_sch")
    _listed(workspace, "main.kicad_sch")
    with pytest.raises(NotRootError, match="which opens main.kicad_sch"):
        require_own_root(workspace.root)


def test_a_listed_name_in_other_letter_case_is_only_a_note(workspace):
    if not (workspace.project / "BOARD.KICAD_SCH").exists():
        pytest.skip("this disk tells upper and lower case apart")
    _listed(workspace, "Board.kicad_sch")
    project = require_own_root(workspace.root)
    assert project.sheet.name == "board.kicad_sch"
    [note] = project.notes
    assert note == "board.kicad_pro lists Board.kicad_sch, but the file is board.kicad_sch"
    assert locate_root(workspace.project / "BOARD.kicad_sch").name == "board.kicad_sch"


def test_a_path_that_is_not_there_is_not_taken_for_a_wrong_file(workspace):
    with pytest.raises(ProjectError, match="gone.kicad_sch doesn't exist"):
        locate_root(workspace.project / "gone.kicad_sch")
    with pytest.raises(ProjectError, match="not a .kicad_sch file: .*board.kicad_pro"):
        locate_root(workspace.project / "board.kicad_pro")


def test_a_project_file_may_start_with_a_byte_order_mark(workspace):
    workspace.sheet(path=workspace.project / "main.kicad_sch")
    _listed(workspace, "main.kicad_sch")
    settings = workspace.project / "board.kicad_pro"
    settings.write_bytes(b"\xef\xbb\xbf" + settings.read_bytes())
    with pytest.raises(NotRootError, match="which opens main.kicad_sch"):
        require_own_root(workspace.root)


@pytest.mark.parametrize("content", ["{", "[]", '{"schematic": {"top_level_sheets": ["x"]}}'])
def test_an_unreadable_project_file_is_refused(workspace, content):
    (workspace.project / "board.kicad_pro").write_text(content)
    with pytest.raises(ProjectError, match="cannot read"):
        require_own_root(workspace.root)


def test_a_sheet_that_is_a_link_is_refused_but_a_linked_folder_is_fine(workspace, tmp_path):
    folder = tmp_path / "shortcut"
    folder.symlink_to(workspace.project)
    assert locate_root(folder / "board.kicad_sch") == workspace.root

    lone = tmp_path / "lone"
    lone.mkdir()
    (lone / "board.kicad_sch").symlink_to(workspace.root)
    with pytest.raises(ProjectError, match="is a link to"):
        locate_root(lone / "board.kicad_sch")

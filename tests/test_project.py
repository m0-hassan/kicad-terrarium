import json
import os
from pathlib import Path

import pytest

from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.portable import repository_of
from kicad_terrarium.core.project import (
    NotRootError,
    ProjectError,
    find_root,
    locate_root,
    placed_ids,
    project_file_of,
    project_schematics,
    projects_sharing_folder,
    read_sheet_tree,
    require_own_root,
    root_to_check,
)
from kicad_terrarium.core.verify import verify_project

CHILD = '(sheet (property "Sheetname" "S") (property "Sheetfile" "{}"))'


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
    sheets = project_schematics(workspace.root).sheets
    assert [sheet.name for sheet in sheets] == ["board.kicad_sch", "power.kicad_sch"]
    assert placed_ids(sheets) == ["Device:R"]


@pytest.mark.parametrize("field", ["Sheetfile", "Sheet file", "SHEETFILE"])
def test_kicad_6_and_differently_written_sheet_fields_are_followed(workspace, field):
    workspace.sheet(extra=CHILD.format("power.kicad_sch").replace("Sheetfile", field))
    _child(workspace, "power.kicad_sch", "Device:R")
    assert placed_ids(project_schematics(workspace.root).sheets) == ["Device:R"]


def test_a_sheet_without_a_file_name_is_an_error(workspace):
    workspace.sheet(extra='(sheet (property "Sheetname" "power"))')
    with pytest.raises(ProjectError, match="no file name"):
        project_schematics(workspace.root)


def test_project_walk_rejects_a_non_schematic_document(workspace):
    workspace.root.write_text("(not_kicad)")
    with pytest.raises(ProjectError, match="invalid schematic"):
        project_schematics(workspace.root)


def test_a_sheet_that_kicad_cannot_open_is_reported_and_never_sealed(workspace):
    """An AI agent wrote it. KiCad only says that it failed to load the schematic."""
    broken = '(symbol "Mine:ANNA-B112" (symbol "ANNA_1_1"))'
    power = (
        f"(kicad_sch (version 20250114) (lib_symbols {broken}) {CHILD.format('deeper.kicad_sch')})"
    )
    (workspace.project / "power.kicad_sch").write_text(power)
    _child(workspace, "deeper.kicad_sch", "Device:R")
    workspace.sheet(extra=CHILD.format("power.kicad_sch"))
    [problem] = verify_project(workspace.root).diagnostics
    assert problem.code == "invalid-schematic" and "a unit called 'ANNA_1_1'" in problem.message
    assert [item.code for item in audit_project(workspace.root).findings] == ["invalid-schematic"]
    with pytest.raises(ProjectError, match="invalid schematic power.kicad_sch"):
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
def test_a_child_that_only_opens_on_this_computer_is_reported_once(workspace, written, code):
    _child(workspace, "power.kicad_sch", "Device:R")
    child = CHILD.format(written.format(project=workspace.project.as_posix()))
    workspace.sheet(extra=f"{child} {child}")
    tree = read_sheet_tree(workspace.root)
    assert [problem.code for problem in tree.problems] == [code]
    assert tree.complete is (code == "absolute-path")
    with pytest.raises(ProjectError):
        project_schematics(workspace.root)


def _shared_sheet(workspace):
    """Two keyboards of one repository share this sheet, so it lies beside both projects."""
    shared = workspace.machine.parent / "common/left.kicad_sch"
    shared.parent.mkdir()
    workspace.sheet("Parts:R", path=shared)
    workspace.sheet(extra=CHILD.format("../common/left.kicad_sch"))
    return shared


def test_a_sheet_beside_the_project_is_there_for_whoever_clones_the_repository(workspace):
    shared = _shared_sheet(workspace)
    tree = read_sheet_tree(workspace.root)
    assert [problem.code for problem in tree.problems] == ["external-path"]
    (workspace.machine.parent / ".git").mkdir()
    tree = read_sheet_tree(workspace.root)
    assert tree.sheets == [workspace.root, shared] and tree.complete
    assert tree.outside == {"../common/left.kicad_sch": shared} and not tree.problems


def test_seal_leaves_a_sheet_alone_that_another_project_may_use(workspace):
    _shared_sheet(workspace)
    (workspace.machine.parent / ".git").mkdir()
    with pytest.raises(ProjectError, match="another project may use it too"):
        project_schematics(workspace.root)


def test_a_path_that_comes_back_into_the_project_is_inside_it(workspace):
    _child(workspace, "power.kicad_sch", "Device:R")
    (workspace.machine.parent / ".git").mkdir()
    workspace.sheet(extra=CHILD.format("../project/power.kicad_sch"))
    tree = read_sheet_tree(workspace.root)
    assert len(tree.sheets) == 2 and not tree.outside
    assert project_schematics(workspace.root).sheets == tree.sheets


def test_the_repository_is_the_nearest_one_and_never_the_home_folder(tmp_path, monkeypatch):
    project = tmp_path / "boards/lamp"
    project.mkdir(parents=True)
    assert repository_of(project) is None
    (tmp_path / ".git").mkdir()
    assert repository_of(project) == tmp_path
    (tmp_path / "boards/.git").write_text("gitdir: ../.git/modules/boards")
    assert repository_of(project) == tmp_path / "boards"
    (tmp_path / "boards/.git").unlink()
    for home in (tmp_path, tmp_path / "boards/.."):
        monkeypatch.setattr(Path, "home", lambda home=home: home)
        assert repository_of(project) is None


@pytest.mark.parametrize("names", [(), ("board.kicad_sch",), ("gone.kicad_sch",)])
def test_the_sheet_named_after_the_project_is_its_root(workspace, names):
    workspace.list_sheets(*names)
    assert require_own_root(workspace.root).sheet == workspace.root


def test_the_root_sheet_may_have_a_name_of_its_own(workspace):
    main = workspace.sheet(path=workspace.project / "main.kicad_sch")
    workspace.list_sheets("main.kicad_sch")
    project_file = workspace.project / "board.kicad_pro"
    assert find_root(workspace.project) == find_root(project_file) == main
    assert project_file_of(main) == project_file
    assert require_own_root(main).project_file == project_file
    assert root_to_check(main) == (main, [])

    for check in (require_own_root, root_to_check):
        with pytest.raises(NotRootError, match="which opens main.kicad_sch; run kt on that sheet"):
            check(workspace.root)


def test_a_project_with_several_roots_can_be_named_by_each_of_them(workspace):
    first, second = (
        workspace.sheet(path=workspace.project / f"{name}.kicad_sch") for name in ("one", "two")
    )
    workspace.list_sheets("one.kicad_sch", "two.kicad_sch")
    assert find_root(workspace.project) == first
    for sheet in (first, second):
        assert require_own_root(sheet).project_file.name == "board.kicad_pro"
        assert project_schematics(sheet).sheets == [first, second]
    with pytest.raises(NotRootError, match="which opens one.kicad_sch and two.kicad_sch; run kt"):
        require_own_root(workspace.root)


def test_a_sheet_below_two_roots_has_a_place_in_each(workspace):
    def drawn(name, *inside):
        links = "".join(
            f'(sheet (uuid "{child}-in-{name}") (property "Sheetname" "{child}")'
            f' (property "Sheetfile" "{child}.kicad_sch"))'
            for child in inside
        )
        (workspace.project / f"{name}.kicad_sch").write_text(
            f'(kicad_sch (version 20250114) (uuid "{name}") (lib_symbols) {links})'
        )

    drawn("board", "shared")
    drawn("second", "shared")
    drawn("shared")
    workspace.list_sheets("board.kicad_sch", "second.kicad_sch")
    tree = read_sheet_tree(workspace.root)
    assert [sheet.stem for sheet in tree.sheets] == ["board", "shared", "second"]
    assert tree.places[workspace.project / "shared.kicad_sch"] == [
        "/board/shared-in-board",
        "/second/shared-in-second",
    ]


def test_a_second_root_has_to_be_in_the_project_folder_too(workspace):
    workspace.sheet("Parts:R")
    outside = workspace.sheet("Parts:C", path=workspace.machine / "far.kicad_sch")
    workspace.list_sheets("board.kicad_sch", os.path.relpath(outside, workspace.project))
    tree = read_sheet_tree(workspace.root)
    assert tree.sheets == [workspace.root] and not tree.complete
    assert "has a top-level sheet that others can't open" in tree.problems[0].message
    with pytest.raises(ProjectError, match="leaves the project folder"):
        project_schematics(workspace.root)


def test_other_projects_in_the_folder_are_found_by_their_own_root(workspace):
    workspace.sheet(path=workspace.project / "main.kicad_sch")
    other = workspace.project / "lamps.kicad_pro"
    other.write_text('{"schematic": {"top_level_sheets": [{"filename": "main.kicad_sch"}]}}')
    (workspace.project / "leftover.kicad_pro").write_text("{}")
    assert projects_sharing_folder(workspace.project / "board.kicad_pro") == [other]
    assert projects_sharing_folder(workspace.project / "gone.kicad_pro")[-1] == other


def test_a_project_goes_by_the_sheet_that_only_it_opens(workspace):
    lamps = workspace.sheet(path=workspace.project / "lamps.kicad_sch")
    other = lamps.with_suffix(".kicad_pro")
    names = ["board.kicad_sch", "lamps.kicad_sch"]
    listed = [{"filename": name} for name in names]
    other.write_text(json.dumps({"schematic": {"top_level_sheets": listed}}))
    assert find_root(other) == lamps
    assert [sheet.name for sheet in project_schematics(lamps).sheets] == names
    root = find_root(workspace.project / "board.kicad_pro")
    assert project_schematics(root).sheets == [workspace.root]

    other.write_text(json.dumps({"schematic": {"top_level_sheets": listed[:1]}}))
    with pytest.raises(ProjectError, match="the same sheet as board.kicad_pro.*name board.kicad_"):
        find_root(other)


@pytest.mark.parametrize(
    ("names", "missing"),
    [
        (("board.kicad_sch", "gone.kicad_sch"), ["gone.kicad_sch"]),
        (("two.kicad_sch", "gone.kicad_sch"), []),
        (("gone.kicad_sch", "lost.kicad_sch"), []),
    ],
)
def test_the_sheet_named_after_the_project_only_replaces_a_missing_one_once(
    workspace, names, missing
):
    workspace.sheet(path=workspace.project / "two.kicad_sch")
    workspace.list_sheets(*names)
    tree = read_sheet_tree(workspace.root)
    assert workspace.root in tree.sheets
    assert not tree.problems and tree.complete
    assert tree.gone == [f"board.kicad_pro lists {name}, which doesn't exist" for name in missing]


def test_what_macos_leaves_beside_a_file_is_no_project(workspace):
    for name in ("board.kicad_pro", "board.kicad_sch"):
        (workspace.project / f"._{name}").write_bytes(b"\x00\x05\x16\x07\xff")
    project_file = workspace.project / "board.kicad_pro"
    assert find_root(workspace.project) == workspace.root
    assert projects_sharing_folder(project_file) == []
    assert project_file_of(workspace.root) == project_file


def test_a_listed_name_in_other_letter_case_is_only_a_note(workspace):
    if not (workspace.project / "BOARD.KICAD_SCH").exists():
        pytest.skip("this disk tells upper and lower case apart")
    workspace.list_sheets("Board.kicad_sch")
    project = require_own_root(workspace.root)
    assert project.sheet.name == "board.kicad_sch"
    [note] = project.notes
    assert note == "board.kicad_pro lists Board.kicad_sch, but the file is board.kicad_sch"
    assert locate_root(workspace.project / "BOARD.kicad_sch").name == "board.kicad_sch"


def test_a_path_that_is_not_there_is_not_taken_for_a_wrong_file(workspace):
    with pytest.raises(ProjectError, match="gone.kicad_sch doesn't exist"):
        locate_root(workspace.project / "gone.kicad_sch")
    with pytest.raises(ProjectError, match="board.kicad_pro isn't a schematic; name the"):
        locate_root(workspace.project / "board.kicad_pro")


def test_a_project_file_may_start_with_a_byte_order_mark(workspace):
    workspace.sheet(path=workspace.project / "main.kicad_sch")
    workspace.list_sheets("main.kicad_sch")
    settings = workspace.project / "board.kicad_pro"
    settings.write_bytes(b"\xef\xbb\xbf" + settings.read_bytes())
    with pytest.raises(NotRootError, match="which opens main.kicad_sch"):
        require_own_root(workspace.root)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("{", "cannot read board.kicad_pro: "),
        ("[]", "cannot read board.kicad_pro: "),
        ('{"schematic": {"top_level_sheets": ["x"]}}', "cannot read the sheet list in board"),
        ("", "board.kicad_pro is empty"),
        ("version https://git-lfs.github.com/spec/v1\n", "is a Git LFS placeholder.*git lfs pull"),
    ],
)
def test_an_unreadable_project_file_is_refused(workspace, content, message):
    (workspace.project / "board.kicad_pro").write_text(content)
    with pytest.raises(ProjectError, match=message):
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


def _projects(folder, *names):
    for name in names:
        path = folder / f"{name}.kicad_pro"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
        path.with_suffix(".kicad_sch").write_text("(kicad_sch)")


@pytest.mark.parametrize(
    ("projects", "message"),
    [
        ([], "{} has no KiCad project"),
        (["hw/a"], "{} has no KiCad project itself, so name the one below it: hw/a.kicad_pro"),
        (["b/c/d", "a"], "a.kicad_sch"),
        (["a", "b"], "{} has 2 KiCad projects, so name one: a.kicad_pro, b.kicad_pro"),
        (
            ["z/y/deep", *(f"{letter}/x" for letter in "abcdef"), "a-backups/x", ".git/x"],
            "{} has no KiCad project itself, so name one below it: a/x.kicad_pro, b/x.kicad_pro, "
            "c/x.kicad_pro, d/x.kicad_pro and 3 more",
        ),
    ],
)
def test_a_folder_that_is_no_project_says_what_is_there(tmp_path, projects, message):
    folder = tmp_path / "here"
    folder.mkdir()
    _projects(folder, *projects)
    if message.endswith(".kicad_sch"):
        assert find_root(folder) == folder / message
        return
    for called, name in (("", str(folder)), ("this folder", "this folder")):
        with pytest.raises(ProjectError) as error:
            find_root(folder, called)
        said, _, advice = str(error.value).partition("; ")
        assert said == message.format(name)
        assert bool(advice) is (bool(called) and not projects)


def test_a_folder_with_only_half_a_project_says_which_half(tmp_path):
    (tmp_path / "main.kicad_sch").write_text("(kicad_sch)")
    with pytest.raises(ProjectError, match="has schematics but no .kicad_pro, so name the top"):
        find_root(tmp_path)
    (tmp_path / "main.kicad_sch").unlink()
    (tmp_path / "main.kicad_pro").write_text("{}")
    with pytest.raises(ProjectError, match="main.kicad_pro has no schematic, kt looked for main"):
        find_root(tmp_path)


def test_kt_never_looks_through_the_home_folder(tmp_path, monkeypatch):
    _projects(tmp_path / "Documents", "private")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for folder in (tmp_path, tmp_path.parent):
        with pytest.raises(ProjectError, match="has no KiCad project$"):
            find_root(folder)


def test_every_place_of_a_sheet_is_known(workspace):
    """A path has the identifiers of the root and of each child sheet on the way."""

    def child(identifier, name):
        return CHILD.format(name).replace("(sheet", f'(sheet (uuid "{identifier}")', 1)

    def sheet(name, identifier, *children):
        (workspace.project / name).write_text(
            f'(kicad_sch (version 20250114) (uuid "{identifier}") (lib_symbols)'
            f" {' '.join(children)})"
        )

    twice = child("p", "power.kicad_sch"), child("q", "power.kicad_sch")
    sheet("board.kicad_sch", "root", *twice)
    sheet("power.kicad_sch", "other", child("f", "filter.kicad_sch"))
    sheet("filter.kicad_sch", "third", child("x", "power.kicad_sch"))
    places = read_sheet_tree(workspace.root).places
    assert {path.name: found for path, found in places.items()} == {
        "board.kicad_sch": ["/root"],
        "power.kicad_sch": ["/root/p", "/root/q"],
        "filter.kicad_sch": ["/root/p/f", "/root/q/f"],
    }


def test_messages_have_the_names_of_this_project(workspace):
    """Two projects share a sheet, and the other one was saved last."""
    shared = """(kicad_sch (version 20250114) (lib_symbols)
        (symbol (lib_id "Gone:X") (property "Reference" "U9")
        (property "Value" "X") (property "Footprint" "Bad")
        (instances (project "a" (path "/other/s" (reference "U9")))
          (project "board" (path "/root/s" (reference "U1"))))))"""
    (workspace.project / "shared.kicad_sch").write_text(shared)
    child = CHILD.format("shared.kicad_sch").replace("(sheet", '(sheet (uuid "s")', 1)
    workspace.root.write_text(f'(kicad_sch (version 20250114) (uuid "root") (lib_symbols) {child})')
    messages = [item.message for item in verify_project(workspace.root).diagnostics]
    messages += [item.message for item in audit_project(workspace.root).findings]
    assert any("U1" in message for message in messages)
    assert not any("U9" in message for message in messages)

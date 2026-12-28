"""3D models whose path leads nowhere. Often the project or KiCad has them, under the same name."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal

LOST = "C:/Users/somebody/3dmodels/Part.step"
HERE = "${KIPRJMOD}/3D Models/Part.step"
FOUND = f'(model "{HERE}")'
KICADS = "Resistor_SMD.3dshapes/R_0603_1608Metric"
LFS = "version https://git-lfs.github.com/spec/v1\noid sha256:1\nsize 1\n"
ADVICE = "links 3D models once their files are in the project's folder or in Downloads"

runner = CliRunner()


@pytest.fixture
def lost(workspace):
    """A footprint in the project and on the board, with a path from another computer."""
    _use(workspace, LOST)
    return workspace


def _use(workspace, path):
    folder = workspace.project / "library/Parts.pretty"
    workspace.footprint(folder, "Pad", f'(model "{path}")')
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "{path}")))'
    )


def _add(workspace, place="3D Models/Part.step", content="solid"):
    file = workspace.project / place
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content)
    return file


def _codes(workspace):
    return {item.code for item in verify_project(workspace.root).diagnostics}


def _run(workspace, command, *options, code):
    result = runner.invoke(app, [command, str(workspace.root), *options])
    assert result.exit_code == code, result.output
    return result.stdout


@pytest.mark.parametrize(
    "path",
    [
        LOST,
        "C:\\\\Users\\\\somebody\\\\PART.STEP",
        "/home/somebody/Part.step",
        "${MY_MODELS}/Part.step",
        ":MY_MODELS:Part.step",
        "${KIPRJMOD}/earlier/Part.step",
        "${KICAD10_3DMODEL_DIR}/Mine.3dshapes/Part.step",
        "Part.step",
    ],
)
def test_seal_links_a_lost_model_to_the_file_with_its_name(workspace, path):
    _use(workspace, path)
    _add(workspace)
    assert _codes(workspace) == {"misplaced-model"}
    result = plan_seal(workspace.root)
    assert result.missing_models == ()
    assert list(result.found_models.values()) == [HERE]
    result.plan.apply()
    assert FOUND in (workspace.project / "library/Parts.pretty/Pad.kicad_mod").read_text()
    assert FOUND in workspace.board.read_text()
    assert _codes(workspace) == set()
    assert plan_seal(workspace.root).plan.changes == []


def test_a_footprint_that_is_copied_gets_the_right_path_too(workspace):
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Pad", f'(model "{LOST}")')
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "{LOST}")))'
    )
    _add(workspace)
    plan_seal(workspace.root).plan.apply()
    copy = workspace.project / "library/terrarium/footprints/Parts.pretty/Pad.kicad_mod"
    assert FOUND in copy.read_text() and FOUND in workspace.board.read_text()
    assert LOST in (parts / "Pad.kicad_mod").read_text()
    assert _codes(workspace) == set()


def test_several_files_with_the_name_count_only_if_they_are_the_same(lost):
    far = _add(lost, "old/models/Part.step")
    _add(lost, "models/part.STEP")
    assert plan_seal(lost.root).found_models == {LOST: "${KIPRJMOD}/models/part.STEP"}
    far.write_text("another solid")
    result = plan_seal(lost.root)
    assert result.found_models == {} and result.missing_models == (LOST,)
    assert _codes(lost) == {"missing-model"}


@pytest.mark.parametrize(
    ("place", "content"),
    [
        ("models/Part.stp", "solid"),
        ("models/Part-2.step", "solid"),
        ("models/Part.step", ""),
        (".history/Part.step", "solid"),
        ("board-backups/Part.step", "solid"),
        ("another/Part.step", "solid"),
    ],
)
def test_a_file_that_may_be_another_or_has_no_content_does_not_count(lost, place, content):
    _add(lost, place, content)
    _add(lost, "another/another.kicad_pro", "{}")
    assert _codes(lost) == {"missing-model"}
    assert plan_seal(lost.root).missing_models == (LOST,)


@pytest.mark.parametrize("place", ["machine", "project"])
def test_a_model_that_git_has_not_downloaded_does_not_stop_a_seal(workspace, monkeypatch, place):
    """A second seal copies it once it is there, unless it was in the project all along."""
    monkeypatch.setenv("MY_MODELS", str(workspace.machine / "models"))
    path = "${MY_MODELS}/Part.step" if place == "machine" else HERE
    folder = workspace.machine / "models" if place == "machine" else workspace.project / "3D Models"
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Pad", f'(model "{path}")')
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "{path}")))'
    )
    folder.mkdir(exist_ok=True)
    (folder / "Part.step").write_text(LFS)
    title = "still in Git LFS, so run 'git lfs pull'"
    preview = _run(workspace, "seal", "--dry-run", code=0)
    assert f"{title} first" in preview and "once their files" not in preview
    done = json.loads(_run(workspace, "seal", "--json", code=1))
    assert done["missing_models"] == done["undownloaded_models"] == [path]
    assert {item["code"] for item in done["problems"]} == {"undownloaded-model"}
    assert '"Terrarium__Parts:Pad"' in workspace.board.read_text()
    page = _run(workspace, "seal", code=1)
    assert f"{title}\n    3D models    Part\n" in page and "only lacks a 3D model" in page
    (folder / "Part.step").write_text("ISO-10303-21;")
    again = json.loads(_run(workspace, "seal", "--json", code=0))
    assert again["custom_models"] == 1 and bool(again["changes"]) == (place == "machine")


def test_a_lost_model_can_be_one_that_git_has_yet_to_download(lost):
    file = _add(lost, "models/Part.step", LFS)
    assert _codes(lost) == {"undownloaded-model"}
    result = plan_seal(lost.root)
    assert result.undownloaded_models == result.missing_models == (LOST,)
    file.write_text("solid")
    assert plan_seal(lost.root).found_models == {LOST: "${KIPRJMOD}/models/Part.step"}


def _borrow(workspace, model):
    """A footprint in a library beside the project, with a model beside that."""
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Pad", f'(model "{model}")')
    workspace.table(("Parts", parts, ""), kind="fp")
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "{model}")))'
    )
    return parts


@pytest.mark.parametrize("is_repository", [True, False])
def test_a_model_beside_its_library_is_still_found_after_git_has_downloaded_it(
    workspace, is_repository
):
    """The path starts at the library, and the copy of the footprint is in another one."""
    model = _borrow(workspace, "Part.step") / "Part.step"
    model.write_text(LFS)
    path = model.resolve().as_posix()
    if is_repository:
        (workspace.machine.parent / ".git").mkdir()
        path = "${KIPRJMOD}/../machine/Parts.pretty/Part.step"
    done = json.loads(_run(workspace, "seal", "--json", code=1))
    assert done["missing_models"] == done["undownloaded_models"] == [path]
    assert f'(model "{path}")' in workspace.board.read_text()
    assert _codes(workspace) - {"outside-folder"} == {"undownloaded-model"}
    assert json.loads(_run(workspace, "seal", "--json", code=1))["changes"] == []
    model.write_text("ISO-10303-21;")
    assert json.loads(_run(workspace, "seal", "--json", code=0))["custom_models"] == 1
    assert _codes(workspace) == set()


@pytest.mark.parametrize("is_repository", [True, False])
@pytest.mark.parametrize("ending", ["step", "stp"])
def test_a_picture_waits_for_the_solid_beside_it(workspace, ending, is_repository):
    """If only the picture were copied, no later seal would bring the solid."""
    parts = _borrow(workspace, "Part.wrl")
    (parts / "Part.wrl").write_text("#VRML V2.0 utf8")
    solid = parts / f"Part.{ending}"
    solid.write_text(LFS)
    if is_repository:
        (workspace.machine.parent / ".git").mkdir()
    page = _run(workspace, "seal", code=1)
    assert "only lacks a 3D model" in page
    assert "still in Git LFS, so run 'git lfs pull'\n    3D models    Part\n" in page
    assert ("undownloaded-model" in _codes(workspace)) != is_repository
    solid.write_text("ISO-10303-21;")
    _run(workspace, "seal", code=0)
    copies = workspace.project / "library/terrarium/models/Terrarium__Parts"
    assert {file.suffix for file in copies.iterdir()} == {".wrl", f".{ending}"}


@pytest.mark.parametrize("was_placed_again", [True, False])
def test_the_projects_copy_does_for_a_model_that_waits(workspace, was_placed_again):
    """The library got a STEP file after the seal. Git LFS doesn't have to download it for this."""
    parts = _borrow(workspace, "Part.wrl")
    (parts / "Part.wrl").write_text("#VRML V2.0 utf8")
    plan_seal(workspace.root).plan.apply()
    sealed = workspace.board.read_text()
    (parts / "Part.step").write_text(LFS)
    placed = '(footprint "Parts:Pad" (model "Part.wrl"))'
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.board.write_text(
        f"(kicad_pcb (version 20241229) {placed})"
        if was_placed_again
        else sealed.rstrip().removesuffix(")") + f"{placed})"
    )
    _run(workspace, "seal", code=0)
    assert workspace.board.read_text().replace(placed, "").count("Part.wrl") == 0
    assert _codes(workspace) == set() and not plan_seal(workspace.root).plan.changes
    (parts / "Part.wrl").write_text("#VRML V2.0 utf8 another one")
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")
    assert plan_seal(workspace.root).undownloaded_models


def test_a_copy_that_fills_the_place_of_a_missing_model_ends_the_wait(workspace):
    """A clone without Git LFS, whose library is here with the real file."""
    parts = _borrow(workspace, "Part.step")
    (parts / "Part.step").write_text("ISO-10303-21;")
    plan_seal(workspace.root).plan.apply()
    [copy] = (workspace.project / "library/terrarium/models").rglob("Part-*")
    copy.write_text(LFS)
    assert plan_seal(workspace.root).undownloaded_models
    placed = '(footprint "Parts:Pad" (model "Part.step"))'
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    board = workspace.board.read_text().rstrip().removesuffix(")")
    workspace.board.write_text(f"{board}{placed})")
    done = json.loads(_run(workspace, "seal", "--json", code=0))
    assert done["missing_models"] == [] and copy.read_text() == "ISO-10303-21;"


def test_the_model_that_git_has_downloaded_counts_if_there_are_two(workspace):
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Pad", '(model "Part.step")')
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "Part.step")))'
    )
    _add(workspace, "Part.step", LFS)
    (parts / "Part.step").write_text("solid")
    result = plan_seal(workspace.root)
    assert (result.missing_models, result.model_files) == ((), 1)


def test_an_empty_solid_beside_a_picture_stays_where_it_is(workspace):
    parts = _borrow(workspace, "Part.wrl")
    (parts / "Part.wrl").write_text("#VRML V2.0 utf8")
    (parts / "Part.step").write_text("")
    plan_seal(workspace.root).plan.apply()
    copies = (workspace.project / "library/terrarium/models").rglob("Part*")
    assert [file.suffix for file in copies] == [".wrl"]


def test_a_link_to_a_file_does_not_count(lost, tmp_path):
    (tmp_path / "Part.step").write_text("solid")
    (lost.project / "Part.step").symlink_to(tmp_path / "Part.step")
    assert plan_seal(lost.root).missing_models == (LOST,)


def test_kt_does_not_look_for_a_model_through_the_home_folder(lost, monkeypatch):
    _add(lost)
    monkeypatch.setattr(Path, "home", lambda: lost.project)
    assert plan_seal(lost.root).missing_models == (LOST,)


def test_the_copy_of_an_earlier_seal_counts(lost):
    copy = "library/terrarium/models/Parts/Part-0123456789ab.step"
    _add(lost, copy)
    assert plan_seal(lost.root).found_models == {LOST: f"${{KIPRJMOD}}/{copy}"}


def test_a_model_that_is_on_this_computer_is_copied_as_before(workspace):
    here = workspace.machine / "Part.step"
    here.write_text("the one that the path means")
    _use(workspace, here.as_posix())
    _add(workspace)
    assert _codes(workspace) == {"nonportable-model"}
    result = plan_seal(workspace.root)
    assert result.found_models == {} and result.changed_model_files == 1


def test_a_format_that_kicad_cannot_read_gets_no_false_advice(workspace):
    drawing = workspace.machine / "Widget.f3d"
    drawing.write_text("the drawing of another program")
    _use(workspace, drawing.as_posix())
    for command in ("verify", "seal"):
        said = " ".join(_run(workspace, command, code=1).split())
        assert "in a format that KiCad can't read 3D models Widget.f3d" in said
        assert ADVICE not in said and "links 3D models" not in said


def test_every_command_says_what_helps(lost, monkeypatch):
    monkeypatch.chdir(lost.project)
    shown = _run(lost, "verify", code=1)
    assert "board only lacks a 3D model\n" in shown
    assert "missing on this computer too\n    3D models    Part\n" in shown
    assert "The board can be made without 3D models.\n" in shown
    assert f"kt seal        {ADVICE}\n" in shown
    assert f"{LOST}\n    kt seal links them once" in _run(lost, "seal", "--dry-run", code=0)
    shown = _run(lost, "seal", code=1)
    assert "board only lacks a 3D model\n" in shown
    assert f"The board can be made without 3D models.\n  kt seal {ADVICE}.\n" in shown.replace(
        "links them", "links 3D models"
    )
    sheet = lost.root.read_text()
    lost.sheet("Gone:A")
    assert "board isn't complete\n" in _run(lost, "verify", code=1)
    lost.root.write_text(sheet)

    _add(lost)
    shown = _run(lost, "verify", code=1)
    assert (
        "in the project or KiCad, but with a path that leads nowhere\n    3D models    Part\n"
        in shown
    )
    assert "kt seal        links what is there\n" in shown
    data = json.loads(_run(lost, "seal", "--dry-run", "--json", code=0))
    [found] = data["found_models"]
    assert found == {"path": LOST, "file": "3D Models/Part.step", "copied_from": None}
    shown = _run(lost, "seal", code=0)
    assert "board is complete\n" in shown
    assert "because their paths lead nowhere\n    3D Models/   Part\n" in shown


def test_the_preview_says_that_a_model_will_still_be_missing(lost):
    """Somebody who only reads the last line would expect a complete project."""
    lost.library(lost.machine / "Mine.kicad_sym", "A")
    lost.table(("Mine", lost.machine / "Mine.kicad_sym", ""), where="machine")
    lost.sheet("Mine:A")
    preview = _run(lost, "seal", "--dry-run", code=0)
    assert "writes it, but 1 3D model will still be missing\n" in preview


@pytest.mark.parametrize("ending", ["step", "wrl"])
@pytest.mark.parametrize(
    "folder",
    [
        ":KICAD7_3DMODEL_DIR:",
        ":KICAD6_3DMODEL_DIR:",
        ":KISYS3DMOD:",
        "/opt/kicad-7/share/kicad/3dmodels/",
        "/Applications/KiCad-7/KiCad.app/Contents/SharedSupport/3dmodels/",
        "/opt/kicad-5/share/kicad/modules/packages3d/",
        "D:/KiCad/7.0/share/kicad/3dmodels/",
        "D:\\\\KiCad\\\\5.1\\\\share\\\\kicad\\\\modules\\\\packages3d\\\\",
    ],
)
def test_a_dead_path_to_kicads_own_model_leads_to_kicad_again(workspace, folder, ending):
    _use(workspace, f"{folder}{KICADS}.{ending}")
    assert _codes(workspace) == {"misplaced-model"}
    result = plan_seal(workspace.root)
    path = f"${{KICAD10_3DMODEL_DIR}}/{KICADS}.step"
    assert list(result.found_models.values()) == [path]
    assert result.missing_models == () and result.model_files == 0
    result.plan.apply()
    assert path in (workspace.project / "library/Parts.pretty/Pad.kicad_mod").read_text()
    assert path in workspace.board.read_text()
    assert _codes(workspace) == set()
    assert plan_seal(workspace.root).plan.changes == []


def test_a_folder_of_the_project_that_looks_like_kicads_comes_first(workspace):
    _use(workspace, f"/home/somebody/board/3dmodels/{KICADS}.step")
    _add(workspace, f"3dmodels/{KICADS}.step")
    shown = _run(workspace, "verify", "--json", code=1)
    assert f"the project has 3dmodels/{KICADS}.step" in shown and "comes with KiCad" not in shown
    result = plan_seal(workspace.root)
    assert list(result.found_models.values()) == [f"${{KIPRJMOD}}/3dmodels/{KICADS}.step"]
    _use(workspace, f":KICAD7_3DMODEL_DIR:{KICADS}.step")
    result = plan_seal(workspace.root)
    assert list(result.found_models.values()) == [f"${{KICAD10_3DMODEL_DIR}}/{KICADS}.step"]


def test_kicads_own_model_is_shown_beside_those_of_the_project(workspace, monkeypatch):
    monkeypatch.chdir(workspace.project)
    _use(workspace, f":KICAD7_3DMODEL_DIR:{KICADS}.step")
    shown = _run(workspace, "verify", code=1)
    assert (
        "or KiCad, but with a path that leads nowhere\n    3D models    R_0603_1608Metric\n"
        in shown
    )
    assert "kt seal        links what is there\n" in shown
    data = json.loads(_run(workspace, "seal", "--dry-run", "--json", code=0))
    assert [item["file"] for item in data["found_models"]] == [
        f"${{KICAD10_3DMODEL_DIR}}/{KICADS}.step"
    ]
    shown = _run(workspace, "seal", code=0)
    assert "because their paths lead nowhere\n    KiCad        R_0603_1608Metric\n" in shown


@pytest.mark.parametrize(
    "path",
    [
        ":KICAD7_3DMODEL_DIR:Resistor_SMD.3dshapes/Nobody_has_this.step",
        ":KICAD7_3DMODEL_DIR:Mine.3dshapes/R_0603_1608Metric.step",
        "/home/somebody/Resistor_SMD.3dshapes/R_0603_1608Metric.step",
        "/opt/kicad-7/share/kicad/3dmodels/Mine/R_0603_1608Metric.step",
    ],
)
def test_a_path_that_is_not_clearly_kicads_own_stays(workspace, path):
    _use(workspace, path)
    assert _codes(workspace) == {"missing-model"}
    result = plan_seal(workspace.root)
    assert result.found_models == {} and result.missing_models == (path,)


def test_the_form_of_kicad_7_works_for_the_folder_of_this_version(workspace):
    path = f":KICAD10_3DMODEL_DIR:{KICADS}.step"
    _use(workspace, path)
    assert _codes(workspace) == set()
    assert plan_seal(workspace.root).found_models == {}
    plan_seal(workspace.root).plan.apply()
    assert path in (workspace.project / "library/Parts.pretty/Pad.kicad_mod").read_text()


def _set(workspace, **variables):
    saved = {"environment": {"vars": {name: str(value) for name, value in variables.items()}}}
    (workspace.settings / "kicad_common.json").write_text(json.dumps(saved))


@pytest.mark.parametrize("name", ["KICAD7_3DMODEL_DIR", "KICAD8_3DMODEL_DIR", "KISYS3DMOD"])
def test_a_folder_that_only_these_settings_have_says_nothing_about_others(
    workspace, monkeypatch, name
):
    model = workspace.machine / f"{KICADS}.step"
    model.parent.mkdir()
    model.write_text("solid")
    for version in ("8.0", "10.0"):
        workspace.root.write_text(
            f'(kicad_sch (version 20250114) (generator_version "{version}") (lib_symbols))'
        )
        for settings, variables in (("none", {}), ("", {}), ("", {name: workspace.machine})):
            _set(workspace, **variables)
            monkeypatch.setenv("KICAD_CONFIG_HOME", str(workspace.settings.parent / settings))
            _use(workspace, f":{name}:{KICADS}.step")
            assert not verify_project(workspace.root).ok
            result = plan_seal(workspace.root)
            path = f"${{KICAD10_3DMODEL_DIR}}/{KICADS}.step"
            assert list(result.found_models.values()) == [path] and result.model_files == 0


def test_somebodys_own_model_in_a_folder_of_an_older_kicad_is_copied(workspace):
    _set(workspace, KICAD7_3DMODEL_DIR=workspace.machine)
    model = workspace.machine / "Mine.3dshapes/Part.step"
    model.parent.mkdir()
    model.write_text("solid")
    _use(workspace, ":KICAD7_3DMODEL_DIR:Mine.3dshapes/Part.step")
    result = plan_seal(workspace.root)
    assert result.missing_models == () and result.changed_model_files == 1


def test_a_dead_path_behind_a_variable_of_the_project_is_corrected_too(workspace):
    project = {"text_variables": {"MODELS": "/opt/kicad/3dmodels"}}
    (workspace.project / "board.kicad_pro").write_text(json.dumps(project))
    path = f"${{MODELS}}/{KICADS}.step"
    _use(workspace, path)
    assert _codes(workspace) == {"misplaced-model"}
    result = plan_seal(workspace.root)
    assert result.found_models == {path: f"${{KICAD10_3DMODEL_DIR}}/{KICADS}.step"}
    result.plan.apply()
    assert _codes(workspace) == set()


def test_a_named_folder_in_kicads_settings_is_followed(workspace):
    """KiCad 7 wrote such a path, and version 10 finds it through its list of variables."""
    _use(workspace, ":MINE:Part.step")
    assert _codes(workspace) == {"missing-model"}
    _set(workspace, MINE=workspace.machine)
    (workspace.machine / "Part.step").write_text("solid")
    assert _codes(workspace) == {"nonportable-model"}
    result = plan_seal(workspace.root)
    assert result.found_models == {} and result.changed_model_files == 1
    result.plan.apply()
    assert _codes(workspace) == set()

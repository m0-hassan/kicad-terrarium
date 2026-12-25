"""3D models whose path leads nowhere. Often the project has the file, under the same name."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal

LOST = "C:/Users/somebody/3dmodels/Part.step"
FOUND = '(model "${KIPRJMOD}/3D Models/Part.step")'
LFS = "version https://git-lfs.github.com/spec/v1\noid sha256:1\nsize 1\n"
ADVICE = "links 3D models once their files are in the project's folder"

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
    workspace.board.write_text(f'(kicad_pcb (footprint "Parts:Pad" (model "{path}")))')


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
        "${KIPRJMOD}/earlier/Part.step",
        "${KICAD10_3DMODEL_DIR}/Mine.3dshapes/Part.step",
        "Part.step",
    ],
)
def test_seal_links_a_lost_model_to_the_file_with_its_name(workspace, path):
    _use(workspace, path)
    file = _add(workspace)
    assert _codes(workspace) == {"misplaced-model"}
    result = plan_seal(workspace.root)
    assert result.missing_models == ()
    assert list(result.found_models.values()) == [file]
    result.plan.apply()
    assert FOUND in (workspace.project / "library/Parts.pretty/Pad.kicad_mod").read_text()
    assert FOUND in workspace.board.read_text()
    assert _codes(workspace) == set()
    assert plan_seal(workspace.root).plan.changes == []


def test_a_footprint_that_is_copied_gets_the_right_path_too(workspace):
    parts = workspace.machine / "Parts.pretty"
    workspace.footprint(parts, "Pad", f'(model "{LOST}")')
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.board.write_text(f'(kicad_pcb (footprint "Parts:Pad" (model "{LOST}")))')
    _add(workspace)
    plan_seal(workspace.root).plan.apply()
    copy = workspace.project / "library/terrarium/footprints/Parts.pretty/Pad.kicad_mod"
    assert FOUND in copy.read_text() and FOUND in workspace.board.read_text()
    assert LOST in (parts / "Pad.kicad_mod").read_text()
    assert _codes(workspace) == set()


def test_several_files_with_the_name_count_only_if_they_are_the_same(lost):
    far, near = (_add(lost, place) for place in ("old/models/Part.step", "models/part.STEP"))
    assert plan_seal(lost.root).found_models == {LOST: near}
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
        ("models/Part.step", LFS),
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


def test_a_link_to_a_file_does_not_count(lost, tmp_path):
    (tmp_path / "Part.step").write_text("solid")
    (lost.project / "Part.step").symlink_to(tmp_path / "Part.step")
    assert plan_seal(lost.root).missing_models == (LOST,)


def test_kt_does_not_look_for_a_model_through_the_home_folder(lost, monkeypatch):
    _add(lost)
    monkeypatch.setattr(Path, "home", lambda: lost.project)
    assert plan_seal(lost.root).missing_models == (LOST,)


def test_the_copy_of_an_earlier_seal_counts(lost):
    copy = _add(lost, "library/terrarium/models/Parts/Part-0123456789ab.step")
    assert plan_seal(lost.root).found_models == {LOST: copy}


def test_a_model_that_is_on_this_computer_is_copied_as_before(workspace):
    here = workspace.machine / "Part.step"
    here.write_text("the one that the path means")
    _use(workspace, here.as_posix())
    _add(workspace)
    assert _codes(workspace) == {"nonportable-model"}
    result = plan_seal(workspace.root)
    assert result.found_models == {} and result.changed_model_files == 1


def test_every_command_says_what_helps(lost):
    for command in ("verify", "audit"):
        shown = _run(lost, command, code=1)
        assert "missing on this computer too\n    3D models    Part\n" in shown
        assert f"kt seal        {ADVICE}\n" in shown
    assert f"{LOST}\n    kt seal links them once" in _run(lost, "seal", "--dry-run", code=0)
    assert f"kt seal can't fix this.\n  It {ADVICE}.\n" in _run(lost, "seal", code=1)

    _add(lost)
    shown = _run(lost, "verify", code=1)
    assert "in the project, but with a path that leads nowhere\n    3D models    Part\n" in shown
    assert "kt seal        links what is there\n" in shown
    data = json.loads(_run(lost, "seal", "--dry-run", "--json", code=0))
    assert data["found_models"] == [{"path": LOST, "file": "3D Models/Part.step"}]
    shown = _run(lost, "seal", code=0)
    assert "board is complete\n" in shown
    assert "because their paths lead nowhere\n    3D Models/   Part\n" in shown

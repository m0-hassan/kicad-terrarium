"""A footprint or a 3D model that is nowhere else, but still among the user's downloads."""

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core import downloads
from kicad_terrarium.core.downloads import Downloads, downloads_folder
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal

PAD = '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))'
MODEL = '(model "C:/Users/somebody/LDO.step")'
LFS = "version https://git-lfs.github.com/spec/v1\noid sha256:1\nsize 1\n"
KICADS = "Resistor_SMD.3dshapes/R_0603_1608Metric"

runner = CliRunner()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder of its own with an empty folder for downloads."""
    folder = tmp_path / "somebody"
    (folder / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: folder)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return folder


@pytest.fixture
def lost(workspace, home):
    """A part whose footprint is in no library here, and on no board."""
    workspace.table(("Vendor", workspace.library(workspace.machine / "V.kicad_sym", "LDO"), ""))
    workspace.sheet("Vendor:LDO", footprint="Vendor:LDO")
    return workspace


def _add(place, content="solid"):
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(content)
    return place


def _seal(workspace):
    result = plan_seal(workspace.root)
    result.plan.apply()
    return result


def _run(workspace, *options):
    result = runner.invoke(app, ["seal", str(workspace.root), *options])
    assert result.exit_code == 0, result.output
    return result.stdout


def test_a_footprint_and_its_model_come_from_two_folders_of_a_download(lost, home):
    file = lost.footprint(home / "Downloads/ul_LDO/KiCADv6/footprints.pretty", "LDO", PAD + MODEL)
    model = _add(home / "Downloads/ul_LDO/3D/LDO.step")
    result = _seal(lost)
    assert result.found_footprints == {"Vendor:LDO": file}
    assert result.downloaded_models == {"C:/Users/somebody/LDO.step": model}
    assert not result.missing_models and not result.left_footprints
    copies = lost.project / "library/terrarium"
    [copy] = copies.glob("models/Terrarium__Vendor/LDO-*.step")
    path = f"${{KIPRJMOD}}/{copy.relative_to(lost.project).as_posix()}"
    assert list(result.found_models.values()) == [path]
    assert path in (copies / "footprints/Vendor.pretty/LDO.kicad_mod").read_text()
    assert verify_project(lost.root).ok
    file.unlink()
    model.unlink()
    assert verify_project(lost.root).ok and not plan_seal(lost.root).plan.changes


def test_seal_says_what_it_has_from_there(lost, home):
    lost.footprint(home / "Downloads/LDO", "LDO", PAD + MODEL)
    model = _add(home / "Downloads/LDO.step")
    before = lost.snapshot()
    [found] = json.loads(_run(lost, "--dry-run", "--json"))["found_footprints"]
    assert found == {
        "footprint": "Vendor:LDO",
        "file": str(home / "Downloads/LDO/LDO.kicad_mod"),
    }
    [found] = json.loads(_run(lost, "--dry-run", "--json"))["found_models"]
    assert found["copied_from"] == str(model)
    assert found["file"].startswith("library/terrarium/models/Terrarium__Vendor/LDO-")
    told = "found only in Downloads\n    LDO.kicad_mod   ~/Downloads/LDO\n"
    told += "    LDO.step        ~/Downloads\n"
    assert told in _run(lost, "--dry-run")
    assert lost.snapshot() == before
    shown = _run(lost)
    assert told in shown and "because their paths lead nowhere" not in shown


@pytest.mark.parametrize("written", ["LDO", ":LDO"])
def test_a_footprint_that_names_no_library_is_found_there_too(lost, home, written):
    lost.sheet("Vendor:LDO", footprint=written)
    lost.footprint(home / "Downloads", "LDO", PAD)
    assert _seal(lost).named_footprints == {written: "Terrarium__Project:LDO"}
    assert verify_project(lost.root).ok


def test_downloads_are_only_read_if_something_is_lost(lost, monkeypatch):
    def refuse(folder):
        raise AssertionError("macOS would ask for the user's permission now")

    monkeypatch.setattr(downloads, "_entries_below", refuse)
    with pytest.raises(AssertionError, match="permission"):
        plan_seal(lost.root)
    here = lost.footprint(lost.machine / "Vendor.pretty", "LDO", f'{PAD}(model "LDO.step")')
    _add(here.with_suffix(".step"))
    lost.table(("Vendor", here.parent, ""), kind="fp")
    _seal(lost)
    assert verify_project(lost.root).ok and not plan_seal(lost.root).plan.changes


def test_every_other_place_comes_first(lost, home):
    lost.footprint(home / "Downloads", "LDO", PAD.replace("rect", "oval"))
    near = lost.footprint(lost.project / "parts", "LDO", PAD)
    assert plan_seal(lost.root).found_footprints == {"Vendor:LDO": near}
    placed = PAD.replace("rect", "circle")
    lost.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Vendor:LDO" (layer "F.Cu")'
        f' (property "Reference" "U1") {placed}))'
    )
    assert not _seal(lost).found_footprints
    [copy] = lost.project.glob("library/terrarium/footprints/*/LDO.kicad_mod")
    assert "circle" in copy.read_text()


def test_of_several_different_files_none_is_taken(lost, home):
    lost.footprint(home / "Downloads/one", "LDO", PAD)
    second = lost.footprint(home / "Downloads/two", "LDO", PAD)
    assert plan_seal(lost.root).found_footprints
    second.write_text(second.read_text().replace("rect", "oval"))
    [left] = plan_seal(lost.root).left_footprints.values()
    assert "Downloads has several different ones; copy the right one into" in left.reason


@pytest.mark.parametrize("written", ["Vendor:LDO", "LDO"])
def test_a_third_one_from_there_doesnt_settle_which_of_two_in_the_project_is_meant(
    lost, home, written
):
    lost.sheet("Vendor:LDO", footprint=written)
    lost.footprint(lost.project / "a", "LDO", PAD)
    lost.footprint(lost.project / "b", "LDO", PAD.replace("rect", "oval"))
    lost.footprint(home / "Downloads", "LDO", PAD.replace("rect", "circle"))
    result = plan_seal(lost.root)
    assert list(result.left_footprints) == [written] and not result.found_footprints
    if written != "LDO":
        [left] = result.left_footprints.values()
        assert "the project's folder has several different ones; keep only" in left.reason


def test_a_third_model_from_there_doesnt_settle_it_either(lost, home):
    lost.sheet()
    lost.board.write_text(f'(kicad_pcb (version 20241229) (footprint "R_1" {MODEL}))')
    for number, folder in enumerate((lost.project / "a", lost.project / "b", home / "Downloads")):
        _add(folder / "LDO.step", f"solid {number}")
    result = plan_seal(lost.root)
    assert result.missing_models == ("C:/Users/somebody/LDO.step",) and not result.found_models


OLD = "(kicad_pcb (version 20171130) (module Vendor:LDO (layer F.Cu) (fp_text reference U1)))"
MEASURED = f"""(kicad_pcb (version 20241229) (footprint "Vendor:LDO" (layer "F.Cu")
    (property "Reference" "U1") {PAD} (dimension (type aligned))))"""


@pytest.mark.parametrize("board", [OLD, MEASURED])
def test_a_download_is_not_taken_for_the_footprint_on_the_board(lost, home, board):
    """kt can't take that one, but it is the right one, and the download can be another."""
    lost.board.write_text(board)
    lost.footprint(home / "Downloads", "LDO", PAD.replace("rect", "oval"))
    result = plan_seal(lost.root)
    [left] = result.left_footprints.values()
    assert left.reason.endswith("seal again") and not result.found_footprints


@pytest.mark.parametrize("place", ["Downloads", "project"])
def test_a_footprint_for_a_newer_kicad_stays_out_of_the_library(lost, home, place):
    """KiCad 10 couldn't open the whole library any more, so the others would be lost with it."""
    lost.sheet("Vendor:LDO", footprint="Vendor:LDO", path=lost.project / "one.kicad_sch")
    other = '(footprint "Vendor:OK" (property "Reference" "U9") ' + PAD + ")"
    lost.board.write_text(f"(kicad_pcb (version 20241229) {other})")
    folder = home / "Downloads" if place == "Downloads" else lost.project / "parts"
    file = lost.footprint(folder, "LDO", f"(version 20261031) {PAD}")
    result = _seal(lost)
    [left] = result.left_footprints.values()
    assert f"{file} needs KiCad 11, and KiCad 10 couldn't open" in left.reason
    copies = lost.project.glob("library/terrarium/footprints/*/*.kicad_mod")
    assert [copy.name for copy in copies] == ["OK.kicad_mod"]


@pytest.mark.parametrize("content", ["<html>404</html>", "", '(footprint "LDO" (pad'])
def test_a_file_that_is_no_footprint_does_not_count(lost, home, content):
    _add(home / "Downloads/LDO.kicad_mod", content)
    (home / "Downloads/broken").mkdir()
    (home / "Downloads/broken/LDO.kicad_mod").write_bytes(b"\xff\xfe\x00")
    [left] = plan_seal(lost.root).left_footprints.values()
    assert left.reason.endswith("the board has no copy of it, and Downloads has none either")


def test_a_file_that_goes_away_in_between_stops_nothing(home):
    file = _add(home / "Downloads/LDO.kicad_mod", f'(footprint "LDO" {PAD})')
    here = Downloads()
    assert here.footprint("LDO") == file
    file.unlink()
    assert here.footprint("LDO") is None


@pytest.mark.parametrize("place", ["ldo.kicad_mod", ".hidden/LDO.kicad_mod", "LDO.kicad_mod.txt"])
def test_only_the_exact_name_counts_and_nothing_hidden(lost, home, place):
    _add(home / "Downloads/.hidden/LDO.step")
    _add(home / "Downloads" / place, f'(footprint "LDO" {PAD})')
    assert plan_seal(lost.root).left_footprints


def test_links_are_not_followed(lost, home, tmp_path):
    file = lost.footprint(tmp_path / "elsewhere", "LDO", PAD)
    (home / "Downloads/LDO.kicad_mod").symlink_to(file)
    (home / "Downloads/folder").symlink_to(file.parent, target_is_directory=True)
    assert plan_seal(lost.root).left_footprints


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder without access")
@pytest.mark.parametrize("options", [[], ["--dry-run"]])
def test_seal_says_that_it_may_not_look_there(lost, home, options):
    """macOS lets people decide about it, and then "nothing is there" would be wrong."""
    lost.footprint(home / "Downloads", "LDO", PAD)
    lost.board.write_text(f'(kicad_pcb (version 20241229) (footprint "R_1" {MODEL}))')
    (home / "Downloads").chmod(0)
    try:
        result = plan_seal(lost.root)
        shown = runner.invoke(app, ["seal", str(lost.root), *options]).stdout
    finally:
        (home / "Downloads").chmod(0o700)
    [left] = result.left_footprints.values()
    assert left.reason.endswith("no copy of it, and kt isn't allowed to read Downloads")
    assert result.closed_downloads
    assert "Downloads. kt isn't allowed to read Downloads at the moment." in " ".join(shown.split())
    again = plan_seal(lost.root)
    assert again.missing_models and not again.closed_downloads and not again.left_footprints


@pytest.mark.parametrize(
    ("path", "in_project"),
    [("models/LDO.step", LFS), (f"/usr/share/kicad/3dmodels/{KICADS}.wrl", None)],
)
def test_a_model_that_git_lfs_or_kicad_brings_is_not_taken_from_there(lost, home, path, in_project):
    lost.footprint(home / "Downloads", "LDO", f'{PAD}(model "{path}")')
    _add(home / "Downloads" / Path(path).name, "another one")
    if in_project:
        _add(lost.project / path, in_project)
    result = plan_seal(lost.root)
    assert result.found_footprints and not result.downloaded_models
    assert result.changed_model_files == 0


def test_a_model_on_the_board_alone_is_found_as_well(lost, home):
    lost.sheet()
    lost.board.write_text(f'(kicad_pcb (version 20241229) (footprint "R_1" {MODEL}))')
    _add(home / "Downloads/LDO.STEP")
    result = _seal(lost)
    assert list(result.downloaded_models) == ["C:/Users/somebody/LDO.step"]
    assert "somebody" not in lost.board.read_text()


def test_linux_has_a_name_for_the_folder_in_the_users_language(home, monkeypatch, tmp_path):
    assert downloads_folder() == home / "Downloads"
    settings = home / ".config/user-dirs.dirs"
    _add(settings, '# made by a tool\nXDG_DOWNLOAD_DIR="$HOME/Téléchargements"\n')
    settings.write_text(settings.read_text(), encoding="utf-8")
    assert downloads_folder() == home / "Téléchargements"
    settings.write_text(f'XDG_DOWNLOAD_DIR="{(tmp_path / "data").as_posix()}"\n')
    assert downloads_folder() == tmp_path / "data"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "other"))
    assert downloads_folder() == home / "Downloads"


def test_a_home_folder_that_is_its_own_folder_for_downloads_is_not_searched(home):
    _add(home / "LDO.step")
    assert Downloads().model("LDO.step") is None
    _add(home / ".config/user-dirs.dirs", 'XDG_DOWNLOAD_DIR="$HOME/"\n')
    assert Downloads().folder == home and Downloads().model("LDO.step") is None

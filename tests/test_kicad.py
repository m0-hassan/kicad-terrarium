"""Which KiCad kt uses, compared with what KiCad 10 and 11 do themselves."""

import json
import plistlib
import sys
from pathlib import Path

import pytest

from kicad_terrarium.core import kicad
from kicad_terrarium.core.kicad import KicadVersion, SetupError, find_setup, unresolved_variables


def _settings(workspace, version, *, table=True, variables=None):
    folder = workspace.settings.parent / version
    folder.mkdir(exist_ok=True)
    if table:
        (folder / "sym-lib-table").write_text("(sym_lib_table)")
    if variables is not None or not table:
        text = json.dumps({"environment": {"vars": variables or {}}})
        (folder / "kicad_common.json").write_text(text)
    return folder


def _saved_by(workspace, version):
    workspace.root.write_text(f'(kicad_sch (version 20250114) (generator_version "{version}"))')


@pytest.mark.parametrize(
    ("written", "version"),
    [
        ("10.0", (10, 0)),
        ("10.0.3", (10, 0)),
        ("11.0.0-rc1", (11, 0)),
        ("10.99", (10, 99)),
        ("11", (11, 0)),
        ("colors", None),
        ("", None),
    ],
)
def test_versions_are_read_from_folder_and_program_names(written, version):
    assert KicadVersion.parse(written) == version


def test_the_kicad_that_saved_the_project_is_used(workspace):
    for version in ("10.0", "11.0", "9.0"):
        _settings(workspace, version)
    _saved_by(workspace, "10.0")
    assert find_setup(workspace.root).settings.name == "10.0"
    _saved_by(workspace, "11.0")
    setup = find_setup(workspace.root)
    assert setup.settings.name == "11.0"
    assert Path(setup.lookup("KICAD11_SYMBOL_DIR")).name == "symbols"


@pytest.mark.parametrize(
    ("folders", "chosen"),
    [
        (("9.0", "10.0", "11.0"), "11.0"),
        (("10.0", "10.99"), "10.0"),
        (("10.99",), "10.99"),
        (("8.0", "9.0"), "9.0"),
        (("10.0", "colors", "11.0.1"), "10.0"),
    ],
)
def test_otherwise_the_newest_release_is_used(workspace, folders, chosen):
    workspace.settings.rmdir()
    for name in folders:
        _settings(workspace, name)
    _saved_by(workspace, "9.0")
    setup = find_setup(workspace.root)
    assert setup.settings.name == chosen
    assert bool(setup.notes) is (chosen == "9.0")


def test_settings_that_kicad_never_finished_making_come_last(workspace):
    _settings(workspace, "10.0")
    _settings(workspace, "11.0", table=False)
    _saved_by(workspace, "11.0")
    assert find_setup(workspace.root).settings.name == "10.0"


def test_a_version_can_be_asked_for(workspace, monkeypatch):
    _settings(workspace, "10.0")
    _settings(workspace, "11.0")
    monkeypatch.setenv("KICAD_TERRARIUM_KICAD", "10")
    assert find_setup(workspace.root).settings.name == "10.0"
    monkeypatch.setenv("KICAD_TERRARIUM_KICAD", "12.0")
    with pytest.raises(SetupError, match="no settings for it .found: 11.0, 10.0"):
        find_setup(workspace.root)
    monkeypatch.setenv("KICAD_TERRARIUM_KICAD", "newest")
    with pytest.raises(SetupError, match="should be a version"):
        find_setup(workspace.root)


def test_no_settings_at_all_is_said_plainly(workspace, monkeypatch, tmp_path):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "nowhere"))
    setup = find_setup(workspace.root)
    assert setup.settings is None and setup.global_table("sym-lib-table") is None
    assert "start KiCad once" in setup.notes[0]


def test_the_environment_beats_saved_settings_which_beat_defaults(workspace, monkeypatch):
    saved = {"KICAD10_FOOTPRINT_DIR": "/saved", "MINE": " /saved/mine ", "BOTH": "/saved"}
    _settings(workspace, "10.0", variables=saved)
    monkeypatch.setenv("BOTH", "/environment")
    monkeypatch.setenv("KICAD10_3DMODEL_DIR", "/environment/models")
    setup = find_setup(workspace.root)
    assert setup.lookup("BOTH") == "/environment"
    assert setup.lookup("MINE") == "/saved/mine"
    assert setup.lookup("KICAD10_FOOTPRINT_DIR") == "/saved"
    assert setup.lookup("KICAD10_3DMODEL_DIR") == "/environment/models"
    assert setup.lookup("KICAD10_SYMBOL_DIR") == str(setup.share / "symbols")
    assert setup.lookup("NOBODY_SET_THIS") is None


@pytest.mark.parametrize(
    ("name", "folder"),
    [
        ("KICAD6_SYMBOL_DIR", "symbols"),
        ("KICAD9_FOOTPRINT_DIR", "footprints"),
        ("KISYS3DMOD", "3dmodels"),
        ("KICAD8_3DMODEL_DIR", "3dmodels"),
    ],
)
def test_older_variable_names_mean_the_current_folders(workspace, name, folder):
    setup = find_setup(workspace.root)
    assert setup.lookup(name) == str(setup.share / folder)


def test_content_manager_libraries_are_in_the_documents_folder(workspace, monkeypatch, tmp_path):
    _settings(workspace, "10.0")
    monkeypatch.setenv("KICAD_DOCUMENTS_HOME", str(tmp_path / "docs"))
    setup = find_setup(workspace.root)
    package = Path(setup.lookup("KICAD10_3RD_PARTY"))
    assert package.relative_to(tmp_path / "docs").parts[1:] == ("10.0", "3rdparty")
    assert setup.lookup("KICAD9_3RD_PARTY") == str(package)


def test_paths_are_expanded_like_in_kicad(workspace, monkeypatch):
    monkeypatch.setenv("ROOT", "$(INNER)/libs")
    monkeypatch.setenv("INNER", "/users/me")
    monkeypatch.setenv("LOOP", "x${LOOP}")
    (workspace.project / "board.kicad_pro").write_text('{"text_variables": {"FAMILY": "rf"}}')
    setup = find_setup(workspace.root)
    drive = Path(workspace.project.anchor)
    assert (
        setup.expand("${ROOT}/${FAMILY}/$PROJECTNAME.kicad_sym")
        == drive / "users/me/libs/rf/board.kicad_sym"
    )
    assert setup.expand("${KIPRJMOD}/a.kicad_sym") == workspace.project / "a.kicad_sym"
    assert setup.expand("a.kicad_sym", Path("/base")) == Path("/base/a.kicad_sym")
    assert unresolved_variables(setup.expand("${NOPE}/$(NADA)/$x")) == ["NOPE", "NADA"]
    assert unresolved_variables(setup.expand("${LOOP}")) == ["LOOP"]


@pytest.mark.parametrize(
    ("content", "family"),
    [
        ('\ufeff{"text_variables": {"FAMILY": "rf"}}', "rf"),
        ("[]", None),
        ("{", None),
        ('{"text_variables": ["FAMILY"]}', None),
    ],
)
def test_text_variables_are_read_from_any_project_file(workspace, content, family):
    (workspace.project / "board.kicad_pro").write_text(content, encoding="utf-8")
    setup = find_setup(workspace.root)
    assert setup.lookup("FAMILY") == family
    assert setup.lookup("PROJECTNAME") == "board"


@pytest.mark.skipif(sys.platform != "darwin", reason="app bundles only exist on a Mac")
def test_a_mac_app_is_matched_to_the_settings_by_its_version(workspace, monkeypatch, tmp_path):
    monkeypatch.delenv("KICAD_TERRARIUM_SHARE")
    monkeypatch.setenv("HOME", str(tmp_path))
    for folder, version in (("KiCad/KiCad.app", "11.0.0"), ("KiCad 10.app", "10.0.3")):
        contents = tmp_path / "Applications" / folder / "Contents"
        (contents / "SharedSupport").mkdir(parents=True)
        with (contents / "Info.plist").open("wb") as handle:
            plistlib.dump({"CFBundleShortVersionString": version}, handle)
    found = [item for item in kicad._installations() if item.share.is_relative_to(tmp_path)]
    monkeypatch.setattr(kicad, "_installations", lambda: found)
    _settings(workspace, "10.0")
    setup = find_setup(workspace.root)
    assert "KiCad 10.app" in str(setup.share) and setup.notes == ()
    monkeypatch.setattr(kicad, "_installations", lambda: found[:1])
    assert "installed libraries are from KiCad 11.0" in find_setup(workspace.root).notes[0]
    monkeypatch.setattr(kicad, "_installations", list)
    assert "KICAD_TERRARIUM_SHARE" in find_setup(workspace.root).notes[0]


def test_a_linux_library_folder_names_its_own_version(tmp_path):
    for name, major in (("a", 9), ("b", 10)):
        (tmp_path / name / "template").mkdir(parents=True)
        (tmp_path / name / "template/sym-lib-table").write_text(
            f'(sym_lib_table (lib (name "D")(uri "${{KICAD{major}_SYMBOL_DIR}}/D.kicad_sym")))'
        )
    (tmp_path / "c").mkdir()
    folders = [tmp_path / name for name in ("a", "b", "c", "gone")]
    found = list(kicad._folder_installations(folders))
    assert [item.version and item.version.major for item in found] == [9, 10, None]


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has a list of these folders")
def test_the_documents_can_be_anywhere_on_windows(tmp_path, monkeypatch):
    monkeypatch.delenv("KICAD_DOCUMENTS_HOME")
    assert kicad.documents_folder() == Path.home() / "Documents"
    monkeypatch.setenv("OneDrive", str(tmp_path))
    monkeypatch.setattr("winreg.QueryValueEx", lambda *_: (r"%OneDrive%\Documents", 2))
    assert kicad._homes()[0].data == tmp_path / "Documents/KiCad"


@pytest.mark.skipif(sys.platform == "win32", reason="only Linux has these")
@pytest.mark.parametrize("where", [".var/app/org.kicad.KiCad/config", "snap/kicad/current/.config"])
def test_flatpak_and_snap_settings_are_found(workspace, monkeypatch, tmp_path, where):
    monkeypatch.setattr(kicad.sys, "platform", "linux")
    monkeypatch.delenv("KICAD_CONFIG_HOME")
    monkeypatch.delenv("KICAD_DOCUMENTS_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / where / "kicad/10.0"
    folder.mkdir(parents=True)
    (folder / "sym-lib-table").write_text("(sym_lib_table)")
    setup = find_setup(workspace.root)
    assert setup.settings == folder
    assert Path(setup.lookup("KICAD10_3RD_PARTY")).is_relative_to(tmp_path / where.split("/")[0])

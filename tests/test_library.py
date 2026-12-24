import pytest

from kicad_terrarium.core.library import (
    choose_source,
    discover_libraries,
    find_symbol_sources,
)

LIB = '(kicad_symbol_lib (version 20251024) (symbol "{name}"))'


def test_directory_vault_supports_nested_packed_sublibraries(tmp_path):
    vault = tmp_path / "vault"
    nested = vault / "sensors"
    nested.mkdir(parents=True)
    (nested / "environmental.kicad_sym").write_text(LIB.format(name="SHT41"))
    (vault / "passives.kicad_sym").write_text(LIB.format(name="R_Custom"))
    libraries = discover_libraries(vault)
    assert [(item.group, item.nickname) for item in libraries] == [
        ((), "passives"),
        (("sensors",), "environmental"),
    ]


def test_unpacked_symdir_is_one_logical_library(tmp_path):
    directory = tmp_path / "Device.kicad_symdir"
    directory.mkdir()
    (directory / "R.kicad_sym").write_text(LIB.format(name="R"))
    (directory / "C.kicad_sym").write_text(LIB.format(name="C"))
    libraries = discover_libraries(directory)
    assert len(libraries) == 1
    assert libraries[0].nickname == "Device"
    assert {match.symbol for match in find_symbol_sources(directory, "R")} == {"R"}


def test_duplicate_names_across_sublibraries_remain_ambiguous(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "a.kicad_sym").write_text(LIB.format(name="Shared"))
    (vault / "b.kicad_sym").write_text(LIB.format(name="Shared"))
    assert len(find_symbol_sources(vault, "Shared")) == 2
    assert len(find_symbol_sources(vault, "Shared", library="b")) == 1


def test_nested_selector_disambiguates_repeated_library_nicknames(tmp_path):
    vault = tmp_path / "vault"
    for group in ("a", "b"):
        directory = vault / group
        directory.mkdir(parents=True)
        (directory / "parts.kicad_sym").write_text(LIB.format(name="Shared"))

    assert len(find_symbol_sources(vault, "Shared", library="parts")) == 2
    selected = find_symbol_sources(vault, "Shared", library="b/parts")
    assert len(selected) == 1
    assert selected[0].library.selector == "b/parts"


def test_a_project_offers_registered_libraries_outside_its_library_folder(workspace):
    workspace.library(workspace.project / "library/Main.kicad_sym", "A")
    workspace.library(workspace.project / "symbols/Custom.kicad_sym", "B")
    workspace.library(workspace.project / "vendor/Raw.kicad_sym", "C")
    outside = workspace.library(workspace.machine / "Outside.kicad_sym", "D")
    workspace.table(
        ("Main", "${KIPRJMOD}/library/Main.kicad_sym", ""),
        ("Renamed", "${KIPRJMOD}/symbols/Custom.kicad_sym", ""),
        ("Outside", outside, ""),
    )
    for source in (workspace.project, workspace.root, workspace.root.with_suffix(".kicad_pro")):
        found = [library.selector for library in discover_libraries(source)]
        assert found == ["Main", "symbols/Custom"]


def test_a_part_that_the_design_borrows_is_found_where_kicad_finds_it(workspace):
    """The project has no library of its own. Its table and the user's lead to the parts."""
    sensors = workspace.library(workspace.machine / "sensors-v2.kicad_sym", "A", "B")
    shared = workspace.library(workspace.machine / "other/Shared.kicad_sym", "B", "C")
    workspace.table(("Sensors", sensors, ""))
    workspace.table(("Shared", shared, ""), where="machine")
    workspace.sheet("Sensors:A", "Sensors:B", "Shared:B", "Gone:D")

    for source in (workspace.project, workspace.root, workspace.root.with_suffix(".kicad_pro")):
        found = choose_source(source, "A").library
        assert (found.nickname, found.files) == ("Sensors", (sensors,))
        assert found.used_in == workspace.root
    with pytest.raises(ValueError, match=r"ambiguous \(Sensors, Shared\)"):
        choose_source(workspace.root, "B")
    assert choose_source(workspace.root, "B", "Shared").library.files == (shared,)
    for unused_or_lost in ("C", "D"):
        with pytest.raises(ValueError, match="was not found"):
            choose_source(workspace.root, unused_or_lost)

    workspace.library(workspace.project / "library/Own.kicad_sym", "B")
    assert choose_source(workspace.root, "B").library.nickname == "Own"
    (workspace.project / "second.kicad_pro").write_text("{}")
    (workspace.project / "second.kicad_sch").write_bytes(workspace.root.read_bytes())
    with pytest.raises(ValueError, match="was not found"):
        choose_source(workspace.project, "A")


def test_a_library_folder_in_another_spelling_is_offered_once(workspace):
    """A Mac finds it as ``library`` as well, and then no symbol in it would be unambiguous."""
    (workspace.project / "library").rmdir()
    workspace.library(workspace.project / "Library/Main.kicad_sym", "A")
    workspace.table(("Main", "${KIPRJMOD}/Library/Main.kicad_sym", ""))
    assert [library.selector for library in discover_libraries(workspace.root)] == ["Main"]


def test_a_project_without_a_library_folder_is_searched_but_not_its_backups(workspace):
    (workspace.project / "library").rmdir()
    for name in ("parts/P", "board-backups/old/P", ".history/P", "panel/P"):
        workspace.library(workspace.project / f"{name}.kicad_sym", "A")
    (workspace.project / "panel/panel.kicad_pro").write_text("{}")
    assert [library.selector for library in discover_libraries(workspace.root)] == ["parts/P"]


def test_a_broken_project_table_is_reported(workspace):
    workspace.library(workspace.project / "library/Main.kicad_sym", "A")
    (workspace.project / "sym-lib-table").write_text("(oops)")
    with pytest.raises(ValueError, match="KiCad ignores this table"):
        discover_libraries(workspace.root)
    problems = []
    assert [library.nickname for library in discover_libraries(workspace.root, problems)] == [
        "Main"
    ]
    assert len(problems) == 1


def test_an_exact_library_path_beats_the_same_name_in_a_subfolder(tmp_path, workspace):
    vault = tmp_path / "vault"
    workspace.library(vault / "Parts.kicad_sym", "A")
    workspace.library(vault / "nested/Parts.kicad_sym", "A")
    assert len(find_symbol_sources(vault, "A")) == 2
    [found] = find_symbol_sources(vault, "A", library="Parts")
    assert found.library.group == ()
    [found] = find_symbol_sources(vault, "A", library="nested/Parts")
    assert found.library.group == ("nested",)


def test_a_rescued_symbol_is_known_by_the_name_after_the_colon(workspace):
    path = workspace.library(workspace.machine / "Old.kicad_sym", '(symbol "old-rescue:IAM-Sim")')
    [found] = find_symbol_sources(path, "IAM-Sim")
    assert found.symbol == "IAM-Sim"

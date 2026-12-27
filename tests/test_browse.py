from pathlib import Path

import pytest

from kicad_terrarium.commands.browser import _build_browse_tree, _names
from kicad_terrarium.core.browse import Browser, Item, Screen, search_items
from kicad_terrarium.core.config import Config


def pluck() -> None:
    """Stands for whatever happens when a row is picked."""


def make_browser() -> Browser:
    tree = [
        Item("Vault", children=[Item("Conn_Coaxial_INVERT", action=pluck)]),
        Item("Projects", children=[Item("Board")]),
    ]
    return Browser(Screen("kicad-terrarium", tree))


def test_move_wraps_at_both_ends():
    b = make_browser()
    assert b.screen.cursor == 0
    b.move(-1)
    assert b.screen.cursor == 1
    b.move(1)
    assert b.screen.cursor == 0


def test_enter_submenu_pushes_screen_and_back_pops():
    b = make_browser()
    assert b.enter() is None
    assert b.screen.title == "Vault"
    assert [i.label for i in b.screen.items] == ["Conn_Coaxial_INVERT"]
    assert b.back() is True
    assert b.screen.title == "kicad-terrarium"


def test_enter_leaf_returns_its_action():
    b = make_browser()
    b.enter()
    assert b.enter() is pluck


def test_back_at_root_is_false():
    assert make_browser().back() is False


def test_enter_empty_screen_is_none():
    assert Browser(Screen("empty", [])).enter() is None


def test_search_flattens_matching_leaves_and_keeps_actions():
    root = make_browser().screen
    matches = search_items(root.items, "coax")
    assert len(matches) == 1
    assert matches[0].action is pluck


def test_the_right_key_opens_a_folder_and_never_does_anything_else():
    b = make_browser()
    assert b.open() is True
    assert b.trail == ["Vault"]
    assert b.open() is False
    assert Browser(Screen("empty", [])).open() is False


def test_typing_a_query_stays_on_one_screen():
    b = make_browser()
    b.enter()
    for query in ("c", "co", "coax"):
        b.search(query)
    assert [item.label for item in b.screen.items] == ["Conn_Coaxial_INVERT"]
    assert (b.screen.query, len(b.stack)) == ("coax", 3)
    b.search("nothing like it")
    assert b.selected is None
    b.back()
    assert b.trail == ["Vault"]


def test_a_search_puts_names_before_places_and_wants_every_word():
    tree = [
        Item(
            "Vault",
            children=[
                Item("amplifiers", children=[Item("INA333", action=pluck)]),
                Item("other", children=[Item("Amplifier", action=pluck)]),
            ],
        )
    ]
    found = [(item.label, item.note) for item in search_items(tree, "ampl")]
    assert found == [("Amplifier", "other"), ("INA333", "amplifiers")]
    assert [item.label for item in search_items(tree, "INA ampl")] == ["INA333"]
    assert search_items(tree, "  ") == []


def test_a_search_puts_the_closest_name_first():
    names = ["DIAC_Filled", "LED", "LED_45deg", "RGB_LED"]
    tree = [Item("Vault", children=[Item(name, action=pluck) for name in names])]
    found = [item.label for item in search_items(tree, "led")]
    assert found == ["LED", "LED_45deg", "DIAC_Filled", "RGB_LED"]


def test_every_row_of_a_search_names_its_exact_source(workspace, tmp_path):
    for name in ("library/a/Parts", "library/b/Parts", "other/Parts"):
        workspace.library(workspace.project / f"{name}.kicad_sym", "R")
    workspace.table(("Parts", "${KIPRJMOD}/other/Parts.kicad_sym", ""))
    config = Config(tmp_path / "vault", [workspace.project])
    tree = _build_browse_tree(config, tmp_path / "Target/target.kicad_sch", [])
    found = search_items(tree.items, "parts")
    assert sorted(item.note for item in found) == [
        "board/a/Parts",
        "board/b/Parts",
        "board/other/Parts",
    ]
    assert {item.label for item in found} == {"R"}
    into, back = found[0].children
    assert (into.label, into.note) == ("Pluck into Target", "Terrarium__a__Parts")
    assert (back.label, back.note) == ("Sprout into vault", "Parts")


def test_projects_of_the_same_name_are_told_apart_by_their_folder(workspace, tmp_path):
    for place in ("boards/one", "boards/two", "boards/sensor"):
        folder = tmp_path / place
        workspace.library(folder / "library/Parts.kicad_sym", "A", "B")
        name = "sensor" if place.endswith("sensor") else "main"
        (folder / f"{name}.kicad_pro").write_text("{}")
    config = Config(project_roots=[tmp_path / "boards"])
    tree = _build_browse_tree(config, workspace.root, [])
    [projects] = tree.items
    rows = {(item.label, item.note) for item in projects.children}
    assert rows == {("sensor", "2"), ("one/main", "2"), ("two/main", "2")}
    found = [item.note for item in search_items(tree.items, "main") if item.label == "A"]
    assert sorted(found) == ["one/main/Parts", "two/main/Parts"]


@pytest.mark.parametrize(
    "places, names",
    [
        (["a/x", "b/y"], ["x", "y"]),
        (["a/x", "b/x"], ["a/x", "b/x"]),
        (["old/a/x", "new/a/x", "x"], ["old/a/x", "new/a/x", "home/x"]),
        (["a/x", "b/a/x"], ["home/a/x", "b/a/x"]),
    ],
)
def test_a_project_has_the_shortest_name_that_no_other_one_has(places, names):
    projects = [Path(f"/home/{place}.kicad_pro") for place in places]
    assert list(_names(projects).values()) == names


def test_even_a_project_at_the_top_of_the_disk_has_a_name():
    projects = [Path("/a/x.kicad_pro"), Path("/b/a/x.kicad_pro")]
    assert list(_names(projects).values()) == ["a/x", "b/a/x"]


def test_the_project_being_worked_on_is_not_offered_as_a_source(workspace):
    workspace.library(workspace.project / "library/Parts.kicad_sym", "R")
    config = Config(project_roots=[workspace.project])
    assert _build_browse_tree(config, workspace.root, []).items == []


def _labels(item):
    return [child.label for child in item.children]


def test_browsing_offers_the_vault_and_the_other_projects(workspace, tmp_path):
    vault = workspace.library(tmp_path / "vault.kicad_sym", "MyPart")
    other = tmp_path / "boards/amplifier"
    workspace.library(other / "library/extras.kicad_sym", "Widget")
    (other / "amplifier.kicad_pro").write_text("{}")

    roots = [tmp_path / "boards", workspace.project]
    tree = _build_browse_tree(Config(vault, roots), workspace.root, [])
    in_vault, in_projects = tree.items
    assert (in_vault.label, in_projects.label) == ("Vault", "Projects")
    assert _labels(in_vault) == ["MyPart"]
    [amplifier] = in_projects.children
    [widget] = amplifier.children
    assert [(choice.label, choice.note) for choice in widget.children] == [
        ("Pluck into project", "Terrarium__extras"),
        ("Sprout into vault", "extras"),
    ]
    assert (in_vault.note, in_projects.note, amplifier.note) == ("1", "1", "1")

    for choice in widget.children:
        choice.action()
    assert '"Widget"' in (workspace.project / "library/terrarium/extras.kicad_sym").read_text()
    assert '"Widget"' in vault.read_text()

    [projects] = _build_browse_tree(Config(None, roots), workspace.root, []).items
    [amplifier] = projects.children
    assert [len(widget.children) for widget in amplifier.children] == [1]


def test_without_a_project_here_the_user_chooses_one(workspace, tmp_path):
    vault = workspace.library(tmp_path / "vault.kicad_sym", "MyPart")
    workspace.library(workspace.project / "library/extras.kicad_sym", "Widget")
    config = Config(vault, [workspace.project])
    in_vault, in_projects = _build_browse_tree(config, None, []).items
    [part] = in_vault.children
    assert _labels(part) == ["Pluck into board"]
    [widget] = in_projects.children[0].children
    assert _labels(widget) == ["Sprout into vault"]
    part.children[0].action()
    copy = workspace.project / "library/terrarium/vault.kicad_sym"
    assert '"MyPart"' in copy.read_text()


def test_projects_with_the_same_name_can_be_told_apart(tmp_path, workspace):
    vault = workspace.library(tmp_path / "vault.kicad_sym", "MyPart")
    for name in ("alpha", "bravo"):
        folder = tmp_path / "jobs" / name
        folder.mkdir(parents=True)
        (folder / "board.kicad_pro").write_text("{}")
        workspace.sheet(path=folder / "board.kicad_sch")
    [in_vault] = _build_browse_tree(Config(vault, [tmp_path / "jobs"]), None, []).items
    [part] = in_vault.children
    assert _labels(part) == ["Pluck into alpha/board", "Pluck into bravo/board"]
    assert len({choice.note for choice in part.children}) == 2
    part.children[1].action()
    assert not (tmp_path / "jobs/alpha/library").exists()
    assert (tmp_path / "jobs/bravo/library/terrarium/vault.kicad_sym").is_file()


def test_a_vault_can_be_looked_at_when_there_is_no_project_at_all(workspace, tmp_path):
    vault = workspace.library(tmp_path / "vault.kicad_sym", "MyPart")
    [in_vault] = _build_browse_tree(Config(vault), None, []).items
    [part] = in_vault.children
    assert (part.children, part.action) == (None, None)


def test_a_nested_vault_library_keeps_its_place_in_the_name(workspace, tmp_path):
    vault = tmp_path / "vault"
    workspace.library(vault / "sensors/environmental.kicad_sym", "SHT41")
    workspace.library(vault / "sensors.kicad_sym", "Thermistor")
    [found] = _build_browse_tree(Config(vault), workspace.root, []).items
    [sensors] = found.children
    assert _labels(sensors) == ["Symbols", "environmental"]
    [symbol] = sensors.children[1].children
    symbol.action()
    copy = workspace.project / "library/terrarium/sensors/environmental.kicad_sym"
    assert '"SHT41"' in copy.read_text()
    table = (workspace.project / "sym-lib-table").read_text()
    assert '(name "Terrarium__sensors__environmental")' in table


def test_the_browser_brings_the_footprint_and_forgets_kts_own_folder(workspace, tmp_path):
    other = tmp_path / "boards/amplifier"
    sealed = "library/terrarium/Amps.kicad_sym"
    part = '(symbol "INA333" (property "Footprint" "Amps:MSOP-8"))'
    workspace.library(other / sealed, part)
    workspace.footprint(other / "library/terrarium/Amps.pretty", "MSOP-8")
    (other / "amplifier.kicad_pro").write_text("{}")
    vault = tmp_path / "vault"
    vault.mkdir()

    config = Config(vault, [tmp_path / "boards"])
    [projects] = _build_browse_tree(config, workspace.root, []).items
    [amplifier] = projects.children[0].children
    into, back = amplifier.children
    assert (into.note, back.note) == ("Terrarium__Amps", "Amps")
    into.action()
    back.action()

    assert '"Terrarium__Amps:MSOP-8"' in (workspace.project / sealed).read_text()
    copy = "library/terrarium/footprints/Amps.pretty/MSOP-8.kicad_mod"
    assert (workspace.project / copy).is_file()
    assert (vault / "Amps.pretty/MSOP-8.kicad_mod").is_file()

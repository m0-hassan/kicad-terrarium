from kicad_terrarium.commands.browser import _build_browse_tree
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


def test_every_row_of_a_search_names_its_exact_source(workspace, tmp_path):
    for name in ("library/a/Parts", "library/b/Parts", "other/Parts"):
        workspace.library(workspace.project / f"{name}.kicad_sym", "R")
    workspace.table(("Parts", "${KIPRJMOD}/other/Parts.kicad_sym", ""))
    config = Config(tmp_path / "vault", [workspace.project])
    tree = _build_browse_tree(config, tmp_path / "Target/target.kicad_sch", [])
    labels = [item.label for item in search_items(tree.items, "parts")]
    assert len(labels) == len(set(labels)) == 6
    assert any("Pluck into Target as Terrarium__a__Parts:R" in label for label in labels)
    assert any("board" in label and "[b/Parts]" in label for label in labels)


def test_the_project_being_worked_on_is_not_offered_as_a_source(workspace):
    workspace.library(workspace.project / "library/Parts.kicad_sym", "R")
    config = Config(project_roots=[workspace.project])
    assert _build_browse_tree(config, workspace.root, []).items == []

from pathlib import Path

from kicad_terrarium import __version__
from kicad_terrarium.commands.browser import _build_browse_tree
from kicad_terrarium.core.config import Config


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


def test_the_two_version_numbers_agree():
    project = (Path(__file__).parents[1] / "pyproject.toml").read_text()
    assert f'\nversion = "{__version__}"\n' in project

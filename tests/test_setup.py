"""What `kt init` asks for when it is run without options."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.config import Config, dump_config, load_config


@pytest.fixture
def init(tmp_path, monkeypatch):
    """Answer the questions as in a terminal, and read the settings that kt saves."""
    settings = tmp_path / "config.json"
    terminal = SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("kicad_terrarium.commands.setup.sys", terminal)
    monkeypatch.setattr("kicad_terrarium.commands.setup.CONFIG_PATH", settings)
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config", lambda: load_config(settings)
    )

    def answer(*lines, saved=None):
        if saved is not None:
            settings.write_text(dump_config(saved))
        typed = "".join(f"{line}\n" for line in lines)
        result = CliRunner().invoke(app, ["init"], input=typed)
        assert result.exit_code == 0, result.output
        return load_config(settings)

    return answer


def test_the_answers_become_the_settings(init, tmp_path):
    vault, boards = tmp_path / "vault", tmp_path / "boards"
    config = init(vault, f"{boards}, {tmp_path}")
    assert (config.vault, config.project_roots) == (vault, [boards, tmp_path])
    assert vault.is_dir()


def test_enter_keeps_what_was_saved(init, tmp_path):
    saved = Config(vault=tmp_path / "vault", project_roots=[tmp_path], fern=False)
    assert init("", "", saved=saved) == saved


def test_enter_takes_the_vault_that_kt_suggests(init):
    config = init("", "")
    assert config.vault == Path.home() / "Documents/KiCad/libraries"
    assert config.vault.is_dir() and config.project_roots == []


def test_none_leaves_the_vault_and_the_projects_out(init, tmp_path):
    saved = Config(vault=tmp_path / "vault", project_roots=[tmp_path])
    assert init("none", "none", saved=saved) == Config()


DRAGGED = ["{0}/My\\ Parts", "'{0}/My Parts'", "{0}/My Parts"]
if os.name == "nt":
    DRAGGED = ['"{0}\\My Parts"', "'{0}\\My Parts'", "{0}\\My Parts"]


@pytest.mark.parametrize("dragged", DRAGGED)
def test_a_folder_can_be_dragged_into_the_terminal(init, tmp_path, dragged):
    """The terminal writes its path the way a shell needs it."""
    folder = tmp_path / "My Parts"
    folder.mkdir()
    typed = dragged.format(tmp_path)
    config = init(typed, f"{typed} , {tmp_path}")
    assert (config.vault, config.project_roots) == (folder, [folder, tmp_path])
    assert [path.name for path in tmp_path.iterdir() if path.is_dir()] == ["My Parts"]


def test_a_quote_in_the_name_of_a_folder_stays(init, tmp_path):
    assert init(tmp_path / "Ann's parts", "").vault == tmp_path / "Ann's parts"

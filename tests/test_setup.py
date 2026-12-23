"""What `kt init` asks for when it is run without options."""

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


def test_enter_leaves_the_vault_out_when_there_was_none(init):
    assert init("", "") == Config()

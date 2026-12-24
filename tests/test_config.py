import os
from pathlib import Path

import pytest

from kicad_terrarium.core.config import (
    Config,
    ConfigError,
    Theme,
    dump_config,
    load_config,
    parse_config,
)


def test_parse_empty_yields_defaults():
    cfg = parse_config("")
    assert cfg == Config(vault=None, project_roots=[])


def test_parse_expands_user_paths():
    cfg = parse_config('{"curated_library": "~/lib/parts.kicad_sym", "project_roots": ["~/ee"]}')
    assert cfg.vault == Path.home() / "lib/parts.kicad_sym"
    assert cfg.project_roots == [Path.home() / "ee"]


def test_dump_then_parse_round_trips():
    cfg = Config(vault=Path("/abs/parts.kicad_sym"), project_roots=[Path("/abs/ee")])
    assert parse_config(dump_config(cfg)) == cfg


def test_dump_omits_unset_fields():
    assert dump_config(Config()) == "{}\n"


@pytest.mark.parametrize(
    "text, message",
    [
        ("{", "invalid JSON"),
        ("[]", "root"),
        ('{"project_roots":"no"}', "project_roots"),
        ('{"project_roots":[""]}', "blank"),
        ('{"sizing":[]}', "sizing"),
        ('{"fit_profile":""}', "fit_profile"),
        ('{"fit_profile":"magic"}', "hand-solder or custom"),
        ('{"theme":"papyrus"}', "theme"),
        ('{"theme":[]}', "theme"),
        ('{"fern":"no"}', "fern"),
        ('{"project_ignore":"old"}', "project_ignore"),
        ('{"project_ignore":[""]}', "project_ignore"),
        ('{"valut":"typo"}', "unknown configuration"),
        ('{"vault":"a","curated_library":"b"}', "not both"),
    ],
)
def test_invalid_config_has_actionable_errors(text, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(text)


@pytest.mark.skipif(os.name == "nt", reason="Windows never looks whether there is such a user")
@pytest.mark.parametrize(
    "text", ['{"vault":"~nosuchuser/x"}', '{"project_roots":["~nosuchuser/x"]}']
)
def test_a_folder_of_a_user_who_does_not_exist_is_an_error(text):
    with pytest.raises(ConfigError, match="no home folder for ~nosuchuser/x"):
        parse_config(text)


def test_load_absent_config_returns_defaults(tmp_path):
    assert load_config(tmp_path / "missing.json") == Config()


def test_load_rejects_non_utf8_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_bytes(b"\xff")
    with pytest.raises(ConfigError, match="not UTF-8"):
        load_config(path)


def test_load_names_the_file_with_the_mistake(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"theme":"papyrus"}')
    with pytest.raises(ConfigError, match="config.json: theme"):
        load_config(path)
    with pytest.raises(ConfigError, match="is a folder"):
        load_config(tmp_path)
    with pytest.raises(ConfigError, match="no home folder"):
        load_config(Path("~nosuchuser/config.json"))


def test_nondefault_profile_and_theme_round_trip():
    config = Config(
        fit_profile="custom", theme=Theme.LIGHT, project_ignore=["*-recovery-*"], fern=False
    )
    assert parse_config(dump_config(config)) == config


def test_legacy_sizing_selects_custom_but_explicit_profile_wins():
    legacy = parse_config('{"sizing":{"resistor":"Parts:R"}}')
    assert legacy.fit_profile == "custom"
    explicit = parse_config('{"fit_profile":"hand-solder","sizing":{"resistor":"Parts:R"}}')
    assert explicit.fit_profile == "hand-solder"
    assert parse_config(dump_config(explicit)) == explicit

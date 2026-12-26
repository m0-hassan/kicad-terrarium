"""How results look: names said once, one left edge, and lines that fit the terminal."""

import io
import re
from pathlib import Path

import pytest
from rich.console import Console
from rich.text import Text
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.commands.findings import ELSEWHERE, NOWHERE, TITLES, in_a_row, show_findings
from kicad_terrarium.commands.garden import GROWN, with_fern
from kicad_terrarium.commands.layout import Layout
from kicad_terrarium.commands.overview import COMMANDS
from kicad_terrarium.core.config import Theme
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.presentation import ColorMode, make_console


def _page(columns=None):
    """A page for a terminal of that width, or for a file."""
    return Layout(Console(file=io.StringIO(), width=columns or 80, soft_wrap=columns is None))


def _text(page):
    return "\n".join(line.plain for line in page.lines)


def _missing(code, kind, *names):
    return [Diagnostic("error", f"{name} is away", None, code, kind, name) for name in names]


def test_every_name_is_said_once_and_in_its_own_line():
    page = _page()
    found = [
        *_missing("external-model", "3D models", "b10", "B2", "b10"),
        *_missing("external-library", "symbols", "Sensors"),
        *_missing("missing-model", "3D models", "gone"),
    ]
    assert not show_findings(page, found)
    assert _text(page) == (
        f"{ELSEWHERE}\n    symbols      Sensors\n    3D models    B2, b10\n\n"
        f"{NOWHERE}\n    3D models    gone"
    ).replace("\n    ", "\n  ")


def test_what_is_wrong_with_a_part_comes_first_and_warnings_come_last():
    found = [
        Diagnostic("warning", "U1: look", None, "pad-without-pin"),
        *_missing("external-library", "symbols", "Sensors"),
        Diagnostic("error", "U2: wrong", None, "pin-pad-mismatch"),
    ]
    for parts_first, order in (
        (True, ["pins without a pad", ELSEWHERE, "pads without a pin  warning"]),
        (False, [ELSEWHERE, "pins without a pad", "pads without a pin  warning"]),
    ):
        page = _page()
        show_findings(page, found, parts_first=parts_first)
        assert [line.plain for line in page.lines if line and line.plain[0] != " "] == order


def test_a_long_list_is_cut_and_precise_shows_everything():
    found = [Diagnostic("error", f"U{number}: wrong", None, "swapped-pins") for number in range(12)]
    short, full = _page(), _page()
    assert show_findings(short, found) and not show_findings(full, found, precise=True)
    assert "U7: wrong\n  and 4 more" in _text(short) and "U8" not in _text(short)
    assert len(full.lines) == 13
    names = [f"R{number}" for number in range(14)]
    assert in_a_row(names[:13]).endswith("R11, R12") and in_a_row(names).endswith("R11 and 2 more")


def test_every_documented_code_has_a_title_in_words():
    page = (Path(__file__).parents[1] / "docs/json.md").read_text(encoding="utf-8")
    documented = page.partition("## Problems")[2]
    assert set(re.findall(r"^\| `([a-z-]+)` \|", documented, re.MULTILINE)) == set(TITLES)
    assert all(
        len(title) <= 60 and "-" not in title.replace("USB-C", "") for title in TITLES.values()
    )


@pytest.mark.parametrize("columns", [30, 44, 80, 140])
def test_lines_fit_the_terminal_and_go_on_below_their_start(columns):
    page = _page(columns)
    page.headline("board", "isn't complete")
    page.title("a title that is longer than most titles are", "warning")
    page.rows({"symbols": "one, two, three, four " * 9, "a-very-long-library-name": "five six"})
    page.entry("a message that goes on for quite a while and says something about a pad " * 2)
    lines = [line.plain for line in page.framed()]
    assert max(map(len, lines)) <= min(columns, 100) and lines[0] == lines[-1] == ""
    assert all(line.startswith("  ") for line in lines[1:-1] if line)
    if columns >= 80:
        assert lines[3].endswith("titles are  warning")
        start = lines[4].index("one")
        assert lines[5][:start].isspace() and lines[5][start] != " "


def test_a_file_gets_whole_lines_and_no_control_characters():
    page = _page()
    page.rows({"symbols": "word " * 60 + "\x1b[2J\r"})
    assert len(page.lines) == 1 and page.lines[0].plain.endswith("?[2J?")


def test_the_overview_has_every_command_once():
    listed = [name for commands in COMMANDS.values() for name in commands]
    registered = [item.name or item.callback.__name__ for item in app.registered_commands]
    assert sorted(listed) == sorted(registered)
    shown = CliRunner().invoke(app, ["--help"]).stdout
    assert all(re.search(rf"^    {name} ", shown, re.MULTILINE) for name in listed)


@pytest.mark.parametrize("command", [name for group in COMMANDS.values() for name in group])
def test_the_help_of_a_command_explains_all_its_options(command):
    result = CliRunner().invoke(app, [command, "--help"], prog_name="kt")
    assert result.exit_code == 0 and result.stdout.startswith(f"\n  kt {command}")
    assert "\\" not in result.stdout
    [found] = [
        item for item in app.registered_commands if command in (item.name, item.callback.__name__)
    ]
    options = {
        word for value in found.callback.__defaults__ or () for word in value.param_decls or ()
    }
    assert options and all(option in result.stdout for option in options) or command == "mcp"


@pytest.mark.parametrize("columns", [60, 79, 99])
def test_the_fern_leaves_the_words_alone(columns):
    page = _page(columns + 1)
    page.headline("board", "is complete")
    page.rows({"symbols": "5   from sensors, my-parts and connectors", "footprints": "5"})
    lines = page.framed()
    picture = with_fern(lines, columns, Theme.DARK, 1)
    assert picture is not None
    for age in (0, 0.4, 1.0, GROWN):
        shown = picture(age).plain.split("\n")
        assert max(map(len, shown)) <= columns
        for line, words in zip(shown, lines, strict=False):
            assert line.startswith(words.plain)
            leaves = line[len(words.plain) :]
            assert not words or not leaves or leaves[:3].isspace()


@pytest.mark.parametrize("free", [0, 8])
def test_no_fern_rather_than_a_small_one(free):
    lines = [Text("x" * (60 - free))] * 12
    assert with_fern(lines, 60, Theme.DARK, 1) is None


def test_colors_follow_the_theme():
    light, dark = (make_console(ColorMode.ALWAYS, theme) for theme in (Theme.LIGHT, Theme.DARK))
    assert light.get_style("good") != dark.get_style("good")
    pages = [
        CliRunner().invoke(app, ["--color=always", option, "--help"]).stdout
        for option in ("--theme=light", "--theme=dark", "--color=never")
    ]
    assert len(set(pages)) == 3 and "\x1b" in pages[0] and "\x1b" not in pages[2]

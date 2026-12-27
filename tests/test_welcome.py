import io
import sys

import pytest
from rich.console import Console

from kicad_terrarium import __version__
from kicad_terrarium.cli import app
from kicad_terrarium.commands.welcome import COLUMNS, SKY, STEPS, WORD, compose, render, welcome
from kicad_terrarium.core.config import Theme

RUN = "from kicad_terrarium.cli import app; app(prog_name='kt')"


def test_every_step_is_a_command_of_kt():
    commands = {command.name or command.callback.__name__ for command in app.registered_commands}
    assert {step for step, _words in STEPS} - {"--help"} <= commands


@pytest.mark.parametrize("age", [0, 0.3, 0.7, 1.1, 1.5, 60])
@pytest.mark.parametrize("push", [-0.1, 0.2, 1.0])
def test_the_fern_grows_around_the_words(age, push):
    words = compose(COLUMNS, lambda _time: push, age, fern=False).cells
    words = {(column, row + SKY): char for (column, row), (char, _style) in words.items()}
    page = compose(COLUMNS, lambda _time: push, age)
    assert all(page.cells[place][0] == char for place, char in words.items())
    leaves = page.cells.keys() - words.keys()
    near = {(c + across, r + down) for c, r in words for across in (-1, 0, 1) for down in (-1, 0)}
    assert leaves and not leaves & near


def test_the_fern_reaches_over_the_name_when_it_is_grown():
    young, grown = (compose(COLUMNS, lambda _time: 0.15, age).cells for age in (0.2, 60))
    first = [min(column for column, row in cells if row < SKY) for cells in (young, grown)]
    assert first[1] < len(WORD[1]) / 2 < first[0]


def test_a_narrow_terminal_gets_the_words_alone():
    page = compose(40, lambda _time: 0.15, fern=False)
    lines = page.text().splitlines()
    assert lines[0].startswith(f"  kt {__version__}  your KiCad")
    assert len(lines) == len(STEPS) + 2 and max(map(len, lines)) <= 40


def test_the_colors_fit_the_background():
    page = compose(COLUMNS, lambda _time: 0.15)
    light, dark = render(page, Theme.LIGHT), render(page, Theme.DARK)
    lines = [line.rstrip() for line in dark.plain.splitlines()]
    assert "\n".join(lines) == page.text() and light.plain == dark.plain
    assert {str(span.style) for span in light.spans} != {str(span.style) for span in dark.spans}


def test_a_key_ends_the_movement_and_still_reaches_the_shell(tmp_path, terminal):
    ask = f'"{sys.executable}" -c "{RUN}"; echo "code $?"; read line; echo "got $line"'
    shell = terminal(["/bin/sh", "-c", ask], tmp_path, {"HOME": str(tmp_path)})
    shell.wait_for(b"kt --help")
    shell.type(b"hello\n")
    assert shell.finish() == 0
    assert b"code 0" in shell.shown and b"got hello" in shell.shown
    assert b"\x1b[?25h" in shell.shown


def test_the_cursor_comes_back_when_something_ends_kt(tmp_path, terminal):
    kt = terminal([sys.executable, "-c", RUN], tmp_path, {"HOME": str(tmp_path)})
    kt.wait_for(b"kt --help")
    kt.end()
    assert kt.finish() == 143
    assert kt.shown.count(b"\x1b[?25l") == kt.shown.count(b"\x1b[?25h") == 1


@pytest.mark.parametrize("extra", [{"NO_COLOR": "1"}, {"TERM": "dumb"}])
def test_a_plain_terminal_gets_a_still_picture(tmp_path, terminal, extra):
    kt = terminal([sys.executable, "-c", RUN], tmp_path, {"HOME": str(tmp_path), **extra})
    assert kt.finish() == 0
    assert kt.shown.count(b"kt --help") == 1 and b"\x1b" not in kt.shown


@pytest.mark.parametrize("screen", [True, False])
def test_what_cannot_move_shows_the_finished_picture_at_once(monkeypatch, screen):
    """Neither a file with forced colors nor a system where kt can't watch the keys."""
    monkeypatch.setitem(sys.modules, "termios", None)
    shown = io.StringIO()
    monkeypatch.setattr(shown, "isatty", lambda: screen, raising=False)
    welcome(Console(file=shown, force_terminal=True, width=100, height=40), Theme.DARK, fern=True)
    assert 1 <= shown.getvalue().count("kt --help") <= (3 if screen else 1)

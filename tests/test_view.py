import json
import os
import select
import sys
import time

import pytest

from kicad_terrarium.commands.view import (
    LEAF,
    STRONG,
    Page,
    View,
    _paint,
    _press,
    _read_key,
    compose,
)
from kicad_terrarium.core.browse import Browser, Item, Screen
from kicad_terrarium.core.fern import Breeze
from kicad_terrarium.core.library import LibrarySource, SymbolSource

CHIP = """(symbol "SHT41"
    (property "Footprint" "Sensors:DFN-4")
    (property "Description" "Humidity and temperature sensor with a long story about itself")
    (symbol "SHT41_0_1" (rectangle (start -7.62 5.08) (end 7.62 -5.08)))
    (symbol "SHT41_1_1"
        (pin bidirectional line (at -10.16 0 0) (length 2.54) (name "SDA") (number "1"))
        (pin input line (at 10.16 0 180) (length 2.54) (name "SCL") (number "2"))))"""


def nothing():
    """Stands for whatever happens when a row is picked."""


@pytest.fixture
def browser(workspace, tmp_path):
    library = workspace.library(tmp_path / "sensors.kicad_sym", CHIP, "Plain")
    source = LibrarySource("sensors", (library,))
    parts = [
        Item(name, action=nothing, part=SymbolSource(name, source)) for name in ("SHT41", "Plain")
    ]
    folders = [Item("sensors", children=parts, note="2"), Item("empty", children=[], note="0")]
    return Browser(Screen("", [Item("Vault", children=folders, note="2")]))


@pytest.fixture
def view():
    return View("my-board", breeze=Breeze(1), time=9.0)


def press(browser, view, *keys):
    curses = pytest.importorskip("curses")
    names = {"up": curses.KEY_UP, "down": curses.KEY_DOWN, "right": curses.KEY_RIGHT}
    names |= {"left": curses.KEY_LEFT, "enter": "\n", "esc": "\x1b", "delete": "\x7f"}
    results = [_press(browser, view, names.get(key, key), curses) for key in keys]
    return results[-1]


def test_the_first_page_names_the_project_and_the_keys(browser, view):
    page = compose(browser, view, 100, 30)
    lines = page.text().splitlines()
    assert "kicad-terrarium" in lines[0] and lines[0].endswith("into my-board")
    assert lines[2].startswith("  > Vault  2")
    assert lines[-1] == "  enter open   / search   q quit"
    assert sum(style >= LEAF for _char, style in page.cells.values()) > 150


def test_a_part_is_shown_with_its_picture_and_what_the_library_says(browser, view):
    press(browser, view, "enter", "enter")
    text = compose(browser, view, 80, 24).text()
    assert "Vault / sensors" in text
    assert "1 ----| SDA" in text and "SCL |---- 2" in text
    assert "2 pins  DFN-4" in text
    assert "Humidity and temperature" in text
    assert "enter copy to my-board" in text


def places(page, *styles):
    return {
        place for place, (char, style) in page.cells.items() if char.strip() and style in styles
    }


@pytest.mark.parametrize("size", [(79, 24), (99, 30), (139, 45), (64, 16)])
def test_the_fern_keeps_its_distance_from_the_part_and_its_words(browser, view, size):
    press(browser, view, "enter", "enter")
    for step in range(40):
        view.pass_time(9 + step / 4, browser, *size)
        page = compose(browser, view, *size)
        leaves = {(c, r) for c, r in places(page, *range(LEAF, LEAF + 9)) if r > 0}
        left = max(32, size[0] * 2 // 5) + 2
        shown = {(c, r) for c, r in places(page, 0, 1, 2, 4) if c >= left and 0 < r < size[1] - 1}
        assert leaves and shown
        near = {(c + across, r) for c, r in shown for across in (-1, 0, 1)}
        assert not near & leaves


def test_every_part_has_its_place_so_that_nothing_jumps(browser, view, workspace, tmp_path):
    press(browser, view, "enter", "enter")
    small = CHIP.replace("SHT41", "Small").replace("7.62", "2.54").replace("10.16", "5.08")
    library = workspace.library(tmp_path / "more.kicad_sym", small)
    part = SymbolSource("Small", LibrarySource("more", (library,)))
    found = []
    for item in (browser.selected, Item("Small", action=nothing, part=part)):
        browser.screen.items[0] = item
        view.pass_time(view.time + 20, browser, 99, 30)
        page = compose(browser, view, 99, 30)
        words = min(r for c, r in places(page, STRONG) if c > 41 and 0 < r < 29)
        found.append((view.pose, words, places(page, 4)))
    assert found[0] == found[1]


def test_a_part_without_a_drawing_still_has_its_words(browser, view):
    press(browser, view, "enter", "enter", "down")
    text = compose(browser, view, 80, 24).text()
    assert "> Plain" in text and "0 pins  no footprint" in text


def test_a_part_that_cant_be_read_is_only_a_row(browser, view, tmp_path):
    press(browser, view, "enter", "enter")
    broken = SymbolSource("SHT41", LibrarySource("gone", (tmp_path / "gone.kicad_sym",)))
    browser.selected.part = broken
    text = compose(browser, view, 80, 24).text()
    assert "> SHT41" in text and "pins" not in text


def test_the_fern_can_be_switched_off_and_leaves_with_little_room(browser, view):
    def leaves(columns, rows):
        page = compose(browser, view, columns, rows)
        return sum(style >= LEAF for _char, style in page.cells.values()) - len("kicad-terrarium")

    assert leaves(80, 24) > 100
    assert leaves(60, 24) == leaves(100, 14) == 0
    view.fern = False
    assert leaves(80, 24) == 0


@pytest.mark.parametrize("size", [(38, 8), (45, 9), (64, 16), (80, 24), (200, 70)])
def test_every_size_keeps_the_rows_and_the_keys(browser, view, size):
    press(browser, view, "enter", "enter")
    page = compose(browser, view, *size)
    text = page.text()
    assert "> SHT41" in text and "enter copy" in text
    assert all(0 <= c < size[0] and 0 <= r < size[1] for c, r in page.cells)


def test_a_window_that_is_too_small_says_so(browser, view):
    assert compose(browser, view, 37, 20).text().strip() == "Make this window larger. q quits."
    assert compose(browser, view, 90, 7).text().strip() == "Make this window larger. q quits."


def test_a_long_list_scrolls_with_the_selection(view):
    browser = Browser(Screen("", [Item(f"part {number}") for number in range(100)]))
    browser.move(60)
    text = compose(browser, view, 60, 20).text()
    assert "> part 60" in text and "part 0" not in text
    browser.move(39)
    assert "> part 99" in compose(browser, view, 60, 20).text()


def test_long_names_and_long_ways_are_shortened(view):
    deep = Item("a-library-with-a-very-long-name-indeed", children=[Item("x" * 60, note="1")])
    browser = Browser(Screen("", [Item("Vault", children=[Item("analog", children=[deep])])]))
    for _level in range(3):
        browser.enter()
    lines = compose(browser, view, 80, 24).text().splitlines()
    assert lines[2].startswith("  .. / a-library-with")
    assert "xx.." in lines[4]


def test_wide_letters_take_two_columns_and_accents_none():
    page = Page(12, 2)
    assert page.put(0, 0, "电阻R", STRONG) == 5
    assert page.put(5, 0, "e\u0301|") == 7
    assert list(page.runs(0)) == [(0, "电阻R", STRONG), (5, "e\u0301|", 0)]
    assert page.put(0, 1, "电阻电阻", end=7) == 6
    assert list(page.runs(1)) == [(0, "电阻..", 0)]


@pytest.mark.parametrize("room", range(7))
def test_a_text_never_leaves_its_room(room):
    for text in ("a long name", "电阻电阻电阻", "a  b  c  d  e", "tab\tnew\nline"):
        page = Page(20, 1)
        assert page.put(3, 0, text, end=3 + room) <= 3 + room
        assert all(3 <= column < 3 + room for column, _row in page.cells)


class Window:
    """What the painting code needs from a curses window."""

    encoding = "latin-1"

    def __init__(self, *keys):
        self.keys, self.shown = list(keys), []

    def erase(self):
        self.shown = []

    def addstr(self, row, column, text, style):
        self.shown.append((row, column, text, style))

    def getch(self):
        return self.keys.pop(0) if self.keys else -1


def test_a_terminal_with_few_letters_shows_question_marks():
    page, window = Page(10, 1), Window()
    page.put(1, 0, "10µ 电", STRONG)
    _paint(window, page, [0, 7])
    assert window.shown == [(0, 1, "10µ ?", 7)]


def test_keys_come_through_without_wide_curses():
    pytest.importorskip("curses")
    window = Window(ord("q"), 259)
    assert [_read_key(window) for _ in range(3)] == ["q", 259, None]


def test_typing_searches_and_enter_goes_to_the_list_first(browser, view):
    press(browser, view, "/", "s", "h", "x", "delete")
    text = compose(browser, view, 80, 24).text()
    assert "/ sh_" in text and "> SHT41" in text and "enter to the list" in text
    assert press(browser, view, "enter") == (False, None)
    assert press(browser, view, "enter") == (True, nothing)


def test_letters_are_part_of_a_query_and_not_commands(browser, view):
    assert press(browser, view, "/", "q", "j", "k", "/") == (False, None)
    assert browser.screen.query == "qjk/"
    assert "Nothing found." in compose(browser, view, 80, 24).text()
    press(browser, view, "esc")
    assert (browser.trail, view.typing) == ([], False)


def test_escape_goes_back_one_step_and_leaves_at_the_top(browser, view):
    press(browser, view, "enter", "enter")
    assert press(browser, view, "esc") == (False, None)
    assert browser.trail == ["Vault"]
    assert press(browser, view, "esc", "esc") == (True, None)


def test_the_right_key_never_copies(browser, view):
    assert press(browser, view, "right", "right", "right", "right") == (False, None)
    assert browser.selected.label == "SHT41"
    assert press(browser, view, "left") == (False, None)
    assert press(browser, view, "q") == (True, None)


def test_the_lower_frond_makes_room_for_a_part_and_comes_back(browser, view):
    view.pass_time(9.1, browser, 99, 30)
    assert view.low == 1
    press(browser, view, "enter", "enter")
    for step in range(10):
        view.pass_time(9.2 + step / 10, browser, 99, 30)
    assert view.low == 0
    press(browser, view, "esc")
    view.pass_time(12, browser, 99, 30)
    assert view.low == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no pseudo-terminals")
@pytest.mark.parametrize("extra", [{}, {"NO_COLOR": "1"}, {"TERM": "xterm"}, {"TERM": "vt100"}])
def test_browsing_in_a_real_terminal_copies_the_part(workspace, tmp_path, extra):
    import fcntl
    import pty
    import struct
    import termios

    vault = workspace.library(tmp_path / "vault/sensors.kicad_sym", CHIP)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"vault": str(vault.parent)}))
    child, terminal = pty.fork()
    if child == 0:
        os.chdir(workspace.project)
        environment = {**os.environ, "TERM": "xterm-256color", **extra}
        environment["KICAD_TERRARIUM_CONFIG"] = str(config)
        run = "from kicad_terrarium.cli import app; app(prog_name='kt')"
        os.execve(sys.executable, [sys.executable, "-c", run, "browse"], environment)
    fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    shown, limit = b"", time.monotonic() + 20

    def read() -> bool:
        """Take what the terminal shows next. False when the program has ended."""
        nonlocal shown
        assert time.monotonic() < limit, shown[-500:]
        if not select.select([terminal], [], [], 0.2)[0]:
            return True
        try:
            piece = os.read(terminal, 65536)
        except OSError:
            return False
        shown += piece
        return bool(piece)

    def wait_for(text):
        while text not in shown and read():
            pass
        assert text in shown

    wait_for(b"Vault")
    for text, keys in ((b"/ ", b"/"), (b"DFN-4", b"sht"), (b"copy", b"\r"), (b"done", b"\r")):
        os.write(terminal, keys)
        wait_for(text)
    while read():
        pass
    _child, status = os.waitpid(child, 0)
    os.close(terminal)
    assert os.waitstatus_to_exitcode(status) == 0
    assert '"SHT41"' in (workspace.project / "library/terrarium/sensors.kicad_sym").read_text()

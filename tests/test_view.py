import json
import sys

import pytest

from kicad_terrarium.commands.view import (
    View,
    _companions,
    _paint,
    _press,
    _read_key,
    compose,
)
from kicad_terrarium.core.browse import Browser, Item, Screen
from kicad_terrarium.core.companions import Preview, State
from kicad_terrarium.core.fern import Breeze
from kicad_terrarium.core.library import LibrarySource, SymbolSource
from kicad_terrarium.core.page import LEAF, STRONG, Page

SHIPPED = "${KICAD10_3DMODEL_DIR}/Package_TO_SOT_SMD.3dshapes/SOT-23-6.step"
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


def test_without_a_project_nothing_says_where_a_part_would_go(workspace, tmp_path):
    source = LibrarySource("s", (workspace.library(tmp_path / "s.kicad_sym", "A", "B"),))
    places = [Item("Pluck into board", action=nothing)]
    parts = [Item(name, places, part=SymbolSource(name, source)) for name in "AB"]
    parts[1].children = None
    browser, view = Browser(Screen("", parts)), View("", breeze=Breeze(1), time=9.0)
    lines = compose(browser, view, 100, 30).text().splitlines()
    assert "into" not in lines[0] and lines[-1] == "  enter open   / search   q quit"
    press(browser, view, "down")
    assert compose(browser, view, 100, 30).text().splitlines()[-1] == "  / search   q quit"
    assert press(browser, view, "enter") == (False, None)


def test_a_part_is_shown_with_its_picture_and_what_the_library_says(browser, view):
    press(browser, view, "enter", "enter")
    text = compose(browser, view, 80, 24).text()
    assert "Vault / sensors" in text
    assert "1 ────┤ SDA" in text and "SCL ├──── 2" in text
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


@pytest.mark.parametrize(
    ("footprint", "body", "words"),
    [
        ("sensors:DFN-4", '(pad "1" smd rect) (model "DFN-4.step")', "1 pad, 3D model included"),
        ("sensors:DFN-4", '(pad "1" smd rect) (pad "2" smd rect)', "2 pads, no 3D model"),
        ("sensors:DFN-4", '(model "gone.step")', "0 pads, 3D model isn't here"),
        ("sensors:DFN-4", f'(model "{SHIPPED}")', "0 pads, 3D model from KiCad"),
        ("Package_TO_SOT_SMD:SOT-23-6", "", "comes with KiCad"),
        ("sensors:QFN-9", "", "footprint isn't here"),
        ("~", "", None),
        ("sensors:DFN-4", '(pad "1"', None),
    ],
)
def test_one_line_says_what_comes_along(view, workspace, tmp_path, footprint, body, words):
    folder = workspace.footprint(tmp_path / "sensors.pretty", "DFN-4", body).parent
    (folder / "DFN-4.step").write_text("a model")
    chip = CHIP.replace("Sensors:DFN-4", footprint)
    library = LibrarySource("sensors", (workspace.library(tmp_path / "sensors.kicad_sym", chip),))
    part = Item("SHT41", action=nothing, part=SymbolSource("SHT41", library))
    page = compose(Browser(Screen("", [part])), view, 80, 24)
    caption = [line[34:63].strip() for line in page.text().splitlines()[-7:-2]]
    name = "no footprint" if footprint == "~" else footprint.partition(":")[2]
    assert caption[:2] == ["SHT41", f"2 pins  {name}"]
    assert caption[2] == (words or "Humidity and temperature")


def test_kicads_own_footprint_says_so_and_a_long_line_goes_on_below():
    seen = Preview(State.KICADS, "LQFP-144", 144, State.KICADS)
    assert _companions(seen, 29) == ["144 pads, comes with KiCad"]
    undrawn = Preview(State.KICADS, "LQFP-144", 144, State.NONE)
    assert _companions(undrawn, 40) == ["144 pads, no 3D model in KiCad"]
    assert _companions(undrawn, 29) == ["144 pads, no 3D model in", "KiCad"]


def test_a_part_without_a_drawing_still_has_its_words(browser, view):
    press(browser, view, "enter", "enter", "down")
    text = compose(browser, view, 80, 24).text()
    assert "> Plain" in text and "0 pins  no footprint" in text


def test_a_part_too_wide_for_a_picture_keeps_its_whole_caption(browser, view, workspace, tmp_path):
    pin = '(pin input line (at {} 7.62 270) (length 2.54) (name "P{}") (number "{}"))'
    row = "".join(pin.format(index * 2.54, index, index) for index in range(90))
    box = "(rectangle (start -2.54 5.08) (end 228.6 -5.08))"
    wide = f"""(symbol "Wide" (property "Description" "A long row of pins that no window can show")
        (symbol "Wide_0_1" {box}) (symbol "Wide_1_1" {row}))"""
    library = workspace.library(tmp_path / "wide.kicad_sym", wide)
    press(browser, view, "enter", "enter")
    browser.selected.part = SymbolSource("Wide", LibrarySource("wide", (library,)))
    text = compose(browser, view, 80, 24).text()
    assert "90 pins" in text and "can show" in text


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


@pytest.mark.parametrize(("encoding", "term"), [("latin-1", "xterm"), ("utf-8", "linux")])
def test_a_terminal_without_dots_and_boxes_gets_simple_lines(monkeypatch, encoding, term):
    monkeypatch.setenv("TERM", term)
    page, window = Page(24, 1), Window()
    window.encoding = encoding
    page.put(0, 0, "1 ────┤ SDA ├── ⢀⠔⠁ ○ ▶")
    _paint(window, page, [0])
    assert window.shown == [(0, 0, "1 ----| SDA |-- ,-` o >", 0)]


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


@pytest.mark.parametrize("extra", [{}, {"NO_COLOR": "1"}, {"TERM": "xterm"}, {"TERM": "vt100"}])
def test_browsing_in_a_real_terminal_copies_the_part(workspace, tmp_path, terminal, extra):
    vault = workspace.library(tmp_path / "vault/sensors.kicad_sym", CHIP)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"vault": str(vault.parent)}))
    run = "from kicad_terrarium.cli import app; app(prog_name='kt')"
    command = [sys.executable, "-c", run, "browse"]
    kt = terminal(command, workspace.project, {**extra, "KICAD_TERRARIUM_CONFIG": str(config)})
    kt.wait_for(b"Vault")
    steps = (
        (b"/ ", b"/"),
        (b"DFN-4", b"sht"),
        (b"copy", b"\r"),
        (b"Name [", b"\r"),
        (b" now", b"\r"),
    )
    for text, keys in steps:
        kt.type(keys)
        kt.wait_for(text)
    assert kt.finish() == 0
    assert '"SHT41"' in (workspace.project / "library/terrarium/sensors.kicad_sym").read_text()


@pytest.mark.parametrize(("background", "grey"), [(b"ffff/ffff/ffff", True), (b"0/0/0", False)])
def test_quiet_words_suit_the_background_of_the_terminal(
    workspace, tmp_path, terminal, background, grey
):
    vault = workspace.library(tmp_path / "vault/sensors.kicad_sym", CHIP)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"vault": str(vault.parent)}))
    run = "from kicad_terrarium.cli import app; app(prog_name='kt')"
    command = [sys.executable, "-c", run, "browse"]
    answer = b"\x1b]11;rgb:" + background + b"\x1b\\\x1b[?62;22c"
    settings = {"KICAD_TERRARIUM_CONFIG": str(config)}
    kt = terminal(command, workspace.project, settings, answer=answer)
    kt.wait_for(b"quit")
    kt.type(b"q")
    assert kt.finish() == 0
    assert (b"38;5;242m" in kt.shown) is grey


@pytest.mark.parametrize("times", [1, 2])
def test_the_terminal_gets_its_lines_back_when_something_ends_kt(
    workspace, tmp_path, terminal, times
):
    vault = workspace.library(tmp_path / "vault/sensors.kicad_sym", CHIP)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"vault": str(vault.parent)}))
    run = "from kicad_terrarium.cli import app; app(prog_name='kt')"
    command = [sys.executable, "-c", run, "browse"]
    kt = terminal(command, workspace.project, {"KICAD_TERRARIUM_CONFIG": str(config)})
    kt.wait_for(b"quit")
    for _ in range(times):
        kt.end()
    assert kt.finish() == 143
    assert kt.shown.count(b"\x1b[?1049h") == kt.shown.count(b"\x1b[?1049l") == 1


def test_browsing_works_from_any_folder(workspace, tmp_path, terminal):
    vault = workspace.library(tmp_path / "vault/sensors.kicad_sym", CHIP)
    config = tmp_path / "config.json"
    folders = {"vault": str(vault.parent), "project_roots": [str(workspace.project)]}
    config.write_text(json.dumps(folders))
    run = "from kicad_terrarium.cli import app; app(prog_name='kt')"
    kt = terminal(
        [sys.executable, "-c", run, "browse"], tmp_path, {"KICAD_TERRARIUM_CONFIG": str(config)}
    )
    kt.wait_for(b"Vault")
    steps = ((b"DFN-4", b"/sht"), (b"open", b"\r"), (b"Pluck", b"\r"), (b"Name [", b"\r"))
    for text, keys in steps:
        kt.type(keys)
        kt.wait_for(text)
    kt.type(b"lamp\r")
    kt.wait_for(b" now")
    assert kt.finish() == 0
    assert '"lamp__sensors"' in (workspace.project / "sym-lib-table").read_text()
    assert '"SHT41"' in (workspace.project / "library/terrarium/sensors.kicad_sym").read_text()

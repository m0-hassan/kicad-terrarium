"""The browser in a terminal with pictures. What it sends is read as such a terminal would."""

import json
import re
import select
import shlex
import struct
import sys
import time
from base64 import b64decode

import pytest

from kicad_terrarium.commands.pictures import Pictures, _rgb
from kicad_terrarium.core.config import Theme
from kicad_terrarium.core.page import Backdrop
from kicad_terrarium.core.picture import CellSize
from kicad_terrarium.core.strokes import Canvas, Stroke

RUN = "from kicad_terrarium.cli import app; app(prog_name='kt')"
DONE, OTHER_SCREEN, SHELL = b"\x1b[?2026l", b"\x1b[?1049h", b"\x1b[?1049l"
CHIP = """(symbol "Chip"
    (symbol "Chip_0_1" (rectangle (start -7.62 5.08) (end 7.62 -5.08)))
    (symbol "Chip_1_1"
        (pin bidirectional line (at -10.16 0 0) (length 2.54) (name "SDA") (number "1"))
        (pin input line (at 10.16 0 180) (length 2.54) (name "SCL") (number "2"))))"""
ROUND = """(symbol "Sun"
    (symbol "Sun_0_1" (circle (center 0 0) (radius 5.08)) {})
    (symbol "Sun_1_1" (pin input line (at 10.16 0 180) (length 5.08) (name "RAY") (number "7"))))"""
RINGS = " ".join(f"(circle (center 0 0) (radius {size / 10}))" for size in range(5, 50, 3))


def sent(shown):
    """The commands for pictures in what a terminal was sent, each with its settings and data."""
    found = []
    for settings, data in re.findall(rb"\x1b_G([^;\x1b]*);?([^\x1b]*)\x1b\\", shown):
        assert len(data) <= 4096
        keys = dict(item.split("=") for item in settings.decode().split(","))
        if found and found[-1][0].get("m") == "1":
            assert keys.keys() == {"m"}
            found[-1] = {**found[-1][0], **keys}, found[-1][1] + data
        else:
            found.append((keys, data))
    others = re.findall(rb"\x1b\][^\x07\x1b]*\x1b\\", shown)
    assert shown.count(b"\x1b_G") == shown.count(b"\x1b\\") - len(others)
    return [(keys, b64decode(data, validate=True)) for keys, data in found if keys["a"] != "q"]


def kinds(shown):
    return ["picture" if keys["a"] == "T" else "gone" for keys, _png in sent(shown)]


@pytest.fixture
def browse(workspace, tmp_path, terminal):
    """kt browse with two parts and one without a drawing, in a terminal with pictures.

    The shell gives its place to kt. On Linux it would otherwise end with Ctrl-C in its own way.
    """
    parts = CHIP, "Empty", ROUND.format(RINGS)
    vault = workspace.library(tmp_path / "vault/sensors.kicad_sym", *parts)

    def start(*, code=RUN, line="{}", fern=False, cell=(9, 19), extra=None, answer=None):
        config = tmp_path / "config.json"
        config.write_text(json.dumps({"vault": str(vault.parent), "fern": fern}))
        command = "exec " + line.format(shlex.join([sys.executable, "-c", code, "browse"]))
        kt = terminal(
            ["/bin/sh", "-c", command],
            workspace.project,
            {"KICAD_TERRARIUM_CONFIG": str(config), **(extra or {})},
            columns=100,
            cell=cell,
            **({} if answer is None else {"answer": answer}),
        )
        kt.wait_for(b"Vault")
        kt.type(b"\r")
        kt.wait_for(b"sensors")
        kt.type(b"\r")
        return kt

    return start


def test_the_lines_of_a_part_are_a_picture_behind_its_words(browse):
    kt = browse()
    kt.wait_for(DONE)
    [(keys, png)] = sent(kt.shown)
    assert {**keys, "i": "", "c": "", "r": "", "m": ""} == dict(
        a="T", f="100", i="", p="1", c="", r="", z="-1", C="1", q="2", m=""
    )
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (int(keys["c"]) * 9, int(keys["r"]) * 19)
    assert b"SDA" in kt.shown and b"SCL" in kt.shown
    assert "──".encode() not in kt.shown and "│".encode() not in kt.shown
    kt.type(b"q")
    assert kt.finish() == 0


def test_a_picture_is_replaced_and_leaves_with_its_part_and_with_the_browser(browse):
    kt = browse()
    for number, key in enumerate((b"", b"j", b"j", b"j", b"\x1b"), 1):
        kt.type(key)
        kt.wait_for(DONE, number)
    assert kinds(kt.shown) == ["picture", "gone", "picture", "picture", "gone"]
    kt.type(b"q")
    assert kt.finish() == 0
    browser, shell = kt.shown.split(OTHER_SCREEN)[1].split(SHELL)
    assert kinds(browser)[-1] == "gone" and not kinds(shell)


def test_the_moving_fern_does_not_send_the_picture_again(browse):
    kt = browse(fern=True)
    kt.wait_for(DONE)
    before, until = len(kt.shown), time.monotonic() + 0.5
    while time.monotonic() < until:
        kt._read()
    assert len(kt.shown) > before + 100 and kinds(kt.shown) == ["picture"]
    kt.type(b"q")
    assert kt.finish() == 0


@pytest.mark.parametrize("cell", [(9, 19), (0, 0)])
def test_a_late_answer_of_the_terminal_is_no_key(browse, cell):
    """It begins like Esc, which would leave the browser, and the shell would get the rest."""
    kt = browse(cell=cell)
    kt.wait_for(b"SDA")
    kt.type(b"\x1b_Gi=1;OK\x1b\\\x1b[6;19;9t\x1b]11;rgb:0000/0000/0000\x1b\\\x1b[?62;22c")
    kt.type(b"jj\r")
    kt.wait_for(b"Name [")
    kt.type(b"\r")
    assert kt.finish() == 0
    assert b"Sun" in kt.shown.split(SHELL)[1]


BROKEN = f"""
import kicad_terrarium.commands.view as view
def press(*_):
    raise RuntimeError("broken")
enter, view._press = view._press, lambda *all: (press if all[2] == "x" else enter)(*all)
{RUN}
"""


@pytest.mark.parametrize(("key", "code"), [(b"x", 1), (b"\x03", 130), (b"\r", 0)])
def test_no_picture_stays_after_an_error_an_interruption_or_a_copy(browse, key, code):
    kt = browse(code=BROKEN)
    kt.wait_for(DONE)
    kt.type(key)
    if not code:
        kt.wait_for(b"Name [")
        kt.type(b"\r")
    assert kt.finish() == code
    browser, shell = kt.shown.split(SHELL)
    assert kinds(browser) == ["picture", "gone"] and not kinds(shell)


def test_a_picture_is_sent_whole_even_if_somebody_leaves_meanwhile(browse):
    """The terminal reads nothing until kt waits for it in the middle of a large picture."""
    kt = browse(cell=(40, 84))
    kt.wait_for(DONE)
    kt.type(b"k")
    select.select([kt._screen], [], [], 30)
    time.sleep(0.5)
    kt.type(b"\x03")
    assert kt.finish() == 130
    assert kinds(kt.shown) == ["picture", "picture", "gone"]
    assert all(png.endswith(b"IEND\xaeB`\x82") for _keys, png in sent(kt.shown)[:-1])


WITH_JOBS = """
import os, signal, subprocess, sys
signal.signal(signal.SIGTTOU, signal.SIG_IGN)
front = lambda: (os.setpgrp(), os.tcsetpgrp(0, os.getpid()))
kt = subprocess.Popen(sys.argv[1:], preexec_fn=front)
os.waitpid(kt.pid, os.WUNTRACED)
os.tcsetpgrp(0, os.getpgrp())
print("stopped", flush=True)
sys.stdin.readline()
os.tcsetpgrp(0, kt.pid)
os.killpg(kt.pid, signal.SIGCONT)
sys.exit(kt.wait())
"""


@pytest.mark.parametrize("busy", [False, True])
def test_a_picture_comes_back_with_the_browser_after_ctrl_z(browse, busy):
    """A shell for people stops waiting for a program that is stopped. ``sh -c`` doesn't.

    If kt is ``busy`` with sending a large picture, it finishes that before it stops.
    """
    kt = browse(line=shlex.join([sys.executable, "-c", WITH_JOBS]) + " {}", cell=(40, 84))
    kt.wait_for(DONE)
    if busy:
        kt.type(b"k")
        select.select([kt._screen], [], [], 30)
        time.sleep(0.5)
    kt.type(b"\x1a")
    kt.wait_for(b"stopped")
    kt.type(b"\n")
    kt.wait_for(DONE, 3 if busy else 2)
    kt.type(b"q")
    assert kt.finish() == 0
    before, after = kt.shown.split(b"stopped")
    assert (kinds(before), kinds(after)) == (["picture"] * (1 + busy), ["picture", "gone"])


def test_a_picture_follows_the_window_and_its_font(browse):
    kt = browse()
    kt.wait_for(DONE)
    for number, (columns, cell) in enumerate(((90, (9, 19)), (90, (18, 38)), (50, (18, 38))), 2):
        kt.resize(columns, cell)
        kt.wait_for(DONE, number)
    *pictures, (last, _data) = sent(kt.shown)
    assert last["a"] == "d"
    sizes = [
        tuple(
            size // int(keys[side])
            for size, side in zip(struct.unpack(">II", png[16:24]), "cr", strict=True)
        )
        for keys, png in pictures
    ]
    assert sizes == [(9, 19), (9, 19), (18, 38)]
    kt.type(b"q")
    assert kt.finish() == 0


@pytest.mark.parametrize(
    "more",
    [{"cell": (0, 0)}, {"extra": {"NO_COLOR": "1"}}, {"extra": {"TMUX": "/tmp/tmux,1,0"}}],
    ids=["no pictures", "no colors", "tmux"],
)
def test_other_terminals_get_the_drawing_in_characters(browse, more):
    kt = browse(**more)
    kt.wait_for(b"SDA")
    kt.type(b"q")
    assert kt.finish() == 0
    assert not kinds(kt.shown) and DONE not in kt.shown
    assert "────".encode() in kt.shown and "│".encode() in kt.shown


@pytest.mark.skipif(sys.platform == "win32", reason="kt browse doesn't run on Windows")
def test_the_text_comes_first_and_nothing_is_sent_twice(capsysbinary, monkeypatch):
    monkeypatch.setattr("kicad_terrarium.terminal._window", lambda: (24, 80, 720, 456))
    pictures, canvas = Pictures(CellSize(9, 19), Theme.LIGHT), Canvas(6, 3)
    canvas.strokes.append(Stroke(((1, 1.5), (5, 1.5)), 1))

    def shows(backdrop):
        pictures.show(backdrop, lambda: print("text", end="", flush=True))
        return capsysbinary.readouterr().out

    assert shows(None) == b""
    out = shows(Backdrop(canvas, 10, 4))
    assert out.startswith(b"\x1b[?2026htext\x1b7\x1b[6;11H\x1b_G") and out.endswith(b"\x1b8" + DONE)
    assert shows(Backdrop(canvas, 10, 4)) == b""
    assert kinds(shows(Backdrop(canvas, 11, 4))) == ["picture"]
    pictures.forget()
    assert kinds(shows(Backdrop(canvas, 11, 4))) == ["picture"]
    assert kinds(shows(None)) == ["gone"] and shows(None) == b""


@pytest.mark.parametrize(
    ("number", "color"),
    [
        (16, (0, 0, 0)),
        (65, (95, 135, 95)),
        (130, (175, 95, 0)),
        (179, (215, 175, 95)),
        (231, (255, 255, 255)),
        (232, (8, 8, 8)),
        (255, (238, 238, 238)),
    ],
)
def test_the_colors_are_the_ones_of_the_terminal(number, color):
    assert _rgb(number) == color

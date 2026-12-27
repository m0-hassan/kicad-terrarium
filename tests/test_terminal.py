"""kt asks the terminal that it runs in. The ones here answer as people's terminals do."""

import shlex
import subprocess
import sys

import pytest

from kicad_terrarium.core.picture import CellSize
from kicad_terrarium.terminal import cell_size

KIND = b"\x1b[?62;22c"
QUESTION = b"\x1b]11;?"
GREY, DIM = b"\x1b[38;5;242m", b"\x1b[2m"
RUN = "from kicad_terrarium.cli import app; app(prog_name='kt')"
HELP = [sys.executable, "-c", RUN, "--help"]
KT = shlex.join(HELP)


def with_other(name: str, value: str) -> list[str]:
    """kt's help, with something in its terminal module changed."""
    return [
        sys.executable,
        "-c",
        f"import kicad_terrarium.terminal as terminal; terminal.{name} = {value}; {RUN}",
        "--help",
    ]


@pytest.mark.parametrize(
    ("background", "quiet"),
    [
        (b"rgb:fbfb/f1f1/c7c7\x1b\\", GREY),
        (b"rgb:ff/ff/ff\x07", GREY),
        (b"rgba:ffff/ffff/ffff/8000\x1b\\", GREY),
        (b"rgb:2828/2828/2828\x1b\\", DIM),
        (b"rgb:0000/0000/0000\x07", DIM),
    ],
)
def test_the_colors_suit_the_background_of_the_terminal(tmp_path, terminal, background, quiet):
    kt = terminal(HELP, tmp_path, {}, answer=b"\x1b]11;" + background + KIND)
    assert kt.finish() == 0
    assert quiet in kt.shown and not (GREY in kt.shown and DIM in kt.shown)


@pytest.mark.parametrize(("named", "quiet"), [("0;15", GREY), ("15;0", DIM), ("7;8", DIM)])
def test_nobody_waits_for_a_terminal_that_only_says_its_kind(tmp_path, terminal, named, quiet):
    kt = terminal(with_other("_PATIENCE", "60"), tmp_path, {"COLORFGBG": named})
    assert kt.finish() == 0
    assert QUESTION in kt.shown and quiet in kt.shown


def test_a_terminal_that_says_nothing_counts_as_dark(tmp_path, terminal):
    kt = terminal(with_other("_PATIENCE", "0.1"), tmp_path, {}, answer=b"")
    assert kt.finish() == 0
    assert QUESTION in kt.shown and DIM in kt.shown


def test_kt_goes_on_when_another_program_takes_the_answer(tmp_path, terminal):
    faster = with_other("_has_input", "lambda _terminal, seconds: seconds > 0")
    kt = terminal(faster, tmp_path, {}, answer=b"")
    assert kt.finish() == 0
    assert QUESTION in kt.shown and DIM in kt.shown


def test_a_command_that_is_typed_early_still_reaches_the_shell(tmp_path, terminal):
    shell = terminal(["/bin/sh", "-c", f'{KT}; read line; echo "got $line"'], tmp_path, {})
    shell.type(b"kt verify\n")
    assert shell.finish() == 0
    assert QUESTION not in shell.shown and b"got kt verify" in shell.shown


@pytest.mark.parametrize("light", [b"", b"\x1b]11;rgb:ff/ff/ff\x07"])
def test_a_command_that_is_typed_during_the_question_still_reaches_the_shell(
    tmp_path, terminal, light
):
    put_back = "import fcntl, termios; fcntl.ioctl(0, termios.TIOCSTI, b'x')"
    if terminal([sys.executable, "-c", put_back], tmp_path, {}).finish():
        pytest.skip("this system doesn't let a program put keys back")
    line = f'{KT}; read line; echo "got $line."'
    shell = terminal(
        ["/bin/sh", "-c", line], tmp_path, {}, answer=b"kt " + light + b"seal\n" + KIND
    )
    assert shell.finish() == 0
    assert QUESTION in shell.shown and b"got kt seal." in shell.shown
    assert (GREY if light else DIM) in shell.shown


@pytest.mark.parametrize("part", [b"\x1b]11;rgb:ff/f", b"\x1b]11;rgb:ff/ff/ff\x1b", b"\x1b[?62;2"])
def test_half_an_answer_does_not_end_up_in_the_shell(tmp_path, terminal, part):
    hasty = shlex.join(with_other("_PATIENCE", "0.3"))
    line = f'{hasty}; read line; echo "got $line."'
    shell = terminal(["/bin/sh", "-c", line], tmp_path, {}, answer=part)
    shell.wait_for(b"kt seal --help")
    shell.type(b"ls\n")
    assert shell.finish() == 0 and b"got ls." in shell.shown


ANOTHER_KT = """
import fcntl, os, subprocess
terminal = os.open(os.ttyname(0), os.O_RDWR)
fcntl.flock(terminal, fcntl.LOCK_EX)
subprocess.run({})
"""


@pytest.mark.parametrize(
    "line",
    [
        "set -m; {} & wait $!",
        "stty -icanon; {}",
        shlex.join([sys.executable, "-c", ANOTHER_KT.format(HELP)])
        .replace("{", "{{")
        .replace("}", "}}"),
    ],
    ids=["background", "other program", "two at once"],
)
def test_kt_leaves_a_terminal_alone_that_is_not_its_own_now(tmp_path, terminal, line):
    shell = terminal(["/bin/sh", "-c", line.format(KT)], tmp_path, {})
    assert shell.finish() == 0
    assert b"kt seal --help" in shell.shown and QUESTION not in shell.shown


@pytest.mark.parametrize(
    "extra",
    [
        {"TERM": "screen"},
        {"TERM": "screen.xterm-256color"},
        {"TERM": "screen-256color", "STY": "7.board"},
        {"TERM": "linux"},
        {"TERM": "eterm-color"},
    ],
)
def test_kt_does_not_ask_where_the_answer_would_end_up_in_the_shell(tmp_path, terminal, extra):
    kt = terminal(HELP, tmp_path, extra)
    assert kt.finish() == 0
    assert QUESTION not in kt.shown and DIM in kt.shown


SWITCHED_MEANWHILE = """
import termios, tty
real = termios.tcgetattr
def interrupted(terminal):
    termios.tcgetattr, before = real, real(terminal)
    tty.setcbreak(terminal)
    return before
termios.tcgetattr = interrupted
"""


@pytest.mark.parametrize("meanwhile", ["", SWITCHED_MEANWHILE], ids=["quiet", "switched"])
def test_the_terminal_works_as_before_after_the_question(tmp_path, terminal, meanwhile):
    """With ``pendin`` macOS notes that it has to look at early keys again."""
    kt = shlex.join([sys.executable, "-c", f"{meanwhile}\n{RUN}", "--help"])
    line = f"stty -a > before; {kt}; stty -a > after"
    shell = terminal(["/bin/sh", "-c", line], tmp_path, {})
    assert shell.finish() == 0 and QUESTION in shell.shown
    before, after = ((tmp_path / name).read_text() for name in ("before", "after"))
    assert "icanon" in before and before.replace("-pendin", "pendin") == after


def test_the_opening_works_without_an_input(tmp_path, terminal):
    line = f"{shlex.join([sys.executable, '-c', RUN])} <&-"
    shell = terminal(["/bin/sh", "-c", line], tmp_path, {})
    assert shell.finish() == 0
    assert b"kt --help" in shell.shown and b"Traceback" not in shell.shown


@pytest.mark.parametrize("option", ["--theme=light", "--theme=dark", "--color=never"])
def test_kt_does_not_ask_what_it_has_been_told(tmp_path, terminal, option):
    kt = terminal([*HELP[:-1], option, "--help"], tmp_path, {})
    assert kt.finish() == 0 and QUESTION not in kt.shown
    assert (GREY in kt.shown, DIM in kt.shown) == ("light" in option, "dark" in option)


def asks(*lines: str) -> list[str]:
    """A program that asks for pictures and says what it has found."""
    ask = "from kicad_terrarium.terminal import *; import kicad_terrarium.terminal as terminal"
    return [sys.executable, "-c", "; ".join([ask, *lines, "print(ask_for_pictures())"])]


@pytest.mark.parametrize("cell", [(9, 19), (18, 38)])
def test_a_terminal_with_pictures_says_so_and_how_large_its_characters_are(
    tmp_path, terminal, cell
):
    kt = terminal(asks("terminal._PATIENCE = 60"), tmp_path, {}, cell=cell)
    assert kt.finish() == 0
    assert f"CellSize(width={cell[0]}, height={cell[1]})".encode() in kt.shown


@pytest.mark.parametrize(
    "answer",
    [KIND, b"\x1b_Gi=1;ENOTSUPPORTED:no\x1b\\" + KIND, b"\x1b_Gi=1;OK\x1b\\" + KIND],
    ids=["only its kind", "an error", "no size"],
)
def test_without_pictures_or_a_size_there_is_nothing_to_show(tmp_path, terminal, answer):
    kt = terminal(asks("terminal._PATIENCE = 60"), tmp_path, {}, answer=answer)
    assert kt.finish() == 0
    question, _, found = kt.shown.partition(b"\r\x1b[K")
    assert b"a=q" in question and found.endswith(b"None\r\n")


@pytest.mark.parametrize(
    "extra", [{"TMUX": "/tmp/tmux,1,0"}, {"TERM": "tmux-256color"}, {"TERM": "screen-256color"}]
)
def test_a_terminal_in_a_terminal_is_not_asked_for_pictures(tmp_path, terminal, extra):
    kt = terminal(asks(), tmp_path, extra, cell=(9, 19))
    assert kt.finish() == 0
    assert kt.shown == b"None\r\n"


def test_a_terminal_that_says_nothing_is_asked_only_once(tmp_path, terminal):
    first = asks("terminal._PATIENCE = 0.1", "has_light_background()")
    kt = terminal(first, tmp_path, {}, answer=b"")
    assert kt.finish() == 0
    assert QUESTION in kt.shown and b"a=q" not in kt.shown


@pytest.mark.parametrize(
    ("window", "before", "now"),
    [
        ((24, 80, 725, 460), None, (9, 19)),
        ((8, 40, 375, 167), (9, 19), (9, 19)),
        ((24, 80, 1440, 912), (9, 19), (18, 38)),
        ((48, 160, 1450, 920), (18, 38), (9, 19)),
        ((24, 80, 640, 384), (9, 19), (8, 16)),
        ((24, 80, 0, 0), (9, 19), (9, 19)),
        ((0, 0, 0, 0), None, None),
    ],
    ids=["larger window", "a rest", "larger font", "smaller font", "a pixel less", "0", "nothing"],
)
def test_the_size_of_a_character_follows_the_font(monkeypatch, window, before, now):
    monkeypatch.setattr("kicad_terrarium.terminal._window", lambda: window)
    found = cell_size(CellSize(*before) if before else None)
    assert found == (CellSize(*now) if now else None)


def test_the_shape_of_a_character_is_compared_with_the_usual_one():
    assert [CellSize(10, high).tall for high in (18, 20, 25)] == [0.9, 1.0, 1.25]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such streams")
@pytest.mark.parametrize(
    ("command", "closed", "code", "words"),
    [
        ("browse", 0, 2, b"needs an interactive"),
        ("init", 0, 2, b"needs --vault"),
        ("scan", 1, 2, b"no KiCad project"),
        ("--help", 1, 0, b""),
        ("scan", 2, 2, b""),
    ],
)
def test_kt_works_without_one_of_its_streams(tmp_path, command, closed, code, words):
    """A program that starts kt can have closed them."""
    run = f"from kicad_terrarium.cli import app; app(prog_name='kt', args=[{command!r}])"
    line = f"{shlex.join([sys.executable, '-c', run])} {closed}>&-"
    done = subprocess.run(["sh", "-c", line], cwd=tmp_path, capture_output=True)
    assert done.returncode == code and words in done.stderr
    assert b"Traceback" not in done.stderr

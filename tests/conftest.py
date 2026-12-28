"""Keep the tests away from the developer's own KiCad and Terrarium settings.

kt works out where its own config is when it is imported, so this has to run before
any test module does. Windows has other variables than ``HOME`` for the user's folders.
``kicad-cli`` ignores ``HOME`` on macOS. It re-saves its settings when it starts and makes
folders in the user's documents, which is why it needs two variables of its own. KiCad's
libraries are left out, so results don't depend on what is installed.
"""

import atexit
import json
import os
import re
import select
import shutil
import signal
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

_SCRATCH = Path(tempfile.mkdtemp(prefix="kt-tests-"))
atexit.register(shutil.rmtree, _SCRATCH, ignore_errors=True)

(_SCRATCH / "kicad-config").mkdir()
os.environ["HOME"] = os.environ["USERPROFILE"] = str(_SCRATCH)
os.environ["APPDATA"] = str(_SCRATCH / "AppData/Roaming")
os.environ["KICAD_CONFIG_HOME"] = str(_SCRATCH / "kicad-config")
os.environ["KICAD_TERRARIUM_SHARE"] = str(_SCRATCH / "share")
os.environ["KICAD_DOCUMENTS_HOME"] = str(_SCRATCH / "documents")
for _name in (
    "XDG_CONFIG_HOME",
    "KICAD_TERRARIUM_CONFIG",
    "KICAD_TERRARIUM_KICAD",
    "COLORFGBG",
    "NO_COLOR",
    "STY",
):
    os.environ.pop(_name, None)


def as_kicad_writes(path: object) -> str:
    """A path in a KiCad file has forward slashes, on Windows too."""
    return path.as_posix() if isinstance(path, Path) else str(path)


class Workspace:
    """A KiCad project plus the libraries of the machine it is on.

    The machine's own table is written where kt looks for it, so tests go
    through the same lookup as a real run.
    """

    def __init__(self, base: Path) -> None:
        self.settings = Path(os.environ["KICAD_CONFIG_HOME"]) / "10.0"
        assert self.settings.is_relative_to(base)
        self.machine = base / "machine"
        self.project = base / "project"
        for folder in (self.settings, self.machine, self.project / "library"):
            folder.mkdir(parents=True)
        self.root = self.project / "board.kicad_sch"
        self.board = self.project / "board.kicad_pcb"
        (self.project / "board.kicad_pro").write_text("{}")
        self.sheet()

    def library(self, path: Path, *symbols: str, version: str = "20251024") -> Path:
        """A symbol library file. A bare name stands for a minimal symbol."""
        blocks = [
            item if item.startswith("(") else f'(symbol "{item}" (property "Value" "x"))'
            for item in symbols
        ]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"(kicad_symbol_lib (version {version})\n" + "\n".join(blocks) + "\n)\n")
        return path

    def footprint(self, folder: Path, name: str, body: str = "") -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.kicad_mod"
        path.write_text(f'(footprint "{name}" {body})\n')
        return path

    def table(self, *rows: tuple[str, object, str], kind: str = "sym", where: str = "project"):
        """Write one table; each row is (nickname, path, extra fields)."""
        folder = self.project if where == "project" else self.settings
        lines = [
            f'\t(lib (name "{name}")(type "KiCad")(uri "{uri}")(options ""){extra})'
            for name, uri, extra in (
                (name, as_kicad_writes(uri), extra) for name, uri, extra in rows
            )
        ]
        table = folder / f"{kind}-lib-table"
        table.write_text(
            f"({kind}_lib_table\n\t(version 7)\n" + "".join(f"{x}\n" for x in lines) + ")\n"
        )
        return table

    def sheet(self, *symbols: str, footprint: str = "", extra: str = "", path: Path | None = None):
        """A schematic with one placement and one cached copy per symbol ID."""
        cached = "".join(f'\t\t(symbol "{item}")\n' for item in dict.fromkeys(symbols))
        placed = "".join(
            f'\t(symbol (lib_id "{item}") (property "Reference" "U{index}")'
            f' (property "Footprint" "{footprint}"))\n'
            for index, item in enumerate(symbols, 1)
        )
        target = path or self.root
        target.write_text(
            f"(kicad_sch\n\t(version 20250114)\n\t(lib_symbols\n{cached}\t)\n{placed}{extra})\n"
        )
        return target

    def list_sheets(self, *names: str) -> None:
        """Let the project file say which sheets KiCad opens first."""
        sheets = {"top_level_sheets": [{"filename": name} for name in names]}
        self.root.with_suffix(".kicad_pro").write_text(json.dumps({"schematic": sheets}))

    def snapshot(self) -> dict[str, bytes]:
        """Every project file, to prove that a refusal changed nothing."""
        return {
            path.relative_to(self.project).as_posix(): path.read_bytes()
            for path in sorted(self.project.rglob("*"))
            if path.is_file()
        }


class Terminal:
    """kt in a real terminal, for what only shows there.

    Ctrl-C works in it even if the tests run in the background, where a shell switches it off.
    ``answer`` is what the terminal says when a program asks what kind it is. If its characters
    have a size in pixels as their ``cell``, it can also show pictures and says so.
    """

    def __init__(
        self,
        command: list[str],
        folder: Path,
        environment: Mapping[str, str],
        columns: int = 80,
        answer: bytes = b"\x1b[?62;22c",
        cell: tuple[int, int] = (0, 0),
    ) -> None:
        import pty

        self.shown, self._answer, self._limit = b"", answer, time.monotonic() + 20
        self._cell, self._answered = cell, 0
        self._child, self._screen = pty.fork()
        if self._child == 0:
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            os.chdir(folder)
            os.execve(command[0], command, {**os.environ, "TERM": "xterm-256color", **environment})
        self.resize(columns, cell)

    def resize(self, columns: int, cell: tuple[int, int]) -> None:
        """Give the window so many columns and its font another size."""
        import fcntl
        import struct
        import termios

        size = struct.pack("HHHH", 24, columns, columns * cell[0], 24 * cell[1])
        fcntl.ioctl(self._screen, termios.TIOCSWINSZ, size)

    def _read(self) -> bool:
        """Take what the terminal shows next. False when the program has ended."""
        assert time.monotonic() < self._limit, self.shown[-500:]
        if not select.select([self._screen], [], [], 0.2)[0]:
            return True
        try:
            piece = os.read(self._screen, 65536)
        except OSError:
            return False
        self.shown += piece
        for question in self.shown.split(b"\x1b[c")[self._answered : -1]:
            self._answered += 1
            if self._cell[0] and b"a=q" in question:
                self.type(b"\x1b_Gi=1;OK\x1b\\\x1b[6;%d;%dt" % self._cell[::-1])
            self.type(self._answer)
        return bool(piece)

    def wait_for(self, text: bytes, times: int = 1) -> None:
        while self.shown.count(text) < times and self._read():
            pass
        assert self.shown.count(text) >= times

    def type(self, keys: bytes) -> None:
        os.write(self._screen, keys)

    def end(self) -> None:
        """End the program from outside, as ``kill`` does."""
        os.kill(self._child, signal.SIGTERM)

    def finish(self) -> int:
        """The exit code. On macOS a program only ends once everything it wrote was read."""
        while self._read():
            pass
        _child, status = os.waitpid(self._child, 0)
        os.close(self._screen)
        return os.waitstatus_to_exitcode(status)


def name_part_here(sheet: Path, shown: str, name: str) -> None:
    """The root sheet calls a part ``name``. Its field has what another project calls it."""
    text = re.sub(r"\(version \d+\)", r'\g<0> (uuid "root")', sheet.read_text(), count=1)
    field = f'(property "Reference" "{shown}"'
    assert text.count(field) == 1
    here = f'(instances (project "board" (path "/root" (reference "{name}") (unit 1)))) '
    sheet.write_text(text.replace(field, here + field))


@pytest.fixture(autouse=True)
def new_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts like a new run of kt, whatever the test before it or the shell did."""
    from kicad_terrarium.commands.common import runtime
    from kicad_terrarium.terminal import _heard

    runtime.json_command = runtime.console = runtime.error_console = None
    _heard.clear()
    monkeypatch.setenv("TERM", "xterm-256color")


@pytest.fixture(autouse=True)
def no_kicad_program(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the tests with the real KiCad start its program, so the others are fast everywhere."""
    from kicad_terrarium.core import netlist

    if request.module.__name__.rpartition(".")[2] != "test_kicad_cli":
        monkeypatch.setattr(netlist, "kicad_program", lambda: None)


@pytest.fixture
def terminal() -> Callable[..., Terminal]:
    if sys.platform == "win32":
        pytest.skip("Windows has no pseudo-terminals")
    return Terminal


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "settings"))
    return Workspace(tmp_path)

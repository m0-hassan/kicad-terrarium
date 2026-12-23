"""Keep the tests away from the developer's own KiCad and Terrarium settings.

kt works out where its own config is when it is imported, so this has to run before
any test module does. ``kicad-cli`` ignores ``HOME`` on macOS and re-saves its
settings when it starts, which is why it needs ``KICAD_CONFIG_HOME`` as well. KiCad's
own libraries are left out, so results don't depend on what is installed.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

_SCRATCH = Path(tempfile.mkdtemp(prefix="kt-tests-"))
atexit.register(shutil.rmtree, _SCRATCH, ignore_errors=True)

(_SCRATCH / "kicad-config").mkdir()
os.environ["HOME"] = str(_SCRATCH)
os.environ["KICAD_CONFIG_HOME"] = str(_SCRATCH / "kicad-config")
os.environ["KICAD_TERRARIUM_SHARE"] = str(_SCRATCH / "share")
for _name in (
    "XDG_CONFIG_HOME",
    "KICAD_TERRARIUM_CONFIG",
    "KICAD_TERRARIUM_KICAD",
    "KICAD_DOCUMENTS_HOME",
):
    os.environ.pop(_name, None)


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
            for name, uri, extra in rows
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
        target.write_text(f"(kicad_sch\n\t(lib_symbols\n{cached}\t)\n{placed}{extra})\n")
        return target

    def snapshot(self) -> dict[str, bytes]:
        """Every project file, to prove that a refusal changed nothing."""
        return {
            str(path.relative_to(self.project)): path.read_bytes()
            for path in sorted(self.project.rglob("*"))
            if path.is_file()
        }


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "settings"))
    return Workspace(tmp_path)

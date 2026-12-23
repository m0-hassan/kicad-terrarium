"""Sealed projects, checked by KiCad itself.

``kicad-cli`` exits with 0 even when it reports missing libraries, so these tests read
its reports. Without KiCad they are skipped, unless ``KT_TEST_KICAD`` names the version
that has to be there.
"""

import json
import os
import shutil
import subprocess
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from kicad_terrarium.core.extract import extends_closure, symbol_blocks
from kicad_terrarium.core.fingerprints import footprint_fingerprint, symbol_fingerprint
from kicad_terrarium.core.footprints import board_footprints, placed_reference, read_board
from kicad_terrarium.core.sexpr import apply_replacements
from kicad_terrarium.core.stock import stock_libraries
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import WorkflowError, plan_seal

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLE = Path(__file__).parents[1] / "examples/borrowed-parts"
MACOS_CLI = Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")


class Kicad:
    def __init__(self, executable: str, out: Path) -> None:
        self.executable = executable
        self.out = out

    @property
    def share(self) -> Path:
        """Where this KiCad has its own libraries."""
        near = Path(self.executable).resolve().parents[1]
        return near / ("SharedSupport" if near.name == "Contents" else "share/kicad")

    def run(self, *arguments: object) -> str:
        return subprocess.run(
            [self.executable, *map(str, arguments)], check=True, capture_output=True, text=True
        ).stdout

    def save_again(self, folder: Path) -> None:
        """Rewrite every file in this KiCad's own format, as its editors do on saving."""
        for kind, files in (
            ("sch", folder.rglob("*.kicad_sch")),
            ("pcb", folder.rglob("*.kicad_pcb")),
            ("sym", folder.rglob("*.kicad_sym")),
            ("fp", folder.rglob("*.pretty")),
        ):
            for file in list(files):
                self.run(kind, "upgrade", "--force", file)

    def report(self, *arguments: object) -> set[str]:
        """The kinds of problem one ERC or DRC run reports, whatever their severity."""
        target = self.out / "report.json"
        target.unlink(missing_ok=True)
        options = ("--format", "json", "--severity-all", "-o", target)
        self.run(*arguments[:-1], *options, arguments[-1])
        report = json.loads(target.read_text())
        found = [*report.get("violations", []), *report.get("schematic_parity", [])]
        for sheet in report.get("sheets", []):
            found += sheet["violations"]
        return {item["type"] for item in found}

    def problems(self, project: Path) -> set[str]:
        return self.report("sch", "erc", project / "board.kicad_sch") | self.report(
            "pcb", "drc", "--schematic-parity", project / "board.kicad_pcb"
        )

    def nets(self, project: Path) -> dict[str, set[tuple[str, str]]]:
        target = self.out / "nets.xml"
        sheet = project / "board.kicad_sch"
        self.run("sch", "export", "netlist", "--format", "kicadxml", "-o", target, sheet)
        return {
            net.attrib["name"]: {(n.attrib["ref"], n.attrib["pin"]) for n in net.iter("node")}
            for net in ElementTree.parse(target).getroot().iter("net")
        }


@pytest.fixture
def kicad(tmp_path):
    wanted = os.environ.get("KT_TEST_KICAD")
    executable = shutil.which("kicad-cli") or (str(MACOS_CLI) if MACOS_CLI.is_file() else "")
    if not executable:
        assert not wanted, f"KiCad {wanted} is required, but there is no kicad-cli"
        pytest.skip("KiCad CLI is not installed")
    out = tmp_path / "reports"
    out.mkdir()
    cli = Kicad(executable, out)
    version = cli.run("version").strip()
    if wanted:
        assert version == wanted
    elif not version.startswith(("10.", "11.")):
        pytest.skip("kt supports KiCad 10 and 11")
    return cli


@pytest.fixture
def wired(tmp_path):
    """Two resistors that share two nets, with every library outside the project."""
    example = tmp_path / "borrowed-parts"
    shutil.copytree(EXAMPLE, example)
    return example / "project"


@pytest.mark.parametrize("saved_again", [False, True])
def test_kicad_finds_everything_in_a_sealed_project_on_its_own(kicad, wired, tmp_path, saved_again):
    if saved_again:
        kicad.save_again(wired.parent)
    root = wired / "board.kicad_sch"
    nets = kicad.nets(wired)
    connected = {name: pads for name, pads in nets.items() if len(pads) == 2}
    assert connected == {
        "/UPPER": {("R1", "1"), ("R2", "1")},
        "/LOWER": {("R1", "2"), ("R2", "2")},
    }
    before = kicad.problems(wired)

    plan_seal(root).plan.apply()
    shutil.rmtree(wired.parent / "parts")
    moved = wired.rename(tmp_path / "elsewhere")

    assert verify_project(moved / "board.kicad_sch").ok
    assert plan_seal(moved / "board.kicad_sch").plan.changes == []
    assert kicad.nets(moved) == nets
    assert kicad.problems(moved) == before
    assert not {name for name in before if name.startswith(("lib_", "footprint_link"))}


@pytest.mark.parametrize(
    ("lost", "reported"),
    [("*.kicad_sym", "lib_symbol_issues"), ("*.kicad_mod", "lib_footprint_issues")],
)
def test_kicad_and_verify_both_notice_a_lost_source(kicad, wired, lost, reported):
    root = wired / "board.kicad_sch"
    plan_seal(root).plan.apply()
    [file] = (wired / "library").rglob(lost)
    file.unlink()
    assert reported in kicad.problems(wired)
    assert not verify_project(root).ok


def test_sealing_a_pin_map_would_swap_pads_so_it_is_refused(kicad, tmp_path):
    if kicad.run("version").startswith("10."):
        pytest.skip("pin maps are new in KiCad 11")
    shutil.copytree(FIXTURES / "kicad11/mapped", tmp_path / "mapped")
    project = tmp_path / "mapped/project"
    root = project / "board.kicad_sch"
    mapped = kicad.nets(project)
    assert mapped["/UPPER"] == {("R1", "2"), ("R2", "2")}
    with pytest.raises(WorkflowError, match="pin map"):
        plan_seal(root)

    placed, renamed = '"Footprint" "Parts:', '"Footprint" "Terrarium__Parts:'
    text = root.read_text()
    assert text.count(placed) == 2
    root.write_text(text.replace(placed, renamed))
    assert kicad.nets(project)["/UPPER"] == {("R1", "1"), ("R2", "1")}


def test_kicad_accepts_a_footprint_that_only_the_board_uses(kicad, tmp_path):
    project = tmp_path / "project"
    source = tmp_path / "external/Fixture.pretty"
    shutil.copytree(FIXTURES / "kicad10/project", project)
    shutil.copytree(FIXTURES / "kicad10/source/Fixture.pretty", source)
    (project / "fp-lib-table").write_text(
        f'(fp_lib_table (lib (name "Fixture")(type "KiCad")(uri "{source}")))'
    )
    root = project / "board.kicad_sch"
    before = kicad.problems(project)

    plan_seal(root).plan.apply()
    shutil.rmtree(source)

    sealed = project / "library/terrarium/footprints/Fixture.pretty"
    assert "Terrarium__Fixture:Widget" in (project / "board.kicad_pcb").read_text()
    assert verify_project(root).ok
    assert kicad.problems(project) == before
    drawings = tmp_path / "svg"
    drawings.mkdir()
    kicad.run("fp", "export", "svg", "-o", drawings, sealed)
    assert (drawings / "Widget.svg").is_file()


def test_a_project_can_give_its_own_copies_when_the_libraries_are_gone(kicad, wired):
    root = wired / "board.kicad_sch"
    nets, before = kicad.nets(wired), kicad.problems(wired)
    shutil.rmtree(wired.parent / "parts")
    assert "lib_footprint_issues" in kicad.problems(wired)

    result = plan_seal(root)
    assert all(library.recovered for library in result.libraries) and len(result.libraries) == 2
    result.plan.apply()

    assert verify_project(root).ok
    assert plan_seal(root).plan.changes == []
    assert kicad.nets(wired) == nets
    assert kicad.problems(wired) == before


@pytest.mark.parametrize("reference", ["U1", "U2", "U3", "U4"])
def test_kicad_sees_no_difference_between_a_placement_and_what_kt_makes_of_it(
    kicad, tmp_path, reference
):
    project = tmp_path / "project"
    shutil.copytree(FIXTURES / "kicad10/project", project)
    text = (FIXTURES / "kicad10/placed/board.kicad_pcb").read_text()
    others = [
        (item.start, item.end, "")
        for item in board_footprints(read_board(text))
        if placed_reference(item) != reference
    ]
    assert len(others) == 3
    board = project / "board.kicad_pcb"
    board.write_text(apply_replacements(text, others))
    assert "lib_footprint_issues" in kicad.report("pcb", "drc", board)
    plan_seal(project / "board.kicad_sch").plan.apply()
    assert not {name for name in kicad.report("pcb", "drc", board) if name.startswith("lib_")}


def test_kicads_own_parts_are_still_the_same_after_saving_them(kicad, tmp_path):
    stock = stock_libraries(int(kicad.run("version").partition(".")[0]))
    symbols = Path(shutil.copy(kicad.share / "symbols/Device.kicad_sym", tmp_path))
    footprints = tmp_path / "Package_SO.pretty"
    shutil.copytree(kicad.share / "footprints/Package_SO.pretty", footprints)

    def changed():
        blocks = symbol_blocks(symbols.read_text())
        found = {
            ("symbols", "Device", name): symbol_fingerprint(
                blocks[item] for item in extends_closure({name}, blocks)[0]
            )
            for name in blocks
        }
        for file in footprints.glob("*.kicad_mod"):
            part = "footprints", "Package_SO", file.stem
            found[part] = footprint_fingerprint(file.read_text())
        return {part for part, value in found.items() if value not in stock.fingerprints(*part)}

    assert changed() == set()
    kicad.save_again(tmp_path)
    assert changed() == set()

"""Sealed projects, checked by KiCad itself.

``kicad-cli`` exits with 0 even when it reports missing libraries, so these tests read
its reports. Without KiCad they are skipped, unless ``KT_TEST_KICAD`` names the version
that has to be there.
"""

import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest
from test_formats import (
    READABLE,
    READABLE_BOARDS,
    READABLE_SHEETS,
    UNREADABLE,
    UNREADABLE_BOARDS,
    UNREADABLE_SHEETS,
)

from kicad_terrarium.core.circuit import describe_circuit
from kicad_terrarium.core.extract import extends_closure, symbol_blocks
from kicad_terrarium.core.fingerprints import footprint_fingerprint, symbol_fingerprint
from kicad_terrarium.core.footprints import (
    board_footprints,
    placed_reference,
    read_board,
    read_footprint,
)
from kicad_terrarium.core.library import choose_source
from kicad_terrarium.core.netlist import parse_netlist, read_netlist
from kicad_terrarium.core.project import SheetTree
from kicad_terrarium.core.sexpr import apply_replacements
from kicad_terrarium.core.stock import stock_libraries
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import WorkflowError, plan_pluck, plan_seal, plan_sprout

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

    def missing_models(self, board: Path) -> int:
        """How many of its 3D models the STEP export doesn't find."""
        target = self.out / "board.step"
        target.unlink(missing_ok=True)
        return self.run("pcb", "export", "step", "-o", target, board).count("File not found")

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


@pytest.fixture
def modelled(kicad, wired):
    """The same project, whose part has a default footprint and a 3D model as well."""
    parts, board = wired.parent / "parts", wired / "board.kicad_pcb"
    kicad.run("pcb", "export", "step", "-o", parts / "box.step", board)
    empty = '(property "Footprint" ""'
    for file in (parts / "Parts.kicad_sym", wired / "board.kicad_sch"):
        assert file.read_text().count(empty) == 1
        file.write_text(file.read_text().replace(empty, '(property "Footprint" "Parts:R_0603"'))
    model = '(model "../box.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))'
    module = parts / "Parts.pretty/R_0603.kicad_mod"
    placed = board_footprints(read_board(board.read_text()))
    for file, footprints in ((module, [read_footprint(module.read_text())]), (board, placed)):
        ends = [(item.end - 1, item.end - 1, model) for item in footprints]
        file.write_text(apply_replacements(file.read_text(), ends))
    return wired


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


FOUND = (
    "${KIPRJMOD}/3d/box.step",
    "$KIPRJMOD/3d/box.step",
    "${MINE}/box.step",
    "$(DEEP)/box.step",
    "${KIPRJMOD}/${NAME}/box.step",
    "3d/box.step",
    ".//3d//box.step",
    "3d\\\\box.step",
    "${KIPRJMOD}\\\\3d\\\\box.step",
    "inside.step",
    "../Own.3dshapes/beside.step",
    "${KICADS}/Resistor_SMD.3dshapes/R_0603_1608Metric.step",
    "${KICAD6_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603_1608Metric.step",
    "Resistor_SMD.3dshapes/R_0603_1608Metric.step",
    "Resistor_SMD.3dshapes\\\\R_0603_1608Metric.step",
)
LOST = (
    "${NAME}/box.step",
    "${NOWHERE}/box.step",
    ":MINE:box.step",
    "box.step",
    "../3d/box.step",
    "Resistor_SMD.3dshapes/Mine.step",
    ":KICAD7_3DMODEL_DIR:Resistor_SMD.3dshapes/R_0603_1608Metric.step",
)
VARIABLES = {
    "MINE": "${KIPRJMOD}/3d",
    "BASE": "${KIPRJMOD}",
    "DEEP": "${BASE}/3d",
    "NAME": "3d",
    "KICADS": "${KICAD10_3DMODEL_DIR}",
    "LIBS": "${KIPRJMOD}/library/terrarium",
}


def test_kicad_and_verify_follow_a_path_to_a_3d_model_in_the_same_way(kicad, wired, tmp_path):
    """One footprint for each path. KiCad runs in another folder, so nothing is found by chance.

    KiCad can be installed without its own 3D models. Then it finds none of them.
    """
    project = tmp_path / "models"
    for place in ("3d/box", "libs/Own.pretty/inside", "libs/Own.3dshapes/beside"):
        (project / place).parent.mkdir(parents=True, exist_ok=True)
        kicad.run(
            "pcb", "export", "step", "-o", project / f"{place}.step", wired / "board.kicad_pcb"
        )
    (project / "libs/Own.pretty/Pad.kicad_mod").write_text(
        '(footprint "Pad" (version 20241229) (generator "pcbnew") (layer "F.Cu"))'
    )
    (project / "fp-lib-table").write_text(
        '(fp_lib_table (lib (name "Own")(type "KiCad")(uri "${KIPRJMOD}/libs/Own.pretty")))'
    )
    (project / "board.kicad_pro").write_text(json.dumps({"text_variables": VARIABLES}))
    root, board = project / "board.kicad_sch", project / "board.kicad_pcb"
    root.write_text("(kicad_sch (version 20250114) (lib_symbols))")
    paths = {f"U{number}": path for number, path in enumerate((*FOUND, *LOST), 1)}
    form = """(footprint "Own:Pad" (layer "F.Cu") (at {x} 10) (property "Reference" "{name}")
        (model "{path}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))"""
    placed = [
        form.format(x=10 * number, name=name, path=path)
        for number, (name, path) in enumerate(paths.items(), 1)
    ]
    board.write_text(
        "(kicad_pcb (version 20241229) (general (thickness 1.6))"
        ' (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        + "\n".join(placed)
        + '\n(gr_rect (start 0 0) (end 250 20) (layer "Edge.Cuts")))'
    )

    said = kicad.run("pcb", "export", "step", "-o", tmp_path / "board.step", board)
    lost = set(re.findall(r"Could not add 3D model for (\w+)\.", said))
    reported = [item.message for item in verify_project(root).diagnostics]

    stock = {path for path in FOUND if "R_0603_1608Metric" in path}
    missing = {paths[name] for name in lost}
    assert missing & stock in (set(), stock)
    assert missing - stock == set(LOST)
    assert len(reported) == len(LOST)
    for path in LOST:
        assert any(message.endswith(f": {path}") for message in reported)


def test_kicad_and_kt_can_read_the_same_library_files(kicad, tmp_path):
    loaded = []
    for number, text in enumerate([*READABLE, *UNREADABLE]):
        kind = "fp" if text.startswith("(footprint") else "sym"
        library = tmp_path / f"{number}.kicad_sym"
        if kind == "fp":
            library = tmp_path / f"{number}.pretty"
            library.mkdir()
        (library / "F.kicad_mod" if kind == "fp" else library).write_text(text)
        try:
            kicad.run(kind, "upgrade", "--force", library)
        except subprocess.CalledProcessError:
            continue
        loaded.append(text)
    assert loaded == READABLE


def test_kicad_and_kt_can_open_the_same_sheets(kicad, tmp_path):
    opened = []
    for number, text in enumerate([*READABLE_SHEETS, *UNREADABLE_SHEETS]):
        sheet = tmp_path / f"{number}.kicad_sch"
        sheet.write_text(text)
        try:
            kicad.run("sch", "export", "netlist", "-o", tmp_path / "nets.net", sheet)
        except subprocess.CalledProcessError:
            continue
        opened.append(text)
    assert opened == READABLE_SHEETS


def test_kicad_and_kt_can_open_the_same_boards(kicad, tmp_path):
    eleven = int(kicad.run("version").partition(".")[0]) >= 11
    readable = [text for text in READABLE_BOARDS if "20261031" not in text or eleven]
    opened = []
    for number, text in enumerate([*readable, *UNREADABLE_BOARDS]):
        board = tmp_path / f"{number}.kicad_pcb"
        board.write_text(text)
        try:
            kicad.run("pcb", "upgrade", "--force", board)
        except subprocess.CalledProcessError:
            continue
        opened.append(text)
    assert opened == readable


@pytest.mark.parametrize(
    ("start", "fine"),
    [
        ("${LIBS}/", True),
        ("$(LIBS)/", True),
        ("$KIPRJMOD/library/terrarium/", True),
        ("${NOWHERE}/", False),
        ("library/terrarium/", False),
    ],
)
def test_kicad_and_verify_follow_a_library_table_in_the_same_way(kicad, wired, start, fine):
    root = wired / "board.kicad_sch"
    plan_seal(root).plan.apply()
    settings = json.loads(root.with_suffix(".kicad_pro").read_text())
    root.with_suffix(".kicad_pro").write_text(json.dumps(settings | {"text_variables": VARIABLES}))
    for table in (wired / "sym-lib-table", wired / "fp-lib-table"):
        written = table.read_text()
        assert "${KIPRJMOD}/library/terrarium/" in written
        table.write_text(written.replace("${KIPRJMOD}/library/terrarium/", start))
    lost = {"lib_symbol_issues", "lib_footprint_issues"}
    assert lost & kicad.problems(wired) == (set() if fine else lost)
    assert verify_project(root).ok == fine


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


def test_kicad_compares_the_default_footprint_of_a_symbol_as_well(kicad, modelled):
    root = modelled / "board.kicad_sch"
    before = kicad.problems(modelled)
    plan_seal(root).plan.apply()
    assert kicad.problems(modelled) == before
    assert not {name for name in before if name.startswith("lib_")}

    sheet, new = root.read_text(), '(property "Footprint" "Terrarium__Parts:R_0603"'
    assert sheet.count(new) == 3
    root.write_text(sheet.replace(new, '(property "Footprint" "Parts:R_0603"', 1))
    assert kicad.problems(modelled) == before | {"lib_symbol_mismatch"}


def test_kicad_finds_a_lost_model_that_seal_has_linked_by_its_name(kicad, modelled):
    """Its path comes from another computer, and the file is in a folder with a space."""
    board, parts = modelled / "board.kicad_pcb", modelled.parent / "parts"
    (modelled / "3D Models").mkdir()
    (parts / "box.step").rename(modelled / "3D Models/box.step")
    for file in (board, parts / "Parts.pretty/R_0603.kicad_mod"):
        file.write_text(file.read_text().replace("../box.step", "C:/Users/somebody/box.step"))
    assert kicad.missing_models(board) == 2
    plan_seal(modelled / "board.kicad_sch").plan.apply()
    assert kicad.missing_models(board) == 0


@pytest.mark.parametrize("ending", ["step", "wrl"])
def test_kicad_finds_its_own_model_again_that_kicad_7_wrote_in_another_form(
    kicad, modelled, ending
):
    if not (kicad.share / "3dmodels/Resistor_SMD.3dshapes/R_0603_1608Metric.step").is_file():
        pytest.skip("this KiCad comes without 3D models")
    board, parts = modelled / "board.kicad_pcb", modelled.parent / "parts"
    path = f":KICAD7_3DMODEL_DIR:Resistor_SMD.3dshapes/R_0603_1608Metric.{ending}"
    for file in (board, parts / "Parts.pretty/R_0603.kicad_mod"):
        file.write_text(file.read_text().replace("../box.step", path))
    assert kicad.missing_models(board) == 2
    plan_seal(modelled / "board.kicad_sch").plan.apply()
    assert kicad.missing_models(board) == 0
    assert not (modelled / "library/terrarium/models").exists()


def test_kicad_and_seal_follow_a_folder_named_in_kicads_settings(
    kicad, modelled, monkeypatch, tmp_path
):
    """KiCad 7 wrote such paths. Its later versions still read them."""
    board, parts = modelled / "board.kicad_pcb", modelled.parent / "parts"
    for file in (board, parts / "Parts.pretty/R_0603.kicad_mod"):
        file.write_text(file.read_text().replace("../box.step", ":MINE:box.step"))
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "settings"))
    assert kicad.missing_models(board) == 2
    for version in ("10.0", "11.0"):
        settings = tmp_path / "settings" / version / "kicad_common.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({"environment": {"vars": {"MINE": str(parts)}}}))
    assert kicad.missing_models(board) == 0
    plan_seal(modelled / "board.kicad_sch").plan.apply()
    (parts / "box.step").unlink()
    assert kicad.missing_models(board) == 0


def test_kicad_finds_every_piece_of_a_part_in_the_vault_and_in_the_next_project(
    kicad, modelled, tmp_path
):
    def rename(old, new):
        for file in (project / "board.kicad_sch", board):
            file.write_text(file.read_text().replace(old, new))

    before, vault = kicad.problems(modelled), tmp_path / "vault"
    vault.mkdir()
    parts = modelled.parent / "parts/Parts.kicad_sym"
    plan_sprout(choose_source(parts, "R"), vault).plan.apply()
    project = tmp_path / "next"
    board = project / "board.kicad_pcb"
    shutil.copytree(modelled, project, ignore=shutil.ignore_patterns("*-lib-table"))
    shutil.rmtree(modelled.parent)
    assert kicad.missing_models(board) == 2

    rename("../box.step", "../Parts.3dshapes/box.step")
    assert kicad.missing_models(board) == 2
    for kind, place in (("sym", "Parts.kicad_sym"), ("fp", "Parts.pretty")):
        row = f'(lib (name "Parts")(type "KiCad")(uri "{vault / place}")(options "")(descr ""))'
        (project / f"{kind}-lib-table").write_text(f"({kind}_lib_table (version 7) {row})")
    assert kicad.missing_models(board) == 0
    assert kicad.problems(project) == before

    for table in project.glob("*-lib-table"):
        table.unlink()
    result = plan_pluck(choose_source(vault, "R"), project / "board.kicad_sch")
    result.plan.apply()
    shutil.rmtree(vault)
    rename('"Parts:', '"Terrarium__Parts:')
    rename("../Parts.3dshapes/box.step", result.footprints[0].models[0])
    assert kicad.missing_models(board) == 0
    assert kicad.problems(project) == before
    assert verify_project(project / "board.kicad_sch").ok


@pytest.mark.parametrize("saved_by", ["kicad10", "kicad11"])
@pytest.mark.parametrize("reference", ["U1", "U2", "U3", "U4"])
def test_kicad_sees_no_difference_between_a_placement_and_what_kt_makes_of_it(
    kicad, tmp_path, reference, saved_by
):
    if saved_by == "kicad11" and kicad.run("version").startswith("10."):
        pytest.skip("KiCad 10 can't open a board of KiCad 11")
    project = tmp_path / "project"
    shutil.copytree(FIXTURES / "kicad10/project", project)
    text = (FIXTURES / saved_by / "placed/board.kicad_pcb").read_text()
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


def test_kicad_no_longer_objects_to_holes_that_were_moved_on_the_board(
    kicad, tmp_path, monkeypatch
):
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.share))
    project = tmp_path / "project"
    shutil.copytree(FIXTURES / "kicad10/project", project)
    major = kicad.run("version").partition(".")[0]
    folder = f"${{KICAD{major}_FOOTPRINT_DIR}}/Display.pretty"
    (project / "fp-lib-table").write_text(
        f'(fp_lib_table (lib (name "Display")(type "KiCad")(uri "{folder}")))'
    )
    board, name = project / "board.kicad_pcb", "Adafruit_SSD1306"
    text = board.read_text()
    others = [(item.start, item.end, "") for item in board_footprints(read_board(text))]
    empty = apply_replacements(text, others).rstrip().removesuffix(")")
    text = (kicad.share / f"footprints/Display.pretty/{name}.kicad_mod").read_text()
    module = read_footprint(text)
    drawn = text[text.index("(layer", module.start) : module.end]
    moved = re.sub(r"(np_thru_hole circle\s+\(at \S+ )(\S+)\)", r"\1 1\2)", drawn)
    assert moved != drawn

    def objections(body):
        board.write_text(f'{empty}(footprint "Display:{name}" (at 100 100) {body})')
        return {item for item in kicad.report("pcb", "drc", board) if item.startswith("lib_")}

    assert objections(drawn) == set() and objections(moved) == {"lib_footprint_mismatch"}
    plan_seal(project / "board.kicad_sch").plan.apply()
    assert f'"Terrarium__Display:{name}"' in board.read_text()
    assert not {item for item in kicad.report("pcb", "drc", board) if item.startswith("lib_")}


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


def _tree_of(folder):
    return {file: file.read_bytes() for file in folder.rglob("*") if file.is_file()}


@pytest.mark.parametrize("named", ["sheets/{}", "{}", "../sheets/{}", "../project/sheets/{}"])
def test_the_circuit_is_kicads_and_the_project_stays_as_it_is(kicad, wired, named):
    """KiCad writes a file into a project that it reads, and says nothing of a missing sheet.

    The sheet is in the project, behind a link there, or beside it in the same repository. Its
    path can also lead out of the project and in again.
    """
    beside = named.startswith("../sheets")
    sheets = (wired.parent if beside else wired) / "sheets"
    sheets.mkdir()
    (wired / "board.kicad_sch").rename(sheets / "divider.kicad_sch")
    named = named.format("divider.kicad_sch")
    if beside:
        (wired.parent / ".git").mkdir()
    elif "/" not in named:
        (wired / named).symlink_to("sheets/divider.kicad_sch")
    uuid, child = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
    small = "(effects (font (size 1.27 1.27)))"
    (wired / "board.kicad_sch").write_text(
        f'(kicad_sch (version 20250114) (generator "eeschema") (uuid "{uuid}") (paper "A4")'
        f' (lib_symbols) (sheet (at 20 20) (size 20 20) (uuid "{child}")'
        f' (property "Sheetname" "Divider" (at 20 19 0) {small})'
        f' (property "Sheetfile" "{named}" (at 20 41 0) {small})'
        f' (instances (project "board" (path "/{uuid}" (page "2"))))))'
    )
    before = _tree_of(wired) | _tree_of(sheets)
    report = describe_circuit(wired / "board.kicad_sch")
    assert _tree_of(wired) | _tree_of(sheets) == before
    written = kicad.out / "netlist.xml"
    kicad.run(
        *("sch", "export", "netlist", "--format", "kicadxml", "-o", written),
        wired / "board.kicad_sch",
    )
    assert report.netlist.nets == parse_netlist(written.read_text()).nets
    assert {part.sheet for part in report.netlist.parts.values()} == {"/Divider/"}
    assert [len(pins) for pins in report.netlist.nets.values()] == [2, 2]
    assert report.netlist.findings is not None


def test_kicads_reason_is_passed_on_while_another_kicad_starts(kicad, wired, tmp_path, monkeypatch):
    """The other one's lock file is still empty."""
    locks = tmp_path / "org.kicad.kicad/instances"
    locks.mkdir(parents=True)
    for version in ("10.0", "11.0"):
        (locks / f"kicad-cli-{version}").touch(0o600)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    sheet = wired / "board.kicad_sch"
    with pytest.raises(ValueError, match=r"netlist of board\.kicad_sch: Failed to load schematic"):
        strange = "(kicad_sch (version 20250114) (something))"
        read_netlist(sheet, SheetTree(), {sheet.resolve(): strange})


def test_the_circuit_follows_a_project_file_with_another_name_and_identifier(kicad, wired):
    """``kicad-cli`` takes only the project file with the name of the sheet.

    With another identifier than the sheet's own it loses every net without a name.
    """
    listed, own = "10000000-0000-4000-8000-000000000001", "30000000-0000-4000-8000-000000000003"
    drawn = (wired / "board.kicad_sch").read_text()
    upper = "(at 111.76 97.79 0)"
    assert drawn.count(f'(uuid "{listed}")') == drawn.count(upper) == 1
    drawn = drawn.replace(f'(uuid "{listed}")', f'(uuid "{own}")').replace(upper, "(at 80 80 0)")
    (wired / "board.kicad_sch").unlink()
    (wired / "main.kicad_sch").write_text(drawn)

    def circuit(level):
        project = {
            "schematic": {"top_level_sheets": [{"filename": "main.kicad_sch", "uuid": listed}]},
            "erc": {"rule_severities": {"label_dangling": level}},
        }
        (wired / "board.kicad_pro").write_text(json.dumps(project))
        return describe_circuit(wired / "main.kicad_sch").netlist

    assert {
        name: [f"{reference}.{pin.number}" for reference, pin in places]
        for name, places in circuit("ignore").nets.items()
    } == {"Net-(R1-Pad1)": ["R1.1", "R2.1"], "/LOWER": ["R1.2", "R2.2"]}
    for level in ("ignore", "warning"):
        found = [item.level for item in circuit(level).findings if item.kind == "label_dangling"]
        assert found == [level] * (level != "ignore")

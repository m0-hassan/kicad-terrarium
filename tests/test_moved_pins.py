"""Parts that have other pins or pads in their library now than in the design.

KiCad moves and renames pins of its own symbols from one version to the next. It leaves the
wires where they are when somebody updates such a symbol, so they lose their pins. Pads of
its footprints get other names too.
"""

import json
import os

import pytest
from conftest import name_part_here
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.extract import symbol_blocks
from kicad_terrarium.core.footprints import pad_names, read_footprint
from kicad_terrarium.core.models import Level
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal

PIN = '(pin passive line (at 0 {} 90) (length 1.27) (name "") (number "{}"))'
INSTALLED = 1_778_700_000


def _symbol(*pins, name="R", extends=""):
    """A symbol with these pins, given as (number, height)."""
    if extends:
        return f'(symbol "{name}" (extends "{extends}"))'
    drawn = " ".join(PIN.format(height, number) for number, height in pins)
    return f'(symbol "{name}" (symbol "{name}_1_1" {drawn}))'


KICADS = _symbol((1, 3.81), (2, -3.81))
OLD = _symbol((1, 2.54), (2, -2.54))


def _named(name, text):
    """This symbol under the name that a sheet has for its copy."""
    old = text.split('"')[1]
    units = text.replace(f'"{old}_', f'"{name.rpartition(":")[2]}_')
    return units.replace(f'"{old}"', f'"{name}"', 1)


def _draw(workspace, copies, parts):
    """A sheet with these copies by name, and parts given as (reference, library ID, copy, unit)."""
    kept = " ".join(_named(name, text) for name, text in copies.items())
    placed = " ".join(
        f'(symbol (lib_name "{copy}") (lib_id "{symbol}") {" ".join(unit) or "(unit 1)"}'
        f' (property "Reference" "{reference}") (property "Footprint" ""))'
        for reference, symbol, copy, *unit in parts
    )
    workspace.root.write_text(f"(kicad_sch (version 20260306) (lib_symbols {kept}) {placed})")


@pytest.fixture
def kicad(workspace, monkeypatch):
    """A resistor from an older KiCad, on a computer whose KiCad has its pins elsewhere."""
    share = workspace.machine / "share"
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(share))
    workspace.symbols = workspace.library(share / "symbols/Device.kicad_sym", KICADS)
    for name in ("Connector", "Timer"):
        workspace.library(share / f"symbols/{name}.kicad_sym", "Part")
    for path in share.rglob("*"):
        os.utime(path, (INSTALLED, INSTALLED))
    workspace.table(("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", ""), where="machine")
    _draw(workspace, {"Device:R": OLD}, [("R1", "Device:R", "Device:R")])
    return workspace


def _seal(workspace, level=Level.SEALED):
    result = plan_seal(workspace.root, level)
    result.plan.apply()
    return result


def _copies(workspace, library="Device"):
    return symbol_blocks((workspace.project / f"library/terrarium/{library}.kicad_sym").read_text())


def _found(workspace, level=Level.PORTABLE):
    findings = audit_project(workspace.root, level).findings
    return [item for item in findings if item.code == "symbol-changed"]


def test_an_archive_keeps_the_pins_that_the_design_was_drawn_with(kicad):
    [library] = _seal(kicad).libraries
    assert (library.different, library.recovered) == (("Device:R",), ())
    assert _copies(kicad) == {"R": OLD}
    assert "(hidden)" in (kicad.project / "sym-lib-table").read_text()
    assert verify_project(kicad.root, Level.SEALED).diagnostics == []
    assert _found(kicad, Level.SEALED) == []
    before = kicad.snapshot()
    [again] = _seal(kicad).libraries
    assert again.different == () and kicad.snapshot() == before


def test_the_default_leaves_the_part_to_kicad_and_audit_warns(kicad):
    assert plan_seal(kicad.root, Level.PORTABLE).left_out["symbols"] == ["Device"]
    [finding] = _found(kicad)
    assert (finding.level, finding.path) == ("warning", kicad.root)
    assert finding.message == (
        "R1: pins 1 and 2 of R are at another place in KiCad's library, so an update could "
        "disconnect them; kt seal --level sealed keeps the design's version"
    )
    [finding] = _found(kicad, Level.SEALED)
    assert finding.message.endswith("so an update could disconnect them")
    name_part_here(kicad.root, "R1", "R5")
    assert _found(kicad)[0].message.startswith("R5: pins 1 and 2 of R are at another place")
    assert CliRunner().invoke(app, ["audit", str(kicad.root)]).exit_code == 1


@pytest.mark.parametrize(
    ("lines", "keeps_it"),
    [
        (["(xy 0 -2.54) (xy 0 -3.81)"], True),
        (["(xy 0 -2.54) (xy 5 -2.54)"], False),
        (["(xy 0 -2.54) (xy 5 -2.54)", "(xy 5 -2.54) (xy 0 -3.81)"], True),
        (["(xy 0 -2.54) (xy 5 -2.54)", "(xy 6 -2.54) (xy 0 -3.81)"], False),
    ],
)
def test_a_pin_that_moves_along_its_wire_loses_nothing(kicad, lines, keeps_it):
    """A longer pin often ends where the wire leads to, so KiCad joins the two again."""
    text = kicad.root.read_text().rstrip().removesuffix(")")
    placed = text.replace('(lib_id "Device:R")', '(lib_id "Device:R") (at 0 0 0)')
    wires = " ".join(f"(wire (pts {line}))" for line in lines)
    kicad.root.write_text(f"{placed} {wires})")
    [finding] = _found(kicad)
    assert finding.message.startswith("R1: pin 2 of R is" if keeps_it else "R1: pins 1 and 2 of R")


def test_kicads_library_is_not_even_read_while_the_design_has_its_pins(kicad, monkeypatch):
    def refuse(*_arguments):
        raise AssertionError

    monkeypatch.setattr("kicad_terrarium.core.audit.source_definitions", refuse)
    _draw(kicad, {"Device:R": KICADS}, [("R1", "Device:R", "Device:R")])
    assert _found(kicad) == []
    assert _seal(kicad).libraries[0].different == () and _copies(kicad) == {"R": KICADS}


def test_a_computer_without_kicad_says_nothing(kicad, monkeypatch):
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.machine / "nothing"))
    assert _found(kicad) == []


def test_a_library_of_the_users_own_counts_as_it_is(kicad):
    """Somebody may have corrected a symbol and not updated the design yet, so audit only warns."""
    mine = kicad.library(kicad.machine / "Mine.kicad_sym", _symbol((1, 2.54), (3, -2.54)))
    kicad.table(("Mine", mine, ""), where="machine")
    _draw(kicad, {"Mine:R": OLD}, [("R1", "Mine:R", "Mine:R"), ("R2", "Mine:R", "Mine:R")])
    assert [item.message for item in _found(kicad)] == [
        "R1 and R2: pin 2 of R is missing in the library Mine, so an update would disconnect it"
    ]
    [library] = _seal(kicad).libraries
    assert library.different == () and _copies(kicad, "Mine") == {
        "R": _symbol((1, 2.54), (3, -2.54))
    }
    [finding] = _found(kicad)
    assert "in the library Terrarium__Mine" in finding.message


@pytest.mark.parametrize("level", Level)
def test_what_somebody_changed_in_kicads_library_counts_as_it_is(kicad, level):
    changed = _symbol((1, 5.08), (2, -5.08))
    kicad.library(kicad.symbols, changed)
    [finding] = _found(kicad)
    assert finding.message.endswith("so an update could disconnect them")
    [library] = _seal(kicad, level).libraries
    assert library.different == () and _copies(kicad) == {"R": changed}


def test_a_design_with_both_versions_keeps_kicads(kicad):
    parts = [("R1", "Device:R", "Device:R"), ("R2", "Device:R", "R_1")]
    _draw(kicad, {"Device:R": OLD, "R_1": KICADS}, parts)
    [library] = _seal(kicad).libraries
    assert library.different == () and _copies(kicad) == {"R": KICADS}
    [finding] = _found(kicad, Level.SEALED)
    assert finding.message.startswith("R1: pins 1 and 2 of R are at another place in the library T")


def test_a_symbol_that_is_derived_from_an_older_one_keeps_its_own_pins(kicad):
    """R comes from Base. The design has Base with the old pins, and R with the new ones."""
    kicad.library(
        kicad.symbols, KICADS.replace('"R', '"Base'), _symbol(name="R", extends="Base"), "C"
    )
    os.utime(kicad.symbols, (INSTALLED, INSTALLED))
    parts = [("R1", "Device:Base", "Device:Base"), ("R2", "Device:R", "Device:R")]
    _draw(kicad, {"Device:Base": OLD.replace('"R', '"Base'), "Device:R": KICADS}, parts)
    [library] = _seal(kicad).libraries
    assert library.different == ("Device:Base", "Device:R")
    assert _copies(kicad) == {"Base": OLD.replace('"R', '"Base'), "R": KICADS}
    assert _found(kicad, Level.SEALED) == []


def _in_units(**heights):
    """A symbol whose units and body styles, such as 2_1, have pin 5 at these heights."""
    drawn = " ".join(
        f'(symbol "R{unit}" {PIN.format(height, 5)})' for unit, height in heights.items()
    )
    return f'(symbol "R" {drawn})'


@pytest.mark.parametrize(
    ("placed", "warned"),
    [
        (["(unit 1)"], False),
        (["(unit 2)"], True),
        (["(unit 1) (body_style 2)"], True),
        (["(unit 1) (convert 2)"], True),
        (["(body_style 1)"], False),
        (["(unit 1)", "(unit 2)"], True),
    ],
)
def test_only_the_units_that_parts_use_count(kicad, placed, warned):
    mine = kicad.library(kicad.machine / "Mine.kicad_sym", _in_units(_1_1=0, _2_1=1, _1_2=1))
    kicad.table(("Mine", mine, ""), where="machine")
    parts = [("U1", "Mine:R", "Mine:R", unit) for unit in placed]
    _draw(kicad, {"Mine:R": _in_units(_1_1=0, _2_1=0, _1_2=0)}, parts)
    moved = (
        "U1: pin 5 of R is at another place in the library Mine, so an update could disconnect it"
    )
    assert [item.message for item in _found(kicad)] == [moved] * warned


def test_a_pin_that_only_another_unit_still_has_is_named_once(kicad):
    mine = kicad.library(kicad.machine / "Mine.kicad_sym", _in_units(_1_1=1))
    kicad.table(("Mine", mine, ""), where="machine")
    parts = [("U1", "Mine:R", "R_1", "(unit 1)"), ("U2", "Mine:R", "R_2", "(unit 2)")]
    _draw(kicad, {"R_1": _in_units(_1_1=0), "R_2": _in_units(_2_1=0)}, parts)
    assert [item.message for item in _found(kicad)] == [
        "U1 and U2: pin 5 of R is at another place in the library Mine, so an update could "
        "disconnect it"
    ]


def test_a_symbol_from_an_older_design_joins_an_archive(kicad):
    """The archive has the symbol as KiCad had it, and KiCad has moved its pins since then."""
    archived = f'{OLD[:-1]} (property "Description" "Resistor"))'
    kicad.library(kicad.symbols, archived)
    _seal(kicad)
    kicad.library(kicad.symbols, KICADS)
    os.utime(kicad.symbols, (INSTALLED, INSTALLED))
    names = ("Terrarium__Device:R", "Device:R")
    _draw(kicad, dict.fromkeys(names, OLD), [("R1", names[0], names[0]), ("R2", *names[1:] * 2)])
    [library] = _seal(kicad).libraries
    assert (library.different, library.replaced) == (("Device:R",), ())
    assert _copies(kicad) == {"R": archived}


def test_a_copy_that_gets_the_designs_pins_is_named_once(kicad):
    _draw(kicad, {"Device:R": KICADS}, [("R1", "Device:R", "Device:R")])
    _seal(kicad)
    _draw(kicad, {"Device:R": OLD}, [("R1", "Device:R", "Device:R")])
    [library] = plan_seal(kicad.root, Level.SEALED).libraries
    assert (library.different, library.replaced) == (("Device:R",), ("R",))
    answer = CliRunner().invoke(app, ["seal", str(kicad.root), "--level", "sealed"]).stdout
    assert "with other pins than in KiCad's library" in answer and "replaced by" not in answer


def _wire(workspace, **nets):
    """A board on which the pads 1, 2 and so on of each part have these nets."""
    placed = " ".join(
        f'(footprint "Resistor_SMD:R" (property "Reference" "{part}")'
        + "".join(f' (pad "{pad}" smd (net "{net}"))' for pad, net in enumerate(pads, 1))
        + ")"
        for part, pads in nets.items()
    )
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")
    return [item.message.partition(" of R ")[0] for item in _found(workspace)]


def test_audit_names_only_pins_that_are_connected_on_the_board(kicad):
    parts = [(name, "Device:R", "Device:R") for name in ("R1", "R2", "R3")]
    _draw(kicad, {"Device:R": OLD}, parts)
    loose = "unconnected-(R-Pad)"
    assert _wire(kicad) == ["R1, R2 and R3: pins 1 and 2"]
    assert _wire(kicad, R1=("A", loose), R2=(loose,) * 2, R3=("A", "")) == ["R1 and R3: pin 1"]
    assert _wire(kicad, R1=(loose, "A"), R2=("A", ""), R3=("", "")) == ["R1 and R2: pins 1 and 2"]
    assert _wire(kicad, R1=("", ""), R2=("", "A")) == ["R2 and R3: pins 1 and 2"]
    assert _wire(kicad, R1=("", ""), R2=("", ""), R3=("", loose)) == []


def test_the_warning_is_about_the_sheet_of_a_part_that_loses_a_wire(kicad):
    root, child = kicad.root, kicad.project / "child.kicad_sch"
    kicad.root = child
    _draw(kicad, {"Device:R": OLD}, [("R2", "Device:R", "Device:R")])
    kicad.root = root
    _draw(kicad, {"Device:R": OLD}, [("R1", "Device:R", "Device:R")])
    link = '(sheet (property "Sheetname" "S") (property "Sheetfile" "child.kicad_sch"))'
    root.write_text(f"{root.read_text()[:-1]} {link})")
    assert _wire(kicad, R1=("", ""), R2=("A", "B")) == ["R2: pins 1 and 2"]
    [finding] = _found(kicad)
    assert finding.path == child


def test_a_pin_that_goes_to_another_one_of_its_net_loses_nothing(kicad):
    """KiCad put the two ground pins of its crystal on top of each other."""
    kicad.library(kicad.symbols, _symbol((1, 0), (2, 5.08), (3, 5.08)))
    _draw(
        kicad, {"Device:R": _symbol((1, 0), (2, 2.54), (3, 5.08))}, [("Y1", "Device:R", "Device:R")]
    )
    assert _wire(kicad, Y1=("XIN", "GND", "GND")) == []
    assert _wire(kicad, Y1=("XIN", "GND", "XOUT")) == ["Y1: pin 2"]
    assert _wire(kicad, Y1=("XIN", "GND", "")) == ["Y1: pin 2"]
    assert _wire(kicad, Y1=("XIN", "", "")) == []


def test_a_pin_that_kicad_connects_to_nothing_any_more_is_named_and_kept(kicad):
    kicad.library(kicad.symbols, OLD.replace("passive", "no_connect", 1))
    os.utime(kicad.symbols, (INSTALLED, INSTALLED))
    [finding] = _found(kicad)
    assert finding.message == (
        "R1: pin 1 of R is of the type Unconnected in KiCad's library, so an update would "
        "disconnect it; kt seal --level sealed keeps the design's version"
    )
    [library] = plan_seal(kicad.root, Level.SEALED).libraries
    assert library.different == ("Device:R",)
    assert _wire(kicad, R1=("A", "B")) == ["R1: pin 1"] and _wire(kicad, R1=("", "B")) == []


def test_seal_says_which_parts_come_from_the_design(kicad):
    command = ["seal", str(kicad.root), "--level", "sealed", "--dry-run"]
    told = "with other pins than in KiCad's library, so taken from the project's own sheets\n"
    text = CliRunner().invoke(app, command).stdout
    assert text.partition(told)[2].splitlines()[0].split() == ["symbols", "Device:R"]
    data = json.loads(CliRunner().invoke(app, [*command, "--json"]).stdout)
    assert data["different"] == [{"kind": "symbols", "library": "Device", "name": "R"}]
    assert data["recovered"] == []


SOCKET = "USB_C_Receptacle_HRO_TYPE-C-31-M-12"
PAD = '(pad "{}" smd rect (at {} 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste") {})'


def _socket(*pads, net=""):
    """The body of a socket's footprint with these pads, all on this net."""
    return " ".join(
        PAD.format(pad, place, net and f'(net "{net}")') for place, pad in enumerate(pads)
    )


def _place(workspace, *parts, version=20260206):
    """A sheet and a board with sockets, given as (reference, library, pads)."""
    ids = [(reference, f"{library}:{SOCKET}", pads) for reference, library, pads in parts]
    placed = " ".join(
        f'(symbol (lib_id "Mine:Socket") (property "Reference" "{reference}")'
        f' (property "Footprint" "{footprint}"))'
        for reference, footprint, _pads in ids
    )
    drawn = " ".join(f'(pin passive line (number "{pad}"))' for pad in parts[0][2])
    copy = f'(symbol "Mine:Socket" (symbol "Socket_1_1" {drawn}))'
    workspace.library(workspace.machine / "Mine.kicad_sym", _named("Socket", copy))
    workspace.root.write_text(f"(kicad_sch (version 20260306) (lib_symbols {copy}) {placed})")
    board = " ".join(
        f'(footprint "{footprint}" (layer "F.Cu") (at 10 20) (property "Reference" "{reference}")'
        f' (path "/{reference}") {_socket(*pads, net="GND")})'
        for reference, footprint, pads in ids
    )
    workspace.board.write_text(f"(kicad_pcb (version {version}) {board})")


@pytest.fixture
def renamed(kicad):
    """A USB socket whose shield pad has another name in the KiCad here than on the board."""
    footprints = kicad.machine / "share/footprints"
    kicad.sockets = footprints / "Connector_USB.pretty"
    for name in ("Connector", "Timer"):
        kicad.footprint(footprints / f"{name}.pretty", "Part")
    _install(kicad, "1", "SH")
    row = ("Connector_USB", "${KICAD10_FOOTPRINT_DIR}/Connector_USB.pretty", "")
    kicad.table(row, kind="fp", where="machine")
    device = ("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", "")
    kicad.table(device, ("Mine", kicad.machine / "Mine.kicad_sym", ""), where="machine")
    _place(kicad, ("J1", "Connector_USB", ("1", "S1")))
    return kicad


def _install(workspace, *pads):
    """KiCad's own socket with these pads, as old as the rest of KiCad."""
    workspace.footprint(workspace.sockets, SOCKET, f"{_socket(*pads)} (tags USB)")
    for path in workspace.sockets.parent.rglob("*"):
        os.utime(path, (INSTALLED, INSTALLED))


def _sockets(workspace, level=Level.SEALED):
    """What seal did with the footprints, and the pads that the project's copy has then."""
    libraries = {library.kind.stock: library for library in _seal(workspace, level).libraries}
    folder = workspace.project / "library/terrarium/footprints/Connector_USB.pretty"
    return libraries["footprints"], pad_names(read_footprint(next(folder.iterdir()).read_text()))


def _outdated(workspace, level=Level.PORTABLE):
    findings = audit_project(workspace.root, level).findings
    return [item.message for item in findings if item.code == "footprint-changed"]


def test_an_archive_keeps_the_pads_that_the_board_has(renamed):
    [message] = _outdated(renamed)
    hint = "; kt seal keeps the design's version"
    assert message.startswith("J1: pin S1 of Socket has a pad on the board, but the library's")
    assert message.endswith(f"so updating the footprint would disconnect it{hint}")
    assert _outdated(renamed, Level.SEALED) == [message.removesuffix(hint)]
    library, pads = _sockets(renamed)
    assert (library.different, library.recovered) == ((f"Connector_USB:{SOCKET}",), ())
    assert pads == ["1", "S1"] and _outdated(renamed, Level.SEALED) == []
    assert verify_project(renamed.root, Level.SEALED).diagnostics == []
    before = renamed.snapshot()
    library, _pads = _sockets(renamed)
    assert library.different == () and renamed.snapshot() == before


def test_a_footprint_library_of_the_users_own_counts_as_it_is(renamed):
    mine = renamed.machine / "Sockets.pretty"
    renamed.footprint(mine, SOCKET, _socket("1", "SH"))
    renamed.table(("Sockets", mine, ""), kind="fp", where="machine")
    _place(renamed, ("J1", "Sockets", ("1", "S1")))
    assert _outdated(renamed)[0].endswith("so updating the footprint would disconnect it")
    libraries = {library.nickname: library for library in _seal(renamed).libraries}
    assert libraries["Terrarium__Sockets"].different == ()
    [copy] = (renamed.project / "library/terrarium/footprints/Sockets.pretty").iterdir()
    assert pad_names(read_footprint(copy.read_text())) == ["1", "SH"]


def test_a_footprint_with_the_same_pads_comes_from_kicad(renamed):
    _place(renamed, ("J1", "Connector_USB", ("1", "SH")))
    library, pads = _sockets(renamed)
    assert library.different == () and pads == ["1", "SH"]


def test_a_footprint_that_somebody_changed_in_kicads_library_stays(renamed):
    renamed.footprint(renamed.sockets, SOCKET, _socket("1", "2"))
    assert _outdated(renamed)[0].endswith("so updating the footprint would disconnect it")
    library, pads = _sockets(renamed)
    assert library.different == () and pads == ["1", "2"]


@pytest.mark.parametrize("pads", [("1", "SH"), ("1", "S1", "S2")])
def test_a_board_with_different_pads_keeps_kicads_footprint(renamed, pads):
    parts = [(name, "Connector_USB", ("1", "S1")) for name in ("J1", "J2")]
    _place(renamed, *parts, ("J3", "Connector_USB", pads))
    library, found = _sockets(renamed)
    assert library.different == () and found == ["1", "SH"]


def test_a_board_that_kt_cannot_take_footprints_from_keeps_kicads(renamed):
    _place(renamed, ("J1", "Connector_USB", ("1", "S1")), version=20200101)
    library, pads = _sockets(renamed)
    assert library.different == () and pads == ["1", "SH"]


def test_a_part_from_an_older_design_joins_an_archive(renamed):
    """The archive has the footprint as KiCad had it, and KiCad has renamed the pad since then."""
    pads = ("1", "S1")
    _install(renamed, *pads)
    _sockets(renamed)
    _install(renamed, "1", "SH")
    _place(renamed, ("J1", "Terrarium__Connector_USB", pads), ("J2", "Connector_USB", pads))
    library, found = _sockets(renamed)
    assert library.different == (f"Connector_USB:{SOCKET}",)
    assert found == ["1", "S1"] and library.replaced == ()


def test_seal_names_both_kinds_in_one_place(renamed):
    drawn = renamed.root.read_text()
    old = _named("Device:R", OLD)
    part = '(symbol (lib_id "Device:R") (property "Reference" "R1") (property "Footprint" ""))'
    drawn = drawn.replace("(lib_symbols ", f"(lib_symbols {old} ", 1)
    renamed.root.write_text(f"{drawn[:-1]} {part})")
    command = ["seal", str(renamed.root), "--level", "sealed", "--dry-run"]
    told = (
        "with other pins, pads and holes than in KiCad's library, so taken from the project's own "
        "sheets and board"
    )
    rows = CliRunner().invoke(app, command).stdout.partition(told)[2].splitlines()[1:3]
    assert [row.split() for row in rows] == [
        ["symbols", "Device:R"],
        ["footprints", f"Connector_USB:{SOCKET}"],
    ]

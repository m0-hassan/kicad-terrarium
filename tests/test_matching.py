import json

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.footprints import (
    pad_names,
    placed_parts,
    read_board,
    read_footprint,
    shared_pads,
)
from kicad_terrarium.core.report import audit_data

LEFT, RIGHT = -1.1, 1.1
SOT5 = [("1", LEFT, -0.95), ("2", LEFT, 0), ("3", LEFT, 0.95), ("4", RIGHT, 0.95)]
SOT6 = [*SOT5, ("5", RIGHT, 0), ("6", RIGHT, -0.95)]
SOT5 = [*SOT5, ("5", RIGHT, -0.95)]
AMPLIFIER = {"1": "OUT", "2": "V-", "3": "+IN", "4": "-IN", "5": "V+"}


def body(places, extra="", width=1.3, height=0.6):
    return extra + " ".join(
        f'(pad "{name}" smd rect (at {x} {y}) (size {width} {height}) (layers "F.Cu"))'
        for name, x, y in places
    )


class Board:
    """A project that places parts, one symbol and one footprint at a time."""

    def __init__(self, workspace, monkeypatch):
        self.workspace = workspace
        self.kicad = workspace.machine / "footprints"
        self.kicad.mkdir()
        monkeypatch.setenv("KICAD10_FOOTPRINT_DIR", str(self.kicad))
        self.symbols, self.placed = {}, []
        workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")

    def place(
        self, *references, symbol, pins, footprint, pads=None, value="", extra="", kicads=False
    ):
        """``kicads`` says that KiCad ships the same footprint."""
        if pads is not None:
            folder = self.workspace.project / "library/Parts.pretty"
            for home in (folder, self.kicad / "Parts.pretty") if kicads else (folder,):
                self.workspace.footprint(home, footprint, pads)
        drawn = "".join(
            f'(pin passive line (name "{name}") (number "{number}"))'
            for number, name in pins.items()
        )
        self.symbols[symbol] = f'(symbol "Lib:{symbol}" (symbol "{symbol}_1_1" {drawn}))'
        self.placed += [
            f'(symbol (lib_id "Lib:{symbol}") {extra} (property "Reference" "{reference}")'
            f' (property "Value" "{value or symbol}")'
            f' (property "Footprint" "Parts:{footprint}"))'
            for reference in references
        ]

    def datasheet(self, name, pins, package=None):
        content = {"source": "ds.pdf, page 4", "pins": pins}
        if package:
            content["package"] = package
        folder = self.workspace.project / "datasheets"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps(content))

    def make(self, *parts):
        """The board, with (reference, footprint, places of its pads) for each part."""
        drawn = "".join(
            f'(footprint "Parts:{name}" (property "Reference" "{reference}") {body(places)})'
            for reference, name, places in parts
        )
        self.workspace.board.write_text(f"(kicad_pcb (version 20241229) {drawn})")

    def audit(self):
        self.workspace.root.write_text(
            f"(kicad_sch (version 20250114) (lib_symbols {' '.join(self.symbols.values())})"
            f" {' '.join(self.placed)})"
        )
        return audit_project(self.workspace.root)

    def codes(self):
        report = self.audit()
        return [(item.level, item.code) for item in [*report.findings, *report.questions]]


@pytest.fixture
def board(workspace, monkeypatch):
    return Board(workspace, monkeypatch)


@pytest.fixture
def opamps(board):
    """Two op-amps drawn with five pins on a footprint for the six-pin version."""
    pins, part = {**AMPLIFIER, "1": "~"}, {"footprint": "SOT6", "pads": body(SOT6), "kicads": True}
    board.place("U304", "U303", symbol="OPA320", pins=pins, **part)
    return board


def test_pad_names_reads_new_and_old_formats_and_drops_unnamed():
    new = '(footprint "A" (pad "1" smd) (pad "SH" thru_hole) (pad "" smd) (pad "1" smd))'
    assert pad_names(read_footprint(new)) == ["1", "SH"]
    assert pad_names(read_footprint("(module A (pad 3 thru_hole (at 0 0)))")) == ["3"]


def test_a_part_on_a_panel_has_the_pads_that_every_copy_has():
    copies = """(kicad_pcb (version 20241229)
        (footprint "Parts:USB" (property "Reference" "J1") (pad "1" smd) (pad "S1" smd))
        (footprint "Parts:USB" (property "REFERENCE" "J1") (pad "1" smd))
        (footprint "Parts:USB" (fp_text reference "J2" (at 0 0)) (pad "1" smd) (pad "SH" smd))
        (module Parts:USB (fp_text user "J3") (fp_text reference J3 (at 0 0)) (pad 1 smd))
        (footprint "Parts:Hole"))"""
    placed = placed_parts(read_board(copies))
    assert {part: shared_pads(found) for part, found in placed.items()} == {
        ("J1", "Parts:USB"): {"1"},
        ("J2", "Parts:USB"): {"1", "SH"},
        ("J3", "Parts:USB"): {"1"},
        ("", "Parts:Hole"): set(),
    }


def test_a_loose_copy_beside_the_part_does_not_count():
    linked = '(footprint "Parts:R" (property "Reference" "R3") (path "/1") (pad "1" smd))'
    loose = '(footprint "Parts:R" (property "Reference" "R3"))'
    for copies, pads in ((loose + linked, {"1"}), (loose + loose, set())):
        [placed] = placed_parts(read_board(f"(kicad_pcb (version 20241229) {copies})")).values()
        assert shared_pads(placed) == pads


def test_a_pad_that_no_pin_uses_is_pointed_out_once_for_all_parts(opamps):
    report = opamps.audit()
    [question] = report.questions
    assert not report.findings
    assert (question.level, question.code) == ("question", "pad-without-pin")
    assert question.message.startswith("U303 and U304: OPA320 has no pin for pad 6 of SOT6. ")
    assert question.path.name == "SOT6.kicad_mod"


DRAWN = {
    "six leads": body(SOT6),
    "ten leads": body((str(n), -5 if n < 6 else 5, n) for n in range(1, 11)),
    "a thermal pad": body(SOT5) + body([("6", 0, 0)], width=2, height=2),
    "a tab": body(SOT5) + body([("6", 5, 0)], width=3, height=4),
    "holes": body(SOT6).replace("smd rect", "thru_hole circle (drill 0.5)"),
    "pads that hold it": body(SOT5) + body([("MP1", 0, 0), ("SH", 3, 3)]),
}


@pytest.mark.parametrize(
    ("reference", "pins", "drawn", "pad"),
    [
        ("U1", 5, "six leads", "pad 6"),
        ("IC1", 5, "six leads", "pad 6"),
        ("Q1", 3, "six leads", "pads 4-6"),
        ("Q1", 3, "a thermal pad", "pads 4 and 5"),
        ("U1", 5, "ten leads", "pads 6-10"),
        ("U1", 8, "ten leads", ""),
        ("U1", 5, "a thermal pad", ""),
        ("U1", 5, "a tab", ""),
        ("U1", 5, "holes", ""),
        ("U1", 5, "pads that hold it", ""),
        ("D1", 5, "six leads", ""),
        ("J1", 5, "six leads", ""),
    ],
)
@pytest.mark.parametrize("library", [True, False])
def test_a_footprint_that_somebody_drew_is_only_doubted_if_a_chip_has_a_lead_too_many(
    board, reference, pins, drawn, pad, library
):
    names, pads = {str(number): f"P{number}" for number in range(1, pins + 1)}, DRAWN[drawn]
    part = {"symbol": "X", "pins": names, "footprint": "F"}
    board.place(reference, **part, pads=pads if library else None)
    if not library:
        board.make((reference, "F", []))
        text = board.workspace.board.read_text()
        board.workspace.board.write_text(text.replace(f'"{reference}")', f'"{reference}") {pads}'))
    questions = [item.message for item in board.audit().questions]
    asked = f"{reference}: X has no pin for {pad} of F. Does the datasheet say NC there, or is it "
    assert questions == ([f"{asked}another package?"] if pad else [])


def test_a_pad_for_cooling_only_matters_if_the_part_has_no_other_ground(board):
    pads = body(SOT5) + body([("6", 0, 0)], width=2, height=2)
    for name in ("GND", "V-", "AGND"):
        pins = {**AMPLIFIER, "2": name}
        board.place("U1", symbol="X", pins=pins, footprint="F", pads=pads, kicads=True)
        assert board.codes() == []
        board.placed.clear()
    pins = {**AMPLIFIER, "2": "ILIM"}
    board.place("U1", symbol="X", pins=pins, footprint="F", pads=pads, kicads=True)
    [question] = board.audit().questions
    assert "pad 6, the thermal pad of F, so nothing connects there. Does" in question.message


def test_the_tab_of_a_regulator_needs_no_pin(board):
    pads = body(SOT5[:3]) + body([("4", RIGHT, 0)], width=1.3, height=2.5)
    pins = {"1": "ADJ", "2": "VOUT", "3": "VIN"}
    board.place("U1", symbol="X", pins=pins, footprint="Tab", pads=pads, kicads=True)
    assert board.codes() == []


def test_a_footprint_on_the_board_counts_without_the_name_of_its_library(board):
    board.place("J1", symbol="J", pins={"1": "A", "2": "B"}, footprint="USB", pads=body(SOT5[:1]))
    board.make(("J1", "USB", [("1", 0, 0), ("2", 5, 0)]))
    drawn = board.workspace.board.read_text()
    board.workspace.board.write_text(drawn.replace("Parts:USB", "USB"))
    [finding] = board.audit().updates
    assert (finding.level, finding.code) == ("note", "footprint-changed")
    board.workspace.board.write_text(drawn.replace("Parts:USB", "Other"))
    assert board.codes() == [("question", "pin-pad-mismatch")]


def test_mounting_pads_and_parts_without_pins_need_no_pin(board):
    pads = body((name, x * 3, 0) for x, name in enumerate(["1", "MP", "MP1", "MH2", "MECH"]))
    board.place("U1", symbol="Module", pins={"1": "A"}, footprint="Module", pads=pads)
    board.place("H1", symbol="Hole", pins={}, footprint="Hole", pads=body([("1", 0, 0)]))
    assert board.codes() == []


@pytest.mark.parametrize(
    ("reference", "footprint", "pads", "warned"),
    [
        ("U1", "Chip", 3, True),
        ("IC1", "Chip", 3, True),
        ("Q1", "Mosfet", 3, True),
        ("D1", "Protection", 3, True),
        ("Y1", "Crystal", 3, True),
        ("J1", "Jack", 3, False),
        ("SW1", "Switch", 3, False),
        ("K1", "Relay", 3, False),
        ("J1", "PinHeader_1x03_P2.54mm", 3, True),
        ("J1", "Header_1x02", 3, False),
        ("J1", "Socket_2x02_Shielded", 4, True),
    ],
)
def test_contacts_that_many_designs_leave_open_are_no_finding(
    board, reference, footprint, pads, warned
):
    places = [(str(number), number * 3, 0) for number in range(1, pads + 1)]
    pins = {"1": "A", "2": "B"}
    part = {"footprint": footprint, "pads": body(places), "kicads": True}
    board.place(reference, symbol="X", pins=pins, **part)
    assert board.codes() == ([("question", "pad-without-pin")] if warned else [])


@pytest.mark.parametrize(
    ("left_out", "warned"), [("5", True), ("4", False), ("1", False), ("3", False)]
)
def test_only_a_pad_after_the_last_pin_can_mean_another_package(board, left_out, warned):
    pins = {number: name for number, name in AMPLIFIER.items() if number != left_out}
    board.place("U1", symbol="X", pins=pins, footprint="SOT5", pads=body(SOT5), kicads=True)
    assert board.codes() == ([("question", "pad-without-pin")] if warned else [])


def test_a_contact_that_the_connector_has_twice_or_that_only_holds_it_needs_no_pad(board):
    pins = {"A1": "GND", "A2": "D+", "B12": "GND", "MP": "Mount"}
    pads = body([("A1", 0, 0), ("A2", 3, 0)])
    board.place("J1", symbol="USB", pins=pins, footprint="USB", pads=pads)
    assert board.codes() == []
    pins["B2"] = "D-"
    board.place("J2", symbol="USB_2", pins=pins, footprint="USB", pads=pads)
    board.place("U1", symbol="Chip", pins={"A1": "GND", "A3": "GND"}, footprint="USB")
    board.place("SW1", symbol="Poles", pins={"A1": "A", "A2": "B", "A4": "A"}, footprint="USB")
    board.place("J3", symbol="Row", pins={"A1": "Pin", "A2": "Pin", "A5": "Pin"}, footprint="USB")
    report = board.audit()
    assert [item.message.partition(" on ")[0] for item in report.findings] == [
        "J2: pin B2 of USB_2 has no pad",
        "U1: pin A3 of Chip has no pad",
        "J3: pin A5 of Row has no pad",
    ]
    [question] = report.questions
    assert question.message == (
        "SW1: pin A4 of Poles has no pad on Parts:USB, but another pin with the same name has "
        "one. Does the part need them all?"
    )


def _wired(board, *spots):
    board.placed += [f"(wire (pts (xy {x} {y}) (xy {x} {y + 9})))" for x, y in spots]


def test_a_pin_that_nothing_leads_to_needs_no_pad_once_its_part_is_wired(board):
    pins = {"1": "VCC", "2": "GND", "7": "SPARE", "8": "OUT"}
    board.place("U1", symbol="X", pins=pins, footprint="F", pads=body(SOT5[:2]))
    apart = "".join(
        f'(pin passive line (at 0 {row * 5} 0) (name "{name}") (number "{number}"))'
        for row, (number, name) in enumerate(pins.items())
    )
    board.symbols["X"] = f'(symbol "Lib:X" (symbol "X_1_1" {apart}))'
    assert "pins 7 and 8 of X have no pad" in board.audit().findings[0].message
    _wired(board, (0, 0), (0, -5))
    assert board.codes() == []
    _wired(board, (0, -15))
    assert "pin 8 of X has no pad" in board.audit().findings[0].message


def test_a_chip_may_have_several_pins_for_one_contact_or_no_thermal_pad(board):
    pins = {"1": "GND", "2": "GND", "3": "OUT", "9": "EP"}
    board.place("U1", symbol="Pico", pins=pins, footprint="Module", pads=body(SOT5[::2]))
    report = board.audit()
    assert report.findings == []
    assert [item.message for item in report.questions] == [
        "U1: pin 2 of Pico has no pad on Parts:Module, but another pin with the same name has "
        "one. Does the part need them all?",
        "U1: pin 9 of Pico is a thermal pad, but the footprint Module has none. "
        "Is it the right package?",
    ]
    board.symbols["Pico"] = board.symbols["Pico"].replace('"EP"', '"IN"')
    [finding] = board.audit().findings
    assert finding.message == (
        "U1: pins 2 and 9 of Pico have no pad on Parts:Module, where pad 5 is left over"
    )


def test_amplifiers_that_share_the_names_of_their_pins_are_not_one_contact(board):
    pins = {"1": "", "2": "-", "3": "+", "5": "+", "6": "-", "7": ""}
    board.place("U1", symbol="Dual", pins=pins, footprint="SOT5", pads=body(SOT5[:3]))
    assert board.codes() == [("error", "pin-pad-mismatch")]


@pytest.mark.parametrize(
    ("reference", "pad", "expected"),
    [
        ("BT1", '(pad "" np_thru_hole circle (layers "*.Cu"))', []),
        ("BT1", "", []),
        ("BT1", '(pad "" smd rect (layers "F.Cu"))', [("error", "pin-pad-mismatch")]),
        ("U1", "", [("error", "pin-pad-mismatch")]),
    ],
)
def test_a_part_that_is_only_an_outline_on_the_board_needs_no_pads(board, reference, pad, expected):
    board.place(reference, symbol="Cell", pins={"1": "+", "2": "-"}, footprint="Case", pads=pad)
    assert board.codes() == expected


def test_a_pin_that_is_marked_as_not_connected_needs_no_pad(board):
    pads = body([("A1", 0, 0)])
    extra = "(at 10 10 0)"
    board.place("U1", symbol="X", pins={"A2": "NC"}, footprint="F", pads=pads, extra=extra)
    assert board.codes() == [("error", "pin-pad-mismatch")]
    board.placed.append("(no_connect (at 10 10))")
    assert board.codes() == []


def test_a_pad_that_was_connected_on_the_board_needs_no_pin(opamps):
    def placed(pads):
        opamps.make(("U303", "SOT6", SOT6), ("U304", "SOT6", SOT6))
        board = opamps.workspace.board
        board.write_text(
            board.read_text().replace('(pad "6" smd', '(pad "6" smd (net "+3V3")', pads)
        )
        return [item.message.partition(":")[0] for item in opamps.audit().questions]

    assert placed(0) == ["U303 and U304"]
    assert placed(1) == ["U304"]
    assert placed(2) == []


def test_a_pin_without_a_pad_is_reported_once_and_without_its_consequences(board):
    pins = {str(number): "X" for number in range(1, 11)}
    pads = body([(str(number), number, 0) for number in range(1, 9)] + [("EP", 0, 5)])
    board.place("U10", "U9", symbol="TLV1872", pins=pins, footprint="SOIC", pads=pads)
    [finding] = board.audit().findings
    assert (finding.level, finding.code) == ("error", "pin-pad-mismatch")
    assert finding.message == (
        "U9 and U10: pins 9 and 10 of TLV1872 have no pad on Parts:SOIC, where pad EP is left over"
    )


SOCKET = {"A1": "GND", "S1": "SHIELD"}
OLD, RENAMED = [("A1", 0, 0), ("S1", 3, 0)], [("A1", 0, 0), ("SH", 3, 0)]


@pytest.mark.parametrize(
    ("library", "copy", "expected"),
    [
        (OLD, None, []),
        (OLD, OLD, []),
        (RENAMED, None, [("error", "pin-pad-mismatch", "Socket.kicad_mod")]),
        (RENAMED, RENAMED, [("error", "pin-pad-mismatch", "board.kicad_pcb")]),
        (RENAMED, OLD, [("note", "footprint-changed", "Socket.kicad_mod")]),
        (OLD, RENAMED, [("error", "pin-pad-mismatch", "board.kicad_pcb")]),
        (None, OLD, []),
        (None, RENAMED, [("error", "pin-pad-mismatch", "board.kicad_pcb")]),
    ],
)
def test_the_copy_on_the_board_counts_before_the_one_in_the_library(board, library, copy, expected):
    board.place("J1", symbol="USB", pins=SOCKET, footprint="Socket", pads=body(library or OLD))
    if library is None:
        (board.workspace.project / "library/Parts.pretty/Socket.kicad_mod").unlink()
    if copy is not None:
        board.make(("J1", "Socket", copy))
    report = board.audit()
    found = [*report.findings, *report.updates]
    assert [(item.level, item.code, item.path.name) for item in found] == expected


def test_a_pad_that_only_the_board_or_only_the_library_has_is_explained(board):
    pins, new = {**SOCKET, "S2": "SHELL"}, [*OLD, ("S2", 6, 0)]
    board.place("J1", symbol="USB", pins=pins, footprint="Socket", pads=body(RENAMED))
    board.make(("J1", "Socket", new))
    [finding] = board.audit().updates
    assert finding.message == (
        "J1: pins S1 and S2 of USB have a pad on the board, but the library's version of "
        "Parts:Socket has none, so updating the footprint would disconnect them"
    )
    folder = board.workspace.project / "library/Parts.pretty"
    board.workspace.footprint(folder, "Socket", body(new))
    board.make(("J1", "Socket", OLD))
    report = board.audit()
    [finding], [changed] = report.findings, report.updates
    assert changed.code == "footprint-changed"
    assert finding.message == (
        "J1: pin S2 of USB has no pad on the board's copy of Parts:Socket, but the library's "
        "version has it, so the board may be out of date"
    )


@pytest.mark.parametrize("copy", [("J2", "Socket"), ("J1", "Other")])
def test_another_part_or_another_footprint_on_the_board_is_no_help(board, copy):
    board.place("J1", symbol="USB", pins=SOCKET, footprint="Socket", pads=body(RENAMED))
    board.make((*copy, OLD))
    if copy[0] == "J2":
        assert board.codes() == []
        board.place("J2", symbol="Row", pins={"A1": "GND"}, footprint="Socket")
    assert board.codes() == [("error", "pin-pad-mismatch")]


def test_a_part_that_was_renamed_on_the_board_is_only_excused_by_it(board):
    pins = {**SOCKET, "B7": "D-"}
    board.place("J1", symbol="USB", pins=pins, footprint="Socket", pads=body(RENAMED))
    board.make(("USB 3.0", "Socket", OLD))
    assert [item.message for item in board.audit().findings] == [
        "J1: pin B7 of USB has no pad on Parts:Socket, where pad SH is left over"
    ]


def test_parts_with_different_copies_on_the_board_are_judged_one_by_one(board):
    board.place("J1", "J2", "J3", symbol="USB", pins=SOCKET, footprint="S", pads=body(RENAMED))
    board.make(("J1", "S", OLD), ("J2", "S", OLD), ("J3", "S", RENAMED))
    report = board.audit()
    [changed], [wrong] = report.updates, report.findings
    assert changed.code == "footprint-changed" and changed.message.startswith("J1 and J2: ")
    assert wrong.code == "pin-pad-mismatch" and wrong.message.startswith("J3: ")


def test_every_part_is_named_however_many_there_are(board):
    parts = [f"U{number}" for number in range(1, 41)]
    board.place(*parts, symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT6), kicads=True)
    [finding] = board.audit().questions
    assert finding.message.startswith(f"{', '.join(parts[:-1])} and U40: ")


def test_a_pad_that_the_datasheet_leaves_unconnected_is_fine(opamps):
    opamps.datasheet("OPA320", {**AMPLIFIER, "6": "NC"})
    assert opamps.codes() == []


TWO = body([("1", -1, 0), ("2", 1, 0)])


DESCRIBED = '(descr "Diode SMA (DO-214AC)")'


@pytest.mark.parametrize(
    ("pins", "footprint", "reversed_"),
    [
        ({"1": "A", "2": "K"}, "D_SMA", True),
        ({"1": "Anode", "2": "Cathode"}, "LED_0603_1608Metric", True),
        ({"1": "K", "2": "A"}, "D_SMA", False),
        ({"1": "A", "2": "K"}, "My_Diode", False),
        ({"1": "A", "2": "B"}, "D_SMA", False),
        ({"1": "A", "2": ""}, "D_SMA", True),
        ({"1": "~", "2": "K"}, "D_SMA", True),
        ({"1": "", "2": "A"}, "D_SMA", False),
        ({"1": "", "2": ""}, "D_SMA", False),
    ],
)
def test_a_diode_drawn_against_kicads_footprints_is_an_error(board, pins, footprint, reversed_):
    board.place("D1", symbol="D", pins=pins, footprint=footprint, pads=TWO)
    assert board.codes() == ([("question", "reversed-diode")] if reversed_ else [])
    for kicads in ("Diode_SMD", "LED_SMD") if footprint != "My_Diode" else ():
        board.workspace.footprint(board.kicad / f"{kicads}.pretty", footprint, DESCRIBED + TWO)
    board.place("D1", symbol="D", pins=pins, footprint=footprint, pads=DESCRIBED + TWO)
    assert board.codes() == ([("error", "reversed-diode")] if reversed_ else [])


def test_a_diode_that_only_has_the_name_of_kicads_may_have_its_mark_elsewhere(board):
    """Somebody can have drawn it with the cathode on pad 2, which only the picture shows."""
    board.workspace.footprint(board.kicad / "Diode_SMD.pretty", "D_SMA", DESCRIBED + TWO)
    own = '(descr "cathode on pad 2")' + TWO
    board.place("D1", symbol="D", pins={"1": "A", "2": "K"}, footprint="D_SMA", pads=own)
    [question] = board.audit().questions
    assert (question.level, question.code) == ("question", "reversed-diode")
    assert question.message.endswith("Which pad has the mark in this one?")


@pytest.mark.parametrize(
    ("place", "level"), [("-1.5", "error"), ("-1.50", "error"), ("1.5", "question")]
)
@pytest.mark.parametrize("library", [True, False])
def test_a_diode_whose_mark_was_moved_on_the_board_is_only_a_question(board, place, level, library):
    """The library still has KiCad's footprint, but what gets made is on the board."""

    def drawn(x):
        line = f'(fp_line (start {x} -1) (end {x} 1) (layer "F.SilkS"))'
        return f'{DESCRIBED} {line} (fp_line (start 9 0) (end 9 1) (layer "F.Fab")) {TWO}'

    board.workspace.footprint(board.kicad / "Diode_SMD.pretty", "D_SMA", drawn("-1.5"))
    board.place("D1", symbol="D", pins={"1": "A", "2": "K"}, footprint="D_SMA", pads=drawn("-1.5"))
    if not library:
        (board.workspace.project / "library/Parts.pretty/D_SMA.kicad_mod").unlink()
    board.workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Parts:D_SMA" (at 50 50 90)'
        f' (property "Reference" "D1") {drawn(place).replace("9", "8")}))'
    )
    seen = [seen for seen, code in board.codes() if code == "reversed-diode"]
    assert seen == [level if library or level != "error" else "question"]


CLOCKWISE = [(name, -x, y) for name, x, y in SOT5]


@pytest.mark.parametrize(
    ("reference", "footprint", "extra", "warned"),
    [
        ("U1", "Mine", "", True),
        ("Q1", "Mine", "", True),
        ("J1", "Mine", "", False),
        ("U1", "Mine_Reverse", "", False),
        ("U1", "Mine", '(descr "LGA, clockwise pin numbering")', False),
    ],
)
def test_a_chip_numbered_clockwise_may_be_a_mirror_image(
    board, reference, footprint, extra, warned
):
    pads = body(CLOCKWISE, extra)
    board.place(reference, symbol="X", pins=AMPLIFIER, footprint=footprint, pads=pads)
    assert board.codes() == ([("question", "mirrored-footprint")] if warned else [])


@pytest.mark.parametrize(("footprint", "warned"), [("SOT-23-5", False), ("Mine", True)])
def test_the_numbering_of_kicads_own_footprints_is_trusted(board, footprint, warned):
    library = "Terrarium__Package_TO_SOT_SMD"
    board.workspace.table((library, "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint=footprint, pads=body(CLOCKWISE))
    board.placed = [text.replace("Parts:", f"{library}:") for text in board.placed]
    assert board.codes() == ([("question", "mirrored-footprint")] if warned else [])


def test_a_footprint_that_only_this_kicad_ships_is_trusted_too(board):
    library = "Terrarium__Package_New"
    board.workspace.footprint(board.kicad / "Package_New.pretty", "Fresh", body(CLOCKWISE))
    board.workspace.table((library, "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="Fresh", pads=body(CLOCKWISE))
    board.placed = [text.replace("Parts:", f"{library}:") for text in board.placed]
    assert board.codes() == []


def test_a_module_on_pins_is_numbered_as_its_maker_likes(board):
    pads = body(CLOCKWISE).replace("smd rect", "thru_hole circle")
    pads = pads.replace("(layers", "(drill 0.4) (layers")
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="Mine", pads=pads)
    assert board.codes() == []


VIA = '(pad "6" thru_hole circle (at {x} 0) (size 0.5 0.5) (drill 0.2) (layers "*.Cu"))'
BACK = '(pad "6" smd rect (at 0 0) (size 1 1) (layers "B.Cu"))'


@pytest.mark.parametrize(
    ("cooling", "warned"),
    [
        (VIA.format(x=0.2), True),
        (VIA.format(x=0.2) + VIA.format(x=-0.2) + BACK, True),
        (VIA.format(x=0.2).replace('"6"', '"GND"'), False),
        (body(CLOCKWISE).replace("F.Cu", "B.Cu"), False),
    ],
)
def test_the_thermal_pad_of_a_mirror_image_may_have_holes_and_copper_behind(board, cooling, warned):
    pads = body([*CLOCKWISE, ("6", 0, 0)]) + cooling
    board.place("U1", symbol="X", pins=AMPLIFIER | {"6": "EP"}, footprint="Mine", pads=pads)
    assert board.codes() == ([("question", "mirrored-footprint")] if warned else [])


@pytest.mark.parametrize(("places", "warned"), [(CLOCKWISE, False), (SOT5, True)])
def test_a_copy_of_a_clockwise_footprint_is_fine_in_any_library(board, places, warned):
    board.workspace.footprint(board.kicad / "Sensor.pretty", "SOT-23-5", body(places))
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="SOT-23-5", pads=body(CLOCKWISE))
    assert board.codes() == ([("question", "mirrored-footprint")] if warned else [])


def test_the_datasheet_of_another_version_explains_what_is_wrong(opamps):
    opamps.datasheet("OPA320", {**AMPLIFIER, "5": "SHDN", "6": "V+"})
    found = {item.code: item for item in opamps.audit().findings}
    assert set(found) == {"datasheet-pin-mismatch", "swapped-pins"}
    assert "pin 6 is only in datasheets/OPA320.json" in found["datasheet-pin-mismatch"].message
    assert "pin 5 (V+) is SHDN" in found["swapped-pins"].message
    assert found["swapped-pins"].path.name == "OPA320.json"


def test_names_that_differ_or_are_not_there_are_left_to_a_person(board):
    pins = {"1": "~", "2": "LX", "3": "~", "4": "GND", "5": "V+"}
    board.place("U1", symbol="X", pins=pins, footprint="F", pads=body(SOT5))
    board.datasheet("X", {"1": "EN", "2": "SW", "3": "FB", "4": "GND", "5": "VIN"})
    findings = board.audit().findings
    assert {(item.level, item.code) for item in findings} == {("warning", "pin-name-differs")}
    renamed, unnamed = (item.message for item in findings)
    assert "than datasheets/X.json: pin 2 (LX) is SW and pin 5 (V+) is VIN there" in renamed
    assert "no names for pins 1 and 3, so they can't be compared with datasheets/X.json" in unnamed


def test_a_pin_that_only_the_symbol_has_is_an_error(board):
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5))
    board.datasheet("X", {number: AMPLIFIER[number] for number in "1234"})
    [finding] = board.audit().findings
    assert finding.code == "datasheet-pin-mismatch"
    assert "pin 5 is only in the symbol X" in finding.message


def test_a_file_named_after_the_value_comes_before_one_for_the_symbol(board):
    pins = {"1": "B", "2": "E", "3": "C"}
    pads = body(SOT5[:3])
    board.place("Q1", symbol="NPN", pins=pins, footprint="F", pads=pads, value="MMBT3904")
    board.datasheet("NPN", {"1": "C", "2": "B", "3": "E"})
    [finding] = board.audit().findings
    assert finding.code == "swapped-pins"
    board.datasheet("mmbt3904", {"1": "Base", "2": "Emitter", "3": "Collector"})
    assert board.audit().findings == []

    board.place("Q2", symbol="NPN", pins=pins, footprint="F", pads=pads, value="BC547")
    report = board.audit()
    [finding] = report.findings
    assert report.datasheet_parts == 1 and finding.code == "unused-datasheet-file"
    assert "NPN.json: different parts can have this name; use MMBT3904.json or BC547.json" in (
        finding.message
    )


def test_a_file_counts_only_for_the_part_that_it_is_about(board):
    """Both transistors are called NMOS, and only their order numbers tell them apart."""
    pins, pads = {"1": "G", "2": "S", "3": "D"}, body(SOT5[:3])
    for reference, number in (("Q1", "AO3400A"), ("Q2", "MMBF170")):
        board.place(
            reference,
            symbol="Q_NMOS_GSD",
            pins=pins,
            footprint="F",
            pads=pads,
            value="NMOS",
            extra=f'(property "MPN" "{number}")',
        )
    board.datasheet("AO3400A", {"1": "Gate", "2": "Source", "3": "Drain"})
    report = board.audit()
    assert report.datasheet_parts == 1 and report.findings == []

    swapped = {"1": "Source", "2": "Gate", "3": "Drain"}
    for shared in ("NMOS", "Q_NMOS_GSD"):
        board.datasheet(shared, swapped)
    report = board.audit()
    assert report.datasheet_parts == 1
    assert [finding.code for finding in report.findings] == ["unused-datasheet-file"] * 2
    advice = "different parts can have this name; use AO3400A.json or MMBF170.json"
    assert all(item.message.endswith(advice) for item in report.findings)

    board.datasheet("MMBF170", swapped)
    [finding, *_unused] = board.audit().findings
    assert finding.code == "swapped-pins" and finding.message.startswith("Q2: ")


def test_a_broken_file_for_the_value_is_not_replaced_by_the_one_for_the_symbol(board):
    pins, pads = {"1": "B", "2": "E", "3": "C"}, body(SOT5[:3])
    board.place("Q1", symbol="Q", pins=pins, footprint="F", pads=pads, value="MMBT3904")
    board.datasheet("MMBT3904", {"1": ""})
    board.datasheet("Q", {"1": "C", "2": "B", "3": "E"})
    report = board.audit()
    assert report.datasheet_parts == 0
    assert [item.code for item in report.findings] == ["invalid-datasheet-file"]


@pytest.mark.parametrize("footprint", ["", "SOT6", "Nowhere:SOT6"])
def test_a_part_without_a_usable_footprint_is_still_compared_with_its_datasheet(board, footprint):
    """An agent may draw the schematic first and choose the footprints later."""
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="F")
    board.placed = [text.replace("Parts:F", footprint) for text in board.placed]
    before = board.audit()
    waiting, unread = ([], ["unchecked-footprints"]) if footprint else (["U1"], [])
    assert (before.without_footprint, before.datasheet_parts) == (waiting, 0)
    assert [item.code for item in before.findings] == unread
    board.datasheet("X", {**AMPLIFIER, "3": AMPLIFIER["4"], "4": AMPLIFIER["3"]})
    report = board.audit()
    assert (report.without_footprint, report.datasheet_parts) == (waiting, 1)
    assert [item.code for item in report.findings] == ["swapped-pins", *unread]


def test_a_part_that_was_not_compared_does_not_count(board):
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="F")
    board.placed = [text.replace("Parts:F", "") for text in board.placed]
    board.datasheet("X", AMPLIFIER)
    board.symbols["X"] = board.symbols["X"].replace('"Lib:X" ', '"Lib:X" (pin_maps) ', 1)
    report = board.audit()
    assert (report.findings, report.without_footprint, report.datasheet_parts) == ([], ["U1"], 0)


def test_a_file_that_fits_no_part_may_have_a_typo(board):
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5))
    board.datasheet("XX", AMPLIFIER)
    [finding] = board.audit().findings
    assert (finding.level, finding.code) == ("warning", "unused-datasheet-file")
    board.place("U2", symbol="XX", pins=AMPLIFIER, footprint="F", extra="(dnp yes)")
    report = board.audit()
    assert report.findings == [] and report.datasheet_parts == 0


PACKAGE = "Package_X:Five"


@pytest.fixture
def five(board):
    board.workspace.footprint(board.kicad / "Package_X.pretty", "Five", body(SOT5))
    board.datasheet("X", AMPLIFIER, PACKAGE)
    return board


def test_a_footprint_for_another_package_is_an_error(five):
    pins = {**AMPLIFIER, "6": "NC"}
    five.datasheet("X", pins, PACKAGE)
    five.place("U1", symbol="X", pins=pins, footprint="Six", pads=body(SOT6))
    [finding] = five.audit().findings
    assert (finding.level, finding.code) == ("error", "package-mismatch")
    assert "Six isn't Five, the package in datasheets/X.json" in finding.message
    assert "pad 6 is extra, pad 5 is 0.95 mm off" in finding.message


@pytest.mark.parametrize(
    ("places", "codes", "text"),
    [
        (SOT5, [], ""),
        ([(name, x * 1.4, y) for name, x, y in SOT5], ["package-differs"], "are up to 0.44 mm off"),
        (CLOCKWISE, ["package-mismatch"], "it is a mirror image of it"),
    ],
)
def test_the_footprint_is_laid_on_the_package(five, places, codes, text):
    five.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(places))
    findings = five.audit().findings
    assert [item.code for item in findings] == codes
    assert all(text in item.message for item in findings)


@pytest.mark.parametrize("turned", ["", " 90", " 37"])
@pytest.mark.parametrize(
    ("library", "made", "expected"),
    [
        (1.3, 1.3, None),
        (1.3, 0.1, ("the board's copy of F is drawn differently from Five", "less than half as")),
        (0.1, 0.1, ("F is drawn differently from Five", "less than half as")),
        (0.1, 1.3, None),
    ],
)
def test_the_boards_own_pads_are_laid_on_the_package(five, library, made, expected, turned):
    """They get made, and somebody may have changed them since the part came from its library."""
    five.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5, width=library))
    pads = body(SOT5, width=made).replace(") (size", f"{turned}) (size")
    five.workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:F" (layer "F.Cu") (at 20 30{turned})'
        f' (property "Reference" "U1" (at 0 0)) {pads}))'
    )
    found = [item.message for item in five.audit().findings if item.code.startswith("package")]
    assert len(found) == (expected is not None)
    assert expected is None or all(words in found[0] for words in expected)


def test_a_library_that_would_bring_another_package_is_only_a_warning(five):
    five.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(CLOCKWISE))
    assert ("error", "package-mismatch") in five.codes()
    five.make(("U1", "F", SOT5))
    found = [item for item in five.audit().findings if item.code.startswith("package")]
    assert [item.level for item in found] == ["warning"]
    assert "the library's version isn't Five" in found[0].message


@pytest.mark.parametrize(
    "pad",
    [
        '(pad "5" smd rect (at 1.1 -0.95) (size 1 1) (layers "F.Paste"))',
        '(pad "5" smd rect (at 1.1 -0.95) (size 1 1) (layers "F.Mask" "F.Paste"))',
        '(pad "5" np_thru_hole circle (at 1.1 -0.95) (size 1 1) (drill 1) (layers "*.Cu"))',
    ],
)
def test_a_pad_without_copper_connects_no_pin(board, pad):
    """KiCad takes its number away, so nothing would be soldered there."""
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5[:4]) + pad)
    assert ("error", "pin-pad-mismatch") in board.codes()
    board.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5) + pad)
    board.placed.pop()
    assert board.codes() == []


def test_without_kicads_footprints_only_the_same_name_is_trusted(five, monkeypatch):
    monkeypatch.setenv("KICAD10_FOOTPRINT_DIR", str(five.kicad / "missing"))
    five.datasheet("X", AMPLIFIER, "Package_TO_SOT_SMD:SOT-23-5")
    five.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5))
    assert five.codes() == [("warning", "package-not-compared")]
    five.workspace.table(
        ("Terrarium__Package_TO_SOT_SMD", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp"
    )
    five.placed.clear()
    five.place("U1", symbol="X", pins=AMPLIFIER, footprint="SOT-23-5", pads=body(SOT5))
    five.placed = [text.replace("Parts:", "Terrarium__Package_TO_SOT_SMD:") for text in five.placed]
    assert five.codes() == []


def test_a_package_that_kicad_does_not_have_makes_the_file_unusable(five):
    five.datasheet("X", AMPLIFIER, "Package_X:Fife")
    five.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5))
    report = five.audit()
    [finding] = report.findings
    assert (finding.level, finding.code) == ("error", "invalid-datasheet-file")
    assert "KiCad has no footprint Package_X:Fife" in finding.message
    assert report.datasheet_parts == 0


def test_a_footprint_with_unreadable_places_is_a_finding_and_not_a_crash(five):
    pads = body(SOT5).replace("(at -1.1 0)", "(at here 0)")
    five.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=pads)
    [finding] = five.audit().findings
    assert (finding.level, finding.code) == ("error", "invalid-footprint")
    assert "a pad has 'here' where a number should be" in finding.message


def test_a_footprint_that_is_no_text_does_not_stop_the_other_checks(five):
    five.place("U1", symbol="Y", pins=AMPLIFIER, footprint="Broken", pads="")
    file = five.workspace.project / "library/Parts.pretty/Broken.kicad_mod"
    five.place("U2", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT6), kicads=True)
    file.write_bytes(b"\xff")
    report = five.audit()
    broken, other = report.findings
    assert broken.code == "invalid-footprint" and "isn't UTF-8 text" in broken.message
    assert other.code == "package-mismatch"
    assert [item.code for item in report.questions] == ["pad-without-pin"]


@pytest.mark.parametrize("content", [b"\xff", b'(footprint "SOT-23-5"'])
def test_a_damaged_file_in_kicads_own_folder_is_not_the_projects_fault(five, content):
    (five.kicad / "Package_X.pretty/Five.kicad_mod").write_bytes(content)
    five.place("U1", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5))
    [finding] = five.audit().findings
    assert (finding.level, finding.code) == ("warning", "package-not-compared")
    assert "Five.kicad_mod is damaged" in finding.message


def test_the_report_says_how_many_parts_had_a_datasheet(five):
    five.place("U1", "U2", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5))
    data = audit_data(five.workspace.root, five.audit())
    assert (data["placed_parts"], data["datasheet_parts"], data["problems"]) == (2, 2, [])


def test_a_clean_audit_says_how_much_was_compared_with_a_datasheet(five):
    five.place("U1", "U2", symbol="X", pins=AMPLIFIER, footprint="F", pads=body(SOT5))
    five.place("U3", symbol="Y", pins=AMPLIFIER, footprint="F")
    assert five.codes() == []
    result = CliRunner().invoke(app, ["audit", str(five.workspace.root)])
    assert result.exit_code == 0
    assert "has nothing to fix" in result.stdout
    assert "3 parts checked, 2 of them against a datasheet." in result.stdout


def test_questions_have_a_list_of_their_own_and_nothing_fails(opamps):
    opamps.audit()
    result = CliRunner().invoke(app, ["audit", str(opamps.workspace.root)])
    assert result.exit_code == 0
    assert "has something to look up" in result.stdout
    assert "what kt can't tell\n    U303 and U304: OPA320 has no pin for pad 6" in result.stdout
    result = CliRunner().invoke(app, ["audit", str(opamps.workspace.root), "--json"])
    data = json.loads(result.stdout)
    assert data["ok"] and data["problems"] == []
    assert [item["level"] for item in data["questions"]] == ["question"]


def test_numbers_in_a_row_are_written_as_a_range(board):
    numbers = [*"123456", "8", "9", "11", "A1", "A2", "A3", "B4", "EP"]
    pins = {number: f"P{number}" for number in reversed(numbers)}
    board.place("U1", symbol="X", pins=pins, footprint="F", pads=body([("7", 0, 0)]))
    [finding] = board.audit().findings
    assert "pins 1-6, 8, 9, 11, A1-A3, B4 and EP of X have no pad on Parts:F" in finding.message


def test_many_wrong_pins_are_named_without_spelling_all_of_them_out(board):
    names = ["CLK", "SDA", "IRQ", "TX", "EN", "FB", "SW"]
    places = [(str(n + 1), LEFT, n) for n in range(len(names))]
    pins = {str(n + 1): name for n, name in enumerate(names)}
    board.place("U1", symbol="X", pins=pins, footprint="F", pads=body(places))
    board.datasheet("X", dict(zip(pins, reversed(names), strict=True)))
    [finding] = board.audit().findings
    assert "pin 1 (CLK) is SW, pin 2 (SDA) is FB, pin 3 (IRQ) is EN and pin 5 (EN) is IRQ in " in (
        finding.message
    )
    assert finding.message.endswith("datasheets/X.json, and pins 6 and 7 differ too")


@pytest.mark.parametrize("name", [":SOT6", "Parts:SOT/6"])
def test_a_footprint_name_that_kicad_cannot_read_does_not_stop_the_audit(board, name):
    board.place("U1", "U2", symbol="OPA320", pins=AMPLIFIER, footprint="SOT5", pads=body(SOT5))
    board.placed[0] = board.placed[0].replace("Parts:SOT5", name)
    board.make(("U2", "SOT5", SOT5))
    assert board.codes() == [("warning", "unchecked-footprints")]
    board.make(("U1", "SOT5", SOT5), ("U2", "SOT5", SOT5))
    assert board.codes() == []
    drawn = board.workspace.board.read_text()
    board.workspace.board.write_text(drawn.replace("Parts:SOT5", name.removeprefix(":"), 1))
    assert board.codes() == []


def test_a_part_that_the_board_has_under_another_name_is_compared_with_that_one(board):
    """Its library is lost, but the copy on the board gets made."""
    board.place("U1", symbol="OPA320", pins=AMPLIFIER, footprint="SOT5")
    board.placed = [text.replace("Parts:SOT5", "Gone:SOT5") for text in board.placed]
    board.make(("U1", "Renamed", SOT5))
    assert board.codes() == []
    board.make(("U1", "Renamed", SOT5[:-1]))
    [finding] = board.audit().findings
    assert finding.message == "U1: pin 5 of OPA320 has no pad on Parts:Renamed"
    assert finding.path == board.workspace.board

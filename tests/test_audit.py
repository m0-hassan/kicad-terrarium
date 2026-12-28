import pytest
from circuits import a_resistor
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.discover import doubled_references
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin
from kicad_terrarium.core.project import read_sheet_tree, read_sheets
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.worklist import datasheet_worklist


def _part(workspace, *, cache, placed="Parts:R", extra="", body='(pad "1" smd) (pad "2" smd)'):
    library = workspace.project / "library"
    workspace.footprint(library / "Parts.pretty", "Pad", body)
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    pins = "".join(
        f'(symbol "{name}" (symbol "{name.rpartition(":")[2]}_1_1" '
        + "".join(f'(pin passive line (number "{pin}"))' for pin in numbers)
        + "))"
        for name, numbers in cache.items()
    )
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols {pins}) (symbol (lib_id "{placed}") {extra}'
        ' (property "Reference" "R1") (property "Footprint" "Parts:Pad")))'
    )


def _codes(workspace):
    return [item.code for item in audit_project(workspace.root).findings]


def _waiting(workspace):
    """The parts that still need a footprint, if nothing else is wrong."""
    report = audit_project(workspace.root)
    assert report.findings == report.questions == []
    return report.without_footprint


@pytest.mark.parametrize(
    ("reference", "units", "expected"),
    [
        ("SW1", [1], []),
        ("SW1", [1, 2], ["pin-pad-mismatch"]),
        ("SW1", [2], ["pin-pad-mismatch"]),
        ("U1", [1], ["pin-pad-mismatch"]),
    ],
)
def test_a_second_pole_that_nobody_placed_needs_no_pads(workspace, reference, units, expected):
    _part(workspace, cache={})
    drawn = "".join(
        f'(symbol "S_{unit}_1" {" ".join(f"(pin passive line (number {n!r}))" for n in numbers)})'
        for unit, numbers in ((0, []), (1, "12"), (2, "34"))
    ).replace("'", '"')
    placed = "".join(
        f'(symbol (lib_id "Parts:S") (unit {unit}) (property "Reference" "{reference}")'
        ' (property "Footprint" "Parts:Pad"))'
        for unit in units
    )
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:S" {drawn})) {placed})'
    )
    assert _codes(workspace) == expected


def test_a_placement_is_checked_against_the_definition_it_really_uses(workspace):
    cache = {"Parts:R": "12", "Parts:R_1": "123"}
    _part(workspace, cache=cache)
    assert _codes(workspace) == []
    _part(workspace, cache=cache, extra='(lib_name "Parts:R_1")')
    assert _codes(workspace) == ["pin-pad-mismatch"]


def test_text_that_looks_like_a_pad_is_not_a_pad(workspace):
    body = '(descr "was (pad 2 smd rect)") (pad "1" smd) (pad "3" smd)'
    _part(workspace, cache={"Parts:R": "123"}, body=body)
    assert _codes(workspace) == ["pin-pad-mismatch"]


def test_a_pin_that_leads_nowhere_needs_no_pad(workspace):
    _part(workspace, cache={"Parts:R": "123"})
    assert _codes(workspace) == ["pin-pad-mismatch"]
    drawn, third = workspace.root.read_text(), '{} line (number "3")'
    unconnected = drawn.replace(third.format("passive"), third.format("no_connect"))
    workspace.root.write_text(unconnected)
    assert _codes(workspace) == []


def test_a_unit_only_counts_as_its_own_copy_of_the_symbol_has_it(workspace):
    def copy(name, inner, second):
        units = "".join(
            f'(symbol "{inner}_{unit}_1" (pin passive line (number "{number}")))'
            for unit, number in ((1, "1"), (2, second))
        )
        return f'(symbol "{name}" {units})'

    placed = " ".join(
        f'(symbol {kept} (lib_id "Parts:S") (unit {unit}) (property "Reference" "U1")'
        ' (property "Footprint" "Parts:F"))'
        for unit, kept in ((1, ""), (2, '(lib_name "S_1")'))
    )
    folder = workspace.project / "library/Parts.pretty"
    workspace.footprint(folder, "F", '(pad "1" smd rect) (pad "2" smd rect)')
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")

    def codes(first, second):
        workspace.root.write_text(
            f"(kicad_sch (version 20250114) (lib_symbols {copy('Parts:S', 'S', first)}"
            f" {copy('S_1', 'S_1', second)}) {placed})"
        )
        report = audit_project(workspace.root)
        return [finding.code for finding in report.findings if "pin" in finding.message]

    assert codes("0", "2") == []
    assert codes("2", "0") == ["pin-pad-mismatch"]


def _on_board(workspace, *parts):
    """A board with these parts, each given as its reference and its footprint."""
    pads = '(pad "1" smd) (pad "2" smd)'
    placed = " ".join(
        f'(footprint "{name}" (property "Reference" "{reference}") {pads})'
        for reference, name in parts
    )
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")


def test_the_units_of_a_part_are_checked_together(workspace):
    _part(workspace, cache={"Parts:R": "1", "R_1": "2"})
    _on_board(workspace, ("X1", "Parts:Pad"))
    text = workspace.root.read_text()
    first = text[text.index('(symbol (lib_id "Parts:R")') : -1]
    second = first.replace("(symbol ", '(symbol (lib_name "R_1") ', 1)
    bare = second.replace('"Parts:Pad"', '""')

    def codes(*units):
        workspace.root.write_text(f"{text.replace(first, ' '.join(units))}")
        return _codes(workspace)

    assert codes(first, second) == codes(first, bare) == codes(bare, first) == []
    assert _waiting(workspace) == []
    assert codes(bare) == [] and _waiting(workspace) == ["R1"]
    other = second.replace('"R1"', '"R2"').replace('"Parts:Pad"', '""')
    assert codes(first, second, other) == [] and _waiting(workspace) == ["R2"]
    unnumbered = [unit.replace('"R1"', '"R?"') for unit in (first, bare)]
    assert codes(*unnumbered) == [] and _waiting(workspace) == ["R?"]


def test_a_footprint_library_that_is_not_here_is_one_finding(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    _on_board(workspace, ("X1", "Parts:Pad"))
    placed = "".join(
        f'(symbol (lib_id "Parts:R") (property "Reference" "R{number}")'
        ' (property "Footprint" "Gone:Pad"))'
        for number in (10, 2, 3, 4)
    )
    drawn = workspace.root.read_text().rstrip().removesuffix(")")
    workspace.root.write_text(f"{drawn}{placed})")
    [finding] = audit_project(workspace.root).findings
    assert (finding.level, finding.code) == ("warning", "unchecked-footprints")
    assert finding.message == (
        "R2, R3, R4 and 1 more weren't compared with their pads, because their footprints aren't "
        "here. kt verify says what is missing"
    )


def test_an_unreadable_board_is_a_finding_rather_than_a_crash(workspace):
    workspace.board.write_text("(kicad_pcb")
    assert _codes(workspace) == ["invalid-board"]


def test_a_project_with_two_top_level_sheets_is_not_half_checked(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    second = workspace.project / "second.kicad_sch"
    second.write_text(workspace.root.read_text().replace('"R1"', '"R2"'))
    workspace.list_sheets("board.kicad_sch", "second.kicad_sch")
    for sheet in (workspace.root, second):
        assert audit_project(sheet).symbols == 2


@pytest.mark.parametrize("pins", ["12", "13"])
def test_a_part_with_a_pin_map_gets_no_verdict_on_its_pads(workspace, pins):
    _part(workspace, cache={"Parts:R": pins})
    plain = workspace.root.read_text()
    maps = '(pin_maps (pin_map "M" (entry "1" "2")))'
    override = '(pin_map_override (mode named_map) (map "M"))'
    for text in (
        plain.replace('(symbol "Parts:R" ', f'(symbol "Parts:R" {maps} '),
        plain.replace('(lib_id "Parts:R") ', f'(lib_id "Parts:R") {override} '),
    ):
        assert text != plain
        workspace.root.write_text(text)
        [finding] = audit_project(workspace.root).findings
        assert (finding.code, finding.level) == ("pin-map-not-checked", "warning")


def test_a_symbol_that_isnt_a_part_needs_no_footprint(workspace):
    """It is only for the simulation, or for a supply, which KiCad marks in the symbol."""
    _part(workspace, cache={"Simulation_SPICE:VDC": "12"}, placed="Simulation_SPICE:VDC")
    text = workspace.root.read_text().replace('"Parts:Pad"', '""')
    flag = text.replace("Simulation_SPICE:VDC", "power:PWR_FLAG").replace("VDC_", "PWR_FLAG_")
    for other in (text, text.replace("Simulation", "Terrarium__Simulation"), flag):
        workspace.root.write_text(other)
        assert _waiting(workspace) == []
    own = text.replace("Simulation_SPICE", "Parts")
    for mark, waiting in (("", ["R1"]), ("(power)", []), ("(power global)", [])):
        workspace.root.write_text(own.replace('(symbol "Parts:VDC"', f'(symbol "Parts:VDC" {mark}'))
        assert _waiting(workspace) == waiting


def _circuit(nets):
    """KiCad's netlist of parts with two pins, from what is on each net, such as "R1.2 R3.1"."""
    joined, pins = {}, {}
    for net, places in nets.items():
        for place in places.split():
            reference, number = place.split(".")
            pin = Pin(number, "", "passive", net)
            joined.setdefault(net, []).append((reference, pin))
            pins.setdefault(reference, []).append(pin)
    parts = {
        name: NetPart(name, "", "", "Parts:R", "/", True, True, tuple(found))
        for name, found in pins.items()
    }
    return Netlist(parts, joined, {}, None, {}, ())


@pytest.fixture
def laid_out(workspace, monkeypatch):
    """Lays out R1 and R2, and gives another part no footprint. Says what kt finds then."""

    def find(reference="R3", symbol="Parts:R", nets=None, *others, loose=()):
        _part(workspace, cache={"Parts:R": "12", symbol: "12"})
        text = workspace.root.read_text().rstrip().removesuffix(")")
        placed = text[text.index('(symbol (lib_id "Parts:R")') :]
        bare = placed.replace("Parts:Pad", "").replace('(lib_id "Parts:R")', f'(lib_id "{symbol}")')
        names = [reference, *others]
        more = [placed.replace('"R1"', '"R2"'), *(bare.replace('"R1"', f'"{n}"') for n in names)]
        workspace.root.write_text(f"{text} {' '.join(more)})")
        _on_board(workspace, ("R1", "Parts:Pad"), ("R2", "Parts:Pad"), *loose)
        read = _circuit(nets) if nets else "no netlist"
        monkeypatch.setattr("kicad_terrarium.core.audit.read_netlist", lambda *_a, **_k: read)
        report = audit_project(workspace.root)
        assert report.without_footprint == []
        found = [*report.findings, *report.questions]
        return [(item.level, item.message) for item in found if item.code == "unassigned-footprint"]

    return find


BETWEEN = {"A": "R1.2 {}.1", "B": "{}.2 R2.1"}


def _between(reference, **more):
    return {**{net: places.format(reference) for net, places in BETWEEN.items()}, **more}


def test_a_part_that_the_board_needs_was_forgotten_there(laid_out, workspace):
    assert laid_out(nets=_between("R3")) == [
        ("error", "R3 (Parts:R) has no footprint [board.kicad_sch]")
    ]
    shown = CliRunner().invoke(app, ["audit", str(workspace.root)])
    assert shown.exit_code == 1
    assert "parts without a footprint\n    board.kicad_sch   R3\n" in shown.stdout
    assert "\n  kt fit " in shown.stdout
    one = {"A": "R1.2 R3.1 J1.1", "B": "R3.2 R2.1"}
    assert [level for level, _message in laid_out(nets=one)] == ["error"]


@pytest.mark.parametrize(
    ("reference", "symbol", "nets"),
    [
        ("R3", "Parts:R", None),
        ("R3", "Parts:R", {"A": "R1.2 R2.1", "B": "R3.1 R3.2"}),
        ("R3", "Parts:R", {"A": "R1.2 R3.1 J1.1", "B": "R3.2 R2.1 TP4.1"}),
        ("T1", "Parts:R", {"A": "R1.2 T1.1 R2.1"}),
        ("M1", "Parts:R", _between("M1")),
        ("SW12", "Parts:R", _between("SW12")),
        ("J?", "Parts:R", _between("J?")),
        ("R3", "Connector:R", _between("R3")),
        ("R3", "Terrarium__Connector_Generic:R", _between("R3")),
    ],
)
def test_a_part_that_the_board_can_do_without_may_have_no_footprint(
    laid_out, reference, symbol, nets
):
    """People wire it by hand, or it connects nothing, such as an antenna."""
    [(level, message)] = laid_out(reference, symbol, nets)
    assert level == "question"
    assert message == (
        f"{reference} has no footprint. Does it belong on the board? If not, tick 'Exclude from "
        "board' in its properties"
    )


def test_a_logo_on_the_board_doesnt_hide_a_forgotten_part(laid_out):
    """It can be a footprint without a link to a library, and such a part has no link either."""
    found = laid_out("R3", "Parts:R", _between("R3"), loose=[("LOGO1", "")])
    assert [level for level, _message in found] == ["error"]


@pytest.mark.parametrize(
    ("reference", "symbol", "nets"),
    [
        ("TP1", "Parts:R", {"A": "R1.2 TP1.1 R2.1"}),
        ("CLOCK1", "Connector:TestPoint", {"A": "R1.2 CLOCK1.1 J1.1"}),
        ("CLOCK1", "Connector:TestPoint", None),
        ("T1", "Connector:TestPoint_2Pole", _between("T1")),
    ],
)
def test_a_test_point_is_nowhere_but_on_the_board(laid_out, reference, symbol, nets):
    """Its symbol is in KiCad's library for plugs, but no wire leads to it."""
    assert laid_out(reference, symbol, nets) == [
        (
            "error",
            f"{reference} has no footprint. If it isn't meant to be a pad on the board, tick "
            "'Exclude from board' in its properties",
        )
    ]


@pytest.mark.parametrize("name", ["Testpad-Jig__", "Terrarium__", ""])
def test_a_copy_is_judged_by_its_name_in_kicad(laid_out, workspace, name):
    """The name that a project gives its copies says nothing, and a pasted part has another one."""
    workspace.table(
        ("Testpad-Jig__Own", "${KIPRJMOD}/Own.kicad_sym", '(descr "Managed by kicad-terrarium")')
    )
    [(level, _message)] = laid_out("R3", f"{name}Connector_Generic:R", _between("R3"))
    assert level == "question"
    [(level, _message)] = laid_out("CLOCK1", f"{name}Connector:TestPoint")
    assert level == "error"


def test_test_points_without_a_footprint_share_a_message(laid_out):
    [(level, message)] = laid_out("TP10", "Parts:R", None, "TP2")
    assert level == "error"
    assert message == (
        "TP2 and TP10 have no footprint. If they aren't meant to be pads on the board, tick "
        "'Exclude from board' in their properties"
    )


def test_parts_that_may_be_beside_the_board_share_a_question(laid_out):
    [(level, message)] = laid_out("M1", "Parts:R", None, "J2")
    assert level == "question"
    assert message == (
        "J2 and M1 have no footprint. Do they belong on the board? If not, tick 'Exclude from "
        "board' in their properties"
    )


@pytest.fixture
def judged(workspace, monkeypatch):
    """What kt says about one part, with its symbol, its footprint and the nets of its pins."""

    def judge(reference, symbol, footprint, nets, *others, asks_for="", drawing="", description=""):
        pads = " ".join(f'(pad "{number}" smd)' for number, _name in enumerate(symbol, 1))
        placed = f'(footprint "{footprint}" (property "Reference" "{reference}") {pads})'
        workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")
        pins = " ".join(
            f'(pin passive line (at {-5 if number == 1 else 5} 0 0) (name "{called}")'
            f' (number "{number}"))'
            for number, called in enumerate(symbol, 1)
        )
        workspace.root.write_text(
            f'''(kicad_sch (version 20250114) (lib_symbols (symbol "Lib:X"
            (property "Footprint" "{asks_for}") (symbol "X_1_1" {pins} {drawing})))
            (symbol (lib_id "Lib:X") (property "Reference" "{reference}")
              (property "Footprint" "{footprint}") (property "Description" "{description}")))'''
        )
        found = tuple(
            Pin(str(number), called, "passive", net)
            for number, (called, net) in enumerate(zip(symbol, nets, strict=True), 1)
        )
        part = NetPart(reference, "", footprint, "Lib:X", "/", True, True, found, description)
        joined = {}
        for one in (part, *others):
            for pin in one.pins:
                joined.setdefault(pin.net, []).append((one.reference, pin))
        parts = {one.reference: one for one in (part, *others)}
        netlist = Netlist(parts, joined, {}, None, {}, ())
        monkeypatch.setattr("kicad_terrarium.core.audit.read_netlist", lambda *_a, **_k: netlist)
        report = audit_project(workspace.root)
        return [(item.level, item.code) for item in [*report.findings, *report.questions]]

    return judge


def test_only_the_names_of_a_transistor_can_be_wrong(judged):
    package = "Package_TO_SOT_SMD:SOT-23"
    assert judged("Q1", "BCE", package, ["IN", "GND", "OUT"]) == [("question", "wrong-pin-order")]
    assert judged("Q1", "BCE", package, ["IN", "OUT", "GND"]) == [("error", "wrong-pin-order")]
    pull_up = a_resistor("R1", "OUT", "+5V")
    one = judged("Q1", "BCE", package, ["IN", "GND", "OUT"], pull_up, description="NPN")
    assert one == [("question", "wrong-pin-order")]
    other = judged("Q1", "BEC", package, ["IN", "OUT", "GND"], pull_up, description="NPN")
    assert other == [("question", "reversed-part")]


@pytest.mark.parametrize("reversed_supply", ["VBUS", "VIN"])
def test_a_p_channel_transistor_can_have_its_drain_at_the_supply(judged, reversed_supply):
    """That is how it protects against a reversed battery, so its wires say nothing."""
    package, nets = "Package_TO_SOT_SMD:SOT-23", ["GND", reversed_supply, "OUT"]
    for name in ("Q_PMOS_GDS", "AO3401A, a P-Channel MOSFET"):
        found = judged("Q1", "GDS", package, nets, description=name)
        assert found == [("error", "wrong-pin-order")]


def test_a_chip_on_a_row_of_pins_stands_for_a_module(judged):
    header, pins = "Connector_PinHeader_2.54mm:PinHeader_1x03", ["GND", "OUT", "VCC"]
    nets, asks_for = ["+5V", "A", "GND"], "Package_TO_SOT_SMD:SOT-23"
    assert judged("U1", pins, header, nets, asks_for=asks_for) == [("question", "supply-mixed-up")]
    assert judged("U1", pins, header, nets) == [("error", "supply-mixed-up")]
    assert judged("U1", pins, header, nets, asks_for=header) == [("error", "supply-mixed-up")]


@pytest.mark.parametrize(
    ("names", "footprint", "nets", "found"),
    [
        ("AK", "Diode_SMD:D_SMA", ["VBUS", "OUT"], ("error", "reversed-diode")),
        ("AK", "Diode_SMD:D_SMA", ["GND", "VBUS"], ("error", "reversed-diode")),
        ("AK", "Diode_SMD:D_SMA", ["VBUS", "GND"], ("question", "reversed-diode")),
        ("KA", "Diode_SMD:D_SMA", ["GND", "VBUS"], ("error", "reversed-part")),
        ("AK", "LED_SMD:LED_0603_1608Metric", ["LIT", "GND"], ("error", "reversed-diode")),
        ("AK", "LED_SMD:LED_0603_1608Metric", ["GND", "LIT"], ("question", "reversed-diode")),
        ("AK", "LED_SMD:LED_0603_1608Metric", ["LIT", "VBUS"], ("question", "reversed-diode")),
    ],
)
def test_two_mistakes_with_a_diode_can_make_it_right_again(judged, names, footprint, nets, found):
    """If its symbol and its connections are both the wrong way round, the board is right."""
    assert judged("D1", names, footprint, nets) == [found]


@pytest.mark.parametrize(("tip", "is_wrong"), [(-1, True), (1, False)])
def test_the_drawing_of_a_diode_says_which_way_round_it_is(judged, tip, is_wrong):
    corners = f"(xy {-tip} 1) (xy {-tip} -1) (xy {tip} 0) (xy {-tip} 1)"
    drawing = f"(polyline (pts {corners}))"
    found = judged("D1", ["", ""], "Mine:D", ["GND", "+5V"], drawing=drawing)
    assert found == [("error", "reversed-part")] * is_wrong


def test_parts_with_the_same_mistake_share_a_message(workspace):
    """Even if kt knows something else about one of them, such as where it is on the board."""
    _part(workspace, cache={"Parts:R": "129"})
    text = workspace.root.read_text().rstrip().removesuffix(")")
    second = text[text.index('(symbol (lib_id "Parts:R")') :].replace('"R1"', '"R2"')
    workspace.root.write_text(f"{text} {second})")
    _on_board(workspace, ("R2", "Parts:Pad"))
    [finding] = audit_project(workspace.root).findings
    assert finding.message == "R1 and R2: pin 9 of R has no pad on Parts:Pad"


def _level_of_a_lost_pin(workspace, monkeypatch, pin, pads, library):
    """What kt says about the third pin of a part, which is on GND and has no pad on the board."""
    body = " ".join(f'(pad "{number}" smd)' for number in library)
    _part(workspace, cache={"Parts:R": ["1", "2", pin]}, body=body)
    part, plug = (
        f'"Parts:Pad" (property "Reference" "R1") {pads}',
        '"P" (property "Reference" "J1")',
    )
    workspace.board.write_text(
        f"(kicad_pcb (version 20241229) (footprint {part}) (footprint {plug}))"
    )
    netlist = _circuit({"/A": "R1.1 J1.1", "/B": "R1.2 J1.2", "/GND": f"R1.{pin} J1.3"})
    monkeypatch.setattr("kicad_terrarium.core.audit.read_netlist", lambda *_a, **_k: netlist)
    report = audit_project(workspace.root)
    found = [*report.findings, *report.questions, *report.updates]
    [level] = [item.level for item in found if item.code == "pin-pad-mismatch"]
    return level


@pytest.mark.parametrize(
    ("pin", "pad", "written", "library", "level"),
    [
        ("4", "3", "", "123", "note"),
        ("4", "3", '(pinfunction "GND") (pintype "power_in")', "123", "error"),
        ("4", "3", '(pintype "passive")', "123", "error"),
        ("4", "3", '(pinfunction "GND") (pintype "power_in")', "1234", "note"),
        ("3", "MP", "", "12", "error"),
        ("SH", "MP", "", "12", "note"),
    ],
)
def test_only_a_net_given_on_the_board_excuses_a_pin_without_a_pad(
    workspace, monkeypatch, pin, pad, written, library, level
):
    """KiCad writes the pin beside a net from the schematic. Then the symbol has changed since."""
    pads = (
        '(pad "1" smd (net "A") (pintype "passive")) (pad "2" smd (net "B") (pintype "passive"))'
        f' (pad "{pad}" smd (net "/GND") {written})'
    )
    assert _level_of_a_lost_pin(workspace, monkeypatch, pin, pads, library) == level


@pytest.mark.parametrize(("pad", "level"), [("3", "error"), ("", "note")])
def test_a_board_without_the_names_of_pins_doesnt_say_who_gave_a_net(
    workspace, monkeypatch, pad, level
):
    """A script can have made it. But no pin ever leads to a pad without a number."""
    pads = f'(pad "1" smd (net "A")) (pad "2" smd (net "B")) (pad "{pad}" smd (net "/GND"))'
    assert _level_of_a_lost_pin(workspace, monkeypatch, "4", pads, "123") == level


@pytest.mark.parametrize(
    ("ends", "there", "level"),
    [
        ("U2.1", "R1 U2", "error"),
        ("U2.1", "R1", "question"),
        ("U2.1 U3.1", "R1 U3", "error"),
        ("U2.1", "R9", "error"),
        ("", "R9", "question"),
    ],
)
def test_a_pin_only_needs_a_pad_if_something_waits_for_it(
    workspace, monkeypatch, ends, there, level
):
    """On a board that is laid out, that is what is there. Before that, everything may come."""
    _part(workspace, cache={"Parts:R": "123"}, body='(pad "1" smd) (pad "2" smd)')
    parts = "".join(
        f'(footprint "Parts:Pad" (property "Reference" "{name}") (pad "1" smd) (pad "2" smd))'
        for name in there.split()
    )
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {parts})")
    netlist = _circuit({"/A": "R1.1 J1.1", "/B": "R1.2 J1.2", "/C": f"R1.3 {ends}"})
    monkeypatch.setattr("kicad_terrarium.core.audit.read_netlist", lambda *_a, **_k: netlist)
    report = audit_project(workspace.root)
    [found] = [*report.findings, *report.questions]
    assert (found.code, found.level) == ("pin-pad-mismatch", level)


@pytest.mark.parametrize("size", ["6 6", "1 1"])
def test_a_tab_that_only_the_board_has_is_a_thermal_pad_as_well(workspace, monkeypatch, size):
    """The library of the footprint may be lost. Then the board says how large its pads are."""
    text = """(kicad_sch (version 20250114)
        (lib_symbols (symbol "Parts:LDO" (symbol "LDO_1_1"
            (pin power_in line (name "IN") (number "1"))
            (pin power_in line (name "GND") (number "2"))
            (pin power_in line (name "PAD") (number "3")))))
        (symbol (lib_id "Parts:LDO") (property "Reference" "U1")
            (property "Footprint" "Gone:TO-252")))"""
    workspace.root.write_text(text)
    workspace.board.write_text(
        """(kicad_pcb (version 20241229) (footprint "Gone:TO-252" (layer "F.Cu") (at 9 9)
            (property "Reference" "U1")
            (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))
            (pad "2" smd rect (at 0 5) (size SIZE) (layers "F.Cu"))))""".replace("SIZE", size)
    )
    netlist = _circuit({"/VIN": "U1.1 J1.1", "/GND": "U1.2 U1.3 J1.2"})
    monkeypatch.setattr("kicad_terrarium.core.audit.read_netlist", lambda *_a, **_k: netlist)
    report = audit_project(workspace.root)
    found = [item for item in report.questions if item.code == "pin-pad-mismatch"]
    assert [item.level for item in found] == ["question"] * (size == "1 1")


@pytest.mark.parametrize(
    ("value", "level"),
    [
        ("LM358", "error"),
        ("LM358DR", "error"),
        ("", "error"),
        ("LM2904", "question"),
        ("my amplifier", "question"),
    ],
)
def test_a_symbol_taken_for_another_part_can_have_too_many_pins(
    workspace, monkeypatch, value, level
):
    """Nobody has connected the last one here. With its own part, a chip misses a lead."""
    _part(
        workspace,
        cache={"Parts:LM358": "123"},
        placed="Parts:LM358",
        extra=f'(property "Value" "{value}")',
    )
    text = workspace.root.read_text().replace('"R1"', '"U1"')
    workspace.root.write_text(text.replace('"Parts:Pad"', '"Package_SO:SOIC"'))
    kicads = workspace.machine / "footprints"
    monkeypatch.setenv("KICAD10_FOOTPRINT_DIR", str(kicads))
    workspace.footprint(kicads / "Package_SO.pretty", "SOIC", '(pad "1" smd) (pad "2" smd)')
    workspace.table(("Package_SO", "${KICAD10_FOOTPRINT_DIR}/Package_SO.pretty", ""), kind="fp")
    netlist = _circuit({"/A": "U1.1 J1.1", "/B": "U1.2 J1.2", "/C": "U1.3"})
    monkeypatch.setattr("kicad_terrarium.core.audit.read_netlist", lambda *_a, **_k: netlist)
    report = audit_project(workspace.root)
    [found] = [*report.findings, *report.questions]
    assert (found.code, found.level) == ("pin-pad-mismatch", level)


def test_a_lost_library_only_matters_for_a_part_with_pins(workspace):
    """The marks for a tool, such as the tabs of a panel, are drawn as parts, too."""
    for pins, codes in (("12", ["unchecked-footprints"]), ("", [])):
        _part(workspace, cache={"Parts:R": pins})
        _on_board(workspace, ("X1", "Parts:Pad"))
        text = workspace.root.read_text().replace('"Parts:Pad"', '"Gone:Tab"')
        workspace.root.write_text(text)
        assert _codes(workspace) == codes


@pytest.mark.parametrize(
    ("place", "reference", "is_wrong"), [("0 0", "K1", 0), ("0 5", "K1", 1), ("0 0", "U1", 1)]
)
def test_a_pin_on_top_of_another_one_needs_no_pad(workspace, place, reference, is_wrong):
    """KiCad joins the two in the sheet. A chip may need every pad all the same."""
    _part(workspace, cache={"Parts:R": "12"})
    drawn = "".join(
        f'(pin passive line (at {spot} 0) (name "") (number "{number}"))'
        for number, spot in (("1", "0 0"), ("2", "10 0"), ("14", place))
    )
    label = '(label "A" (at {} 0)) (label "B" (at 10 0 0)) (label "C" (at 0 -5 0))'.format("0 0")
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:R" (symbol "R_1_1" {drawn})))'
        f' {label} (symbol (lib_id "Parts:R") (at 0 0 0) (unit 1)'
        f' (property "Reference" "{reference}") (property "Footprint" "Parts:Pad")))'
    )
    assert _codes(workspace) == ["pin-pad-mismatch"] * is_wrong


@pytest.mark.parametrize("written", ["", "Pad", "Gone:Pad", "Parts:Other"])
def test_a_footprint_that_is_on_the_board_needs_no_library(workspace, written):
    """The board has its own copy, so only `verify` has to look for the library."""
    _part(workspace, cache={"Parts:R": "12"})
    text = workspace.root.read_text()
    workspace.root.write_text(text.replace('"Parts:Pad"', f'"{written}"'))
    lost = ["unchecked-footprints"] if written else []
    _on_board(workspace, ("R2", "Parts:Pad"))
    assert _codes(workspace) == lost
    _on_board(workspace, ("R2", written or "Parts:Pad"))
    assert _codes(workspace) == []
    for name in (written, "Elsewhere:Pad"):
        _on_board(workspace, ("R1", name or "Parts:Pad"))
        assert _waiting(workspace) == []
    workspace.root.write_text(workspace.root.read_text().replace('(number "2")', '(number "3")'))
    assert _codes(workspace) == ["pin-pad-mismatch"]


@pytest.mark.parametrize("written", ["", "Pad", "Gone:Pad", "Parts:Other"])
def test_an_empty_board_needs_no_footprints_yet(workspace, written):
    """Whoever only draws a circuit so far has chosen no footprints, and that is no mistake.

    A name that leads nowhere is worth a word, because somebody or something has made it up.
    """
    _part(workspace, cache={"Parts:R": "12"})
    text = workspace.root.read_text()
    workspace.root.write_text(text.replace('"Parts:Pad"', f'"{written}"'))
    for board in (None, "(kicad_pcb (version 20241229))"):
        if board is not None:
            workspace.board.write_text(board)
        report = audit_project(workspace.root)
        assert report.without_footprint == ([] if written else ["R1"])
        found = [(item.level, item.code) for item in report.findings]
        assert found == [("warning", "unchecked-footprints")] * bool(written)


def test_a_symbol_without_pins_needs_no_footprint(workspace):
    _part(workspace, cache={"Parts:Heatsink": ""}, placed="Parts:Heatsink")
    workspace.root.write_text(workspace.root.read_text().replace('"Parts:Pad"', '""'))
    assert _codes(workspace) == []


def test_a_library_outside_the_project_is_left_to_verify(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    folder = workspace.machine / "Mine.pretty"
    workspace.footprint(folder, "Pad", '(pad "1" smd) (pad "2" smd)')
    workspace.table(("Mine", folder, ""), kind="fp", where="machine")
    workspace.root.write_text(workspace.root.read_text().replace('"Parts:Pad"', '"Mine:Pad"'))
    assert _codes(workspace) == []
    assert "external-library" in {item.code for item in verify_project(workspace.root).diagnostics}


def test_what_kicad_6_kept_in_the_root_sheet_counts(workspace):
    """Its parts can have an empty field, or the reference that they had in another project."""
    _part(workspace, cache={"Parts:R": "123"})
    _on_board(workspace, ("X1", "Parts:Pad"))
    text = workspace.root.read_text().replace("20250114", "20211123").rstrip().removesuffix(")")
    text = text.replace('"Parts:Pad"', '""').replace('"R1"', '"R?"')
    text = text.replace('(lib_id "Parts:R")', '(lib_id "Parts:R") (uuid "a1")')
    child = workspace.project / "child.kicad_sch"
    child.write_text(f"{text})")
    names = '(property "Sheet name" "S") (property "Sheet file" "child.kicad_sch")'

    def found(path, *fields):
        kept = " ".join(f"({name} {value})" for name, value in fields)
        table = f'(symbol_instances (path "{path}" {kept}))'
        workspace.root.write_text(
            f"(kicad_sch (version 20211123) (lib_symbols) (sheet (uuid s1) {names}) {table})"
        )
        return [(item.code, item.message[:4]) for item in audit_project(workspace.root).findings]

    fields = ("reference", '"R7"'), ("unit", 1), ("value", '"1k"'), ("footprint", '"Parts:Pad"')
    assert found("/s1/a1", *fields) == [("pin-pad-mismatch", "R7: ")]
    assert found("/s1/a2", *fields) == [] and _waiting(workspace) == ["R?"]
    assert found("/s1/a1", *fields[:2]) == [] and _waiting(workspace) == ["R7"]


def test_every_use_of_a_sheet_from_kicad_6_has_parts_of_its_own(workspace):
    _part(workspace, cache={"Parts:R": "123"})
    text = workspace.root.read_text().replace("20250114", "20211123")
    text = text.replace('(lib_id "Parts:R")', '(lib_id "Parts:R") (uuid "a1") (unit 1)')
    (workspace.project / "child.kicad_sch").write_text(text)
    names = '(property "Sheet name" "S") (property "Sheet file" "child.kicad_sch")'
    children = " ".join(f"(sheet (uuid {name}) {names})" for name in ("s1", "s2"))
    kept = " ".join(
        f'(path "/{sheet}/a1" (reference "{reference}") (unit 1) (value "") (footprint ""))'
        for sheet, reference in (("s1", "R1"), ("s2", "R2"))
    )
    workspace.root.write_text(
        f'(kicad_sch (version 20211123) (uuid "r") (lib_symbols) {children}'
        f" (symbol_instances {kept}))"
    )
    _on_board(workspace, ("X1", "Parts:Pad"))
    [found] = audit_project(workspace.root).findings
    assert found.message == "R1 and R2: pin 3 of R has no pad on Parts:Pad"
    tree = read_sheet_tree(workspace.root)
    assert doubled_references(read_sheets(tree), tree.places) == {}


def _child(name, *settings):
    file = f'(property "Sheet name" "S") (property "Sheet file" "{name}.kicad_sch")'
    return f"(sheet {' '.join(settings)} (uuid {name}{len(settings)}) {file})"


@pytest.mark.parametrize(
    ("children", "is_checked"),
    [
        ([_child("part")], 1),
        ([_child("part", "(on_board no)")], 0),
        ([_child("part", "(on_board yes)", "(dnp yes)")], 0),
        ([_child("part"), _child("part", "(on_board no)")], 1),
        ([_child("middle", "(dnp yes)")], 0),
        ([_child("middle", "(dnp no)")], 1),
    ],
)
def test_a_sheet_can_be_left_off_the_board_as_a_whole(workspace, children, is_checked):
    _part(workspace, cache={"Parts:R": "123"})
    (workspace.project / "part.kicad_sch").write_text(workspace.root.read_text())
    workspace.sheet(path=workspace.project / "middle.kicad_sch", extra=_child("part"))
    workspace.sheet(extra=" ".join(children))
    assert _codes(workspace) == ["pin-pad-mismatch"] * is_checked
    assert len(datasheet_worklist(workspace.root).candidates) == is_checked


@pytest.mark.parametrize(
    ("names", "settings", "named"),
    [
        (("R1", "R101"), (), "R1 and R101: "),
        (("R1", "R101"), ("(on_board no)",), "R1: "),
        (("R1", "R1"), (), "R1: "),
    ],
)
def test_a_sheet_that_is_used_twice_has_its_parts_twice(workspace, names, settings, named):
    _part(workspace, cache={"Parts:R": "123"})
    text = workspace.root.read_text().replace("20250114)", '20250114) (uuid "x")', 1)
    first, second = _child("part"), _child("part", "(at 1 1)", *settings)
    paths = "".join(
        f'(path "/root/part{number}" (reference "{name}") (unit 1))'
        for number, name in zip((0, 1 + len(settings)), names, strict=True)
    )
    part = workspace.project / "part.kicad_sch"
    part.write_text(text.replace('"R1")', f'"R1") (instances (project "board" {paths}))'))
    workspace.sheet(extra=f"{first} {second}")
    root = workspace.root.read_text().replace("20250114)", '20250114) (uuid "root")', 1)
    workspace.root.write_text(root)
    [finding] = audit_project(workspace.root).findings
    assert finding.message.startswith(named)


def test_a_symbol_without_a_library_is_checked_like_any_other(workspace):
    """KiCad opens such a sheet from a script without a word."""
    _part(workspace, cache={"R": "123"}, placed="R")
    [finding] = audit_project(workspace.root).findings
    assert (finding.code, finding.message[:13]) == ("pin-pad-mismatch", "R1: pin 3 of ")


def test_what_only_matters_to_others_is_left_to_verify(workspace):
    _part(
        workspace, cache={"Parts:R": "12"}, body='(pad "1" smd) (pad "2" smd) (model "/gone.step")'
    )
    workspace.sheet("Device:R", path=workspace.project / "stray.kicad_sch")
    assert _codes(workspace) == []

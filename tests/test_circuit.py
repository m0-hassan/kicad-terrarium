"""The circuit in short form, from netlists as KiCad writes them. KiCad itself isn't needed."""

import json
import sys
from pathlib import Path

import pytest

from kicad_terrarium.core import circuit, kicad, netlist
from kicad_terrarium.core.circuit import describe_circuit
from kicad_terrarium.core.netlist import parse_netlist
from kicad_terrarium.core.parity import board_differences
from kicad_terrarium.core.project import SheetTree
from kicad_terrarium.core.report import circuit_data

PASSIVE = {"1": "", "2": ""}


def _part(reference, value, pins, nets, *, symbol="Device:R", footprint="", sheet="/", marks=()):
    """A part with its pins, each written as "name" or "name/type", and the net of each."""
    source = 'lib="{}" part="{}"'.format(*(f"{symbol}-{reference}".split(":", 1)))
    pins = {number: f"{name}/passive".split("/")[:2] for number, name in pins.items()}
    listed = "".join(
        f'<pin num="{number}" name="{name}" type="{kind}"/>'
        for number, (name, kind) in pins.items()
    )
    component = (
        f'<comp ref="{reference}"><value>{value}</value><footprint>{footprint}</footprint>'
        f'<libsource {source}/><sheetpath names="{sheet}"/>'
        + "".join(f'<property name="{mark}"/>' for mark in marks)
        + "</comp>"
    )
    nodes = {}
    for number, net in nets.items():
        name, kind = pins.get(number, ("", "passive"))
        shown = f' pinfunction="{name}_{number}"' if name else ""
        node = f'<node ref="{reference}" pin="{number}"{shown} pintype="{kind}"/>'
        nodes.setdefault(net, []).append(node)
    return component, f"<libpart {source}><pins>{listed}</pins></libpart>", nodes


def _resistor(reference, value, one, two, **others):
    return _part(reference, value, PASSIVE, {"1": one, "2": two}, **others)


def _netlist(*parts):
    nets: dict[str, list[str]] = {}
    for _component, _library, connected in parts:
        for net, nodes in connected.items():
            nets.setdefault(net, []).extend(nodes)
    return (
        f"<export><components>{''.join(part[0] for part in parts)}</components>"
        f"<libparts>{''.join(part[1] for part in parts)}</libparts><nets>"
        + "".join(f'<net name="{name}">{"".join(nodes)}</net>' for name, nodes in nets.items())
        + "</nets></export>"
    )


def _rules(*items):
    sheets = [
        {
            "violations": [
                {
                    "type": kind,
                    "severity": level,
                    "description": message,
                    "items": [{"description": place} for place in places],
                }
                for kind, level, message, *places in items
            ]
        }
    ]
    return json.dumps({"sheets": sheets})


NO_FINDINGS = _rules()


@pytest.fixture
def show(tmp_path, monkeypatch):
    """The short form of a project whose netlist consists of these parts."""

    def run(*parts, wanted=(), board="", symbols="", sheet="", rules=NO_FINDINGS, doubled=None):
        root = tmp_path / "board.kicad_sch"
        root.write_text(f"(kicad_sch (version 20250114) (lib_symbols {symbols}) {sheet})")
        if board:
            root.with_suffix(".kicad_pcb").write_text(board)
        found = parse_netlist(_netlist(*parts), rules, doubled or {})
        monkeypatch.setattr(circuit, "read_netlist", lambda root, tree, sheets: found)
        return describe_circuit(root, wanted)

    return run


def _lines(report, title):
    return next(block.lines for block in report.blocks if block.title.startswith(title))


def _chip(nets, reference="U1", pins=None, **others):
    pins = pins or {number: f"P{number}X" for number in nets}
    return _part(reference, "CHIP", pins, nets, symbol="Lib:CHIP", footprint="Lib:SO", **others)


def _pad(name, net=""):
    return f'(pad "{name}" smd rect (at 0 0) (size 1 1)' + (f' (net "{net}"))' if net else ")")


def _on_board(reference, footprint, *pads):
    body = f'(property "Reference" "{reference}") {" ".join(pads)}'
    return f'(footprint "{footprint}" (layer "F.Cu") {body})'


def _board(*footprints):
    return f"(kicad_pcb (version 20241229) {' '.join(footprints)})"


def test_a_resistor_is_shown_with_its_other_end(show):
    report = show(_chip({"1": "FB", "2": "GND"}), _resistor("R1", "10k", "FB", "+5V"))
    assert _lines(report, "U1") == ("1 P1X = FB: R1 10k > +5V", "2 P2X = GND")


def test_the_text_goes_on_through_parts_in_series(show):
    report = show(
        _chip({"1": "Net-(U1-P1X)", "2": "GND"}),
        _resistor("R1", "10k", "Net-(U1-P1X)", "Net-(R1-Pad2)"),
        _resistor("C1", "1n", "Net-(R1-Pad2)", "GND"),
    )
    assert _lines(report, "U1")[0] == "1 P1X: R1 10k > C1 1n > GND"


def test_a_ring_of_small_parts_comes_to_an_end(show):
    report = show(
        _chip({"1": "Net-(A)", "2": "Net-(A)"}),
        _resistor("R1", "1k", "Net-(A)", "Net-(B)"),
        _resistor("R2", "2k", "Net-(B)", "Net-(A)"),
    )
    first, *_others = _lines(report, "U1")
    assert first.startswith("1 P1X, 2 P2X: R1 1k > R2 2k > ")


def test_an_unnamed_net_with_several_parts_names_their_pins(show):
    report = show(
        _chip({"1": "Net-(U1-P1X)", "2": "GND"}),
        _resistor("L1", "4u7", "Net-(U1-P1X)", "Net-(L1-Pad2)"),
        _resistor("R1", "1k", "Net-(L1-Pad2)", "GND"),
        _chip({"3": "Net-(L1-Pad2)", "4": "GND"}, "U2", {"3": "EN/input", "4": "GND"}),
    )
    assert _lines(report, "U1")[0] == "1 P1X: L1 4u7 > R1.1 & U2.3 EN (in)"


def test_inputs_and_outputs_are_marked_on_both_sides(show):
    report = show(
        _chip({"1": "TX", "2": "GND"}, "U1", {"1": "TXD/output", "2": "GND/power_in"}),
        _chip({"5": "TX", "6": "GND"}, "U2", {"5": "D/input", "6": "GND/power_in"}),
    )
    assert _lines(report, "U1") == ("1 TXD (out) = TX: U2.5 D (in)", "2 GND = GND")
    assert _lines(report, "U2")[0] == "5 D (in) = TX: U1.1 TXD (out)"


def test_pins_on_one_net_share_a_line_and_open_pins_come_last(show):
    pins = {"10": "GND", "2": "GND", "1": "~{RESET}", "3": "V_{DD}", "4": "NC"}
    nets = {"10": "GND", "2": "GND", "1": "RST", "3": "+3V3", "4": "unconnected-(U1-NC-Pad4)"}
    report = show(_chip(nets, "U1", pins))
    assert _lines(report, "U1") == (
        "1 ~RESET = RST: nothing else",
        "2 10 GND = GND",
        "3 VDD = +3V3",
        "open: 4 NC",
    )


def test_the_side_of_a_diode_and_of_an_electrolytic_capacitor_is_named(show):
    report = show(
        _chip({"1": "SW", "2": "GND"}),
        _part("D1", "SS34", {"1": "K", "2": "A"}, {"1": "SW", "2": "GND"}, symbol="Device:D"),
        _part("D2", "SM6T", {"1": "A1", "2": "A2"}, {"1": "GND", "2": "SW"}, symbol="Diode:SM6T"),
        _resistor("C1", "10u", "GND", "SW", symbol="Device:C_Polarized"),
        _resistor("C2", "22u", "GND", "SW", symbol="Device:C", footprint="Lib:CP_Elec_5x5"),
        _resistor("C3", "1u", "GND", "SW", symbol="Device:C", footprint="Lib:C_0603"),
    )
    assert _lines(report, "U1")[0] == (
        "1 P1X = SW: C1.- 10u > GND, C2.2 22u > GND, C3 1u > GND, D1.K SS34 > GND, D2.2 SM6T > GND"
    )


def test_a_part_that_is_not_fitted_says_so(show):
    report = show(
        _chip({"1": "EN", "2": "GND"}, marks=["dnp"]),
        _resistor("R1", "10k", "EN", "GND", marks=["dnp"]),
    )
    assert report.blocks[0].title == "U1 CHIP (DNP), SO"
    assert _lines(report, "U1")[0] == "1 P1X = EN: R1 10k (DNP) > GND"


def test_connectors_batteries_and_test_points_are_ends(show):
    report = show(
        _part("J1", "IN", {"1": "Pin_1", "2": "Pin_2"}, {"1": "BAT", "2": "GND"}, symbol="C:J"),
        _part("TP1", "", {"1": "1"}, {"1": "BAT"}, symbol="Connector:TestPoint"),
        _resistor("BT1", "Cell", "BAT", "GND"),
        _resistor("W1", "Plug", "BAT", "GND", symbol="Connector_Generic:Conn_01x02"),
    )
    assert _lines(report, "J1") == ("1 = BAT: BT1.1, TP1.1, W1.1", "2 = GND")
    assert _lines(report, "Parts with one pin") == ("TP1 = BAT",)


def test_a_supply_lists_what_feeds_it_and_groups_equal_parts(show):
    report = show(
        _chip({"1": "+5V", "2": "+3V3"}, "U1", {"1": "VI/power_in", "2": "VO/power_out"}),
        _chip({"1": "+3V3", "2": "+1V8"}, "U2", {"1": "VDD/power_in", "2": "VDD/power_in"}),
        _resistor("C1", "100n", "+3V3", "GND"),
        _resistor("C2", "100n", "GND", "+3V3"),
        _resistor("R1", "10k", "+3V3", "RESET"),
    )
    assert _lines(report, "Supplies") == (
        "+1V8: only supply inputs",
        "+3V3: U1.2 VO, C1 C2 100n > GND, R1 10k > RESET",
        "+5V: only supply inputs",
    )


def test_a_net_with_many_pins_comes_at_the_end(show):
    chips = [_chip({"1": "SDA", "2": "GND"}, f"U{number}") for number in range(1, 10)]
    report = show(*chips)
    assert _lines(report, "U1") == ("1 P1X = SDA", "2 P2X = GND")
    assert _lines(report, "Supplies")[0].startswith("SDA: U1.1 U2.1 U3.1 U4.1 ")


def test_things_with_the_same_words_share_them(show):
    pins = {"1": "VDD", "2": "EN/input", "3": "VDD", "4": "NC", "5": "NC", "6": "", "7": ""}
    nets = {"1": "V", "2": "V", "3": "V", "6": "A", "7": "A"}
    small = [_resistor(f"C{number}", "1u", "GND", "V") for number in (1, 2)]
    report = show(_chip(nets, "U1", pins), *small, _part("J1", "", {"1": "", "2": ""}, {"1": "V"}))
    assert _lines(report, "U1") == (
        "1 3 VDD, 2 EN (in) = V: C1 C2 1u > GND, J1.1",
        "6, 7 = A: nothing else",
        "open: 4 5 NC",
    )


def test_a_net_has_the_name_on_its_label_unless_two_nets_share_it(show):
    nets = {"1": "/MCU/SDA{slash}TX", "2": "/MCU/EN", "3": "/Power/EN", "4": "/Power/FB"}
    report = show(_chip(nets), _resistor("R1", "1k", "/MCU/EN", "/Power/FB"))
    assert _lines(report, "U1") == (
        "1 P1X = SDA/TX: nothing else",
        "2 P2X = /MCU/EN: R1 1k > FB",
        "3 P3X = /Power/EN: nothing else",
        "4 P4X = FB: R1 1k > /MCU/EN",
    )


def test_no_part_is_left_out(show):
    report = show(_resistor("R1", "0R", "GND", "AGND"), _resistor("D1", "LED", "A", "B"))
    assert _lines(report, "Parts between two other nets") == (
        "D1 LED: 1 A, 2 B",
        "R1 0R: GND, AGND",
    )


def test_parts_are_grouped_by_sheet_if_there_are_several(show):
    report = show(
        _chip({"1": "A", "2": "GND"}, "U2", sheet="/Power/"),
        _chip({"1": "A", "2": "GND"}, "U10"),
        _chip({"1": "A", "2": "GND"}, "U1"),
    )
    assert [block.title for block in report.blocks][:5] == [
        "Sheet /",
        "U1 CHIP, SO",
        "U10 CHIP, SO",
        "Sheet /Power/",
        "U2 CHIP, SO",
    ]


def test_only_the_wanted_parts(show):
    parts = (_chip({"1": "A", "2": "GND"}), _resistor("R1", "1k", "A", "B"))
    report = show(*parts, wanted=["R1"])
    assert report.text() == ("R1 1k, no footprint\n  1 = A: U1.1 P1X\n  2 = B: nothing else")
    with pytest.raises(ValueError, match="board has no part or net called U7 or X"):
        show(*parts, wanted=["U7", "R1", "X"])


def test_a_net_can_be_asked_for_by_the_name_that_is_shown(show):
    nets = {"1": "+3V3", "2": "/MCU/EN", "3": "/Power/EN", "4": "/MCU/SDA"}
    chip = _chip(nets, "U1", {"1": "VDD/power_in", "2": "EN/input", "3": "ON", "4": "SDA"})
    parts = (chip, _resistor("R1", "1k", "+3V3", "/MCU/SDA"), _resistor("R2", "2k", "A", "B"))
    assert show(*parts, wanted=["+3V3"]).text() == "Nets\n  +3V3: U1.1 VDD, R1 1k > SDA"
    for name in ("SDA", "/MCU/SDA"):
        assert show(*parts, wanted=[name]).blocks[0].lines == ("SDA: U1.4 SDA, R1 1k > +3V3",)
    report = show(*parts, wanted=["EN", "R2"])
    assert [block.title for block in report.blocks] == ["R2 2k, no footprint", "Nets"]
    assert _lines(report, "Nets") == ("/MCU/EN: U1.2 EN (in)", "/Power/EN: U1.3 ON")


def test_the_rule_check_is_grouped_and_leaves_libraries_out(show):
    pin = "Symbol U1 Pin {} [IN, Input, Line]"
    rules = _rules(
        ("pin_not_driven", "error", "Input pin not driven", pin.format(1)),
        ("lib_symbol_mismatch", "warning", "Symbol doesn't match", "Symbol U1 [CHIP]"),
        ("pin_not_driven", "error", "Input pin not driven", pin.format(2)),
        ("pin_to_pin", "warning", "Two outputs", pin.format(1), pin.format(2)),
        ("endpoint_off_grid", "warning", "Off grid", "Wire"),
        ("label_dangling", "error", "Label not connected", "Label 'RX'"),
    )
    facts = show(_chip({"1": "A", "2": "B"}), rules=rules).facts
    assert facts[facts.index("KiCad's rule check (ERC) finds:") + 1 :] == (
        "  Input pin not driven (error): U1.1, U1.2",
        "  Two outputs (warning): U1.1 with U1.2",
        "  Label not connected (error): Label 'RX'",
    )
    assert "KiCad's rule check (ERC) finds nothing." in show(_chip({"1": "A"})).facts
    assert "KiCad's rule check (ERC) gave no result." in show(_chip({"1": "A"}), rules="").facts


def test_texts_on_the_sheet_come_along_on_one_line(show):
    sheet = r'(text "Set to 5 V\nwith R3") (text "ok") (text_box "Set to 5 V  with R3") (text "B")'
    assert (
        show(_chip({"1": "A"}), sheet=sheet).facts[-1] == "Texts on the sheets: Set to 5 V with R3"
    )


def test_what_kicad_says_about_a_part_comes_along():
    text = _netlist(_chip({"1": "A"}), _resistor("R1", "1k", "A", "B"))
    said = text.replace("<libsource", "<description>N-Channel</description><libsource", 1)
    parts = parse_netlist(said).parts
    assert [parts[name].description for name in ("U1", "R1")] == ["N-Channel", ""]


def test_the_board_is_compared_by_its_connections_not_by_names():
    parts = parse_netlist(
        _netlist(
            _chip({"1": "Net-(U1-FB)", "2": "GND", "3": "unconnected-(U1-NC-Pad3)"}),
            _resistor("R1", "1k", "Net-(U1-FB)", "GND", footprint="Lib:R"),
        )
    )
    chip = [_pad("1", "Net-(R1-Pad1)"), _pad("2", "GND"), _pad("3", "unconnected-(U1-Pad3)")]
    good = _on_board("R1", "Lib:R", _pad("1", "Net-(R1-Pad1)"), _pad("2", "GND"))
    assert board_differences(parts, _board(_on_board("U1", "Lib:SO", *chip), good)) == []
    assert board_differences(parts, _board(_on_board("U1", "SO", *chip), good)) == []


def _placed(marks="", **parts):
    """A board with these parts, each with the nets of its pads 1, 2 and so on."""
    return _board(
        *(
            _on_board(
                "" if reference == "nameless" else reference,
                "Lib:SO" if reference.startswith("U") else "Lib:R",
                *(_pad(str(number), net) for number, net in enumerate(nets, 1)),
                f"(attr smd {marks})" if reference == "R9" else "",
            )
            for reference, nets in parts.items()
        )
    )


@pytest.mark.parametrize(
    ("board", "expected"),
    [
        ({}, []),
        ({"R1": None}, ["R1 isn't on the board"]),
        ({"U1": ["VIN"]}, ["U1 has no pad 2 on the board"]),
        ({"R1": ["VIN", ""]}, ["R1.2 is open on the board, not on GND"]),
        ({"R1": ["VIN", "OLD"]}, ["R1.2 is open on the board, not on GND"]),
        (
            {"R1": ["GND", "VIN"]},
            ["R1.1 is on GND on the board, not on VIN", "R1.2 is on VIN on the board, not on GND"],
        ),
        (
            {"U1": ["GND", "GND"], "R1": ["GND", "GND"], "R2": ["GND", "GND"]},
            ["VIN and GND are one net on the board"],
        ),
        (
            {"U1": ["VIN", ""], "R1": ["VIN", ""], "R2": ["VIN", ""]},
            ["U1.2, R1.2 and R2.2 are open on the board, not on GND"],
        ),
        (
            {"U1": ["VIN", "GND", "VIN"]},
            ["U1.3 is on VIN on the board, but open in the schematic"],
        ),
        ({"R9": ["VIN", "GND"]}, ["only on the board: R9"]),
        ({"R9": ["VIN", "GND"], "marks": "board_only"}, []),
        ({"R9": ["", "OLD"]}, []),
        ({"nameless": ["GND"]}, ["only on the board: a part without a reference"]),
    ],
)
def test_what_the_board_has_otherwise(board, expected):
    chip = _chip({"1": "VIN", "2": "GND", "3": "unconnected-(U1-P3X-Pad3)"})
    small = (_resistor(name, "1k", "VIN", "GND", footprint="Lib:R") for name in ("R1", "R2"))
    parts = {"U1": ["VIN", "GND", ""], "R1": ["VIN", "GND"], "R2": ["VIN", "GND"], **board}
    parts = {name: nets for name, nets in parts.items() if nets is not None}
    assert board_differences(parse_netlist(_netlist(chip, *small)), _placed(**parts)) == expected


def test_a_new_connection_without_a_name_is_missing_on_the_board():
    ends = [("R1", "Net-(R1-Pad1)", "A"), ("R2", "Net-(R1-Pad1)", "A")]
    parts = parse_netlist(_netlist(*(_resistor(name, "1k", *nets) for name, *nets in ends)))
    board = _placed(R1=["", "A"], R2=["Net-(R2-Pad1)", "A"])
    assert board_differences(parts, board) == ["R1.1 and R2.1 are open on the board, not joined"]
    ends = [("R1", "Net-(R1-Pad1)", "A"), ("R2", "Net-(R1-Pad1)", "A"), ("R3", "Net-(R1-Pad1)", "")]
    parts = parse_netlist(_netlist(*(_resistor(name, "1k", *nets) for name, *nets in ends)))
    board = _placed(R1=["Net-(R1-Pad1)", "A"], R2=["Net-(R1-Pad1)", "A"], R3=["", ""])
    assert board_differences(parts, board) == ["R3.1 is open on the board, not with R1.1"]


def test_a_part_without_a_footprint_cannot_be_on_the_board():
    parts = parse_netlist(
        _netlist(
            _chip({"1": "A", "2": "B"}), _resistor("R1", "1k", "A", "B"), _part("X1", "", {}, {})
        )
    )
    assert board_differences(parts, _placed(U1=["A", "B"])) == [
        "R1 isn't on the board, because it has no footprint"
    ]


def test_parts_with_the_same_difference_share_a_sentence():
    """On a keyboard, each of forty switches has another footprint than in the schematic."""
    small = [_resistor(f"R{number}", "1k", "A", "B", footprint="Lib:R") for number in range(1, 31)]
    parts = parse_netlist(_netlist(_chip({"1": "A", "2": "B"}), *small))
    pads = [_pad("1", "A"), _pad("2", "B")]
    chip = _on_board("U1", "Lib:SO", *pads)
    others = [_on_board(f"R{number}", "Lib:R_Big", *pads) for number in (1, 2)]
    [swapped, missing] = board_differences(parts, _board(chip, *others)) or []
    assert swapped == "R1 and R2 have the footprint R_Big on the board, not R"
    assert missing.startswith("R3, R4, R5,") and missing.endswith(" and 8 more aren't on the board")
    bare = [_resistor(name, "1k", "A", "B") for name in ("R1", "R2")]
    assert board_differences(parse_netlist(_netlist(*bare)), _board(chip)) == [
        "R1 and R2 aren't on the board, because they have no footprint"
    ]


def test_open_pins_in_one_place_are_open_on_the_board_too():
    """KiCad puts pins that lie on each other on one net, also if nothing else is on it."""
    net = "unconnected-(U1-NC-Pad1)"
    parts = parse_netlist(_netlist(_chip({"1": net, "2": net, "3": "A"}), _chip({"1": "A"}, "U2")))
    assert [pin.net for pin in parts.parts["U1"].pins] == ["", "", "A"]
    assert board_differences(parts, _placed(U1=[net, net, "A"], U2=["A"])) == []


def test_another_footprint_and_an_empty_board():
    parts = parse_netlist(_netlist(_chip({"1": "A", "2": "GND"})))
    pads = [_pad("1", "A"), _pad("2", "GND")]
    assert board_differences(parts, _board(_on_board("U1", "Lib:DIP", *pads))) == [
        "U1 has the footprint DIP on the board, not SO"
    ]
    hole = "(attr exclude_from_pos_files exclude_from_bom)"
    for alone in (
        ("H1", "Lib:Hole"),
        ("REF**", "Lib:Hole", pads[0]),
        ("H1", "Lib:Hole", *pads, hole),
    ):
        assert board_differences(parts, _board(_on_board(*alone))) is None


def test_a_board_whose_parts_all_have_other_names_is_not_empty():
    parts = parse_netlist(_netlist(_chip({"1": "A"}), _resistor("R1", "1k", "A", "B")))
    found = board_differences(parts, _placed(U7=["A"], R7=["A", "B"]))
    assert found is not None and "only on the board: R7 and U7" in found


def test_the_json_output_has_only_the_parts_that_were_asked_for(show):
    parts = _chip({"1": "A", "2": "GND"}), *(_resistor(f"R{n}", "1k", "B", "C") for n in (1, 2))

    def references(*wanted):
        return [part["reference"] for part in circuit_data(show(*parts, wanted=wanted))["parts"]]

    assert references() == ["U1", "R1", "R2"]
    assert references("R2") == ["R2"]
    assert references("A") == ["U1"]
    assert references("U1", "B") == ["U1", "R1", "R2"]


def test_a_pin_number_can_be_on_several_nets(show):
    """KiCad allows that, and a board can have a pad with this number for each of them."""
    twice = [_chip({"1": net, "2": "GND"}) for net in ("A", "B")]
    others = [_resistor("R1", "1k", "A", "GND"), _resistor("R2", "1k", "B", "GND")]
    report = show(*twice, *others)
    assert _lines(report, "U1") == (
        "1 P1X = A: R1 1k > GND",
        "1 P1X = B: R2 1k > GND",
        "2 P2X = GND",
    )
    small = [_on_board("R1", "Lib:R", _pad("1", "A"), _pad("2", "GND"))]
    small += [_on_board("R2", "Lib:R", _pad("1", "B"), _pad("2", "GND"))]

    def differences(*nets):
        chip = _on_board("U1", "Lib:SO", *(_pad("1", net) for net in nets), _pad("2", "GND"))
        return board_differences(parse_netlist(_netlist(*twice, *others)), _board(chip, *small))

    assert differences("A", "B") == []
    assert differences("A") == ["R2.1 is open on the board, not on B"]


def test_a_pin_number_is_connected_if_one_of_its_pins_is(show):
    nets = ("unconnected-(U1-P1X-Pad1)", "A")
    report = show(
        *(_chip({"1": net, "2": "GND"}) for net in nets), _resistor("R1", "1k", "A", "GND")
    )
    assert _lines(report, "U1") == ("1 P1X = A: R1 1k > GND", "2 P2X = GND")


def test_pins_without_a_number_are_told_apart_by_their_names(show):
    chips = [_chip({"": net, "2": "GND"}, "U1", {"": name, "2": "G"}) for name, net in ("AX", "BY")]
    assert _lines(show(*chips, _resistor("R1", "1k", "X", "Y")), "U1") == (
        "2 G = GND",
        "A = X: R1 1k > Y",
        "B = Y: R1 1k > X",
    )


def test_a_symbol_that_names_no_library_is_none_of_kicads(show):
    """Projects that were converted from another program have such symbols."""
    chip = _part("U1", "NFC", {"1": "LA", "2": "LB"}, {"1": "A", "2": "B"}, symbol=":NFC")
    drawn = '(symbol "NFC-U1" (symbol "NFC-U1_1_1"))'
    placed = '(symbol (lib_id "NFC-U1") (property "Reference" "U1"))'
    report = show(chip, symbols=drawn, sheet=placed)
    assert [block.note for block in report.blocks if "NFC" in block.title] == ["symbol NFC-U1"]


def test_a_name_is_only_left_out_if_it_says_no_more_than_the_number(show):
    pins = {"1": "A1", "2": "2", "3": "Pin_3", "4": "~", "5": "4", "6": "D0"}
    report = show(_chip(dict.fromkeys(pins, "A"), "U1", pins))
    assert _lines(report, "U1") == ("1 A1, 2, 3, 4, 5 4, 6 D0 = A: nothing else",)


def test_a_pin_has_the_name_and_type_of_its_own_symbol():
    """KiCad lists the pins of each symbol once, also if two sheets have different versions."""
    written = _netlist(_chip({"1": "A"}, "U1", {"1": "EN/input", "2": "NC/no_connect"}))
    assert written.count('name="EN" type="input"') == 1
    parts = parse_netlist(written.replace('name="EN" type="input"', 'name="VO" type="output"'))
    assert [(pin.name, pin.kind) for pin in parts.parts["U1"].pins] == [
        ("EN", "input"),
        ("NC", "no_connect"),
    ]


def test_only_kicads_own_mark_says_that_a_part_is_not_fitted():
    """A field that somebody called "dnp" has a value, and KiCad's mark has none."""
    written = _netlist(_chip({"1": "A"}, marks=["dnp"]))
    assert not parse_netlist(written).parts["U1"].fitted
    assert parse_netlist(written.replace('"dnp"', '"dnp" value="no"')).parts["U1"].fitted


def test_two_nets_with_the_same_name_stay_apart():
    written = _netlist(_chip({"1": "A", "2": "B"}))
    nets = parse_netlist(written.replace('<net name="B">', '<net name="A" code="7">')).nets
    assert {name: [pin.number for _part, pin in places] for name, places in nets.items()} == {
        "A": ["1"],
        "A (7)": ["2"],
    }


def test_a_character_that_xml_forbids_is_left_out():
    written = _netlist(_chip({"1": "A"})).replace("CHIP</value>", "CH\x0bIP</value>")
    assert parse_netlist(written).parts["U1"].value == "CHIP"


def test_parts_with_the_same_reference_are_left_out_and_named(show):
    """KiCad has them as one part in its netlist, with the pins of all of them."""
    parts = (_chip({"1": "A", "2": "GND"}), _resistor("R1", "1k", "A", "GND"))
    report = show(*parts, doubled={"R1": 2, "R7": 3})
    assert report.facts[0] == "3 parts on 1 sheet."
    assert report.facts[1].startswith("These references stand for several parts: R1. ")
    assert _lines(report, "U1") == ("1 P1X = A: R1.1", "2 P2X = GND")
    assert not any("R1 1k" in line for block in report.blocks for line in block.lines)
    assert show(*parts, wanted=["U1"], doubled={"R1": 2}).text().startswith("3 parts on 1 sheet.")
    assert circuit_data(report)["remarks"] == [report.facts[1]]
    with pytest.raises(ValueError, match="2 parts are called R1; annotate the schematic first"):
        show(*parts, wanted=["R1"], doubled={"R1": 2})


def test_pins_that_kicads_netlist_leaves_out_are_named(show):
    """Then it lost a net, or a unit of the part isn't placed, even if a placed one shares a pin."""

    def lost(*units):
        pins = ("".join(f'<pin num="{number}"/>' for number in unit) for unit in units)
        listed = "".join(f"<unit><pins>{numbers}</pins></unit>" for numbers in pins)
        component, *others = _chip({"1": "A", "2": "GND"})
        return component.replace("</comp>", f"<units>{listed}</units></comp>"), *others

    for units in (["12"], ["1", "2"], ["12", "34"], ["12", "234"]):
        assert parse_netlist(_netlist(lost(*units))).lost == ()
    for units in (["13", "2", "45"], ["123", "24"], ["13", "13"]):
        assert parse_netlist(_netlist(lost(*units))).lost == ("U1.3",)
    assert parse_netlist(_netlist(lost("34"))).lost == ("U1.3", "U1.4")
    assert show(lost("1234")).facts[1] == (
        "KiCad's netlist doesn't mention 2 pins, so what is open here may be connected: U1.3, U1.4."
    )


def test_a_sheet_inside_another_project_is_only_a_part_of_it(show, tmp_path):
    link = '(sheet (property "Sheetname" "S") (property "Sheetfile" "board.kicad_sch"))'
    (tmp_path / "main.kicad_sch").write_text(f"(kicad_sch (version 20250114) (lib_symbols) {link})")
    (tmp_path / "main.kicad_pro").write_text("{}")
    report = show(_chip({"1": "A"}))
    assert "This is only part of the project: board.kicad_sch isn't" in " ".join(report.facts)


def test_kicad_gets_the_project_file_under_the_name_of_the_root_sheet(tmp_path, monkeypatch):
    """``kicad-cli`` takes no other one, and it loses nets if the identifiers of the two differ."""
    given = {}

    def run_all(program, runs):
        assert program == Path("kicad-cli")
        written = Path(runs[0][runs[0].index("-o") + 1])
        given.update({file.name: file.read_text() for file in Path(runs[0][-1]).parent.iterdir()})
        written.write_text(_netlist(_chip({"1": "A"})))
        return ["", ""]

    monkeypatch.setattr(netlist, "kicad_program", lambda: Path("kicad-cli"))
    monkeypatch.setattr(netlist, "_run_all", run_all)
    listed = "10000000-0000-4000-8000-000000000001"
    project = {"schematic": {"top_level_sheets": [{"filename": "main.kicad_sch", "uuid": listed}]}}
    (tmp_path / "board.kicad_pro").write_text(json.dumps(project))
    root = tmp_path / "main.kicad_sch"
    text = '(kicad_sch (version 20250114) (uuid "{}") (lib_symbols))'
    root.write_text(text.format("20000000-0000-4000-8000-000000000002"))
    assert [*describe_circuit(root).netlist.parts] == ["U1"]
    assert given == {"main.kicad_sch": text.format(listed), "main.kicad_pro": json.dumps(project)}
    project["schematic"]["top_level_sheets"][0]["uuid"] = "00000000-0000-0000-0000-000000000000"
    (tmp_path / "board.kicad_pro").write_text(json.dumps(project))
    describe_circuit(root)
    assert given["main.kicad_sch"] == root.read_text()


def test_an_escaped_slash_in_a_net_name_is_the_same_net():
    parts = parse_netlist(_netlist(_chip({"1": "A{slash}B", "2": "GND"})))
    assert "A/B" in parts.nets
    board = _board(_on_board("U1", "Lib:SO", _pad("1", "A{slash}B"), _pad("2", "GND")))
    assert board_differences(parts, board) == []


def test_the_server_names_what_makes_its_answer_too_long(show, tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from kicad_terrarium import server

    chips = [_chip({"1": "A", "2": "+5V"}, f"U{number}") for number in (1, 2, 3)]
    whole = show(*chips, _resistor("R1", "1k", "B", "C")).text()
    root = str(tmp_path / "board.kicad_sch")
    assert server.circuit(root) == whole
    assert server.circuit(root, ["U1"]).startswith("U1 CHIP, SO")
    monkeypatch.setattr(server, "LONGEST_CIRCUIT", whole.index("U2 CHIP"))
    first, _break, last = server.circuit(root).rpartition("\n")
    assert whole.startswith(first) and first.endswith("2 P2X = +5V")
    assert last == (
        "Left out, because the answer would be too long: U2, U3, +5V, R1."
        ' Ask for what you need of it with "parts".'
    )
    monkeypatch.setattr(server, "LONGEST_CIRCUIT", len(whole) - 1)
    assert "too long: R1. " in server.circuit(root)
    monkeypatch.setattr(server, "LONGEST_CIRCUIT", len(whole))
    assert server.circuit(root) == whole


def test_without_kicad_the_reason_is_named(tmp_path, monkeypatch):
    monkeypatch.setattr(netlist, "kicad_program", lambda: None)
    root = tmp_path / "board.kicad_sch"
    root.write_text("(kicad_sch (version 20250114) (lib_symbols))")
    with pytest.raises(ValueError, match="needs KiCad's command line program, kicad-cli"):
        describe_circuit(root)


@pytest.mark.parametrize(
    "program", ["App/Contents/MacOS/kicad-cli", "App/bin/kicad-cli.exe", "App/bin/kicad-cli"]
)
def test_kicads_program_is_found_beside_its_libraries(tmp_path, monkeypatch, program):
    share = tmp_path / ("App/Contents/SharedSupport" if "MacOS" in program else "App/share/kicad")
    share.mkdir(parents=True)
    file = tmp_path / program
    file.parent.mkdir(parents=True)
    file.touch()
    found = [kicad._Installation(share, kicad.KicadVersion(10))]
    monkeypatch.setattr(kicad, "_installations", lambda: found)
    monkeypatch.setattr(kicad.shutil, "which", lambda name: None)
    assert kicad.kicad_program() == file
    monkeypatch.setattr(kicad.shutil, "which", lambda name: "/bin/kicad-cli")
    assert kicad.kicad_program() == Path("/bin/kicad-cli")


def _library(folder, monkeypatch, name, *pads):
    """KiCad's own folder on this computer, with one footprint."""
    file = folder / f"share/footprints/{name.replace(':', '.pretty/')}.kicad_mod"
    file.parent.mkdir(parents=True)
    file.write_text(f'(footprint "{name.partition(":")[2]}" (layer "F.Cu") {" ".join(pads)})')
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(folder / "share"))


def test_only_pins_that_really_differ_from_kicads_are_noted(show, tmp_path, monkeypatch):
    def symbol(name, *pins, kind="passive"):
        drawn = " ".join(
            f'(pin {kind} line (name "{pin}") (number "{number}"))'
            for number, pin in enumerate(pins, 1)
        )
        return f'(symbol "{name}" (symbol "LED_1_1" {drawn}))'

    placed = '(symbol (lib_id "Device:LED") (property "Reference" "D1"))'
    led = _part("D1", "red", PASSIVE, {"1": "A", "2": "GND"}, symbol="Device:LED")
    led = led[0].replace("LED-D1", "LED"), *led[1:]

    def note(*pins, **others):
        kept = symbol("Device:LED", *pins, **others)
        return show(led, symbols=kept, sheet=placed).notes.get("D1")

    share = tmp_path / "share"
    (share / "symbols").mkdir(parents=True)
    library = f"(kicad_symbol_lib (version 20251024) {symbol('LED', 'K', 'A')})"
    (share / "symbols/Device.kicad_sym").write_text(library)
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(share))
    assert note("K", "A", kind="input") is None
    start = "symbol with other pins than KiCad's: "
    assert note("A", "K") == f"{start}pin 1 (A) is K and pin 2 (K) is A there"
    assert note("K", "A", "X", "Y") == f"{start}only one of the two has 3, 4"
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(tmp_path / "nothing"))
    assert note("A", "K") == "symbol perhaps with other pins than KiCad's"


def test_only_pads_that_really_differ_from_kicads_are_noted(show, tmp_path, monkeypatch):
    name = "Resistor_SMD:R_0603_1608Metric"
    pads = [
        '(pad "{}" smd {} (at {} 0) (size 1 1) (layers "F.Cu"))'.format(*pad)
        for pad in ((1, "roundrect", -1), (2, "roundrect", 1))
    ]
    _library(tmp_path, monkeypatch, name, *pads)
    part = _part("U1", "", {"1": "", "2": "", "3": ""}, {"1": "A", "2": "B"}, footprint=name)

    def note(*pads):
        board = _on_board("U1", name, *pads)
        return show(part, board=_board(board)).notes.get("U1", "")

    assert "footprint" not in note(*(pad.replace("roundrect", "rect") for pad in pads))
    assert "footprint" not in note(*(pad.replace("(size 1 1)", "(size 1 0.4)") for pad in pads))
    assert note(pads[0]).endswith("footprint with other pads than KiCad's: pad 2 is missing")
    swapped = [pads[0].replace('"1"', '"2"'), pads[1].replace('"2"', '"1"'), pads[0]]
    assert "footprint" not in note(*swapped[:2])
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(tmp_path / "nothing"))
    assert note(pads[0]).endswith("footprint perhaps with other pads than KiCad's")


def test_a_footprint_without_a_library_is_said_to_have_none(show):
    notes = [
        show(_part("U1", "", PASSIVE, {"1": "A"}, footprint=footprint)).notes["U1"]
        for footprint in ("Mine:SO-8", "SO-8")
    ]
    assert [note.rpartition(" and ")[2] for note in notes] == [
        "footprint from Mine",
        "footprint from no library",
    ]


def test_the_comparison_with_kicad_only_counts_what_there_is(show, tmp_path, monkeypatch):
    name = "Resistor_SMD:R_0603_1608Metric"
    _library(tmp_path, monkeypatch, name, '(pad "1" smd rect (at 0 0) (size 1 1))')
    bare, placed = (
        show(_part("U1", "", PASSIVE, {"1": "A"}, footprint=footprint)).facts[1:3]
        for footprint in ("", name)
    )
    assert bare[0].endswith("1 of 1 symbols have KiCad's pins.")
    assert bare[1] == "No part has a footprint yet."
    assert "KiCad's pins, and 1 of 1 footprints KiCad's pads." in placed[0]


@pytest.mark.parametrize(
    ("said", "reason"),
    [
        ("Loading\nFailed to load schematic", "Failed to load schematic"),
        ("Failed to load\n23:55:56: Error: can't write to file '/tmp/a'.", "Failed to load"),
        ("05:50:14 PM: Font 'A' not found", "05:50:14 PM: Font 'A' not found"),
        ("", "it gave no reason"),
    ],
)
def test_a_note_of_kicad_about_itself_doesnt_hide_the_reason(workspace, monkeypatch, said, reason):
    workspace.sheet("Parts:R")
    sheet = workspace.root.resolve()
    monkeypatch.setattr(netlist, "kicad_program", lambda: Path("kicad-cli"))
    monkeypatch.setattr(netlist, "_run_all", lambda program, calls: [said, ""])
    with pytest.raises(ValueError) as caught:
        netlist.read_netlist(sheet, SheetTree(), {sheet: sheet.read_text()})
    assert str(caught.value) == f"KiCad can't make a netlist of {sheet.name}: {reason}"


@pytest.mark.parametrize(("here", "refused"), [("10.0.4", True), ("10.99.0-1", False)])
def test_sheets_from_a_newer_kicad_are_the_reason_that_counts(
    workspace, monkeypatch, here, refused
):
    """KiCad 10 only says that it failed. A nightly version before KiCad 11 can open them."""
    sheet = workspace.root.resolve()
    monkeypatch.setattr(netlist, "kicad_program", lambda: Path("kicad-cli"))
    said = {("version",): here}
    monkeypatch.setattr(
        netlist, "_run_all", lambda program, calls: [said.get(call, "Failed") for call in calls]
    )
    newer = "(kicad_sch (version 20261025))"
    reason = "the sheets need KiCad 11, and this computer has KiCad 10$" if refused else "Failed"
    with pytest.raises(ValueError, match=reason):
        netlist.read_netlist(sheet, SheetTree(), {sheet: newer})


def test_kicad_writes_into_a_copy_of_the_settings(tmp_path, monkeypatch):
    """It saves the last folder there on every run, and two runs at once could damage the file."""
    names = ("kicad_common.json", "sym-lib-table", "fp-lib-table", "eeschema.json")
    for name in names:
        (tmp_path / "10.0").mkdir(exist_ok=True)
        (tmp_path / "10.0" / name).write_text("the user's own")
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path))
    write = (
        "import os, pathlib; found = pathlib.Path(os.environ['KICAD_CONFIG_HOME'], '10.0')\n"
        "for file in sorted(found.iterdir()):\n"
        "    print(file.name, file.read_text()); file.write_text('changed')"
    )
    said = netlist._run_all(Path(sys.executable), [("-c", write)] * 2)
    assert said == ["\n".join(f"{name} the user's own" for name in sorted(names[:3]))] * 2
    assert {(tmp_path / "10.0" / name).read_text() for name in names} == {"the user's own"}


def test_no_two_runs_of_kicad_share_a_temporary_folder():
    ask = ("-c", "import tempfile; print(tempfile.gettempdir())")
    first, second = netlist._run_all(Path(sys.executable), [ask, ask])
    assert first != second
    assert not Path(first).exists() and not Path(second).exists()

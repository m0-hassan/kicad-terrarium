"""Parts that have no footprint: forgotten, still to be placed, or beside the board."""

import pytest

from kicad_terrarium.core.footprints import placed_parts, read_board
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin
from kicad_terrarium.core.unplaced import (
    is_laid_out,
    is_missing,
    is_test_point,
    nets_for_wires,
)


@pytest.mark.parametrize(
    ("there", "parts", "expected"), [(0, 0, False), (0, 9, False), (4, 9, False), (5, 9, True)]
)
def test_a_board_is_laid_out_once_half_of_the_parts_are_there(there, parts, expected):
    assert is_laid_out(there, parts) is expected


def _netlist(doubled=(), **nets):
    """Every place is written as "R1.2"."""
    joined, pins = {}, {}
    for net, places in nets.items():
        for place in places.split():
            reference, number = place.split(".")
            pin = Pin(number, "", "passive", f"/{net}")
            joined.setdefault(pin.net, []).append((reference, pin))
            pins.setdefault(reference, []).append(pin)
    parts = {
        name: NetPart(name, "", "", "", "/", True, True, tuple(found))
        for name, found in pins.items()
    }
    return Netlist(parts, joined, {}, None, dict.fromkeys(doubled, 2), ())


@pytest.mark.parametrize(
    ("netlist", "for_wires", "expected"),
    [
        (_netlist(A="R3.1 R1.1", B="R3.2 R2.1"), (), True),
        (_netlist(A="R3.1 R1.1", B="R3.2"), (), True),
        (_netlist(A="R3.1 R1.1"), (), False),
        (_netlist(A="R3.1 R3.2 R1.1"), (), False),
        (_netlist(A="R3.1 R9.1", B="R3.2"), (), False),
        (_netlist(A="R3.1", B="R3.2"), (), False),
        (_netlist(A="R1.1 R2.1"), (), False),
        (_netlist(A="R3.1 R1.1 J1.1", B="R3.2"), (), False),
        (_netlist(A="R3.1 R1.1 TP7.1", B="R3.2"), (), False),
        (_netlist(A="R3.1 R1.1 SW?.1", B="R3.2"), (), False),
        (_netlist(A="R3.1 R1.1 J1.1", B="R3.2 R2.1"), (), True),
        (_netlist(A="R3.1 R1.1", B="R3.2"), ("A",), False),
        (_netlist(A="R3.1 R1.1", B="R3.2 R2.1"), ("A",), True),
        (_netlist(["R3"], A="R3.1 R1.1", B="R3.2 R2.1"), (), False),
    ],
)
def test_a_part_is_missing_if_no_wire_can_lead_to_it(netlist, for_wires, expected):
    """And if it connects two nets."""
    assert is_missing("R3", netlist, {"R1", "R2"}, for_wires) is expected


@pytest.mark.parametrize(
    ("reference", "symbol", "expected"),
    [
        ("TP1", "Parts:R", True),
        ("tp12?", "Parts:R", True),
        ("CLOCK1", "Connector:TestPoint", True),
        ("CLOCK1", "Connector:TestPoint_2Pole", True),
        ("CLOCK1", "Parts:TEST_POINT", True),
        ("CLOCK1", "Parts:Testpad", True),
        ("TPS1", "Power:TPS5430", False),
        ("X1", "Parts:latest_part", False),
        ("Q1", "TestParts:R", False),
    ],
)
def test_a_test_point_is_known_by_its_reference_or_its_symbol(reference, symbol, expected):
    assert is_test_point(reference, symbol) is expected


def test_a_plug_or_a_pad_that_only_the_board_has_takes_wires():
    def part(reference, *nets):
        pads = " ".join(
            f'(pad "{number}" smd rect (net {number} "{net}"))'
            for number, net in enumerate(nets, 1)
        )
        return f'(footprint "F" (property "Reference" "{reference}") {pads})'

    parts = part("J1", "/A"), part("J2", "/B", "unconnected-(J2-Pad2)"), part("R9", "/C")
    text = f"(kicad_pcb (version 20241229) {' '.join(parts)})"
    placed = placed_parts(read_board(text))
    assert nets_for_wires(text, placed, ["J1"]) == {"B"}
    assert nets_for_wires(text, placed, []) == {"A", "B"}
    text = f"(kicad_pcb (version 20241229) {part('REF**', '/D')})"
    assert nets_for_wires(text, placed_parts(read_board(text)), []) == {"D"}

from dataclasses import replace

import pytest

from kicad_terrarium.core.footprints import placed_parts, read_board
from kicad_terrarium.core.pads import (
    Pad,
    connected_pads,
    is_flat_and_clockwise,
    names_its_pins,
    pad_nets,
    read_pads,
    runs_clockwise,
    tab,
    thermal_pad,
)

CHIP = [
    Pad(name, x, y, 1.3, 0.6)
    for name, x, y in [
        ("1", -1.1, -0.95),
        ("2", -1.1, 0),
        ("3", -1.1, 0.95),
        ("4", 1.1, 0.95),
        ("5", 1.1, 0),
        ("6", 1.1, -0.95),
    ]
]


def one_pad(body):
    [pad] = read_pads(f'(footprint "X" (pad "1" {body}))')
    return pad


def test_a_pad_is_read_with_its_position_and_size():
    pad = one_pad('smd roundrect (at 1 -2) (size 3 0.5) (layers "F.Cu" "F.Mask")')
    assert pad == Pad("1", 1, -2, 3, 0.5)


def test_a_turned_pad_is_as_wide_as_it_looks():
    pad = one_pad('smd rect (at 1 2 90) (size 3 0.5) (layers "F.Cu")')
    assert (pad.width, pad.height) == pytest.approx((0.5, 3))


def test_a_pad_at_an_odd_angle_is_measured_through_its_middle():
    pad = one_pad("smd rect (at 0 0 45) (size 3 0.5)")
    assert (pad.width, pad.height) == (pytest.approx(0.707, abs=1e-3),) * 2
    pad = one_pad("smd rect (at 0 0 1) (size 3 0.5)")
    assert (pad.width, pad.height) == (pytest.approx(3, abs=1e-2), pytest.approx(0.5, abs=1e-2))


def test_a_pin_is_placed_by_its_hole_and_a_lead_by_its_copper():
    size = '(size 2 1) (drill 0.8 (offset 0.5 0)) (layers "*.Cu")'
    pad = one_pad(f"thru_hole rect (at 1 0 180) {size}")
    assert (pad.x, pad.y, pad.hole) == (1, 0, 0.8)
    pad = one_pad(
        'smd rect (at 1 0 180) (size 2 1) (drill (offset 0.5 0)) (layers "F.Cu")',
    )
    assert (pad.x, pad.hole) == pytest.approx((0.5, 0))
    assert one_pad('thru_hole oval (at 0 0) (size 2 3) (drill oval 1 2) (layers "*.Cu")').hole == 1


def test_a_custom_pad_is_as_large_as_its_shapes():
    shapes = "(primitives (gr_poly (pts (xy -1 -1) (xy 4 -1) (xy 4 1)) (width 0)))"
    pad = one_pad(f'smd custom (at 10 0) (size 0.5 0.5) (layers "F.Cu") {shapes}')
    assert (pad.x, pad.y, pad.width, pad.height) == (11.5, 0, 5, 2)


def test_only_named_copper_on_the_part_side_counts():
    text = """(footprint "X"
        (pad "" smd rect (at 0 0) (size 1 1) (layers "F.Paste"))
        (pad "" np_thru_hole circle (at 5 0) (size 1 1) (drill 1) (layers "*.Cu"))
        (pad "9" smd rect (at 0 0) (size 9 9) (layers "B.Cu"))
        (pad "9" smd rect (at 0 0) (size 2 2) (layers "F.Cu"))
        (pad "9" smd rect (at 0 0) (size 1 1) (layers "F.Paste"))
        (pad "B1" smd rect (at 3 0) (size 1 1) (layers "B.Cu")))"""
    assert [(pad.name, pad.width) for pad in read_pads(text)] == [("9", 2), ("B1", 1)]


@pytest.mark.parametrize("place", ["(at x 0)", "(at nan 0)", "(at 0 1e999)"])
def test_a_pad_without_a_usable_place_is_an_error(place):
    with pytest.raises(ValueError, match="where a number should be"):
        one_pad(f'smd rect {place} (size 1 1) (layers "F.Cu")')


def test_a_pad_is_connected_once_any_copy_of_the_part_has_a_net_on_it():
    copies = """(kicad_pcb (version 20241229)
        (footprint "Parts:Plug" (property "Reference" "J1")
            (pad "1" smd (net 1 "GND")) (pad "2" smd (net "")) (pad "3" smd (net 0 "")) (pad "4")
            (pad "5" smd (net "unconnected-(J1-Pad5)")))
        (footprint "Parts:Plug" (property "Reference" "J1") (pad "4" smd (net "+3V3"))))"""
    [placed] = placed_parts(read_board(copies)).values()
    assert pad_nets(copies, placed, set("12345")) == {"1": {"GND"}, "4": {"+3V3"}}
    assert pad_nets(copies, placed, {"2", "4"}) == {"4": {"+3V3"}}


def test_kicad_writes_the_pin_beside_a_net_from_the_schematic():
    board = """(kicad_pcb (version 20241229) (footprint "Parts:Plug" (property "Reference" "J1")
        (pad "1" smd (net "GND") (pinfunction "GND") (pintype "power_in"))
        (pad "2" smd (net "+3V3") (pintype "passive")) (pad "3" smd (net "A"))))"""
    [placed] = placed_parts(read_board(board)).values()
    found = connected_pads(board, placed, set("123"))
    assert found == [("1", "GND", False), ("2", "+3V3", False), ("3", "A", True)]
    assert names_its_pins(board)
    assert not names_its_pins(board.replace("(pinfunction ", "(x ").replace("(pintype ", "(y "))


def test_numbering_direction_needs_one_ring_of_numbered_pads():
    assert not runs_clockwise(CHIP)
    mirrored = [pad.flipped() for pad in CHIP]
    assert runs_clockwise(mirrored)
    assert runs_clockwise([*mirrored, Pad("7", 0, 0, 1, 1)])
    large = [replace(pad, width=2, height=2) if pad.name == "3" else pad for pad in mirrored]
    assert runs_clockwise([*large, Pad("7", 0, 0, 1, 1)])
    assert not runs_clockwise([pad for pad in mirrored if pad.name != "3"])
    assert not runs_clockwise(mirrored[:4])
    assert not runs_clockwise([replace(pad, name=f"A{pad.name}") for pad in mirrored])
    header = [Pad(str(2 * row + n + 1), n, row, 1, 0.6) for row in range(4) for n in (0, 1)]
    assert not runs_clockwise(header)


def test_only_a_thermal_pad_may_have_holes_in_a_footprint_for_the_surface():
    mirrored = [pad.flipped() for pad in CHIP]
    assert is_flat_and_clockwise(mirrored)
    drilled = [replace(pad, hole=True) for pad in mirrored]
    assert not is_flat_and_clockwise(drilled)
    vias = [Pad("7", x, 0, 0.5, 0.5, hole=True) for x in (-0.5, 0.5)]
    assert is_flat_and_clockwise([*mirrored, *vias])
    assert not is_flat_and_clockwise([*mirrored, *(replace(pad, name="GND") for pad in vias)])


def test_the_tabs_of_a_plug_say_nothing_about_its_numbering():
    contacts = [Pad(str(number), number, 0, 0.6, 1.5) for number in range(1, 6)]
    tabs = [Pad("6", 7, 3, 1.5, 3), Pad("7", -1, 3, 1.5, 3)]
    assert not runs_clockwise([*contacts, *tabs])
    assert runs_clockwise([*contacts, *(replace(tab, width=0.6, height=1.5) for tab in tabs)])


def test_the_thermal_pad_is_the_large_one_in_the_middle():
    assert thermal_pad([*CHIP, Pad("7", 0, 0, 1.5, 1.5)]) == "7"
    assert thermal_pad([*CHIP, Pad("SH", 4, 0, 3, 3)]) is None
    assert thermal_pad(CHIP) is None
    assert thermal_pad([]) is None


def test_the_tab_is_twice_as_large_as_every_other_pad():
    assert tab([*CHIP[:3], Pad("4", 3, 0, 1.3, 1.5)]) == "4"
    assert tab([*CHIP[:3], Pad("4", 3, 0, 1.3, 1)]) is None
    assert tab([*CHIP[:3], Pad("2", 3, 0, 1.3, 3)]) == "2"
    assert tab(CHIP) is tab(CHIP[:1]) is tab([]) is None

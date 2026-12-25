"""What makes a symbol or footprint another part, and what doesn't."""

import pytest

from kicad_terrarium.core.fingerprints import (
    FINGERPRINT_LENGTH,
    LostPins,
    connections,
    disconnected,
    fingerprints_in_sheet,
    fingerprints_on_board,
    footprint_fingerprint,
    symbol_fingerprint,
)
from kicad_terrarium.core.sexpr import SExprError
from kicad_terrarium.core.stock import stock_libraries, symbol_fingerprints

UPPER = ' (pin passive line (at 0 3.81 270) (length 1.27) (name "") (number "1"))'
LOWER = ' (pin passive line (at 0 -3.81 90) (length 1.27) (name "") (number "2"))'
RESISTOR = f'(symbol "R" (property "Value" "R") (symbol "R_1_1"{UPPER}{LOWER}))'
PADS = (
    '(footprint "R_0603_1608Metric" (layer "F.Cu") (descr "Resistor")'
    ' (pad "1" smd roundrect (at -0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask" "F.Paste"))'
    ' (pad "2" smd roundrect (at 0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask" "F.Paste")))'
)
UNEVEN = (
    '(footprint "Uneven" (layer "F.Cu")'
    ' (pad "" np_thru_hole circle (at 2 2) (size 0.5 0.5) (drill 0.5) (layers "*.Cu" "*.Mask"))'
    ' (pad "1" smd rect (at -1 0.5) (size 0.8 0.4) (layers "F.Cu" "F.Mask" "F.Paste"))'
    ' (pad "2" thru_hole oval (at 1 -0.75 90) (size 1.6 0.8)'
    ' (drill oval 0.6 0.4 (offset 0.2 0.1)) (layers "*.Cu" "*.Mask"))'
    ' (pad "3" smd custom (at 0 2) (size 0.2 0.2) (layers "F.Cu" "F.Mask")'
    " (primitives (gr_poly (pts (xy 0 0) (xy 1 0) (xy 1 0.5)) (width 0) (fill yes)))))"
)
TURNED = (
    '(footprint "Parts:Uneven" (layer "F.Cu") (at 20 10 90)'
    ' (pad "" np_thru_hole circle (at 2 2 90) (size 0.5 0.5) (drill 0.5) (layers "*.Cu" "*.Mask"))'
    ' (pad "1" smd rect (at -1 0.5 90) (size 0.8 0.4) (layers "F.Cu" "F.Mask" "F.Paste"))'
    ' (pad "2" thru_hole oval (at 1 -0.75 180) (size 1.6 0.8)'
    ' (drill oval 0.6 0.4 (offset 0.2 0.1)) (layers "*.Cu" "*.Mask") (remove_unused_layers no))'
    ' (pad "3" smd custom (at 0 2 90) (size 0.2 0.2) (layers "F.Cu" "F.Mask")'
    " (primitives (gr_poly (pts (xy 0 0) (xy 1 0) (xy 1 0.5)) (width 0) (fill yes)))))"
)
ON_THE_BACK = (
    '(footprint "Parts:Uneven" (layer "B.Cu") (at 20 10 150)'
    ' (pad "" np_thru_hole circle (at 2 -2 150) (size 0.5 0.5) (drill 0.5)'
    ' (layers "*.Cu" "*.Mask"))'
    ' (pad "1" smd rect (at -1 -0.5 150) (size 0.8 0.4) (layers "B.Cu" "B.Mask" "B.Paste"))'
    ' (pad "2" thru_hole oval (at 1 0.75 60) (size 1.6 0.8)'
    ' (drill oval 0.6 0.4 (offset 0.2 -0.1)) (layers "*.Cu" "*.Mask") (remove_unused_layers no))'
    ' (pad "3" smd custom (at 0 -2 150) (size 0.2 0.2) (layers "B.Cu" "B.Mask")'
    " (primitives (gr_poly (pts (xy 0 0) (xy 1 0) (xy 1 -0.5)) (width 0) (fill yes)))))"
)


def _changed(text, old, new):
    assert old in text
    return text.replace(old, new, 1)


def _footprint_with(form):
    return PADS if form in PADS and form not in UNEVEN else UNEVEN


@pytest.mark.parametrize("kicad", [10, 11])
def test_the_lists_were_written_with_the_same_fingerprints(kicad):
    stock = stock_libraries(kicad)
    assert stock.fingerprints("symbols", "Device", "R") == {symbol_fingerprint([RESISTOR])}
    resistor = stock.fingerprints("footprints", "Resistor_SMD", "R_0603_1608Metric")
    assert resistor == {footprint_fingerprint(PADS)}
    assert stock.fingerprints("symbols", "Device", "Homemade") == set()


@pytest.mark.parametrize("kicad", [10, 11])
@pytest.mark.parametrize("kind", ["symbols", "footprints"])
def test_every_listed_part_has_a_fingerprint(kicad, kind):
    listed = stock_libraries(kicad).content[kind]
    assert listed["steady"].keys() == listed["fingerprints"].keys()
    for library, names in listed["steady"].items():
        assert len(listed["fingerprints"][library]) == FINGERPRINT_LENGTH * len(names), library
    assert listed["changed"].keys() <= listed["other_fingerprints"].keys()


def test_a_part_that_kicad_changed_has_the_fingerprints_of_both_versions():
    stock = stock_libraries(10)
    assert len(stock.fingerprints("footprints", "Package_SO", "TSSOP-14_4.4x5mm_P0.65mm")) == 2
    assert len(stock.fingerprints("symbols", "Device", "LED_Dual_AAK")) == 2


def test_the_pins_that_kicad_8_and_9_had_are_known_as_well():
    """A sheet keeps the symbol as it was when somebody placed it."""
    now = [
        stock_libraries(kicad).fingerprints("symbols", "Connector", "USB_B") for kicad in (10, 11)
    ]
    assert set.union(*now) < symbol_fingerprints("Connector", "USB_B")
    assert symbol_fingerprints("Device", "R") == {symbol_fingerprint([RESISTOR])}
    assert symbol_fingerprints("Device", "Homemade") == set()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"Value" "R"', '"Value" "Resistor"'),
        ('(symbol "R_1_1"', '(symbol "R_0_1" (rectangle (start 0 0) (end 1 1))) (symbol "R_1_1"'),
        ("3.81 270) (length 1.27)", "3.8100 0) (length 2.54)"),
        ('(name "")', '(name "~" (effects (font (size 1 1))))'),
        ('(number "1")', '(number "1") (hide yes)'),
        ("(at 0 -3.81 90)", "(at -0 -3.81 90)"),
        (UPPER + LOWER, LOWER + UPPER),
    ],
)
def test_the_looks_of_a_symbol_do_not_matter(old, new):
    assert symbol_fingerprint([_changed(RESISTOR, old, new)]) == symbol_fingerprint([RESISTOR])


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('(number "1")', '(number "3")'),
        ('(name "")', '(name "A")'),
        ("(pin passive", "(pin input"),
        ("(at 0 3.81", "(at 0 5.08"),
        ('"R_1_1"', '"R_2_1"'),
        ('"R_1_1"', '"R_1_2"'),
        (
            '(number "2"))',
            '(number "2")) (pin passive line (at 0 0 0) (name "") (number "3"))',
        ),
    ],
)
def test_other_pins_make_another_symbol(old, new):
    assert symbol_fingerprint([_changed(RESISTOR, old, new)]) != symbol_fingerprint([RESISTOR])


@pytest.mark.parametrize("hide", ["(hide yes)", "(hide)", "hide"])
def test_hiding_a_supply_pin_connects_it_so_it_matters(hide):
    supply = RESISTOR.replace("passive", "power_in")
    hidden = symbol_fingerprint([_changed(supply, "(length 1.27)", f"(length 1.27) {hide}")])
    assert hidden != symbol_fingerprint([supply])
    shown = _changed(supply, "(length 1.27)", "(length 1.27) (hide no)")
    assert symbol_fingerprint([shown]) == symbol_fingerprint([supply])


@pytest.mark.parametrize(
    ("old", "new", "same"),
    [
        ("(pin passive", "(pin input", True),
        ("(pin passive", "(pin no_connect", False),
        ("(length 1.27)", "(length 2.54) (hide yes)", True),
        ('"Value" "R"', '"Value" "Resistor"', True),
        ('"Value" "R")', '"Value" "R") (duplicate_pin_numbers_are_jumpers no)', True),
        ('"Value" "R")', '"Value" "R") (duplicate_pin_numbers_are_jumpers yes)', False),
        ('"Value" "R")', '"Value" "R") (jumper_pin_groups ("1" "2"))', False),
        ('"Value" "R")', '"Value" "R") (power)', False),
        ('(number "1")', '(number "3")', False),
        ('(name "")', '(name "A")', False),
        ("(at 0 3.81", "(at 0 5.08", False),
    ],
)
def test_what_changes_how_a_symbol_connects(old, new, same):
    changed = _changed(RESISTOR, old, new)
    assert (connections(changed, [(1, 1)]) == connections(RESISTOR, [(1, 1)])) is same


def test_a_hidden_supply_pin_connects_by_its_name_only_in_a_part():
    supply = RESISTOR.replace("passive", "power_in")
    hidden = _changed(supply, "(length 1.27)", "(length 1.27) (hide yes)")
    assert connections(hidden, [(1, 1)]) != connections(supply, [(1, 1)])
    power = [
        connections(_changed(text, '(symbol "R" ', f'(symbol "R" {scope} '), [(1, 1)])
        for text in (supply, hidden)
        for scope in ("(power)", "(power global)", "(power local)")
    ]
    assert power[:3] == power[3:] and power[0] == power[1] != power[2]


def _units(*pins, power=""):
    """A symbol with pins given as (unit and style, number, height, name)."""
    drawn = "".join(
        f'(symbol "X_{part}" (pin {"power_in" if name else "passive"} line (at 0 {height} 90)'
        f' (length 0) {"hide" if name else ""} (name "{name}") (number "{number}")))'
        for part, number, height, name in pins
    )
    return f'(symbol "X" {power} {drawn})'


@pytest.mark.parametrize(
    ("before", "after", "lost"),
    [
        ([("1_1", "1", 0, "")], [("1_1", "1", 0, "")], ("", "")),
        ([("1_1", "1", 0, "")], [("1_1", "1", 1, "")], ("1", "")),
        ([("1_1", "S1", 0, "")], [("1_1", "SH", 0, "")], ("", "S1")),
        ([("1_1", "1", 0, "")], [("1_1", "1", 0, ""), ("1_1", "2", 1, "")], ("", "")),
        ([("1_1", "1", 0, ""), ("1_1", "2", 0, "")], [("1_1", "[1-2]", 0, "")], ("", "")),
        ([("1_1", "[1,2]", 0, "")], [("1_1", "1", 0, "")], ("", "2")),
        ([("1_1", "1", 0, "")], [("0_1", "1", 0, "")], ("", "")),
        ([("1_1", "1", 0, ""), ("2_1", "2", 0, "")], [("1_1", "1", 0, "")], ("", "")),
        ([("1_1", "1", 0, ""), ("1_2", "1", 9, "")], [("1_1", "1", 0, "")], ("", "")),
        ([("0_0", "1", 0, "VDD")], [("0_0", "1", 0, "VCC")], ("1", "")),
        ([("0_0", "1", 0, "VDD")], [("0_0", "1", 1, "VDD")], ("", "")),
        ([("1_1", "1", 0, "")], [("1_1", "1", 0, "VDD")], ("1", "")),
    ],
)
def test_which_pins_an_update_from_the_library_would_disconnect(before, after, lost):
    found = disconnected(_units(*before), [_units(*after)], [(1, 1)])
    assert ("".join(sorted(found.moved)), "".join(sorted(found.gone))) == lost
    assert bool(found) is any(lost) and not found.closed


def test_only_the_units_and_body_styles_that_parts_use_count():
    before = _units(("1_1", "1", 0, ""), ("2_1", "2", 0, ""), ("1_2", "1", 9, ""))
    after = _units(("1_1", "1", 0, ""))
    assert disconnected(before, [after], [(1, 1), (2, 1)]) == LostPins(gone={"2"})
    assert disconnected(before, [after], [(1, 2)]) == LostPins(gone={"1"})


def test_a_power_symbol_connects_by_its_value_and_not_by_its_pin():
    before, after = (_units(("1_1", "1", 0, name), power="(power)") for name in ("GND", "Earth"))
    assert not disconnected(before, [after], [(1, 1)])


def test_a_moved_pin_comes_with_those_that_were_at_its_new_place():
    """KiCad put the two ground pins of its crystal on top of each other."""
    before = _units(("1_1", "1", 0, ""), ("1_1", "2", 1, ""), ("1_1", "4", 2, ""))
    after = _units(("1_1", "1", 0, ""), ("1_1", "2", 2, ""), ("1_1", "4", 2, ""))
    assert disconnected(before, [after], [(1, 1)]) == LostPins({"2": {"4"}})
    swapped = _units(("1_1", "1", 0, ""), ("1_1", "2", 2, ""), ("1_1", "4", 1, ""))
    assert disconnected(before, [swapped], [(1, 1)]) == LostPins({"2": {"4"}, "4": {"2"}})


def test_a_pin_that_was_drawn_twice_may_have_its_wire_at_the_lost_place():
    before, after = _units(("1_1", "1", 0, ""), ("1_1", "1", 5, "")), _units(("1_1", "1", 5, ""))
    assert disconnected(before, [after], [(1, 1)]) == LostPins({"1": set()})


def test_a_pin_that_nothing_may_be_connected_to_loses_its_wire():
    """KiCad joins a pin of the type Unconnected with nothing, even if a wire ends at it."""
    used = _units(("1_1", "1", 0, ""), ("1_1", "2", 1, ""), ("2_1", "3", 2, ""))
    closed = used.replace("passive", "no_connect")
    assert disconnected(used, [closed], [(1, 1)]) == LostPins(closed={"1", "2"})
    assert not disconnected(closed, [used], [(1, 1)])
    both = _units(("1_1", "1", 5, ""), ("1_1", "2", 1, "")).replace("passive", "no_connect", 1)
    assert disconnected(used, [both], [(1, 1), (2, 1)]) == LostPins(closed={"1"}, gone={"3"})


def test_a_derived_symbol_has_the_pins_of_its_parent():
    child = '(symbol "R_Shunt" (extends "R") (property "Value" "R_Shunt"))'
    assert symbol_fingerprint([child, RESISTOR]) == symbol_fingerprint([RESISTOR])


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"Resistor"', '"A small resistor"'),
        ("(size 0.8 0.95)", '(size 0.80 0.95) (roundrect_rratio 0.25) (uuid "a")'),
        ("(at -0.825 0)", "(at -0.8250001 0 0)"),
        ('(pad "1"', '(fp_line (start 0 0) (end 1 1)) (model "x.step") (pad "1"'),
        ('"F.Cu" "F.Mask" "F.Paste"', '"F.Paste" "F.Mask" "F.Cu"'),
        ("(at 1 -0.75 90)", "(at 1 -0.75 -270)"),
        ("(drill 0.5)", "(drill oval 0.5 0.5)"),
    ],
)
def test_the_looks_of_a_footprint_do_not_matter(old, new):
    text = _footprint_with(old)
    changed = _changed(text, old, new)
    assert footprint_fingerprint(changed) == footprint_fingerprint(text)
    wrapped = f"(kicad_footprint_lib (version 20261031) {changed})"
    assert footprint_fingerprint(wrapped) == footprint_fingerprint(text)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('(pad "1"', '(pad "3"'),
        ("(at -0.825 0)", "(at -0.9 0)"),
        ("(at 1 -0.75 90)", "(at 1 -0.75)"),
        ("(size 0.8 0.4)", "(size 1.2 0.4)"),
        ("smd rect", "smd roundrect"),
        ("(drill 0.5)", "(drill 0.6)"),
        ("(offset 0.2 0.1)", "(offset 0.2 0.2)"),
        ("(drill oval 0.6 0.4", "(drill oval 0.6 0.6"),
        ('"F.Cu" "F.Mask" "F.Paste"', '"F.Cu" "F.Mask"'),
        ("(xy 1 0.5)", "(xy 1 0.7)"),
        ('(pad "" np_thru_hole circle (at 2 2)', '(pad "" np_thru_hole circle (at 2 3)'),
    ],
)
def test_other_pads_or_holes_make_another_footprint(old, new):
    text = _footprint_with(old)
    assert footprint_fingerprint(_changed(text, old, new)) != footprint_fingerprint(text)


def test_a_footprint_is_the_same_part_wherever_kicad_put_it_on_the_board():
    board = f"(kicad_pcb (version 20241229) {TURNED} {ON_THE_BACK} {PADS})"
    assert fingerprints_on_board(board, "Parts:Uneven") == {footprint_fingerprint(UNEVEN)}
    assert fingerprints_on_board(board, "Parts:Other") == set()
    moved = _changed(board, "(at -1 -0.5 150)", "(at -1 -0.6 150)")
    assert len(fingerprints_on_board(moved, "Parts:Uneven")) == 2


def test_a_sheet_shows_the_copies_that_its_parts_really_use():
    edited = _changed(RESISTOR, '(number "1")', '(number "9")')
    copies = (
        RESISTOR.replace('(symbol "R" ', '(symbol "Device:R" ')
        + edited.replace('(symbol "R" ', '(symbol "R_1" ')
        + edited.replace('(symbol "R" ', '(symbol "Device:C" ')
    )
    placed, other = (f'(symbol (lib_id "Device:{name}"))' for name in "RC")
    sheet = f"(kicad_sch (version 20250114) (lib_symbols {copies}) {placed} {other})"
    assert fingerprints_in_sheet(sheet, "Device:R") == {symbol_fingerprint([RESISTOR])}
    other = _changed(sheet, placed, '(symbol (lib_name "R_1") (lib_id "Device:R"))')
    assert fingerprints_in_sheet(other, "Device:R") == {symbol_fingerprint([edited])}


@pytest.mark.parametrize("number", ["wide", "nan"])
def test_a_place_without_numbers_is_refused(number):
    with pytest.raises(SExprError, match="something other than numbers"):
        footprint_fingerprint(_changed(PADS, "(size 0.8", f"(size {number}"))
    with pytest.raises(SExprError, match="something other than numbers"):
        symbol_fingerprint([_changed(RESISTOR, "(at 0 3.81", f"(at {number} 3.81")])

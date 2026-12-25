import pytest

from kicad_terrarium.core.marks import marked_pins

PINS = (
    '(pin input line (at -2.54 1.27 0) (number "1")) (pin input line (at 0 -5.08 90) (number "2"))'
)


def sheet(turn, *crosses, unit=1, pins=PINS):
    marks = " ".join(f"(no_connect (at {x} {y}))" for x, y in crosses)
    return (
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Lib:X" (symbol "X_1_1" {pins}))) '
        f'{marks} (symbol (lib_id "Lib:X") (at 100 50 {turn}) (unit {unit}) '
        '(property "Reference" "U1")))'
    )


@pytest.mark.parametrize(
    ("turn", "end"),
    [
        ("0", (97.46, 48.73)),
        ("90", (98.73, 52.54)),
        ("180", (102.54, 51.27)),
        ("270", (101.27, 47.46)),
        ("0) (mirror x", (97.46, 51.27)),
        ("0) (mirror y", (102.54, 48.73)),
        ("90) (mirror x", (98.73, 47.46)),
        ("90) (mirror y", (101.27, 52.54)),
    ],
)
def test_a_cross_marks_the_pin_that_ends_there_however_the_part_is_turned(turn, end):
    assert marked_pins(sheet(turn, end)) == {"U1": {"1"}}


def test_pins_without_a_cross_and_those_of_other_units_are_not_marked():
    ends = [(97.46, 48.73), (100, 55.08)]
    assert marked_pins(sheet("0")) == {}
    assert marked_pins(sheet("0", (97.46, 48.8))) == {}
    assert marked_pins(sheet("0", *ends)) == {"U1": {"1", "2"}}
    assert marked_pins(sheet("0", *ends, unit=2)) == {}


def test_one_cross_marks_all_pins_that_kicad_stacks_there():
    stacked = '(pin input line (at 0 0 0) (number "[1-3,5]")) (pin input line (at 0 0 0))'
    assert marked_pins(sheet("0", (100, 50), pins=stacked))["U1"] >= {"1", "2", "3", "5"}

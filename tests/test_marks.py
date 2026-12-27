import pytest

from kicad_terrarium.core.marks import pin_ends

PINS = (
    '(pin input line (at -2.54 1.27 0) (number "1")) (pin input line (at 0 -5.08 90) (number "2"))'
)
FIRST, SECOND = (97.46, 48.73), (100, 55.08)


def sheet(turn, *crosses, unit=1, pins=PINS, extra=""):
    marks = " ".join(f"(no_connect (at {x} {y}))" for x, y in crosses)
    return (
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Lib:X" (symbol "X_1_1" {pins}))) '
        f'{marks} {extra} (symbol (lib_id "Lib:X") (at 100 50 {turn}) (unit {unit}) '
        '(property "Reference" "U1")))'
    )


def crossed(text):
    return pin_ends(text)["U1"].crossed


def joined(text):
    return pin_ends(text)["U1"].joined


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
    assert crossed(sheet(turn, end)) == {"1"}


def test_pins_without_a_cross_and_those_of_other_units_are_not_marked():
    assert crossed(sheet("0")) == set()
    assert crossed(sheet("0", (97.46, 48.8))) == set()
    assert crossed(sheet("0", FIRST, SECOND)) == {"1", "2"}
    assert pin_ends(sheet("0", FIRST, SECOND, unit=2)) == {}


def test_one_cross_marks_all_pins_that_kicad_stacks_there():
    stacked = '(pin input line (at 0 0 0) (number "[1-3,5]")) (pin input line (at 0 0 0))'
    assert crossed(sheet("0", (100, 50), pins=stacked)) >= {"1", "2", "3", "5"}


def test_pins_that_end_on_one_spot_are_joined():
    pins = PINS + ' (pin passive line (at -2.54 1.27 0) (number "14"))'
    assert pin_ends(sheet("90", pins=pins))["U1"].stacked == {"1": {"1", "14"}, "14": {"1", "14"}}


@pytest.mark.parametrize(
    "thing",
    [
        "(wire (pts (xy 97.46 48.73) (xy 90 48.73)))",
        "(wire (pts (xy 90 48.73) (xy 97.46 48.73)))",
        "(junction (at 97.46 48.73))",
        '(label "A" (at 97.46 48.73 0))',
        '(global_label "A" (at 97.46 48.73 180))',
        '(hierarchical_label "A" (at 97.46 48.73 0))',
        "(bus_entry (at 95 46.27) (size 2.46 2.46))",
        '(sheet (at 80 40) (size 17.46 20) (pin "A" input (at 97.46 48.73 0)))',
        '(symbol (lib_id "Lib:X") (at 94.92 47.46 180) (property "Reference" "#PWR1"))',
    ],
)
def test_a_pin_is_joined_by_everything_that_kicad_connects_there(thing):
    assert joined(sheet("0", extra=thing)) >= {"1"} and "2" not in joined(sheet("0", extra=thing))


def test_the_copies_of_a_part_do_not_join_each_other():
    """They are the same symbol, on a sheet that the project uses twice."""
    paths = "".join(f'(path "/{name}" (reference "{name}") (unit 1))' for name in ("U1", "U2"))
    twice = sheet("0", FIRST).replace('"U1")', f'"U1") (instances (project "p" {paths}))')
    found = pin_ends(twice, ["/U1", "/U2"])
    assert [(part, ends.crossed, ends.joined) for part, ends in found.items()] == [
        ("U1", {"1"}, set()),
        ("U2", {"1"}, set()),
    ]


def test_a_pin_that_something_only_passes_or_that_is_stacked_in_its_part_is_not_joined():
    assert joined(sheet("0", extra="(wire (pts (xy 90 48.73) (xy 110 48.73)))")) == set()
    stacked = '(pin input line (at 0 0 0) (number "1")) (pin input line (at 0 0 0) (number "2"))'
    ends = pin_ends(sheet("0", pins=stacked))["U1"]
    assert (ends.drawn, ends.joined) == ({"1", "2"}, set())


def test_a_wire_counts_more_than_a_cross():
    ends = pin_ends(sheet("0", FIRST, extra="(wire (pts (xy 97.46 48.73) (xy 90 48.73)))"))["U1"]
    assert (ends.joined, ends.crossed) == ({"1"}, set())


@pytest.mark.parametrize(
    ("pin", "expected"),
    [
        ('power_in line (at 0 0 0) (hide yes) (number "1")', {"1"}),
        ('power_in line (at 0 0 0) hide (number "1")', {"1"}),
        ('power_in line (at 0 0 0) (number "1")', set()),
        ('passive line (at 0 0 0) (hide yes) (number "1")', set()),
    ],
)
def test_kicad_joins_a_hidden_supply_pin_with_the_net_of_its_name(pin, expected):
    assert joined(sheet("0", pins=f"(pin {pin})")) == expected

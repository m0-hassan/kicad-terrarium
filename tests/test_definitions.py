import pytest

from kicad_terrarium.core.definitions import joined, pin_numbers, read_definitions


def _sheet(*units, extra="", name="L:X"):
    drawn = "".join(f'(symbol "X_{index}_1" {pins})' for index, pins in enumerate(units, 1))
    return f'(kicad_sch (version 20250114) (lib_symbols (symbol "{name}" {extra} {drawn})))'


def _pin(number, name="~", kind="passive"):
    return f'(pin {kind} line (name "{name}") (number "{number}"))'


def test_the_pins_of_all_units_belong_to_one_symbol():
    [(name, definition)] = read_definitions(_sheet(_pin("1", "A"), _pin("10"))).items()
    assert name == "L:X"
    assert definition.pins == {"1": "A", "10": ""}


def test_a_pin_that_two_units_name_differently_keeps_both_names():
    sheet = _sheet(_pin("[1,2]", "GND") + _pin("3"), _pin("2", "VSS") + _pin("1", "GND"))
    assert read_definitions(sheet)["L:X"].pins == {"1": "GND", "2": "GND/VSS", "3": ""}


def test_a_pin_is_unconnected_only_if_every_unit_says_so():
    nowhere = _pin("1", kind="no_connect") + _pin("2", kind="no_connect")
    assert read_definitions(_sheet(nowhere, _pin("2")))["L:X"].unconnected == {"1"}


def test_units_with_copies_of_their_own_are_still_one_part():
    footprint = '(property "Footprint" "Parts:Pad")'
    first = read_definitions(_sheet(_pin("1", "A") + _pin("9", kind="no_connect")))["L:X"]
    second = read_definitions(_sheet(_pin("2", "B") + _pin("9"), extra=footprint))["L:X"]
    whole = joined([first, second])
    assert whole.pins == {"1": "A", "2": "B", "9": ""}
    assert (whole.unconnected, whole.footprint, whole.mapped) == (set(), "Parts:Pad", False)
    assert joined([first]) == first


def test_what_else_a_pin_can_do_is_read():
    """KiCad's symbols for processors say it. Each unit can have some of the pins."""
    others = '(alternate "I2C1_SDA" bidirectional line) (alternate "TIM4_CH2" output line)'
    first = _pin("1", "PB7").removesuffix(")") + f"{others})"
    known = read_definitions(_sheet(first + _pin("2", "GND"), _pin("3", "PB8")))["L:X"]
    assert known.functions == {"1": ("I2C1_SDA", "TIM4_CH2")}
    third = _pin("3", "PB8").removesuffix(")") + '(alternate "I2C1_SCL" bidirectional line))'
    whole = joined([known, read_definitions(_sheet(third))["L:X"]])
    assert whole.functions == {"1": ("I2C1_SDA", "TIM4_CH2"), "3": ("I2C1_SCL",)}


def test_the_default_footprint_and_pin_maps_are_read():
    plain = read_definitions(_sheet(_pin("1")))["L:X"]
    assert (plain.footprint, plain.mapped) == (None, False)
    extra = '(property "Footprint" "Parts:Pad") (pin_maps (pin_map "Parts:Pad"))'
    full = read_definitions(_sheet(_pin("1"), extra=extra))["L:X"]
    assert (full.footprint, full.mapped) == ("Parts:Pad", True)


@pytest.mark.parametrize(
    ("written", "pads"),
    [
        ("7", {"7"}),
        ("[1,3-5]", {"1", "3", "4", "5"}),
        ("[A1-A3, B2]", {"A1", "A2", "A3", "B2"}),
        ("[1-99999]", {"1-99999"}),
        ("", set()),
    ],
)
def test_a_stacked_pin_stands_for_all_its_pads(written, pads):
    assert pin_numbers(written) == pads

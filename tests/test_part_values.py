"""What the value of a resistor says."""

import pytest

from kicad_terrarium.core.part_values import ohms


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("5.1k", 5_100),
        ("5,1K", 5_100),
        ("5k1", 5_100),
        ("5.1 kΩ", 5_100),
        ("5.1K/1%/0402", 5_100),
        ("10Kohm", 10_000),
        ("10 kOhm 5%", 10_000),
        ("1M", 1_000_000),
        ("4R7", 4.7),
        ("22 Ω", 22),
        ("5100", None),
        ("512", None),
        ("0402,5.1k", None),
        ("5,1 кОм", None),
        ("5.1k1", None),
        ("10kV", None),
        ("CC1", None),
        ("", None),
    ],
)
def test_the_resistance_that_a_value_says(value, expected):
    assert ohms(value) == expected

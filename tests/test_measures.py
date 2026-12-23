import pytest

from kicad_terrarium.core.measures import numbers
from kicad_terrarium.core.sexpr import SExprError, parse


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("(drill oval 1.2 .8)", [1.2, 0.8, 0]),
        ("(at 1 -2e-3 unlocked)", [1, -0.002, 0]),
        ("(at 1 2 90 unlocked)", [1, 2, 90]),
        ("(at 1 2 90 4)", [1, 2, 90]),
        ("(at)", [0, 0, 0]),
    ],
)
def test_keywords_are_passed_over_and_missing_numbers_are_zero(written, expected):
    assert numbers(parse(written, everything=True), 3) == expected
    assert numbers(None, 3) == [0, 0, 0]


@pytest.mark.parametrize("word", ["wide", "nan", '""'])
def test_anything_else_in_the_place_of_a_number_is_refused(word):
    with pytest.raises(SExprError, match=r"\(size \.\.\.\) has something other than numbers"):
        numbers(parse(f"(size 1 {word})", everything=True), 2)

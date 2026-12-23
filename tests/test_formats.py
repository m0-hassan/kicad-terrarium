import pytest

from kicad_terrarium.core.formats import (
    _RULES,
    changed_reading,
    library_version_for,
    unsupported_feature,
)

OVERBAR = '(symbol "A" (property "Value" "~RESET~"))'
BLANK = '(symbol "A" (symbol "A_1_1" (pin (name "~") (number "1"))))'
ALTERNATE = '(symbol "A" (symbol "A_1_2" (pin (name "Q") (number "1"))))'
ARC = '(symbol "A" (symbol "A_0_1" (arc (start {}) (mid {}) (end {}))))'
WIDE_ARC = ARC.format("1 0", "-1 0", "0 -1")
NARROW_ARC = ARC.format("1 0", "0.7071 0.7071", "0 1")
BOLD = '(symbol "A" (text "x" (effects (font (size 1 1) (thickness 0.2) (bold yes)))))'


@pytest.mark.parametrize(
    ("block", "boundary"),
    [
        (OVERBAR, 20210606),
        (WIDE_ARC, 20230122),
        (BLANK, 20250318),
        (ALTERNATE, 20250827),
        (BOLD, 20260826),
    ],
)
def test_a_rule_applies_only_across_its_own_boundary(block, boundary):
    assert changed_reading(block, boundary - 1, boundary) is not None
    assert changed_reading(block, boundary, 20261130) is None
    assert changed_reading(block, 20200101, boundary - 1) is None


@pytest.mark.parametrize(
    "block",
    [
        '(symbol "CONN_1_2" (property "Value" "x"))',
        ALTERNATE.replace('(symbol "A" ', '(symbol "A" (body_styles demorgan) ', 1),
        NARROW_ARC,
        BOLD.replace("(thickness 0.2) ", ""),
    ],
)
def test_ordinary_symbols_keep_their_meaning_in_every_known_format(block):
    assert changed_reading(block, 20220101, 20261130) is None


def test_a_format_newer_than_kt_knows_is_never_assumed_to_be_harmless():
    assert "doesn't know" in (changed_reading('(symbol "A")', 20261130, 20270101) or "")
    assert changed_reading('(symbol "A")', 20270101, 20270101) is None


def test_pin_maps_and_symbol_variants_are_recognized_but_not_mentions_of_them():
    assert unsupported_feature('(symbol "A" (pin_maps (pin_map "x")))')
    assert unsupported_feature('(kicad_sch (symbol (pin_map_override "x")))')
    assert unsupported_feature('(kicad_sch (symbol (variant (symbol_override "L:B"))))')
    assert unsupported_feature('(symbol "A" (property "Note" "(pin_maps)"))') is None


@pytest.mark.parametrize(
    ("schematic", "library"),
    [
        (20211123, 20211014),
        (20230121, 20220914),
        (20231120, 20231120),
        (20250114, 20241209),
        (20260306, 20251024),
        (20261130, 20261130),
        (20240602, 20240602),
        (0, 20251024),
    ],
)
def test_a_symbol_from_a_sheet_gets_the_library_format_of_the_same_kicad(schematic, library):
    assert library_version_for(schematic) == library
    if schematic:
        assert not [rule.detail for rule in _RULES if library < rule.version <= schematic]

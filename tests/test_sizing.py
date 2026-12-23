from decimal import Decimal

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.config import Config
from kicad_terrarium.core.discover import reassign_footprints
from kicad_terrarium.core.models import SymbolId
from kicad_terrarium.core.sizing import (
    SizingConfigError,
    choose_footprint,
    chosen_rules,
    default_rules,
    parse_capacitance,
    parse_resistance,
)
from kicad_terrarium.core.workflows import plan_fit

SMALL = "Capacitor_SMD:C_0603_1608Metric"
LARGE = "Capacitor_SMD:C_0805_2012Metric"


def _fit(symbol, value, rules=None):
    return choose_footprint(SymbolId.parse(symbol), value, rules or default_rules()).footprint


def _reason(symbol, value, rules=None):
    return choose_footprint(SymbolId.parse(symbol), value, rules or default_rules()).reason


@pytest.mark.parametrize(
    ("value", "farads"),
    [
        ("100nF", "1e-7"),
        ("4.7nF", "4.7e-9"),
        ("10uF", "1e-5"),
        ("470pF", "4.7e-10"),
        ("1000nF", "1e-6"),
        ("1000000pF", "1e-6"),
        ("4n7", "4.7e-9"),
        ("n47", "4.7e-10"),
        ("100n", "1e-7"),
        ("1\u00b5F", "1e-6"),
        ("1\u03bcF", "1e-6"),
        ("1UF", "1e-6"),
        (" 10 uF ", "1e-5"),
        ("4,7uF", "4.7e-6"),
        ("1e-7F", "1e-7"),
        ("1F", "1"),
    ],
)
def test_capacitances_are_read_exactly(value, farads):
    assert parse_capacitance(value) == Decimal(farads)


@pytest.mark.parametrize(
    ("value", "ohms"),
    [
        ("10k", "10000"),
        ("33R", "33"),
        ("4R7", "4.7"),
        ("49R9", "49.9"),
        ("3.32k", "3320"),
        ("3,3K", "3300"),
        ("100", "100"),
        ("0", "0"),
        ("1M", "1e6"),
        ("10Meg", "1e7"),
        ("100kR", "1e5"),
        ("10k\u03a9", "10000"),
        ("4.7 k\u2126", "4700"),
        ("22 ohm", "22"),
        ("10mR", "0.01"),
    ],
)
def test_resistances_are_read_exactly(value, ohms):
    assert parse_resistance(value) == Decimal(ohms)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "~",
        "C",
        "DNP",
        "nan",
        "inf",
        "1fF",
        "1uFF",
        "100nF 50V",
        "1,000pF",
        "0.1",
        "100",
        "1u5u",
    ],
)
def test_anything_but_a_plain_capacitance_with_a_unit_is_refused(value):
    assert parse_capacitance(value) is None


@pytest.mark.parametrize("value", ["", "~", "R", "NC", "10;2W", "10k 1%", "1u", "1,000", "10kk"])
def test_anything_but_a_plain_resistance_is_refused(value):
    assert parse_resistance(value) is None


@pytest.mark.parametrize(
    ("value", "footprint"),
    [
        ("999nF", SMALL),
        ("1uF", SMALL),
        ("1000nF", SMALL),
        ("1000000pF", SMALL),
        ("1.001uF", LARGE),
        ("10uF", LARGE),
    ],
)
def test_equal_capacitances_get_the_same_footprint_at_the_boundary(value, footprint):
    assert _fit("Device:C", value) == footprint


def test_parts_are_chosen_by_symbol_library_and_value():
    assert _fit("Device:R_US", "100k") == "Resistor_SMD:R_0603_1608Metric"
    assert _fit("Terrarium__Device:R", "100k") == "Resistor_SMD:R_0603_1608Metric"
    assert _fit("Device:C_Small", "100nF") == SMALL


@pytest.mark.parametrize(
    ("symbol", "value", "reason"),
    [
        ("Device:L", "15uH", "current data"),
        ("Device:C_Polarized", "100uF", "polarized"),
        ("Device:C", "-1uF", "plain capacitance"),
        ("Device:C", "0.1", "plain capacitance"),
        ("Device:R", "10;2W", "plain resistance"),
        ("Supplier:R", "10k", "doesn't cover symbols from Supplier"),
    ],
)
def test_a_part_left_alone_comes_with_the_reason(symbol, value, reason):
    assert _fit(symbol, value) is None
    assert reason in _reason(symbol, value)


def test_other_parts_are_not_the_business_of_fit():
    assert _fit("MCU_ST:STM32", "") is None
    assert _reason("MCU_ST:STM32", "") is None


def test_custom_rules_override_footprints_thresholds_and_libraries():
    rules = chosen_rules(
        "custom",
        {
            "resistor": "Resistor_SMD:R_0402_1005Metric",
            "capacitor": [{"footprint": "Mine:Big"}, {"max": "100nF", "footprint": "Mine:Small"}],
            "libraries": ["Device", "MyParts"],
        },
    )
    assert rules.resistor == "Resistor_SMD:R_0402_1005Metric"
    assert _fit("Device:C", "10nF", rules) == "Mine:Small"
    assert _fit("MyParts:C", "1uF", rules) == "Mine:Big"


def test_custom_rules_take_what_they_leave_out_from_the_bundled_ones():
    rules = chosen_rules("custom", {"resistor": "Mine:R"})
    assert rules.resistor == "Mine:R"
    assert rules.capacitor == default_rules().capacitor
    assert rules.libraries == default_rules().libraries
    with pytest.raises(SizingConfigError, match="no sizing rules"):
        chosen_rules("custom", {})


@pytest.mark.parametrize(
    ("sizing", "message"),
    [
        ({"resitor": "Special:Part"}, "unknown field.*resitor"),
        ({"capacitor": [{"mx": "1uF", "footprint": "A:B"}, {"footprint": "A:C"}]}, "unknown.*mx"),
        ({"capacitor": [{"max": "bad", "footprint": "A:B"}, {"footprint": "A:C"}]}, "not a valid"),
        ({"capacitor": [{"max": 5, "footprint": "A:B"}, {"footprint": "A:C"}]}, "not a valid"),
        ({"capacitor": [{"max": "0F", "footprint": "A:B"}, {"footprint": "A:C"}]}, "positive"),
        ({"capacitor": {}}, "non-empty list"),
        ({"capacitor": ["A:B"]}, "must be an object"),
        ({"capacitor": [{"max": "1uF", "footprint": "A:B"}]}, "catch-all"),
        (
            {
                "capacitor": [
                    {"max": "1uF", "footprint": "A:B"},
                    {"max": "1000nF", "footprint": "A:C"},
                    {"footprint": "A:D"},
                ]
            },
            "unique",
        ),
        ({"libraries": []}, "non-empty list"),
        ({"libraries": ["a:b"]}, "unsafe library nickname"),
        ({"resistor": ":"}, "Library:Footprint"),
        ({"resistor": "Parts:../../escape"}, "Library:Footprint"),
    ],
)
def test_mistakes_in_custom_rules_are_errors(sizing, message):
    with pytest.raises(SizingConfigError, match=message):
        chosen_rules("custom", sizing)


def _part(reference, value, *, footprint="", symbol="Device:R", extra=""):
    return (
        f'(symbol (lib_id "{symbol}") {extra} (property "Reference" "{reference}")'
        f' (property "Value" "{value}") (property "Footprint" "{footprint}"))'
    )


def test_every_placement_counts_even_before_annotation(workspace):
    workspace.root.write_text(
        "(kicad_sch (lib_symbols) "
        + _part("R?", "1k")
        + _part("R?", "2k")
        + _part("R?", "3k", footprint="Mine:R")
        + _part("R?", "4k", extra="(dnp yes)")
        + _part("R?", "5k", extra="(on_board no)")
        + _part("R7", "10;2W")
        + ")"
    )
    result = plan_fit(workspace.root, default_rules())
    assert result.applied == [("R?", "Resistor_SMD:R_0603_1608Metric")] * 2
    [parts] = result.skipped.values()
    assert [(part.reference, part.value) for part in parts] == [("R7", "10;2W")]
    result.plan.apply()
    text = workspace.root.read_text()
    assert text.count("R_0603") == 2 and text.count('"Mine:R"') == 1


SHEET = (
    "(kicad_sch\n"
    '\t(symbol\n\t\t(lib_id "Device:C_Small")\n'
    '\t\t(property "Reference" "C1")\n\t\t(property "Value" "100nF")\n'
    '\t\t(property "Footprint" "")\n\t)\n'
    '\t(symbol\n\t\t(lib_id "Device:L")\n'
    '\t\t(property "Reference" "L1")\n\t\t(property "Value" "15uH")\n'
    '\t\t(property "Footprint" "")\n\t)\n)\n'
)


def test_reassign_footprints_fills_only_matched_and_reports():
    rules = default_rules()

    def decide(item):
        return None if item.footprint else _fit(str(item.symbol_id), item.value, rules)

    new_text, applied = reassign_footprints(SHEET, decide)
    assert applied == [("C1", "Capacitor_SMD:C_0603_1608Metric")]
    assert '(property "Footprint" "Capacitor_SMD:C_0603_1608Metric")' in new_text
    assert '(lib_id "Device:L")' in new_text


def test_reassign_footprints_leaves_assigned_alone():
    filled = SHEET.replace('(property "Footprint" "")', '(property "Footprint" "keep")', 1)

    def decide(item):
        return None if item.footprint else "SHOULD_NOT_APPLY"

    _, applied = reassign_footprints(filled, decide)
    assert ("C1", "SHOULD_NOT_APPLY") not in applied


def test_fit_shows_the_whole_name_of_a_footprint_with_brackets(workspace, monkeypatch):
    rules = {"resistor": "Mine:R_0603[hand]"}
    settings = Config(sizing=rules, fit_profile="custom")
    monkeypatch.setattr("kicad_terrarium.commands.common.load_config", lambda: settings)
    workspace.root.write_text(f"(kicad_sch (lib_symbols) {_part('R1', '10k')})")
    result = CliRunner().invoke(app, ["fit", str(workspace.root), "--dry-run"])
    assert result.exit_code == 0
    assert "1  Mine:R_0603[hand]" in result.stdout

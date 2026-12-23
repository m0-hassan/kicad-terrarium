import json

import pytest

from kicad_terrarium.core.datasheets import (
    PinDifferences,
    compare_pins,
    file_name,
    is_unconnected,
    read_datasheets,
)

GOOD = {"source": "ds.pdf, page 4", "pins": {"1": "OUT", "2": "GND"}}


def write(folder, name, content):
    (folder / "datasheets").mkdir(exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (folder / "datasheets" / name).write_text(text, encoding="utf-8")


def test_a_project_without_datasheet_files_has_none(tmp_path):
    assert read_datasheets(tmp_path) == ({}, [])


def test_files_are_found_by_part_in_any_letter_case(tmp_path):
    write(tmp_path, "OPA320.json", {**GOOD, "package": "Package_TO_SOT_SMD:SOT-23-5"})
    write(tmp_path, "._OPA320.json", "left by macOS")
    write(tmp_path, ".._Odd.json", GOOD)
    write(tmp_path, "opa320.pdf", "a PDF may be here too")
    found, problems = read_datasheets(tmp_path)
    assert problems == [] and list(found) == [file_name("../Odd"), file_name("Opa320")]
    sheet = found["opa320"]
    assert sheet.pins == GOOD["pins"] and str(sheet.package) == "Package_TO_SOT_SMD:SOT-23-5"
    assert sheet.shown == "datasheets/OPA320.json"


def test_the_folder_may_be_written_in_any_letter_case(tmp_path):
    (tmp_path / "Datasheets").mkdir()
    (tmp_path / "Datasheets/OPA320.json").write_text(json.dumps(GOOD))
    found, problems = read_datasheets(tmp_path)
    assert problems == [] and found["opa320"].shown == "Datasheets/OPA320.json"


def test_two_files_for_one_part_are_a_problem(tmp_path):
    write(tmp_path, "OPA320.json", GOOD)
    write(tmp_path, "opa320.json", GOOD)
    if len(list((tmp_path / "datasheets").iterdir())) == 1:
        pytest.skip("this disk takes both names for one file")
    found, [problem] = read_datasheets(tmp_path)
    assert found["opa320"].shown == "datasheets/OPA320.json"
    assert problem.code == "invalid-datasheet-file"
    assert problem.message.endswith("opa320.json: datasheets/OPA320.json is for the same part")


def test_part_names_become_file_names():
    assert file_name("LM358/NS:A") == "lm358_ns_a"


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{", "isn't valid JSON"),
        ("[1]", "should start with"),
        ('{"pins": {"1": "A", "1": "B"}, "source": "x"}', "'1' is there twice"),
        ({**GOOD, "pin": {}}, "'pin' isn't one of its fields"),
        ({"pins": {"1": "A"}}, "source should say"),
        ({**GOOD, "source": " "}, "source should say"),
        ({"source": "x"}, "pins should list"),
        ({**GOOD, "pins": {}}, "pins should list"),
        ({**GOOD, "pins": ["OUT", "GND"]}, "pins should list"),
        ({**GOOD, "pins": {"1": ""}}, "pin '1' has no name"),
        ({**GOOD, "pins": {"1": None}}, "pin '1' has no name"),
        ({**GOOD, "pins": {"1": "~"}}, "pin '1' has no name"),
        ({**GOOD, "pins": {" ": "OUT"}}, "pin ' ' has no name"),
        ({**GOOD, "package": 5}, "package should name"),
        ({**GOOD, "package": None}, "package should name"),
        ({**GOOD, "package": "SOT-23-5"}, "invalid footprint ID"),
        ({**GOOD, "package": ""}, "package should name"),
        ({**GOOD, "package": "Package:../../secret"}, "invalid footprint ID"),
        ({**GOOD, "package": "../../secret:Package"}, "invalid footprint ID"),
        ({**GOOD, "pins": {"1": "\ud800"}}, r"'\ud800', which is only half of a character"),
        ({**GOOD, "pins": {"\udc00": "OUT"}}, "only half of a character"),
        ({**GOOD, "package": "Package:\ud800"}, "only half of a character"),
    ],
)
def test_a_file_that_cannot_be_used_says_why(tmp_path, content, reason):
    write(tmp_path, "X.json", content)
    found, [problem] = read_datasheets(tmp_path)
    assert found == {"x": None}
    assert (problem.level, problem.code) == ("error", "invalid-datasheet-file")
    assert problem.message.startswith("datasheets/X.json: ") and reason in problem.message


def test_a_file_with_endless_brackets_is_a_problem_and_not_a_crash(tmp_path):
    write(tmp_path, "X.json", "[" * 100_000)
    assert [item.code for item in read_datasheets(tmp_path)[1]] == ["invalid-datasheet-file"]


def test_a_file_in_another_encoding_is_a_problem_and_not_a_crash(tmp_path):
    write(tmp_path, "X.json", "")
    (tmp_path / "datasheets/X.json").write_bytes(json.dumps(GOOD).encode("utf-16"))
    [problem] = read_datasheets(tmp_path)[1]
    assert problem.code == "invalid-datasheet-file" and "isn't UTF-8 text" in problem.message


def test_the_mark_that_windows_editors_put_first_does_no_harm(tmp_path):
    write(tmp_path, "X.json", "\ufeff" + json.dumps({**GOOD, "pins": {"1": "\u03a9 \U0001f4a1"}}))
    found, problems = read_datasheets(tmp_path)
    assert problems == [] and found["x"].pins == {"1": "\u03a9 \U0001f4a1"}


@pytest.mark.parametrize("name", ["NC", "nc", "N/C", "N.C.", "NC.", "DNC", "NC2", "No Connect"])
def test_unconnected_pins_have_many_names(name):
    assert is_unconnected(name)


def test_other_names_are_connected():
    assert not any(is_unconnected(name) for name in ("SYNC", "ENC", "CNC1", "", "NCS"))


@pytest.mark.parametrize(
    ("symbol", "datasheet"),
    [
        ("IN+", "+IN"),
        ("+", "IN+"),
        ("-", "1IN-"),
        ("INA+", "IN A+"),
        ("+INA", "IN1+"),
        ("IN-", "IN\u2212"),
        ("INB-", "IN\u2013B"),
        ("VO", "OUTPUT"),
        ("OUTA", "1OUT"),
        ("V+", "+VS"),
        ("V+", "VCC"),
        ("VDD", "VCC"),
        ("V-", "GND"),
        ("VSS", "GND"),
        ("V_{DD}", "Vdd"),
        ("IO_{2}", "IO2"),
        ("~{RESET}", "RESET"),
        ("~{RESET}", "/RESET"),
        ("~{OE}", "OE#"),
        ("~{WR}/PB6", "PB6"),
        ("{slash}CS", "~{CS}"),
        ("PA0", "PA0-WKUP"),
        ("SDA", "SDA (SDI)"),
        ("GPIO26/ADC0", "GPIO26_ADC0"),
        ("B", "Base"),
        ("K", "Cathode"),
        ("GND", "EP"),
        ("EP", "GND"),
        ("GND", "Exposed Pad"),
        ("1EP", "Thermal Pad"),
        ("GNDPAD", "DAP"),
        ("DIE_PAD", "GND (Exposed Pad)"),
        ("V-", "PowerPAD"),
        ("AGND", "EPAD"),
        ("AGND", "GND/EP"),
        ("VSS", "EPAD(AVSSx)"),
        ("GND", "NC/EP"),
        ("GND", "E-PAD"),
        ("EP", "VOUT/Exposed-Pad"),
        ("RTN", "RTN/PAD"),
        ("EP", "NC"),
        ("~", "EP"),
        ("NC", "DNC"),
        ("~{SLEEP}", "nSLEEP"),
        ("~{FAULT}", "nFAULT/INT"),
        ("~{RST}", "RESET"),
        ("NRST", "~{RESET}"),
        ("NRST", "nRESET"),
        ("CSn", "~{CS}"),
        ("CS_N", "/CS"),
        ("CSB", "nCS"),
        ("~{LDAC}", "nLDAC"),
        ("~{LDAC}", "LDACn"),
        ("LDAC_N", "/LDAC"),
        ("EN", "ENA"),
        ("ENABLE", "EN"),
        ("~{SHDN}", "SHUTDOWN"),
        ("SCLK", "SCK"),
        ("C", "Cathode"),
        ("K", "C"),
        ("TX_N", "TXN"),
    ],
)
def test_two_spellings_of_one_name_are_the_same(symbol, datasheet):
    assert compare_pins({"1": symbol}, {"1": datasheet}) == PinDifferences()


@pytest.mark.parametrize(
    ("symbol", "datasheet"),
    [
        ("SCLK", "SDA"),
        ("D+", "IN+"),
        ("BIN1", "BIN2"),
        ("NC", "SHDN"),
        ("A", "K"),
        ("VOUT", "TAB"),
        ("EP", "VIN"),
        ("NC", "EP"),
    ],
)
def test_names_that_cannot_be_matched_are_left_to_a_person(symbol, datasheet):
    assert compare_pins({"1": symbol}, {"1": datasheet}).renamed == (("1", symbol, datasheet),)


def test_a_name_that_belongs_to_another_pin_is_a_mistake():
    amplifier = {"1": "OUT", "2": "V-", "3": "+IN", "4": "-IN", "5": "V+"}
    found = compare_pins({"1": "~", "2": "+", "3": "V-", "4": "-", "5": "V+"}, amplifier)
    assert found == PinDifferences(swapped=(("2", "+", "V-"), ("3", "V-", "+IN")))


@pytest.mark.parametrize("pad", ["EP", "PAD", "Thermal Pad", "DAP"])
def test_a_pin_exchanged_with_the_thermal_pad_is_a_mistake(pad):
    chip = {"1": "VIN", "2": "GND", "3": "NC", "4": "OUT", "5": pad}
    for number in ("1", "3", "4"):
        crossed = {**chip, number: "GNDPAD", "5": chip[number]}
        assert number in [entry[0] for entry in compare_pins(crossed, chip).swapped]
    assert compare_pins({**chip, "2": "GNDPAD", "5": "GND"}, chip) == PinDifferences()
    second = compare_pins({**chip, "3": "GNDPAD", "5": "GND"}, chip)
    assert second == PinDifferences(renamed=(("3", "GNDPAD", "NC"),))


def test_a_thermal_pad_may_be_connected_to_a_pin_that_is_where_it_belongs():
    regulator = {"1": "ADJ", "2": "OUT", "3": "IN", "4": "TAB"}
    found = compare_pins({**regulator, "4": "OUT"}, regulator)
    assert found == PinDifferences(renamed=(("4", "OUT", "TAB"),))
    written_down = {**regulator, "4": "OUT/TAB"}
    assert compare_pins({**regulator, "4": "OUT"}, written_down) == PinDifferences()


@pytest.mark.parametrize("name", ["GND", "VSS", "GND/PAD", "GNDPAD", "PAD (GND)", "VIN", "VIN/EP"])
def test_a_thermal_pad_that_belongs_to_another_pin_is_not_a_ground(name):
    regulator = {"1": "VIN", "2": "GND", "3": "VOUT", "4": "VOUT/EP"}
    found = compare_pins({**regulator, "4": name}, regulator)
    assert found == PinDifferences(swapped=(("4", name, "VOUT/EP"),))
    del regulator["1"], regulator["2"]
    found = compare_pins({**regulator, "4": name}, regulator)
    assert found == PinDifferences(renamed=(("4", name, "VOUT/EP"),))


@pytest.mark.parametrize("ground", ["GND", "VSS", "AVSS", "VSS_D", "AGND", "PGND1"])
@pytest.mark.parametrize("name", ["GND", "GND/PAD", "GNDPAD", "VSS", "AVSS", "AGND"])
def test_a_live_pad_called_a_ground_is_a_mistake_whatever_the_ground_is_called(ground, name):
    regulator = {"1": "BIAS", "2": ground, "3": "IN", "4": "IN/EP"}
    found = compare_pins({**regulator, "4": name}, regulator)
    assert found == PinDifferences(swapped=(("4", name, "IN/EP"),))
    found = compare_pins({**regulator, "2": "EN", "4": name}, {**regulator, "2": "EN"})
    assert found == PinDifferences(renamed=(("4", name, "IN/EP"),))


@pytest.mark.parametrize("name", ["VOUT", "OUT/PAD", "EP", "Thermal Pad", "~"])
def test_a_thermal_pad_that_belongs_to_another_pin_may_have_its_name(name):
    regulator = {"1": "VIN", "2": "GND", "3": "VOUT", "4": "VOUT/EP"}
    assert compare_pins({**regulator, "4": name}, regulator) == PinDifferences()


def test_two_thermal_pads_with_different_connections_are_told_apart():
    dual = {"4": "GND", "6": "INN", "15": "GND/EP", "16": "INN/EP"}
    assert compare_pins({**dual, "15": "EP", "16": "EP"}, dual) == PinDifferences()
    crossed = compare_pins({**dual, "15": "INN", "16": "GND"}, dual)
    assert [number for number, *_ in crossed.swapped] == ["15", "16"]


def test_the_channels_of_a_dual_amplifier_are_told_apart_when_the_symbol_names_them():
    dual = {"1": "1OUT", "2": "1IN-", "3": "1IN+", "5": "2IN+", "6": "2IN-", "7": "2OUT"}
    plain = {"1": "~", "2": "-", "3": "+", "5": "+", "6": "-", "7": "~"}
    assert compare_pins(plain, dual) == PinDifferences()
    named = {"1": "OUTB", "2": "INA-", "3": "INA+", "5": "INB+", "6": "INB-", "7": "OUTA"}
    assert [entry[0] for entry in compare_pins(named, dual).swapped] == ["1", "7"]


@pytest.mark.parametrize(
    ("first", "second"),
    [("INTA", "INTB"), ("TX_P", "TX_N"), ("Collector", "Cathode"), ("RST", "nRST"), ("EN", "EN1")],
)
def test_names_that_only_look_alike_are_still_told_apart(first, second):
    chip = {"1": first, "2": second}
    assert compare_pins(chip, chip) == PinDifferences()
    crossed = compare_pins({"1": second, "2": first}, chip)
    assert [number for number, _name, _right in crossed.swapped] == ["1", "2"]


def test_an_optocoupler_may_use_letters_for_its_diode_and_its_transistor():
    chip = {"1": "Anode", "2": "Cathode", "3": "Emitter", "4": "Collector"}
    assert compare_pins({"1": "A", "2": "K", "3": "E", "4": "C"}, chip) == PinDifferences()
    crossed = {"1": "A", "2": "C", "3": "E", "4": "K"}
    assert [number for number, *_ in compare_pins(crossed, chip).swapped] == ["4"]


def test_pins_without_a_name_are_only_fine_when_they_are_all_of_one_kind():
    gate = {"1": "A", "2": "GND", "3": "Y", "4": "VCC"}
    assert compare_pins({"1": "A", "2": "GND", "3": "", "4": "VCC"}, gate) == PinDifferences()
    found = compare_pins({"1": "~", "2": "GND", "3": "", "4": "VCC"}, gate)
    assert found == PinDifferences(unnamed=("1", "3"))
    padded = {**gate, "5": "Thermal Pad"}
    drawn = {"1": "A", "2": "GND", "3": "", "4": "VCC", "5": ""}
    assert compare_pins(drawn, padded) == PinDifferences()


def test_a_pin_that_only_the_symbol_leaves_unconnected_may_be_on_purpose():
    found = compare_pins({"1": "NC", "2": "OUT"}, {"1": "SHDN", "2": "OUT", "3": "NC"})
    assert found == PinDifferences(renamed=(("1", "NC", "SHDN"),))


def test_an_overbar_counts_when_a_part_has_both_forms():
    flip_flop = {"1": "D", "2": "CLK", "5": "Q", "6": "~{Q}"}
    assert compare_pins(flip_flop, flip_flop) == PinDifferences()
    crossed = {**flip_flop, "5": "~{Q}", "6": "Q"}
    assert [entry[0] for entry in compare_pins(crossed, flip_flop).swapped] == ["5", "6"]


def test_supplies_that_a_symbol_does_not_tell_apart_are_only_a_warning():
    chip = {"1": "VDD", "2": "VDDIO", "3": "GND", "4": "AGND"}
    found = compare_pins({"1": "VDD", "2": "VDD", "3": "GND", "4": "GND"}, chip)
    assert found.swapped == () and [entry[0] for entry in found.renamed] == ["2", "4"]
    crossed = compare_pins({"1": "VDDIO", "2": "VDD", "3": "GND", "4": "AGND"}, chip)
    assert [entry[0] for entry in crossed.swapped] == ["1", "2"]
    shorted = compare_pins({"1": "GND", "2": "VDDIO", "3": "GND", "4": "AGND"}, chip)
    assert [entry[0] for entry in shorted.swapped] == ["1"]


def test_only_unconnected_and_thermal_pins_may_be_missing_in_the_symbol():
    chip = {"1": "OUT", "2": "GND", "3": "NC", "4": "IN", "5": "Thermal Pad"}
    found = compare_pins({"1": "OUT", "2": "GND", "6": "IN"}, chip)
    assert (found.missing, found.extra) == (("4",), ("6",))

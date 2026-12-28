"""Processors that never start, and boards that only look like that."""

import pytest
from circuits import a_part, a_resistor, codes, problems


def _capacitor(reference, one, other, value):
    return a_part(reference, f"1 ~ {one}", f"2 ~ {other}", value=value, symbol="Device:C")


def _crystal(*more, symbol="Device:Crystal"):
    return a_part("Y1", "1 1 IN", "2 2 OUT", *more, value="16MHz", symbol=symbol)


def test_a_crystal_whose_capacitors_are_far_too_large():
    pair = _capacitor("C1", "IN", "GND", "22n"), _capacitor("C2", "GND", "OUT", "0.1uF")
    [(level, code, message)] = problems(_crystal(), *pair)
    assert (level, code) == ("error", "crystal-capacitors")
    assert message == (
        "Y1 (16MHz): C1 (22n) and C2 (0.1uF) are far too large. A crystal needs some picofarads "
        "there, or it won't start"
    )
    case = _crystal("3 G GND", "4 G GND", symbol="Device:Crystal_GND34")
    assert codes(case, *pair) == ["crystal-capacitors"]


@pytest.mark.parametrize(
    ("first", "second"),
    [("22p", "22p"), ("22n", "22p"), ("22", "22"), ("C", "C"), ("470p", "470p")],
)
def test_other_capacitors_of_a_crystal_are_left_alone(first, second):
    pair = _capacitor("C1", "IN", "GND", first), _capacitor("C2", "OUT", "GND", second)
    assert codes(_crystal(), *pair) == []


def test_large_capacitors_that_are_no_load_of_a_crystal():
    pair = _capacitor("C1", "IN", "GND", "100n"), _capacitor("C2", "OUT", "GND", "100n")
    assert codes(_crystal(symbol="Oscillator:Crystal_Oscillator"), *pair) == []
    assert codes(a_part("BZ1", "1 1 IN", "2 2 OUT", symbol="Device:Speaker_Crystal"), *pair) == []
    assert codes(a_part("Y1", "1 1 IN", "2 2 OUT", symbol="Lib:Filter"), *pair) == []
    assert codes(_crystal(), pair[0], _capacitor("C2", "OUT", "X", "100n")) == []
    unfitted = a_part("C2", "1 ~ OUT", "2 ~ GND", value="100n", symbol="Device:C", fitted=False)
    assert codes(_crystal(), pair[0], unfitted) == []
    assert codes(a_part("Y1", "1 1 IN", "2 2 +5V", symbol="Device:Crystal"), pair[0]) == []


REGULATOR = a_part("U9", "1 VOUT +3V3", "2 GND GND", "3 VIN VBUS")


def _module(enable, load, *, name="ESP32-WROOM-32", supply="+3V3", number=0):
    pins = f"1 GND {supply and 'GND'}", f"2 3V3 {supply}", f"3 EN {enable}", f"4 IO{number} {load}"
    return a_part("U1", *pins, "5 IO4 OUT", symbol=f"RF_Module:{name}", value="ESP32")


def _button(net, other="GND"):
    return a_part("SW1", f"1 1 {net}", f"2 2 {other}", symbol="Switch:SW_Push")


PULLED_UP = a_resistor("R1", "ENABLE", "+3V3")


@pytest.mark.parametrize(
    ("enable", "others", "said"),
    [
        ("-", [], "nothing pulls EN up"),
        ("ENABLE", [_capacitor("C1", "ENABLE", "GND", "1u")], "nothing pulls EN up"),
        ("ENABLE", [_button("ENABLE")], "nothing pulls EN up"),
        ("ENABLE", [a_part("TP1", "1 1 ENABLE")], "nothing pulls EN up"),
        ("GND", [], "EN leads to ground, so the module stays off"),
        ("ENABLE", [a_resistor("R1", "ENABLE", "GND")], "EN leads to ground"),
        ("ENABLE", [PULLED_UP], None),
        ("ENABLE", [PULLED_UP, _capacitor("C1", "ENABLE", "GND", "1u"), _button("ENABLE")], None),
        ("+3V3", [], None),
        ("ENABLE", [a_part("J1", "1 Pin_1 ENABLE", "2 Pin_2 GND")], None),
        ("ENABLE", [a_part("X", "1 Pin_1 ENABLE", symbol="Connector:Conn")], None),
        ("ENABLE", [a_part("U2", "1 RESET ENABLE", "2 GND GND", "3 VCC +3V3")], None),
        ("ENABLE", [a_part("Q1", "1 B A", "2 E B", "3 C ENABLE")], None),
        ("ENABLE", [a_part("SW1", "1 1 ENABLE", "2 2 GND", "3 3 +3V3", symbol="S:SW")], None),
    ],
)
def test_the_pin_that_switches_a_module_on(enable, others, said):
    """Its datasheet says that it mustn't be left open."""
    found = problems(_module(enable, "-"), REGULATOR, *others)
    assert [found[:2] for found in found] == [("error", "start-pin")] * (said is not None)
    assert said is None or f"U1 (ESP32): {said}" in found[0][2]


@pytest.mark.parametrize(
    ("load", "others", "is_held"),
    [
        ("GND", [], True),
        ("LOAD", [a_resistor("R2", "LOAD", "GND")], True),
        ("LOAD", [a_resistor("R2", "LOAD", "GND"), _capacitor("C1", "LOAD", "GND", "1n")], True),
        ("-", [], False),
        ("LOAD", [_button("LOAD")], False),
        ("LOAD", [a_resistor("R2", "LOAD", "+3V3"), _button("LOAD")], False),
        ("LOAD", [a_resistor("R2", "LOAD", "GND"), a_resistor("R3", "LOAD", "+3V3")], False),
        ("LOAD", [a_resistor("R2", "LOAD", "GND"), a_part("J1", "1 P LOAD", "2 P GND")], False),
        ("LOAD", [a_resistor("R2", "LOAD", "LED"), a_part("D1", "1 K GND", "2 A LED")], False),
    ],
)
def test_the_pin_that_asks_for_a_new_program(load, others, is_held):
    found = problems(_module("ENABLE", load), REGULATOR, PULLED_UP, *others)
    assert [found[:2] for found in found] == [("error", "start-pin")] * is_held
    if is_held:
        assert found[0][2].endswith(
            "IO0 leads to ground, so the module waits for a new program at each start"
        )


@pytest.mark.parametrize(
    ("name", "number", "is_known"),
    [
        ("ESP32-WROVER", 0, True),
        ("ESP32-S3-WROOM-1", 0, True),
        ("ESP32-C3-WROOM-02", 9, True),
        ("ESP32-C6-MINI-1", 9, True),
        ("ESP32-C3-WROOM-02", 0, False),
        ("ESP32-WROOM-32", 9, False),
        ("ESP32-DevKitC", 0, False),
        ("ESP32-S3-WROOM-1-Board", 0, False),
        ("ESP32-S3", 0, False),
    ],
)
def test_newer_modules_have_that_pin_elsewhere(name, number, is_known):
    module = _module("ENABLE", "GND", name=name, number=number)
    assert codes(module, REGULATOR, PULLED_UP) == ["start-pin"] * is_known


def test_a_module_that_nobody_has_connected_yet_says_nothing():
    assert codes(_module("-", "-", supply="-"), REGULATOR) == []
    assert codes(_module("-", "-")) == []
    ground = a_part("U1", "1 GND GND", "2 3V3 GND", "3 EN -", symbol="RF_Module:ESP32-WROOM-32")
    assert codes(ground, REGULATOR) == []


def test_a_pin_that_kicad_doesnt_tell_about_is_left_alone():
    assert problems(_module("-", "-"), REGULATOR, lost=["U1.3"]) == []


@pytest.mark.parametrize(
    ("name", "others", "is_wrong"),
    [
        ("STM32F103C8Tx", [a_resistor("R1", "BOOT", "+3V3")], True),
        ("STM32F103C8Tx", [a_resistor("R1", "BOOT", "+3V3"), _button("BOOT")], True),
        ("STM32F103C8Tx", [a_resistor("R1", "BOOT", "GND")], False),
        ("STM32F103C8Tx", [a_resistor("R1", "BOOT", "GND"), _button("BOOT", "+3V3")], False),
        ("STM32F103C8Tx", [a_part("JP1", "1 A +3V3", "2 C BOOT", "3 B GND")], False),
        ("STM32F103C8Tx", [], False),
        ("STM32G431CBUx", [a_resistor("R1", "BOOT", "+3V3")], False),
    ],
)
def test_the_pin_that_starts_the_loader_of_an_stm32(name, others, is_wrong):
    chip = a_part("U1", "1 VDD +3V3", "2 VSS GND", "3 BOOT0 BOOT", symbol=f"MCU_ST:{name}")
    found = problems(chip, REGULATOR, *others)
    assert [found[:2] for found in found] == [("error", "start-pin")] * is_wrong
    if is_wrong:
        assert found[0][2] == (
            "U1: BOOT0 leads to the supply, so the chip never starts the program in its flash"
        )


@pytest.mark.parametrize(
    ("symbol", "value", "more", "is_board"),
    [
        ("ESP32-DEVKITC-32D", "ESP32-WROOM-32D", [], True),
        ("ESP32-WROOM-32", "ESP32 DevKit", [], True),
        ("ESP32-S2-MINI", "~", ["9 VBUS +5V"], True),
        ("ESP32-WROOM-32", "~", ["9 +5V USB"], True),
        ("ESP32-WROOM-32", "~", [], False),
    ],
)
def test_a_development_board_has_what_its_module_needs(symbol, value, more, is_board):
    """It can be called like the module, but then it has a pin for the power from USB."""
    pins = "1 GND GND", "2 3V3 +3V3", "3 EN -", "4 IO0 -", *more
    board = a_part("U1", *pins, symbol=f"Mine:{symbol}", value=value)
    assert codes(board, REGULATOR) == ([] if is_board else ["start-pin"])


def test_a_module_whose_supply_kt_doesnt_know_by_name():
    module = _module("VCELL", "-", supply="VCELL")
    cell = a_part("BT1", "1 + VCELL", "2 - GND")
    assert codes(module, cell) == []
    assert codes(_module("-", "-", supply="VCELL"), cell) == ["start-pin"]


def test_a_module_that_only_runs_while_somebody_presses_a_button():
    down = a_resistor("R1", "ENABLE", "GND")
    module = _module("ENABLE", "-")
    assert codes(module, REGULATOR, down) == ["start-pin"]
    assert codes(module, REGULATOR, down, _button("ENABLE", "+3V3")) == []
    [(_level, _code, message)] = problems(module, REGULATOR, _button("ENABLE", "+3V3"))
    assert "nothing pulls EN up" in message

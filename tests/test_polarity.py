"""Diodes, transistors and capacitors the wrong way round, and what only looks like it."""

import pytest
from circuits import a_part, a_resistor, codes, problems


def _diode(anode, cathode, value="", symbol="Device:D"):
    return a_part("D1", f"1 K {cathode}", f"2 A {anode}", value=value, symbol=symbol)


@pytest.mark.parametrize(
    ("diode", "is_wrong"),
    [
        (_diode("+5V", "GND"), True),
        (_diode("GND", "+5V"), False),
        (_diode("+5V", "+3V3"), False),
        (_diode("+5V", "GND", "SMBJ5.0CA"), False),
        (_diode("+5V", "GND", "SMBJ5.0A"), True),
        (_diode("+5V", "GND", "SMBJ5.0A", "Project1B:D"), True),
        (_diode("GND", "+5V", "TVS", "Device:D_Filled"), False),
        (_diode("GND", "+5V", "red", "Device:LED"), True),
        (_diode("+5V", "GND", "red", "Device:LED"), False),
    ],
)
def test_a_diode_the_wrong_way_round(diode, is_wrong):
    assert codes(diode) == ["reversed-part"] * is_wrong


@pytest.mark.parametrize("net", ["VIN", "+IN", "AVIN", "CH1/+SIG"])
def test_two_diodes_back_to_back_only_limit_a_signal(net):
    """An input can have the name of a supply."""
    first = _diode(net, "GND", "1N4148")
    back = a_part("D2", f"1 K {net}", "2 A GND", value="1N4148", symbol="Device:D")
    same = a_part("D2", "1 K GND", f"2 A {net}", value="1N4148", symbol="Device:D")
    other = a_part("D2", f"1 K {net}", "2 A GND", value="SMBJ5.0A", symbol="Device:D")
    assert codes(first, back) == []
    assert codes(first, same) == ["reversed-part"]
    assert codes(first, other) == ["reversed-part"]


@pytest.mark.parametrize("net", ["+5V", "3V3", "VBUS", "+BATT"])
def test_a_second_diode_doesnt_hide_one_that_shorts_the_supply(net):
    reverse = _diode(net, "GND", "SS34")
    clamp = a_part("D2", f"1 K {net}", "2 A GND", value="SS34", symbol="Device:D")
    assert codes(reverse, clamp) == ["reversed-part"]


def test_the_drawing_of_a_diode_counts_more_than_its_names():
    """Names that a symbol hides can be wrong, and pins without a name are no obstacle."""
    named, bare = _diode("+5V", "GND"), a_part("D1", "1 ~ GND", "2 ~ +5V")
    assert problems(named, cathodes={"D1": "2"}) == problems(named, cathodes={"D1": None}) == []
    assert codes(bare) == []
    [(level, code, _message)] = problems(bare, cathodes={"D1": "1"})
    assert (level, code) == ("error", "reversed-part")


def test_a_part_with_one_pin_called_c_is_no_diode():
    """A filter or a test plug can have a drawing with a triangle as well."""
    other = a_part("U1", "1 C GND", "2 IN +5V")
    assert codes(a_part("U1", "1 X GND", "2 IN +5V")) == []
    assert problems(a_part("U1", "1 X GND", "2 IN +5V"), cathodes={"U1": "1"}) == []
    assert codes(other) == []


def test_the_resistor_of_an_led_doesnt_hide_its_direction():
    resistor = a_resistor("R1", "+3V3", "K1", "1k")
    assert codes(_diode("GND", "K1", "red", "Device:LED"), resistor) == ["reversed-part"]
    assert codes(_diode("K1", "GND", "red", "Device:LED"), resistor) == []


def _led(anode, cathode):
    return a_part("D1", f"1 K {cathode}", f"2 A {anode}", value="red", symbol="Device:LED")


def _fet(gate, source, drain, reference="Q1", **more):
    pins = f"1 G {gate}", f"2 S {source}", f"3 D {drain}"
    return a_part(reference, *pins, **{"symbol": "Transistor_FET:2N7002", **more})


CHIP = a_part("U1", "1 PA0 X", "2 VDD +5V", "3 GND GND")


@pytest.mark.parametrize(
    ("anode", "others", "level"),
    [
        ("X", [CHIP], "question"),
        ("Y", [CHIP, a_resistor("R1", "Y", "X", "1k")], "question"),
        ("Y", [a_resistor("R1", "Y", "GND", "1k")], "error"),
        ("Y", [_fet("CONTROL", "GND", "Y")], "error"),
        ("Y", [_fet("CONTROL", "Z", "Y"), a_resistor("R1", "Z", "GND", "0R1")], "error"),
        ("Y", [_fet("CONTROL", "Y", "GND"), CHIP], "question"),
        ("Y", [], None),
        ("Y", [a_resistor("R1", "Y", "+12V", "1k")], None),
        ("Y", [_fet("CONTROL", "GND", "Y"), a_part("L1", "1 1 Y", "2 2 +3V3")], None),
        ("Y", [a_part("C1", "1 ~ Y", "2 ~ GND")], None),
        ("Y", [a_part("R_LED1", "1 ~ +12V", "2 ~ Y", symbol="Device:R_Small")], None),
        ("Y", [a_part("C_LED1", "1 ~ X", "2 ~ Y", symbol="Device:C"), CHIP], None),
        ("Y", [a_part("BT1", "1 + +5V", "2 - Y"), CHIP], None),
    ],
)
def test_an_led_whose_cathode_leads_to_the_supply(anode, others, level):
    """A chip can't light it like that, and neither can a switch to ground. A coil can.

    An LED between the ends of a battery shows that somebody put it in the wrong way.
    """
    found = problems(_led(anode, "+5V"), *others)
    assert [found[:2] for found in found] == [(level, "reversed-part")] * (level is not None)
    behind = problems(_led(anode, "K"), a_resistor("R9", "K", "+5V", "330"), *others)
    assert [found[:2] for found in behind] == [found[:2] for found in found]
    assert codes(_led("+5V", anode), *others) == []


def test_two_leds_that_go_both_ways_limit_a_signal():
    """A guitar pedal has them between its signal and half of the supply."""
    volume = a_part("RV1", "1 1 TONE", "2 2 OUT", "3 3 GND")
    back = a_part("D2", "1 K TONE", "2 A 4V5", symbol="Device:LED")
    assert codes(_led("TONE", "4V5"), back, volume) == []
    assert codes(_led("TONE", "4V5"), volume) == ["reversed-part"]


def test_the_message_about_an_led_says_where_its_ends_lead():
    [(_level, _code, message)] = problems(_led("X", "+5V"), CHIP)
    assert message == (
        "D1 (red): the cathode leads to +5V, and the anode only to U1. Is it the wrong way round?"
    )


@pytest.mark.parametrize(
    ("anode", "cathode", "value", "is_wrong"),
    [
        ("+12V", "COIL", "1N4148", True),
        ("COIL", "+12V", "1N4148", False),
        ("+12V", "OUT", "1N4148", False),
        ("+12V", "COIL", "SMBJ15CA", False),
    ],
)
def test_the_diode_of_a_coil_that_a_transistor_switches(anode, cathode, value, is_wrong):
    relay = a_part("K1", "1 A1 +12V", "2 A2 COIL")
    found = problems(_diode(anode, cathode, value), relay, _fet("CONTROL", "GND", "COIL"))
    assert [found[:2] for found in found] == [("error", "reversed-part")] * is_wrong
    if is_wrong:
        assert found[0][2] == (
            "D1 (1N4148): the anode is on +12V and the cathode on Q1, which shorts the supply when "
            "it switches on"
        )


NMOS = {"symbol": "Transistor_FET:2N7002", "description": "60V Vds, N-Channel MOSFET, SOT-23"}
PULL_UP = a_resistor("R1", "OUT", "+5V")


def test_a_transistor_whose_ends_are_exchanged():
    [(level, code, message)] = problems(_fet("IN", "OUT", "GND", **NMOS), PULL_UP)
    assert (level, code) == ("error", "reversed-part")
    assert message == (
        "Q1: pin 3 (D) is on GND and pin 2 (S) is on OUT, so it always conducts through the diode "
        "inside it"
    )
    bipolar = a_part("Q1", "1 B IN", "2 E OUT", "3 C GND", symbol="Transistor_BJT:NPN")
    [(level, code, message)] = problems(bipolar, PULL_UP)
    assert (level, code) == ("question", "reversed-part")
    assert message.endswith("(E) is on OUT. Is it the wrong way round?")


@pytest.mark.parametrize(
    ("transistor", "other"),
    [
        (_fet("IN", "GND", "OUT", **NMOS), PULL_UP),
        (_fet("IN", "OUT", "GND", **NMOS), a_resistor("R1", "OUT", "LOAD")),
        (_fet("IN", "OUT", "GND", symbol="Transistor_FET:AO3401A"), PULL_UP),
        (_fet("IN", "OUT", "GND", symbol="Device:Q_PMOS_GSD"), PULL_UP),
        (_fet("IN", "OUT", "GND", symbol="Device:Q_NJFET", description="N-JFET"), PULL_UP),
        (_fet("IN", "GND", "GND", **NMOS), PULL_UP),
        (_fet("IN", "OUT", "+5V", **NMOS), a_resistor("R1", "OUT", "GND")),
        (_fet("IN", "OUT", "GND", **NMOS), a_part("D2", "1 K OUT", "2 A +5V")),
    ],
)
def test_a_transistor_that_can_be_meant_that_way(transistor, other):
    """P types and those with a JFET inside work the other way, or it isn't clear what they do."""
    assert codes(transistor, other) == []


def test_a_coil_or_a_diode_can_pull_the_end_of_a_transistor_up():
    diode = a_part("D2", "1 K +12V", "2 A COIL", symbol="Device:D")
    turned = _fet("IN", "COIL", "GND", **NMOS)
    assert codes(turned, a_part("K1", "1 A1 +12V", "2 A2 COIL"), diode) == ["reversed-part"]


def test_a_transistor_with_other_legs_than_its_drawing_says_nothing():
    """Then only the names in the drawing are wrong, and the wires fit the real part."""
    turned = _fet("IN", "OUT", "GND", **NMOS)
    assert problems(turned, PULL_UP, turned={"Q1"}) == []
    diode = _diode("+12V", "OUT", "1N4148")
    switch = _fet("IN", "GND", "OUT")
    assert codes(diode, switch) == ["reversed-part"]
    assert problems(diode, switch, turned={"Q1"}) == []


def test_an_electrolytic_the_wrong_way_round():
    def capacitor(plus, minus, symbol="Device:C_Polarized"):
        return a_part("C1", f"1 ~ {plus}", f"2 ~ {minus}", symbol=symbol)

    assert codes(capacitor("GND", "+9V")) == ["reversed-part"]
    assert codes(capacitor("+9V", "GND")) == []
    assert codes(capacitor("GND", "+9V", "Device:C")) == []


@pytest.mark.parametrize(
    ("diode", "transistor", "more", "is_wrong"),
    [
        (("VBUS", "X"), ("X", "GND"), [], True),
        (("VBUS", "X"), ("X", "SHUNT"), [a_resistor("R1", "SHUNT", "GND", "0R1")], True),
        (("VBUS", "X"), ("X", "OUT"), [a_resistor("R1", "OUT", "GND", "10k")], False),
        (("VBUS", "X"), ("X", "OUT"), [a_resistor("R1", "OUT", "GND", "R")], False),
        (("VBUS", "+5V"), ("+5V", "GND"), [], False),
    ],
)
def test_only_a_transistor_without_a_resistor_can_short_a_supply(diode, transistor, more, is_wrong):
    """A follower, a sensor for light and a diode between two supplies are no short."""
    upper, lower = transistor
    follower = a_part("Q1", "1 B IN", f"2 C {upper}", f"3 E {lower}")
    assert codes(_diode(*diode, "SS14"), follower, *more) == ["reversed-part"] * is_wrong


def test_a_zener_diode_can_protect_the_gate_of_a_transistor():
    """The output is off while the other transistor holds the gate low."""
    switch = a_part("Q2", "1 G ON", "2 D GATE", "3 S GND")
    assert codes(_diode("+24V", "GATE", "BZX84C12", "Device:D_Zener"), switch) == []
    known = a_part("D1", "1 K GATE", "2 A +24V", value="BZX84", description="5W Zener diode")
    assert codes(known, switch) == []
    assert codes(_diode("+24V", "GATE", "1N4148"), switch) == ["reversed-part"]


def test_several_diodes_in_both_directions_only_limit_a_signal():
    """Two of each kind, as in a guitar pedal. Every order gives the same answer."""
    ends = ("+IN", "GND"), ("+IN", "GND"), ("GND", "+IN"), ("GND", "+IN")
    diodes = [
        a_part(f"D{number}", f"1 K {cathode}", f"2 A {anode}", value="1N4148", symbol="Device:D")
        for number, (anode, cathode) in enumerate(ends, 1)
    ]
    assert codes(*diodes) == codes(*reversed(diodes)) == []
    assert codes(*diodes[:2]) == ["reversed-part"]


@pytest.mark.parametrize(
    ("symbol", "is_led"),
    [
        ("Mine:LED_Red", True),
        ("LED:CQY99", True),
        ("Terrarium__LED:CQY99", True),
        ("my-leds:Red", True),
        ("led-strip:D_Fast", False),
        ("led_driver:barrel_jack", False),
        ("Lib:FILLED", False),
    ],
)
def test_the_library_of_an_led_can_say_what_it_is(symbol, is_led):
    """A library for an LED strip has other parts, too. Those can be anything."""
    assert codes(_diode("GND", "+5V", symbol=symbol)) == ["reversed-part"] * is_led


def test_a_light_for_a_reversed_supply_has_one_for_a_good_supply_beside_it():
    rail = [a_resistor("R1", "+12V", "GOOD"), a_resistor("R2", "+12V", "BAD")]
    bad = a_part("D5", "1 K BAD", "2 A GND", value="red", symbol="Device:LED")
    good = a_part("D4", "1 K GND", "2 A GOOD", value="green", symbol="Device:LED")
    [(level, code, message)] = problems(bad, good, *rail)
    assert (level, code) == ("question", "reversed-part")
    assert message.endswith("Is it a light for a reversed supply?")
    elsewhere = a_part("D4", "1 K GND", "2 A +5V", value="green", symbol="Device:LED")
    for others in ((), (elsewhere,), (a_part("D6", "1 K X", "2 A GOOD", symbol="Device:LED"),)):
        assert [level for level, *_ in problems(bad, *rail, *others)] == ["error"]


def test_a_light_beside_a_fuse_shows_that_it_has_blown():
    light = a_part("D1", "1 K +12V", "2 A X", symbol="Device:LED")
    resistor = a_resistor("R1", "RAW", "X")
    assert codes(light, resistor, a_part("F1", "1 ~ RAW", "2 ~ +12V")) == []
    chip = a_part("U1", "1 OUT RAW", "2 GND GND", "3 VCC +12V")
    assert codes(light, resistor, chip) == ["reversed-part"]


def test_an_led_at_two_supplies_always_gives_the_same_message():
    pulled = [a_resistor("R1", "X", "+5V"), a_resistor("R2", "X", "+3V3")]
    chip = a_part("U1", "1 OUT Y", "2 GND GND", "3 VCC +5V")
    [(_level, _code, message)] = problems(_diode("Y", "X", "", "Device:LED"), *pulled, chip)
    assert "the cathode leads to +5V" in message


@pytest.mark.parametrize("net", ["BAT-", "SYS_GND", "-12V", "V_NEG"])
def test_a_transistor_in_the_way_back_to_a_battery_is_no_mistake(net):
    """TI shows it like this for a load that somebody can switch off."""
    switch = a_part("Q1", "1 G ON", f"2 S {net}", "3 D GND", symbol="Transistor_FET:NMOS")
    clamp = a_part("D1", "1 K +BATT", f"2 A {net}", value="SMBJ15A", symbol="Device:D_TVS")
    pulled = a_resistor("R1", net, "+BATT")
    assert codes(switch, clamp, pulled) == []
    turned = a_part("Q1", "1 G ON", "2 S OUT", "3 D GND", symbol="Transistor_FET:NMOS")
    assert codes(turned, a_resistor("R1", "OUT", "+BATT")) == ["reversed-part"]


def test_a_pnp_transistor_whose_description_names_its_partner():
    pins = "1 B IN", "2 E OUT", "3 C GND"
    pulled = a_resistor("R1", "OUT", "+5V")
    said = "PNP transistor, the partner of the NPN BC847"
    assert codes(a_part("Q1", *pins, value="BC857", description=said), pulled) == []
    said = "NPN transistor"
    assert codes(a_part("Q1", *pins, description=said), pulled) == ["reversed-part"]

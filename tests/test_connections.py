"""Connections that are wrong on nearly every board, and what looks like one but isn't."""

import pytest
from circuits import a_part, a_resistor, codes, problems

from kicad_terrarium.core import netlist
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.connections import check_connections
from kicad_terrarium.core.netlist import Netlist


@pytest.mark.parametrize(
    ("name", "net", "is_wrong"),
    [
        ("GND", "+3V3", True),
        ("AGND", "/Power/+5V", True),
        ("VSS", "VCC", True),
        ("VCC", "GND", True),
        ("GND", "0V", False),
        ("GND", "/0V_A", False),
        ("VCC", "0V", True),
        ("GND", "0V9", True),
        ("VDDIO", "AGND", True),
        ("GND", "GND", False),
        ("VCC", "+5V", False),
        ("GND", "VBUS_DET", False),
        ("GND", "VCC_EN", False),
        ("GND/VSEL", "+3V3", False),
        ("VOUT", "GND", False),
        ("GND", "Net-(U1-GND)", False),
    ],
)
def test_supply_and_ground_mixed_up(name, net, is_wrong):
    chip = a_part("U1", f"1 {name} {net}", "2 OUT A", "3 IN B")
    assert codes(chip) == ["supply-mixed-up"] * is_wrong


def test_a_chip_with_vss_and_a_ground_can_have_its_supply_on_vss():
    bridge = a_part("U3", "4 Vs VCC", "8 GND GND", "9 Vss +5V")
    assert codes(bridge) == []
    assert codes(a_part("U3", "4 Vs VCC", "8 GND +5V", "9 Vss +5V")) == ["supply-mixed-up"]


def test_the_pins_with_one_mistake_are_named_together():
    pins = [f"{number} GND +3V3" for number in ("A1", "A12", "B1")]
    [(level, _code, message)] = problems(a_part("U1", *pins, value="BGA"))
    assert level == "error"
    assert message == "U1 (BGA): pins A1, A12 and B1 (GND) are on +3V3"


HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"


@pytest.mark.parametrize(
    ("part", "stand_ins", "asks"),
    [
        (a_part("U1", "1 VCC GND", "2 OUT A", "3 IN B"), (), "Does the part need power?"),
        (a_part("J1", "1 GND +5V", "2 SCL A", "3 SDA B"), (), "used for something else?"),
        (
            a_part("H1", "1 GND +5V", "2 A A", "3 B B", symbol="Connector:Conn"),
            (),
            "something else?",
        ),
        (a_part("J1", "1 GND +5V", "2 VCC GND", "3 SDA B"), (), ""),
        (a_part("U1", "1 GND +5V", "2 VCC GND", "3 O A", footprint=HEADER), (), ""),
        (
            a_part("U1", "1 GND +5V", "2 VCC GND", "3 O A", footprint=HEADER),
            {"U1"},
            "but it stands on PinHeader_1x03_P2.54mm_Vertical. Is it a module with its pins in "
            "another order?",
        ),
    ],
)
def test_a_supply_on_the_wrong_pin_can_have_another_reason(part, stand_ins, asks):
    [(level, code, message)] = problems(part, stand_ins=stand_ins)
    assert (level, code) == ("question" if asks else "error", "supply-mixed-up")
    assert message.endswith(asks)


def test_the_lower_end_of_a_supply_belongs_on_ground():
    """An op-amp with one supply has its V- there, and V+ is where the supply is."""
    assert codes(a_part("U1", "1 OUT A", "4 V- GND", "5 IN B", "8 V+ +5V")) == []
    assert codes(a_part("U1", "1 OUT A", "4 V- +5V", "5 IN B", "8 V+ GND")) == ["supply-mixed-up"]


@pytest.mark.parametrize("ground", ["3 EP GND", "3 GND_1 GND", "3 0V GND", "3 GND A"])
def test_a_supply_pin_on_ground_is_wrong_whatever_the_ground_pin_is_called(ground):
    chip = a_part("U1", "1 VDD +3V3", "2 VDDA GND", ground)
    assert [message for _level, _code, message in problems(chip)] == ["U1: pin 2 (VDDA) is on GND"]


@pytest.mark.parametrize("signal", ["3 IN+ A", "3 IN+ GND"])
@pytest.mark.parametrize(
    ("other", "level"), [("5 VCC +3V3", "question"), ("5 VCC A", "error"), ("5 0V +3V3", "error")]
)
def test_a_supply_pin_can_be_the_ground_pin_with_a_wrong_name(other, level, signal):
    """One maker's op-amps have VDD at the lower end and VCC at the upper one."""
    chip = a_part("U1", "2 VDD GND", signal, "4 OUT B", other)
    [(found, _code, message)] = problems(chip, a_part("U2", "1 GND GND", "2 VCC +3V3"))
    assert found == level
    assert ("no pin is called ground" in message) == (level == "question")


@pytest.mark.parametrize(
    ("pins", "is_wrong"),
    [
        (["1 GND GND", "2 DQ A", "3 VDD GND"], False),
        (["1 GND +3V3", "2 DQ A", "3 VDD GND"], True),
        (["1 GND GND", "2 DQ A", "3 CLK B", "4 VCC GND"], True),
        (["2 CAP+ A", "3 GND +5V", "4 CAP- B", "5 OUT GND", "8 V+ +10V"], False),
        (["2 CAP+ A", "3 GND +5V", "4 CAP- B", "5 VOUT GND", "8 V+ +10V"], False),
        (["2 CAP+ A", "3 GND +5V", "4 CAP- B", "5 OUT C", "8 V+ +10V"], True),
        (["2 CAP+ A", "3 GND +5V", "4 CAP- B", "5 OUT GND", "8 V+ GND"], True),
    ],
)
def test_some_chips_take_their_supply_in_another_way(pins, is_wrong):
    """From the only wire for data, or turned round to double a voltage."""
    assert codes(a_part("U1", *pins)) == ["supply-mixed-up"] * is_wrong


@pytest.mark.parametrize(
    ("pins", "level"),
    [
        (["1 OUT A", "4 V- -12V", "5 IN B", "8 V+ GND"], "question"),
        (["1 VCC GND", "2 Q A", "8 VEE Net-(FB1-Pad2)"], "question"),
        (["1 VCC GND", "2 Q A", "8 VEE GND"], "error"),
        (["1 VCC GND", "2 Q A", "8 VEE +5V"], "error"),
        (["2 V+ C", "6 V- Net-(C4-Pad2)", "15 GND GND", "16 VCC GND"], "error"),
        (["2 VNEG Net-(C2-Pad1)", "9 AGND GND", "8 AVDD GND"], "error"),
        (["5 VSS +5V", "10 TEST A", "12 VDD -10V"], "question"),
        (["5 VSS +5V", "10 TEST A", "12 VDD VDD"], "error"),
        (["5 VSS +5V", "10 TEST A", "12 VDD VEE", "14 VCC +3V3"], "error"),
    ],
)
def test_only_a_chip_without_a_ground_can_work_below_ground(pins, level):
    """The negative pin of an RS-232 driver is always on a capacitor, and says nothing."""
    [(found, code, message)] = problems(a_part("U1", *pins), a_part("U2", "1 VCC +5V", "2 GND GND"))
    assert (found, code) == (level, "supply-mixed-up")
    assert message.endswith("Does it work below ground?") == (level == "question")


def test_ground_and_a_supply_that_are_one_net_are_one_mistake():
    """Every part that needs ground would have a message of its own otherwise."""
    chips = [
        a_part(f"U{number}", "1 GND +3V3", "2 VCC +5V", "3 IN A", symbol=f"Lib:Chip{number}")
        for number in range(1, 5)
    ]
    chips[3] = a_part("U4", "1 GND +3V3", "2 VCC GND", "3 IN A", symbol="Lib:Chip4")
    joined, own = problems(*chips)[::-1]
    assert joined[2].startswith("U1, U2, U3 and 1 more have their pins for ground on +3V3, so")
    assert own[2] == "U4: pin 2 (VCC) is on GND"
    assert len(problems(*chips[:2])) == 1


def test_chips_with_their_ground_on_a_supply_join_nothing_if_there_is_another_ground():
    """Then these are two nets, and each chip is wrong for itself."""
    names = [f"U{number}" for number in range(1, 10)]
    swapped = [a_part(name, "1 VCC GND", "2 GND +3V3", "3 IN A", symbol=name) for name in names]
    right = a_part("X1", "1 GND GND", "2 VCC +3V3", "3 IN A")
    [(_level, _code, message)] = problems(*swapped, right)
    assert message == "U1-U9: pin 1 (VCC) is on GND and pin 2 (GND) is on +3V3"
    assert "are one net" in problems(*swapped)[-1][2]


def test_parts_with_the_same_mistake_share_a_message():
    lamps = [
        a_part(f"D{number}", "1 K +5V", "2 A GND", value="red", symbol="Device:LED")
        for number in (10, 2, 1)
    ]
    [(_level, _code, message)] = problems(*lamps)
    assert message.startswith("D1, D2 and D10 (red): the anode leads to ground")
    more = [a_part(f"D{number}", "1 K +5V", "2 A GND", symbol="Device:LED") for number in (3, 4)]
    assert problems(*lamps, *more)[0][2].startswith("D1-D4 and D10: the anode")
    lamps[0] = a_part("D10", "1 K +5V", "2 A GND", value="blue", symbol="Device:LED")
    assert problems(*lamps)[0][2].startswith("D1, D2 and D10: the anode")


def test_a_symbol_with_one_number_for_two_pins():
    """KiCad gives the pad only one of the two nets."""
    memory = a_part("U1", "13 IO3 D3", "15 IO5 D5", "15 IO7 D7", footprint="Package_DIP:DIP-24")
    second = a_part("U2", "13 IO3 D3", "15 IO5 D4", "15 IO7 D6", footprint="Package_DIP:DIP-24")
    other = a_part("U3", *(f"{number} IO{number} D{number}" for number in range(8)))
    [(level, code, message)] = problems(memory, second, other)
    assert (level, code) == ("error", "doubled-pin")
    what = "the symbol has pin 15 twice, as IO5 and IO7, on different nets"
    assert message == f"U1 and U2: {what}. A pad has only one net"
    same = a_part("U1", "1 GND GND", "1 GNDA GND", "2 A A", footprint="Lib:F")
    assert codes(same) == []
    assert codes(a_part("U1", "1 A D1", "1 B D2", "2 C D3"), other) == []
    nameless = a_part("P1", "5 ~ D1", "5 VCC D2", footprint="Lib:F")
    what = "the symbol has pin 5 twice on different nets. A pad has only one net"
    assert problems(nameless, other) == [("error", "doubled-pin", f"P1: {what}")]


def test_a_hidden_second_pin_may_lead_nowhere():
    """The board can still be right, because KiCad gives the pad one of the two nets."""
    plug = a_part("J1", "1 A A", "5 GND GND", "5 VBUS VBUS", footprint="Lib:F")
    assert codes(plug) == []
    [(level, code, message)] = problems(plug, a_part("R1", "1 ~ A", "2 ~ GND"))
    assert (level, code) == ("question", "doubled-pin")
    assert message == (
        "J1: the symbol has pin 5 twice, as GND and VBUS, on different nets, and only one of them "
        "leads anywhere. Is the pad on that one?"
    )
    both = a_part("U2", "1 IN VBUS", "2 GND GND")
    assert [level for level, code, _said in problems(plug, both) if code == "doubled-pin"] == [
        "error"
    ]


def _usb(first, second, *, name="USB_C_Receptacle", vbus="VBUS", reference="J1"):
    pins = f"A4 VBUS {vbus}", f"A5 CC1 {first}", f"B5 CC2 {second}"
    return a_part(reference, *pins, symbol=f"Connector:{name}")


def test_a_usb_c_socket_with_its_ground_on_a_supply_is_no_usb_port():
    """A tester for cables lights an LED for each wire like this."""
    charger = a_part("U2", "1 IN VBUS", "2 GND GND")
    pins = "A1 GND +3V3", "A4 VBUS VBUS", "A5 CC1 A", "B5 CC2 A"
    socket = a_part("J1", *pins, symbol="Connector:USB_C_Receptacle")
    assert codes(socket, charger) == ["supply-mixed-up"]


def test_a_usb_c_socket_needs_a_resistor_on_each_of_two_pins():
    pull = [a_resistor("R1", "A", "GND", "5.1k"), a_resistor("R2", "B", "GND", "5.1k")]
    charger = a_part("U2", "1 IN VBUS", "2 GND GND")
    assert codes(_usb("A", "B"), charger, *pull) == []
    [(level, code, message)] = problems(_usb("-", "-"), charger)
    assert (level, code) == ("warning", "usb-c-resistors")
    assert "CC1 and CC2 lead nowhere" in message
    assert "CC2 leads nowhere" in problems(_usb("A", "B"), charger, pull[0])[0][2]
    assert "are on one net" in problems(_usb("A", "A"), charger, pull[0])[0][2]
    assert problems(_usb("-", "-"), charger, lost=["J1.B5"]) == []
    assert codes(_usb("-", "-", name="USB_C_Plug"), charger) == []
    assert codes(_usb("-", "-", reference="U1"), charger) == []
    assert codes(_usb("-", "-", vbus="-"), charger) == codes(_usb("-", "-")) == []


def test_only_a_usb_c_socket_that_asks_for_power_needs_a_resistor_for_each_pin():
    """The cable between two halves of a keyboard has both pins on a net without a resistor."""
    pins = "1 IN VBUS", "2 GND GND", "3 LINK A"
    other = a_part("J2", "1 VBUS VBUS", "2 LINK A")
    assert codes(_usb("A", "A"), a_part("U2", *pins), other) == []
    pull_up = a_resistor("R1", "A", "VBUS", "56k")
    assert codes(_usb("A", "A"), a_part("U2", *pins), pull_up) == []
    pull_down = a_resistor("R2", "A", "GND", "5.1k")
    found = codes(_usb("A", "A"), a_part("U2", *pins), pull_up, pull_down)
    assert found == ["usb-c-resistors"]
    [(_level, _code, message)] = problems(_usb("A", "A"), a_part("U2", "1 IN VBUS", "2 GND GND"))
    assert "CC1 and CC2 lead nowhere" in message


@pytest.mark.parametrize(
    ("first", "second", "said"),
    [
        ("10k", "10k", "CC1 and CC2 lead to ground over 10k"),
        ("1K5", "5.1k", "CC1 leads to ground over 1K5"),
        ("5.1k", "56k 1%", "CC2 leads to ground over 56k 1%"),
        ("1.5k", "10k", "CC1 and CC2 lead to ground over 1.5k and 10k"),
        ("5.6k", "4.7k", None),
        ("5100", "512", None),
    ],
)
def test_other_resistors_on_a_usb_c_socket_tell_a_charger_something_else(first, second, said):
    charger = a_part("U2", "1 IN VBUS", "2 GND GND")
    pull = [a_resistor("R1", "A", "GND", first), a_resistor("R2", "B", "GND", second)]
    found = problems(_usb("A", "B"), charger, *pull)
    assert [message.partition(",")[0] for _level, _code, message in found] == (
        [f"J1: {said}"] if said else []
    )
    assert (
        codes(_usb("A", "B"), charger, *pull, a_part("U3", "1 C1 A", "2 C2 B", "3 GND GND")) == []
    )


def test_a_usb_c_socket_can_have_other_resistors_for_another_reason():
    charger = a_part("U2", "1 IN VBUS", "2 GND GND")
    source = [a_resistor("R1", "A", "+5V", "56k"), a_resistor("R2", "B", "+5V", "56k")]
    assert codes(_usb("A", "B"), charger, *source) == []
    pairs = [a_resistor(f"R{number}", "AABB"[number], "GND", "10k") for number in range(4)]
    assert codes(_usb("A", "B"), charger, *pairs) == []


def test_a_part_with_both_ends_on_one_net():
    [(level, code, message)] = problems(a_resistor("R9", "+3V3", "+3V3"))
    assert (level, code) == ("warning", "bridged-part")
    assert message == "R9 (10k): both ends are on +3V3, which has no effect"
    for value in ("DNP", "R0603_DNP", "0R (DNF)"):
        assert codes(a_resistor("R9", "+3V3", "+3V3", value)) == []
    assert codes(a_resistor("R9", "+3V3", "+3V3", "ADNPX")) == ["bridged-part"]
    for value, is_wrong in {"0": 0, "0R": 0, "0 ohm": 0, "0.0": 0, "0R0 0402": 0, "0.1": 1}.items():
        assert codes(a_resistor("R9", "D+", "D+", value)) == ["bridged-part"] * is_wrong
    assert codes(a_resistor("H1", "GND", "GND")) == []
    assert codes(a_resistor("R9", "-", "-")) == []
    assert codes(a_part("R9", "1 ~ A", "2 ~ A", fitted=False)) == []


REGULATOR = a_part("U2", "1 VI VBUS power_in", "2 VO +3.3V power_out", "3 GND GND power_in")


SENSOR = a_part("U5", "1 VDD +3V3 power_in", "2 GND GND", "3 SDA SDA")


def test_one_voltage_on_two_nets():
    [(level, code, message)] = problems(REGULATOR, SENSOR)
    assert (level, code) == ("error", "split-supply")
    assert message == "+3V3 isn't connected to +3.3V, and nothing feeds it: U5"
    assert codes(SENSOR) == []


@pytest.mark.parametrize(
    "source",
    [
        a_part("J4", "1 Pin_1 +3V3", "2 Pin_2 GND"),
        a_part("PWR_SEL1", "1 A +3V3", "2 C X", "3 B Y", symbol="Jumper:Jumper_3"),
        a_resistor("R3", "+3.3V", "+3V3", "0R"),
        a_part("D7", "1 K +3V3", "2 A VBUS", symbol="Device:D_Schottky"),
        a_part("U9", "1 VOUT +3V3", "2 GND GND", "3 VIN VBUS"),
    ],
)
def test_a_second_net_with_a_source_of_its_own_is_fine(source):
    assert codes(REGULATOR, SENSOR, source) == []


@pytest.mark.parametrize(("value", "is_fed"), [("10R", True), ("100", True), ("10k", False)])
def test_a_filter_behind_a_diode_feeds_a_net(value, is_fed):
    diode = a_part("D7", "1 K IN", "2 A +3.3V", symbol="Device:D_Schottky")
    found = codes(REGULATOR, SENSOR, diode, a_resistor("R3", "IN", "+3V3", value))
    assert found == ([] if is_fed else ["split-supply"])


@pytest.mark.parametrize(
    "consumer",
    [
        a_resistor("R3", "SDA", "+3V3", "4.7k"),
        a_resistor("R3", "LED", "+3V3", "47R"),
        a_part("D7", "1 K +3V3", "2 A COIL", symbol="Device:D"),
        a_part("C7", "1 ~ +3V3", "2 ~ GND", symbol="Device:C"),
    ],
)
def test_a_pull_up_or_a_diode_for_a_coil_feeds_nothing(consumer):
    assert codes(REGULATOR, SENSOR, consumer) == ["split-supply"]


def _capacitor(reference, one, other):
    return a_part(reference, f"1 ~ {one}", f"2 ~ {other}", value="100n", symbol="Device:C")


def test_capacitors_that_meet_where_nothing_else_is_have_lost_their_ground():
    star = [_capacitor(f"C{number}", f"+{number}V", "X") for number in (5, 12, 3)]
    [(level, code, message)] = problems(*star)
    assert (level, code) == ("warning", "lost-ground")
    assert message.startswith("C3, C5 and C12 meet on a net that leads nowhere else")
    assert codes(*star[:2]) == []
    assert codes(*star, _capacitor("C1", "X", "GND")) == []
    assert codes(*star, _capacitor("C1", "X", "CHASSIS")) == []
    assert codes(*star, a_resistor("R1", "X", "A")) == []


def test_a_shared_reference_says_nothing():
    """KiCad joins two parts with one reference, so nobody knows which pin is on which net."""
    part = a_part("R9", "1 ~ A", "2 ~ A")
    nets = {"A": [("R9", pin) for pin in part.pins]}
    assert [*check_connections(Netlist({"R9": part}, nets, {}, None, {"R9": 2}, ()))] == []


def test_audit_says_why_it_couldnt_check_the_connections(workspace, monkeypatch):
    workspace.sheet()
    report = audit_project(workspace.root)
    assert "kicad-cli" in report.unconnected and report.findings == []
    part = a_resistor("R1", "GND", "GND")
    nets = {"GND": [("R1", pin) for pin in part.pins]}
    asked = {}

    def read(root, tree, sheets, *, rules=True):
        asked["rules"] = rules
        return Netlist({"R1": part}, nets, {}, None, {}, ())

    monkeypatch.setattr("kicad_terrarium.core.audit.read_netlist", read)
    report = audit_project(workspace.root)
    assert report.unconnected == "" and asked == {"rules": False}
    assert [finding.code for finding in report.findings] == ["bridged-part"]
    monkeypatch.setattr(netlist, "kicad_program", lambda: None)
    extra = '(sheet (property "Sheetname" "S") (property "Sheetfile" "gone.kicad_sch"))'
    workspace.sheet(extra=extra)
    assert audit_project(workspace.root).unconnected == "a sheet is missing or can't be read"

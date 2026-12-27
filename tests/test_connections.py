"""Connections that are wrong on nearly every board, and what looks like one but isn't."""

import pytest

from kicad_terrarium.core import netlist
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.connections import check_connections
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin


def _part(reference, *pins, value="", symbol="Lib:Part", footprint="", fitted=True):
    """A part with its pins, each written as "number name net" or "number name net type"."""
    read = []
    for pin in pins:
        number, name, net, *kind = pin.split(" ")
        read.append(Pin(number, name, *(kind or ["passive"]), net.replace("-", "", net == "-")))
    return NetPart(reference, value, footprint, symbol, "/", fitted, True, tuple(read))


def _resistor(reference, one, other, value="10k"):
    return _part(reference, f"1 ~ {one}", f"2 ~ {other}", value=value, symbol="Device:R")


def _found(*parts, lost=(), cathodes=None, stand_ins=()):
    nets: dict[str, list] = {}
    for part in parts:
        for pin in part.pins:
            if pin.net:
                nets.setdefault(pin.net, []).append((part.reference, pin))
    circuit = Netlist({part.reference: part for part in parts}, nets, {}, None, {}, tuple(lost))
    return [*check_connections(circuit, cathodes or {}, stand_ins=stand_ins)]


def _codes(*parts):
    return [code for _level, code, _message in _found(*parts)]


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
    chip = _part("U1", f"1 {name} {net}", "2 OUT A", "3 IN B")
    assert _codes(chip) == ["supply-mixed-up"] * is_wrong


def test_a_chip_with_vss_and_a_ground_can_have_its_supply_on_vss():
    bridge = _part("U3", "4 Vs VCC", "8 GND GND", "9 Vss +5V")
    assert _codes(bridge) == []
    assert _codes(_part("U3", "4 Vs VCC", "8 GND +5V", "9 Vss +5V")) == ["supply-mixed-up"]


def test_the_pins_with_one_mistake_are_named_together():
    pins = [f"{number} GND +3V3" for number in ("A1", "A12", "B1")]
    [(level, _code, message)] = _found(_part("U1", *pins, value="BGA"))
    assert level == "error"
    assert message == "U1 (BGA): pins A1, A12 and B1 (GND) are on +3V3"


HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"


@pytest.mark.parametrize(
    ("part", "stand_ins", "asks"),
    [
        (_part("U1", "1 VCC GND", "2 OUT A", "3 IN B"), (), "Does the part need power?"),
        (_part("J1", "1 GND +5V", "2 SCL A", "3 SDA B"), (), "used for something else?"),
        (
            _part("H1", "1 GND +5V", "2 A A", "3 B B", symbol="Connector:Conn"),
            (),
            "something else?",
        ),
        (_part("J1", "1 GND +5V", "2 VCC GND", "3 SDA B"), (), ""),
        (_part("U1", "1 GND +5V", "2 VCC GND", "3 O A", footprint=HEADER), (), ""),
        (
            _part("U1", "1 GND +5V", "2 VCC GND", "3 O A", footprint=HEADER),
            {"U1"},
            "but it stands on PinHeader_1x03_P2.54mm_Vertical. Is it a module with its pins in "
            "another order?",
        ),
    ],
)
def test_a_supply_on_the_wrong_pin_can_have_another_reason(part, stand_ins, asks):
    [(level, code, message)] = _found(part, stand_ins=stand_ins)
    assert (level, code) == ("question" if asks else "error", "supply-mixed-up")
    assert message.endswith(asks)


def test_the_lower_end_of_a_supply_belongs_on_ground():
    """An op-amp with one supply has its V- there, and V+ is where the supply is."""
    assert _codes(_part("U1", "1 OUT A", "4 V- GND", "5 IN B", "8 V+ +5V")) == []
    assert _codes(_part("U1", "1 OUT A", "4 V- +5V", "5 IN B", "8 V+ GND")) == ["supply-mixed-up"]


@pytest.mark.parametrize("ground", ["3 EP GND", "3 GND_1 GND", "3 0V GND", "3 GND A"])
def test_a_supply_pin_on_ground_is_wrong_whatever_the_ground_pin_is_called(ground):
    chip = _part("U1", "1 VDD +3V3", "2 VDDA GND", ground)
    assert [message for _level, _code, message in _found(chip)] == ["U1: pin 2 (VDDA) is on GND"]


@pytest.mark.parametrize("signal", ["3 IN+ A", "3 IN+ GND"])
@pytest.mark.parametrize(
    ("other", "level"), [("5 VCC +3V3", "question"), ("5 VCC A", "error"), ("5 0V +3V3", "error")]
)
def test_a_supply_pin_can_be_the_ground_pin_with_a_wrong_name(other, level, signal):
    """One maker's op-amps have VDD at the lower end and VCC at the upper one."""
    chip = _part("U1", "2 VDD GND", signal, "4 OUT B", other)
    [(found, _code, message)] = _found(chip, _part("U2", "1 GND GND", "2 VCC +3V3"))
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
    assert _codes(_part("U1", *pins)) == ["supply-mixed-up"] * is_wrong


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
    [(found, code, message)] = _found(_part("U1", *pins), _part("U2", "1 VCC +5V", "2 GND GND"))
    assert (found, code) == (level, "supply-mixed-up")
    assert message.endswith("Does it work below ground?") == (level == "question")


def test_ground_and_a_supply_that_are_one_net_are_one_mistake():
    """Every part that needs ground would have a message of its own otherwise."""
    chips = [
        _part(f"U{number}", "1 GND +3V3", "2 VCC +5V", "3 IN A", symbol=f"Lib:Chip{number}")
        for number in range(1, 5)
    ]
    chips[3] = _part("U4", "1 GND +3V3", "2 VCC GND", "3 IN A", symbol="Lib:Chip4")
    joined, own = _found(*chips)[::-1]
    assert joined[2].startswith("U1, U2, U3 and 1 more have their pins for ground on +3V3, so")
    assert own[2] == "U4: pin 2 (VCC) is on GND"
    assert len(_found(*chips[:2])) == 1


def test_chips_with_their_ground_on_a_supply_join_nothing_if_there_is_another_ground():
    """Then these are two nets, and each chip is wrong for itself."""
    names = [f"U{number}" for number in range(1, 10)]
    swapped = [_part(name, "1 VCC GND", "2 GND +3V3", "3 IN A", symbol=name) for name in names]
    right = _part("X1", "1 GND GND", "2 VCC +3V3", "3 IN A")
    [(_level, _code, message)] = _found(*swapped, right)
    assert message == "U1-U9: pin 1 (VCC) is on GND and pin 2 (GND) is on +3V3"
    assert "are one net" in _found(*swapped)[-1][2]


def test_parts_with_the_same_mistake_share_a_message():
    lamps = [
        _part(f"D{number}", "1 K +5V", "2 A GND", value="red", symbol="Device:LED")
        for number in (10, 2, 1)
    ]
    [(_level, _code, message)] = _found(*lamps)
    assert message.startswith("D1, D2 and D10 (red): the anode leads to ground")
    more = [_part(f"D{number}", "1 K +5V", "2 A GND", symbol="Device:LED") for number in (3, 4)]
    assert _found(*lamps, *more)[0][2].startswith("D1-D4 and D10: the anode")
    lamps[0] = _part("D10", "1 K +5V", "2 A GND", value="blue", symbol="Device:LED")
    assert _found(*lamps)[0][2].startswith("D1, D2 and D10: the anode")


@pytest.mark.parametrize(
    ("first", "second", "is_wrong"),
    [
        ("SDA I2C1_SCL", "SCL I2C1_SDA", True),
        ("D+ USB_D-", "D- USB_D+", True),
        ("D+ USBD-", "D- USBD+", True),
        ("DI(IO0) FLASH_MISO", "DO(IO1) FLASH_MOSI", True),
        ("SDI/SDA MISO", "SDO/SA0 MOSI", True),
        ("MOSI /Radio/MISO", "MISO /Radio/MOSI", True),
        ("SDI MOSI", "SDO MISO", False),
        ("SDI MISO1", "SDO MISO2", False),
        ("SDI MOSI_MISO", "SDO MISO_MOSI", False),
        ("PA6/MISO MOSI", "PA7/MOSI MISO", False),
        ("CANH CANL", "CANL CANH", True),
        ("SWDIO SWCLK", "SWCLK SWDIO", True),
        ("D- USB_DP", "D+ USB_DM", True),
        ("UDP USBD-", "UDN USBD+", True),
        ("Dp1 USB_DN", "Dn1 USB_DP", True),
        ("D- USB_DN", "D+ USB_DP", False),
        ("SDA SDA", "SCL SCL", False),
        ("SDA SCL", "SCL CLOCK", False),
        ("SDA/MOSI SCL", "SCL/SCK SDA", False),
        ("SDA SDA_SCL", "SCL SCL_SDA", False),
    ],
)
def test_two_lines_that_are_swapped(first, second, is_wrong):
    chip = _part("U1", f"1 {first}", f"2 {second}", "3 VCC +5V", "4 ~{CS} SELECT input")
    nets = first.split(" ")[1], second.split(" ")[1]
    host = _part("U2", f"1 PA0 {nets[0]}", f"2 PA1 {nets[1]}", "3 PA2 X")
    assert _codes(chip, host) == ["swapped-lines"] * is_wrong
    assert _codes(chip) == []


@pytest.mark.parametrize(
    ("lines", "far", "level"),
    [
        ("SDA SCL", "SDA SCL", "error"),
        ("SDA SCL", "PB7 PB6", "question"),
        ("SDA SCL", "GPIO4/SDA GPIO5/SCL", "question"),
        ("D+ D-", "USB_DP USB_DM", "error"),
        ("D+ D-", "UD+ UD-", "error"),
        ("MOSI MISO", "MOSI MISO", "error"),
        ("MOSI MISO", "PA7 PA6", "question"),
        ("MOSI MISO", "SDI SDO", "question"),
    ],
)
def test_a_label_can_be_what_is_wrong(lines, far, level):
    """A processor can have a function on any pin, so only a fixed name at the other end is sure."""
    (one, two), (first, second) = lines.split(" "), far.split(" ")
    chip = _part("U1", f"1 {one} {two}", f"2 {two} {one}", "3 ~{CS} SELECT input")
    host = _part("U2", f"1 {first} {one}", f"2 {second} {two}", "3 PA2 X")
    [(found, code, message)] = _found(chip, host)
    assert (found, code) == (level, "swapped-lines")
    assert message.endswith("Are the pins swapped, or only the labels?") is (level == "question")
    behind = [_resistor("R1", one, "X1"), _resistor("R2", two, "X2")]
    far_away = _part("U2", f"1 {first} X1", f"2 {second} X2", "3 PA2 X")
    assert _found(chip, *behind, far_away)[0][0] == level


@pytest.mark.parametrize(
    ("pins", "is_wrong"),
    [
        (("D+", "D-", "USB_DM", "USB_DP"), True),
        (("D+", "D-", "USB_DP", "USB_DM"), False),
        (("DP", "DM", "D-", "D+"), True),
        (("SDA", "SCL", "SCL", "SDA"), True),
        (("SWDIO", "SWCLK", "SWCLK", "SWDIO"), True),
        (("CANH", "CANL", "CANL", "CANH"), True),
        (("SDA", "SCL", "SCL/PB6", "SDA/PB7"), False),
        (("SDA", "SCL", "SCL", "OUT"), False),
    ],
)
def test_lines_that_lead_to_each_others_pins(pins, is_wrong):
    """The nets have no names, or a resistor is in between."""
    a, b, c, d = pins
    one = _part("J1", f"1 {a} A", f"2 {b} B", "3 X C")
    other = _part("U1", "1 VCC D", f"3 {c} A", f"4 {d} B")
    assert _codes(one, other) == ["swapped-lines"] * is_wrong
    behind = _part("U1", "1 VCC D", f"3 {c} E", f"4 {d} F")
    series = _resistor("R1", "A", "E", "22"), _resistor("R2", "B", "F", "22")
    found = _found(one, behind, *series)
    assert [(level, code) for level, code, _message in found] == [
        ("error", "swapped-lines")
    ] * is_wrong
    if is_wrong:
        assert (
            f"pin 1 ({a}) leads to pin 3 ({c}) and pin 2 ({b}) leads to pin 4 ({d})" in found[0][2]
        )


def test_two_labels_that_are_exchanged_change_nothing():
    """D+ leads to D+, whatever the net is called. That needs the names of the pins at both ends."""
    plug = _part("J1", "1 DP1 USB_DN", "2 DN1 USB_DP", "3 X C")
    chip = _part("U1", "1 D+ A", "2 D- B", "3 X C")
    series = _resistor("R1", "USB_DN", "A", "22"), _resistor("R2", "USB_DP", "B", "22")
    assert _codes(plug, chip, *series) == []
    unnamed = _part("U1", "1 PA12 A", "2 PA11 B", "3 X C")
    assert [found[0] for found in _found(plug, unnamed, *series)] == ["question"]
    third = _part("U2", "1 D- USB_DN", "2 D+ USB_DP", "3 X C")
    assert {found[0] for found in _found(plug, chip, third, *series)} == {"error"}


def test_lines_that_only_look_crossed():
    plug = _part("J1", "1 D+ A", "2 D- B", "3 X C")
    switch = _part("U1", "1 D+ E", "2 D- F", "3 1D- A", "4 1D+ B")
    assert _codes(plug, switch) == []
    named = _part("U1", "1 D+ USB_D-", "2 D- USB_D+", "3 X C")
    far = _part("U2", "1 D+ USB_D+", "2 D- USB_D-", "3 X C")
    assert _codes(named, far) == ["swapped-lines"]
    ends = (
        _part("U1", "6 CANL L", "7 CANH H", "3 X C"),
        _part("U2", "6 CANL L", "7 CANH H", "3 X D"),
    )
    assert _codes(*ends, _resistor("R1", "L", "H", "120")) == []
    one_net = _part("U1", "1 D- A", "2 D+ A", "3 X C")
    assert _codes(_part("J1", "1 D+ A", "2 D- A", "3 X C"), one_net) == []


def test_a_symbol_with_one_number_for_two_pins():
    """KiCad gives the pad only one of the two nets."""
    memory = _part("U1", "13 IO3 D3", "15 IO5 D5", "15 IO7 D7", footprint="Package_DIP:DIP-24")
    second = _part("U2", "13 IO3 D3", "15 IO5 D4", "15 IO7 D6", footprint="Package_DIP:DIP-24")
    [(level, code, message)] = _found(memory, second)
    assert (level, code) == ("error", "doubled-pin")
    what = "the symbol has pin 15 twice, as IO5 and IO7, on different nets"
    assert message == f"U1 and U2: {what}. A pad has only one net"
    same = _part("U1", "1 GND GND", "1 GNDA GND", "2 A A", footprint="Lib:F")
    assert _codes(same) == []
    assert _codes(_part("U1", "1 A A", "1 B B", "2 C C")) == []


@pytest.mark.parametrize(
    ("select", "names", "is_wrong"),
    [
        ("CS OUT input", "SDI SDO", True),
        ("CS OUT output", "SDI SDO", False),
        ("INT OUT output", "SDI SDO", False),
        ("CS OUT output", "MOSI MISO", True),
        ("/CS OUT input", "SDI SDO", True),
        ("CS# OUT passive", "DI DO", "question"),
        ("CS_N OUT unspecified", "DI DO", "question"),
        ("CS OUT passive", "MOSI MISO", True),
        ("AD0/~{CS} OUT input", "SDI SDO", True),
        ("RA3/AN3/~{SS} OUT input", "SDI SDO", False),
        ("SS/PB2 OUT input", "SDI SDO", False),
        ("P0.12/CS OUT passive", "SDI SDO", False),
        ("SPI_CS OUT input", "SDI SDO", True),
        ("~{SYNC} OUT input", "SDI SDO", True),
        ("CS OUT bidirectional", "SDI SDO", False),
        ("RESET OUT input", "SDI SDO", False),
    ],
)
def test_the_chip_that_selects_others_reads_from_miso(select, names, is_wrong):
    """SDI only means "my input". Which line that is depends on who selects whom.

    A processor lists the select pin among the names of a port, and can do either.
    """
    into, out = names.split(" ")
    chip = _part("U1", f"1 {into} SPI_MISO", f"2 {out} SPI_MOSI", f"3 {select}")
    other = _part("U2", "1 MISO SPI_MISO", "2 MOSI SPI_MOSI", "3 IO OUT")
    level = is_wrong if isinstance(is_wrong, str) else "error"
    assert [found[:2] for found in _found(chip, other)] == [(level, "swapped-lines")] * bool(
        is_wrong
    )


def test_a_bridge_from_usb_selects_other_chips_itself():
    pins = "1 DIN SPI_MISO", "2 DOUT SPI_MOSI", "3 CS0 OUT unspecified"
    flash = _part("U2", "1 DO SPI_MISO", "2 DI SPI_MOSI", "3 /CS OUT input")
    assert _codes(_part("U1", *pins), flash) == ["swapped-lines"]
    assert _codes(_part("U1", *pins, "4 UD+ A", "5 UD- B"), flash) == []
    pins = *pins[:2], "3 CS0 OUT input", "4 UD+ A", "5 UD- B"
    assert _codes(_part("U1", *pins), flash) == ["swapped-lines"]


QWIIC = "Conn_01x04 Qwiic", "Connector_JST:JST_SH_SM04B-SRSS-TB_1x04-1MP_P1.00mm_Horizontal"


@pytest.mark.parametrize(
    ("nets", "value", "footprint", "levels"),
    [
        ("GND +3V3 SDA SCL", *QWIIC, []),
        ("GND +3V3 A B", *QWIIC, []),
        ("+3V3 GND SDA SCL", *QWIIC, ["error"]),
        ("GND +3V3 SCL SDA", *QWIIC, ["error"]),
        ("A B +3V3 GND", *QWIIC, ["error"]),
        ("A B C D", *QWIIC, []),
        ("- +3V3 SDA SCL", *QWIIC, []),
        ("SCL SDA +3V3 GND", "Sensor", QWIIC[1], ["question"]),
        ("GND +3V3 SDA SCL", "Sensor", QWIIC[1], []),
        ("TX RX +3V3 GND", "Serial", QWIIC[1], []),
        ("SCL SDA +3V3 GND", "Sensor", "Connector_JST:JST_PH_B4B-PH-K_1x04", []),
        ("SCL SDA +3V3 GND", "Sensor", "Qwiic:JST_PH_B4B-PH-K_1x04", []),
        ("SCL SDA +3V3 GND", "BME280 STEMMA QT", "Modules:Adafruit_BME280", []),
        ("SCL SDA +3V3 GND", "STEMMA QT", "Mine:JST_SH_4", ["error"]),
        ("SCL SDA +3V3 GND", "Qwiic", "Mine:SM04B-SRSS-TB", ["error"]),
        ("SCL SDA +3V3 GND", "Qwiic", "Mine:1X04_1MM_RA", ["error"]),
        ("SCL SDA +3V3 GND", "Qwiic connector", "", ["question"]),
        ("SCL SDA +3V3 GND", "I2C", "Mine:STEMMA_QT", ["question"]),
        ("SCL SDA +3V3 GND", "Qwiic OLED", "Modules:SparkFun_Qwiic_OLED", []),
    ],
)
def test_the_order_of_a_plug_for_qwiic_cables(nets, value, footprint, levels):
    pins = [f"{number} Pin_{number} {net}" for number, net in enumerate(nets.split(" "), 1)]
    found = _found(_part("J1", *pins, "MP MP GND", value=value, footprint=footprint))
    assert [(level, code) for level, code, _message in found] == [
        (level, "plug-order") for level in levels
    ]


def _usb(first, second, *, name="USB_C_Receptacle", vbus="VBUS", reference="J1"):
    pins = f"A4 VBUS {vbus}", f"A5 CC1 {first}", f"B5 CC2 {second}"
    return _part(reference, *pins, symbol=f"Connector:{name}")


def test_a_usb_c_socket_with_its_ground_on_a_supply_is_no_usb_port():
    """A tester for cables lights an LED for each wire like this."""
    charger = _part("U2", "1 IN VBUS", "2 GND GND")
    pins = "A1 GND +3V3", "A4 VBUS VBUS", "A5 CC1 A", "B5 CC2 A"
    socket = _part("J1", *pins, symbol="Connector:USB_C_Receptacle")
    assert _codes(socket, charger) == ["supply-mixed-up"]


def test_a_usb_c_socket_needs_a_resistor_on_each_of_two_pins():
    pull = [_resistor("R1", "A", "GND", "5.1k"), _resistor("R2", "B", "GND", "5.1k")]
    charger = _part("U2", "1 IN VBUS", "2 GND GND")
    assert _codes(_usb("A", "B"), charger, *pull) == []
    [(level, code, message)] = _found(_usb("-", "-"), charger)
    assert (level, code) == ("warning", "usb-c-resistors")
    assert "CC1 and CC2 lead nowhere" in message
    assert "CC2 leads nowhere" in _found(_usb("A", "B"), charger, pull[0])[0][2]
    assert "are on one net" in _found(_usb("A", "A"), charger, pull[0])[0][2]
    assert _found(_usb("-", "-"), charger, lost=["J1.B5"]) == []
    assert _codes(_usb("-", "-", name="USB_C_Plug"), charger) == []
    assert _codes(_usb("-", "-", reference="U1"), charger) == []
    assert _codes(_usb("-", "-", vbus="-"), charger) == _codes(_usb("-", "-")) == []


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
    charger = _part("U2", "1 IN VBUS", "2 GND GND")
    pull = [_resistor("R1", "A", "GND", first), _resistor("R2", "B", "GND", second)]
    found = _found(_usb("A", "B"), charger, *pull)
    assert [message.partition(",")[0] for _level, _code, message in found] == (
        [f"J1: {said}"] if said else []
    )
    assert (
        _codes(_usb("A", "B"), charger, *pull, _part("U3", "1 C1 A", "2 C2 B", "3 GND GND")) == []
    )


def test_a_usb_c_socket_can_have_other_resistors_for_another_reason():
    charger = _part("U2", "1 IN VBUS", "2 GND GND")
    source = [_resistor("R1", "A", "+5V", "56k"), _resistor("R2", "B", "+5V", "56k")]
    assert _codes(_usb("A", "B"), charger, *source) == []
    pairs = [_resistor(f"R{number}", "AABB"[number], "GND", "10k") for number in range(4)]
    assert _codes(_usb("A", "B"), charger, *pairs) == []


def test_a_part_with_both_ends_on_one_net():
    [(level, code, message)] = _found(_resistor("R9", "+3V3", "+3V3"))
    assert (level, code) == ("warning", "bridged-part")
    assert message == "R9 (10k): both ends are on +3V3, which has no effect"
    for value in ("DNP", "R0603_DNP", "0R (DNF)"):
        assert _codes(_resistor("R9", "+3V3", "+3V3", value)) == []
    assert _codes(_resistor("R9", "+3V3", "+3V3", "ADNPX")) == ["bridged-part"]
    for value, is_wrong in {"0": 0, "0R": 0, "0 ohm": 0, "0.0": 0, "0R0 0402": 0, "0.1": 1}.items():
        assert _codes(_resistor("R9", "D+", "D+", value)) == ["bridged-part"] * is_wrong
    assert _codes(_resistor("H1", "GND", "GND")) == []
    assert _codes(_resistor("R9", "-", "-")) == []
    assert _codes(_part("R9", "1 ~ A", "2 ~ A", fitted=False)) == []


def _diode(anode, cathode, value="", symbol="Device:D"):
    return _part("D1", f"1 K {cathode}", f"2 A {anode}", value=value, symbol=symbol)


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
    assert _codes(diode) == ["reversed-part"] * is_wrong


@pytest.mark.parametrize("net", ["VIN", "+IN", "AVIN", "CH1/+SIG"])
def test_two_diodes_back_to_back_only_limit_a_signal(net):
    """An input can have the name of a supply."""
    first = _diode(net, "GND", "1N4148")
    back = _part("D2", f"1 K {net}", "2 A GND", value="1N4148", symbol="Device:D")
    same = _part("D2", "1 K GND", f"2 A {net}", value="1N4148", symbol="Device:D")
    other = _part("D2", f"1 K {net}", "2 A GND", value="SMBJ5.0A", symbol="Device:D")
    assert _codes(first, back) == []
    assert _codes(first, same) == ["reversed-part"]
    assert _codes(first, other) == ["reversed-part"]


@pytest.mark.parametrize("net", ["+5V", "3V3", "VBUS", "+BATT"])
def test_a_second_diode_doesnt_hide_one_that_shorts_the_supply(net):
    reverse = _diode(net, "GND", "SS34")
    clamp = _part("D2", f"1 K {net}", "2 A GND", value="SS34", symbol="Device:D")
    assert _codes(reverse, clamp) == ["reversed-part"]


def test_the_drawing_of_a_diode_counts_more_than_its_names():
    """Names that a symbol hides can be wrong, and pins without a name are no obstacle."""
    named, bare = _diode("+5V", "GND"), _part("D1", "1 ~ GND", "2 ~ +5V")
    assert _found(named, cathodes={"D1": "2"}) == _found(named, cathodes={"D1": None}) == []
    assert _codes(bare) == []
    [(level, code, _message)] = _found(bare, cathodes={"D1": "1"})
    assert (level, code) == ("error", "reversed-part")


def test_a_part_with_one_pin_called_c_is_no_diode():
    """A filter or a test plug can have a drawing with a triangle as well."""
    other = _part("U1", "1 C GND", "2 IN +5V")
    assert _codes(_part("U1", "1 X GND", "2 IN +5V")) == []
    assert _found(_part("U1", "1 X GND", "2 IN +5V"), cathodes={"U1": "1"}) == []
    assert _codes(other) == []


def test_the_resistor_of_an_led_doesnt_hide_its_direction():
    resistor = _resistor("R1", "+3V3", "K1", "1k")
    assert _codes(_diode("GND", "K1", "red", "Device:LED"), resistor) == ["reversed-part"]
    assert _codes(_diode("K1", "GND", "red", "Device:LED"), resistor) == []


def test_an_electrolytic_the_wrong_way_round():
    def capacitor(plus, minus, symbol="Device:C_Polarized"):
        return _part("C1", f"1 ~ {plus}", f"2 ~ {minus}", symbol=symbol)

    assert _codes(capacitor("GND", "+9V")) == ["reversed-part"]
    assert _codes(capacitor("+9V", "GND")) == []
    assert _codes(capacitor("GND", "+9V", "Device:C")) == []


REGULATOR = _part("U2", "1 VI VBUS power_in", "2 VO +3.3V power_out", "3 GND GND power_in")
SENSOR = _part("U5", "1 VDD +3V3 power_in", "2 GND GND", "3 SDA SDA")


def test_one_voltage_on_two_nets():
    [(level, code, message)] = _found(REGULATOR, SENSOR)
    assert (level, code) == ("error", "split-supply")
    assert message == "+3V3 isn't connected to +3.3V, and nothing feeds it: U5"
    assert _codes(SENSOR) == []


@pytest.mark.parametrize(
    "source",
    [
        _part("J4", "1 Pin_1 +3V3", "2 Pin_2 GND"),
        _part("PWR_SEL1", "1 A +3V3", "2 C X", "3 B Y", symbol="Jumper:Jumper_3"),
        _resistor("R3", "+3.3V", "+3V3", "0R"),
        _part("D7", "1 K +3V3", "2 A VBUS", symbol="Device:D_Schottky"),
        _part("U9", "1 VOUT +3V3", "2 GND GND", "3 VIN VBUS"),
    ],
)
def test_a_second_net_with_a_source_of_its_own_is_fine(source):
    assert _codes(REGULATOR, SENSOR, source) == []


@pytest.mark.parametrize(("value", "is_fed"), [("10R", True), ("100", True), ("10k", False)])
def test_a_filter_behind_a_diode_feeds_a_net(value, is_fed):
    diode = _part("D7", "1 K IN", "2 A +3.3V", symbol="Device:D_Schottky")
    found = _codes(REGULATOR, SENSOR, diode, _resistor("R3", "IN", "+3V3", value))
    assert found == ([] if is_fed else ["split-supply"])


@pytest.mark.parametrize(
    "consumer",
    [
        _resistor("R3", "SDA", "+3V3", "4.7k"),
        _resistor("R3", "LED", "+3V3", "47R"),
        _part("D7", "1 K +3V3", "2 A COIL", symbol="Device:D"),
        _part("C7", "1 ~ +3V3", "2 ~ GND", symbol="Device:C"),
    ],
)
def test_a_pull_up_or_a_diode_for_a_coil_feeds_nothing(consumer):
    assert _codes(REGULATOR, SENSOR, consumer) == ["split-supply"]


def _capacitor(reference, one, other):
    return _part(reference, f"1 ~ {one}", f"2 ~ {other}", value="100n", symbol="Device:C")


def test_capacitors_that_meet_where_nothing_else_is_have_lost_their_ground():
    star = [_capacitor(f"C{number}", f"+{number}V", "X") for number in (5, 12, 3)]
    [(level, code, message)] = _found(*star)
    assert (level, code) == ("warning", "lost-ground")
    assert message.startswith("C3, C5 and C12 meet on a net that leads nowhere else")
    assert _codes(*star[:2]) == []
    assert _codes(*star, _capacitor("C1", "X", "GND")) == []
    assert _codes(*star, _capacitor("C1", "X", "CHASSIS")) == []
    assert _codes(*star, _resistor("R1", "X", "A")) == []


def test_a_shared_reference_says_nothing():
    """KiCad joins two parts with one reference, so nobody knows which pin is on which net."""
    part = _part("R9", "1 ~ A", "2 ~ A")
    nets = {"A": [("R9", pin) for pin in part.pins]}
    assert [*check_connections(Netlist({"R9": part}, nets, {}, None, {"R9": 2}, ()))] == []


def test_audit_says_why_it_couldnt_check_the_connections(workspace, monkeypatch):
    workspace.sheet()
    report = audit_project(workspace.root)
    assert "kicad-cli" in report.unconnected and report.findings == []
    part = _resistor("R1", "GND", "GND")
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

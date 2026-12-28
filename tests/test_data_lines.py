"""Two data lines that are swapped, and what looks like it but isn't."""

import pytest
from circuits import a_part, a_resistor, codes, problems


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
    chip = a_part("U1", f"1 {first}", f"2 {second}", "3 VCC +5V", "4 ~{CS} SELECT input")
    nets = first.split(" ")[1], second.split(" ")[1]
    host = a_part("U2", f"1 PA0 {nets[0]}", f"2 PA1 {nets[1]}", "3 PA2 X")
    assert codes(chip, host) == ["swapped-lines"] * is_wrong
    assert codes(chip) == []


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
    chip = a_part("U1", f"1 {one} {two}", f"2 {two} {one}", "3 ~{CS} SELECT input")
    host = a_part("U2", f"1 {first} {one}", f"2 {second} {two}", "3 PA2 X")
    [(found, code, message)] = problems(chip, host)
    assert (found, code) == (level, "swapped-lines")
    assert message.endswith("Are the pins swapped, or only the labels?") is (level == "question")
    behind = [a_resistor("R1", one, "X1", "330"), a_resistor("R2", two, "X2", "33R")]
    far_away = a_part("U2", f"1 {first} X1", f"2 {second} X2", "3 PA2 X")
    assert problems(chip, *behind, far_away)[0][0] == level


@pytest.mark.parametrize(
    ("pins", "is_wrong"),
    [
        (("D+", "D-", "USB_DM", "USB_DP"), True),
        (("D+", "D-", "USB_DP", "USB_DM"), False),
        (("DP", "DM", "D-", "D+"), True),
        (("SDA", "SCL", "SCL", "SDA"), True),
        (("SWDIO", "SWCLK", "SWCLK", "SWDIO"), True),
        (("CANH", "CANL", "CANL", "CANH"), True),
        (("SDA", "SCL", "SCL", "OUT"), False),
    ],
)
def test_lines_that_lead_to_each_others_pins(pins, is_wrong):
    """The nets have no names, or a resistor is in between."""
    a, b, c, d = pins
    one = a_part("J1", f"1 {a} A", f"2 {b} B", "3 X C")
    other = a_part("U1", "1 VCC D", f"3 {c} A", f"4 {d} B")
    assert codes(one, other) == ["swapped-lines"] * is_wrong
    behind = a_part("U1", "1 VCC D", f"3 {c} E", f"4 {d} F")
    series = a_resistor("R1", "A", "E", "22"), a_resistor("R2", "B", "F", "22")
    found = problems(one, behind, *series)
    assert [(level, code) for level, code, _message in found] == [
        ("error", "swapped-lines")
    ] * is_wrong
    if is_wrong:
        assert (
            f"pin 1 ({a}) leads to pin 3 ({c}) and pin 2 ({b}) leads to pin 4 ({d})" in found[0][2]
        )


def _processor(first, second, *others):
    """A processor and what the pins for two lines can do besides being a port."""
    pins = "1 P1 A", "2 P2 B", "9 VDD +3V3"
    return a_part("U2", *pins, *others), {"U2": {"1": first.split("/"), "2": second.split("/")}}


@pytest.mark.parametrize(
    ("lines", "functions", "level"),
    [
        ("D+ D-", "USB_DM USB_DP", "error"),
        ("D+ D-", "USB_DP USB_DM", None),
        ("D+ D-", "TIM1_CH4/USB_OTG_FS_DM TIM1_ETR/USB_OTG_FS_DP", "error"),
        ("SWDIO SWCLK", "SYS_JTCK-SWCLK SYS_JTMS-SWDIO", "error"),
        ("SDA SCL", "I2C1_SCL I2C1_SDA", "question"),
        ("SDA SCL", "I2C1_SCL/TIM4_CH1 I2C1_SDA/USART1_RX", "question"),
        ("SDA SCL", "I2C1_SDA I2C1_SCL", None),
        ("SDA SCL", "I2C1_SCL/I2C2_SDA I2C1_SDA/I2C2_SCL", None),
        ("SDA SCL", "TIM4_CH1 USART1_RX", None),
    ],
)
def test_what_the_pins_of_a_processor_can_do(lines, functions, level):
    """Its program can move both lines of I2C to other pins, but not those of USB."""
    first, second = lines.split(" ")
    chip = a_part("U1", f"1 {first} A", f"2 {second} B", "3 VCC +5V")
    processor, known = _processor(*functions.split(" "))
    found = problems(chip, processor, functions=known)
    assert [found[:2] for found in found] == [(level, "swapped-lines")] * (level is not None)


def test_the_message_names_the_function_that_counts():
    chip = a_part("U1", "1 SDA A", "2 SCL B", "3 VCC +5V")
    processor, known = _processor("TIM4_CH1/I2C1_SCL", "I2C1_SDA")
    [(_level, _code, message)] = problems(chip, processor, functions=known)
    assert message == (
        "U2: pin 2 (P2, I2C1_SDA) leads to pin 2 (SCL) and pin 1 (P1, I2C1_SCL) leads to pin 1 "
        "(SDA) of U1. That only works if the program moves both lines itself. Is it meant to?"
    )


def test_the_names_of_a_processor_are_only_a_question_for_lines_that_can_move():
    chip = a_part("U1", "1 SDA A", "2 SCL B", "3 VCC +5V")
    processor = a_part("U2", "1 SCL/PB6 A", "2 SDA/PB7 B", "3 VDD +3V3")
    assert [found[:2] for found in problems(chip, processor)] == [("question", "swapped-lines")]
    right = a_part("U2", "1 SDA/PB7 A", "2 SCL/PB6 B", "3 VDD +3V3")
    assert codes(chip, right) == []


def test_a_function_on_several_pins_only_has_to_fit_once():
    chip = a_part("U1", "1 SDA A", "2 SCL B", "3 VCC +5V")
    processor, known = _processor("I2C1_SCL", "I2C1_SDA", "3 P3 A", "4 P4 C")
    assert codes(chip, processor, functions=known) == ["swapped-lines"]
    known["U2"]["3"] = ("I2C1_SDA",)
    assert codes(chip, processor, functions=known) == []


def test_a_label_that_contradicts_a_processor_with_fixed_pins():
    """Then the label is right and the chip at the other end is wrong."""
    chip = a_part("U1", "1 D+ USB_D-", "2 D- USB_D+", "3 VCC +5V")
    processor = a_part("U2", "1 PA11 USB_D-", "2 PA12 USB_D+", "3 PA0 X")
    assert [found[0] for found in problems(chip, processor)] == ["question"]
    known = {"U2": {"1": ("USB_DM",), "2": ("USB_DP",)}}
    assert [found[0] for found in problems(chip, processor, functions=known)] == ["error"]
    sensor = a_part("U1", "1 SDA I2C_SCL", "2 SCL I2C_SDA", "3 VCC +5V")
    host = a_part("U2", "1 PB6 I2C_SCL", "2 PB7 I2C_SDA", "3 PA0 X")
    known = {"U2": {"1": ("I2C1_SCL",), "2": ("I2C1_SDA",)}}
    assert [found[0] for found in problems(sensor, host, functions=known)] == ["question"]


CHIP = a_part("U1", "1 SDO A", "2 SDI B", "3 ~{CS} C input")


@pytest.mark.parametrize(
    ("other", "functions", "level"),
    [
        ("1 PA6 A;2 PA7 B", "SPI1_MISO SPI1_MOSI", None),
        ("1 PA6 A;2 PA7 B", "SPI1_MOSI SPI1_MISO", "question"),
        ("1 PA6 A;2 PA7 B", "SPI1_MOSI/QUADSPI_BK1_IO2 SPI1_MISO/QUADSPI_BK1_IO3", None),
        ("1 PA6 A;2 PA7 B", "SPI1_MOSI SPI2_SCK", None),
        ("1 MISO A;2 MOSI B", " ", None),
        ("1 MOSI A;2 MISO B", " ", "error"),
        ("1 MOSI/P0 A;2 MISO/P1 B", " ", "question"),
    ],
)
def test_the_lines_of_a_chip_that_a_processor_selects(other, functions, level):
    """Its output belongs on MISO and its input on MOSI, whatever the nets are called."""
    host = a_part("U2", *other.split(";"), "3 X C")
    known = {
        "U2": {"1": functions.split(" ")[0].split("/"), "2": functions.split(" ")[1].split("/")}
    }
    found = problems(CHIP, host, functions=known)
    assert [found[:2] for found in found] == [(level, "swapped-lines")] * (level is not None)
    plug = a_part("J2", *other.split(";"), "3 X C")
    assert codes(CHIP, plug) == []


def test_two_chips_that_one_processor_selects_are_named_once():
    one = a_part("U1", "1 MISO A", "2 MOSI B", "3 ~{CS} C input")
    other = a_part("U3", "1 MOSI A", "2 MISO B", "3 ~{CS} D input")
    [(level, code, message)] = problems(one, other)
    assert (level, code) == ("error", "swapped-lines")
    assert (
        message
        == "U1: pin 1 (MISO) leads to pin 1 (MOSI) and pin 2 (MOSI) leads to pin 2 (MISO) of U3"
    )
    third = a_part("U3", "1 SDI A", "2 SDO B", "3 ~{CS} D input")
    assert codes(one, third) == codes(third, one) == ["swapped-lines"]
    assert codes(CHIP, third) == []


@pytest.mark.parametrize(
    ("protection", "is_followed"),
    [
        (("1 I/O1 A", "2 GND GND", "3 I/O2 B", "4 I/O2 F", "5 VBUS +5V", "6 I/O1 E"), True),
        (("1 IO A", "3 IO B", "4 IO F", "6 IO E"), False),
        (("1 NC A", "3 X B", "4 X F", "6 NC E"), False),
        (("1 1 A", "3 2 B", "4 2 F", "6 1 E"), False),
        (("1 I/O1 A", "3 I/O2 B", "4 I/O2 F", "6 I/O1 E", *"7ggg 8ggg 9ggg".split()), True),
    ],
)
def test_a_chip_that_protects_two_lines_passes_them_on(protection, is_followed):
    """It has two pins with the same name for each line."""
    pins = [pin.replace("ggg", " GND GND") for pin in protection]
    plug = a_part("J1", "1 D+ A", "2 D- B", "3 X C")
    chip = a_part("U1", "1 D- E", "2 D+ F", "3 X C")
    found = problems(plug, a_part("U2", *pins), chip)
    assert [found[:2] for found in found] == [("error", "swapped-lines")] * is_followed
    many = [f"{number} GND GND" for number in range(10, 16)]
    assert codes(plug, a_part("U2", *pins, *many), chip) == []


def test_two_labels_that_are_exchanged_change_nothing():
    """D+ leads to D+, whatever the net is called. That needs the names of the pins at both ends."""
    plug = a_part("J1", "1 DP1 USB_DN", "2 DN1 USB_DP", "3 X C")
    chip = a_part("U1", "1 D+ A", "2 D- B", "3 X C")
    series = a_resistor("R1", "USB_DN", "A", "22"), a_resistor("R2", "USB_DP", "B", "22")
    assert codes(plug, chip, *series) == []
    unnamed = a_part("U1", "1 PA12 A", "2 PA11 B", "3 X C")
    assert [found[0] for found in problems(plug, unnamed, *series)] == ["question"]
    third = a_part("U2", "1 D- USB_DN", "2 D+ USB_DP", "3 X C")
    assert {found[0] for found in problems(plug, chip, third, *series)} == {"error"}


def test_lines_that_only_look_crossed():
    plug = a_part("J1", "1 D+ A", "2 D- B", "3 X C")
    switch = a_part("U1", "1 D+ E", "2 D- F", "3 1D- A", "4 1D+ B")
    assert codes(plug, switch) == []
    named = a_part("U1", "1 D+ USB_D-", "2 D- USB_D+", "3 X C")
    far = a_part("U2", "1 D+ USB_D+", "2 D- USB_D-", "3 X C")
    assert codes(named, far) == ["swapped-lines"]
    ends = (
        a_part("U1", "6 CANL L", "7 CANH H", "3 X C"),
        a_part("U2", "6 CANL L", "7 CANH H", "3 X D"),
    )
    assert codes(*ends, a_resistor("R1", "L", "H", "120")) == []
    one_net = a_part("U1", "1 D- A", "2 D+ A", "3 X C")
    assert codes(a_part("J1", "1 D+ A", "2 D- A", "3 X C"), one_net) == []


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
    chip = a_part("U1", f"1 {into} SPI_MISO", f"2 {out} SPI_MOSI", f"3 {select}")
    other = a_part("U2", "1 MISO SPI_MISO", "2 MOSI SPI_MOSI", "3 IO OUT")
    level = is_wrong if isinstance(is_wrong, str) else "error"
    assert [found[:2] for found in problems(chip, other)] == [(level, "swapped-lines")] * bool(
        is_wrong
    )


def test_a_bridge_from_usb_selects_other_chips_itself():
    pins = "1 DIN SPI_MISO", "2 DOUT SPI_MOSI", "3 CS0 OUT unspecified"
    flash = a_part("U2", "1 DO SPI_MISO", "2 DI SPI_MOSI", "3 /CS OUT input")
    assert codes(a_part("U1", *pins), flash) == ["swapped-lines"]
    assert codes(a_part("U1", *pins, "4 UD+ A", "5 UD- B"), flash) == []
    pins = *pins[:2], "3 CS0 OUT input", "4 UD+ A", "5 UD- B"
    assert codes(a_part("U1", *pins), flash) == ["swapped-lines"]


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
    found = problems(a_part("J1", *pins, "MP MP GND", value=value, footprint=footprint))
    assert [(level, code) for level, code, _message in found] == [
        (level, "plug-order") for level in levels
    ]


@pytest.mark.parametrize("supply", ["VIO", "Net-(JP1-A)", "+3V3"])
def test_pull_ups_dont_join_two_lines(supply):
    """Both lines meet at the supply, and kt doesn't know every name of one."""
    pull_ups = [a_resistor(f"R{number}", net, supply, "4k7") for number, net in enumerate("AB", 1)]
    host = a_part("U1", "1 SDA A", "2 SCL B", "3 X X")
    turned = a_part("U2", "1 SDA B", "2 SCL A", "3 X Y")
    assert codes(host, turned, *pull_ups) == ["swapped-lines"]
    pull_ups = [a_resistor("R1", "I2C_SDA", supply, "4k7"), a_resistor("R2", "I2C_SCL", supply)]
    both = [a_part(name, "1 SDA I2C_SCL", "2 SCL I2C_SDA", "3 X X") for name in ("U1", "U2")]
    assert codes(*both, *pull_ups) == []


def test_a_part_that_protects_two_lines_can_have_them_in_any_order():
    socket = a_part("J1", "1 D+ A", "2 D- B", "3 GND GND")
    pins = "1 D+ B", "2 D- A", "3 GND GND"
    assert codes(socket, a_part("U2", *pins, symbol="Power_Protection:TPD2EUSB30")) == []
    assert codes(socket, a_part("U2", *pins, symbol="Mine:ESD321")) == []
    assert codes(socket, a_part("U2", *pins, symbol="Interface_USB:CH330N")) == ["swapped-lines"]
    named = "1 D+ USB_D-", "2 D- USB_D+", "3 GND GND"
    host = a_part("U1", "1 PA12 USB_D+", "2 PA11 USB_D-", "3 X X")
    assert codes(host, a_part("U2", *named, symbol="Power_Protection:TPD2EUSB30")) == []


@pytest.mark.parametrize(
    ("first", "second", "level"),
    [
        ("GPIO21/SDA", "GPIO22/SCL", "question"),
        ("GPIO6_D4_SDA", "GPIO7_D5_SCL", "question"),
        ("SDA", "SCL", "error"),
    ],
)
def test_a_pin_of_a_processor_has_its_port_in_its_name(first, second, level):
    host = a_part("U1", f"5 {first} A", f"6 {second} B", "7 X X")
    sensor = a_part("U2", "1 SDA B", "2 SCL A", "3 X Y")
    [(found, code, _message)] = problems(host, sensor)
    assert (found, code) == (level, "swapped-lines")


def test_a_plug_with_only_two_pins_is_looked_at_from_the_other_end():
    plug, chip = a_part("J1", "1 CANH A", "2 CANL B"), a_part("U1", "6 CANL A", "7 CANH B", "1 D X")
    assert codes(plug, chip) == codes(chip, plug) == ["swapped-lines"]

"""A design's own symbols, compared with those that KiCad has for the same part to buy."""

import pytest

from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.known_parts import _known_parts, is_part_number, pins_elsewhere
from kicad_terrarium.core.models import FootprintId

SOIC = FootprintId("Package_SO", "SOIC-8_3.9x4.9mm_P1.27mm")
NAMES = ("OUT1", "IN1-", "IN1+", "V-", "IN2+", "IN2-", "OUT2", "V+")
LM358 = {str(number): name for number, name in enumerate(NAMES, 1)}
SWAPPED = {**LM358, "4": "V+", "8": "V-"}


def _names(name):
    return {part.name for part in _known_parts().find(name)}


def test_a_part_is_found_by_its_order_number():
    assert "Amplifier_Operational:LM358" in _names("LM358")
    assert "Amplifier_Operational:LM358" in _names("lm358dr2g")
    assert any("STM32F103C8T" in name for name in _names("STM32F103C8T6"))
    assert _names("LM35") & _names("LM358") == set()
    assert _names("LM3585") == set()
    assert _names("10k") == _names("LED") == set()


@pytest.mark.parametrize(
    ("name", "is_one"),
    [("LM358", True), ("2N7002", True), ("10k", False), ("100nF 16V", True), ("LED", False)],
)
def test_what_can_be_an_order_number(name, is_one):
    assert is_part_number(name) is is_one


def test_pins_that_kicad_has_elsewhere():
    assert pins_elsewhere(["LM358"], LM358, SOIC, is_kicads=True) is None
    part, swapped = pins_elsewhere(["unknown", "LM358"], SWAPPED, SOIC, is_kicads=True)
    assert part.name == "Amplifier_Operational:LM358"
    assert [(number, name) for number, name, _right in swapped] == [("4", "V+"), ("8", "V-")]


def test_another_package_or_another_number_of_pins_says_nothing():
    sot = FootprintId("Package_TO_SOT_SMD", "SOT-23-8")
    assert pins_elsewhere(["LM358"], SWAPPED, sot, is_kicads=True) is None
    fewer = {number: SWAPPED[number] for number in "123456"}
    assert pins_elsewhere(["LM358"], fewer, SOIC, is_kicads=True) is None


@pytest.mark.parametrize(
    ("name", "is_compared"),
    [("SOP8_1.27", True), ("MY-LM358", True), ("BGA-8", False), ("LM358_Breakout", False)],
)
def test_a_footprint_of_ones_own_has_to_allow_the_comparison(name, is_compared):
    footprint = FootprintId("Mine", name)
    found = pins_elsewhere(["LM358"], SWAPPED, footprint, is_kicads=False)
    assert (found is not None) is is_compared


def test_a_memory_has_other_pins_in_a_package_with_leads_at_its_ends():
    names = ["A11", "A9", "A8", "A13", "A14", "A17", "WE", "VDD", "A18", "A16", "A15", "A12"]
    names += ["A7", "A6", "A5", "A4", "A3", "A2", "A1", "A0", "D0", "D1", "D2", "GND"]
    names += ["D3", "D4", "D5", "D6", "D7", "CE", "A10", "OE"]
    pins = {str(number): name for number, name in enumerate(names, 1)}
    small = FootprintId("Package_SO", "TSOP-I-32_11.8x8mm_P0.5mm")
    large = FootprintId("Package_DIP", "DIP-32_W15.24mm")
    assert pins_elsewhere(["SST39SF040"], pins, small, is_kicads=True) is None
    assert pins_elsewhere(["SST39SF040"], pins, large, is_kicads=True) is not None


def test_counting_from_another_number_is_no_mistake():
    """TI calls the lines of this one A1 to A8, and many people A0 to A7."""
    [part] = _known_parts().find("TXB0108PWR")
    footprint = FootprintId("Package_SO", "TSSOP-20_4.4x6.5mm_P0.65mm")

    def compared(change):
        pins = {number: change(name) for number, name in part.pins.items()}
        return pins_elsewhere(["TXB0108PWR"], pins, footprint, is_kicads=True)

    def from_zero(name):
        return f"{name[0]}{int(name[1:]) - 1}" if name[1:].isdigit() else name

    assert compared(str) is None and compared(from_zero) is None
    turned = {"A1": "A2", "A2": "A1"}
    assert compared(lambda name: turned.get(name, name)) is not None


def test_the_lines_of_a_protection_chip_are_all_alike():
    footprint = FootprintId("Package_TO_SOT_SMD", "SOT-23-6")
    [part] = _known_parts().find("SRV05-4")
    joined = {**part.pins, "1": "I/O1", "3": "I/O2", "4": "I/O2", "6": "I/O1"}
    turned = {**joined, "2": part.pins["5"], "5": part.pins["2"]}
    assert pins_elsewhere(["SRV05-4"], joined, footprint, is_kicads=True) is None
    assert pins_elsewhere(["SRV05-4"], turned, footprint, is_kicads=True) is not None


def test_a_ground_that_has_the_name_of_another_ground_is_no_mistake():
    """Many symbols call the ground of the standby circuit SGND, and so does KiCad another pin."""
    footprint = FootprintId("Package_TO_SOT_THT", "TO-220-15_StaggerOdd")
    [part] = _known_parts().find("TDA7293")
    renamed = {**part.pins, "1": "STBY-GND", "4": "SGND"}
    assert pins_elsewhere(["TDA7293"], renamed, footprint, is_kicads=True) is None
    turned = {**renamed, "4": "+", "3": "SGND"}
    found = pins_elsewhere(["TDA7293"], turned, footprint, is_kicads=True)
    assert found is not None and [number for number, _own, _right in found[1]] == ["3", "4"]


def test_the_channels_of_a_chip_are_all_alike():
    """Two of them may be exchanged as a whole, with all their pins."""
    footprint = FootprintId("Package_DIP", "DIP-16_W7.62mm")
    [part] = _known_parts().find("74LS157")

    def exchanged(*kinds):
        """The symbol with these pins of channel c and channel d exchanged."""
        turned = {f"{kind}c": f"{kind}d" for kind in kinds}
        turned |= {there: here for here, there in turned.items()}
        pins = {number: turned.get(name, name) for number, name in part.pins.items()}
        return pins_elsewhere(["74LS157"], pins, footprint, is_kicads=True)

    assert exchanged("I0", "I1", "Z") is None
    for some in (["Z"], ["I0", "I1"], ["I0", "Z"]):
        assert exchanged(*some) is not None


@pytest.mark.parametrize(
    ("name", "turned"),
    [
        ("TXB0104D", {f"A{line}": f"B{line}" for line in range(1, 5)} | {"VCCA": "VCCB"}),
        ("TXB0104D", {f"A{line}": f"B{line}" for line in range(1, 5)}),
        ("IR2101", {"HIN": "LIN", "HO": "LO"}),
        ("ADuM1201AR", {"VIA": "VOA", "VIB": "VOB"}),
        ("ADuM1201AR", {"VDD1": "VDD2", "GND1": "GND2"}),
        ("ISO1540", {"GND1": "GND2"}),
        ("ISO1540", {"VCC1": "VCC2", "GND1": "GND2", "SDA1": "SDA2", "SCL1": "SCL2"}),
    ],
)
def test_the_two_sides_of_a_chip_arent_alike(name, turned):
    """A level shifter has its lower voltage on side A, and an isolator a ground for each side."""
    [part] = _known_parts().find(name)
    turned = turned | {there: here for here, there in turned.items()}
    footprint = FootprintId("Package_SO", part.packages[-1])

    def compared(change):
        pins = {number: change(own) for number, own in part.pins.items()}
        return pins_elsewhere([name], pins, footprint, is_kicads=True)

    assert compared(str) is None
    found = compared(lambda own: turned.get(own, own))
    assert found is not None and {own for _number, own, _right in found[1]} == set(turned)


def test_two_settings_that_only_differ_in_a_number_arent_alike():
    [part] = _known_parts().find("TPS63900")
    turned = {"CFG1": "CFG2", "CFG2": "CFG1"}
    pins = {number: turned.get(name, name) for number, name in part.pins.items()}
    found = pins_elsewhere(["TPS63900"], pins, FootprintId("Mine", "TPS63900"), is_kicads=False)
    assert found is not None and len(found[1]) == 2


def test_a_module_of_ones_own_is_compared_if_it_counts_like_kicads():
    """Pads that somebody drew can have other numbers. Two exchanged pins can't be meant.

    More pins for the same large ground pad don't change that.
    """
    footprint = FootprintId("Mine", "ESP32-WROOM-32")
    [part] = _known_parts().find("ESP32-WROOM-32")

    def compared(change, more=()):
        pins = {number: change(int(number), name) for number, name in part.pins.items()}
        pins |= dict.fromkeys(more, "GND")
        return pins_elsewhere(["ESP32-WROOM-32"], pins, footprint, is_kicads=False)

    turned = {36: part.pins["37"], 37: part.pins["36"]}
    for more in ((), ("40", "41", "42")):
        found = compared(lambda number, name: turned.get(number, name), more)
        assert found is not None and [number for number, _own, _right in found[1]] == ["36", "37"]
    assert compared(lambda _number, name: name) is None
    assert compared(lambda number, _name: part.pins[str(40 - number)]) is None


def test_a_pin_named_after_the_rail_that_it_is_tied_to():
    """FSW and DEF of this regulator are settings, and many designs put both on ground."""
    footprint = FootprintId("Package_DFN_QFN", "VQFN-16-1EP_3x3mm_P0.5mm_EP1.68x1.68mm")
    [part] = _known_parts().find("TPS62130A")

    def compared(**changed):
        pins = part.pins | {name.removeprefix("p"): right for name, right in changed.items()}
        return pins_elsewhere(["TPS62130A"], pins, footprint, is_kicads=True)

    assert compared(p7="GND", p8="GND") is None
    assert compared(p7="GND", p6="FSW") is not None
    assert compared(p7="GND", p15="EN") is not None
    assert compared(p4="FB", p5="PG") is not None


def test_a_pin_that_leads_nowhere_in_kicads_symbol_is_no_mistake():
    """WCH uses pin 8 of this one in some batches, and KiCad says NC."""
    footprint = FootprintId("Package_SO", "SOIC-16_3.9x9.9mm_P1.27mm")
    [part] = _known_parts().find("CH340C")
    for name in ("~{OUT}/~{DTR}", "~{DTR}"):
        assert pins_elsewhere(["CH340C"], {**part.pins, "8": name}, footprint, is_kicads=True) is (
            None
        )
    turned = {**part.pins, "2": "RXD", "3": "TXD"}
    assert pins_elsewhere(["CH340C"], turned, footprint, is_kicads=True) is not None


def test_a_chip_without_leads_for_holes_sits_on_a_module_there():
    module = FootprintId("Mine", "ADA4898-2")
    names = ("-Vs", "+In1", "-In1", "Out1", "Out2", "+Vs", "-In2", "+In2", "GND")
    pins = {str(number): name for number, name in enumerate(names, 1)}
    for through_hole in (False, True):
        found = pins_elsewhere(
            ["ADA4898-2"], pins, module, is_kicads=False, through_hole=through_hole
        )
        assert (found is None) is through_hole
    found = pins_elsewhere(
        ["LM358"], SWAPPED, FootprintId("Mine", "8 leads"), is_kicads=False, through_hole=True
    )
    assert found is not None


def _place(
    workspace,
    pins,
    value="LM358DR",
    name="Mine:OpAmp",
    reference="U1",
    footprint=str(SOIC),
    fields="",
):
    drawn = " ".join(
        f'(pin passive line (at 0 0 0) (length 1) (name "{pin}") (number "{number}"))'
        for number, pin in pins.items()
    )
    stored = f'(symbol "{name}" (symbol "{name.partition(":")[2]}_1_1" {drawn}))'
    placed = (
        f'(symbol (lib_id "{name}") (unit 1) (property "Reference" "{reference}")'
        f' (property "Value" "{value}") (property "Footprint" "{footprint}") {fields})'
    )
    workspace.root.write_text(f"(kicad_sch (version 20250114) (lib_symbols {stored}) {placed})")
    report = audit_project(workspace.root)
    found = [*report.findings, *report.questions]
    return [item for item in found if item.code == "pins-elsewhere"]


def test_audit_compares_a_symbol_of_ones_own_with_kicads(workspace):
    assert _place(workspace, LM358) == []
    [finding] = _place(workspace, SWAPPED)
    assert finding.level == "error" and finding.path == workspace.root
    assert finding.message == (
        "U1: the symbol OpAmp has other pins than KiCad's own Amplifier_Operational:LM358: "
        "pin 4 (V+) is V- and pin 8 (V-) is V+ there. One of the two is wrong, and only the "
        "datasheet says which"
    )
    assert _place(workspace, SWAPPED, value="my amplifier") == []


@pytest.mark.parametrize(
    ("value", "field", "number", "is_compared"),
    [
        ("LM358", "", "", True),
        ("~", "", "", True),
        ("LM358", "LCSC", "C7950", True),
        ("LM358", "Mouser", "595-LM358DR", True),
        ("LM358", "Mouser", "595-OPAMP8", True),
        ("~", "Mouser", "595-OPAMP8", True),
        ("my amplifier", "Mouser", "595-OPAMP8", False),
        ("LM358", "MPN", "XYZ12345", False),
    ],
)
def test_the_name_of_a_symbol_says_which_part_it_is(workspace, value, field, number, is_compared):
    """Most symbols of one's own are named after the part, and so is their value."""
    fields = f'(property "{field}" "{number}")' if field else ""
    found = _place(workspace, SWAPPED, value=value, name="Mine:LM358", fields=fields)
    assert bool(found) is is_compared


def test_a_symbol_that_became_another_part_is_a_question(workspace):
    """Somebody can change a symbol into something else, and only give it a new value."""
    [finding] = _place(workspace, SWAPPED, value="Display", name="Mine:LM358")
    assert finding.level == "question"
    assert finding.message.endswith("pin 8 (V-) is V+ there. Is Display another part?")
    for value in ("LM358", "lm358dr", "LM35"):
        [finding] = _place(workspace, SWAPPED, value=value, name="Mine:LM358")
        assert finding.level == "error"


def test_a_footprint_doesnt_need_a_library_for_the_comparison(workspace):
    """KiCad's oldest projects name only the footprint, and so does a board without a library."""
    [finding] = _place(workspace, SWAPPED, footprint="SOIC-8")
    assert finding.level == "error"
    assert _place(workspace, SWAPPED, footprint="") == []


def test_audit_looks_at_the_pads_of_a_module(workspace):
    """The board says so, or else the library in the project."""
    names = ("-Vs", "+In1", "-In1", "Out1", "Out2", "+Vs", "-In2", "+In2", "GND")
    pins = {str(number): name for number, name in enumerate(names, 1)}
    folder = workspace.project / "library/Mine.pretty"
    workspace.table(("Mine", "${KIPRJMOD}/library/Mine.pretty", ""), kind="fp")
    for kind, is_compared in (("smd", True), ("thru_hole", False)):
        pads = " ".join(f'(pad "{number}" {kind} rect (at {number} 0))' for number in pins)
        copy = f'(footprint "Mine:Amp" (property "Reference" "U1") {pads})'
        for board in ("", copy):
            workspace.footprint(folder, "Amp", pads)
            workspace.board.write_text(f"(kicad_pcb (version 20241229) {board})")
            found = _place(workspace, pins, value="ADA4898-2", footprint="Mine:Amp")
            assert bool(found) is is_compared


def test_a_datasheet_has_the_last_word(workspace):
    folder = workspace.project / "datasheets"
    folder.mkdir()
    listed = ", ".join(f'"{number}": "{name}"' for number, name in SWAPPED.items())
    (folder / "LM358DR.json").write_text(f'{{"source": "page 3", "pins": {{{listed}}}}}')
    assert _place(workspace, SWAPPED) == []

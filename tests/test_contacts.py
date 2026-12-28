"""Pins without a pad and pads without a pin."""

from dataclasses import replace

import pytest

from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.contacts import is_left_out, is_shell, pads_left_over
from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.known_parts import KicadsPins
from kicad_terrarium.core.matching import Matcher, Pair
from kicad_terrarium.core.models import FootprintId


@pytest.mark.parametrize(
    ("number", "name", "is_metal"),
    [
        ("SH", "", True),
        ("S1", "SHIELD", True),
        ("SH2", "~", True),
        ("5", "Shell", True),
        ("3", "MP", True),
        ("MP1", "MountPin", True),
        ("4", "Mount", True),
        ("S1", "GND", False),
        ("6", "SHUTDOWN", False),
        ("G", "G", False),
        ("7", "MPX", False),
    ],
)
def test_the_metal_of_a_plug_and_what_holds_it_are_called_so(number, name, is_metal):
    assert is_shell(number, name) is is_metal


@pytest.mark.parametrize(
    ("pins", "pads", "expected"),
    [
        ("1 2", "1 2 3 4", "3 4"),
        ("1 2 4", "1 2 3 4", ""),
        ("1 2", "1 2 EP", "EP"),
        ("1 2", "1 2", ""),
        ("A1 B1 SH", "A1 A4 B1 S1", "A4 S1"),
        ("A1 A9 B1", "A1 A4 B1", "A4"),
        ("A1 A4 A9 B1", "A1 A2 A4 B1", ""),
    ],
)
def test_pads_after_the_last_pin_are_left_over(pins, pads, expected):
    """One between the others is a contact that the symbol leaves out."""
    assert pads_left_over(pins.split(), pads.split()) == expected.split()


@pytest.mark.parametrize(
    ("number", "pads", "expected"),
    [("2", "1 3", True), ("3", "1 2", False), ("A2", "1 2", True), ("B2", "A1 B1", False)],
)
def test_a_contact_in_the_middle_was_left_out(number, pads, expected):
    assert is_left_out(number, pads.split()) is expected


@pytest.fixture
def say(workspace):
    """What kt says about some pins on some pads, with what else it knows about the part."""
    matcher = Matcher(find_setup(workspace.root))

    def judge(pins, pads, reference="J1", footprint="Parts:F", placed=None, symbol="S", **facts):
        named = dict(pin.split("=") if "=" in pin else (pin, f"P{pin}") for pin in pins.split())
        drawn = " ".join(f'(pad "{name}" smd rect (at 0 0) (size 1 1))' for name in pads.split())
        on_board = frozenset(placed.split()) if placed is not None else None
        sets = {"reached", "unused"}.intersection(facts)
        facts |= {name: frozenset(facts[name].split()) for name in sets}
        module = facts.pop("module", f'(footprint "F" {drawn})')
        where = FootprintId.parse(footprint)
        pair = Pair(symbol, named, where, module, placed=on_board, **facts)
        return [(level, message) for level, _code, message in matcher.check(pair, [reference])]

    return judge


def test_a_pin_that_only_misses_the_metal_of_its_plug_is_fine(say):
    """Many plugs have none, and their footprint then has no pad for it either."""
    assert say("1 2 SH", "1 2") == say("1 2 3=SHIELD", "1 2") == []
    [(level, message)] = say("1 2 SH", "1 2 S1")
    assert level == "error" and message.endswith("on Parts:F, where pad S1 is left over")
    [(level, message)] = say("1 2 SH", "1 2 SH", placed="1 2")
    assert level == "error" and "so the board may be out of date" in message


@pytest.mark.parametrize(
    ("last", "package", "said"),
    [
        (3, "Package_TO_SOT_SMD:SOT-23-5", "pads 4 and 5 of SOT-23-5"),
        (5, "Package_TO_SOT_SMD:SOT-23-5", ""),
        (8, "Package_DIP:DIP-14_W7.62mm", "pads 9-14 of DIP-14_W7.62mm"),
        (12, "Package_DIP:DIP-14_W7.62mm", ""),
        (7, "Package_DIP:DIP-8_W7.62mm", "pad 8 of DIP-8_W7.62mm"),
    ],
)
def test_a_package_can_have_too_many_leads_for_kicads_own_part(say, last, package, said):
    """Its filters for footprints are wide. Large ones may have leads that the symbol leaves out."""
    count = next(
        int(word) for word in package.replace("_", "-").split("-")[::-1] if word.isdecimal()
    )
    pins, pads = (" ".join(str(number + 1) for number in range(end)) for end in (last, count))
    kicads = KicadsPins(frozenset(pins.split()), last)
    found = say(pins, pads, reference="U1", footprint=package, kicads=kicads)
    assert [level for level, _message in found] == ["question"] * bool(said)
    assert not said or f"has no pin for {said}" in found[0][1]


def test_a_ground_tab_that_other_pins_reach_can_be_missing(say):
    assert say("1 2 G", "1 2", reached="G") == []
    assert [level for level, _message in say("1 2 G", "1 2")] == ["error"]


@pytest.mark.parametrize(
    ("ground", "tab", "reached", "levels"),
    [
        ("GND", "3 3", "6", []),
        ("GND", "1 1", "6", ["question"]),
        ("OUT", "3 3", "6", ["question"]),
        ("GND", "3 3", "", ["question"]),
    ],
)
def test_the_tab_of_a_regulator_is_its_thermal_pad(say, ground, tab, reached, levels):
    """The symbol is often one for a smaller package, where the pad below has its own number."""
    drawn = " ".join(
        f'(pad "{name}" smd rect (at 0 0) (size {size}))'
        for name, size in (("1", "1 1"), ("2", "1 1"), ("3", tab))
    )
    pins, module = f"1=IN 2=EN 3={ground} 6=PAD", f'(footprint "F" {drawn})'
    found = say(pins, "1 2 3", "U1", module=module, reached=reached)
    assert [level for level, _message in found] == levels


def test_the_shield_of_a_plug_may_stay_open(say):
    """Its footprint often numbers the same metal otherwise, and nothing gets lost."""
    [(level, message)] = say("1 2 3=SHIELD", "1 2 4 5", unused="3")
    assert level == "question" and "nothing on the board is connected to it" in message
    for pins, unused in (("1 2 3=SHIELD", ""), ("1 2 3=OUT", "3")):
        assert [level for level, _message in say(pins, "1 2 4 5", unused=unused)] == ["error"]


def test_a_pin_whose_net_somebody_gave_to_another_pad_is_a_note(say):
    assert say("1 2 SH", "1 2 S1", by_hand=(("SH", "S1"),)) == [
        (
            "note",
            "pin SH of S has no pad on Parts:F. On the board, pad S1 has the net instead, which "
            "an update from the schematic would take away",
        )
    ]
    [(_level, message)] = say("1 2 3 4", "1 2", by_hand=(("3", "A"), ("4", "B")))
    assert "pins 3 and 4 of S have no pad on Parts:F. On the board, pads A and B have the nets" in (
        message
    )
    [(_level, message)] = say("1 2 3", "1 2", by_hand=(("3", ""),))
    assert "On the board, a pad without a number has the net instead" in message


def test_a_pin_whose_pad_had_another_name_in_an_older_footprint_is_a_note(say):
    [found] = say("1 2 3", "1 2 3", placed="1 2 X", by_hand=(("3", "X"),))
    assert found == (
        "note",
        "pin 3 of S has no pad on the board's copy of Parts:F, where pad X has the net. The "
        "library's version has it, so an update from the schematic should replace the footprint, "
        "too",
    )


def test_a_part_that_nobody_has_connected_needs_most_of_its_pads(say):
    assert say("1 2 3", "1 2 4", idle=True) == []
    for facts in ({}, {"idle": True}):
        assert [level for level, _message in say("1 2 3 4", "1 2 9", **facts)] == ["error"]


@pytest.mark.parametrize(
    ("symbol", "pads", "reached", "level"),
    [
        ("Conn_01x03", "1 3", "2", "question"),
        ("Conn_01x03", "1 2", "3", "error"),
        ("Conn_01x03", "1 3", "", "error"),
        ("Barrel_Jack_Switch", "1 2", "3", "question"),
        ("Barrel_Jack_Switch", "1 2", "", "error"),
        ("Barrel_Jack_Switch", "1 2 4", "3", "error"),
        ("Barrel_Jack_Switch", "1 2 MP", "3", "question"),
    ],
)
def test_contacts_whose_net_reaches_the_others_are_a_question(say, symbol, pads, reached, level):
    """Unless a row of contacts is too short, because every one of them leads out of the board."""
    [(found, message)] = say("1 2 3", pads, symbol=symbol, reached=reached)
    assert found == level
    question = "no connection gets lost without it. Does the part need it?"
    assert message.endswith(question) == (level == "question")


@pytest.mark.parametrize("reference", ["J1", "U1", "SW1"])
def test_pins_that_nothing_on_the_board_is_connected_to_are_a_question(say, reference):
    [(level, message)] = say("1 2 3 4", "1 2", reference, unused="3 4")
    assert (level, message) == (
        "question",
        "pins 3 and 4 of S have no pad on Parts:F, but nothing on the board is connected to them. "
        "Does the part need them?",
    )
    for facts in ({"unused": "4"}, {"unused": "4", "reached": "3"}):
        [(level, _message)] = say("1 2 3 4", "1 2 9", reference, **facts)
        assert level == "error"
    [(level, message)] = say("1 2 3 4", "1 2", reference, unused="4", reached="3")
    assert level == "question" and "no connection gets lost without them" in message


@pytest.mark.parametrize(
    ("pins", "pads", "unused", "level"),
    [
        ("1 2 3 4 5 6", "1 2 3 4 6 7", "5", "error"),
        ("A1 A2 B1 B2", "1 2 3 4", "A1 A2 B1 B2", "error"),
        ("1 2 B+ B-", "1 2 3 4", "B+ B-", "question"),
        ("1", "", "1", "question"),
    ],
)
def test_numbers_that_differ_are_a_mistake_even_if_nobody_uses_the_pin(
    say, pins, pads, unused, level
):
    """A screw terminal without a pad 5 has its sixth contact elsewhere than the symbol says."""
    assert [level for level, _message in say(pins, pads, unused=unused)] == [level]


def test_the_only_pad_of_a_key_can_have_its_other_contact_elsewhere(say):
    [(level, message)] = say("1 2", "1", "SW1")
    assert level == "question"
    assert message == (
        "pin 2 of S has no pad on Parts:F, which has only one. Is the other contact a part of its "
        "own?"
    )
    assert [level for level, _message in say("1 2", "1", "U1")] == ["error"]


@pytest.mark.parametrize(
    ("library", "level"),
    [("Package_SO", "error"), ("RF_Module", "question"), ("Parts", "question")],
)
@pytest.mark.parametrize("why", ["reached", "unused"])
def test_only_kicads_packages_have_every_lead_of_a_chip(
    workspace, monkeypatch, library, level, why
):
    kicads = workspace.machine / "footprints"
    monkeypatch.setenv("KICAD10_FOOTPRINT_DIR", str(kicads))
    for name in ("Package_SO", "RF_Module"):
        workspace.footprint(kicads / f"{name}.pretty", "SOIC", "")
    kt = Matcher(find_setup(workspace.root))
    pins, module = {"1": "A", "2": "B", "3": "C"}, '(footprint "SOIC" (pad "1" smd) (pad "2" smd))'
    pair = Pair("S", pins, FootprintId(library, "SOIC"), module, **{why: frozenset("3")})
    assert [level for level, _code, _message in kt.check(pair, ["U1"])] == [level]
    borrowed = replace(pair, borrowed=True)
    expected = level if why == "reached" else "question"
    assert [level for level, _code, _message in kt.check(borrowed, ["U1"])] == [expected]


def test_symbols_that_the_sheets_lost_are_one_warning_for_all_their_parts(workspace):
    workspace.footprint(workspace.project / "library/Parts.pretty", "Pad", '(pad "1" smd)')
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    workspace.sheet("Lib:A", "Lib:A", "Lib:B", footprint="Parts:Pad")
    for lost, message in (
        (
            "A",
            "U1 and U2 weren't checked, because their sheets have no copy of the symbol Lib:A. "
            "KiCad can't draw or connect them",
        ),
        (
            "B",
            "U1, U2 and U3 weren't checked, because their sheets have no copy of their symbols. "
            "KiCad can't draw or connect them",
        ),
    ):
        drawn = workspace.root.read_text()
        workspace.root.write_text(drawn.replace(f'\t\t(symbol "Lib:{lost}")\n', ""))
        [warning] = audit_project(workspace.root).findings
        assert (warning.level, warning.code) == ("warning", "missing-cache-symbol")
        assert warning.message == message

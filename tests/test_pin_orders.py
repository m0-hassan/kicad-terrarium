"""Symbols whose pins are numbered for another package."""

import pytest

from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.known_parts import KNOWN_PARTS
from kicad_terrarium.core.pin_orders import (
    LEGS,
    ORDERS,
    fitting_symbol,
    is_wired_to_fit,
    wrong_order,
)
from kicad_terrarium.core.stock import read_list

SOT_23, CRYSTAL = "Package_TO_SOT_SMD:SOT-23", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm"


def _pins(names):
    return {str(number): name for number, name in enumerate(names, 1)}


@pytest.mark.parametrize(
    ("names", "package", "right"),
    [
        ("EBC", "SOT-23", "B, E, C"),
        ("BCE", "SOT-23-3", "B, E, C"),
        ("EBC", "SOT-323_SC-70_Handsoldering", "B, E, C"),
        (("Emitter", "Base", "Collector"), "SOT-23", "B, E, C"),
        ("DGS", "TO-252-2", "G, D, S"),
        ("DGSD", "SOT-223", "G, D, S"),
        ("DGS", "SOT-23", "G, S, D"),
        ("BEC", "SOT-23", None),
        ("DSG", "SOT-23", None),
        ("GDS", "TO-220-3_Vertical", None),
        ("EBC", "TO-92_Inline", None),
        ("EBC", "SOT-23-5", None),
        ("EBC", "SOT-2345", None),
        ("AKK", "SOT-23", None),
        (("B", "", "C"), "SOT-23", None),
        (("E", "B", "C", "E", "B"), "SOT-23", None),
    ],
)
def test_the_legs_of_a_transistor_have_one_order_in_each_package(names, package, right):
    said = wrong_order(_pins(names), package)
    assert (said is None) if right is None else said.endswith(f" have {right} there")


@pytest.mark.parametrize(
    ("symbol", "package", "fitting"),
    [
        ("NPN", "SOT-23", "Q_NPN_BEC"),
        ("Q_PNP_EBC", "SOT-223", "Q_PNP_BCE"),
        ("Q_NMOS_Depletion_DGS", "SOT-323_SC-70", "Q_NMOS_Depletion_GSD"),
        ("Q_PMOS_GSD", "TO-252-2", "Q_PMOS_GDS"),
        ("2N3906", "SOT-23", None),
        ("NPN", "TO-92_Inline", None),
    ],
)
def test_which_symbol_of_kicads_fits_the_package(symbol, package, fitting):
    assert fitting_symbol(symbol, package) == fitting


@pytest.mark.parametrize(
    ("kind", "names", "package", "low", "high", "fits"),
    [
        ("NPN", "BCE", "SOT-23", "2", "", True),
        ("NPN", "BCE", "SOT-23", "3", "", False),
        ("NPN", "BCE", "SOT-23", "23", "", False),
        ("NPN", "BCE", "SOT-23", "", "2", False),
        ("PNP", "BCE", "SOT-23", "", "2", True),
        ("PNP", "BCE", "SOT-23", "2", "", False),
        ("2N3904", "EBC", "SOT-23", "2", "", True),
        ("NMOS", "SGD", "SOT-23", "2", "", True),
        ("NMOS", "SGD", "SOT-23", "3", "", False),
        ("NMOS", "SGD", "SOT-23", "1", "", False),
        ("NMOS", "GDS", "SOT-23", "1", "", False),
        ("PMOS", "DGS", "TO-252-2", "", "3", False),
        ("PMOS", "GDS", "SOT-23", "", "2", False),
        ("PMOS", "GDS", "SOT-23", "2", "", False),
        ("AO3401A, P-Channel MOSFET", "GDS", "SOT-23", "2", "", False),
        ("2N7002P MOSFET N-CH 60V", "GDS", "SOT-23", "2", "", True),
        ("NPN", "BCE", "TO-92", "2", "", False),
        ("NPN", "AKK", "SOT-23", "2", "", False),
    ],
)
def test_the_wires_can_fit_the_package_although_the_names_do_not(
    kind, names, package, low, high, fits
):
    """An emitter is nearly always on ground, or on a supply for a PNP, and so is a source.

    A P-channel transistor can have its source or its drain there.
    """
    assert is_wired_to_fit(kind, _pins(names), package, low, high) is fits


def test_a_footprint_whose_tab_is_pad_4_needs_a_symbol_with_four_pins():
    assert fitting_symbol("PNP", "SOT-223", has_tab=True) == "Q_PNP_BCEC"
    assert fitting_symbol("Q_NMOS_GSD", "TO-263-2", has_tab=True) == "Q_NMOS_GDSD"


def test_the_orders_are_those_of_every_transistor_that_kicad_has():
    content = read_list(KNOWN_PARTS)
    seen = {}
    for pins, packages in content["parts"].values():
        names = dict(line.split(" ", 1) for line in content["pins"][pins].split("\n"))
        legs = "".join(names.get(number, "?") for number in "123")
        for package in content["packages"][packages].split():
            seen.setdefault((frozenset(legs), package), set()).add(legs)
    for kind, packages in ORDERS.items():
        for package, orders in packages.items():
            assert seen[LEGS[kind], f"{package.replace('-', '?')}*"] <= {*orders}


def test_a_crystal_with_four_pads_has_its_ends_on_opposite_corners():
    name = CRYSTAL.partition(":")[2]
    assert "its other end on pad 3" in wrong_order(_pins("12"), name)
    assert wrong_order(_pins("1234"), name) is None
    assert wrong_order({"1": "1", "3": "3"}, name) is None
    assert wrong_order(_pins("12"), "Crystal_SMD_5032-2Pin_5.0x3.2mm") is None


@pytest.mark.parametrize(
    ("symbol", "names", "footprint", "codes"),
    [
        ("Mine:NPN", "EBC", SOT_23, ["wrong-pin-order"]),
        ("Mine:2N3906", "EBC", SOT_23, ["wrong-pin-order"]),
        ("Mine:NPN", "BEC", SOT_23, []),
        ("Mine:NPN", "EBC", "Mine:SOT-23", []),
        ("Mine:Crystal", "12", CRYSTAL, ["wrong-pin-order"]),
        ("Mine:Crystal", "1234", CRYSTAL, []),
    ],
)
def test_audit_says_that_a_symbol_is_for_another_package(
    workspace, symbol, names, footprint, codes
):
    drawn = "".join(
        f'(pin passive line (name "{name}") (number "{number}"))'
        for number, name in _pins(names).items()
    )
    name = symbol.partition(":")[2]
    numbers = "1234" if "Crystal" in name else "123"
    pads = "".join(
        f'(pad "{number}" smd rect (at {number} 0) (size 0.5 0.5))' for number in numbers
    )
    workspace.board.write_text(
        f"""(kicad_pcb (version 20241229) (footprint "{footprint}"
        (property "Reference" "Q1") {pads}))"""
    )
    workspace.root.write_text(
        f"""(kicad_sch (version 20250114)
        (lib_symbols (symbol "{symbol}" (symbol "{name}_1_1" {drawn})))
        (symbol (lib_id "{symbol}") (unit 1) (property "Reference" "Q1")
          (property "Value" "{name}") (property "Footprint" "{footprint}")))"""
    )
    report = audit_project(workspace.root)
    found = [*report.findings, *report.questions]
    assert [item.code for item in found if item.code != "pad-without-pin"] == codes
    helps = any(item.message.endswith("KiCad's Q_NPN_BEC fits") for item in found)
    assert helps == (bool(codes) and name == "NPN")

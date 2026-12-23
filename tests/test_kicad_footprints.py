"""The pad comparison, on the footprints that KiCad ships.

These pairs hold the limits in ``core.pads`` and ``core.overlay`` in place. Without KiCad
they are skipped, unless ``KT_TEST_KICAD`` says that it has to be there.
"""

import os
from pathlib import Path

import pytest

from kicad_terrarium.core.overlay import compare_pads
from kicad_terrarium.core.pads import read_pads

FOLDERS = (
    Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints"),
    Path("/usr/share/kicad/footprints"),
)
SOT = "Package_TO_SOT_SMD"
QFN = "Package_DFN_QFN:QFN-24-1EP"
INTERCHANGEABLE = [
    (f"{SOT}:SOT-23-5", f"{SOT}:TSOT-23-5"),
    (f"{SOT}:SOT-23-5_HandSoldering", f"{SOT}:SOT-23-5"),
    (f"{SOT}:SOT-223-3_TabPin2", f"{SOT}:SOT-223"),
    ("Package_QFP:LQFP-48_7x7mm_P0.5mm", "Package_QFP:TQFP-48_7x7mm_P0.5mm"),
    ("Package_SO:SO-8_3.9x4.9mm_P1.27mm", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"),
    (f"{QFN}_4x4mm_P0.5mm_EP2.6x2.6mm_ThermalVias", f"{QFN}_4x4mm_P0.5mm_EP2.6x2.6mm"),
    ("Package_DIP:DIP-8_W7.62mm_Socket_LongPads", "Package_DIP:DIP-8_W7.62mm"),
    ("Resistor_SMD:R_0603_1608Metric", "LED_SMD:LED_0603_1608Metric"),
]
EASILY_CONFUSED = [
    (f"{SOT}:SOT-23-6", f"{SOT}:SOT-23-5"),
    (f"{SOT}:SOT-23-5", f"{SOT}:SOT-353_SC-70-5"),
    (f"{SOT}:SOT-23", f"{SOT}:SOT-323_SC-70"),
    (f"{SOT}:SOT-223-3_TabPin2", f"{SOT}:SOT-89-3"),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm"),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Package_SO:MSOP-8_3x3mm_P0.65mm"),
    ("Package_SO:SOIC-16_3.9x9.9mm_P1.27mm", "Package_SO:SOIC-16W_7.5x10.3mm_P1.27mm"),
    ("Package_SO:MSOP-8_3x3mm_P0.65mm", "Package_SO:TSSOP-8_4.4x3mm_P0.65mm"),
    (f"{QFN}_4x4mm_P0.5mm_EP2.6x2.6mm", f"{QFN}_5x5mm_P0.65mm_EP3.2x3.2mm"),
    ("Package_QFP:LQFP-64_10x10mm_P0.5mm", "Package_QFP:LQFP-64_7x7mm_P0.4mm"),
    ("Package_DIP:DIP-8_W7.62mm", "Package_DIP:DIP-8_W10.16mm"),
    ("Package_TO_SOT_THT:TO-92_Inline", "Package_TO_SOT_THT:TO-92L_Inline_Wide"),
    ("Resistor_SMD:R_0805_2012Metric", "Resistor_SMD:R_1206_3216Metric"),
    ("Diode_SMD:D_SOD-123", "Diode_SMD:D_SOD-323"),
    (
        "Connector_PinHeader_2.54mm:PinHeader_1x10_P2.54mm_Vertical",
        "Connector_JST:JST_XH_B10B-XH-A_1x10_P2.50mm_Vertical",
    ),
]


@pytest.fixture(scope="module")
def kicad():
    folder = next((folder for folder in FOLDERS if folder.is_dir()), None)
    if folder is None:
        assert not os.environ.get("KT_TEST_KICAD"), "KiCad is required, but has no footprints"
        pytest.skip("KiCad's footprints are not installed")

    def pads(name):
        library, footprint = name.split(":")
        return read_pads((folder / f"{library}.pretty/{footprint}.kicad_mod").read_text())

    pads.folder = folder
    return pads


@pytest.mark.parametrize(("one", "other"), INTERCHANGEABLE)
def test_drawings_of_one_package_fit_each_other(kicad, one, other):
    assert not compare_pads(kicad(one), kicad(other))
    assert not compare_pads(kicad(other), kicad(one))


@pytest.mark.parametrize(("one", "other"), EASILY_CONFUSED)
def test_packages_that_people_confuse_are_told_apart(kicad, one, other):
    assert compare_pads(kicad(one), kicad(other)).wrong
    assert compare_pads(kicad(other), kicad(one)).wrong


def test_a_middle_lead_that_may_be_cut_off_is_worth_a_look(kicad):
    without, with_lead = kicad(f"{SOT}:TO-252-2"), kicad(f"{SOT}:TO-252-3_TabPin2")
    assert not compare_pads(with_lead, without)
    found = compare_pads(without, with_lead)
    assert (found.wrong, found.bare) == (0, ("2",))


def test_every_kind_of_footprint_fits_itself_when_it_is_turned(kicad):
    files = sorted(kicad.folder.glob("*.pretty/*.kicad_mod"))[::60]
    assert len(files) > 100
    for file in files:
        pads = read_pads(file.read_text(encoding="utf-8"))
        assert not compare_pads([pad.turned() for pad in pads], pads), file.stem

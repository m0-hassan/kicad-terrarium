"""Parts that somebody changed in KiCad's own libraries, which nobody else has.

KiCad's real resistor stands for all parts, so this also checks the lists that come with kt.
"""

import json
import os

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.companions import State
from kicad_terrarium.core.fingerprints import symbol_fingerprint
from kicad_terrarium.core.library import find_symbol_sources
from kicad_terrarium.core.models import Level
from kicad_terrarium.core.stock import StockLibraries
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal, plan_sprout

FOOTPRINT = "R_0603_1608Metric"
UPPER, LOWER = "(at 0 3.81 270)", "(at 0 -3.81 90)"
PIN = '(pin passive line {} (length 1.27) (name "") (number "{}"))'
KICADS = f'(symbol "R" (symbol "R_1_1" {PIN.format(UPPER, 1)} {PIN.format(LOWER, 2)}))'
CHANGED = f'(symbol "R" (symbol "R_1_1" {PIN.format(LOWER, 1)} {PIN.format(UPPER, 2)}))'
PAD = '(pad "{}" smd roundrect (at {} 0) (size {} 0.95) (layers "F.Cu" "F.Mask" "F.Paste"))'
KICADS_PADS = PAD.format(1, -0.825, 0.8) + PAD.format(2, 0.825, 0.8)
CHANGED_PADS = PAD.format(1, -0.825, 1.2) + PAD.format(2, 0.825, 1.2)
INSTALLED = 1_778_700_000


def _install(folder):
    """Give every file the time of the installation. Whatever is written later is newer."""
    for path in folder.rglob("*"):
        os.utime(path, (INSTALLED, INSTALLED))


@pytest.fixture
def kicad(workspace, monkeypatch):
    """A project with KiCad's own resistor, on a computer with an untouched KiCad."""
    share = workspace.machine / "share"
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(share))
    workspace.share = share
    workspace.symbols = workspace.library(share / "symbols/Device.kicad_sym", KICADS)
    workspace.footprints = share / "footprints/Resistor_SMD.pretty"
    workspace.footprint(workspace.footprints, FOOTPRINT, KICADS_PADS)
    for name in ("Connector", "Timer"):
        workspace.library(share / f"symbols/{name}.kicad_sym", "Part")
        workspace.footprint(share / f"footprints/{name}.pretty", "Part")
    _install(share)
    for kind, library in (("sym", "Device.kicad_sym"), ("fp", "Resistor_SMD.pretty")):
        folder = "SYMBOL" if kind == "sym" else "FOOTPRINT"
        row = (library.partition(".")[0], f"${{KICAD10_{folder}_DIR}}/{library}", "")
        workspace.table(row, kind=kind, where="machine")
    _draw(workspace, KICADS)
    return workspace


def _draw(workspace, symbol, library="Device", version="20260306"):
    """The resistor on the sheet, with the sheet's own copy of this symbol."""
    copy = symbol.replace('(symbol "R"', f'(symbol "{library}:R"', 1)
    workspace.root.write_text(
        f'(kicad_sch (version {version}) (lib_symbols {copy}) (symbol (lib_id "{library}:R")'
        ' (property "Reference" "R1") (property "Value" "R")'
        f' (property "Footprint" "Resistor_SMD:{FOOTPRINT}")))'
    )


def test_a_copy_of_kicads_libraries_somewhere_else_is_no_fault(kicad):
    """Some people get KiCad's libraries with git. What counts is that the parts are the same."""
    library = kicad.library(kicad.machine / "kicad-symbols/Device.kicad_sym", KICADS)
    folder = kicad.machine / "kicad-footprints/Resistor_SMD.pretty"
    module = kicad.footprint(folder, FOOTPRINT, KICADS_PADS)
    kicad.table(("Device", library, ""), where="machine")
    kicad.table(("Resistor_SMD", folder, ""), kind="fp", where="machine")
    assert audit_project(kicad.root).findings == []
    kicad.library(library, CHANGED)
    kicad.footprint(folder, module.stem, CHANGED_PADS)
    codes = [finding.code for finding in audit_project(kicad.root).findings]
    assert codes[:2] == ["external-footprint-library", "external-symbol-library"]


def _place(workspace, *copies, head='(layer "F.Cu") (at 10 20)'):
    """A board on which the footprint has these pads, once for each copy."""
    name = f"Resistor_SMD:{FOOTPRINT}"
    placed = [f'(footprint "{name}" {head} (property "Reference" "R1") {pads})' for pads in copies]
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {' '.join(placed)})")


def test_a_footprint_that_was_changed_in_kicads_folder_comes_along(kicad):
    part = f'(symbol "A" (property "Footprint" "Resistor_SMD:{FOOTPRINT}"))'
    library = kicad.library(kicad.machine / "lib/Parts.kicad_sym", part)
    vault = kicad.machine / "vault"
    vault.mkdir()
    [source] = find_symbol_sources(library, "A")
    assert plan_sprout(source, vault).footprints[0].state is State.KICADS

    kicad.footprint(kicad.footprints, FOOTPRINT, CHANGED_PADS)
    result = plan_sprout(source, vault)
    result.plan.apply()
    assert result.footprints[0].name == f"Parts:{FOOTPRINT}"
    assert CHANGED_PADS in (vault / f"Parts.pretty/{FOOTPRINT}.kicad_mod").read_text()


def _found(workspace, level=Level.PORTABLE):
    findings = audit_project(workspace.root, level).findings
    return [item for item in findings if item.code == "edited-kicad-part"]


def _sealed(workspace, level=Level.PORTABLE):
    """What is left out, and the parts that kept their library from being left out."""
    result = plan_seal(workspace.root, level)
    names = [name for libraries in result.left_out.values() for name in libraries]
    return names, [name for item in result.libraries for name in item.edited]


def _is_left_alone(workspace):
    return _sealed(workspace) == (["Device", "Resistor_SMD"], []) and not _found(workspace)


def test_an_untouched_kicad_is_left_alone(kicad):
    assert _is_left_alone(kicad)


def test_a_symbol_that_was_changed_here_comes_into_the_project(kicad):
    kicad.library(kicad.symbols, CHANGED)
    _draw(kicad, CHANGED)
    [finding] = _found(kicad)
    assert (finding.level, finding.path) == ("error", kicad.symbols)
    assert finding.message.startswith("Device:R was changed in KiCad's own library on this")
    assert "no release up to 10.0.9 has these pins" in finding.message
    assert _found(kicad, Level.SEALED) == [] and _sealed(kicad, Level.SEALED) == ([], [])
    assert _sealed(kicad) == (["Resistor_SMD"], ["R"])
    plan_seal(kicad.root).plan.apply()
    assert CHANGED in (kicad.project / "library/terrarium/Device.kicad_sym").read_text()
    assert _found(kicad) == [] and _sealed(kicad) == (["Resistor_SMD"], [])
    assert verify_project(kicad.root).diagnostics == []


def test_a_footprint_that_was_changed_here_comes_into_the_project(kicad):
    module = kicad.footprint(kicad.footprints, FOOTPRINT, CHANGED_PADS)
    [finding] = _found(kicad)
    assert "no release up to 10.0.9 has these pads" in finding.message
    assert finding.path == kicad.footprints
    assert _sealed(kicad) == (["Device"], [FOOTPRINT])
    plan_seal(kicad.root).plan.apply()
    copy = kicad.project / f"library/terrarium/footprints/Resistor_SMD.pretty/{FOOTPRINT}.kicad_mod"
    assert copy.read_bytes() == module.read_bytes()
    assert _found(kicad) == [] and verify_project(kicad.root).diagnostics == []


@pytest.mark.parametrize("rewrite", ["saved again", "other text", "another part"])
def test_a_library_that_was_only_saved_later_is_left_alone(kicad, rewrite):
    symbols = {
        "saved again": [KICADS.replace("3.81", "3.8100")],
        "other text": [KICADS.replace('"R_1_1"', '"R_1_1" (text "mine")')],
        "another part": [KICADS, CHANGED.replace('"R', '"C')],
    }
    kicad.library(kicad.symbols, *symbols[rewrite])
    kicad.footprint(kicad.footprints, FOOTPRINT, f'(descr "mine") {KICADS_PADS}')
    kicad.footprint(kicad.footprints, "R_0402_1005Metric", CHANGED_PADS)
    assert _is_left_alone(kicad)


def test_a_kicad_that_is_newer_than_the_list_is_not_called_changed(kicad):
    kicad.library(kicad.symbols, CHANGED)
    kicad.footprint(kicad.footprints, FOOTPRINT, CHANGED_PADS)
    _draw(kicad, CHANGED)
    _install(kicad.share)
    assert _is_left_alone(kicad)


def test_a_project_that_still_uses_kicads_version_is_left_alone(kicad):
    kicad.library(kicad.symbols, CHANGED)
    kicad.footprint(kicad.footprints, FOOTPRINT, CHANGED_PADS)
    turned = KICADS_PADS.replace(" 0)", " 0 180)").replace("F.", "B.")
    _place(kicad, turned, head='(layer "B.Cu") (at 10 20 180)')
    assert _is_left_alone(kicad)
    _place(kicad, KICADS_PADS, CHANGED_PADS)
    assert _sealed(kicad) == (["Device"], [FOOTPRINT]) and len(_found(kicad)) == 1
    _draw(kicad, CHANGED)
    assert _sealed(kicad) == ([], ["R", FOOTPRINT]) and len(_found(kicad)) == 2


def test_a_footprint_that_is_only_on_the_board_counts_too(kicad):
    kicad.footprint(kicad.footprints, FOOTPRINT, CHANGED_PADS)
    kicad.root.write_text("(kicad_sch (version 20260306))")
    _place(kicad, CHANGED_PADS)
    assert _sealed(kicad) == ([], [FOOTPRINT]) and len(_found(kicad)) == 1


def test_a_part_that_was_added_here_is_not_called_changed(kicad):
    kicad.library(kicad.symbols, KICADS, CHANGED.replace('"R', '"Homemade'))
    copy = CHANGED.replace('(symbol "R"', '(symbol "Device:Homemade"').replace('"R_', '"Homemade_')
    kicad.root.write_text(
        f'(kicad_sch (version 20260306) (lib_symbols {copy}) (symbol (lib_id "Device:Homemade")))'
    )
    assert _sealed(kicad) == ([], []) and _found(kicad) == []


def test_a_change_to_the_parent_changes_the_derived_symbol(kicad):
    folder = kicad.share / "symbols/Device.kicad_symdir"
    for library in (kicad.share / "symbols").glob("*.kicad_sym"):
        library.unlink()
    parent = kicad.library(folder / "Base.kicad_sym", KICADS.replace('"R', '"Base'))
    kicad.library(folder / "R.kicad_sym", '(symbol "R" (extends "Base"))')
    kicad.library(folder / "C.kicad_sym", "C")
    kicad.table(("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_symdir", ""), where="machine")
    _install(kicad.share)
    _draw(kicad, CHANGED)
    kicad.library(folder / "C.kicad_sym", CHANGED.replace('"R', '"C'))
    assert _is_left_alone(kicad)
    kicad.library(parent, CHANGED.replace('"R', '"Base'))
    assert _sealed(kicad) == (["Resistor_SMD"], ["R"]) and len(_found(kicad)) == 1


@pytest.mark.parametrize("here", ["damaged", "part deleted", "switched off", "another name"])
def test_a_change_that_the_project_can_not_have_is_left_alone(kicad, here):
    kicad.library(kicad.symbols, CHANGED)
    _draw(kicad, CHANGED)
    if here == "damaged":
        kicad.symbols.write_text("(kicad_symbol_lib")
    elif here == "part deleted":
        kicad.library(kicad.symbols, "C")
    elif here == "switched off":
        row = ("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", "(disabled)")
        kicad.table(row, where="machine")
    else:
        kicad.library(kicad.symbols, CHANGED.replace('"R', '"Homemade'))
    assert _is_left_alone(kicad)


def test_the_name_in_the_project_may_be_another_one(kicad):
    kicad.library(kicad.symbols, CHANGED)
    kicad.table(("Parts", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", ""))
    _draw(kicad, CHANGED, library="Parts")
    [finding] = _found(kicad)
    assert finding.message.startswith("Parts:R was changed")
    assert _sealed(kicad) == (["Resistor_SMD"], ["R"])
    _draw(kicad, KICADS, library="Parts")
    assert _found(kicad) == [] and _sealed(kicad) == (["Parts", "Resistor_SMD"], [])


def test_the_list_of_the_installed_kicad_counts_too(kicad, monkeypatch):
    kicad.library(kicad.symbols, CHANGED)
    _draw(kicad, CHANGED)
    assert len(_found(kicad)) == 1
    listed = {
        "steady": {"Device": ["R"]},
        "changed": {},
        "fingerprints": {"Device": symbol_fingerprint([CHANGED])},
        "other_fingerprints": {},
    }
    newer = StockLibraries(("11.0.0",), {"symbols": listed, "footprints": listed})
    monkeypatch.setattr("kicad_terrarium.core.installed.stock_libraries", lambda _kicad: newer)
    assert _is_left_alone(kicad)


def test_seal_says_why_it_copies_the_library(kicad):
    kicad.library(kicad.symbols, CHANGED)
    kicad.footprint(kicad.footprints, FOOTPRINT, CHANGED_PADS)
    _draw(kicad, CHANGED)
    command = ["seal", str(kicad.root), "--dry-run"]
    text = CliRunner().invoke(app, command).stdout
    title = "changed in KiCad's own library here, so others have different ones"
    told = text.partition(f"{title}\n")[2].splitlines()
    assert told[0].split() == ["Device", "R"] and told[1].endswith(f" {FOOTPRINT}")
    data = json.loads(CliRunner().invoke(app, [*command, "--json"]).stdout)
    assert [item["edited"] for item in data["libraries"]] == [["R"], [FOOTPRINT]]

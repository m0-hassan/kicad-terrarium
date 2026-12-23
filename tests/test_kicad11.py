"""Small projects saved by KiCad 11.0.0-rc1, one of them with a pin map."""

import re
import shutil
from pathlib import Path

import pytest

from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import WorkflowError, plan_seal

SAVED = Path(__file__).parent / "fixtures/kicad11"


def _files(folder):
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@pytest.fixture
def saved(tmp_path):
    def copy(name):
        shutil.copytree(SAVED / name, tmp_path / name)
        return tmp_path / name / "project/board.kicad_sch"

    return copy


def test_every_file_is_in_the_newest_format():
    versions = {
        (path.suffix, int(re.search(r"\(version (\d+)\)", path.read_text())[1]))
        for path in SAVED.rglob("*.kicad_*")
        if path.is_file() and path.suffix != ".kicad_pro"
    }
    assert versions == {
        (".kicad_sch", 20261130),
        (".kicad_sym", 20261130),
        (".kicad_pcb", 20261031),
        (".kicad_mod", 20261031),
    }


def test_a_project_saved_by_kicad_11_can_be_sealed(saved):
    root = saved("plain")
    assert not verify_project(root).ok
    plan_seal(root).plan.apply()
    shutil.rmtree(root.parents[1] / "parts")
    assert verify_project(root).diagnostics == []
    assert audit_project(root).findings == []
    assert plan_seal(root).plan.changes == []


def test_a_pin_map_saved_by_kicad_11_is_refused_and_named(saved):
    root = saved("mapped")
    before = _files(root.parents[1])
    with pytest.raises(WorkflowError, match="KiCad 11 pin map"):
        plan_seal(root)
    assert _files(root.parents[1]) == before
    found = [item for item in audit_project(root).findings if item.code == "pin-map-not-checked"]
    assert len(found) == 2


def test_a_lost_symbol_can_be_taken_from_the_sheet_but_a_footprint_not_from_the_board(saved):
    root = saved("plain")
    parts = root.parents[1] / "parts"
    (parts / "Parts.kicad_sym").unlink()
    footprints = shutil.move(parts / "Parts.pretty", parts / "moved")
    before = _files(root.parents[1])
    with pytest.raises(WorkflowError, match=r"a board of KiCad 11 yet\. In KiCad, save the foot"):
        plan_seal(root)
    assert _files(root.parents[1]) == before
    shutil.move(footprints, parts / "Parts.pretty")
    symbols, footprints = plan_seal(root).libraries
    assert (symbols.recovered, footprints.recovered) == (("Parts:R",), ())
    plan_seal(root).plan.apply()
    assert verify_project(root).diagnostics == []
    assert plan_seal(root).plan.changes == []

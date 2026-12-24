from pathlib import Path

import pytest

from kicad_terrarium.core.discover import (
    find_lib_ids,
    parts_by_field,
    placed_symbols,
    reassign_footprints,
    sheet_files,
)
from kicad_terrarium.core.models import by_library

SHEET = """(kicad_sch
  (lib_symbols (symbol "Device:C" (property "Footprint" "") (pin (number "1"))))
  (symbol (lib_id "Device:C")
    (property "Reference" "C1") (property "Value" "100nF") (property "Footprint" ""))
  (symbol (lib_id "Device:L")
    (property "Reference" "L1") (property "Value" "15uH") (property "Footprint" "Mine:L")))
"""


def test_find_lib_ids_extracts_each_reference():
    text = '(kicad_sch (symbol (lib_id "Device:R")) (symbol (lib_id "Device:C")))'
    assert find_lib_ids(text) == ["Device:R", "Device:C"]


def test_only_placements_count_as_parts_and_not_the_copies_of_their_symbols():
    parts = [(str(part.symbol_id), part.reference, part.value) for part in placed_symbols(SHEET)]
    assert parts == [("Device:C", "C1", "100nF"), ("Device:L", "L1", "15uH")]
    assert [part.footprint for part in placed_symbols(SHEET)] == ["", "Mine:L"]


def test_a_new_footprint_changes_that_placement_and_nothing_else():
    chosen = {"C1": "Mine:C", "L1": "Mine:L"}
    text, applied = reassign_footprints(SHEET, lambda part: chosen.get(part.reference))
    assert applied == [("C1", "Mine:C")]
    head, tail = SHEET.split('"100nF") (property "Footprint" "")')
    assert text == f'{head}"100nF") (property "Footprint" "Mine:C"){tail}'


def test_used_parts_are_grouped_by_their_library():
    ids = ["my-parts:C", "my-parts:R", "Device:X", "my-parts:C"]
    assert list(by_library(ids).items()) == [("Device", {"X"}), ("my-parts", {"C", "R"})]


def test_sheet_files_only_reads_hierarchical_sheet_properties():
    text = """(kicad_sch
      (symbol (property "Sheetfile" "not-a-sheet.kicad_sch"))
      (sheet (property "Sheetfile" "real-sheet.kicad_sch")))"""
    assert sheet_files(text) == ["real-sheet.kicad_sch"]


SHARED = """(kicad_sch (lib_symbols)
  (symbol (lib_id "Device:R") (property "Reference" "R9") (property "Footprint" "Lib:R")
    (instances
      (project "old" (path "/a/s" (reference "R9") (unit 1)))
      (project "new" (path "/b/s" (reference "R1") (unit 1)) (path "/b/t" (reference "R2"))))))
"""


@pytest.mark.parametrize(
    ("places", "name"),
    [
        ((), "R9"),
        (["/a/s"], "R9"),
        (["/b/t"], "R2"),
        (["/b/s", "/b/t"], "R1"),
        (["/a/s", "/b/s"], "R9"),
        (["/c/s"], "R9"),
    ],
)
def test_a_part_has_the_name_that_this_project_gives_it(places, name):
    """Its field has the name from the last project that somebody opened."""
    assert placed_symbols(SHARED, places)[0].reference == name
    later = SHARED.replace('"Reference" "R9"', '"Reference" "R2"')
    assert placed_symbols(later, ["/b/s", "/b/t"])[0].reference == "R2"
    sheet = Path("s.kicad_sch")
    assert parts_by_field({sheet: SHARED}, "footprint", {sheet: places}) == {"Lib:R": [name]}

from pathlib import Path

import pytest

from kicad_terrarium.core.discover import (
    doubled_references,
    find_lib_ids,
    parts_by_field,
    placed_symbols,
    reassign_footprints,
    sheet_files,
)
from kicad_terrarium.core.models import by_library

SHEET = """(kicad_sch
  (lib_symbols (symbol "Device:C" (property "Footprint" "") (pin passive line (number "1"))))
  (symbol (lib_id "Device:C")
    (property "Reference" "C1") (property "Value" "100nF") (property "Footprint" ""))
  (symbol (lib_id "Device:L")
    (property "Reference" "L1") (property "Value" "15uH") (property "Footprint" "Mine:L")))
"""


def test_find_lib_ids_extracts_each_reference():
    text = (
        '(kicad_sch (version 20250114) (symbol (lib_id "Device:R")) (symbol (lib_id "Device:C")))'
    )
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
      (sheet (property "Sheetname" "S") (property "Sheetfile" "real-sheet.kicad_sch")))"""
    assert sheet_files(text) == ["real-sheet.kicad_sch"]


SHARED = """(kicad_sch (version 20250114) (lib_symbols)
  (symbol (lib_id "Device:R") (property "Reference" "R9") (property "Footprint" "Lib:R")
    (instances
      (project "old" (path "/a/s" (reference "R9") (unit 1)))
      (project "new" (path "/b/s" (reference "R1") (unit 1)) (path "/b/t" (reference "R2"))))))
"""


@pytest.mark.parametrize(
    ("places", "names"),
    [
        ((), ["R9"]),
        (["/a/s"], ["R9"]),
        (["/b/t"], ["R2"]),
        (["/b/s", "/b/t"], ["R1", "R2"]),
        (["/b/s", "/a/s"], ["R9", "R1"]),
        (["/c/s"], ["R9"]),
    ],
)
def test_a_part_has_the_names_that_this_project_gives_it(places, names):
    """Its field has the name from the last project that somebody opened. That one comes first."""
    assert [part.reference for part in placed_symbols(SHARED, places)] == names
    sheet = Path("s.kicad_sch")
    found = {"Lib:R": sorted(names)}
    assert parts_by_field({sheet: SHARED}, "footprint", {sheet: places}) == found


def test_two_uses_of_a_sheet_can_share_the_units_of_one_part():
    used = SHARED.replace('(reference "R2")', '(reference "R1") (unit 2)')
    parts = placed_symbols(used, ["/b/s", "/b/t"])
    assert [(part.reference, part.unit) for part in parts] == [("R1", 1), ("R1", 2)]


def test_a_new_footprint_is_for_every_use_of_the_sheet():
    text, applied = reassign_footprints(SHARED, lambda _part: "Lib:S", ["/b/s", "/b/t"])
    assert applied == [("R1", "Lib:S"), ("R2", "Lib:S")]
    assert text == SHARED.replace("Lib:R", "Lib:S")


def test_parts_that_share_a_reference_are_counted_but_not_the_units_of_one_part():
    def placed(reference, unit, *places):
        paths = "".join(
            f'(path "{place}" (reference "{name}") (unit {unit}))' for place, name in places
        )
        return (
            f'(symbol (lib_id "Lib:X") (unit {unit}) (property "Reference" "{reference}")'
            f' (instances (project "p" {paths})))'
        )

    root, child = Path("root.kicad_sch"), Path("child.kicad_sch")
    sheets = {
        root: "(kicad_sch (version 20250114) {})".format(
            " ".join(
                (
                    placed("U1", 1, ("/a", "U1")),
                    placed("U1", 2, ("/a", "U1")),
                    placed("R1", 1, ("/a", "R1")),
                    placed("#PWR1", 1, ("/a", "#PWR1")),
                    placed("#PWR1", 1, ("/a", "#PWR1")),
                    placed("R9", 1),
                    placed("R9", 1),
                    placed("C1", 1, ("/other", "C1")),
                    placed("C1", 1, ("/a", "C1")),
                )
            )
        ),
        child: "(kicad_sch (version 20250114) {})".format(
            placed("R1", 1, ("/a/s", "R1"), ("/a/t", "R1"), ("/a/u", "R2"))
        ),
    }
    places = {root: ["/a"], child: ["/a/s", "/a/t", "/a/u"]}
    assert doubled_references(sheets, places) == {"R1": 3, "R9": 2, "C1": 2}

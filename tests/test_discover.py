from kicad_terrarium.core.discover import find_lib_ids, sheet_files
from kicad_terrarium.core.models import by_library


def test_find_lib_ids_extracts_each_reference():
    text = '(kicad_sch (symbol (lib_id "Device:R")) (symbol (lib_id "Device:C")))'
    assert find_lib_ids(text) == ["Device:R", "Device:C"]


def test_used_parts_are_grouped_by_their_library():
    ids = ["my-parts:C", "my-parts:R", "Device:X", "my-parts:C"]
    assert list(by_library(ids).items()) == [("Device", {"X"}), ("my-parts", {"C", "R"})]


def test_sheet_files_only_reads_hierarchical_sheet_properties():
    text = """(kicad_sch
      (symbol (property "Sheetfile" "not-a-sheet.kicad_sch"))
      (sheet (property "Sheetfile" "real-sheet.kicad_sch")))"""
    assert sheet_files(text) == ["real-sheet.kicad_sch"]

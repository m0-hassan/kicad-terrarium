import pytest

from kicad_terrarium.core.tables import (
    NewRow,
    parse_library_entries,
    portable_project_uri,
    remove_rows,
    set_rows,
    validate_library_nickname,
)

SYM, FP = "sym-lib-table", "fp-lib-table"


def _names(text: str) -> set[str]:
    return {entry.nickname for entry in parse_library_entries(text, SYM)}


def test_parser_handles_compact_and_spaced_table_fields():
    for entry in (
        '(lib (name "a")(type "KiCad")(uri "/tmp/a.kicad_sym")(options ""))',
        '(lib (name "a") (type "KiCad") (uri "/tmp/a.kicad_sym") (options ""))',
    ):
        [parsed] = parse_library_entries(f"(sym_lib_table {entry})", SYM)
        assert (parsed.nickname, parsed.library_type, parsed.uri) == (
            "a",
            "KiCad",
            "/tmp/a.kicad_sym",
        )


def test_only_the_named_rows_are_removed():
    table = """(sym_lib_table
  (lib (name "Device")(type "KiCad")(uri "/tmp/Device.kicad_sym"))
  (lib (name "power")(type "KiCad")(uri "/tmp/power.kicad_sym"))
  (lib (name "my-parts")(type "KiCad")(uri "/tmp/my-parts.kicad_sym")))"""
    out = remove_rows(table, SYM, ["my-parts"])
    assert _names(out) == {"Device", "power"}
    assert out.startswith("(sym_lib_table") and out.rstrip().endswith(")")


def test_remove_handles_multiline_and_single_line_entries():
    table = """(sym_lib_table
  (lib
    (name "drop")
    (type "KiCad")
    (uri "/tmp/drop.kicad_sym"))
    (lib (name "keep")(type "KiCad")(uri "/tmp/keep.kicad_sym")))"""
    out = remove_rows(table, SYM, ["drop"])
    assert _names(out) == {"keep"}


def test_a_new_row_says_where_the_library_is_and_comes_from():
    uri = "${KIPRJMOD}/library/terrarium/Device.kicad_sym"
    description = "Managed by kicad-terrarium; mode=sealed; source=Device"
    out = set_rows(None, SYM, {"Terrarium__Device": NewRow(uri, description, hidden=True)})
    [entry] = parse_library_entries(out, SYM)
    assert (entry.nickname, entry.uri) == ("Terrarium__Device", uri)
    assert entry.description == description
    assert entry.hidden and entry.enabled


def test_a_table_is_only_edited_as_the_kind_of_table_it_is():
    original = '(fp_lib_table (lib (name "Old")(type "KiCad")(uri "/tmp/old.pretty")))'
    row = NewRow("${KIPRJMOD}/library/terrarium/footprints/Parts.pretty")
    output = set_rows(remove_rows(original, FP, ["Old"]), FP, {"Terrarium__Parts": row})
    [entry] = parse_library_entries(output, FP)
    assert entry.nickname == "Terrarium__Parts"
    with pytest.raises(ValueError, match="it is a fp_lib_table, not a sym_lib_table"):
        set_rows(original, SYM, {"Terrarium__Parts": row})


def test_portable_project_uri_rejects_machine_specific_locations():
    assert portable_project_uri("${KIPRJMOD}/parts/custom.kicad_sym")
    assert not portable_project_uri("parts/custom.kicad_sym")
    assert not portable_project_uri("${MY_LIBS}/custom.kicad_sym")
    assert not portable_project_uri("/Users/me/custom.kicad_sym")
    assert not portable_project_uri(r"C:\\Users\\me\\custom.kicad_sym")


def test_generated_library_names_are_portable_to_windows():
    for name in ("CON", "bad.", "bad?name", "bad/name"):
        with pytest.raises(ValueError, match="no library can be called"):
            validate_library_nickname(name)


def test_a_row_without_a_uri_is_read_as_an_empty_one_like_in_kicad():
    [entry] = parse_library_entries('(sym_lib_table (lib (name "Foo")(type "KiCad")))', SYM)
    assert (entry.nickname, entry.uri) == ("Foo", "")


def test_a_row_that_already_matches_stays_where_it_is():
    rows = {
        "A": NewRow("${KIPRJMOD}/a.kicad_sym"),
        "B": NewRow("${KIPRJMOD}/b.kicad_sym", hidden=True),
    }
    text = set_rows(None, SYM, rows)
    assert set_rows(text, SYM, dict(reversed(rows.items()))) == text

    moved = set_rows(text, SYM, {"A": NewRow("${KIPRJMOD}/new.kicad_sym")})
    assert moved.count('(name "A")') == 1
    assert "a.kicad_sym" not in moved
    assert '(name "B")' in moved and "(hidden)" in moved

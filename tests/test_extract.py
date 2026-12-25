import re
from pathlib import Path

import pytest

from kicad_terrarium.core.extract import (
    FormatVersionError,
    InheritanceError,
    SymbolConflictError,
    SymbolDefinition,
    assemble_library,
    extends_closure,
    merge_symbols,
    pluck_symbols,
    symbol_blocks,
    symbol_definitions,
)
from kicad_terrarium.core.sexpr import SExprError

LIB = """(kicad_symbol_lib
\t(version 20251024)
\t(generator "kicad_symbol_editor")
\t(symbol "R"
\t\t(property "Description" "Resistor (generic)")
\t\t(property "Datasheet" "" (hide yes))
\t)
\t(symbol "R_US"
\t\t(extends "R")
\t)
\t(symbol "C"
\t\t(property "Description" "Capacitor")
\t)
)
"""


def _version_of(library):
    [version] = {item.version for item in symbol_definitions(library).values()}
    return version


def test_symbol_blocks_copies_byte_for_byte():
    blocks = symbol_blocks(LIB)
    assert set(blocks) == {"R", "R_US", "C"}
    assert blocks["R"] in LIB
    assert "(hide yes)" in blocks["R"]


def test_symbol_blocks_survives_parens_inside_strings():
    assert symbol_blocks(LIB)["R"].endswith("\t)")


def test_symbol_blocks_ignores_layout():
    lib = '(kicad_symbol_lib (version 20251024)\n\t(symbol "A"\n\t)\t(symbol "B"\n\t)\n)\n'
    assert set(symbol_blocks(lib)) == {"A", "B"}


def test_symbol_blocks_rejects_a_balanced_but_wrong_document():
    with pytest.raises(ValueError, match="kicad_symbol_lib"):
        symbol_blocks('(kicad_sch (version 20250114) (symbol "A"))')


def test_extends_closure_pulls_in_parents_first():
    ordered, missing = extends_closure({"R_US"}, symbol_blocks(LIB))
    assert ordered == ["R", "R_US"]
    assert missing == set()


def test_extends_closure_reports_missing_names():
    ordered, missing = extends_closure({"C", "Nope"}, symbol_blocks(LIB))
    assert ordered == ["C"]
    assert missing == {"Nope"}


def test_extends_closure_ignores_parent_like_text_in_a_property():
    blocks = symbol_blocks(
        "(kicad_symbol_lib (version 20251024) "
        '(symbol "A" (property "Description" "example (extends \\"NotAParent\\")")))'
    )
    assert extends_closure({"A"}, blocks) == (["A"], set())


def test_extends_closure_rejects_cycles():
    cyclic = {
        "A": '(symbol "A" (extends "B"))',
        "B": '(symbol "B" (extends "A"))',
    }
    with pytest.raises(InheritanceError, match="A -> B -> A"):
        extends_closure({"A"}, cyclic)


def _only(text: str, *names: str) -> dict[str, SymbolDefinition]:
    return pluck_symbols(symbol_definitions(text), set(names))[0]


def test_assemble_library_keeps_the_source_version():
    out = assemble_library(_only(LIB.replace("20251024", "20231120"), "C"))
    assert "(version 20231120)" in out and out.startswith("(kicad_symbol_lib")


def test_assemble_library_preserves_crlf_without_doubling_carriage_returns():
    source = LIB.replace("\n", "\r\n")
    out = assemble_library(_only(source, "R"))
    assert "\r\r\n" not in out
    assert symbol_blocks(source)["R"] in out
    assert out.count("\r\n") == out.count("\n")


def test_pluck_symbols_includes_parents():
    additions, missing = pluck_symbols(symbol_definitions(LIB), {"R_US"})
    assert list(additions) == ["R", "R_US"] and missing == set()


def test_merge_symbols_into_none_creates_library():
    out = merge_symbols(None, _only(LIB, "C"))
    assert out.startswith("(kicad_symbol_lib") and '(symbol "C"' in out


def test_merge_symbols_appends_without_touching_existing():
    base = merge_symbols(None, _only(LIB, "C"))
    merged = merge_symbols(base, _only(LIB, "R_US"))
    assert merged.startswith(base[: base.rindex(")")])
    assert list(symbol_blocks(merged)) == ["C", "R", "R_US"]


def test_merge_symbols_skips_duplicates():
    base = merge_symbols(None, _only(LIB, "C"))
    merged = merge_symbols(base, _only(LIB, "C"))
    assert merged == base


def test_merge_symbols_refuses_a_different_definition_of_the_same_name():
    base = merge_symbols(None, _only(LIB, "C"))
    changed = _only(LIB.replace('"Capacitor"', '"Something else"'), "C")
    with pytest.raises(SymbolConflictError, match="C"):
        merge_symbols(base, changed)


def _library(version: str, *symbols: str) -> str:
    return f"(kicad_symbol_lib\n\t(version {version})\n" + "\n".join(symbols) + "\n)\n"


PLAIN = '\t(symbol "Plain" (property "Value" "x"))'
BLANK_PIN = '\t(symbol "Blank" (symbol "Blank_1_1" (pin passive line (name "~") (number "1"))))'


def test_an_empty_library_takes_the_version_of_what_is_added():
    merged = merge_symbols(_library("20251024"), _only(_library("20231120", BLANK_PIN), "Blank"))
    assert _version_of(merged) == "20231120"


def test_a_harmless_older_symbol_moves_up_to_the_newer_version():
    base = _library("20231120", PLAIN)
    newer = _only(_library("20251024", PLAIN.replace("Plain", "New")), "New")
    merged = merge_symbols(base, newer)
    assert _version_of(merged) == "20251024"
    assert PLAIN in merged and '(symbol "New"' in merged


@pytest.mark.parametrize("old_is_destination", [True, False])
def test_a_symbol_that_would_change_meaning_is_not_moved_to_a_newer_version(old_is_destination):
    old, new = _library("20231120", BLANK_PIN), _library("20251024", PLAIN)
    base, source, name = (old, new, "Plain") if old_is_destination else (new, old, "Blank")
    with pytest.raises(FormatVersionError, match="kicad-cli sym upgrade"):
        merge_symbols(base, _only(source, name))


def test_an_older_symbol_from_a_sheet_comes_with_the_command_for_the_sheet():
    sheet = Path("/project/power.kicad_sch")
    old = SymbolDefinition(BLANK_PIN, "20241209", sheet)
    with pytest.raises(FormatVersionError, match=re.escape(f'kicad-cli sch upgrade "{sheet}"')):
        merge_symbols(_library("20251024", PLAIN), {"Blank": old})


def test_the_same_text_under_two_versions_can_be_two_different_symbols():
    [old] = _only(_library("20231120", BLANK_PIN), "Blank").values()
    [new] = _only(_library("20251024", BLANK_PIN), "Blank").values()
    assert not old.same_as(new) and not new.same_as(old)
    [old] = _only(_library("20231120", PLAIN), "Plain").values()
    [new] = _only(_library("20251024", PLAIN), "Plain").values()
    assert old.same_as(new)


def test_a_library_without_a_version_is_refused_because_kicad_refuses_it():
    newer = _only(_library("20261130", PLAIN.replace("Plain", "New")), "New")
    with pytest.raises(SExprError, match="has to start with its format version"):
        merge_symbols(f"(kicad_symbol_lib\n{PLAIN}\n)\n", newer)


def test_the_newer_version_replaces_only_the_number():
    base = f'( kicad_symbol_lib ( version  20231120 )(generator "x")\n{PLAIN}\n)\n'
    newer = _only(_library("20261130", PLAIN.replace("Plain", "New")), "New")
    merged = merge_symbols(base, newer)
    assert merged.startswith('( kicad_symbol_lib ( version  20261130 )(generator "x")')
    assert _version_of(merged) == "20261130"
    assert set(symbol_blocks(merged)) == {"Plain", "New"}

import pytest

from kicad_terrarium.core.audit import (
    audit_project,
    cache_symbol_pins,
    pin_numbers,
)
from kicad_terrarium.core.discover import placed_symbols
from kicad_terrarium.core.footprints import (
    is_embedded_model_path,
    is_stock_model_path,
)

SHEET = """(kicad_sch
\t(lib_symbols
\t\t(symbol "Comparator:TLV1872"
\t\t\t(symbol "TLV1872_1_1"
\t\t\t\t(pin (number "1")) (pin (number "10"))
\t\t\t)
\t\t)
\t)
\t(symbol
\t\t(lib_id "Comparator:TLV1872")
\t\t(property "Reference" "U1")
\t\t(property "Footprint" "Package_SO:SOIC-8")
\t)
)
"""


def test_placed_symbols_skips_cache_and_reads_properties():
    [symbol] = placed_symbols(SHEET)
    assert symbol.reference == "U1"
    assert str(symbol.symbol_id) == "Comparator:TLV1872"
    assert symbol.footprint == "Package_SO:SOIC-8"


def test_cache_symbol_pins_collects_numbers_across_units():
    assert cache_symbol_pins(SHEET) == {"Comparator:TLV1872": {"1": "", "10": ""}}


def test_a_pin_that_two_units_name_differently_keeps_both_names():
    pins = '(pin line (name "GND") (number "[1,2]")) (pin line (name "~") (number "3"))'
    other = '(pin line (name "VSS") (number "2")) (pin line (name "GND") (number "1"))'
    sheet = (
        f'(kicad_sch (lib_symbols (symbol "L:X" (symbol "X_1_1" {pins}) (symbol "X_2_1" {other}))))'
    )
    assert cache_symbol_pins(sheet) == {"L:X": {"1": "GND", "2": "GND/VSS", "3": ""}}


def test_only_models_below_kicads_own_folder_are_stock_models():
    assert is_stock_model_path("${KICAD10_3DMODEL_DIR}/b.wrl")
    for path in (
        "${KIPRJMOD}/library/3dmodels/a.step",
        "${KICAD_PERSONAL_MODELS}/custom.step",
        "/Users/someone/Downloads/c.step",
    ):
        assert not is_stock_model_path(path)
    assert is_embedded_model_path("kicad-embed://custom.step")


@pytest.mark.parametrize(
    ("written", "pads"),
    [
        ("7", {"7"}),
        ("[1,3-5]", {"1", "3", "4", "5"}),
        ("[A1-A3, B2]", {"A1", "A2", "A3", "B2"}),
        ("[1-99999]", {"1-99999"}),
        ("", set()),
    ],
)
def test_a_stacked_pin_stands_for_all_its_pads(written, pads):
    assert pin_numbers(written) == pads


def _part(workspace, *, cache, placed="Parts:R", extra="", body='(pad "1" smd) (pad "2" smd)'):
    library = workspace.project / "library"
    workspace.footprint(library / "Parts.pretty", "Pad", body)
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    pins = "".join(
        f'(symbol "{name}" (symbol "{name}_1_1" '
        + "".join(f'(pin passive line (number "{pin}"))' for pin in numbers)
        + "))"
        for name, numbers in cache.items()
    )
    workspace.root.write_text(
        f'(kicad_sch (lib_symbols {pins}) (symbol (lib_id "{placed}") {extra}'
        ' (property "Reference" "R1") (property "Footprint" "Parts:Pad")))'
    )


def _codes(workspace):
    return [item.code for item in audit_project(workspace.root).findings]


def test_a_placement_is_checked_against_the_definition_it_really_uses(workspace):
    cache = {"Parts:R": "12", "Parts:R_1": "123"}
    _part(workspace, cache=cache)
    assert _codes(workspace) == []
    _part(workspace, cache=cache, extra='(lib_name "Parts:R_1")')
    assert _codes(workspace) == ["pin-pad-mismatch"]


def test_text_that_looks_like_a_pad_is_not_a_pad(workspace):
    body = '(descr "was (pad 2 smd rect)") (pad "1" smd)'
    _part(workspace, cache={"Parts:R": "12"}, body=body)
    assert _codes(workspace) == ["pin-pad-mismatch"]


def test_a_pin_that_leads_nowhere_needs_no_pad(workspace):
    _part(workspace, cache={"Parts:R": "123"})
    assert _codes(workspace) == ["pin-pad-mismatch"]
    drawn, third = workspace.root.read_text(), '{} line (number "3")'
    unconnected = drawn.replace(third.format("passive"), third.format("no_connect"))
    workspace.root.write_text(unconnected)
    assert _codes(workspace) == []


def test_a_footprint_library_that_is_not_here_is_one_finding(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    placed = "".join(
        f'(symbol (lib_id "Parts:R") (property "Reference" "R{number}")'
        ' (property "Footprint" "Gone:Pad"))'
        for number in (10, 2, 3, 4)
    )
    drawn = workspace.root.read_text().rstrip().removesuffix(")")
    workspace.root.write_text(f"{drawn}{placed})")
    [finding] = audit_project(workspace.root).findings
    assert finding.code == "unknown-footprint-library"
    assert finding.message.startswith("R2, R3, R4 and 1 more: footprint library 'Gone' is")


def test_nested_projects_and_backups_are_not_orphaned_sheets(workspace):
    kicads_own = ("board-backups/old", "_autosave-x", "_restore_backup_2026-10-09T10-21-07/board")
    for name in (*kicads_own, "panel/panel", "stray"):
        sheet = workspace.project / f"{name}.kicad_sch"
        sheet.parent.mkdir(exist_ok=True)
        sheet.write_text("(kicad_sch)")
    (workspace.project / "panel/panel.kicad_pro").write_text("{}")
    [finding] = audit_project(workspace.root).findings
    assert finding.code == "orphaned-sheet" and finding.path.name == "stray.kicad_sch"
    assert finding.message == "sheet is not reachable from board.kicad_sch: stray.kicad_sch"

    (workspace.project / "old").mkdir()
    (workspace.project / "old/power.kicad_sch").write_text("(kicad_sch)")
    [finding] = audit_project(workspace.root).findings
    assert finding.path == workspace.root
    assert finding.message == (
        "2 sheets are not reachable from board.kicad_sch: stray.kicad_sch and old/power.kicad_sch"
    )


def test_an_unreadable_board_is_a_finding_rather_than_a_crash(workspace):
    workspace.board.write_text("(kicad_pcb")
    assert _codes(workspace) == ["invalid-board"]


def test_a_project_with_two_top_level_sheets_is_not_half_checked(workspace):
    workspace.sheet(path=workspace.project / "second.kicad_sch")
    (workspace.project / "board.kicad_pro").write_text(
        '{"schematic": {"top_level_sheets": '
        '[{"filename": "board.kicad_sch"}, {"filename": "second.kicad_sch"}]}}'
    )
    with pytest.raises(ValueError, match="2 top-level sheets"):
        audit_project(workspace.root)


@pytest.mark.parametrize("pins", ["12", "13"])
def test_a_part_with_a_pin_map_gets_no_verdict_on_its_pads(workspace, pins):
    _part(workspace, cache={"Parts:R": pins})
    plain = workspace.root.read_text()
    maps = '(pin_maps (pin_map "M" (entry "1" "2")))'
    override = '(pin_map_override (mode named_map) (map "M"))'
    for text in (
        plain.replace('(symbol "Parts:R" ', f'(symbol "Parts:R" {maps} '),
        plain.replace('(lib_id "Parts:R") ', f'(lib_id "Parts:R") {override} '),
    ):
        assert text != plain
        workspace.root.write_text(text)
        [finding] = audit_project(workspace.root).findings
        assert (finding.code, finding.level) == ("pin-map-not-checked", "warning")


def test_a_part_whose_default_footprint_stays_behind_is_pointed_out(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    placed = workspace.root.read_text()

    def with_default(value):
        text = placed.replace(
            '(symbol "Parts:R" ', f'(symbol "Parts:R" (property "Footprint" "{value}") '
        )
        assert text != placed
        workspace.root.write_text(text)
        return audit_project(workspace.root).findings

    for found in ("", "Parts:Pad", "Resistor_SMD:R_0603_1608Metric"):
        assert with_default(found) == []
    [finding] = with_default("Mine:Pad")
    assert (finding.code, finding.level) == ("lost-default-footprint", "warning")
    assert "choose" not in finding.message

    workspace.footprint(workspace.project / "library/Mine.pretty", "Pad")
    workspace.table(
        ("Parts", "${KIPRJMOD}/library/Parts.pretty", ""),
        ("Terrarium__Mine", "${KIPRJMOD}/library/Mine.pretty", ""),
        kind="fp",
    )
    [finding] = with_default("Mine:Pad")
    assert finding.message.endswith("; choose Terrarium__Mine:Pad instead")


@pytest.mark.parametrize(
    ("second", "asks_for"), [("Mine:Pad", "Mine:Pad"), ("Mine:Other", "2 footprints from Mine")]
)
def test_a_part_with_two_stored_copies_is_one_finding(workspace, second, asks_for):
    _part(workspace, cache={"Parts:R": "12", "R_1": "12"})
    text = workspace.root.read_text()
    for name, value in (("Parts:R", "Mine:Pad"), ("R_1", second)):
        stored = f'(symbol "{name}" '
        assert text.count(stored) == 1
        text = text.replace(stored, f'{stored}(property "Footprint" "{value}") ')
    placed = text[text.index('(symbol (lib_id "Parts:R")') : -1]
    edited = placed.replace("(symbol ", '(symbol (lib_name "R_1") ', 1).replace('"R1"', '"R2"')
    workspace.root.write_text(f"{text[:-1]} {edited})")
    [finding] = audit_project(workspace.root).findings
    assert finding.code == "lost-default-footprint"
    assert finding.message == (
        f"Parts:R: placed again, it asks for {asks_for}, which others don't have"
    )


def _parts_that_ask(workspace, *wanted):
    """One part for each default footprint, all of them placed on the same good footprint."""
    workspace.footprint(workspace.project / "library/Parts.pretty", "Pad")
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    names = [f"Parts:X{number}" for number in range(1, len(wanted) + 1)]
    stored = "".join(
        f'(symbol "{name}" (property "Footprint" "{value}"))'
        for name, value in zip(names, wanted, strict=True)
    )
    placed = "".join(
        f'(symbol (lib_id "{name}") (property "Reference" "R{number}")'
        ' (property "Footprint" "Parts:Pad"))'
        for number, name in enumerate(names, 1)
    )
    workspace.root.write_text(f"(kicad_sch (lib_symbols {stored}) {placed})")


def test_default_footprints_that_stay_behind_are_one_finding_for_each_library(workspace):
    _parts_that_ask(workspace, "Mine:A", "Mine:B", "Mine:A", "Mine:A", "Mine:A", "Yours:A")
    mine, yours = audit_project(workspace.root).findings
    assert mine.message == (
        "Parts:X1, Parts:X2, Parts:X3 and 2 more: placed again, they ask for 2 footprints from "
        "Mine, which others don't have"
    )
    assert yours.message == "Parts:X6: placed again, it asks for Yours:A, which others don't have"

    folder = workspace.project / "library/Mine.pretty"
    workspace.footprint(folder, "A")
    workspace.footprint(folder, "B")
    workspace.table(
        ("Parts", "${KIPRJMOD}/library/Parts.pretty", ""),
        ("Terrarium__Mine", "${KIPRJMOD}/library/Mine.pretty", ""),
        kind="fp",
    )
    mine, _yours = audit_project(workspace.root).findings
    assert mine.message.endswith("; choose them from Terrarium__Mine instead")
    (folder / "B.kicad_mod").unlink()
    with_copy, without, _yours = audit_project(workspace.root).findings
    assert "Parts:X1, Parts:X3, Parts:X4 and 1 more: " in with_copy.message
    assert with_copy.message.endswith("; choose Terrarium__Mine:A instead")
    assert without.message == "Parts:X2: placed again, it asks for Mine:B, which others don't have"


@pytest.mark.parametrize("registered", [True, False])
def test_a_library_that_is_reported_already_is_no_second_finding(workspace, registered):
    _parts_that_ask(workspace, "Mine:A", "Mine:B")
    text = workspace.root.read_text()
    workspace.root.write_text(text.replace('"Parts:Pad"', '"Mine:A"', 1))
    workspace.footprint(workspace.machine / "Mine.pretty", "A")
    if registered:
        workspace.table(("Mine", workspace.machine / "Mine.pretty", ""), kind="fp", where="machine")
    code = "external-footprint-library" if registered else "unknown-footprint-library"
    assert _codes(workspace) == [code]

import pytest

from kicad_terrarium.core.audit import audit_project


def _part(workspace, *, cache, placed="Parts:R", extra="", body='(pad "1" smd) (pad "2" smd)'):
    library = workspace.project / "library"
    workspace.footprint(library / "Parts.pretty", "Pad", body)
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    pins = "".join(
        f'(symbol "{name}" (symbol "{name.rpartition(":")[2]}_1_1" '
        + "".join(f'(pin passive line (number "{pin}"))' for pin in numbers)
        + "))"
        for name, numbers in cache.items()
    )
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols {pins}) (symbol (lib_id "{placed}") {extra}'
        ' (property "Reference" "R1") (property "Footprint" "Parts:Pad")))'
    )


def _codes(workspace):
    return [item.code for item in audit_project(workspace.root).findings]


@pytest.mark.parametrize(
    ("reference", "units", "expected"),
    [
        ("SW1", [1], []),
        ("SW1", [1, 2], ["pin-pad-mismatch"]),
        ("SW1", [2], ["pin-pad-mismatch"]),
        ("U1", [1], ["pin-pad-mismatch"]),
    ],
)
def test_a_second_pole_that_nobody_placed_needs_no_pads(workspace, reference, units, expected):
    _part(workspace, cache={})
    drawn = "".join(
        f'(symbol "S_{unit}_1" {" ".join(f"(pin passive line (number {n!r}))" for n in numbers)})'
        for unit, numbers in ((0, []), (1, "12"), (2, "34"))
    ).replace("'", '"')
    placed = "".join(
        f'(symbol (lib_id "Parts:S") (unit {unit}) (property "Reference" "{reference}")'
        ' (property "Footprint" "Parts:Pad"))'
        for unit in units
    )
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:S" {drawn})) {placed})'
    )
    assert _codes(workspace) == expected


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


def test_a_unit_only_counts_as_its_own_copy_of_the_symbol_has_it(workspace):
    def copy(name, inner, second):
        units = "".join(
            f'(symbol "{inner}_{unit}_1" (pin passive line (number "{number}")))'
            for unit, number in ((1, "1"), (2, second))
        )
        return f'(symbol "{name}" {units})'

    placed = " ".join(
        f'(symbol {kept} (lib_id "Parts:S") (unit {unit}) (property "Reference" "U1")'
        ' (property "Footprint" "Parts:F"))'
        for unit, kept in ((1, ""), (2, '(lib_name "S_1")'))
    )
    folder = workspace.project / "library/Parts.pretty"
    workspace.footprint(folder, "F", '(pad "1" smd rect) (pad "2" smd rect)')
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")

    def codes(first, second):
        workspace.root.write_text(
            f"(kicad_sch (version 20250114) (lib_symbols {copy('Parts:S', 'S', first)}"
            f" {copy('S_1', 'S_1', second)}) {placed})"
        )
        report = audit_project(workspace.root)
        return [finding.code for finding in report.findings if "pin" in finding.message]

    assert codes("0", "2") == []
    assert codes("2", "0") == ["pin-pad-mismatch"]


def test_the_units_of_a_part_are_checked_together(workspace):
    _part(workspace, cache={"Parts:R": "1", "R_1": "2"})
    text = workspace.root.read_text()
    first = text[text.index('(symbol (lib_id "Parts:R")') : -1]
    second = first.replace("(symbol ", '(symbol (lib_name "R_1") ', 1)
    bare = second.replace('"Parts:Pad"', '""')

    def codes(*units):
        workspace.root.write_text(f"{text.replace(first, ' '.join(units))}")
        return _codes(workspace)

    assert codes(first, second) == codes(first, bare) == codes(bare, first) == []
    assert codes(bare) == ["unassigned-footprint"]
    other = second.replace('"R1"', '"R2"').replace('"Parts:Pad"', '""')
    assert codes(first, second, other) == ["unassigned-footprint"]
    unnumbered = [unit.replace('"R1"', '"R?"') for unit in (first, bare)]
    assert codes(*unnumbered) == ["unassigned-footprint"]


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


def _loose(workspace, name, *symbols, extra=""):
    sheet = workspace.project / f"{name}.kicad_sch"
    sheet.parent.mkdir(parents=True, exist_ok=True)
    return workspace.sheet(*symbols, path=sheet, extra=extra)


def test_a_sheet_that_nothing_opens_may_have_been_forgotten(workspace):
    _loose(workspace, "stray", "Device:R")
    [finding] = audit_project(workspace.root).findings
    assert finding.code == "orphaned-sheet" and finding.path.name == "stray.kicad_sch"
    assert finding.message == "sheet is not reachable from board.kicad_sch: stray.kicad_sch"

    (workspace.project / "gold").mkdir()
    (workspace.project / "gold/broken.kicad_sch").write_text("(kicad_sch")
    names = [finding.name for finding in audit_project(workspace.root).findings]
    assert names == ["stray.kicad_sch", "gold/broken.kicad_sch"]


@pytest.mark.parametrize(
    "folder",
    [
        "board-backups",
        "_restore_backup_2026-10-09T10-21-07",
        "BACK_UP/board",
        "Archive",
        "history/2026-09-08-draft-sheets",
        "old",
        "v1_old",
        "drafts",
    ],
)
def test_earlier_versions_are_not_forgotten_sheets(workspace, folder):
    _loose(workspace, f"{folder}/power", "Device:R")
    assert _codes(workspace) == []


def test_empty_sheets_and_those_of_other_projects_are_not_forgotten(workspace):
    _loose(workspace, "_autosave-power", "Device:R")
    _loose(workspace, "empty")
    for name in ("panel/panel", "lamps"):
        _loose(
            workspace,
            name,
            "Device:R",
            extra='(sheet (property "Sheetname" "S") (property "Sheetfile" "led.kicad_sch"))',
        )
        (workspace.project / f"{name}.kicad_pro").write_text("{}")
    _loose(workspace, "led", "Device:LED")
    (workspace.project / "only-a-board.kicad_pro").write_text("{}")
    (workspace.project / "only-a-board.kicad_pcb").write_text("(kicad_pcb)")
    assert _codes(workspace) == []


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


def test_a_default_footprint_comes_from_the_library_and_not_from_the_old_copy(workspace):
    drawn = '(pin passive line (number "1")) (pin passive line (number "2"))'

    def asked(written, footprint="Parts:Pad", pins=drawn):
        return f'(symbol "{written}" (property "Footprint" "{footprint}") {pins})'

    def codes(*library, used="Parts:R", old="Mine:Old"):
        workspace.library(workspace.project / "library/Parts.kicad_sym", *library)
        text = placed.replace("Parts:R", used)
        stored = f'(symbol "{used}" '
        assert text.count(stored) == 1
        text = text.replace(stored, f"{asked(used, old, '')[:-1]} ")
        workspace.root.write_text(text.replace('"R_1_1"', f'"{used.partition(":")[2]}_1_1"'))
        return _codes(workspace)

    _part(workspace, cache={"Parts:R": "12"})
    placed = workspace.root.read_text()
    assert codes("Other") == ["lost-default-footprint"]
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.kicad_sym", ""))
    assert codes("Other") == ["lost-default-footprint"]
    assert codes(asked("R")) == []
    assert codes(asked("R", "")) == []
    assert codes(asked("R", "Mine:New"), old="Parts:Pad") == ["lost-default-footprint"]
    child = '(symbol "R" (extends "Base") (property "Footprint" ""))'
    assert codes(asked("Base", "Mine:New"), child) == ["lost-default-footprint"]
    assert codes(asked("Base"), child) == []
    assert codes("(broken") == ["lost-default-footprint"]
    assert codes(used="Device:R") == []
    assert codes(used="Device:MyOwn") == ["lost-default-footprint"]


def test_a_missing_footprint_is_not_reported_again_as_a_default(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    text = workspace.root.read_text().replace("Parts:Pad", "Parts:Gone")
    stored = '(symbol "Parts:R" '
    asks = text.replace(stored, f'{stored}(property "Footprint" "Parts:Gone") ')
    assert text.count(stored) == 1
    workspace.root.write_text(asks)
    assert _codes(workspace) == ["missing-footprint"]


def test_a_symbol_that_only_exists_in_the_simulation_needs_no_footprint(workspace):
    _part(workspace, cache={"Simulation_SPICE:VDC": "12"}, placed="Simulation_SPICE:VDC")
    text = workspace.root.read_text().replace('"Parts:Pad"', '""')
    workspace.root.write_text(text)
    assert _codes(workspace) == []
    workspace.root.write_text(text.replace("Simulation_SPICE", "Parts"))
    assert _codes(workspace) == ["unassigned-footprint"]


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
    workspace.root.write_text(f"(kicad_sch (version 20250114) (lib_symbols {stored}) {placed})")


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

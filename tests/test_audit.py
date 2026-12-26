import pytest

from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.worklist import datasheet_worklist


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


def _on_board(workspace, *parts):
    """A board with these parts, each given as its reference and its footprint."""
    pads = '(pad "1" smd) (pad "2" smd)'
    placed = " ".join(
        f'(footprint "{name}" (property "Reference" "{reference}") {pads})'
        for reference, name in parts
    )
    workspace.board.write_text(f"(kicad_pcb (version 20241229) {placed})")


def test_the_units_of_a_part_are_checked_together(workspace):
    _part(workspace, cache={"Parts:R": "1", "R_1": "2"})
    _on_board(workspace, ("X1", "Parts:Pad"))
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
    _on_board(workspace, ("X1", "Parts:Pad"))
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


def test_an_unreadable_board_is_a_finding_rather_than_a_crash(workspace):
    workspace.board.write_text("(kicad_pcb")
    assert _codes(workspace) == ["invalid-board"]


def test_a_project_with_two_top_level_sheets_is_not_half_checked(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    second = workspace.project / "second.kicad_sch"
    second.write_text(workspace.root.read_text().replace('"R1"', '"R2"'))
    workspace.list_sheets("board.kicad_sch", "second.kicad_sch")
    for sheet in (workspace.root, second):
        assert audit_project(sheet).symbols == 2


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


def test_a_symbol_that_only_exists_in_the_simulation_needs_no_footprint(workspace):
    _part(workspace, cache={"Simulation_SPICE:VDC": "12"}, placed="Simulation_SPICE:VDC")
    text = workspace.root.read_text().replace('"Parts:Pad"', '""')
    _on_board(workspace, ("X1", "Parts:Pad"))
    workspace.root.write_text(text)
    assert _codes(workspace) == []
    workspace.root.write_text(text.replace("Simulation_SPICE", "Terrarium__Simulation_SPICE"))
    assert _codes(workspace) == []
    workspace.root.write_text(text.replace("Simulation_SPICE", "Parts"))
    assert _codes(workspace) == ["unassigned-footprint"]


def test_a_part_that_people_wire_by_hand_may_have_no_footprint(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    text = workspace.root.read_text().replace('"Parts:Pad"', '""')
    _on_board(workspace, ("X1", "Parts:Pad"))
    for reference, is_question in {"M1": 1, "SW12": 1, "J?": 1, "BT137S-600E1": 0, "R1": 0}.items():
        workspace.root.write_text(text.replace('"R1"', f'"{reference}"'))
        report = audit_project(workspace.root)
        assert (len(report.questions), len(report.findings)) == (is_question, 1 - is_question)
    plugs = {"Connector:R": 1, "Terrarium__Connector_Generic:R": 1, "Connector:TestPoint_R": 0}
    for library, is_question in plugs.items():
        workspace.root.write_text(text.replace("Parts:R", library))
        assert len(audit_project(workspace.root).questions) == is_question
    placement = text[text.index('(symbol (lib_id "Parts:R")') : -1]
    others = [placement.replace('"R1"', f'"{name}"') for name in ("M1", "J2")]
    workspace.root.write_text(text.replace(placement, " ".join(others)))
    [question] = audit_project(workspace.root).questions
    assert question.message.startswith("J2 and M1 have no footprint. Are they beside the board?")


def test_a_lost_library_only_matters_for_a_part_with_pins(workspace):
    """The marks for a tool, such as the tabs of a panel, are drawn as parts, too."""
    for pins, codes in (("12", ["unknown-footprint-library"]), ("", [])):
        _part(workspace, cache={"Parts:R": pins})
        _on_board(workspace, ("X1", "Parts:Pad"))
        text = workspace.root.read_text().replace('"Parts:Pad"', '"Gone:Tab"')
        workspace.root.write_text(text)
        assert _codes(workspace) == codes


@pytest.mark.parametrize(
    ("place", "reference", "is_wrong"), [("0 0", "K1", 0), ("0 5", "K1", 1), ("0 0", "U1", 1)]
)
def test_a_pin_on_top_of_another_one_needs_no_pad(workspace, place, reference, is_wrong):
    """KiCad joins the two in the sheet. A chip may need every pad all the same."""
    _part(workspace, cache={"Parts:R": "12"})
    drawn = "".join(
        f'(pin passive line (at {spot} 0) (name "") (number "{number}"))'
        for number, spot in (("1", "0 0"), ("2", "10 0"), ("14", place))
    )
    label = '(label "A" (at {} 0)) (label "B" (at 10 0 0)) (label "C" (at 0 -5 0))'.format("0 0")
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:R" (symbol "R_1_1" {drawn})))'
        f' {label} (symbol (lib_id "Parts:R") (at 0 0 0) (unit 1)'
        f' (property "Reference" "{reference}") (property "Footprint" "Parts:Pad")))'
    )
    assert _codes(workspace) == ["pin-pad-mismatch"] * is_wrong


@pytest.mark.parametrize(
    ("written", "code"),
    [
        ("", "unassigned-footprint"),
        ("Pad", "invalid-footprint-id"),
        ("Gone:Pad", "unknown-footprint-library"),
        ("Parts:Other", "missing-footprint"),
    ],
)
def test_a_footprint_that_is_on_the_board_needs_no_library(workspace, written, code):
    """The board has its own copy, so only `verify` has to look for the library."""
    _part(workspace, cache={"Parts:R": "12"})
    text = workspace.root.read_text()
    workspace.root.write_text(text.replace('"Parts:Pad"', f'"{written}"'))
    _on_board(workspace, ("R2", "Parts:Pad"))
    assert _codes(workspace) == [code]
    _on_board(workspace, ("R2", written or "Parts:Pad"))
    assert _codes(workspace) == ([] if written else [code])
    for name in (written, "Elsewhere:Pad"):
        _on_board(workspace, ("R1", name or "Parts:Pad"))
        assert _codes(workspace) == []
    workspace.root.write_text(workspace.root.read_text().replace('(number "2")', '(number "3")'))
    assert _codes(workspace) == ["pin-pad-mismatch"]


@pytest.mark.parametrize("written", ["", "Pad", "Gone:Pad", "Parts:Other"])
def test_an_empty_board_needs_no_footprints_yet(workspace, written):
    """Whoever only draws a circuit so far has chosen no footprints, and that is no mistake."""
    _part(workspace, cache={"Parts:R": "12"})
    text = workspace.root.read_text()
    workspace.root.write_text(text.replace('"Parts:Pad"', f'"{written}"'))
    for board in (None, "(kicad_pcb (version 20241229))"):
        if board is not None:
            workspace.board.write_text(board)
        report = audit_project(workspace.root)
        is_wrong = written == "Parts:Other"
        assert report.without_footprint == ([] if is_wrong else ["R1"])
        assert [item.code for item in report.findings] == ["missing-footprint"] * is_wrong


def test_a_symbol_without_pins_needs_no_footprint(workspace):
    _part(workspace, cache={"Parts:Heatsink": ""}, placed="Parts:Heatsink")
    workspace.root.write_text(workspace.root.read_text().replace('"Parts:Pad"', '""'))
    assert _codes(workspace) == []


def test_a_library_outside_the_project_is_left_to_verify(workspace):
    _part(workspace, cache={"Parts:R": "12"})
    folder = workspace.machine / "Mine.pretty"
    workspace.footprint(folder, "Pad", '(pad "1" smd) (pad "2" smd)')
    workspace.table(("Mine", folder, ""), kind="fp", where="machine")
    workspace.root.write_text(workspace.root.read_text().replace('"Parts:Pad"', '"Mine:Pad"'))
    assert _codes(workspace) == []
    assert "external-library" in {item.code for item in verify_project(workspace.root).diagnostics}


def test_what_kicad_6_kept_in_the_root_sheet_counts(workspace):
    """Its parts can have an empty field, or the reference that they had in another project."""
    _part(workspace, cache={"Parts:R": "123"})
    _on_board(workspace, ("X1", "Parts:Pad"))
    text = workspace.root.read_text().replace("20250114", "20211123").rstrip().removesuffix(")")
    text = text.replace('"Parts:Pad"', '""').replace('"R1"', '"R?"')
    text = text.replace('(lib_id "Parts:R")', '(lib_id "Parts:R") (uuid "a1")')
    child = workspace.project / "child.kicad_sch"
    child.write_text(f"{text})")
    names = '(property "Sheet name" "S") (property "Sheet file" "child.kicad_sch")'

    def found(path, *fields):
        kept = " ".join(f"({name} {value})" for name, value in fields)
        table = f'(symbol_instances (path "{path}" {kept}))'
        workspace.root.write_text(
            f"(kicad_sch (version 20211123) (lib_symbols) (sheet (uuid s1) {names}) {table})"
        )
        return [(item.code, item.message[:4]) for item in audit_project(workspace.root).findings]

    fields = ("reference", '"R7"'), ("unit", 1), ("value", '"1k"'), ("footprint", '"Parts:Pad"')
    assert found("/s1/a1", *fields) == [("pin-pad-mismatch", "R7: ")]
    assert found("/s1/a2", *fields) == [("unassigned-footprint", "R? (")]
    assert found("/s1/a1", *fields[:2]) == [("unassigned-footprint", "R7 (")]


def _child(name, *settings):
    file = f'(property "Sheet name" "S") (property "Sheet file" "{name}.kicad_sch")'
    return f"(sheet {' '.join(settings)} (uuid {name}{len(settings)}) {file})"


@pytest.mark.parametrize(
    ("children", "is_checked"),
    [
        ([_child("part")], 1),
        ([_child("part", "(on_board no)")], 0),
        ([_child("part", "(on_board yes)", "(dnp yes)")], 0),
        ([_child("part"), _child("part", "(on_board no)")], 1),
        ([_child("middle", "(dnp yes)")], 0),
        ([_child("middle", "(dnp no)")], 1),
    ],
)
def test_a_sheet_can_be_left_off_the_board_as_a_whole(workspace, children, is_checked):
    _part(workspace, cache={"Parts:R": "123"})
    (workspace.project / "part.kicad_sch").write_text(workspace.root.read_text())
    workspace.sheet(path=workspace.project / "middle.kicad_sch", extra=_child("part"))
    workspace.sheet(extra=" ".join(children))
    assert _codes(workspace) == ["pin-pad-mismatch"] * is_checked
    assert len(datasheet_worklist(workspace.root).candidates) == is_checked


def test_a_symbol_without_a_library_is_checked_like_any_other(workspace):
    """KiCad opens such a sheet from a script without a word."""
    _part(workspace, cache={"R": "123"}, placed="R")
    [finding] = audit_project(workspace.root).findings
    assert (finding.code, finding.message[:13]) == ("pin-pad-mismatch", "R1: pin 3 of ")


def test_what_only_matters_to_others_is_left_to_verify(workspace):
    _part(
        workspace, cache={"Parts:R": "12"}, body='(pad "1" smd) (pad "2" smd) (model "/gone.step")'
    )
    workspace.sheet("Device:R", path=workspace.project / "stray.kicad_sch")
    assert _codes(workspace) == []

import json
from pathlib import Path

import pytest
from conftest import name_part_here

from kicad_terrarium.core import worklist
from kicad_terrarium.core.fingerprints import symbol_fingerprint
from kicad_terrarium.core.report import worklist_data
from kicad_terrarium.core.worklist import datasheet_worklist

DATASHEET = "https://example.org/opa320.pdf"


def symbol(name, pins=5):
    drawn = "".join(
        f'(pin input line (name "PIN_{number}") (number "{number}"))'
        for number in range(1, pins + 1)
    )
    return f'(symbol "{name}" (symbol "{name.partition(":")[2]}_1_1" {drawn}))'


def part(reference, symbol_id, value, footprint="Mine:SOT", more="", **fields):
    written = {"Reference": reference, "Value": value, "Footprint": footprint, **fields}
    properties = "".join(f'(property "{name}" "{text}")' for name, text in written.items())
    return f'(symbol (lib_id "{symbol_id}") {properties} {more})'


def sheet(workspace, symbols, parts):
    text = f"(kicad_sch (version 20250114) (lib_symbols {' '.join(symbols)}) {' '.join(parts)})"
    workspace.root.write_text(text)
    return workspace.root


def one(workspace, *arguments, pins=5, **fields):
    """The only part of a project, and what the list says about it."""
    root = sheet(workspace, [symbol(arguments[1], pins)], [part(*arguments, **fields)])
    return datasheet_worklist(root)


@pytest.fixture
def drawn_by_kicad(monkeypatch):
    """All of KiCad's own symbols have the five pins that ``symbol`` draws."""
    pins = {symbol_fingerprint([symbol("Any:Part")])}
    monkeypatch.setattr(worklist, "symbol_fingerprints", lambda _library, _name: pins)


def test_a_part_of_the_users_own_is_on_the_list(workspace):
    work = one(
        workspace, "U3", "Amps:OPA320", "OPA320AIDBVR", Datasheet=DATASHEET, MPN="OPA320AIDBVR"
    )
    [found] = work.candidates
    assert (found.references, found.value, str(found.symbol)) == (
        ("U3",),
        "OPA320AIDBVR",
        "Amps:OPA320",
    )
    assert found.reasons == ("own-symbol", "own-footprint")
    assert found.link == DATASHEET and found.numbers == {"mpn": "OPA320AIDBVR"}
    assert found.file == workspace.project.resolve() / "datasheets/OPA320AIDBVR.json"
    assert not found.exists and work.left_out == 0 and work.problems == []


def test_the_list_has_the_names_of_this_project(workspace):
    one(workspace, "U3", "Amps:OPA320", "OPA320AIDBVR", MPN="OPA320AIDBVR")
    name_part_here(workspace.root, "U3", "U7")
    assert datasheet_worklist(workspace.root).candidates[0].references == ("U7",)


def test_the_list_never_tells_what_the_symbol_has_for_pins(workspace):
    work = one(workspace, "U3", "Amps:OPA320", "OPA320", Pinout="1=OUT", SimPins="1=OUT")
    told = json.dumps(worklist_data(workspace.root, work))
    assert "OPA320" in told and "PIN_" not in told and "OUT" not in told


@pytest.mark.parametrize(
    ("symbol_id", "value", "footprint", "reasons"),
    [
        ("Amplifier_Operational:LM358", "LM358", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", None),
        ("Amplifier_Operational:LM358", "LM358", "Mine:SOIC-8", ("own-footprint",)),
        (
            "Transistor_FET:Q_NMOS_GSD",
            "AO3400A",
            "Package_TO_SOT_SMD:SOT-23-3",
            ("general-symbol",),
        ),
        ("Transistor_FET:Q_NMOS_GSD", "Q_NMOS_GSD", "Package_TO_SOT_SMD:SOT-23-3", None),
        ("Device:LED_BGRA", "SK6812MINI", "", ("general-symbol",)),
        ("Device:Crystal_GND24", "ABM8-16.000MHZ", "", ("general-symbol",)),
        ("Terrarium__Amplifier_Operational:LM358", "LM358", "", None),
        ("Terrarium__Amps:OPA320", "OPA320", "", ("own-symbol",)),
    ],
)
@pytest.mark.usefixtures("drawn_by_kicad")
def test_the_reasons_say_what_is_not_kicads_own(workspace, symbol_id, value, footprint, reasons):
    work = one(workspace, "U1", symbol_id, value, footprint)
    assert [found.reasons for found in work.candidates] == ([reasons] if reasons else [])
    assert work.left_out == (0 if reasons else 1)


@pytest.mark.usefixtures("drawn_by_kicad")
def test_a_symbol_of_kicad_that_somebody_changed_in_the_sheet_is_on_the_list(workspace):
    chip = "Regulator_Linear:AP2127N-1.0"
    [found] = one(workspace, "U1", chip, "AP2127N-1.0", "", pins=4).candidates
    assert found.reasons == ("changed-symbol",)


@pytest.mark.usefixtures("drawn_by_kicad")
def test_a_unit_that_somebody_edited_counts_on_any_sheet(workspace):
    chip = "Regulator_Linear:AP2127N-1.0", "AP2127N-1.0", ""
    edited = symbol("Mine:Edited", 4).replace("Mine:", "")
    unit = part("U1", *chip, '(lib_name "Edited")')
    child = workspace.project / "child.kicad_sch"
    child.write_text(f"(kicad_sch (version 20250114) (lib_symbols {edited}) {unit})")
    opened = '(sheet (property "Sheetname" "S") (property "Sheetfile" "child.kicad_sch"))'
    root = sheet(workspace, [symbol(chip[0])], [part("U1", *chip), opened])
    [found] = datasheet_worklist(root).candidates
    assert (found.references, found.reasons) == (("U1",), ("changed-symbol",))


@pytest.mark.usefixtures("drawn_by_kicad")
def test_a_part_is_not_changed_because_another_one_on_its_sheet_is(workspace):
    chip = "Connector_Generic:Conn_01x05"
    edited = symbol("Mine:Edited", 4).replace("Mine:", "")
    parts = [
        part("J3", chip, "Header", ""),
        part("J4", chip, "Memory", "", '(lib_name "Edited")'),
    ]
    [found] = datasheet_worklist(sheet(workspace, [symbol(chip), edited], parts)).candidates
    assert (found.references, found.reasons) == (("J4",), ("changed-symbol",))


@pytest.mark.usefixtures("drawn_by_kicad")
def test_a_general_symbol_with_an_order_number_is_a_certain_part(workspace):
    transistor = "Transistor_FET:Q_NMOS_GSD", "Q_NMOS_GSD", ""
    assert one(workspace, "Q1", *transistor, LCSC="~").candidates == []
    [found] = one(workspace, "Q1", *transistor, LCSC="C20917").candidates
    assert found.reasons == ("general-symbol",) and found.numbers == {"lcsc": "C20917"}


def test_a_library_of_the_user_with_kicads_name_is_not_kicads(workspace):
    own = workspace.library(workspace.machine / "Amplifier_Operational.kicad_sym", "LM358")
    workspace.table(("Amplifier_Operational", own, ""), where="machine")
    [found] = one(workspace, "U1", "Amplifier_Operational:LM358", "LM358", "").candidates
    assert found.reasons == ("own-symbol",)


@pytest.mark.parametrize(
    ("reference", "more", "pins"),
    [("U1", "", 2), ("U1", "(dnp yes)", 5), ("U1", "(on_board no)", 5), ("#PWR1", "", 5)],
)
def test_small_parts_and_those_that_nobody_solders_are_left_out(workspace, reference, more, pins):
    work = one(workspace, reference, "Amps:OPA320", "OPA320", more=more, pins=pins)
    assert work.candidates == [] and work.left_out == 0


def test_the_same_part_is_there_once_and_all_its_units_count(workspace):
    first, second = symbol("Amps:OPA2320", 2), symbol("Amps:Other", 3)
    unit = first.replace("OPA2320_", "OPA2320_1_").replace("Amps:OPA2320", "OPA2320_1")
    unit = unit.replace('"1"', '"7"').replace('"2"', '"8"')
    parts = [
        part("U10", "Amps:Other", "Other", Datasheet=DATASHEET),
        part("U2", "Amps:Other", "Other", Datasheet="~"),
        part("U2", "Amps:Other", "Other", Datasheet="~"),
        part("U1", "Amps:OPA2320", "OPA2320"),
        part("U1", "Amps:OPA2320", "OPA2320", more='(lib_name "OPA2320_1")'),
    ]
    work = datasheet_worklist(sheet(workspace, [first, unit, second], parts))
    assert [found.references for found in work.candidates] == [("U1",), ("U2", "U10")]
    assert work.candidates[1].link == DATASHEET


def test_a_value_that_several_parts_share_does_not_name_the_file(workspace):
    symbols = [symbol("Mine:J1"), symbol("Mine:J2"), symbol("Mine:Blank")]
    parts = [
        part("J1", "Mine:J1", "Header"),
        part("J2", "Mine:J2", "Header"),
        part("J3", "Mine:Blank", "~"),
    ]
    work = datasheet_worklist(sheet(workspace, symbols, parts))
    names = [found.file.name for found in work.candidates]
    assert names == ["J1.json", "J2.json", "Blank.json"]


def test_parts_with_one_value_are_told_apart_by_their_order_numbers(workspace):
    numbers = [
        {"MPN": "AO3400A", "LCSC": "C20917"},
        {"MPN": "BSS138"},
        {"LCSC": "C20917"},
        {"MPN": "Infineon", "LCSC Rotation Offset": "1800"},
    ]
    parts = [
        part(f"Q{place}", "Mine:NMOS", "NMOS", **fields)
        for place, fields in enumerate(numbers, start=1)
    ]
    work = datasheet_worklist(sheet(workspace, [symbol("Mine:NMOS", 3)], parts))
    assert [(found.references, found.file.name) for found in work.candidates] == [
        (("Q1", "Q3"), "AO3400A.json"),
        (("Q2",), "BSS138.json"),
        (("Q4",), "NMOS_NMOS.json"),
    ]


def test_the_fields_of_part_websites_count_as_part_numbers(workspace):
    fields = {"MP": "TPS62130RGTR", "MF": "Texas Instruments", "Tolerance": "1%"}
    [found] = one(workspace, "U1", "Power:TPS62130", "TPS62130", **fields).candidates
    assert found.numbers == {"mp": "TPS62130RGTR", "mf": "Texas Instruments"}


def test_a_file_that_is_there_keeps_its_place_and_its_mistakes_are_told(workspace):
    folder = workspace.project / "Datasheets"
    folder.mkdir()
    (folder / "opa320.json").write_text('{"source": "x, page 1", "pins": {"1": "OUT"}}')
    (folder / "manifest.json").write_text('{"opa320.pdf": 51200}')
    work = one(workspace, "U1", "Amps:OPA320", "OPA320AIDBVR")
    [found] = work.candidates
    assert found.exists and found.file.samefile(folder / "opa320.json") and work.problems == []
    (folder / "opa320.json").write_text('{"pins": ')
    work = one(workspace, "U1", "Amps:OPA320", "OPA320AIDBVR")
    assert work.candidates[0].exists
    assert [problem.code for problem in work.problems] == ["invalid-datasheet-file"]


def test_a_new_file_goes_into_the_folder_that_is_there(workspace):
    (workspace.project / "Datasheets").mkdir()
    [found] = one(workspace, "U1", "Amps:LM358/NS", "LM358/NS").candidates
    assert found.file.parent.name == "Datasheets" and found.file.name == "LM358_NS.json"


def test_audit_finds_the_file_under_the_name_that_the_list_gives(workspace):
    from kicad_terrarium.core.audit import audit_project

    [found] = one(workspace, "U1", "Amps:LM358/NS", "LM358/NS: dual").candidates
    found.file.parent.mkdir()
    found.file.write_text('{"source": "x, page 1", "pins": {"1": "OUT"}}')
    assert audit_project(workspace.root).datasheet_parts == 1
    assert datasheet_worklist(workspace.root).candidates[0].exists


@pytest.fixture
def tools(workspace):
    """The MCP tools as plain functions, on a project with two chips of the user's own."""
    symbols = [symbol("Amps:OPA320"), symbol("Amps:LP5912", 6)]
    parts = [part("U1", "Amps:OPA320", "OPA320"), part("U2", "Amps:LP5912", "LP5912")]
    sheet(workspace, symbols, parts)
    pytest.importorskip("mcp")
    return pytest.importorskip("kicad_terrarium.server")


def test_an_agent_can_follow_the_list_from_one_tool_to_the_next(tools, workspace):
    """What prepare_audit asks for is what audit reads, and the fault shows up."""
    project = str(workspace.project)
    assert tools.audit(project)["datasheet_parts"] == 0
    [chip, _other] = tools.prepare_audit(project)["parts"]
    assert (chip["references"], chip["file_exists"]) == (["U1"], False)
    file = Path(chip["file"])
    file.parent.mkdir()
    pins = {str(number): f"PIN_{number}" for number in range(1, 7)}
    file.write_text(json.dumps({"source": "opa320.pdf, page 4", "pins": pins}))
    after = tools.audit(project)
    assert after["datasheet_parts"] == 1
    assert "datasheet-pin-mismatch" in {problem["code"] for problem in after["problems"]}
    assert [item["file_exists"] for item in tools.prepare_audit(project)["parts"]] == [True, False]


def test_a_long_list_is_cut_and_says_so(tools, workspace, monkeypatch):
    complete = tools.prepare_audit(str(workspace.project))
    assert len(complete["parts"]) == 2 and "truncated" not in complete
    monkeypatch.setattr(tools, "MOST_PARTS", 1)
    data = tools.prepare_audit(str(workspace.project))
    assert (data["truncated"], data["part_count"]) == (True, 2)
    assert data["parts"] == complete["parts"][:1]

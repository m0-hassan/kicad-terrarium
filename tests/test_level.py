import json

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.models import Level
from kicad_terrarium.core.stock import StockLibraries
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import WorkflowError, plan_seal

RESISTOR = "R_0603_1608Metric"


def _symbol(name, pins=("1", "2")):
    """A resistor's symbol under this name, with these pins."""
    drawn = "".join(f'(pin passive line (name "P{number}") (number "{number}"))' for number in pins)
    return f'(symbol "{name}" (symbol "R_1_1" {drawn}))'


@pytest.fixture
def kicad(workspace, monkeypatch):
    """A project that uses two of KiCad's own parts, on a computer that has KiCad."""
    workspace.share = workspace.machine / "share"
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(workspace.share))
    workspace.library(workspace.share / "symbols/Device.kicad_sym", _symbol("R"), "C", "Homemade")
    workspace.library(workspace.machine / "Mine.kicad_sym", "Sensor")
    for name in (RESISTOR, "Homemade"):
        folder = workspace.share / "footprints/Resistor_SMD.pretty"
        workspace.footprint(folder, name, '(pad "9" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))')
    workspace.footprint(workspace.machine / "Mine.pretty", "Sensor")
    workspace.table(
        ("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", ""),
        ("Mine", workspace.machine / "Mine.kicad_sym", ""),
        where="machine",
    )
    workspace.table(
        ("Resistor_SMD", "${KICAD10_FOOTPRINT_DIR}/Resistor_SMD.pretty", ""),
        ("Mine", workspace.machine / "Mine.pretty", ""),
        kind="fp",
        where="machine",
    )
    workspace.sheet("Device:R", footprint=f"Resistor_SMD:{RESISTOR}")
    return workspace


def _seal(workspace, level=Level.PORTABLE):
    result = plan_seal(workspace.root, level)
    result.plan.apply()
    return result


def _found(report):
    items = report.findings if hasattr(report, "findings") else report.diagnostics
    return [(item.level, item.code) for item in items]


def _resistor(workspace, pins=("1", "2"), footprint=f"Resistor_SMD:{RESISTOR}", version=20250114):
    """One placed resistor, drawn with these pins."""
    workspace.root.write_text(
        f"(kicad_sch (version {version}) (lib_symbols {_symbol('Device:R', pins)})"
        ' (symbol (lib_id "Device:R") (property "Reference" "R1") (property "Value" "R")'
        f' (property "Footprint" "{footprint}")))'
    )


@pytest.mark.parametrize("command", [["verify"], ["seal", "--dry-run"]])
def test_every_command_leaves_kicads_parts_to_kicad_by_default(kicad, command):
    answer = CliRunner().invoke(app, [*command, str(kicad.root), "--json"])
    data = json.loads(answer.stdout)
    assert answer.exit_code == 0 and data["level"] == "portable"
    if command[0] == "seal":
        assert data["changes"] == [] and len(data["left_out"]) == 2
    strict = CliRunner().invoke(app, [*command, str(kicad.root), "--level", "sealed", "--json"])
    data = json.loads(strict.stdout)
    assert data["level"] == "sealed" and (
        data["changes"] if command[0] == "seal" else not data["ok"]
    )


def _copied(result):
    return {source for item in result.libraries for source in item.sources}


def test_a_project_with_only_kicads_parts_stays_as_it_is(kicad):
    before = kicad.snapshot()
    result = _seal(kicad)
    assert result.left_out == {"symbols": ["Device"], "footprints": ["Resistor_SMD"]}
    assert result.plan.changes == [] and kicad.snapshot() == before
    assert verify_project(kicad.root, Level.PORTABLE).ok
    assert not verify_project(kicad.root, Level.SEALED).ok


def test_only_the_parts_that_others_lack_are_copied(kicad):
    kicad.sheet("Device:R", "Mine:Sensor", footprint="Mine:Sensor")
    result = _seal(kicad)
    assert _copied(result) == {"Mine"} and result.left_out["symbols"] == ["Device"]
    text = kicad.root.read_text()
    assert '(lib_id "Device:R")' in text and '(lib_id "Terrarium__Mine:Sensor")' in text
    assert '"Footprint" "Terrarium__Mine:Sensor"' in text
    assert "Device" not in (kicad.project / "sym-lib-table").read_text()
    assert verify_project(kicad.root, Level.PORTABLE).diagnostics == []
    assert _seal(kicad).plan.changes == []


def test_the_full_copy_takes_kicads_parts_too(kicad):
    result = _seal(kicad, Level.SEALED)
    assert result.level is Level.SEALED and _copied(result) == {"Device", "Resistor_SMD"}
    assert result.left_out == {"symbols": [], "footprints": []}
    assert verify_project(kicad.root, Level.SEALED).ok


@pytest.mark.parametrize("place", ["own library", "changed folder"])
def test_a_library_that_only_has_the_name_of_kicads_is_copied(kicad, monkeypatch, place):
    mine = kicad.library(kicad.machine / "changed/Device.kicad_sym", "R")
    if place == "own library":
        kicad.table(("Device", mine, ""), where="machine")
    else:
        monkeypatch.setenv("KICAD10_SYMBOL_DIR", str(mine.parent))
    result = _seal(kicad)
    assert result.left_out == {"symbols": [], "footprints": ["Resistor_SMD"]}
    assert result.libraries[0].origins == (mine,)


def test_a_library_with_a_part_that_kicad_never_shipped_is_copied(kicad):
    kicad.sheet("Device:R", "Device:Homemade", footprint="Resistor_SMD:Homemade")
    result = _seal(kicad)
    assert result.left_out == {"symbols": [], "footprints": []}
    assert result.libraries[0].kept == 2
    assert verify_project(kicad.root, Level.PORTABLE).diagnostics == []


@pytest.mark.parametrize("releases", [[0, 1], [1, 2]])
def test_a_part_that_only_some_releases_have_is_copied(kicad, monkeypatch, releases):
    listed = {"steady": {"Device": ["C"]}, "changed": {"Device:R": releases}}
    stock = StockLibraries(
        ("10.0.0", "10.0.1", "10.0.2"), {"symbols": listed, "footprints": listed}
    )
    monkeypatch.setattr("kicad_terrarium.core.workflows.stock_libraries", lambda _kicad: stock)
    assert _copied(plan_seal(kicad.root, Level.PORTABLE)) == {"Device", "Resistor_SMD"}
    kicad.sheet("Device:C")
    assert plan_seal(kicad.root, Level.PORTABLE).left_out["symbols"] == ["Device"]


@pytest.mark.parametrize("installed", [True, False])
def test_a_row_of_the_project_that_leads_to_kicad_stays(kicad, monkeypatch, installed):
    table = kicad.table(("Parts", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", ""))
    kicad.sheet("Parts:R")
    before = table.read_bytes()
    if not installed:
        monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.machine / "nothing"))
    assert _seal(kicad).left_out["symbols"] == ["Parts"]
    assert table.read_bytes() == before
    assert verify_project(kicad.root, Level.PORTABLE).ok


@pytest.mark.parametrize("here", ["no table", "switched off", "not installed"])
def test_a_library_that_only_this_computer_lacks_is_left_out(kicad, monkeypatch, here):
    if here == "no table":
        (kicad.settings / "sym-lib-table").unlink()
    elif here == "switched off":
        row = ("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", "(disabled)")
        kicad.table(row, where="machine")
    else:
        monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.machine / "nothing"))
    if here == "switched off":
        with pytest.raises(WorkflowError, match="cannot seal missing definition"):
            plan_seal(kicad.root, Level.SEALED)
    else:
        sealed = plan_seal(kicad.root, Level.SEALED)
        assert sealed.libraries[0].recovered == ("Device:R",)
        assert bool(sealed.left_footprints) == (here == "not installed")
    kicad.library(kicad.project / "old/Device.kicad_sym", "R")
    before = kicad.snapshot()
    assert _seal(kicad).left_out == {"symbols": ["Device"], "footprints": ["Resistor_SMD"]}
    assert kicad.snapshot() == before and verify_project(kicad.root, Level.PORTABLE).ok


def test_a_row_that_is_switched_off_in_the_project_is_refused(kicad):
    kicad.table(("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", "(disabled)"))
    assert not verify_project(kicad.root, Level.PORTABLE).ok
    with pytest.raises(WorkflowError, match="switched off"):
        plan_seal(kicad.root, Level.PORTABLE)


def test_a_missing_library_of_that_name_is_not_taken_for_kicads(kicad):
    kicad.table(("Device", kicad.machine / "unplugged/Device.kicad_sym", ""), where="machine")
    result = _seal(kicad)
    assert result.left_out == {"symbols": [], "footprints": ["Resistor_SMD"]}
    assert result.libraries[0].recovered == ("Device:R",)
    assert verify_project(kicad.root, Level.PORTABLE).ok


def test_a_copy_from_an_earlier_seal_stays_in_the_project(kicad):
    _seal(kicad, Level.SEALED)
    before = kicad.snapshot()
    result = _seal(kicad)
    assert result.left_out == {"symbols": [], "footprints": []}
    assert kicad.snapshot() == before and verify_project(kicad.root, Level.SEALED).ok


def test_the_full_copy_can_follow_later(kicad):
    kicad.sheet("Device:R", "Mine:Sensor", footprint=f"Resistor_SMD:{RESISTOR}")
    _seal(kicad)
    result = _seal(kicad, Level.SEALED)
    assert _copied(result) == {"Device", "Resistor_SMD", "Terrarium__Mine"}
    assert verify_project(kicad.root, Level.SEALED).ok


def test_your_own_model_on_one_of_kicads_footprints_still_comes_in(kicad):
    model = kicad.machine / "knob.step"
    model.write_text("ISO-10303-21;")
    kicad.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Resistor_SMD:{RESISTOR}"'
        f' (property "Reference" "R1") (model "{model.as_posix()}")))'
    )
    result = _seal(kicad)
    assert result.left_out["footprints"] == ["Resistor_SMD"] and result.model_files == 1
    assert "${KIPRJMOD}/library/terrarium/models/Resistor_SMD/knob-" in kicad.board.read_text()
    assert verify_project(kicad.root, Level.PORTABLE).ok


@pytest.mark.parametrize(
    ("version", "reason"),
    [
        ("20261130", "no list of the libraries that come with KiCad 11"),
        ("20990101", "cannot seal board.kicad_sch: .*newer than this version of kt knows"),
    ],
)
def test_a_project_for_a_kicad_without_a_list_is_refused(kicad, monkeypatch, version, reason):
    monkeypatch.setattr("kicad_terrarium.core.workflows.stock_libraries", lambda _kicad: None)
    _resistor(kicad, version=version)
    before = kicad.snapshot()
    with pytest.raises(WorkflowError, match=reason):
        plan_seal(kicad.root, Level.PORTABLE)
    assert kicad.snapshot() == before


@pytest.mark.parametrize(
    ("version", "newest"), [("20260306", "10.0.9"), ("20261130", "11.0.0-rc1")]
)
@pytest.mark.parametrize("settings", ["9.0", "10.0", "11.0"])
def test_the_project_decides_which_kicad_counts_and_not_this_computer(
    kicad, version, newest, settings
):
    for kind in ("sym", "fp"):
        table = kicad.settings / f"{kind}-lib-table"
        table.write_text(table.read_text().replace("KICAD10", f"KICAD{settings[:-2]}"))
    kicad.settings.rename(kicad.settings.parent / settings)
    _resistor(kicad, version=version)
    report = verify_project(kicad.root, Level.PORTABLE)
    assert report.ok and report.stock_release == newest
    assert _found(audit_project(kicad.root)) == [
        ("error", "pin-pad-mismatch"),
    ]
    assert plan_seal(kicad.root, Level.PORTABLE).plan.changes == []


@pytest.mark.parametrize(
    ("symbol", "asked_for", "expected"),
    [
        ("Device:D_Zener", "Package_TO_SOT_SMD:SOT-23", []),
        ("Device:D_Zener", "", [("question", "pad-without-pin")]),
        ("Mine:D_Zener", "Package_TO_SOT_SMD:SOT-23", [("question", "pad-without-pin")]),
        ("Mine:LM4040DBZ-2.5", "", []),
        ("Mine:LM4040", "", [("question", "pad-without-pin")]),
    ],
)
def test_a_pad_that_kicads_own_symbol_leaves_out_is_no_question(kicad, symbol, asked_for, expected):
    """Either a symbol from KiCad asks for the footprint, or its name is that of a part there."""
    pads = " ".join(
        f'(pad "{number}" smd rect (at {number} 0) (size 1 1) (layers "F.Cu"))' for number in "123"
    )
    kicad.footprint(kicad.share / "footprints/Package_TO_SOT_SMD.pretty", "SOT-23", pads)
    for kind, name, ending in (
        ("sym", "Device", "kicad_sym"),
        ("fp", "Package_TO_SOT_SMD", "pretty"),
    ):
        folder = "SYMBOL" if kind == "sym" else "FOOTPRINT"
        place = f"${{KICAD10_{folder}_DIR}}/{name}.{ending}"
        kicad.table((name, place, ""), kind=kind, where="machine")
    unit = f'(property "Footprint" "{asked_for}") (symbol "{symbol.partition(":")[2]}_1_1"'
    drawn = _symbol(symbol, "12").replace('(symbol "R_1_1"', unit)
    kicad.root.write_text(
        f"(kicad_sch (version 20250114) (lib_symbols {drawn})"
        f' (symbol (lib_id "{symbol}") (property "Reference" "U1")'
        ' (property "Footprint" "Package_TO_SOT_SMD:SOT-23")))'
    )
    report = audit_project(kicad.root)
    assert report.symbols == 1
    assert [(item.level, item.code) for item in report.questions] == expected


@pytest.mark.parametrize("place", ["own library", "changed folder", "no installation"])
def test_audit_reports_the_library_that_seal_would_copy(kicad, monkeypatch, place):
    mine = kicad.machine / "changed/Resistor_SMD.pretty"
    kicad.footprint(mine, RESISTOR)
    if place == "own library":
        kicad.table(("Resistor_SMD", mine, ""), kind="fp", where="machine")
    else:
        monkeypatch.setenv("KICAD10_FOOTPRINT_DIR", str(mine.parent))
    if place == "no installation":
        monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.machine / "nothing"))
    [finding] = audit_project(kicad.root).findings
    assert (finding.level, finding.code) == ("error", "external-footprint-library")
    assert f"Resistor_SMD is {mine} here, but others get KiCad's own" in finding.message
    assert finding.message.endswith(f"where {RESISTOR} is different or missing")
    assert _seal(kicad).left_out["footprints"] == []
    assert _found(audit_project(kicad.root)) == []


@pytest.mark.parametrize("place", ["own library", "changed folder"])
def test_audit_reports_a_symbol_library_that_hides_kicads_own(kicad, monkeypatch, place):
    """`verify` can't see it, because it only reads the project."""
    mine = kicad.library(kicad.machine / "changed/Device.kicad_sym", _symbol("R"))
    if place == "own library":
        kicad.table(("Device", mine, ""), where="machine")
    else:
        monkeypatch.setenv("KICAD10_SYMBOL_DIR", str(mine.parent))
    assert verify_project(kicad.root, Level.PORTABLE).ok
    [finding] = audit_project(kicad.root).findings
    assert (finding.level, finding.code) == ("error", "external-symbol-library")
    assert f"Device is {mine} here, but others get KiCad's own" in finding.message
    assert finding.message.endswith("where R is different or missing")
    assert _seal(kicad).left_out["symbols"] == []
    assert _found(audit_project(kicad.root)) == []


@pytest.mark.parametrize("here", ["no table", "switched off", "not registered"])
def test_audit_compares_kicads_footprints_whatever_the_table_here_says(kicad, here):
    pads = '(pad "1" smd) (pad "3" smd)'
    kicad.footprint(kicad.share / "footprints/Resistor_SMD.pretty", RESISTOR, pads)
    _resistor(kicad)
    if here == "no table":
        (kicad.settings / "fp-lib-table").unlink()
    else:
        path = "${KICAD10_FOOTPRINT_DIR}/Resistor_SMD.pretty"
        rows = [("Resistor_SMD", path, "(disabled)")] if here == "switched off" else []
        kicad.table(*rows, kind="fp", where="machine")
    assert _found(audit_project(kicad.root)) == [("error", "pin-pad-mismatch")]


@pytest.mark.parametrize("table", [True, False])
def test_audit_goes_on_without_kicads_footprints_and_says_so(kicad, monkeypatch, table):
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.machine / "nothing"))
    if not table:
        (kicad.settings / "fp-lib-table").unlink()
    _resistor(kicad)
    [note] = audit_project(kicad.root).findings
    assert (note.level, note.code) == ("warning", "unchecked-footprints")
    assert note.message.startswith("1 placed part(s) ") and RESISTOR in note.message


@pytest.mark.parametrize(("pads", "code"), [("12", None), ("13", "pin-pad-mismatch")])
def test_audit_without_kicad_compares_the_parts_that_are_on_the_board(
    kicad, monkeypatch, pads, code
):
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.machine / "nothing"))
    _resistor(kicad)
    drawn = "".join(f'(pad "{name}" smd)' for name in pads)
    kicad.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Resistor_SMD:{RESISTOR}"'
        f' (property "Reference" "R1") {drawn}))'
    )
    expected = [] if code is None else [("error", code)]
    assert _found(audit_project(kicad.root)) == expected


@pytest.mark.parametrize("name", ["Resistor_SMD:Homemade", "Unknown:Part"])
def test_audit_without_kicad_still_knows_what_kicad_lacks(kicad, monkeypatch, name):
    """`verify` says what is wrong with such a name, so there is no reason to install KiCad."""
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.machine / "nothing"))
    _resistor(kicad, footprint=name)
    [note] = audit_project(kicad.root).findings
    assert (note.level, note.code) == ("warning", "unchecked-footprints")
    assert note.message == (
        "R1 wasn't compared with its pads, because its footprint isn't here. kt verify says what "
        "is missing"
    )
    assert "error" in {item.level for item in verify_project(kicad.root).diagnostics}


def test_a_datasheet_is_compared_even_without_kicads_footprint(kicad, monkeypatch):
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(kicad.machine / "nothing"))
    _resistor(kicad)
    folder = kicad.project / "datasheets"
    folder.mkdir()
    sheet = {
        "source": "ds.pdf, page 1",
        "package": f"Resistor_SMD:{RESISTOR}",
        "pins": {"1": "P2", "2": "P1"},
    }
    (folder / "R.json").write_text(json.dumps(sheet))
    assert _found(audit_project(kicad.root)) == [
        ("error", "swapped-pins"),
        ("warning", "unchecked-footprints"),
    ]


def test_a_row_into_kicads_folder_still_needs_the_right_type(kicad):
    table = kicad.table(("Parts", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", ""))
    table.write_text(table.read_text().replace('(type "KiCad")', '(type "Legacy")'))
    kicad.sheet("Parts:R")
    assert _found(verify_project(kicad.root, Level.PORTABLE)) == [
        ("error", "unsupported-library-type")
    ]


def test_the_command_says_what_it_left_out(kicad):
    kicad.sheet("Device:R", "Mine:Sensor", footprint=f"Resistor_SMD:{RESISTOR}")
    command = ["seal", str(kicad.root)]
    runner = CliRunner()
    preview = json.loads(runner.invoke(app, [*command, "--dry-run", "--json"]).stdout)
    assert preview["level"] == "portable"
    assert preview["left_out"] == [
        {"kind": "symbols", "name": "Device"},
        {"kind": "footprints", "name": "Resistor_SMD"},
    ]
    text = runner.invoke(app, command)
    assert text.exit_code == 0
    assert "is complete" in text.stdout and "symbols        1   from Mine\n" in text.stdout
    assert "2 more libraries come with KiCad." in text.stdout
    again = runner.invoke(app, command)
    assert "is complete already" in again.stdout
    assert "2 of the 3 libraries come with KiCad 10" in again.stdout


def test_one_library_comes_with_kicad(kicad):
    kicad.sheet("Device:R", "Mine:Sensor")
    command = ["seal", str(kicad.root)]
    assert "1 more library comes with KiCad." in CliRunner().invoke(app, command).stdout
    assert "1 of the 2 libraries comes with KiCad 10" in CliRunner().invoke(app, command).stdout

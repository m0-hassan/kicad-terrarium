import json
import re
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.config import Config
from kicad_terrarium.core.models import Level
from kicad_terrarium.core.stock import StockLibraries, stock_libraries, stock_row_name
from kicad_terrarium.core.verify import verify_project

runner = CliRunner()
REPOSITORY = Path(__file__).parents[1]
NOT_DIAGNOSTICS = {
    "changed-symbol",
    "disabled",
    "fp-lib-table",
    "general-symbol",
    "hand-solder",
    "kicad-cli",
    "kicad-terrarium",
    "missing-table",
    "own-footprint",
    "own-symbol",
    "sealed-footprints",
    "sym-lib-table",
    "unresolved-variable",
    "utf-8",
}


def _json(*command, code=0):
    result = runner.invoke(app, [*map(str, command), "--json"])
    assert result.exit_code == code, result.output
    assert result.stderr == ""
    return json.loads(result.stdout)


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setattr("kicad_terrarium.commands.common.load_config", lambda: config)
    shutil.copytree(REPOSITORY / "examples/borrowed-parts", tmp_path / "sample")
    config = Config(
        vault=tmp_path / "vault", project_roots=[tmp_path / "sample", tmp_path / "gone"]
    )
    return tmp_path / "sample/project"


def test_every_diagnostic_code_is_documented():
    documented = set(
        re.findall(
            r"^\| `([a-z]+(?:-[a-z]+)+)` \|", (REPOSITORY / "docs/json.md").read_text(), re.M
        )
    )
    used = {
        code
        for path in (REPOSITORY / "src").rglob("*.py")
        for code in re.findall(r'"([a-z]+(?:-[a-z0-9]+)+)"', path.read_text())
    }
    assert used - NOT_DIAGNOSTICS == documented


def test_checks_report_the_same_facts_as_json(sample):
    before = _json("verify", sample, code=1)
    assert before["ok"] is False and before["command"] == "verify" and before["format"] == 1
    assert {item["code"] for item in before["problems"]} == {"external-path"}
    assert {item["path"] for item in before["problems"]} == {"sym-lib-table", "fp-lib-table"}

    preview = _json("seal", sample, "--dry-run")
    assert preview["dry_run"] is True and preview["problems"] == []
    assert not (sample / "library").exists()
    applied = _json("seal", sample)
    assert applied["changes"] == preview["changes"]
    assert "library/terrarium/Parts.kicad_sym" in {item["path"] for item in applied["changes"]}
    assert {item["kind"] for item in applied["libraries"]} == {"symbols", "footprints"}

    after = _json("verify", sample)
    assert after["ok"] is True and after["counts"]["symbols"] == 1
    assert _json("audit", sample)["placed_parts"] == 2
    scan = _json("scan", sample)
    assert scan["sheets"] == ["board.kicad_sch"] and scan["placements"] == 2
    assert scan["libraries"] == [{"name": "Terrarium__Parts", "placements": 2, "symbols": ["R"]}]


def test_library_commands_as_json(sample, tmp_path):
    listed = _json("list")
    assert [item["name"] for item in listed["projects"]] == ["board"]
    assert listed["missing_roots"] == [str(tmp_path / "gone")]
    parts = sample.parent / "parts/Parts.kicad_sym"
    assert _json("list", parts)["libraries"] == [{"name": "Parts", "symbols": ["R"]}]
    sprouted = _json("sprout", "R", "--from", parts, "--library", "passives")
    assert sprouted["library"] == str(tmp_path / "vault/passives.kicad_sym")
    assert sprouted["changes"][-1]["path"] == "passives.kicad_sym"
    plucked = _json("pluck", "R", "--into", sample, "--dry-run")
    assert plucked["symbol"] == "Terrarium__passives:R"
    paths = [item["path"] for item in plucked["changes"] if item["action"] == "write"]
    assert plucked["dry_run"] is True
    assert paths == ["library/terrarium/passives.kicad_sym", "sym-lib-table"]
    assert _json("fit", sample)["assigned"] == []


def test_a_command_that_stops_still_prints_one_object(sample):
    answer = _json("pluck", "Nothing", "--into", sample, code=2)
    assert answer["ok"] is False
    assert "was not found" in answer["error"] or "cannot inspect" in answer["error"]


def test_text_comes_back_after_a_json_command(sample):
    _json("verify", sample, code=1)
    assert "isn't complete" in runner.invoke(app, ["verify", str(sample)]).stdout


@pytest.mark.parametrize(("charset", "shown"), [("utf-8", "10k\u03a9"), ("cp1252", r"10k\u03a9")])
def test_a_name_that_the_output_cannot_show_is_no_reason_to_stop(workspace, charset, shown):
    parts = workspace.library(workspace.project / "Parts.kicad_sym", "10k\u03a9", "\U0001f4a1")
    pipe = CliRunner(charset=charset)
    text = pipe.invoke(app, ["list", str(parts)])
    assert text.exit_code == 0 and shown in text.stdout
    [library] = json.loads(pipe.invoke(app, ["list", str(parts), "--json"]).stdout)["libraries"]
    assert library["symbols"] == ["10k\u03a9", "\U0001f4a1"]


def test_the_list_of_stock_parts_knows_when_a_part_was_there():
    stock = stock_libraries(10)
    assert stock is not None and stock.newest == "10.0.9"
    assert stock.releases_with("symbols", "Device", "R") == ("10.0.0", "10.0.9")
    assert stock.releases_with("footprints", "Resistor_SMD", "R_0603_1608Metric")
    assert stock.releases_with("symbols", "Interface_USB", "TUSB564") == ("10.0.5", "10.0.9")
    assert stock.releases_with("symbols", "Device", "Nonsense") is None
    assert stock.has_part("footprints", "R_0603_1608Metric")
    assert stock.has_part("footprints", "TE_M.2_A_2x38-1MP_P0.5mm")
    assert not stock.has_part("footprints", "Resistor_SMD")
    assert not stock.has_library("symbols", "Custom_Symbols")
    assert stock_libraries(9) is None


@pytest.mark.parametrize("kicad", [10, 11])
def test_there_is_a_list_for_each_supported_kicad(kicad):
    stock = stock_libraries(kicad)
    assert stock is not None and stock.newest.startswith(f"{kicad}.")
    assert stock.always_has("symbols", "Device", ["R", "C", "LED"])
    assert stock.always_has("footprints", "Resistor_SMD", ["R_0603_1608Metric"])


def test_only_paths_into_the_kicad_folder_count_as_stock_rows():
    assert stock_row_name("${KICAD10_SYMBOL_DIR}/Device.kicad_sym") == "Device"
    assert stock_row_name("${KICAD9_FOOTPRINT_DIR}/Resistor_SMD.pretty") == "Resistor_SMD"
    assert stock_row_name("${KIPRJMOD}/Device.kicad_sym") is None
    assert stock_row_name("${KICAD10_SYMBOL_DIR}/Device.kicad_symdir") is None
    assert stock_row_name("${KICAD10_FOOTPRINT_DIR}/Device.kicad_sym") is None
    assert stock_row_name("${KICAD10_SYMBOL_DIR}/Resistor_SMD.pretty") is None
    assert stock_row_name("${KICAD10_SYMBOL_DIR}/../Device.kicad_sym") is None


def _portable(workspace):
    report = verify_project(workspace.root, Level.PORTABLE)
    return report, [(item.level, item.code) for item in report.diagnostics]


def test_kicads_own_libraries_may_stay_out_at_the_portable_level(workspace):
    workspace.sheet("Device:R")
    assert not verify_project(workspace.root, Level.SEALED).ok
    report, found = _portable(workspace)
    assert report.ok and found == []
    assert report.stock_libraries == 1 and report.stock_release == "10.0.9"


@pytest.mark.parametrize(
    ("used", "expected"),
    [
        ("Mine:R", ("error", "external-library")),
        ("Device:Nonsense", ("error", "missing-symbol")),
        ("Old:Gone", ("error", "missing-symbol")),
        ("Old:New", ("warning", "newer-stock-part")),
    ],
)
def test_the_portable_level_checks_the_part_and_not_just_the_library(
    workspace, monkeypatch, used, expected
):
    listed = {"steady": {"Device": ["R"]}, "changed": {"Old:Gone": [0, 1], "Old:New": [2, 2]}}
    stock = StockLibraries(("10.0.0", "10.0.1", "10.0.2"), {"symbols": listed})
    monkeypatch.setattr("kicad_terrarium.core.verify.stock_libraries", lambda _kicad: stock)
    workspace.sheet(used)
    assert _portable(workspace)[1] == [expected]


def test_audit_accepts_kicads_own_footprint_libraries_only_at_the_portable_level(
    workspace, monkeypatch
):
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(workspace.machine))
    shared = workspace.machine / "footprints/Resistor_SMD.pretty"
    workspace.footprint(shared, "R_0603_1608Metric", '(pad "1" smd)')
    workspace.table(("Resistor_SMD", shared, ""), kind="fp", where="machine")
    workspace.root.write_text(
        '(kicad_sch (version 20250114) (lib_symbols (symbol "Device:R"'
        ' (symbol "R_1_1" (pin passive line (number "1")))))'
        ' (symbol (lib_id "Device:R") (property "Reference" "R1")'
        ' (property "Footprint" "Resistor_SMD:R_0603_1608Metric")))'
    )
    assert [i.code for i in audit_project(workspace.root, Level.SEALED).findings] == [
        "external-footprint-library"
    ]
    assert audit_project(workspace.root, Level.PORTABLE).findings == []


def test_a_project_library_hides_the_one_of_kicad(workspace):
    workspace.sheet("Device:R")
    workspace.table(("Device", workspace.machine / "Device.kicad_sym", ""))
    assert not _portable(workspace)[0].ok
    workspace.table(("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", ""))
    assert _portable(workspace)[0].ok


def test_a_kicad_version_without_a_list_is_not_called_portable(workspace, monkeypatch):
    monkeypatch.setattr("kicad_terrarium.core.verify.stock_libraries", lambda _kicad: None)
    workspace.sheet("Device:R")
    assert _portable(workspace)[1] == [("error", "unknown-stock-library")]

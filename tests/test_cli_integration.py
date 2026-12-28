import json
import os
import shlex
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kicad_terrarium import __version__
from kicad_terrarium.cli import app
from kicad_terrarium.commands.common import short_path
from kicad_terrarium.core.config import Config, ConfigError, Theme
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.netlist import Netlist
from kicad_terrarium.core.verify import verify_project

runner = CliRunner()


def _project(
    directory: Path,
    *,
    library: str = "Local",
    symbol: str = "A",
    value: str = "Widget",
    footprint: str = "",
    extra_symbol: bool = False,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    root = directory / "board.kicad_sch"
    root.write_text(
        f'''(kicad_sch (version 20250114)
  (lib_symbols (symbol "{library}:{symbol}" (pin passive line (number "1"))))
  (symbol (lib_id "{library}:{symbol}")
    (property "Reference" "U1") (property "Value" "{value}")
    (property "Footprint" "{footprint}")))'''
    )
    (directory / "board.kicad_pro").write_text("{}")
    local = directory / "library"
    local.mkdir()
    extra = ' (symbol "Unused")' if extra_symbol else ""
    (local / f"{library}.kicad_sym").write_text(
        f'(kicad_symbol_lib (version 20251024) (symbol "{symbol}"){extra})'
    )
    (directory / "sym-lib-table").write_text(
        f'(sym_lib_table (lib (name "{library}")(type "KiCad")'
        f'(uri "${{KIPRJMOD}}/library/{library}.kicad_sym")))'
    )
    return root


def test_version_is_a_stable_top_level_option():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == f"kicad-terrarium {__version__}"


def _typed(command):
    """The words that a program gets from a command, in the shell of this system."""
    if os.name != "nt":
        return shlex.split(command)
    return [word.strip('"') for word in shlex.split(command, posix=False)]


@pytest.mark.parametrize("folder", ["other", "my other board", "l'autre", "größer"])
def test_the_next_command_is_for_the_project_that_was_named(tmp_path, monkeypatch, folder):
    """Somebody who follows it from another project would change that one instead."""
    monkeypatch.chdir(_project(tmp_path / "here").parent)
    root = _project(tmp_path / folder, library="Other")
    shutil.rmtree(root.parent / "library")
    before = {path: path.read_bytes() for path in Path().rglob("*") if path.is_file()}
    for command in (["verify"], ["seal", "--dry-run"]):
        shown = runner.invoke(app, [*command, f"../{folder}", "--level", "sealed"]).stdout
        [step] = [line for line in shown.splitlines() if line.strip().startswith("kt seal ")]
        words = _typed(step.strip().partition("   ")[0])
        assert words == ["kt", "seal", str(Path(f"../{folder}")), "--level", "sealed"]
    assert runner.invoke(app, words[1:]).exit_code == 0
    assert before == {path: path.read_bytes() for path in Path().rglob("*") if path.is_file()}
    assert (root.parent / "library/terrarium").is_dir()


def test_kt_alone_says_how_to_go_on():
    result = runner.invoke(app, [])
    assert result.exit_code == 0
    assert "kt --help lists the commands" in result.stdout


def test_bad_project_error_has_no_traceback(tmp_path):
    result = runner.invoke(app, ["verify", str(tmp_path / "missing.kicad_sch")])
    assert result.exit_code == 2
    assert "missing.kicad_sch doesn't exist" in result.stderr
    assert "Traceback" not in result.stdout + result.stderr


def test_scan_and_verify_describe_a_source_complete_project(tmp_path):
    root = _project(tmp_path / "project")
    scan = runner.invoke(app, ["scan", str(root), "--precise"])
    assert scan.exit_code == 0
    assert "Local" in scan.stdout
    assert "A" in scan.stdout
    assert "1 sheet, 1 symbol\n" in scan.stdout

    verify = runner.invoke(app, ["verify", str(root)])
    assert verify.exit_code == 0
    assert "is complete" in verify.stdout and "symbols        1\n" in verify.stdout
    assert "KiCad" not in verify.stdout
    strict = runner.invoke(app, ["verify", str(root), "--level", "sealed"])
    assert strict.exit_code == 0
    assert "Every library is in the project." in strict.stdout


def test_verify_reports_missing_definition_not_just_registration(tmp_path):
    root = _project(tmp_path / "project")
    (root.parent / "library/Local.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (symbol "Wrong"))'
    )
    result = runner.invoke(app, ["verify", str(root)])
    assert result.exit_code == 1
    assert "symbols that aren't in their library\n    Local        A\n" in result.stdout


def test_verify_accepts_an_empty_project_without_a_library_table(tmp_path):
    root = tmp_path / "empty.kicad_sch"
    root.write_text("(kicad_sch (version 20250114))")
    for level in ("portable", "sealed"):
        result = runner.invoke(app, ["verify", str(root), "--level", level])
        assert result.exit_code == 0
        assert "empty is complete" in result.stdout


def test_verify_rejects_a_malformed_symbol_id(tmp_path):
    root = tmp_path / "broken.kicad_sch"
    root.write_text('(kicad_sch (version 20250114) (symbol (lib_id "not-qualified")))')
    result = runner.invoke(app, ["verify", str(root)])
    assert result.exit_code == 1
    assert "the symbol 'not-qualified' doesn't say which library it is from" in result.stdout


def test_verify_rejects_a_project_table_symlinked_outside(tmp_path):
    root = _project(tmp_path / "project")
    table = root.parent / "sym-lib-table"
    external = tmp_path / "external-table"
    table.replace(external)
    table.symlink_to(external)

    result = runner.invoke(app, ["verify", str(root)])

    assert result.exit_code == 1
    assert "goes through sym-lib-table, a link to" in result.stdout


def test_verify_rejects_machine_specific_variables_even_when_they_resolve(tmp_path, monkeypatch):
    root = _project(tmp_path / "project")
    monkeypatch.setenv("MY_PROJECT", str(root.parent))
    (root.parent / "sym-lib-table").write_text(
        '(sym_lib_table (lib (name "Local")(type "KiCad")'
        '(uri "${MY_PROJECT}/library/Local.kicad_sym")))'
    )

    result = runner.invoke(app, ["verify", str(root)])
    precise = runner.invoke(app, ["verify", str(root), "--precise"])

    assert result.exit_code == precise.exit_code == 1
    assert "missing on other computers\n    symbols      Local\n" in result.stdout
    assert "uses a path variable that other computers don't have" in precise.stdout


def test_audit_says_which_parts_still_need_a_footprint(tmp_path):
    root = _project(tmp_path / "project")
    early = runner.invoke(app, ["audit", str(root)])
    assert early.exit_code == 0 and "board has nothing to fix" in early.stdout
    assert "Most parts aren't on the board yet, and U1 still needs a footprint." in early.stdout
    assert "kt fit" not in early.stdout
    before = root.read_text()
    for reference, helps in (("RV1", False), ("R1", True)):
        root.write_text(before.replace('"U1"', f'"{reference}"'))
        shown = runner.invoke(app, ["audit", str(root)]).stdout
        assert f"and {reference} still needs a footprint." in shown
        assert ("\n  kt fit " in shown) is helps


def test_audit_excludes_virtual_power_references_after_seal_namespacing(tmp_path):
    root = _project(tmp_path / "project", library="Terrarium__power", symbol="GND")
    root.write_text(root.read_text().replace('"U1"', '"#PWR01"'))

    result = runner.invoke(app, ["audit", str(root), "--precise"])

    assert result.exit_code == 0
    assert "0 parts checked." in result.stdout


def test_audit_reports_warning_only_findings_without_failing(tmp_path):
    root = _project(tmp_path / "project", library="Terrarium__power", symbol="GND")
    root.write_text(root.read_text().replace('"U1"', '"#PWR01"'))
    (root.parent / "datasheets").mkdir()
    (root.parent / "datasheets/LM358.json").write_text(
        '{"source": "page 3", "pins": {"1": "OUT", "2": "GND"}}'
    )

    result = runner.invoke(app, ["audit", str(root), "--precise"])

    assert result.exit_code == 0
    assert "board has something to check" in result.stdout
    assert "datasheet files without a part  warning" in result.stdout


def test_a_footprint_name_that_is_a_path_is_never_looked_up(tmp_path):
    root = _project(tmp_path / "project", footprint="Parts:../../private")
    folder = root.parent / "library/Parts.pretty"
    folder.mkdir()
    (root.parent / "fp-lib-table").write_text(
        '(fp_lib_table (lib (name "Parts")(type "KiCad")(uri "${KIPRJMOD}/library/Parts.pretty")))'
    )
    (root.parent / "private.kicad_mod").write_text("(footprint secret")
    result = runner.invoke(app, ["audit", str(root), "--precise"])
    assert result.exit_code == 0 and "its footprint isn't here" in result.stdout
    result = runner.invoke(app, ["verify", str(root), "--precise"])
    assert result.exit_code == 1 and "is no name that KiCad can look up" in result.stdout


def test_verify_rejects_machine_local_footprint_sources(tmp_path):
    root = _project(tmp_path / "project", footprint="Parts:Widget")
    source = tmp_path / "personal/Parts.pretty"
    source.mkdir(parents=True)
    (source / "Widget.kicad_mod").write_text(
        '(footprint "Widget" (pad "1" thru_hole circle (at 0 0) '
        '(size 1 1) (drill 0.5) (layers "*.Cu" "*.Mask")))'
    )
    (root.parent / "fp-lib-table").write_text(
        f'(fp_lib_table (lib (name "Parts")(type "KiCad")(uri "{source}")))'
    )

    verify = runner.invoke(app, ["verify", str(root), "--precise"])

    assert verify.exit_code == 1
    assert "doesn't start with ${KIPRJMOD}/" in verify.stdout


def test_list_reads_nested_vault_libraries(tmp_path):
    vault = tmp_path / "vault/sensors"
    vault.mkdir(parents=True)
    (vault / "environmental.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (symbol "SHT41"))'
    )
    result = runner.invoke(app, ["list", str(tmp_path / "vault")])
    assert result.exit_code == 0
    assert "sensors / environmental" in result.stdout
    assert "SHT41" in result.stdout


@pytest.mark.parametrize(
    ("folders", "message"), [(0, "Run 'kt init'"), (1, "no KiCad project in your project folders")]
)
def test_list_treats_an_empty_project_catalog_as_a_valid_result(
    tmp_path, monkeypatch, folders, message
):
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config",
        lambda: Config(project_roots=(tmp_path,) * folders),
    )
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert message in result.stdout


def test_pluck_and_sprout_execute_complete_transfer_plans(tmp_path, monkeypatch):
    project = tmp_path / "project"
    root = _project(project)
    file_vault = tmp_path / "Vault.kicad_sym"
    file_vault.write_text('(kicad_symbol_lib (version 20251024) (symbol "NewPart"))')
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config",
        lambda: Config(vault=file_vault),
    )
    pluck = runner.invoke(app, ["pluck", "NewPart", "--into", str(root)])
    assert pluck.exit_code == 0
    assert (project / "library/terrarium/Vault.kicad_sym").is_file()
    project_table = (project / "sym-lib-table").read_text()
    assert '(name "Terrarium__Vault")' in project_table
    assert "(hidden)" not in project_table

    folder_vault = tmp_path / "folder-vault"
    folder_vault.mkdir()
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config",
        lambda: Config(vault=folder_vault),
    )
    sprout = runner.invoke(
        app,
        ["sprout", "A", "--from", str(root), "--library", "parts/board"],
    )
    assert sprout.exit_code == 0
    assert (folder_vault / "parts/board.kicad_sym").is_file()


def test_fit_uses_a_named_passive_footprint_policy(tmp_path, monkeypatch):
    root = _project(tmp_path / "project", library="Device", symbol="R", value="10k")
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config",
        lambda: Config(),
    )
    fit = runner.invoke(app, ["fit", str(root), "--profile", "hand-solder"])
    assert fit.exit_code == 0
    assert "Resistor_SMD:R_0603_1608Metric" in root.read_text()


def test_fit_leaves_polarized_capacitors_for_explicit_selection(tmp_path, monkeypatch):
    root = _project(
        tmp_path / "project",
        library="Device",
        symbol="C_Polarized",
        value="100uF",
    )
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config",
        lambda: Config(),
    )
    result = runner.invoke(app, ["fit", str(root)])
    assert result.exit_code == 0
    assert "has no part to fit" in result.stdout
    assert "U1" in result.stdout
    assert "polarized capacitor" in result.stdout


def test_seal_preserves_user_owned_local_libraries_and_is_idempotent(tmp_path):
    root = _project(tmp_path / "project", extra_symbol=True)
    first = runner.invoke(app, ["seal", str(root)])
    second = runner.invoke(app, ["seal", str(root)])
    assert first.exit_code == second.exit_code == 0
    assert verify_project(root).ok
    assert "Unused" in (root.parent / "library/Local.kicad_sym").read_text()
    assert "is complete already" in second.stdout


def test_noninteractive_init_can_create_a_folder_vault(tmp_path, monkeypatch):
    config_path = tmp_path / "config/config.json"
    monkeypatch.setattr("kicad_terrarium.commands.setup.CONFIG_PATH", config_path)
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config",
        lambda: Config(),
    )
    vault = tmp_path / "vault"
    projects = tmp_path / "projects"
    result = runner.invoke(
        app,
        ["init", "--vault", str(vault), "--projects", str(projects)],
    )
    assert result.exit_code == 0
    assert vault.is_dir()
    assert json.loads(config_path.read_text())["vault"] == str(vault)


def test_init_dry_run_describes_folder_without_creating_it(tmp_path, monkeypatch):
    config_path = tmp_path / "config/config.json"
    monkeypatch.setattr("kicad_terrarium.commands.setup.CONFIG_PATH", config_path)
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config",
        lambda: Config(),
    )
    vault = tmp_path / "vault"
    result = runner.invoke(
        app,
        ["init", "--vault", str(vault), "--dry-run"],
    )
    assert result.exit_code == 0
    assert f"new            {short_path(vault)}, config.json" in result.stdout
    assert "Nothing is written yet." in result.stdout
    assert not vault.exists()
    assert not config_path.exists()


def test_the_sample_in_the_readme_behaves_as_described(tmp_path, monkeypatch):
    repository = Path(__file__).parents[1]
    readme = (repository / "README.md").read_text()
    shutil.copytree(repository / "examples/borrowed-parts", tmp_path / "sample")
    monkeypatch.chdir(tmp_path / "sample/project")
    before = runner.invoke(app, ["verify"])
    assert before.exit_code == 1 and before.stdout.strip("\n") in readme
    assert runner.invoke(app, ["seal"]).exit_code == 0
    after = runner.invoke(app, ["verify"])
    assert after.exit_code == 0 and after.stdout.strip("\n") in readme


@pytest.mark.parametrize(
    ("command", "usage"),
    [
        ("seal", "kt seal [PROJECT]"),
        ("pluck", "kt pluck SYMBOL"),
        ("list", "kt list [TARGET]"),
        ("init", "kt init"),
    ],
)
def test_the_help_of_a_command_starts_with_what_to_type(command, usage):
    """The versions of Typer write an argument in different ways, some of them with its type."""
    result = runner.invoke(app, [command, "--help"], prog_name="kt")
    assert result.exit_code == 0
    first, *others = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    assert first == usage
    argument = usage.partition(f"{command} ")[2]
    assert not argument or any(line.startswith(f"{argument} ") for line in others)


def test_verify_offers_to_list_a_library_that_is_there(workspace, monkeypatch):
    monkeypatch.chdir(workspace.project)
    workspace.library(workspace.project / "library/Mine.kicad_sym", "A")
    workspace.sheet("Mine:A")
    result = runner.invoke(app, ["verify", str(workspace.root)])
    assert result.exit_code == 1
    listed = "in the project, but not in its library table\n    symbols      Mine\n"
    assert listed in result.stdout
    assert "kt seal        adds what is there to the table" in result.stdout


def test_verify_offers_to_seal_only_a_whole_project(workspace, monkeypatch):
    """For a sheet alone ``kt seal`` would only say that it can't work on it."""
    monkeypatch.chdir(workspace.project)
    workspace.library(workspace.machine / "Mine.kicad_sym", "A")
    workspace.sheet("Mine:A")
    assert "kt seal        copies" in runner.invoke(app, ["verify", str(workspace.root)]).stdout
    workspace.root.with_suffix(".kicad_pro").unlink()
    result = runner.invoke(app, ["verify", str(workspace.root)])
    assert result.exit_code == 1 and "missing on other computers" in result.stdout
    assert "kt seal can't work here: board.kicad_sch has no board.kicad_pro" in result.stdout


def test_help_exposes_only_the_focused_command_surface():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in (
        "audit",
        "browse",
        "fit",
        "init",
        "list",
        "pluck",
        "scan",
        "seal",
        "sprout",
        "verify",
    ):
        assert command in result.stdout
    assert "prune" not in result.stdout
    assert "graft" not in result.stdout


MANAGED = '(descr "Managed by kicad-terrarium; mode=sealed; source=Foo")'


def _sealed(workspace):
    sealed = workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", "A", "B")
    workspace.table(
        ("Terrarium__Foo", "${KIPRJMOD}/library/terrarium/Foo.kicad_sym", MANAGED),
    )
    return sealed


def test_seal_names_what_it_removes_in_the_preview_and_the_real_run(workspace):
    sealed = _sealed(workspace)
    workspace.sheet("Terrarium__Foo:A")
    before = workspace.snapshot()
    preview = runner.invoke(app, ["seal", str(workspace.root), "--dry-run"])
    assert preview.exit_code == 0
    assert "no longer used, so removed\n    Foo          B\n" in preview.stdout
    assert workspace.snapshot() == before

    real = runner.invoke(app, ["seal", str(workspace.root)])
    assert real.exit_code == 0
    assert "no longer used, so removed\n    Foo          B\n" in real.stdout
    assert '(symbol "B"' not in sealed.read_text()


@pytest.mark.parametrize(
    "command", [["seal"], ["fit"], ["pluck", "A", "--from", "SOURCE", "--into"]]
)
def test_writing_commands_refuse_a_child_sheet(workspace, command):
    source = workspace.library(workspace.machine / "Source.kicad_sym", "A")
    child = workspace.sheet(path=workspace.project / "child.kicad_sch")
    before = workspace.snapshot()
    arguments = [str(source) if item == "SOURCE" else item for item in command]
    result = runner.invoke(app, [*arguments, str(child)])
    assert result.exit_code == 2
    assert "isn't the root sheet of board.kicad_pro" in result.stderr.replace("\n", " ")
    assert workspace.snapshot() == before


def test_verify_says_when_it_only_checked_part_of_a_project(workspace):
    child = workspace.sheet(path=workspace.project / "child.kicad_sch")
    result = runner.invoke(app, ["verify", str(child)])
    assert result.exit_code == 0
    assert "this is only part of the project" in result.stdout.replace("\n", " ")


@pytest.mark.parametrize("command", ["verify", "audit", "seal", "circuit", "scan", "fit"])
def test_a_listed_sheet_that_is_gone_is_only_mentioned(workspace, monkeypatch, command):
    """Only the project's list still has it."""
    monkeypatch.setenv("COLUMNS", "120")
    empty = Netlist({}, {}, {}, None, {}, ())
    monkeypatch.setattr("kicad_terrarium.core.circuit.read_netlist", lambda *_: empty)
    workspace.sheet()
    workspace.list_sheets("board.kicad_sch", "gone.kicad_sch")
    shown = runner.invoke(app, [command, str(workspace.root)])
    assert shown.exit_code == 0
    assert "board.kicad_pro lists gone.kicad_sch, which doesn't exist" in shown.stdout
    told = json.loads(runner.invoke(app, [command, str(workspace.root), "--json"]).stdout)
    sheets = told["remarks" if command == "circuit" else "gone_sheets"]
    assert [sheet.rstrip(".") for sheet in sheets] == [
        "board.kicad_pro lists gone.kicad_sch, which doesn't exist"
    ]


def test_verify_checks_every_top_level_sheet(workspace):
    workspace.sheet("Gone:A", path=workspace.project / "second.kicad_sch")
    workspace.list_sheets("board.kicad_sch", "second.kicad_sch")
    data = json.loads(runner.invoke(app, ["verify", str(workspace.root), "--json"]).stdout)
    assert [item["code"] for item in data["problems"]] == ["external-library"]


def test_ctrl_c_during_a_write_puts_everything_back(workspace, monkeypatch):
    _sealed(workspace)
    workspace.sheet("Terrarium__Foo:A")
    before = workspace.snapshot()

    def interrupted(_path):
        raise KeyboardInterrupt

    monkeypatch.setattr(OperationPlan, "_sync_directory", staticmethod(interrupted))
    result = runner.invoke(app, ["seal", str(workspace.root)])
    assert result.exit_code == 130
    assert "every file is back" in result.stderr
    assert workspace.snapshot() == before


def _init(monkeypatch, tmp_path, *arguments, saved=None):
    config_path = tmp_path / "config/config.json"
    monkeypatch.setattr("kicad_terrarium.commands.setup.CONFIG_PATH", config_path)
    monkeypatch.setattr(
        "kicad_terrarium.commands.common.load_config", lambda: saved if saved else Config()
    )
    result = runner.invoke(app, ["init", *arguments])
    return result, json.loads(config_path.read_text()) if config_path.is_file() else None


def test_init_saves_full_paths(tmp_path, monkeypatch):
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    result, saved = _init(
        monkeypatch, tmp_path, "--vault", "vault", "--projects", "../boards, ~/kicad"
    )
    assert result.exit_code == 0
    assert saved["vault"] == str(tmp_path / "work/vault")
    assert saved["project_roots"] == [str(tmp_path / "boards"), str(Path.home() / "kicad")]


def test_init_leaves_a_new_file_vault_to_the_first_sprout(workspace, tmp_path, monkeypatch):
    vault = tmp_path / "vault.kicad_sym"
    result, _ = _init(monkeypatch, tmp_path, "--vault", str(vault))
    assert result.exit_code == 0
    assert "first 'kt sprout' will create" in result.stdout.replace("\n", " ")
    assert not vault.exists()

    source = workspace.library(workspace.machine / "Old.kicad_sym", "A", version="20231120")
    monkeypatch.setattr("kicad_terrarium.commands.common.load_config", lambda: Config(vault=vault))
    sprout = runner.invoke(app, ["sprout", "A", "--from", str(source)])
    assert sprout.exit_code == 0
    assert "(version 20231120)" in vault.read_text()


@pytest.mark.parametrize(
    "name", ["new.kicad_symdir", "notes.txt", "NUL.kicad_sym", "broken.kicad_sym", "Parts.pretty"]
)
def test_init_refuses_a_vault_kt_cannot_add_to(tmp_path, monkeypatch, name):
    (tmp_path / "notes.txt").write_text("mine")
    (tmp_path / "broken.kicad_sym").write_text("(kicad_symbol_lib")
    result, saved = _init(monkeypatch, tmp_path, "--vault", str(tmp_path / name))
    assert result.exit_code == 2
    assert saved is None


def test_init_points_out_an_empty_vault_and_missing_project_folders(tmp_path, monkeypatch):
    result, saved = _init(
        monkeypatch, tmp_path, "--vault", str(tmp_path / "v"), "--projects", str(tmp_path / "gone")
    )
    output = result.stdout.replace("\n", " ")
    assert result.exit_code == 0 and saved is not None
    assert "The vault is empty" in output and "isn't a folder yet" in output


def test_init_keeps_settings_it_does_not_ask_about(tmp_path, monkeypatch):
    kept = Config(project_ignore=["old-*"], theme=Theme.LIGHT)
    result, saved = _init(monkeypatch, tmp_path, "--vault", str(tmp_path / "v"), saved=kept)
    assert result.exit_code == 0
    assert saved["project_ignore"] == ["old-*"] and saved["theme"] == "light"


@pytest.mark.parametrize(
    "command",
    [
        ["list", "~nosuchuser/x"],
        ["verify", "~nosuchuser/x"],
        ["pluck", "A", "--from", "~nosuchuser/x"],
        ["init", "--vault", "parts.txt"],
        ["pluck", "NoSuchPart", "--from", "."],
        ["list", "empty"],
    ],
)
def test_a_command_that_cannot_go_on_exits_with_2(tmp_path, monkeypatch, command):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "empty").mkdir()
    (tmp_path / "parts.txt").write_text("not a folder")
    monkeypatch.setattr("kicad_terrarium.commands.common.load_config", Config)
    result = runner.invoke(app, command)
    assert result.exit_code == 2, result.output
    assert "error" in result.stderr


def test_a_broken_config_does_not_stop_a_check_of_a_project(workspace, monkeypatch):
    def broken():
        raise ConfigError("theme must be auto, dark, or light")

    monkeypatch.setattr("kicad_terrarium.commands.common.load_config", broken)
    assert runner.invoke(app, ["verify", str(workspace.root)]).exit_code == 0
    assert runner.invoke(app, ["list"]).exit_code == 2


def test_list_leaves_out_backup_copies_and_says_how_many(tmp_path, monkeypatch):
    for name in ("live/amp", "Backups/2026/amp", "amp-recovery-1/amp", ".history/amp", "ups/ups"):
        project = tmp_path / f"{name}.kicad_pro"
        project.parent.mkdir(parents=True)
        project.write_text("{}")
    config = Config(project_roots=[tmp_path, tmp_path / "live"], project_ignore=["*-recovery-*"])
    monkeypatch.setattr("kicad_terrarium.commands.common.load_config", lambda: config)
    usual = runner.invoke(app, ["list"])
    assert usual.exit_code == 0
    assert [line.split()[0] for line in usual.stdout.splitlines() if line.strip()] == ["amp", "ups"]
    assert "2 more" in usual.stderr
    everything = runner.invoke(app, ["list", "--all"])
    assert everything.stdout.count("amp  ") == 3
    assert "history" not in everything.stdout


def test_init_writes_through_a_linked_settings_file(tmp_path, monkeypatch):
    real = tmp_path / "dotfiles/config.json"
    real.parent.mkdir()
    real.write_text("{}")
    (tmp_path / "config").mkdir()
    (tmp_path / "config/config.json").symlink_to(real)
    result, _ = _init(monkeypatch, tmp_path, "--vault", str(tmp_path / "vault"))
    assert result.exit_code == 0
    assert json.loads(real.read_text())["vault"] == str(tmp_path / "vault")
    assert (tmp_path / "config/config.json").is_symlink()


def test_a_saved_relative_vault_is_refused_until_init_replaces_it(tmp_path, monkeypatch):
    saved = Config(vault=Path("vault"))
    result, _ = _init(monkeypatch, tmp_path, "--projects", str(tmp_path), saved=saved)
    assert result.exit_code == 2
    assert "depends on the current folder" in result.stderr.replace("\n", " ")
    for command in (["list"], ["sprout", "A"], ["pluck", "A"]):
        assert runner.invoke(app, command).exit_code == 2

    result, _ = _init(monkeypatch, tmp_path, "--vault", str(tmp_path / "vault"), saved=saved)
    assert result.exit_code == 0


def test_seal_says_what_it_could_not_repair(workspace):
    folder = workspace.project / "library/Parts.pretty"
    workspace.footprint(folder, "Pad", '(model "kicad-embed://ghost.step")')
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.pretty", ""), kind="fp")
    workspace.board.write_text('(kicad_pcb (version 20241229) (footprint "Parts:Pad"))')
    preview = runner.invoke(app, ["seal", str(workspace.root), "--dry-run"])
    result = runner.invoke(app, ["seal", str(workspace.root)])
    assert preview.exit_code == 0
    assert result.exit_code == 1
    assert "isn't complete yet" in result.stdout and "can't fix this" in result.stdout
    assert "embedded 3D models without their data\n    3D models    ghost\n" in result.stdout
    assert "once their files are" not in result.stdout + preview.stdout


def test_seal_names_the_footprints_that_it_cannot_look_up(workspace):
    """One such name kept a whole board from being sealed, although `verify` advised it."""
    library = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B")
    workspace.table(("Foo", library, ""), where="global")
    workspace.sheet("Foo:A", footprint="SOT_28")
    preview = runner.invoke(app, ["seal", str(workspace.root), "--dry-run"])
    assert preview.exit_code == 0
    title = "footprints that kt can't copy, so they stay as they are"
    named = "    SOT_28       U1\n    the footprint 'SOT_28' doesn't say which library it is from\n"
    assert f"{title}  warning\n{named}" in preview.stdout
    result = runner.invoke(app, ["seal", str(workspace.root)])
    assert result.exit_code == 1
    assert f"{title}\n{named}" in result.stdout and "names that KiCad" not in result.stdout
    assert "give these parts another footprint or none, and seal again" in result.stdout
    again = json.loads(runner.invoke(app, ["seal", str(workspace.root), "--json"]).stdout)
    [left] = again["left_footprints"]
    assert (left["footprint"], left["parts"]) == ("SOT_28", ["U1"])
    assert (again["changes"], len(again["problems"])) == ([], 1)


def test_seal_only_counts_what_it_copies(workspace):
    """A library of the user stays where it is, and gets a row in the table and what it lacks."""
    workspace.library(workspace.project / "library/Whole.kicad_sym", "A", "B")
    workspace.library(workspace.project / "library/Lacking.kicad_sym", "A")
    workspace.library(workspace.machine / "Mine.kicad_sym", "A", "B", "C")
    workspace.table(("Mine", workspace.machine / "Mine.kicad_sym", ""), where="global")
    workspace.sheet("Whole:A", "Whole:B", "Lacking:A", "Lacking:C", "Mine:A", "Mine:C")
    shown = runner.invoke(app, ["seal", str(workspace.root)]).stdout
    assert "board is complete\n\n  symbols        3   from Lacking, Mine\n" in shown
    assert "in no library table until now\n    Lacking      library/Lacking.kicad_sym\n" in shown


def test_seal_says_which_library_leaves_the_projects_table(workspace):
    mine = workspace.library(workspace.machine / "Mine.kicad_sym", "A")
    workspace.table(("Mine", mine, ""))
    workspace.sheet("Mine:A")
    line = "no longer in the library table"
    preview = runner.invoke(app, ["seal", str(workspace.root), "--dry-run"])
    assert preview.exit_code == 0 and f"{line}\n    Mine\n" in preview.stdout
    assert runner.invoke(app, ["seal", str(workspace.root)]).exit_code == 0
    assert line not in runner.invoke(app, ["seal", str(workspace.root), "--dry-run"]).stdout


def test_one_broken_library_does_not_hide_the_others(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "good.kicad_sym").write_text('(kicad_symbol_lib (version 20251024) (symbol "A"))')
    (vault / "bad.kicad_sym").write_text("(kicad_symbol_lib")
    (vault / "._good.kicad_sym").write_bytes(b"\x00\x05\x16\x07")
    result = runner.invoke(app, ["list", str(vault)])
    assert result.exit_code == 0
    assert "good" in result.stdout
    assert "bad.kicad_sym" in result.stderr and "._good" not in result.stderr


def test_the_seal_preview_shows_where_everything_comes_from(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.library(workspace.project / "library/Mine.kicad_sym", "B")
    workspace.footprint(workspace.machine / "Pads.pretty", "Pad", '(model "/gone/part.step")')
    workspace.table(("Foo", source, ""), where="global")
    workspace.table(("Pads", workspace.machine / "Pads.pretty", ""), kind="fp", where="global")
    workspace.sheet("Foo:A", "Mine:B", footprint="Pads:Pad")
    result = runner.invoke(app, ["seal", str(workspace.root), "--dry-run"])
    assert result.exit_code == 0
    assert f"copied from\n    Foo          {short_path(source.parent)}\n" in result.stdout
    assert "kt read the settings of KiCad 10.0 in " in result.stdout
    listed = "in no library table until now\n    Mine         library/Mine.kicad_sym\n"
    assert listed in result.stdout
    assert "3D models that can't be found" in result.stdout and "/gone/part.step" in result.stdout


def test_a_symbol_without_a_library_stops_nothing(workspace):
    """KiCad draws it from the sheet on every computer, but nobody can place it again."""
    workspace.table(("Parts", workspace.library(workspace.machine / "Parts.kicad_sym", "R"), ""))
    workspace.sheet("Parts:R", "NFC")
    counts = json.loads(runner.invoke(app, ["scan", str(workspace.root), "--json"]).stdout)
    assert {item["name"]: item["symbols"] for item in counts["libraries"]} == {
        "Parts": ["R"],
        "": ["NFC"],
    }
    assert "no library     1" in runner.invoke(app, ["scan", str(workspace.root)]).stdout
    result = runner.invoke(app, ["seal", str(workspace.root)])
    assert result.exit_code == 1
    assert "the symbol 'NFC' doesn't say which library it is from" in result.stdout
    sheet = workspace.root.read_text()
    assert '(lib_id "Terrarium__Parts:R")' in sheet and '(lib_id "NFC")' in sheet
    [problem] = verify_project(workspace.root).diagnostics
    assert problem.code == "invalid-symbol-id"


def test_a_symbol_whose_library_nobody_can_have_does_not_stop_the_seal(workspace):
    """An import from Altium writes * for a library that it doesn't know."""
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""))
    workspace.sheet("Foo:A", "*:B")
    shown = " ".join(runner.invoke(app, ["seal", str(workspace.root)]).stdout.split())
    reason = "no library can be called '*' on every computer"
    assert shown.count(reason) == 1 and f"*:B U2 {reason}" in shown
    text = workspace.root.read_text()
    assert '(lib_id "Terrarium__Foo:A")' in text and '(lib_id "*:B")' in text
    again = json.loads(runner.invoke(app, ["seal", str(workspace.root), "--json"]).stdout)
    assert [left["symbol"] for left in again["left_symbols"]] == ["*:B"] and not again["changes"]


def test_scan_says_what_it_leaves_out(workspace):
    """Its counts would be taken for the whole project's."""
    workspace.sheet("Parts:R")
    child = workspace.project / "child.kicad_sch"
    child.write_text(workspace.root.read_text())
    result = runner.invoke(app, ["scan", str(child)])
    assert result.exit_code == 0 and "this is only part of the project" in result.stdout
    [problem] = json.loads(runner.invoke(app, ["scan", str(child), "--json"]).stdout)["problems"]
    assert problem["code"] == "project-root" and problem["path"] == "child.kicad_sch"
    workspace.list_sheets("board.kicad_sch", "child.kicad_sch")
    for sheet in (workspace.root, child):
        result = runner.invoke(app, ["scan", str(sheet), "--json"])
        assert json.loads(result.stdout)["problems"] == []

"""Configuration and explicit passive-fit policy commands."""

from __future__ import annotations

import os
import shlex
import sys
from collections import Counter
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

import typer

from kicad_terrarium.commands.common import (
    DRY_RUN_OPTION,
    JSON_OPTION,
    PROJECT_ARGUMENT,
    SHORT_LIST,
    carry_out,
    console,
    emit,
    fail,
    fail_on_error,
    full_home,
    load_user_config,
    project_name,
    resolve_root,
    say,
    short_path,
    show_backups,
    show_plan,
)
from kicad_terrarium.commands.findings import show_gone_sheets
from kicad_terrarium.commands.layout import Layout
from kicad_terrarium.commands.overview import Explained
from kicad_terrarium.core import report
from kicad_terrarium.core.config import CONFIG_PATH, Config, dump_config, relative_paths
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import documents_folder
from kicad_terrarium.core.library import check_vault, discover_libraries
from kicad_terrarium.core.sizing import chosen_rules
from kicad_terrarium.core.workflows import plan_fit
from kicad_terrarium.presentation import ATTENTION, GOOD, WARNING, counted

_NONE = "none"


def _full_path(value: str | Path) -> Path:
    """A path that means the same folder wherever kt is run from later."""
    path = Path.cwd() / full_home(Path(value))
    return path.resolve() if ".." in path.parts else path


def _parse_roots(value: str) -> list[Path]:
    return [_full_path(item.strip()) for item in value.split(",") if item.strip()]


def _typed(value: str) -> str:
    """What somebody typed. A folder that is dragged into a terminal arrives quoted for a shell."""
    if os.sep == "/":
        with suppress(ValueError):
            words = shlex.split(value)
            return words[0] if len(words) == 1 else value
        return value
    value = value.strip()
    quoted = len(value) > 1 and value[0] == value[-1] and value[0] in "\"'"
    return value[1:-1] if quoted else value


def _ask(saved: Config) -> Config:
    """The settings with the vault and the project folders that the user types."""
    vault = saved.vault or documents_folder() / "KiCad/libraries"
    folder = typer.prompt("Your vault, a folder for the parts that you trust", short_path(vault))
    known = ", ".join(map(short_path, saved.project_roots)) or _NONE
    folders = typer.prompt("The folders with your projects, separated by commas", known)
    if folder != short_path(vault):
        config = replace(saved, vault=None if folder == _NONE else _full_path(_typed(folder)))
    else:
        config = replace(saved, vault=vault)
    if folders == known:
        return config
    typed = "" if folders == _NONE else ",".join(map(_typed, folders.split(",")))
    return replace(config, project_roots=_parse_roots(typed))


def _chosen(saved: Config, vault: Path | None, projects: str | None) -> Config:
    """The settings with what the options say, or the user's answers if there are none."""
    if vault is None and projects is None:
        if not sys.stdin.isatty():
            fail("init needs --vault and/or --projects when stdin is not interactive")
        return _ask(saved)
    return replace(
        saved,
        vault=_full_path(vault) if vault is not None else saved.vault,
        project_roots=_parse_roots(projects) if projects is not None else saved.project_roots,
    )


def _plan(config: Config, saved_vault: Path | None) -> OperationPlan:
    """Write the settings, and create a vault that is a new folder. A file comes later."""
    config_file, vault = CONFIG_PATH.resolve(), config.vault
    plan = OperationPlan(config_file.parent, *([vault.parent] if vault is not None else []))
    if vault is not None and not vault.is_dir():
        if vault != saved_vault:
            check_vault(vault)
        if vault.suffix != ".kicad_sym":
            plan.mkdir(vault, "create vault folder")
    plan.write(config_file, dump_config(config), "write Terrarium configuration")
    return plan


def _hint(vault: Path) -> str | None:
    """How to go on with a vault that has no parts yet."""
    if vault.suffix == ".kicad_sym" and not vault.exists():
        return f"The first 'kt sprout' will create {short_path(vault)}."
    if not discover_libraries(vault, []):
        return "The vault is empty. 'kt sprout SYMBOL --from FILE.kicad_sym' adds a part."
    return None


def init(
    vault: Path | None = typer.Option(
        None,
        "--vault",
        help="Your vault: a folder for your libraries, or one .kicad_sym file.",
    ),
    projects: str | None = typer.Option(
        None,
        "--projects",
        help="Folders with your KiCad projects, separated by commas.",
    ),
    dry_run: bool = DRY_RUN_OPTION,
) -> None:
    """Choose your vault and the folders with your projects."""
    saved = load_user_config(allow_relative=True)
    config = _chosen(saved, vault, projects)
    if relative := relative_paths(config):
        fail(
            f"the saved {', '.join(map(str, relative))} depends on the current folder; "
            "give the full path with --vault or --projects",
        )
    with fail_on_error():
        plan = _plan(config, saved.vault)
    for folder in config.project_roots:
        if not folder.is_dir():
            say(WARNING, f"{short_path(folder)} isn't a folder yet")

    page = Layout(console())
    if not plan.changes:
        page.headline("kt", "is set up already", GOOD)
    elif dry_run:
        page.headline("kt", "would be set up", ATTENTION)
    else:
        carry_out(plan)
        page.headline("kt", "is set up", GOOD)
    page.rows(
        {
            "vault": short_path(config.vault) if config.vault is not None else "none",
            "projects": ", ".join(map(short_path, config.project_roots)) or "none",
        }
    )
    page.gap()
    if dry_run:
        show_plan(page, plan.changes, CONFIG_PATH.parent)
    elif config.vault is not None and (hint := _hint(config.vault)) is not None:
        page.text(hint, "dim")
    page.show()


def fit(
    root: Path | None = PROJECT_ARGUMENT,
    profile: str | None = typer.Option(
        None,
        "--profile",
        help="The rules to use: hand-solder or custom; defaults to the saved ones.",
    ),
    dry_run: bool = DRY_RUN_OPTION,
    precise: bool = typer.Option(False, "--precise", help="List every component."),
    as_json: bool = JSON_OPTION,
) -> None:
    """Fill in empty footprints of resistors and capacitors by fixed rules."""
    project = resolve_root(root)
    config = load_user_config(allow_relative=True)
    with fail_on_error():
        rules = chosen_rules(profile or config.fit_profile, config.sizing)
        result = plan_fit(project, rules)
    page = Layout(console())
    footprints = counted(len(result.applied), "footprint")
    if not result.applied:
        page.headline(project_name(project), "has no part to fit")
    elif dry_run:
        page.headline(project_name(project), f"would get {footprints}", ATTENTION)
    else:
        carry_out(result.plan)
        page.headline(project_name(project), f"has {footprints} more", GOOD)
    if precise:
        page.rows(sorted(result.applied))
    else:
        used = Counter(footprint for _reference, footprint in result.applied)
        for footprint, count in sorted(used.items()):
            page.text(f"{count:>3}  {footprint}")
    if result.skipped:
        page.title("left as they are")
        for reason, parts in sorted(result.skipped.items()):
            shown = parts if precise else parts[:SHORT_LIST]
            names = ", ".join(f"{part.reference} {part.value}".strip() for part in shown)
            more = f" and {len(parts) - len(shown)} more" if len(parts) > len(shown) else ""
            page.text(f"{names}{more}: {reason}")
    page.gap()
    page.text(f"The rules: {rules.description}", "dim")
    if dry_run and result.applied:
        page.text("Nothing is written yet.", "dim")
    show_backups(page, () if dry_run else result.plan.changes)
    show_gone_sheets(page, result.gone_sheets)
    page.show()
    emit(report.fit_data(project, rules, result, dry_run=dry_run))


def register(app: typer.Typer) -> None:
    app.command(cls=Explained)(init)
    app.command(cls=Explained)(fit)

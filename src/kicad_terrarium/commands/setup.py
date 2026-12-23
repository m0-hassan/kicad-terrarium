"""Configuration and explicit passive-fit policy commands."""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import typer
from rich.markup import escape

from kicad_terrarium.commands.common import (
    DRY_RUN_OPTION,
    JSON_OPTION,
    PROJECT_ARGUMENT,
    SHORT_LIST,
    apply_plan,
    console,
    emit,
    fail,
    fail_on_error,
    full_home,
    load_user_config,
    resolve_root,
    say,
    short_path,
)
from kicad_terrarium.core import report
from kicad_terrarium.core.config import CONFIG_PATH, Config, dump_config, relative_paths
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.library import check_vault, discover_libraries
from kicad_terrarium.core.sizing import chosen_rules
from kicad_terrarium.core.workflows import plan_fit
from kicad_terrarium.presentation import DONE, UNCHANGED, WARNING, counted, outcome


def _full_path(value: str | Path) -> Path:
    """A path that means the same folder wherever kt is run from later."""
    path = Path.cwd() / full_home(Path(value))
    return path.resolve() if ".." in path.parts else path


def _parse_roots(value: str) -> list[Path]:
    return [_full_path(item.strip()) for item in value.split(",") if item.strip()]


def _ask(saved: Config) -> Config:
    """The settings with the vault and the project folders that the user types."""
    suggestion = saved.vault or Path.home() / "Documents/KiCad/libraries"
    qualifier = "keep current" if saved.vault else "skip"
    vault = typer.prompt(
        f"Vault file/folder (suggested: {suggestion}; Enter to {qualifier})",
        default="",
        show_default=False,
    ).strip()
    current = ", ".join(str(path) for path in saved.project_roots) or "none"
    roots = typer.prompt(
        f"Project folders, comma-separated (current: {current}; Enter to keep)",
        default="",
        show_default=False,
    ).strip()
    return replace(
        saved,
        vault=_full_path(vault) if vault else saved.vault,
        project_roots=_parse_roots(roots) if roots else saved.project_roots,
    )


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
        return f"the first 'kt sprout' will create {short_path(vault)}"
    if not discover_libraries(vault, []):
        return "the vault is empty; add a part with 'kt sprout SYMBOL --from FILE.kicad_sym'"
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

    apply_plan(plan, dry_run=dry_run)
    if not dry_run:
        say(DONE if plan.changes else UNCHANGED, short_path(CONFIG_PATH))
    elif not plan.changes:
        say(UNCHANGED, "configuration already matches")
    if config.vault is not None and (hint := _hint(config.vault)) is not None:
        console().print(f"[dim]{escape(hint)}[/dim]")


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
    apply_plan(result.plan, dry_run=dry_run)
    console().print(f"[dim]policy: {escape(rules.description)}[/dim]")
    if precise:
        for reference, footprint in sorted(result.applied):
            console().print(f"  {escape(reference)}  {escape(footprint)}")
    else:
        used = Counter(footprint for _reference, footprint in result.applied)
        for footprint, count in sorted(used.items()):
            console().print(f"  {count:>3}  {escape(footprint)}")
    assigned = counted(len(result.applied), "empty footprint")
    say(outcome(result.applied, dry_run=dry_run), f"{assigned} assigned")
    for reason, parts in sorted(result.skipped.items()):
        shown = parts if precise else parts[:SHORT_LIST]
        names = ", ".join(f"{part.reference} {part.value}".strip() for part in shown)
        more = f" and {len(parts) - len(shown)} more" if len(parts) > len(shown) else ""
        console().print(f"[dim]left unassigned: {escape(names)}{more}; {escape(reason)}[/dim]")
    emit(report.fit_data(project, rules, result, dry_run=dry_run))


def register(app: typer.Typer) -> None:
    app.command()(init)
    app.command()(fit)

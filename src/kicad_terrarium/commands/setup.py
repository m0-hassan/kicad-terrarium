"""Configuration and explicit passive-fit policy commands."""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import typer
from rich.markup import escape

from kicad_terrarium.commands.common import (
    JSON_OPTION,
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

_SHOWN = 8


def _full_path(value: str | Path) -> Path:
    """A path that means the same folder wherever kt is run from later."""
    path = Path.cwd() / full_home(Path(value))
    return path.resolve() if ".." in path.parts else path


def _parse_roots(value: str) -> list[Path]:
    return [_full_path(item.strip()) for item in value.split(",") if item.strip()]


def _ask(existing: Config) -> tuple[Path | None, list[Path]]:
    """The vault and the project folders that the user types, or else the saved ones."""
    suggestion = existing.vault or Path.home() / "Documents/KiCad/libraries"
    qualifier = "keep current" if existing.vault else "skip"
    vault = typer.prompt(
        f"Vault file/folder (suggested: {suggestion}; Enter to {qualifier})",
        default="",
        show_default=False,
    ).strip()
    current = ", ".join(str(path) for path in existing.project_roots) or "none"
    roots = typer.prompt(
        f"Project folders, comma-separated (current: {current}; Enter to keep)",
        default="",
        show_default=False,
    ).strip()
    return (
        _full_path(vault) if vault else existing.vault,
        _parse_roots(roots) if roots else existing.project_roots,
    )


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
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the exact plan; write nothing."),
) -> None:
    """Choose your vault and the folders with your projects."""
    existing = load_user_config(allow_relative=True)
    if vault is not None or projects is not None:
        selected_vault = _full_path(vault) if vault is not None else existing.vault
        selected_roots = _parse_roots(projects) if projects is not None else existing.project_roots
    elif sys.stdin.isatty():
        selected_vault, selected_roots = _ask(existing)
    else:
        fail("init needs --vault and/or --projects when stdin is not interactive")

    config = replace(existing, vault=selected_vault, project_roots=selected_roots)
    if relative := relative_paths(config):
        fail(
            f"the saved {', '.join(map(str, relative))} depends on the current folder; "
            "give the full path with --vault or --projects",
        )
    config_file = CONFIG_PATH.resolve()
    created_later = False
    with fail_on_error():
        plan = OperationPlan(
            config_file.parent, *([selected_vault.parent] if selected_vault is not None else [])
        )
        if selected_vault is not None and not selected_vault.is_dir():
            if selected_vault != existing.vault:
                check_vault(selected_vault)
            if selected_vault.suffix == ".kicad_sym":
                created_later = not selected_vault.exists()
            else:
                plan.mkdir(selected_vault, "create vault folder")
        plan.write(config_file, dump_config(config), "write Terrarium configuration")
    for folder in selected_roots:
        if not folder.is_dir():
            say(WARNING, f"{short_path(folder)} isn't a folder yet")

    apply_plan(plan, dry_run=dry_run)
    if not dry_run:
        say(DONE if plan.changes else UNCHANGED, short_path(CONFIG_PATH))
    elif not plan.changes:
        say(UNCHANGED, "configuration already matches")
    if created_later and selected_vault is not None:
        console().print(
            f"[dim]the first 'kt sprout' will create {escape(short_path(selected_vault))}[/dim]"
        )
    elif selected_vault is not None and not discover_libraries(selected_vault, []):
        console().print(
            "[dim]the vault is empty; add a part with "
            "'kt sprout SYMBOL --from FILE.kicad_sym'[/dim]"
        )


def fit(
    root: Path | None = typer.Argument(
        None, help="The project's folder or its top .kicad_sch; defaults to the project here."
    ),
    profile: str | None = typer.Option(
        None,
        "--profile",
        help="The rules to use: hand-solder or custom; defaults to the saved ones.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the exact plan; write nothing."),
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
        shown = parts if precise else parts[:_SHOWN]
        names = ", ".join(f"{part.reference} {part.value}".strip() for part in shown)
        more = f" and {len(parts) - len(shown)} more" if len(parts) > len(shown) else ""
        console().print(f"[dim]left unassigned: {escape(names)}{more}; {escape(reason)}[/dim]")
    emit(report.fit_data(project, rules, result, dry_run=dry_run))


def register(app: typer.Typer) -> None:
    app.command()(init)
    app.command()(fit)

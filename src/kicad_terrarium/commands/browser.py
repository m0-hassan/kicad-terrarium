"""Interactive library browser with search."""

from __future__ import annotations

import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

import typer

from kicad_terrarium.commands.common import (
    console,
    fail,
    fail_on_error,
    load_user_config,
    resolve_root,
    short_path,
)
from kicad_terrarium.commands.transfer import execute_pluck, execute_sprout, show_skipped
from kicad_terrarium.core.browse import Action, Browser, Item, Screen, search_items
from kicad_terrarium.core.config import Config
from kicad_terrarium.core.library import LibrarySource, SymbolSource, read_libraries
from kicad_terrarium.core.managed import terrarium_library_nickname
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.project import find_projects


class TerminalError(RuntimeError):
    """The terminal can't show a full-screen view."""


def _symbols(
    source: Path, problems: list[Diagnostic]
) -> Iterator[tuple[LibrarySource, list[SymbolSource]]]:
    for library, definitions in read_libraries(source, problems):
        yield library, [SymbolSource(name, library) for name in sorted(definitions)]


def _vault_items(symbols: list[SymbolSource], root: Path) -> list[Item]:
    """A row for each symbol of a vault library, which brings it into the project."""
    return [Item(item.symbol, action=partial(execute_pluck, item, root)) for item in symbols]


def _project_items(symbols: list[SymbolSource], root: Path, vault: Path | None) -> list[Item]:
    """A row for each symbol of another project, with the places it can go to."""
    items: list[Item] = []
    for item in symbols:
        library = item.library
        nickname = terrarium_library_nickname(library.nickname, library.group)
        choices = [
            Item(
                f"Pluck into {root.parent.name} as {nickname}:{item.symbol}",
                action=partial(execute_pluck, item, root),
            )
        ]
        if vault is not None:
            choices.append(
                Item(
                    f"Sprout into {vault.stem} as {library.nickname}",
                    action=partial(execute_sprout, item, vault),
                )
            )
        items.append(Item(f"{item.symbol}  [{library.selector}]", children=choices))
    return items


@dataclass
class _VaultNode:
    """A folder of the vault, a library, or both when the two have the same name."""

    children: dict[str, _VaultNode] = field(default_factory=dict)
    symbols: list[Item] | None = None

    def items(self) -> list[Item]:
        rows: list[Item] = []
        for label, child in sorted(self.children.items()):
            nested = child.items()
            if child.symbols is not None and nested:
                nested.insert(0, Item("Symbols", children=child.symbols))
            rows.append(Item(label, children=nested or child.symbols))
        return rows


def _nest_vault_libraries(libraries: Iterable[tuple[LibrarySource, list[Item]]]) -> list[Item]:
    """Turn directory groups into navigable folder → library → symbol screens."""
    root = _VaultNode()
    for library, symbols in libraries:
        node = root
        for segment in (*library.group, library.nickname):
            node = node.children.setdefault(segment, _VaultNode())
        if node.symbols is not None:
            raise ValueError(f"duplicate vault library path: {library.label}")
        node.symbols = symbols
    return root.items()


def _build_browse_tree(config: Config, root: Path, problems: list[Diagnostic]) -> Screen:
    """The vault and the user's other projects, as screens that end in something to do."""
    top: list[Item] = []
    vault = config.vault
    if vault is not None and vault.exists():
        libraries = [(item, _vault_items(found, root)) for item, found in _symbols(vault, problems)]
        single = vault.is_file() and len(libraries) == 1
        items = libraries[0][1] if single else _nest_vault_libraries(libraries)
        if items:
            top.append(Item("Vault", children=items))

    projects: list[Item] = []
    for project in find_projects(config.project_roots, ignore=config.project_ignore)[0]:
        if project.parent.resolve() == root.parent.resolve():
            continue
        symbols: list[Item] = []
        for library, found in _symbols(project.parent, problems):
            try:
                symbols += _project_items(found, root, vault)
            except ValueError as error:
                message = f"skipped {library.label}: {error}"
                problems.append(Diagnostic("warning", message, library.files[0], "skipped-library"))
        if symbols:
            label = f"{project.stem}  ({short_path(project.parent)})"
            projects.append(Item(label, children=symbols))
    if projects:
        top.append(Item("Projects", children=projects))
    return Screen(f"kicad-terrarium  /  into {root.parent.name}", top)


def _prompt_search(stdscr: Any, height: int, width: int) -> str:
    import curses

    prompt = "/ "
    stdscr.timeout(-1)
    curses.echo()
    try:
        stdscr.move(height - 1, 0)
        stdscr.clrtoeol()
        stdscr.addnstr(height - 1, 0, prompt, width - 1)
        typed: bytes = stdscr.getstr(height - 1, len(prompt), max(1, width - len(prompt) - 1))
        return typed.decode(errors="replace").strip()
    finally:
        curses.noecho()
        stdscr.timeout(-1)


def _draw(stdscr: Any, screen: Screen, height: int, width: int) -> None:
    """One screen, scrolled so that the selected row is in view."""
    import curses

    rows = max(1, height - 5)
    start = max(0, min(screen.cursor - rows // 2, max(0, len(screen.items) - rows)))
    stdscr.addnstr(0, 0, screen.title, width - 1, curses.A_BOLD)
    if not screen.items:
        hint = "No matches. Search again with / or go back with left."
        stdscr.addnstr(2, 2, hint, width - 3, curses.A_DIM)
    for row, item in enumerate(screen.items[start : start + rows]):
        selected = start + row == screen.cursor
        marker = "> " if selected else "  "
        arrow = " /" if item.children is not None else ""
        style = curses.A_REVERSE if selected else curses.A_NORMAL
        stdscr.addnstr(row + 2, 0, f"{marker}{item.label}{arrow}", width - 1, style)
    keys = "up/down move  enter select  / search  left back  q quit"
    stdscr.addnstr(height - 1, 0, keys, width - 1)


def _run_browser(root: Screen) -> Action | None:
    """Drive navigation and search, and return what the user picked."""
    import curses

    def loop(stdscr: Any) -> Action | None:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr.keypad(True)
        stdscr.timeout(-1)
        browser = Browser(root)
        while True:
            stdscr.erase()
            height, width = stdscr.getmaxyx()
            fits = height >= 8 and width >= 38
            if fits:
                _draw(stdscr, browser.screen, height, width)
            else:
                stdscr.addnstr(0, 0, "Terminal too small (minimum 38x8). q to quit.", width - 1)
            key = stdscr.getch()
            if key in (ord("q"), 27):
                return None
            if not fits:
                continue
            if key in (curses.KEY_UP, ord("k")):
                browser.move(-1)
            elif key in (curses.KEY_DOWN, ord("j")):
                browser.move(1)
            elif key in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 127, 8):
                browser.back()
            elif key == ord("/"):
                query = _prompt_search(stdscr, height, width)
                if query:
                    browser.stack.append(
                        Screen(f"search  /  {query}", search_items(root.items, query))
                    )
            elif key in (curses.KEY_ENTER, 10, 13):
                action = browser.enter()
                if action is not None:
                    return action

    try:
        return curses.wrapper(loop)
    except curses.error as error:
        raise TerminalError(str(error)) from error


def browse(
    into: Path | None = typer.Option(
        None,
        "--into",
        help="The project to copy into; defaults to the project here.",
    ),
) -> None:
    """Search the vault and your projects on a full screen, and copy parts with a few keys."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        fail("browse needs an interactive input/output terminal; use list/pluck/sprout")
    root = resolve_root(into, writing=True)
    config = load_user_config()
    problems: list[Diagnostic] = []
    with fail_on_error("build browser catalog"):
        tree = _build_browse_tree(config, root, problems)
    if not tree.items:
        fail("nothing to browse; configure a vault or project_roots with 'kt init'")
    try:
        action = _run_browser(tree)
    except ModuleNotFoundError:
        fail("this Python installation has no curses support; use list/pluck/sprout")
    except TerminalError as error:
        fail(f"cannot draw in this terminal ({error}); use list/pluck/sprout")
    if action is None:
        console().print("[dim]nothing changed[/dim]")
    else:
        action()
    show_skipped(problems)


def register(app: typer.Typer) -> None:
    app.command()(browse)

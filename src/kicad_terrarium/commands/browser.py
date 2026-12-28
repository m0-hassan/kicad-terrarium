"""Interactive library browser with search."""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import typer

from kicad_terrarium.commands.common import (
    console,
    fail,
    fail_on_error,
    find_sheet,
    load_user_config,
    resolve_root,
    runtime,
    short_path,
)
from kicad_terrarium.commands.overview import Explained
from kicad_terrarium.commands.transfer import execute_pluck, execute_sprout, show_skipped
from kicad_terrarium.commands.view import TerminalError, run_browser
from kicad_terrarium.core.browse import Item, Screen
from kicad_terrarium.core.config import Config
from kicad_terrarium.core.library import LibrarySource, SymbolSource, read_libraries
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.project import ProjectError, find_projects, root_sheet_of
from kicad_terrarium.presentation import detect_theme


def _symbols(
    source: Path, problems: list[Diagnostic]
) -> Iterator[tuple[LibrarySource, list[SymbolSource]]]:
    for library, definitions in read_libraries(source, problems):
        yield library, [SymbolSource(name, library) for name in sorted(definitions)]


def _pluck(item: SymbolSource, root: Path, project: str, note: str = "") -> Item:
    """A row that copies a part into a project."""
    action = partial(execute_pluck, item, root)
    return Item(f"Pluck into {project}", action=action, note=note, part=item)


def _names(projects: Collection[Path]) -> dict[Path, str]:
    """What each project is called: its name, after folders if others have the same one."""
    paths = {project: project.with_suffix("").parts[1:] for project in projects}
    ends = {path: [path[start:] for start in range(len(path))][::-1] for path in paths.values()}
    shared = Counter(end for path in paths.values() for end in ends[path])
    return {
        project: "/".join(next((end for end in ends[path] if shared[end] == 1), path))
        for project, path in paths.items()
    }


def _vault_items(
    symbols: list[SymbolSource], root: Path | None, names: Mapping[Path, str]
) -> list[Item]:
    """A row for each symbol of a vault library, which brings it into the project.

    Without a project here, the user chooses one of the others, which have these ``names``.
    """
    if root is not None:
        return [
            Item(item.symbol, action=partial(execute_pluck, item, root), part=item)
            for item in symbols
        ]
    targets = [
        (root_sheet_of(project), name, "" if name == project.stem else short_path(project.parent))
        for project, name in names.items()
    ]
    return [
        Item(item.symbol, [_pluck(item, *target) for target in targets] or None, part=item)
        for item in symbols
    ]


def _project_items(
    symbols: list[SymbolSource], root: Path | None, vault: Path | None
) -> list[Item]:
    """A row for each symbol of a library in another project, with the places it can go to."""
    here = symbols[0].library.nickname_in(root.parent) if root is not None and symbols else ""
    items: list[Item] = []
    for item in symbols:
        library = item.library
        choices = []
        if root is not None:
            choices.append(_pluck(item, root, root.parent.name, here))
        if vault is not None:
            choices.append(
                Item(
                    f"Sprout into {vault.stem}",
                    action=partial(execute_sprout, item, vault),
                    note=library.nickname,
                    part=item,
                )
            )
        items.append(Item(item.symbol, choices or None, note=library.selector, part=item))
    return items


def _parts(item: Item) -> int:
    """How many parts a row stands for."""
    if item.part is not None or item.children is None:
        return 1
    return sum(map(_parts, item.children))


def _folder(label: str, children: list[Item]) -> Item:
    return Item(label, children, note=str(sum(map(_parts, children))))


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
                nested.insert(0, _folder("Symbols", child.symbols))
            rows.append(_folder(label, nested or child.symbols or []))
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


def _build_browse_tree(config: Config, root: Path | None, problems: list[Diagnostic]) -> Screen:
    """The vault and the user's other projects, as screens that end in something to do."""
    top: list[Item] = []
    vault = config.vault
    names = _names(find_projects(config.project_roots, ignore=config.project_ignore)[0])
    if vault is not None and vault.exists():
        libraries = [
            (item, _vault_items(found, root, names)) for item, found in _symbols(vault, problems)
        ]
        single = vault.is_file() and len(libraries) == 1
        items = libraries[0][1] if single else _nest_vault_libraries(libraries)
        if items:
            top.append(_folder("Vault", items))

    projects: list[Item] = []
    for project, name in names.items():
        if root is not None and project.parent.resolve() == root.parent.resolve():
            continue
        symbols: list[Item] = []
        for library, found in _symbols(project.parent, problems):
            try:
                symbols += _project_items(found, root, vault)
            except ValueError as error:
                message = f"skipped {library.label}: {error}"
                problems.append(Diagnostic("warning", message, library.files[0], "skipped-library"))
        if symbols:
            projects.append(_folder(name, symbols))
    if projects:
        top.append(_folder("Projects", projects))
    return Screen("", top)


def _project_to_fill(into: Path | None) -> Path | None:
    """Where the parts go, or None if no project is named and there isn't one here."""
    if into is None:
        try:
            find_sheet(None)
        except ProjectError:
            return None
    return resolve_root(into, writing=True)


def browse(
    into: Path | None = typer.Option(
        None,
        "--into",
        help="The project to copy into; defaults to the one here. Without one, you choose it.",
    ),
) -> None:
    """Walk through the vault and your projects, look at a part, and copy it with a few keys."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        fail("browse needs an interactive input/output terminal; use list/pluck/sprout")
    root = _project_to_fill(into)
    config = load_user_config()
    problems: list[Diagnostic] = []
    with fail_on_error("build browser catalog"):
        tree = _build_browse_tree(config, root, problems)
    if not tree.items:
        fail("nothing to browse; configure a vault or project_roots with 'kt init'")
    try:
        action = run_browser(
            tree,
            root.parent.name if root is not None else "",
            theme=detect_theme(runtime.theme or config.theme, console()),
            colors=console().is_terminal,
            fern=config.fern,
        )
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
    app.command(cls=Explained)(browse)

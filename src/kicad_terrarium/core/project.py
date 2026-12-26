"""Which sheets belong to a project, and which one is its root."""

from __future__ import annotations

import json
import os
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from kicad_terrarium.core.discover import (
    child_sheet_ids,
    document_id,
    find_lib_ids,
    kept_by_kicad_6,
    sheet_files,
    with_kept_fields,
)
from kicad_terrarium.core.formats import check_sheet
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.portable import PathError, ProjectFiles
from kicad_terrarium.core.sexpr import SExprError

ReadText = Callable[[Path], str]

_MOST_FOLDERS = 300
_MOST_PLACES = 10_000


class ProjectError(ValueError):
    """The schematic graph is missing or crosses a requested boundary."""


class NotRootError(ProjectError):
    """The sheet is only part of the project in its folder."""


@dataclass(frozen=True)
class ProjectRoot:
    """A project's root sheet, checked against the project file beside it."""

    sheet: Path
    project_file: Path
    notes: tuple[str, ...] = ()


def _name_on_disk(path: Path) -> str:
    """The stored spelling of a file name; most Mac disks open any upper/lower case."""
    names = os.listdir(path.parent)
    if path.name in names:
        return path.name
    return next(
        (
            name
            for name in names
            if name.casefold() == path.name.casefold() and (path.parent / name).samefile(path)
        ),
        path.name,
    )


def locate_root(root: Path) -> Path:
    """The sheet's real folder and spelling, refusing a sheet that is a link.

    KiCad takes library tables from the folder a sheet is opened in. Following a
    linked sheet would check, or change, whichever project it points to instead.
    """
    if not root.exists():
        raise ProjectError(f"{root} doesn't exist")
    if not root.is_file() or root.suffix != ".kicad_sch":
        raise ProjectError(
            f"{root} isn't a schematic; name the project's folder or its top .kicad_sch"
        )
    folder = root.absolute().parent.resolve()
    sheet = folder / _name_on_disk(folder / root.name)
    if sheet.is_symlink():
        raise ProjectError(
            f"{sheet.name} is a link to {sheet.resolve()}; run kt on that project instead"
        )
    return sheet


def project_settings(project_file: Path) -> dict[str, Any]:
    """What a ``.kicad_pro`` file says. Some editors put a byte order mark before it."""
    try:
        settings = json.loads(read_utf8(project_file).removeprefix("\ufeff"))
    except ValueError as error:
        raise ProjectError(f"cannot read {project_file.name}: {error}") from error
    if not isinstance(settings, dict):
        raise ProjectError(f"cannot read {project_file.name}: it isn't a KiCad project file")
    return settings


def text_variables(project_file: Path) -> dict[str, str]:
    """The project's own text variables, which KiCad also accepts in paths."""
    if not project_file.is_file():
        return {}
    values: object = None
    with suppress(OSError, ValueError):
        values = project_settings(project_file).get("text_variables")
    found = {"PROJECTNAME": project_file.stem}
    if isinstance(values, dict):
        found.update({key: value for key, value in values.items() if isinstance(value, str)})
    return found


def drawing_sheets(project_file: Path) -> list[str]:
    """The files that a project's schematic and board take their frame and title block from."""
    if not project_file.is_file():
        return []
    settings = project_settings(project_file)
    editors = (settings.get(editor) for editor in ("schematic", "pcbnew"))
    named = (item.get("page_layout_descr_file") for item in editors if isinstance(item, dict))
    return sorted({file for file in named if isinstance(file, str) and file})


def component_class_rules(project_file: Path) -> list[tuple[str, str]]:
    """Each component class with a condition that can name a footprint, as KiCad's own rule."""
    settings = project_settings(project_file).get("component_class_settings")
    assignments = settings.get("assignments") if isinstance(settings, dict) else None
    rules: list[tuple[str, str]] = []
    for item in assignments if isinstance(assignments, list) else []:
        conditions = item.get("conditions") if isinstance(item, dict) else None
        for kind, condition in conditions.items() if isinstance(conditions, dict) else []:
            written = condition.get("primary") if isinstance(condition, dict) else None
            kind = kind.partition("-")[0]
            if isinstance(written, str) and kind in {"FOOTPRINT", "CUSTOM"}:
                rule = written if kind == "CUSTOM" else f"A.Library_Link == '{written.strip()}'"
                rules.append((str(item.get("component_class")), rule))
    return rules


def _top_level_sheets(project_file: Path) -> tuple[dict[Path, str], list[str]]:
    """Every root sheet KiCad opens for a project, and remarks about the list.

    Each sheet has the identifier that the project file gives it, if there is one. Older project
    files have no list and use ``<project>.kicad_sch``. KiCad also uses that file in place of a
    listed sheet that doesn't exist.
    """
    schematic = project_settings(project_file).get("schematic")
    entries = schematic.get("top_level_sheets") if isinstance(schematic, dict) else None

    default = project_file.with_suffix(".kicad_sch")
    sheets: dict[Path, str] = {}
    notes: list[str] = []
    for entry in entries or []:
        filename = entry.get("filename") if isinstance(entry, dict) else None
        if not isinstance(filename, str) or not filename:
            raise ProjectError(f"cannot read the sheet list in {project_file.name}")
        sheet = project_file.parent / filename
        if not sheet.is_file():
            if not default.is_file():
                continue
            sheet = default
        sheet = sheet.with_name(_name_on_disk(sheet))
        if filename != sheet.name and filename.casefold() == sheet.name.casefold():
            notes.append(f"{project_file.name} lists {filename}, but the file is {sheet.name}")
        if not any(sheet.samefile(known) for known in sheets):
            identifier = entry.get("uuid")
            known = isinstance(identifier, str) and identifier.strip("0-")
            sheets[sheet] = identifier if known else ""
    return sheets or {default: ""}, notes


def root_sheet_of(project_file: Path) -> Path:
    """The sheet that a project opens first. Since KiCad 10 it may have a name of its own."""
    with suppress(OSError, ProjectError):
        return next(iter(_top_level_sheets(project_file)[0]))
    return project_file.with_suffix(".kicad_sch")


def project_file_of(sheet: Path) -> Path:
    """The project that opens a root sheet. Its board and its rules are named after it.

    While no project opens the sheet, this is the file that KiCad would look for.
    """
    named = sheet.with_suffix(".kicad_pro")
    others = (path for path in sorted(sheet.parent.glob("*.kicad_pro")) if path != named)
    for project_file in (named, *others):
        with suppress(OSError, ProjectError):
            if any(root.samefile(sheet) for root in _top_level_sheets(project_file)[0]):
                return project_file
    return named


def require_own_root(root: Path) -> ProjectRoot:
    """Check that ``root`` is the only root sheet of the project in its folder.

    Every write needs this. Sealing a child sheet, or one of several root sheets,
    would remove parts that the rest of the project still uses.
    """
    sheet = locate_root(root)
    project_file = project_file_of(sheet)
    if not project_file.is_file():
        owners = sorted(path.name for path in sheet.parent.glob("*.kicad_pro"))
        if owners:
            raise NotRootError(
                f"{sheet.name} isn't the root sheet of {' or '.join(owners)}; "
                "run kt on the project folder or its root sheet"
            )
        raise ProjectError(f"{sheet.name} has no {project_file.name} beside it")
    project_file = project_file.with_name(_name_on_disk(project_file))
    if project_file.is_symlink():
        raise ProjectError(
            f"{project_file.name} is a link to {project_file.resolve()}; "
            "run kt on that project instead"
        )
    sheets, notes = _top_level_sheets(project_file)
    if len(sheets) > 1:
        raise ProjectError(
            f"{project_file.name} has {len(sheets)} top-level sheets "
            f"({', '.join(path.name for path in sheets)}); kt can only handle one so far"
        )
    if not (opened := next(iter(sheets))).samefile(sheet):
        raise NotRootError(
            f"{sheet.name} isn't the root sheet of {project_file.name}, which opens "
            f"{opened.name}; run kt on that sheet or on the project folder"
        )
    return ProjectRoot(sheet, project_file, tuple(notes))


def find_root(path: Path, called: str = "") -> Path:
    """The root sheet meant by a project folder, a project file, or a sheet.

    ``called`` is what an error message calls the folder instead of its path.
    """
    if not path.is_dir():
        return root_sheet_of(path) if path.suffix == ".kicad_pro" else path
    projects = sorted(path.glob("*.kicad_pro"))
    roots = [sheet for sheet in map(root_sheet_of, projects) if sheet.is_file()]
    if len(roots) != 1:
        raise ProjectError(_why_not_one(path, called, projects, len(roots)))
    return roots[0]


def _why_not_one(folder: Path, called: str, projects: list[Path], sheets: int) -> str:
    """Why a folder doesn't stand for one project, and what to name instead."""
    advice = "; go to the folder of one, or name it after the command" if called else ""
    called = called or str(folder)
    if sheets:
        names = _some([Path(project.name) for project in projects])
        return f"{called} has {len(projects)} KiCad projects, so name one: {names}"
    if projects:
        sheet = root_sheet_of(projects[0]).name
        return f"{projects[0].name} has no schematic, kt looked for {sheet} beside it"
    if any(folder.glob("*.kicad_sch")):
        return f"{called} has schematics but no .kicad_pro, so name the top schematic"
    below = [path.relative_to(folder) for path in _projects_below(folder)]
    if below:
        which = "the one" if len(below) == 1 else "one"
        return f"{called} has no KiCad project itself, so name {which} below it: {_some(below)}"
    return f"{called} has no KiCad project{advice}"


def _some(projects: list[Path]) -> str:
    names = [project.as_posix() for project in projects]
    more = f" and {len(names) - 4} more" if len(names) > 5 else ""
    return ", ".join(names[:4] if more else names) + more


def has_everything(folder: Path) -> bool:
    """Whether this is the home folder or one above it.

    A search from there would go through everything that people have, and macOS would ask them
    about each part of that.
    """
    home = Path.home()
    return folder == home or folder in home.parents


def _projects_below(folder: Path) -> list[Path]:
    """The projects in the folders below this one, the nearest first.

    It's a short look for somebody who is one folder too high.
    """
    if has_everything(folder):
        return []
    found: list[Path] = []
    waiting = deque([folder])
    for _ in range(_MOST_FOLDERS):
        if not waiting:
            break
        with suppress(OSError):
            entries = sorted(waiting.popleft().iterdir())
            found += [path for path in entries if path.suffix == ".kicad_pro"]
            waiting += [
                path
                for path in entries
                if not is_side_copy(path.name) and path.is_dir() and not path.is_symlink()
            ]
    return [path for path in found if not is_side_copy(path.name)]


def root_to_check(root: Path) -> tuple[Path, list[Diagnostic]]:
    """The sheet a read-only check starts from, and why it may not be the whole project.

    A sheet that is called like the project, but isn't the one that KiCad opens, is a
    leftover. Its result would be taken for the project's, so there is none.
    """
    sheet = locate_root(root)
    if not any(sheet.parent.glob("*.kicad_pro")):
        return sheet, []
    project_file = project_file_of(sheet)
    try:
        notes = require_own_root(sheet).notes
    except NotRootError as error:
        if project_file.is_file():
            raise
        notes = (f"this is only part of the project: {error}",)
        project_file = sheet
    return sheet, [Diagnostic("warning", note, project_file, "project-root") for note in notes]


def is_side_copy(name: str) -> bool:
    """Whether a folder or file name marks something hidden or one of KiCad's own copies."""
    return name.endswith("-backups") or name.startswith((".", "_autosave", "_restore_"))


def own_entries(folder: Path) -> Iterator[Path]:
    """Everything below a project folder except backups and projects of their own."""
    for place, folders, files in os.walk(folder):
        here = Path(place)
        folders[:] = sorted(
            name
            for name in folders
            if not is_side_copy(name) and not any((here / name).glob("*.kicad_pro"))
        )
        yield from (here / name for name in (*folders, *sorted(files)) if not is_side_copy(name))


def find_projects(
    roots: Iterable[Path], *, ignore: Iterable[str] = (), everything: bool = False
) -> tuple[list[Path], int]:
    """Project files below some folders, and how many were left out as copies.

    A project below a folder with "backup" in its name, or one that matches an
    ``ignore`` pattern, is a copy. Hidden folders and KiCad's own backups never count.
    """
    patterns = tuple(ignore)

    def is_copy(relative: Path) -> bool:
        return any("backup" in part.casefold() for part in relative.parts[:-1]) or any(
            fnmatch(text, pattern)
            for pattern in patterns
            for text in (*relative.parts, relative.as_posix())
        )

    found: dict[Path, Path] = {}
    copies: set[Path] = set()
    for root in roots:
        for place, folders, files in os.walk(root):
            folders[:] = sorted(name for name in folders if not is_side_copy(name))
            for name in sorted(files):
                project = Path(place) / name
                if project.suffix != ".kicad_pro" or is_side_copy(name):
                    continue
                if not everything and is_copy(project.relative_to(root)):
                    copies.add(project.resolve())
                else:
                    found.setdefault(project.resolve(), project)
    return list(found.values()), len(copies - set(found))


def projects_sharing_folder(project_file: Path) -> list[Path]:
    """Other projects in the same folder; KiCad gives them the same library tables."""
    return [
        other
        for other in sorted(project_file.parent.glob("*.kicad_pro"))
        if not (project_file.is_file() and other.samefile(project_file))
        and (root_sheet_of(other).is_file() or other.with_suffix(".kicad_pcb").is_file())
    ]


@dataclass
class SheetTree:
    """Every schematic file a project opens, and every link between them that is unsafe.

    ``complete`` is false when a sheet couldn't be read, so whatever it uses is
    unknown. ``links`` are file-system links on the way to a sheet. ``places`` has the path of
    identifiers that leads to each use of a sheet, and ``start`` is the one of the root sheet.
    """

    sheets: list[Path] = field(default_factory=list)
    problems: list[Diagnostic] = field(default_factory=list)
    links: list[Path] = field(default_factory=list)
    places: dict[Path, list[str]] = field(default_factory=dict)
    start: str = ""
    complete: bool = True


def _root_id(root: Path, text: str) -> str:
    """The identifier of a root sheet. The project file's one counts more than its own."""
    with suppress(OSError, ProjectError):
        for sheet, identifier in _top_level_sheets(project_file_of(root))[0].items():
            if identifier and sheet.samefile(root):
                return identifier
    return document_id(text)


def _places(
    root: Path, start: str, children: Mapping[Path, list[tuple[str, Path]]]
) -> dict[Path, list[str]]:
    """Every place of every sheet. No sheet can be inside itself, and KiCad refuses that too."""
    found: dict[Path, list[str]] = {}
    worklist = [(root, f"/{start}", frozenset({root}))]
    for _place in range(_MOST_PLACES):
        if not worklist:
            break
        sheet, path, above = worklist.pop()
        found.setdefault(sheet, []).append(path)
        worklist += (
            (child, f"{path}/{identifier}", above | {child})
            for identifier, child in reversed(children.get(sheet, []))
            if child not in above
        )
    return found


def read_sheet_tree(root: Path, read_text: ReadText = read_utf8) -> SheetTree:
    """Follow sub-sheet references from ``root``, listing each file exactly once.

    A sheet's file name is relative to the folder of the file that names it.
    """
    folder = root.resolve().parent
    files = ProjectFiles(folder)
    tree = SheetTree(links=files.links)
    seen: set[Path] = set()
    worklist = [root.resolve()]
    inside: dict[Path, list[tuple[str, Path]]] = {}

    def problem(message: str, path: Path, code: str) -> None:
        tree.problems.append(Diagnostic("error", message, path, code))

    while worklist:
        current = worklist.pop()
        if current in seen:
            continue
        seen.add(current)
        try:
            text = read_text(current)
            children = [*zip(child_sheet_ids(text), sheet_files(text), strict=True)]
            check_sheet(text)
        except (SExprError, UnicodeError) as error:
            problem(f"invalid schematic {current.name}: {error}", current, "invalid-schematic")
            tree.complete = False
            continue
        tree.sheets.append(current)
        for identifier, name in children:
            try:
                child = files.find(name, current.parent)
                worklist.append(child)
                inside.setdefault(current, []).append((identifier, child))
            except PathError as error:
                what = "is missing" if error.code == "missing-path" else "others can't open"
                problem(
                    f"{current.name} has a sub-sheet that {what}: {error}",
                    current,
                    error.code,
                )
                nearby = (current.parent / name).resolve()
                if nearby.is_file() and nearby.is_relative_to(folder):
                    worklist.append(nearby)
                    inside.setdefault(current, []).append((identifier, nearby))
                else:
                    tree.complete = False
    if tree.sheets:
        tree.start = _root_id(root.resolve(), read_text(root.resolve()))
        tree.places = _places(root.resolve(), tree.start, inside)
    return tree


def read_sheets(tree: SheetTree) -> dict[Path, str]:
    """The text of every sheet, with what KiCad 6 kept in the root sheet about its parts."""
    texts = {sheet: read_utf8(sheet) for sheet in tree.sheets}
    kept = kept_by_kicad_6(next(iter(texts.values()), "(kicad_sch)"))
    if not kept:
        return texts
    return {
        sheet: with_kept_fields(text, tree.places.get(sheet, ()), kept)
        for sheet, text in texts.items()
    }


def project_schematics(root: Path, read_text: ReadText = read_utf8) -> list[Path]:
    """Every sheet of a project that kt may change, or an error when one is unsafe."""
    tree = read_sheet_tree(root, read_text)
    if tree.problems:
        raise ProjectError(tree.problems[0].message)
    if tree.links:
        link = tree.links[0]
        raise ProjectError(
            f"{link.name} is a link to {link.resolve()}; kt doesn't change files through links"
        )
    return tree.sheets


def placed_ids(sheets: list[Path]) -> list[str]:
    """Every placed symbol's lib_id across the given sheets, in order."""
    return [lib_id for sheet in sheets for lib_id in find_lib_ids(read_utf8(sheet))]

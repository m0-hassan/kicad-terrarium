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
from typing import Any, NamedTuple

from kicad_terrarium.core.discover import (
    child_sheet_ids,
    document_id,
    find_lib_ids,
    kept_by_kicad_6,
    sheet_files,
    unsoldered_child_sheets,
    with_kept_fields,
)
from kicad_terrarium.core.formats import check_sheet
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.portable import (
    PathError,
    ProjectFiles,
    content_problem,
    repository_of,
)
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
        why = content_problem(project_file)
        about = f"{project_file.name} {why}" if why else f"cannot read {project_file.name}: {error}"
        raise ProjectError(about) from error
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


def project_files(folder: Path) -> list[Path]:
    """The project files in a folder. macOS leaves ``._name`` beside each file on some disks."""
    return sorted(path for path in folder.glob("*.kicad_pro") if not path.name.startswith("."))


def _is_same(one: Path, other: Path) -> bool:
    return one == other or (one.is_file() and other.is_file() and one.samefile(other))


class RootSheet(NamedTuple):
    """What a project calls one of the sheets that KiCad opens first."""

    name: str
    identifier: str = ""


def listed_sheets(project_file: Path) -> list[tuple[str, dict[str, Any]]]:
    """The file names in a project's list of root sheets, with everything that it says of each."""
    schematic = project_settings(project_file).get("schematic")
    entries = schematic.get("top_level_sheets") if isinstance(schematic, dict) else None
    listed: list[tuple[str, dict[str, Any]]] = []
    for entry in entries or []:
        filename = entry.get("filename") if isinstance(entry, dict) else None
        if not isinstance(filename, str) or not filename:
            raise ProjectError(f"cannot read the sheet list in {project_file.name}")
        listed.append((filename, entry))
    return listed


def top_level_sheets(project_file: Path) -> tuple[dict[Path, RootSheet], list[str]]:
    """Every root sheet KiCad opens for a project, and remarks about the list.

    Older project files have no list and use ``<project>.kicad_sch``. KiCad also uses that file in
    place of a listed sheet that doesn't exist. If the list has that file as well, or if only
    another sheet is there, the missing one is in the result, because the project isn't complete.
    """
    default = project_file.with_suffix(".kicad_sch")
    sheets: dict[Path, RootSheet] = {}
    notes: list[str] = []
    listed = listed_sheets(project_file)
    present = [path for name, _entry in listed if (path := project_file.parent / name).is_file()]
    is_free = default.is_file() and not any(_is_same(default, path) for path in present)
    for filename, entry in listed:
        sheet = project_file.parent / filename
        if not sheet.is_file() and is_free:
            sheet = default
        if sheet.is_file():
            sheet = sheet.with_name(_name_on_disk(sheet))
        elif not present:
            continue
        if filename != sheet.name and filename.casefold() == sheet.name.casefold():
            notes.append(f"{project_file.name} lists {filename}, but the file is {sheet.name}")
        if not any(_is_same(sheet, known) for known in sheets):
            name, identifier = (str(entry.get(key) or "") for key in ("name", "uuid"))
            known = identifier if identifier.strip("0-") else ""
            sheets[sheet] = RootSheet(name or sheet.stem, known)
    return sheets or {default: RootSheet(default.stem)}, notes


def root_sheet_of(project_file: Path) -> Path:
    """The sheet that stands for a project, which is mostly the one that it opens first.

    Since KiCad 10 it may have a name of its own. Two projects in a folder can open the same sheet,
    so one that only this project opens comes before all others.
    """
    with suppress(OSError, ProjectError, IndexError):
        opened = [sheet for sheet in top_level_sheets(project_file)[0] if sheet.is_file()]
        own = (sheet for sheet in opened if _is_same(project_file_of(sheet), project_file))
        return next(own, None) or opened[0]
    return project_file.with_suffix(".kicad_sch")


def project_file_of(sheet: Path) -> Path:
    """The project that opens a root sheet. Its board and its rules are named after it.

    While no project opens the sheet, this is the file that KiCad would look for.
    """
    named = sheet.with_suffix(".kicad_pro")
    others = (path for path in project_files(sheet.parent) if path != named)
    for project_file in (named, *others):
        with suppress(OSError, ProjectError):
            if any(_is_same(root, sheet) for root in top_level_sheets(project_file)[0]):
                return project_file
    return named


def require_own_root(root: Path) -> ProjectRoot:
    """Check that ``root`` is a root sheet of the project in its folder.

    Every write needs this. Sealing a child sheet would remove parts that the rest of the project
    still uses.
    """
    sheet = locate_root(root)
    project_file = project_file_of(sheet)
    if not project_file.is_file():
        owners = [path.name for path in project_files(sheet.parent)]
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
    sheets, notes = top_level_sheets(project_file)
    if not any(opened.is_file() and opened.samefile(sheet) for opened in sheets):
        raise NotRootError(
            f"{sheet.name} isn't the root sheet of {project_file.name}, which opens "
            f"{' and '.join(opened.name for opened in sheets)}; run kt on that sheet or on the "
            "project folder"
        )
    return ProjectRoot(sheet, project_file, tuple(notes))


def find_root(path: Path, called: str = "") -> Path:
    """The root sheet meant by a project folder, a project file, or a sheet.

    ``called`` is what an error message calls the folder instead of its path.
    """
    if not path.is_dir():
        return _root_of_file(path) if path.suffix == ".kicad_pro" else path
    projects = project_files(path)
    roots = [sheet for sheet in map(root_sheet_of, projects) if sheet.is_file()]
    if len(roots) != 1:
        raise ProjectError(_why_not_one(path, called, projects, len(roots)))
    return roots[0]


def _root_of_file(project_file: Path) -> Path:
    """The root sheet of a project file, refusing one that only opens another project's sheets."""
    sheet = root_sheet_of(project_file)
    if project_file.is_file() and sheet.is_file():
        other = project_file_of(sheet)
        if other.is_file() and not _is_same(other, project_file):
            raise ProjectError(
                f"{project_file.name} opens the same sheet as {other.name}, and kt takes "
                f"{sheet.name} for that project; name {other.name} instead"
            )
    return sheet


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
    if not project_files(sheet.parent):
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
            name for name in folders if not is_side_copy(name) and not project_files(here / name)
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
    """Other projects in the same folder; KiCad gives them the same library tables.

    A project file without a sheet or a board is no project, unless it lists a sheet, which may come
    back. One that can't be read is a project too, because it may list some.
    """

    def is_project(other: Path) -> bool:
        try:
            if listed_sheets(other):
                return True
        except (OSError, ProjectError):
            return True
        return any(other.with_suffix(end).is_file() for end in (".kicad_sch", ".kicad_pcb"))

    return [
        other
        for other in project_files(project_file.parent)
        if not (project_file.is_file() and other.samefile(project_file)) and is_project(other)
    ]


@dataclass
class SheetTree:
    """Every schematic file a project opens, and every link between them that is unsafe.

    ``complete`` is false when a sheet couldn't be read, so whatever it uses is
    unknown. ``links`` are file-system links on the way to a sheet. ``places`` has the path of
    identifiers that leads to each use of a sheet. ``roots`` are the sheets that KiCad opens first,
    what the project calls them. Since KiCad 10 a project can have several. ``soldered`` has the
    sheets whose parts get onto the board, each with those of its places where they do. A sheet can
    be set to stay off the board, and then so do the ones below it. ``outside`` are those that lie
    beside the project folder in the same Git repository, as their paths are written. ``gone`` says
    which top-level sheets the project file still lists, although they don't exist.
    """

    sheets: list[Path] = field(default_factory=list)
    problems: list[Diagnostic] = field(default_factory=list)
    links: list[Path] = field(default_factory=list)
    places: dict[Path, list[str]] = field(default_factory=dict)
    roots: dict[Path, RootSheet] = field(default_factory=dict)
    soldered: dict[Path, list[str]] = field(default_factory=dict)
    outside: dict[str, Path] = field(default_factory=dict)
    gone: list[str] = field(default_factory=list)
    complete: bool = True


def _roots(sheet: Path, project_file: Path) -> dict[str, RootSheet]:
    """All root sheets of the project that opens this one, with what the project file calls them.

    A sheet that no project opens is on its own.
    """
    with suppress(OSError, ProjectError):
        sheets = top_level_sheets(project_file)[0]
        found = {Path(os.path.relpath(path, sheet.parent)): it for path, it in sheets.items()}
        if Path(sheet.name) in found:
            return {path.as_posix(): it for path, it in found.items()}
    return {sheet.name: RootSheet(sheet.stem)}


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


def read_sheet_tree(
    root: Path, read_text: ReadText = read_utf8, project_file: Path | None = None
) -> SheetTree:
    """Follow sub-sheet references from ``root`` and the project's other root sheets.

    Each file is listed exactly once. A sheet's file name is relative to the folder of the file
    that names it. Without a ``project_file`` it is that of ``project_file_of``.
    """
    root = root.resolve()
    folder = root.parent
    project_file = project_file.resolve() if project_file else project_file_of(root)
    files = ProjectFiles(folder, repository=repository_of(folder))
    tree = SheetTree(links=files.links, outside=files.outside)
    seen: set[Path] = set()
    worklist: list[Path] = []
    inside: dict[Path, list[tuple[str, Path]]] = {}
    left_out: set[str] = set()

    def problem(message: str, path: Path, code: str) -> None:
        found = Diagnostic("error", message, path, code)
        if found not in tree.problems:
            tree.problems.append(found)

    def follow(sheet: str, by: Path, base: Path) -> Path | None:
        """The file of a sheet that another file names, also if only this computer finds it."""
        kind = "top-level " if by == project_file else "sub-"
        try:
            found = files.find(sheet, base)
        except PathError as error:
            is_missing = error.code == "missing-path"
            if is_missing and by == project_file:
                tree.gone.append(f"{by.name} lists {sheet}, which doesn't exist")
                return None
            what = "is missing" if is_missing else "others can't open"
            problem(f"{by.name} has a {kind}sheet that {what}: {error}", by, error.code)
            found = (base / sheet).resolve()
            if not (found.is_file() and found.is_relative_to(folder)):
                tree.complete = False
                return None
        worklist.append(found)
        return found

    roots: dict[Path, RootSheet] = {}
    for written, called in _roots(root, project_file).items():
        if sheet := root if written == root.name else follow(written, project_file, folder):
            roots[sheet] = called
    worklist[:] = reversed(roots)
    while worklist:
        current = worklist.pop()
        if current in seen:
            continue
        seen.add(current)
        try:
            text = read_text(current)
            children = [*zip(child_sheet_ids(text), sheet_files(text), strict=True)]
            left_out |= unsoldered_child_sheets(text)
            check_sheet(text)
        except (SExprError, UnicodeError) as error:
            problem(f"invalid schematic {current.name}: {error}", current, "invalid-schematic")
            tree.complete = False
            continue
        tree.sheets.append(current)
        for identifier, name in children:
            if child := follow(name, current, current.parent):
                inside.setdefault(current, []).append((identifier, child))
    for sheet, called in roots.items():
        if sheet in tree.sheets:
            start = called.identifier or document_id(read_text(sheet))
            tree.roots[sheet] = called._replace(identifier=start)
            for place, paths in _places(sheet, start, inside).items():
                tree.places.setdefault(place, []).extend(paths)
    for sheet in tree.sheets:
        places = tree.places.get(sheet, [])
        soldered = [path for path in places if left_out.isdisjoint(path.split("/"))]
        if soldered or not places:
            tree.soldered[sheet] = soldered
    return tree


def with_every_use(tree: SheetTree, sheets: Mapping[Path, str]) -> dict[Path, str]:
    """The sheets with what KiCad 6 kept in the root sheet about the parts on all of them.

    This is only to read, because KiCad 6 couldn't.
    """
    kept = kept_by_kicad_6(next(iter(sheets.values()), "(kicad_sch)"))
    if not kept:
        return dict(sheets)
    return {
        sheet: with_kept_fields(text, tree.places.get(sheet, ()), kept)
        for sheet, text in sheets.items()
    }


def read_sheets(tree: SheetTree) -> dict[Path, str]:
    """The text of every sheet, with every use of it. See ``with_every_use``."""
    return with_every_use(tree, {sheet: read_utf8(sheet) for sheet in tree.sheets})


def project_schematics(
    root: Path,
    read_text: ReadText = read_utf8,
    project_file: Path | None = None,
    *,
    may_lack_sheets: bool = False,
) -> SheetTree:
    """The sheets of a project that kt may change, or an error when one is unsafe.

    One that doesn't exist is an error too, unless the project ``may_lack_sheets``.
    """
    tree = read_sheet_tree(root, read_text, project_file)
    for problem in tree.problems:
        if not (may_lack_sheets and problem.code == "missing-path"):
            raise ProjectError(problem.message)
    if tree.links:
        link = tree.links[0]
        raise ProjectError(
            f"{link.name} is a link to {link.resolve()}; kt doesn't change files through links"
        )
    if tree.outside:
        raise ProjectError(
            f"the sheet {next(iter(tree.outside))} is outside the project folder, where another "
            "project may use it too, so kt doesn't change it"
        )
    return tree


def placed_ids(sheets: list[Path]) -> list[str]:
    """Every placed symbol's lib_id across the given sheets, in order."""
    return [lib_id for sheet in sheets for lib_id in find_lib_ids(read_utf8(sheet))]

"""The libraries of footprints that a design names without one."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from itertools import chain, count
from pathlib import Path

from kicad_terrarium.core.discover import footprint_words, parts_by_field
from kicad_terrarium.core.footprints import board_footprints, placed_parts, read_board
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_DIRECTORY
from kicad_terrarium.core.models import FootprintId, SymbolId
from kicad_terrarium.core.portable import existing_spelling
from kicad_terrarium.core.project import own_entries
from kicad_terrarium.core.sexpr import Word, apply_replacements
from kicad_terrarium.core.tables import validate_library_nickname

OF_THE_BOARD = "Board"
IN_THE_FOLDER = "Project"


def why_unreadable(
    part: str, read: Callable[[str], SymbolId | FootprintId] = FootprintId.parse
) -> str:
    """Why no library can have a footprint of this name, or nothing if one can.

    With ``SymbolId.parse`` as ``read`` it is about a symbol.
    """
    try:
        validate_library_nickname(read(part).library)
    except ValueError as error:
        return str(error)
    return ""


def name_alone(footprint: str) -> str | None:
    """The name of a footprint whose library is missing, or None if it names one."""
    library, colon, name = footprint.partition(":")
    return (name if colon else library) if not library or not colon else None


def free_name(name: str, libraries: Collection[str]) -> str:
    """The name itself, or with a number if one of the user's libraries is called like it."""
    taken = {library.casefold() for library in libraries}
    numbered = (f"{name}_{number}" for number in count(2))
    return next(free for free in chain([name], numbered) if free.casefold() not in taken)


def is_made_up(library: str) -> bool:
    """Whether kt itself thought of this name, for footprints that had no library."""
    return re.sub(r"_\d+$", "", library) in (OF_THE_BOARD, IN_THE_FOLDER)


def loose_footprints(project_dir: Path) -> dict[str, list[Path]]:
    """The footprint files anywhere in a project's folder, by their names, without kt's own copies.

    A download of one part often stays in the project like this, with a symbol that names its
    footprint and no library. Files that are the same count as one.
    """
    managed = existing_spelling(project_dir, project_dir / TERRARIUM_LIBRARY_DIRECTORY)
    found: dict[str, dict[bytes, Path]] = {}
    for file in own_entries(project_dir):
        if file.suffix == ".kicad_mod" and not file.is_relative_to(managed) and file.is_file():
            if file.resolve().is_relative_to(project_dir):
                found.setdefault(file.stem, {}).setdefault(file.read_bytes(), file)
    return {name: list(files.values()) for name, files in found.items()}


def full_names(
    sheets: Mapping[Path, str],
    board: str | None,
    libraries: Mapping[str, Path],
    original: Callable[[str], str],
    loose: Callable[[str], Path | None] = lambda _name: None,
    keep: Collection[str] = (),
    of_the_board: str = OF_THE_BOARD,
) -> dict[str, str]:
    """The names with a library for those footprints of the parts that have none.

    KiCad takes such a footprint from the first library that has one of that name, which can be
    another one on every computer. The board often still knows where its copy is from. If the part
    isn't there, the only footprint of that name is meant, whether another part has it or one of
    the ``libraries``. A library and the project's own copy of it count as one, and ``original``
    has the name of the first. If none has it, the ``loose`` file of that name is, which lies in the
    project's folder or in the user's downloads. That and a copy on the board that has no library
    either belong to libraries of kt's own, ``IN_THE_FOLDER`` and ``of_the_board``. Names that stay
    unclear are left out, and so are those that would become one of ``keep``.
    """
    written = parts_by_field(sheets, "footprint")
    bare = {name: parts for name, parts in written.items() if name_alone(name) is not None}
    if not bare:
        return {}
    placed: dict[str, set[str]] = {}
    for reference, footprint in placed_parts(read_board(board)) if board else ():
        placed.setdefault(reference, set()).add(footprint)
    used = {name for name in (*written, *set().union(*placed.values())) if name_alone(name) is None}
    found: dict[str, str] = {}
    for bare_name, parts in bare.items():
        name = name_alone(bare_name) or ""
        copies = set().union(*(placed.get(part, ()) for part in parts))
        meant = {copy if name_alone(copy) is None else f"{of_the_board}:{name}" for copy in copies}
        if not copies:
            meant = {other for other in used if other.partition(":")[2] == name} | {
                f"{library}:{name}"
                for library, folder in libraries.items()
                if (folder / f"{name}.kicad_mod").is_file()
            }
            meant -= {first for other in meant if (first := original(other)) != other}
            if not meant and loose(name) is not None:
                meant = {f"{IN_THE_FOLDER}:{name}"}
        if len(meant) != 1:
            continue
        [full] = meant
        if full.partition(":")[2] == name and full not in keep and not why_unreadable(full):
            found[bare_name] = full
    return found


def _renamed(text: str, words: Collection[Word], names: Mapping[str, str]) -> str:
    return apply_replacements(
        text, [word.replaced_by(names[word.text]) for word in words if word.text in names]
    )


def name_in_sheet(text: str, names: Mapping[str, str]) -> str:
    """A sheet whose parts say which library their footprint is from."""
    return _renamed(text, footprint_words(text), names) if names else text


def name_on_board(text: str, names: Mapping[str, str], of_the_board: str = OF_THE_BOARD) -> str:
    """A board whose copies without a library are from ``of_the_board``, if a part asks for it."""
    own = {
        name_alone(name): full
        for name, full in names.items()
        if full.partition(":")[0] == of_the_board
    }
    if not own:
        return text
    heads = [word for item in board_footprints(read_board(text)) for word in item.words[:1]]
    full = {word.text: own[name] for word in heads if (name := name_alone(word.text)) in own}
    return _renamed(text, heads, full)

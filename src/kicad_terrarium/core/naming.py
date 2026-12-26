"""The libraries of footprints that a design names without one."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from pathlib import Path

from kicad_terrarium.core.discover import footprint_words, parts_by_field
from kicad_terrarium.core.footprints import board_footprints, placed_parts, read_board
from kicad_terrarium.core.models import FootprintId
from kicad_terrarium.core.sexpr import Word, apply_replacements
from kicad_terrarium.core.tables import validate_library_nickname

OF_THE_BOARD = "Board"


def why_unreadable(footprint: str) -> str:
    """Why no library can have a footprint of this name, or nothing if one can."""
    try:
        validate_library_nickname(FootprintId.parse(footprint).library)
    except ValueError as error:
        return str(error)
    return ""


def _alone(footprint: str) -> str | None:
    """The name of a footprint whose library is missing, or None if it names one."""
    library, colon, name = footprint.partition(":")
    return (name if colon else library) if not library or not colon else None


def full_names(
    sheets: Mapping[Path, str],
    board: str | None,
    libraries: Mapping[str, Path],
    keep: Collection[str] = (),
) -> dict[str, str]:
    """The names with a library for those footprints of the parts that have none.

    KiCad takes such a footprint from the first library that has one of that name, which can be
    another one on every computer. The board often still knows where its copy is from. If the part
    isn't there, the only footprint of that name is meant, whether another part has it or one of
    the ``libraries``. A copy on the board that
    has no library either belongs to one of kt's own, ``OF_THE_BOARD``. Names that stay unclear
    are left out, and so are those that would become one of ``keep``.
    """
    written = parts_by_field(sheets, "footprint")
    bare = {name: parts for name, parts in written.items() if _alone(name) is not None}
    if not bare:
        return {}
    placed: dict[str, set[str]] = {}
    for reference, footprint in placed_parts(read_board(board)) if board else ():
        placed.setdefault(reference, set()).add(footprint)
    used = {name for name in (*written, *set().union(*placed.values())) if _alone(name) is None}
    found: dict[str, str] = {}
    for bare_name, parts in bare.items():
        name = _alone(bare_name)
        copies = set().union(*(placed.get(part, ()) for part in parts))
        meant = {copy if _alone(copy) is None else f"{OF_THE_BOARD}:{name}" for copy in copies}
        if not copies:
            meant = {other for other in used if other.partition(":")[2] == name} | {
                f"{library}:{name}"
                for library, folder in libraries.items()
                if (folder / f"{name}.kicad_mod").is_file()
            }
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


def name_on_board(text: str, names: Mapping[str, str]) -> str:
    """A board whose copies without a library are from ``OF_THE_BOARD``, if a part asks for it."""
    own = {_alone(name): full for name, full in names.items() if _is_from_board(full)}
    if not own:
        return text
    heads = [word for item in board_footprints(read_board(text)) for word in item.words[:1]]
    full = {word.text: own[name] for word in heads if (name := _alone(word.text)) in own}
    return _renamed(text, heads, full)


def _is_from_board(footprint: str) -> bool:
    return footprint.partition(":")[0] == OF_THE_BOARD

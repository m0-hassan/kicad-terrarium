"""Exact discovery and rewriting of KiCad footprint and 3D-model references."""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from functools import partial
from pathlib import PurePosixPath

from kicad_terrarium.core.discover import footprint_words, variant_footprints
from kicad_terrarium.core.sexpr import (
    Node,
    Replacement,
    SExprError,
    Word,
    apply_replacements,
    parse,
)

EMBEDDED_PREFIX = "kicad-embed://"
_FOOTPRINT_HEADS = ("footprint", "module")
_STOCK_MODEL = re.compile(
    r"\$[{(]?(?:KICAD\w*_3DMODEL_DIR|KISYS3DMOD)[})]?(?:[/\\](?P<tail>.*)|$)", re.DOTALL
)
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def read_board(text: str) -> Node:
    return parse(text, "kicad_pcb")


def read_footprint(text: str, *, everything: bool = False) -> Node:
    """The footprint in a ``.kicad_mod`` file, whichever way it is wrapped.

    KiCad 5 called the form ``module``. KiCad 11 puts the footprint inside a
    ``kicad_footprint_lib`` form. Positions are only there with ``everything``.
    """
    root = parse(text, *_FOOTPRINT_HEADS, "kicad_footprint_lib", everything=everything)
    if root.head != "kicad_footprint_lib":
        return root
    found = root.all("footprint")
    if len(found) != 1:
        raise SExprError(f"expected one footprint in the file, found {len(found)}")
    return found[0]


def board_footprints(board: Node) -> list[Node]:
    return board.all(*_FOOTPRINT_HEADS)


def copper_layers(pad: Node) -> set[str]:
    """The layers on which a pad has copper. Without a list of layers it has some on all."""
    layers = pad.first("layers")
    if layers is None:
        return {"*.Cu"}
    return {word.text for word in layers.words if word.text.endswith(".Cu")}


def _soldered_pads(footprint: Node) -> list[Node]:
    """The pads with copper. A hole without plating has none that a pin could be soldered to."""
    return [
        pad for pad in footprint.all("pad") if pad.text(1) != "np_thru_hole" and copper_layers(pad)
    ]


def is_outline(footprint: Node) -> bool:
    """Whether a footprint only shows where a part is, and nothing gets soldered there."""
    return not _soldered_pads(footprint)


def lead_pads(footprint: Node) -> list[Node]:
    """The pads that a pin can connect to.

    KiCad takes the number away from a pad without copper, such as an opening in the solder
    paste, and from a hole without plating.
    """
    return [pad for pad in _soldered_pads(footprint) if pad.text()]


def pad_names(footprint: Node) -> list[str]:
    """The numbers or names of the pads that a pin can connect to, each once."""
    return list(dict.fromkeys(pad.text() or "" for pad in lead_pads(footprint)))


def placed_reference(footprint: Node) -> str:
    """The reference of a part on the board, which KiCad 7 and older kept in a text."""
    for field in footprint.all("property", "fp_text"):
        if (field.text() or "").casefold() == "reference":
            return field.text(1) or ""
    return ""


def linked_copies(copies: list[Node]) -> list[Node]:
    """The copies of a footprint that belong to a symbol, or all of them if none does.

    KiCad takes the link away from a footprint that was pasted beside the real one.
    """
    return [footprint for footprint in copies if footprint.value_of("path")] or copies


def placed_parts(board: Node) -> dict[tuple[str, str], list[Node]]:
    """The copies of each part on a board, by its reference and footprint.

    There can be several, as on a panel.
    """
    placed: dict[tuple[str, str], list[Node]] = {}
    for footprint in board_footprints(board):
        part = placed_reference(footprint), footprint.text() or ""
        placed.setdefault(part, []).append(footprint)
    return {part: linked_copies(copies) for part, copies in placed.items()}


def shared_pads(copies: list[Node]) -> frozenset[str]:
    """The pads that every copy of a part has."""
    return frozenset.intersection(*map(frozenset, map(pad_names, copies)))


def linked_library(footprint: Node) -> str:
    """The library a board footprint came from, or nothing for a one-off footprint."""
    library, separator, _name = (footprint.text() or "").partition(":")
    return library if separator else ""


def board_footprint_words(text: str) -> list[Word]:
    """Every place in a board that names a library footprint, in source order."""
    words: list[Word] = []
    for footprint in board_footprints(read_board(text)):
        words += (word for word in footprint.words[:1] if ":" in word.text)
        words += (word for word in variant_footprints(footprint) if word.text)
    return words


def board_footprint_ids(text: str) -> list[str]:
    return [word.text for word in board_footprint_words(text)]


def _repoint(
    words: Iterable[Word], mapping: Mapping[str, str], staying: Collection[str]
) -> list[Replacement]:
    """Move footprint IDs to other libraries, except those that are ``staying``."""
    moved: list[Replacement] = []
    for word in words:
        library, separator, name = word.text.partition(":")
        new = mapping.get(library, library)
        if separator and new != library and word.text not in staying:
            moved.append(word.replaced_by(f"{new}:{name}"))
    return moved


def repoint_schematic_footprints(
    text: str, mapping: Mapping[str, str], staying: Collection[str] = ()
) -> str:
    """Move every footprint a schematic names, including overrides and variants."""
    return apply_replacements(text, _repoint(footprint_words(text), mapping, staying))


def model_words(footprint: Node) -> list[Word]:
    """The file of each 3D model. KiCad 11's extruded bodies have no file."""
    return [model.words[0] for model in footprint.all("model") if model.words]


def is_stock_model_path(path: str) -> bool:
    """Whether a model path starts with the folder of KiCad's own models."""
    return _STOCK_MODEL.match(path) is not None


def stock_model_tail(path: str) -> str:
    """The part of a stock model path below KiCad's own model folder."""
    match = _STOCK_MODEL.match(path)
    tail = (match["tail"] or "") if match is not None else path
    return PurePosixPath(tail.replace("\\", "/").strip("/")).as_posix()


def is_embedded_model_path(path: str) -> bool:
    """Whether a model is stored inside its KiCad document."""
    return path.startswith(EMBEDDED_PREFIX)


def embedded_files(owner: Node) -> dict[str, bool]:
    """Files stored in a footprint or board, and whether each one has usable data.

    KiCad compresses the data with Zstandard, which older Pythons can't unpack.
    The start of the data is still enough to tell real content from a stub.
    """
    found: dict[str, bool] = {}
    for holder in owner.all("embedded_files"):
        for file in holder.all("file"):
            name = file.value_of("name")
            if name is None:
                continue
            data = file.first("data")
            encoded = "".join(word.text for word in data.words) if data is not None else ""
            try:
                content = base64.b64decode(encoded.strip("|"), validate=True)
            except (binascii.Error, ValueError):
                content = b""
            found[name] = found.get(name, False) or content.startswith(_ZSTD_MAGIC)
    return found


def board_models(board: Node) -> Iterator[tuple[Node, dict[str, bool]]]:
    """Each footprint on a board with the embedded files it can use.

    A board keeps shared data once, and a footprint may only name it. The result
    says whether the data is really there.
    """
    shared = embedded_files(board)
    for footprint in board_footprints(board):
        own = embedded_files(footprint)
        names = {*own, *shared}
        yield footprint, {n: own.get(n, False) or shared.get(n, False) for n in names}


def _new_models(footprint: Node, decide: Callable[[str], str]) -> list[Replacement]:
    changed = ((word, decide(word.text)) for word in model_words(footprint))
    return [word.replaced_by(new) for word, new in changed if new != word.text]


def rewrite_model_paths(text: str, decide: Callable[[str], str]) -> str:
    """Give each 3D model of a footprint file the path that ``decide`` wants for it."""
    return apply_replacements(text, _new_models(read_footprint(text), decide))


def same_footprint(first: str, second: str) -> bool:
    """Whether two files have the same footprint, wherever the paths to its 3D models lead."""
    try:
        plain = {
            rewrite_model_paths(text, lambda _path: "").replace("\r\n", "\n")
            for text in (first, second)
        }
    except SExprError:
        return False
    return len(plain) == 1


def rewrite_board_assets(
    text: str,
    library_mapping: Mapping[str, str],
    decide: Callable[[str, str], str],
    staying: Collection[str] = (),
) -> str:
    """Move a board's footprint links, and give each 3D model a path by its footprint's ID."""
    replacements = _repoint(board_footprint_words(text), library_mapping, staying)
    for footprint in board_footprints(read_board(text)):
        replacements += _new_models(footprint, partial(decide, footprint.text() or ""))
    return apply_replacements(text, replacements)

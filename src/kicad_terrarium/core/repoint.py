"""Exact-span library nickname changes for schematic references."""

from __future__ import annotations

from kicad_terrarium.core.discover import lib_id_word, read_schematic, symbol_name
from kicad_terrarium.core.sexpr import Node, Replacement, apply_replacements


class CacheConflictError(ValueError):
    """A schematic holds two different copies of what is, or would become, one symbol."""


def _with_leading_space(text: str, node: Node) -> tuple[int, int]:
    """The form's span plus the line break and indentation in front of it."""
    start = node.start
    while text[start - 1] in " \t":
        start -= 1
    if text[start - 1] == "\n":
        start -= 2 if text[start - 2] == "\r" else 1
    return start, node.end


def repoint_libraries(text: str, mapping: dict[str, str]) -> str:
    """Atomically move placed symbols and their cached copies to other nicknames.

    Everything else that mentions an old nickname is deliberately untouched:
    descriptions, values, and the design-block links of groups.

    KiCad keeps one cached copy per symbol name and silently uses the last one
    when a file has two. A rename that would create a second copy therefore drops
    it when both are identical and is refused when they differ.
    """
    root = read_schematic(text)
    replacements: list[Replacement] = []

    def renamed(value: str) -> str:
        library, separator, symbol = value.partition(":")
        return f"{mapping.get(library, library)}:{symbol}" if separator else value

    for placement in root.all("symbol"):
        word = lib_id_word(placement)
        if (new := renamed(word.text)) != word.text:
            replacements.append(word.replaced_by(new))

    cached: dict[str, tuple[str, str]] = {}
    for symbol in (item for cache in root.all("lib_symbols") for item in cache.all("symbol")):
        name = symbol.word()
        if name is None:
            continue
        old, new = name.text, renamed(name.text)
        block = text[symbol.start : name.start] + text[name.end : symbol.end]
        twin = cached.get(symbol_name(new))
        if twin is not None and twin[1] != block:
            copies = f"{twin[0]} and {old}" if twin[0] != old else f"two copies of {old}"
            raise CacheConflictError(f"the schematic's own copies differ: {copies}")
        if twin is not None and (old != new or twin[0] != new):
            replacements.append((*_with_leading_space(text, symbol), ""))
            continue
        cached[symbol_name(new)] = (old, block)
        if new != old:
            replacements.append(name.replaced_by(new))
    return apply_replacements(text, replacements)

"""Exact-span library nickname changes for schematics and design rules."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from fnmatch import fnmatchcase

from kicad_terrarium.core.discover import lib_id_word, read_schematic, symbol_name
from kicad_terrarium.core.sexpr import Node, Replacement, apply_replacements

_RULE_WORD = re.compile(r'^[ \t]*#.*$|"(?:[^"\\]|\\.)*"|[^\s()"]+', re.MULTILINE)
_RULE_TEXT = re.compile(r"(Library_Link\s*[=!]=\s*)?'([^'\r\n]*)'")


class CacheConflictError(ValueError):
    """A schematic holds two different copies of what is, or would become, one symbol."""


class RuleError(ValueError):
    """A design rule would mean other footprints after a library gets a new name."""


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

    A placement can name its copy in ``lib_name``. KiCad leaves the library out there,
    but older versions wrote it in some files, and the copy is found by the exact name.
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
        names = (node.word() for node in placement.all("lib_name"))
        for word in (lib_id_word(placement), *names):
            if word is not None and (new := renamed(word.text)) != word.text:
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


def _covers(pattern: str, footprint: str) -> bool:
    """Whether a rule's text means a footprint. ``*`` and ``?`` stand for any characters."""
    return fnmatchcase(footprint.casefold(), pattern.casefold().replace("[", "[[]"))


def repoint_rules(text: str, mapping: Mapping[str, str], used: Iterable[str]) -> str:
    """Let custom design rules that name a footprint's library follow it to its new nickname.

    ``used`` are the footprints of the project under their old names. A pattern that would
    stop covering one of them, or start to, is refused, because the board would then pass a
    check that its designer wanted to fail. A rule that has the new nickname already is what
    a seal that was cut off has left.

    Quotes only belong together inside one word of the file. An apostrophe in a rule's name
    doesn't open one, and comments are left alone.
    """
    moved = [(name, name.partition(":")[0]) for name in used]

    def follow(match: re.Match[str]) -> str:
        link, written = match[1] or "", match[2]
        library, separator, name = written.partition(":")
        if (not separator and not link) or library in mapping.values():
            return match[0]
        new = f"{mapping[library]}:{name}" if separator and library in mapping else written
        for footprint, old in moved:
            after = f"{mapping[old]}{footprint[len(old) :]}" if old in mapping else footprint
            if _covers(written, footprint) == _covers(new, after):
                continue
            verb = "no longer" if _covers(written, footprint) else "suddenly"
            raise RuleError(
                f"the rule for '{written}' would {verb} cover {footprint} under its new name "
                f"{after}; write the library's full name in the rule, or * for any library"
            )
        return f"{link}'{new}'"

    def rewrite(match: re.Match[str]) -> str:
        word = match[0]
        return word if word.lstrip().startswith("#") else _RULE_TEXT.sub(follow, word)

    return _RULE_WORD.sub(rewrite, text)

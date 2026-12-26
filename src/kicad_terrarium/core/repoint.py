"""Exact-span library nickname changes for schematics and design rules."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from fnmatch import fnmatchcase

from kicad_terrarium.core.definitions import footprint_field, footprint_name
from kicad_terrarium.core.discover import (
    cached_symbols,
    lib_id_word,
    placed_symbols,
    read_schematic,
    symbol_name,
)
from kicad_terrarium.core.sexpr import Node, Replacement, apply_replacements

_RULE_WORD = re.compile(r'^[ \t]*#.*$|"(?:[^"\\]|\\.)*"|[^\s()"]+', re.MULTILINE)
_LIBRARY_TEXT = re.compile(
    r"""Library_Link[\s)]*[=!]=[\s(]*'(?P<right>[^'\r\n]*)'
    | '(?P<left>[^'\r\n]*)'(?=[\s)]*[=!]=[\s(]*[AB]\.Library_Link)
    | (?:memberOfFootprint|(?:inside|intersects)(?:Front|Back)?Courtyard)\s*\([\s(]*
      '(?P<argument>[^'\r\n]*)'
    | '[^'\r\n]*'""",
    re.IGNORECASE | re.VERBOSE,
)


class CacheConflictError(ValueError):
    """A schematic holds two different copies of what is, or would become, one symbol."""


class RuleError(ValueError):
    """A rule or a component class would mean other footprints after a library gets a new name."""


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


def repoint_default_footprints(text: str, asked: Mapping[str, str]) -> str:
    """Let a sheet's copies of symbols ask for the footprint that their library names now.

    ``asked`` has it for each symbol ID. KiCad compares every copy with its library, and the
    footprint is part of that. A copy that asks for one of another name differs anyway, so it
    stays.
    """
    wanted = {item.definition: asked.get(str(item.symbol_id)) for item in placed_symbols(text)}
    replacements: list[Replacement] = []
    for name, symbol in cached_symbols(text):
        field, new = footprint_field(symbol), wanted.get(name)
        if field is None or not new or field.text == new:
            continue
        if footprint_name(field.text) == footprint_name(new):
            replacements.append(field.replaced_by(new))
    return apply_replacements(text, replacements)


def _named_library(match: re.Match[str]) -> tuple[str, str] | None:
    """The group of a rule's text that names a footprint with its library, and what it says.

    Only the property ``Library_Link`` and a few functions of KiCad compare with that name. A
    function also takes a reference, which has no colon. The same text can be the name of a net
    or of anything else, which keeps its name.
    """
    group = match.lastgroup
    if group is None or (group == "argument" and ":" not in match[group]):
        return None
    return group, match[group]


def _covers(pattern: str, footprint: str) -> bool:
    """Whether a rule's text means a footprint. ``*`` and ``?`` stand for any characters."""
    return fnmatchcase(footprint.casefold(), pattern.casefold().replace("[", "[[]"))


def _changed_cover(
    written: str,
    new: str,
    mapping: Mapping[str, str],
    used: Iterable[str],
    earlier: Mapping[str, str],
    staying: Collection[str],
) -> str | None:
    """How a pattern would treat a used footprint once libraries have their new names.

    It may still mean a footprint by the name that its library had before an earlier seal. Those
    that are ``staying`` keep their name.
    """
    former = {new: old for old, new in earlier.items()}
    for footprint in used:
        library, _separator, name = footprint.partition(":")
        before = f"{former.get(library, library)}:{name}"
        after = f"{mapping.get(library, library)}:{name}"
        after = footprint if footprint in staying else after
        covered = _covers(written, before) or _covers(written, footprint)
        if covered != _covers(new, after):
            verb = "no longer" if covered else "suddenly"
            return f"'{written}' would {verb} cover {before} under its new name {after}"
    return None


def check_component_classes(
    rules: Iterable[tuple[str, str]],
    mapping: Mapping[str, str],
    used: Iterable[str],
    earlier: Mapping[str, str],
    staying: Collection[str] = (),
) -> None:
    """Refuse new library names that would take parts out of a component class, or add some.

    The conditions are in the project file, which kt never writes. ``earlier`` is explained
    in ``repoint_rules``.
    """
    used = list(used)
    for name, rule in rules:
        for named in filter(None, map(_named_library, _LIBRARY_TEXT.finditer(rule))):
            written = named[1]
            if written.partition(":")[0] in mapping.values():
                continue
            if problem := _changed_cover(written, written, mapping, used, earlier, staying):
                raise RuleError(
                    f"the component class {name}: {problem}; write the new name in Board Setup > "
                    "Component Classes, or * instead of the library, and seal again"
                )


def repoint_rules(
    text: str,
    mapping: Mapping[str, str],
    used: Iterable[str],
    earlier: Mapping[str, str],
    staying: Collection[str] = (),
) -> str:
    """Let custom design rules that name a footprint's library follow it to its new nickname.

    ``used`` are the footprints of the project under their old names. A pattern that would
    stop covering one of them, or start to, is refused, because the board would then pass a
    check that its designer wanted to fail. A rule that has the new nickname already is what
    a seal that was cut off has left, and one that names a footprint in ``staying`` is right.

    ``earlier`` are the new names that libraries got when the project was sealed before. A
    rule that somebody added since then can still have an old name, and means the library that
    had it. If the project uses the original again as well, no single name covers both.

    Quotes only belong together inside one word of the file. An apostrophe in a rule's name
    doesn't open one, and comments are left alone.
    """
    used = list(used)
    kept = {footprint.partition(":")[0] for footprint in used} - mapping.keys()
    names = {old: new for old, new in earlier.items() if old not in kept} | dict(mapping)

    def follow(match: re.Match[str]) -> str:
        named = _named_library(match)
        if named is None:
            return match[0]
        group, written = named
        library, separator, name = written.partition(":")
        if library in mapping.values() or written in staying:
            return match[0]
        new = f"{names[library]}:{name}" if separator and library in names else written
        if problem := _changed_cover(written, new, mapping, used, earlier, staying):
            raise RuleError(
                f"the rule for {problem}; write the library's full name in the rule, or * for "
                "any library"
            )
        start, end = (place - match.start() for place in match.span(group))
        return match[0][:start] + new + match[0][end:]

    def rewrite(match: re.Match[str]) -> str:
        word = match[0]
        return word if word.lstrip().startswith("#") else _LIBRARY_TEXT.sub(follow, word)

    return _RULE_WORD.sub(rewrite, text)

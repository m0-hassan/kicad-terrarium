"""Exact-span library nickname changes for schematics and design rules."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from kicad_terrarium.core.definitions import footprint_field, footprint_name
from kicad_terrarium.core.discover import (
    cached_symbols,
    lib_id_word,
    placed_symbols,
    read_schematic,
    symbol_name,
)
from kicad_terrarium.core.naming import name_alone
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


def repoint_libraries(text: str, mapping: Mapping[str, str], staying: Collection[str] = ()) -> str:
    """Atomically move placed symbols and their cached copies to other nicknames.

    The symbols in ``staying`` keep their full names, although others of their library move.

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
        if not separator or symbol_name(value) in staying:
            return value
        return f"{mapping.get(library, library)}:{symbol}"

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


@dataclass(frozen=True)
class NewNames:
    """How the footprints of a project are called before and after a seal.

    ``libraries`` has the new name of each library. ``used`` are the footprints under their old
    names. ``earlier`` are the new names that libraries got when the project was sealed before. A
    rule that somebody added since then can still have an old name, and means the library that
    had it. Those that are ``staying`` keep their name. The ``unnamed`` ones had no library on the
    board until now, and rules only know them by their name alone.
    """

    libraries: Mapping[str, str]
    used: Collection[str]
    earlier: Mapping[str, str] = field(default_factory=dict)
    staying: Collection[str] = ()
    unnamed: Collection[str] = ()

    def before_and_after(self) -> Iterator[tuple[set[str], str, str]]:
        """For each footprint every old name that a rule can have for it, the main one, the new."""
        former = {new: old for old, new in self.earlier.items()}
        for footprint in self.used:
            library, _separator, name = footprint.partition(":")
            after = f"{self.libraries.get(library, library)}:{name}"
            before = name if footprint in self.unnamed else f"{former.get(library, library)}:{name}"
            known = {before} if footprint in self.unnamed else {before, footprint}
            yield known, before, footprint if footprint in self.staying else after

    def is_new(self, written: str) -> bool:
        """Whether a rule has a library's new name already, also as the start of a pattern.

        A pattern that covers something now isn't new, so it could suddenly cover more.
        """
        library, colon, _name = written.partition(":")
        names = self.libraries.values()
        if colon or library in names:
            return library in names
        known = set().union(*(known for known, _before, _after in self.before_and_after()))
        covers_nothing = not any(_covers(written, name) for name in known)
        return written.startswith(tuple(names)) and covers_nothing

    def full_name(self, name: str) -> str | None:
        """The new name of a footprint that had no library."""
        for footprint in self.unnamed:
            library, _separator, alone = footprint.partition(":")
            if alone.casefold() == name.casefold():
                return f"{self.libraries.get(library, library)}:{alone}"
        return None


def _changed_cover(
    written: str,
    new: str,
    names: NewNames,
    full: str = "the library's full name",
    where: str = "in the rule",
) -> str | None:
    """How a pattern would treat a used footprint once libraries have their new names.

    It ends with what to write there instead. A pattern without a colon can still mean the
    beginning of a library's name.
    """
    meant = [
        (name_alone(before) is not None, after.partition(":")[0])
        for known, before, after in names.before_and_after()
        if any(_covers(written, name) for name in known)
    ]
    for known, before, after in names.before_and_after():
        covered = any(_covers(written, name) for name in known)
        if covered != _covers(new, after):
            verb = "no longer" if covered else "suddenly"
            better = f"{full}, or * instead of the library," if covered else full
            if any(is_bare for is_bare, _library in meant):
                libraries = {library for _is_bare, library in meant}
                is_one = len(libraries) == 1 and all(is_bare for is_bare, _library in meant)
                better = f"'{libraries.pop()}:{written}'" if is_one else "each new name"
            return (
                f"'{written}' would {verb} cover {before} under its new name {after}; write "
                f"{better} {where} and seal again"
            )
    return None


def check_component_classes(rules: Iterable[tuple[str, str]], names: NewNames) -> None:
    """Refuse new library names that would take parts out of a component class, or add some.

    The conditions are in the project file, which kt never writes.
    """
    for name, rule in rules:
        for named in filter(None, map(_named_library, _LIBRARY_TEXT.finditer(rule))):
            written = named[1]
            if names.is_new(written):
                continue
            place = "in Board Setup > Component Classes"
            if problem := _changed_cover(written, written, names, "the new name", place):
                raise RuleError(f"the component class {name}: {problem}")


def repoint_rules(text: str, names: NewNames) -> str:
    """Let custom design rules that name a footprint's library follow it to its new nickname.

    A pattern that would stop covering one of the project's footprints, or start to, is refused,
    because the board would then pass a check that its designer wanted to fail. A rule that has
    the new nickname already is what a seal that was cut off has left, and one that names a
    footprint that stays is right. If a sealed project uses the original library again as well, no
    single name covers both.

    Quotes only belong together inside one word of the file. An apostrophe in a rule's name
    doesn't open one, and comments are left alone.
    """
    kept = {footprint.partition(":")[0] for footprint in names.used} - names.libraries.keys()
    renamed = {old: new for old, new in names.earlier.items() if old not in kept}
    renamed |= names.libraries

    def follow(match: re.Match[str]) -> str:
        named = _named_library(match)
        if named is None:
            return match[0]
        group, written = named
        library, separator, name = written.partition(":")
        if names.is_new(written) or written in names.staying:
            return match[0]
        new = f"{renamed[library]}:{name}" if separator and library in renamed else written
        new = new if separator else names.full_name(written) or written
        if problem := _changed_cover(written, new, names):
            raise RuleError(f"the rule for {problem}")
        start, end = (place - match.start() for place in match.span(group))
        return match[0][:start] + new + match[0][end:]

    def rewrite(match: re.Match[str]) -> str:
        word = match[0]
        return word if word.lstrip().startswith("#") else _LIBRARY_TEXT.sub(follow, word)

    return _RULE_WORD.sub(rewrite, text)

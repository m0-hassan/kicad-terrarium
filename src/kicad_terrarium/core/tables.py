"""Read KiCad library tables exactly as strictly as KiCad does, and edit single rows.

KiCad 10 has a separate, stricter reader for tables (``library_table_grammar.h``)
and ignores the whole table when any part of it doesn't fit: an unknown field, a
``#`` comment, even a space before a closing parenthesis. A table that looks fine
to a forgiving reader can therefore leave a project without libraries.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from kicad_terrarium.core.models import LibraryEntry, TableScope
from kicad_terrarium.core.sexpr import Replacement, apply_replacements

MANAGED_DESCRIPTION = "Managed by kicad-terrarium"
KICAD_TYPE = "KiCad"
TABLE_TYPE = "Table"
PROJECT_PREFIX = "${KIPRJMOD}/"
_SAFE_NICKNAME = re.compile(r'^[^<>:"/\\|?*\x00-\x1f]+$')
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)
}


@dataclass(frozen=True)
class _Grammar:
    """KiCad's table syntax. Only quoted values differ between KiCad 10 and 11."""

    version: re.Pattern[str]
    member: re.Pattern[str]


def _grammar(quoted: str) -> _Grammar:
    value = rf'{quoted}|[^\s()"][^\s()]*'
    return _Grammar(
        re.compile(rf"\s*\(version\s+(?:{value})\)\s*", re.ASCII),
        re.compile(rf"\s*\((name|type|uri|options|descr)\s+({value})\)\s*", re.ASCII),
    )


_GRAMMARS = {10: _grammar(r'"[^"]*"'), 11: _grammar(r'"(?:\\.|[^"\\])*"')}
_ROOT = re.compile(r"\((?:sym|fp|design_block)_lib_table")
_ROW_START = re.compile(r"\s*\(\s*lib\s+", re.ASCII)
_FLAG = re.compile(r"\s*(\((hidden|disabled)\))\s*", re.ASCII)
_CLOSE = re.compile(r"\s*\)\s*", re.ASCII)


class TableError(ValueError):
    """KiCad would ignore this library table."""


def portable_project_uri(uri: str) -> bool:
    """Whether a table URI can survive moving the complete project folder.

    KiCad looks up a path without a variable in whichever folder it was started
    from, so only a path that starts at the project folder is safe.
    """
    return uri.startswith(PROJECT_PREFIX) and "$" not in uri[1:] and "\\" not in uri


def validate_library_nickname(name: str) -> str:
    """Return a safe KiCad nickname or raise ``ValueError``.

    Nicknames become both ``library:symbol`` prefixes and local filenames, so
    path separators, colons, control characters, and dot-directory names are
    never valid Terrarium output targets.
    """
    if (
        name != name.strip()
        or name in {"", ".", ".."}
        or name.endswith(".")
        or name.split(".", 1)[0].upper() in _WINDOWS_RESERVED
        or not _SAFE_NICKNAME.fullmatch(name)
    ):
        raise ValueError(f"no library can be called {name!r} on every computer")
    return name


@dataclass
class TableRowSource:
    """One row and where it is written, so an edit can touch only what changes."""

    start: int
    end: int = 0
    values: dict[str, str] = field(default_factory=dict)
    spans: dict[str, tuple[int, int]] = field(default_factory=dict)

    def add(self, name: str, written: str, span: tuple[int, int]) -> None:
        self.values[name] = written[1:-1] if written.startswith('"') else written
        self.spans[name] = span


def _syntax_error(text: str, position: int) -> TableError:
    while position < len(text) and text[position].isspace():
        position += 1
    line = text.count("\n", 0, position) + 1
    found = text[position:].split("\n", 1)[0].strip()[:40]
    detail = f"at {found!r}" if found else "at the end of the file"
    return TableError(f"KiCad ignores this table because of line {line}, {detail}")


def _read_row(text: str, start: int, position: int, grammar: _Grammar) -> TableRowSource:
    row = TableRowSource(start)
    while True:
        if (match := grammar.member.match(text, position)) is not None:
            row.add(match[1], match[2], match.span(2))
        elif (match := _FLAG.match(text, position)) is not None:
            row.add(match[2], match[2], match.span(1))
        else:
            break
        position = match.end()
    if not row.values or _CLOSE.match(text, position) is None:
        raise _syntax_error(text, position)
    row.end = text.index(")", position) + 1
    return row


def _read_rows(text: str, grammar: _Grammar) -> list[TableRowSource]:
    root = _ROOT.match(text)
    if root is None:
        raise _syntax_error(text, 0)
    position = root.end()
    if (version := grammar.version.match(text, position)) is not None:
        position = version.end()
    rows: list[TableRowSource] = []
    while (opened := _ROW_START.match(text, position)) is not None:
        rows.append(_read_row(text, text.index("(", position), opened.end(), grammar))
        position = rows[-1].end
    closed = _CLOSE.match(text, position)
    if closed is None or closed.end() != len(text):
        raise _syntax_error(text, position if closed is None else closed.end())
    return rows


def _form(table_name: str) -> str:
    """The form that a table file consists of: ``sym_lib_table`` in ``sym-lib-table``."""
    return table_name.replace("-", "_")


def read_table_rows(text: str, table_name: str, *, kicad: int = 10) -> list[TableRowSource]:
    """Every row of a table, or a ``TableError`` when KiCad wouldn't use the table.

    KiCad 11 lets a backslash escape a quote inside a value; KiCad 10 doesn't.
    ``kicad`` is the oldest version that has to be able to read the table. A file
    with at most one character counts as an empty table.
    """
    if len(text) <= 1:
        return []
    form, found = _form(table_name), _ROOT.match(text)
    if found is not None and found[0] != f"({form}":
        raise TableError(f"KiCad ignores this table: it is a {found[0][1:]}, not a {form}")
    if kicad > 10 or "\\" not in text:
        return _read_rows(text, _GRAMMARS[min(kicad, 11)])
    newer = _read_rows(text, _GRAMMARS[11])
    try:
        _read_rows(text, _GRAMMARS[10])
    except TableError as error:
        raise TableError(
            "KiCad 10 ignores this table: it can't read quotes inside a value"
        ) from error
    return newer


def parse_library_entries(
    text: str, table_name: str, *, scope: TableScope = "project", kicad: int = 10
) -> list[LibraryEntry]:
    """Every row in table order. A later row replaces an earlier one of the same name."""
    return [
        LibraryEntry(
            nickname=row.values.get("name", ""),
            library_type=row.values.get("type", ""),
            uri=row.values.get("uri", ""),
            scope=scope,
            enabled="disabled" not in row.values,
            hidden="hidden" in row.values,
            description=row.values.get("descr", ""),
        )
        for row in read_table_rows(text, table_name, kicad=kicad)
    ]


def _table_value(value: str) -> str:
    """A quoted value. KiCad 10 can't read a quote or a backslash inside one."""
    if '"' in value or "\\" in value or "\n" in value:
        raise ValueError(f"KiCad can't store this in a library table: {value!r}")
    return f'"{value}"'


@dataclass(frozen=True)
class NewRow:
    """What a project's own row for a library should say."""

    uri: str
    description: str = MANAGED_DESCRIPTION
    hidden: bool = False

    def written(self, name: str) -> str:
        validate_library_nickname(name)
        return (
            f'\t(lib (name {_table_value(name)})(type "{KICAD_TYPE}")'
            f'(uri {_table_value(self.uri)})(options "")'
            f"(descr {_table_value(self.description)}){'(hidden)' if self.hidden else ''})\n"
        )


def _removal(text: str, row: TableRowSource) -> Replacement:
    """Cut a row together with its indentation and line break."""
    start, end = row.start, row.end
    while text[start - 1] in " \t":
        start -= 1
    if text.startswith("\r\n", end):
        end += 2
    elif text.startswith("\n", end):
        end += 1
    return start, end, ""


def remove_rows(text: str, table_name: str, names: Collection[str]) -> str:
    """The table without the rows of these libraries. A row can go over several lines."""
    rows = read_table_rows(text, table_name)
    return apply_replacements(
        text, [_removal(text, row) for row in rows if row.values.get("name") in names]
    )


def _row_edits(row: TableRowSource, wanted: NewRow) -> list[Replacement]:
    """Changes that make a row say exactly this, leaving its other fields alone."""
    edits: list[Replacement] = []
    added = ""
    for name, value in (
        ("type", KICAD_TYPE),
        ("uri", wanted.uri),
        ("descr", wanted.description),
    ):
        if row.values.get(name) == value:
            continue
        if name in row.spans:
            edits.append((*row.spans[name], _table_value(value)))
        else:
            added += f"({name} {_table_value(value)})"
    if wanted.hidden and "hidden" not in row.spans:
        added += "(hidden)"
    for name, unwanted in (("hidden", not wanted.hidden), ("disabled", True)):
        if unwanted and name in row.spans:
            edits.append((*row.spans[name], ""))
    if added:
        edits.append((row.end - 1, row.end - 1, added))
    return edits


def set_rows(text: str | None, table_name: str, wanted: Mapping[str, NewRow]) -> str:
    """The table with these libraries registered as wanted, or a new one with only them."""
    nonportable = [name for name, row in wanted.items() if not portable_project_uri(row.uri)]
    if nonportable:
        raise ValueError(
            "project library URI is not portable for: " + ", ".join(sorted(nonportable))
        )
    if text is None or len(text) <= 1:
        text = f"({_form(table_name)}\n\t(version 7)\n)\n"
    rows = read_table_rows(text, table_name)
    newline = "\r\n" if "\r\n" in text else "\n"
    edits: list[Replacement] = []
    added = ""
    for name, new in wanted.items():
        current = [row for row in rows if row.values.get("name") == name]
        if current:
            edits += (_removal(text, row) for row in current[:-1])
            edits += _row_edits(current[-1], new)
        else:
            added += new.written(name)
    if added:
        close = text.rindex(")")
        separator = "" if text[:close].endswith(("\n", "\r")) else newline
        edits.append((close, close, separator + added.replace("\n", newline)))
    return apply_replacements(text, edits)

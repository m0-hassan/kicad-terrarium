"""Byte-exact symbol extraction from .kicad_sym files.

Symbol blocks are copied verbatim and only the surrounding header is written, so
no field is lost that this code doesn't know about.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.discover import file_version, symbol_name
from kicad_terrarium.core.formats import changed_reading, read_symbol_library
from kicad_terrarium.core.sexpr import Node, SExprError, apply_replacements, parse

DEFAULT_VERSION = "20251024"


class SymbolConflictError(ValueError):
    """Two sources define the same symbol name with different bytes."""


class InheritanceError(ValueError):
    """A symbol inheritance graph contains a cycle."""


class FormatVersionError(ValueError):
    """Symbols from different file formats can't share one library safely."""


@dataclass(frozen=True)
class SymbolDefinition:
    """One symbol block, exactly as written, and the file format it was written for."""

    block: str
    version: str
    origin: Path | None = None

    def same_as(self, other: SymbolDefinition) -> bool:
        """Whether both define the same symbol, whatever their line endings."""
        if self.block.replace("\r\n", "\n") != other.block.replace("\r\n", "\n"):
            return False
        older, newer = sorted((self, other), key=lambda item: int(item.version))
        return changed_reading(older.block, int(older.version), int(newer.version)) is None


def _own_name(symbol: Node) -> str:
    """Libraries rescued by KiCad 5 write ``library:NAME``, and KiCad drops that prefix."""
    written = symbol_name(symbol.words[0].text)
    return written.partition(":")[2] or written


def symbol_blocks(lib_text: str) -> dict[str, str]:
    """Top-level (symbol "NAME" ...) blocks, byte-for-byte, keyed by name."""
    blocks: dict[str, str] = {}
    for symbol in read_symbol_library(lib_text).all("symbol"):
        name = _own_name(symbol)
        block = lib_text[symbol.start : symbol.end]
        if name in blocks and blocks[name] != block:
            raise SymbolConflictError(f"conflicting definitions for symbol {name!r}")
        blocks[name] = block
    return blocks


def _parent_name(block: str) -> str | None:
    parents = parse(block, "symbol").all("extends")
    if not parents:
        return None
    name = parents[-1].text()
    if len(parents) > 1 or name is None:
        raise ValueError("a symbol can only extend one named parent")
    return symbol_name(name)


def extends_closure(wanted: set[str], blocks: dict[str, str]) -> tuple[list[str], set[str]]:
    """Names to vendor: `wanted` plus every transitive (extends ...) parent.

    Stock libraries inherit heavily (OPA2197xD extends NCS2325D, ...); a
    vendored library without the parents parses fine but cannot be drawn.

    Returns (names ordered parents-first, wanted names absent from blocks).
    """
    missing = {name for name in wanted if name not in blocks}
    ordered: list[str] = []
    seen: set[str] = set()
    for name in sorted(wanted - missing):
        chain = [name]
        current = name
        while True:
            parent = _parent_name(blocks[current])
            if parent is None:
                break
            if parent in chain:
                cycle = " -> ".join((*chain, parent))
                raise InheritanceError(f"symbol inheritance cycle: {cycle}")
            if parent not in blocks:
                missing.add(parent)
                break
            chain.append(parent)
            current = parent
        for n in reversed(chain):
            if n not in seen:
                seen.add(n)
                ordered.append(n)
    return ordered, missing


def library_version(lib_text: str) -> str:
    """The `(version N)` of a .kicad_sym file."""
    return str(file_version(read_symbol_library(lib_text)))


def symbol_definitions(lib_text: str, origin: Path | None = None) -> dict[str, SymbolDefinition]:
    """Every top-level symbol with the format version that gives it meaning."""
    version = library_version(lib_text)
    return {
        name: SymbolDefinition(block, version, origin)
        for name, block in symbol_blocks(lib_text).items()
    }


def shared_version(definitions: Mapping[str, SymbolDefinition]) -> str:
    """The newest format among the definitions, if every one keeps its meaning there.

    A library has a single format version. KiCad reads some content differently
    from one version to the next, so an older symbol can't always move up.
    """
    versions = {definition.version for definition in definitions.values()}
    if len(versions) < 2:
        return next(iter(versions), DEFAULT_VERSION)
    newest = max(versions, key=int)
    for name, definition in definitions.items():
        reason = changed_reading(definition.block, int(definition.version), int(newest))
        if reason is not None:
            older = definition.origin or Path("the older library")
            kind = "sch" if older.suffix == ".kicad_sch" else "sym"
            raise FormatVersionError(
                f"{name} is in the older {definition.version} format and can't share a library "
                f"with {newest} symbols: {reason}. Update the older file with "
                f'kicad-cli {kind} upgrade "{older}", then try again'
            )
    return newest


def assemble_library(definitions: Mapping[str, SymbolDefinition]) -> str:
    """A .kicad_sym file holding the definitions in order, each block unchanged."""
    blocks = [definition.block for definition in definitions.values()]
    newline = "\r\n" if any("\r\n" in block for block in blocks) else "\n"
    version = f"\t(version {shared_version(definitions)})"
    generator = '\t(generator "kicad-terrarium")'
    return newline.join(["(kicad_symbol_lib", version, generator, *blocks, ")", ""])


def pluck_symbols(
    source: Mapping[str, SymbolDefinition], wanted: set[str]
) -> tuple[dict[str, SymbolDefinition], set[str]]:
    """Definitions to copy for `wanted`, parents first: ({name: definition}, missing)."""
    ordered, missing = extends_closure(
        wanted, {name: definition.block for name, definition in source.items()}
    )
    return {name: source[name] for name in ordered}, missing


def _with_version(lib_text: str, version: str) -> str:
    """The library with only the number in its header changed."""
    header = read_symbol_library(lib_text).children[0].words[0]
    return lib_text[: header.start] + version + lib_text[header.end :]


def held_definitions(dest_text: str, origin: Path | None) -> dict[str, SymbolDefinition]:
    """What a library that gets new symbols has already. ``origin`` names it in messages."""
    try:
        return symbol_definitions(dest_text, origin)
    except SExprError as error:
        raise SExprError(f"cannot read {origin or 'the destination'}: {error}") from error


def replace_symbols(lib_text: str, changed: Mapping[str, SymbolDefinition]) -> str:
    """The library with another text for some of its symbols, and everything else as it was."""
    symbols = read_symbol_library(lib_text).all("symbol")
    return apply_replacements(
        lib_text,
        [
            (symbol.start, symbol.end, changed[name].block)
            for symbol in symbols
            if (name := _own_name(symbol)) in changed
        ],
    )


def merge_symbols(
    dest_text: str | None,
    additions: Mapping[str, SymbolDefinition],
    origin: Path | None = None,
) -> str:
    """Add definitions to a library, skipping names already present.

    `dest_text` None creates a new library; otherwise existing symbols are left
    byte-for-byte untouched. The header moves up to the newest format involved,
    or the merge is refused when that would change what a symbol means. `origin`
    names the destination in messages.
    """
    if dest_text is None:
        return assemble_library(additions)
    existing = held_definitions(dest_text, origin)
    conflicts = [
        name
        for name, definition in additions.items()
        if name in existing and not existing[name].same_as(definition)
    ]
    if conflicts:
        raise SymbolConflictError(
            f"{origin or 'destination'} already has different definitions for: "
            + ", ".join(sorted(conflicts))
        )
    added = {name: item for name, item in additions.items() if name not in existing}
    if not added:
        return dest_text
    text = _with_version(dest_text, shared_version({**existing, **added}))
    close = parse(text).end - 1
    newline = "\r\n" if "\r\n" in text else "\n"
    body = newline.join(definition.block for definition in added.values())
    separator = "" if text[:close].endswith(("\n", "\r")) else newline
    return text[:close] + separator + body + newline + text[close:]

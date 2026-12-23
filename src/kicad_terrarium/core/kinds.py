"""What differs between symbol libraries and footprint libraries."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.fingerprints import fingerprints_in_sheet, fingerprints_on_board
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_DIRECTORY
from kicad_terrarium.core.stock import StockKind


@dataclass(frozen=True)
class LibraryKind:
    """One of the two kinds of library.

    ``copies`` finds the fingerprints of the project's own copies of a part, which are in
    its sheets or on its board. ``home`` names that place.
    """

    part: str
    stock: StockKind
    contacts: str
    noun: str
    table_name: str
    suffix: str
    unpacked_suffix: str
    is_folder: bool
    sealed_folder: Path
    sealed_mode: str
    home: str
    copies: Callable[[str, str], set[str]]


SYMBOLS = LibraryKind(
    part="symbol",
    stock="symbols",
    contacts="pins",
    noun="symbol library",
    table_name="sym-lib-table",
    suffix=".kicad_sym",
    unpacked_suffix=".kicad_symdir",
    is_folder=False,
    sealed_folder=TERRARIUM_LIBRARY_DIRECTORY,
    sealed_mode="sealed",
    home="sheets",
    copies=fingerprints_in_sheet,
)
FOOTPRINTS = LibraryKind(
    part="footprint",
    stock="footprints",
    contacts="pads",
    noun="footprint library",
    table_name="fp-lib-table",
    suffix=".pretty",
    unpacked_suffix=".pretty",
    is_folder=True,
    sealed_folder=TERRARIUM_LIBRARY_DIRECTORY / "footprints",
    sealed_mode="sealed-footprints",
    home="board",
    copies=fingerprints_on_board,
)

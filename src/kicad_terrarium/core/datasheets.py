"""What a datasheet says about a part, written down so that kt can compare it.

A symbol and a footprint can agree with each other and both be wrong. Checking them takes
a second source: a file ``datasheets/<part>.json`` in the project, with the pin table and
the package copied from the datasheet by an agent or a person. ``docs/datasheets.md``
describes it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.models import Diagnostic, FootprintId, PlacedSymbol
from kicad_terrarium.core.pin_names import is_blank

FOLDER = "datasheets"

_FIELDS = ("source", "package", "pins")
_NOT_IN_FILE_NAMES = re.compile(r'[<>:"/\\|?*]')
_HALF_A_CHARACTER = re.compile("[\ud800-\udfff]")
_FOR_MANY_PARTS = re.compile(
    r"Q_|D_(\w+_)?(Dual|Bridge|Laser|[AKC]{3}(_|$))|LED_(Dual|RGB|[ARGBK]{4}(_|$))|Crystal_GND"
    r"|L_(Ferrite_|Iron_)?Coupled|Filter_EMI|Opamp_|Transformer_"
)
_ORDER_FIELDS = (
    re.compile(r"mpn|^mp$|^p/?n$|(manufacturer|mfr|mfg).*(part|number|p/?n|#)", re.IGNORECASE),
    re.compile(r"part.?(no|num|#)|lcsc|jlc|digi.?key|mouser|order|sku", re.IGNORECASE),
)
_NO_ORDER_FIELD = re.compile(r"rotation|offset|position|correction|price|stock", re.IGNORECASE)
_SHORTEST_NUMBER = 4


@dataclass(frozen=True)
class Datasheet:
    """The pin table and the package of one part. ``pins`` maps numbers to names."""

    path: Path
    pins: Mapping[str, str]
    package: FootprintId | None = None

    @property
    def shown(self) -> str:
        return _shown(self.path)


def _shown(path: Path) -> str:
    return f"{path.parent.name}/{path.name}"


def _only_once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for name, value in pairs:
        if name in found:
            raise ValueError(f"{name!r} is there twice")
        found[name] = value
    return found


def _content(path: Path) -> dict[str, Any]:
    try:
        text = read_utf8(path).removeprefix("\ufeff")
        content = json.loads(text, object_pairs_hook=_only_once)
        half = _HALF_A_CHARACTER.search(json.dumps(content, ensure_ascii=False))
    except json.JSONDecodeError as error:
        raise ValueError(f"it isn't valid JSON: {error}") from error
    except RecursionError as error:
        raise ValueError("it has too many brackets inside each other") from error
    except UnicodeError as error:
        raise ValueError("it isn't UTF-8 text") from error
    if half:
        raise ValueError(f"it has {half[0]!r}, which is only half of a character")
    if not isinstance(content, dict):
        raise ValueError('it should start with {"source": ...')
    return content


def _read(path: Path) -> Datasheet:
    content = _content(path)
    unknown = [name for name in content if name not in _FIELDS]
    if unknown:
        raise ValueError(f"{unknown[0]!r} isn't one of its fields, {', '.join(_FIELDS)}")
    source, package, pins = (content.get(name, "") for name in _FIELDS)
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source should say which datasheet and page the pins come from")
    if not isinstance(pins, dict) or not pins:
        raise ValueError('pins should list every pin, as in {"1": "OUT", "2": "GND"}')
    for number, name in pins.items():
        if not number.strip() or not isinstance(name, str) or is_blank(name):
            raise ValueError(f"pin {number!r} has no name; write NC if it isn't connected")
    if not isinstance(package, str) or "package" in content and not package:
        raise ValueError("package should name one of KiCad's footprints, as Library:Name")
    footprint = FootprintId.parse(package) if package else None
    if footprint is not None and re.search(r"[/\\]", footprint.library):
        raise ValueError(f"invalid footprint ID: {package!r}")
    return Datasheet(path, pins, footprint)


def written_name(part: str) -> str:
    """The name of a new file for this part, without what a file name can't have."""
    return _NOT_IN_FILE_NAMES.sub("_", part).strip()


def file_name(part: str) -> str:
    """How a file for this part is called, whatever upper and lower case it is written in."""
    return written_name(part).casefold()


def is_general(symbol: str) -> bool:
    """Whether KiCad has a symbol for many parts, with a version for each order of their pins."""
    return _FOR_MANY_PARTS.match(symbol) is not None


def _order_numbers(item: PlacedSymbol) -> list[str]:
    """The numbers that say exactly which part to buy, the maker's own first."""
    found = [
        written.strip()
        for fields in _ORDER_FIELDS
        for name, written in item.fields.items()
        if fields.search(name) and not _NO_ORDER_FIELD.search(name)
    ]
    return [
        number
        for number in dict.fromkeys(found)
        if len(number) >= _SHORTEST_NUMBER and re.search(r"\d", number) and "://" not in number
    ]


class PartNames:
    """What the datasheet file of each part can be called, so that it counts for no other part.

    That is the part's value, its order number or the name of its symbol. Different transistors
    can all have the value NMOS, and then only their order numbers tell them apart. A symbol that
    KiCad has for many parts doesn't say which one it is.
    """

    def __init__(self, items: Iterable[PlacedSymbol]) -> None:
        self._parts: dict[str, list[list[str]]] = {}
        self._symbols: dict[str, set[str]] = {}
        self._all: set[str] = set()
        items = list(items)
        for item in items:
            value = file_name(item.value)
            self._symbols.setdefault(value, set()).add(str(item.symbol_id))
            known, numbers = self._parts.setdefault(value, []), _order_numbers(item)
            same = [part for part in known if not set(part).isdisjoint(numbers)]
            if numbers:
                known[:] = [part for part in known if part not in same]
                merged = [number for part in same for number in part]
                known.append(list(dict.fromkeys([*merged, *numbers])))
        for item in items:
            self._all.update(self.of(item))

    def number(self, item: PlacedSymbol) -> str:
        """The order number that tells a part from others with its value, or nothing."""
        known = self._parts.get(file_name(item.value), [])
        numbers = _order_numbers(item)
        part = next((part for part in known if not set(part).isdisjoint(numbers)), None)
        return part[0] if part is not None and len(known) > 1 else ""

    def of(self, item: PlacedSymbol) -> list[str]:
        """The names that count for a part, as ``file_name`` writes them, the best one first."""
        names = [*_order_numbers(item)]
        if not self.number(item):
            names.insert(0, item.value)
        if not is_general(item.symbol_id.name):
            names.append(item.symbol_id.name)
        return [name for name in map(file_name, names) if name not in {"", "~"}]

    def new(self, item: PlacedSymbol) -> str:
        """The name for a file that isn't there yet: the value, if only this part has it."""
        value, number, symbol = item.value, self.number(item), item.symbol_id.name
        alone = len(self._symbols.get(file_name(value), ())) < 2
        if value.strip() not in {"", "~"} and not number and (alone or is_general(symbol)):
            return written_name(value)
        return written_name(number or symbol)

    def __contains__(self, name: str) -> bool:
        return name in self._all

    def is_shared(self, name: str) -> bool:
        """Whether different parts have this value, or it is a symbol for many parts."""
        return len(self._parts.get(name, ())) > 1 or any(
            is_general(symbol.partition(":")[2]) and file_name(symbol.partition(":")[2]) == name
            for symbols in self._symbols.values()
            for symbol in symbols
        )


def _has_pins(path: Path) -> bool:
    """Whether a file has a pin table, however broken it is."""
    with suppress(OSError, UnicodeError):
        return '"pins"' in read_utf8(path)
    return False


def read_datasheets(
    project: Path, parts: PartNames | Collection[str]
) -> tuple[dict[str, Datasheet | None], list[Diagnostic]]:
    """The project's datasheet files by part, and what is wrong with the unusable ones.

    A part whose file can't be used has None. Other programs may keep JSON files there too, so
    an unusable one only counts if it has a pin table or is named after one of the ``parts``.
    """
    found: dict[str, Datasheet | None] = {}
    files: dict[str, Path] = {}
    problems: list[Diagnostic] = []
    folders = [entry for entry in project.iterdir() if entry.name.casefold() == FOLDER]
    for path in sorted(path for folder in folders for path in folder.glob("*.json")):
        part = path.stem.casefold()
        if path.name.startswith("._"):
            continue
        try:
            if part in files:
                raise ValueError(f"{_shown(files[part])} is for the same part")
            files[part], found[part] = path, None
            found[part] = _read(path)
        except (OSError, ValueError) as error:
            if part not in parts and not _has_pins(path):
                continue
            message = f"{_shown(path)}: {error}"
            problems.append(Diagnostic("error", message, path, "invalid-datasheet-file"))
    return found, problems

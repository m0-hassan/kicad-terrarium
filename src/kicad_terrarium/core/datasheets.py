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
from typing import Any, NamedTuple

from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.models import Diagnostic, FootprintId, PlacedSymbol
from kicad_terrarium.core.pin_names import is_blank

FOLDER = "datasheets"

_FIELDS = ("source", "package", "pins")
_NOT_IN_FILE_NAMES = re.compile(r'[<>:"/\\|?*]')
_HALF_A_CHARACTER = re.compile("[\ud800-\udfff]")
_FOR_MANY_PARTS = re.compile(
    r"Q_|D_(\w+_)?(Dual|Bridge|Laser|[AKC]{3}(_|$))|LED_(Dual|RGB|[ARGBK]{4}(_|$))|Crystal_GND"
    r"|L_(Ferrite_|Iron_)?Coupled|Filter_EMI|Opamp_|Transformer_",
    re.IGNORECASE,
)
_MAKERS_NUMBER = re.compile(
    r"mpn|^mp$|^p/?n$|(manufacturer|mfr|mfg).*(part|number|p/?n|#)", re.IGNORECASE
)
_SHOPS_NUMBER = re.compile(r"part.?(no|num|#)|lcsc|jlc|digi.?key|mouser|order|sku", re.IGNORECASE)
NOT_THE_PART = re.compile(
    r"rotation|offset|position|correction|price|stock(?!.?code)|status|package|quantity|qty"
    r"|description|(?<![a-z])alt(?![a-z])|alternat|previous|reference",
    re.IGNORECASE,
)
_LCSC = re.compile(r"lcsc|jlc", re.IGNORECASE)
_LCSC_NUMBER = re.compile(r"C\d{3,}", re.IGNORECASE)
_SHORTEST_NUMBER = 4
_NUMBER, _VALUE, _SYMBOL, _BOTH, _NEVER = range(5)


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
        raise ValueError(f"the footprint {package!r} is no name that KiCad can look up")
    return Datasheet(path, pins, footprint)


def written_name(part: str) -> str:
    """The name of a new file for this part, without what a file name can't have."""
    return _NOT_IN_FILE_NAMES.sub("_", part).strip()


def is_general(symbol: str) -> bool:
    """Whether KiCad has a symbol for many parts, with a version for each order of their pins."""
    return _FOR_MANY_PARTS.match(symbol) is not None


class _Facts(NamedTuple):
    """What a placed symbol says about the part to buy, as it can stand in a file's name."""

    value: str
    symbol: str
    maker: tuple[str, ...]
    shops: tuple[str, ...]

    @property
    def numbers(self) -> tuple[str, ...]:
        return (*self.maker, *self.shops)

    @property
    def both(self) -> str:
        return f"{self.value}_{self.symbol}"

    def folded(self) -> _Facts:
        value, symbol, *numbers = self
        maker, shops = (tuple(map(str.casefold, group)) for group in numbers)
        return _Facts(value.casefold(), symbol.casefold(), maker, shops)

    def is_same_part(self, other: _Facts) -> bool:
        """Whether two symbols with one value stand for the same part, as far as they say it."""
        for mine, theirs in ((self.maker, other.maker), (self.numbers, other.numbers)):
            if mine and theirs:
                return not set(mine).isdisjoint(theirs)
        return self.symbol == other.symbol


def _is_order_number(field: str, written: str) -> bool:
    if _LCSC.search(field):
        return _LCSC_NUMBER.fullmatch(written) is not None
    has_digit = re.search(r"\d", written) is not None
    return has_digit and len(written) >= _SHORTEST_NUMBER and "://" not in written


def _facts(item: PlacedSymbol) -> _Facts:
    """What a symbol says. KiCad gives a new one its own name as the value."""
    symbol = item.symbol_id.name
    value = item.value if item.value.strip() not in {"", "~"} else symbol
    maker: dict[str, None] = {}
    shops: dict[str, None] = {}
    for field, written in item.fields.items():
        number = written.strip()
        if NOT_THE_PART.search(field) or not _is_order_number(field, number):
            continue
        if _MAKERS_NUMBER.search(field):
            maker[written_name(number)] = None
        elif _SHOPS_NUMBER.search(field):
            shops[written_name(number)] = None
    return _Facts(written_name(value), written_name(symbol), tuple(maker), tuple(shops))


class _Part:
    """The symbols that stand for one part to buy, and what a file for it could be called.

    ``names`` starts with the best name, and says for each what it is.
    """

    def __init__(self, facts: list[_Facts]) -> None:
        self.facts = facts
        self.maker = {number for one in facts for number in one.maker}
        self.names: dict[str, int] = {}
        numbered = any(one.numbers for one in facts)
        for one in facts:
            self._add(_NUMBER, *one.maker)
        self._add(_VALUE, facts[0].value)
        for one in facts:
            self._add(_NUMBER, *one.shops)
        for one in facts:
            self._add(_NEVER if is_general(one.symbol) else _SYMBOL, one.symbol)
        if not numbered:
            self._add(_BOTH, facts[0].both)

    def _add(self, kind: int, *names: str) -> None:
        for name in names:
            self.names[name] = min(kind, self.names.get(name, kind))


def _by_part(facts: Iterable[_Facts]) -> list[_Part]:
    """The symbols with one value, each beside those that stand for the same part.

    A maker's number says which part it is, so those that have one come first. A symbol that
    could stand for several of the parts that are known by then stays alone.
    """
    parts: list[_Part] = []
    for one in sorted(facts, key=lambda facts: (not facts.maker, not facts.shops)):
        same = [part for part in parts if any(map(one.is_same_part, part.facts))]
        known = [part for part in same if part.maker] if one.shops else same
        if not one.maker and len(known) > 1:
            same = []
        parts = [part for part in parts if part not in same]
        parts.append(_Part([*(other for part in same for other in part.facts), one]))
    return parts


class PartNames:
    """What the datasheet file of each part can be called, so that it counts for no other part.

    That is the part's order number, its value or the name of its symbol. A name that means
    several parts counts for none of them: different transistors can all have the value NMOS, and
    then only their order numbers tell them apart. Parts without such a number are told apart by
    their value and their symbol together. A symbol that KiCad has for many parts doesn't say
    which one it is.
    """

    def __init__(self, items: Iterable[PlacedSymbol]) -> None:
        self._written: dict[str, str] = {}
        values: dict[str, dict[_Facts, None]] = {}
        for facts in dict.fromkeys(map(_facts, items)):
            for name in (facts.value, facts.symbol, *facts.numbers, facts.both):
                self._written.setdefault(name.casefold(), name)
            folded = facts.folded()
            values.setdefault(folded.value, {})[folded] = None
        parts = [part for same in values.values() for part in _by_part(same)]
        self._parts = {facts: part for part in parts for facts in part.facts}
        self._claims: dict[str, list[_Part]] = {}
        for part in parts:
            for name in part.names:
                self._claims.setdefault(name, []).append(part)

    def _means(self, name: str, part: _Part) -> bool:
        """Whether a name means this part and no other. One order number can be on many symbols."""
        kind = part.names[name]
        others = [other for other in self._claims[name] if other is not part]
        if kind == _NEVER or any(other.names[name] < kind for other in others):
            return False
        rivals = [other for other in others if other.names[name] == kind]
        if kind == _NUMBER:
            return not any(
                part.maker and other.maker and part.maker.isdisjoint(other.maker)
                for other in rivals
            )
        return not rivals

    def _new(self, part: _Part) -> str:
        best = next((name for name in part.names if self._means(name, part)), [*part.names][-1])
        return self._written[best]

    def part(self, item: PlacedSymbol) -> object:
        """Something that is the same for all symbols of one part."""
        return self._parts[_facts(item).folded()]

    def of(self, item: PlacedSymbol) -> list[str]:
        """The names of files that count for a part, in lower case, the best one first."""
        part = self._parts[_facts(item).folded()]
        return [name for name in part.names if self._means(name, part)]

    def alone(self, item: PlacedSymbol) -> list[str]:
        """Those that say by themselves which part it is, even if other symbols have them too.

        LCSC's numbers don't, and neither does a symbol that KiCad has for many parts.
        """
        part = self._parts[_facts(item).folded()]
        return [
            name
            for name, kind in part.names.items()
            if kind < _BOTH and not _LCSC_NUMBER.fullmatch(name)
        ]

    def new(self, item: PlacedSymbol) -> str:
        """The name for a file that isn't there yet."""
        return self._new(self._parts[_facts(item).folded()])

    def __contains__(self, name: str) -> bool:
        return any(self._means(name, part) for part in self._claims.get(name, ()))

    def instead(self, name: str) -> list[str]:
        """What the files of the parts are called that this name could mean."""
        return list(dict.fromkeys(self._new(part) for part in self._claims.get(name, ())))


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

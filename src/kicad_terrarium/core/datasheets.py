"""What a datasheet says about a part, written down so that kt can compare it.

A symbol and a footprint can agree with each other and both be wrong. Checking them takes
a second source: a file ``datasheets/<part>.json`` in the project, with the pin table and
the package copied from the datasheet by a person or an assistant. ``docs/datasheets.md``
describes it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.models import Diagnostic, FootprintId

FOLDER = "datasheets"

_FIELDS = ("source", "package", "pins")
_NOT_IN_FILE_NAMES = re.compile(r'[<>:"/\\|?*]')
_HALF_A_CHARACTER = re.compile("[\ud800-\udfff]")
_MINUS_SIGNS = str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2212", "------")
_BAR = re.compile(r"~\{([^}]*)\}")
_RAISED = re.compile(r"[_^]\{([^}]*)\}")
_NO_CONNECTION = re.compile(r"(N[./]?C\.?|DNC|NIC|NOCONNECT(ION)?|NOTCONNECTED|DONOTCONNECT)\d*")
_THERMAL_PAD = re.compile(
    r"\d?(EXPOSED|EXP|THERMAL|TH|POWER|DIE|CENT(ER|RE)|GND|VSS|RTN|ET|E|P)*PAD(DLE)?"
    r"|\d?EP(GND|VSS)?|DAP|TAB|TP"
)
_THERMAL = "EP"
_BETWEEN_NAMES = re.compile(r"[/,;|()\[\]]")
_HYPHEN = re.compile(r"(?<=\w)-(?=\w\w)")
_TERMINAL = re.compile(
    r"([+-]?)([A-D1-4]?)(INPUT|VIN|IN|VI|OUTPUT|VOUT|OUT|VO)?([+-]?)([A-D1-4]?)([+-]?)"
)
_CHANNELS = {"A": "1", "B": "2", "C": "3", "D": "4"}
_SAME_WORD = {
    "A": ("ANODE",),
    "B": ("BASE",),
    "C": ("COLLECTOR", "CATHODE"),
    "D": ("DRAIN",),
    "E": ("EMITTER",),
    "ENA": ("EN",),
    "ENABLE": ("EN",),
    "FLT": ("FAULT",),
    "G": ("GATE",),
    "GROUND": ("GND",),
    "K": ("CATHODE",),
    "PGOOD": ("PG",),
    "RST": ("RESET",),
    "RXD": ("RX",),
    "S": ("SOURCE",),
    "SCLK": ("SCK",),
    "SHUTDOWN": ("SHDN",),
    "TXD": ("TX",),
}
_LOW_N_FIRST = re.compile(r"(?<![A-Za-z0-9])n(?=[A-Z]{2})")
_LOW_N_LAST = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9_]*[A-Z0-9])(?:n|_N)(?![A-Za-z0-9])")
_LOW_WORDS = "RST|RESET|CS|SS|INT|IRQ|OE|WE|WP|HOLD|SHDN|FAULT|FLT|SLEEP|ALERT"
_ACTIVE_LOW = re.compile(rf"N({_LOW_WORDS})|({_LOW_WORDS})[NB]")
_RAILS = {
    "V+": re.compile(r"\+?V(CC|DD|S)?\+?"),
    "V-": re.compile(r"-?V(CC|DD|S|EE|SS)?-|V(SS|EE)|GND"),
}
_GROUND = re.compile(r"\w*(GND|VSS)\w*")
_SUPPLY = re.compile(r"[ADIOP]*V(?!SS)(CC|DD|S|BAT|IN|P)?\w*\+?")


@dataclass(frozen=True)
class Datasheet:
    """The pin table and the package of one part. ``pins`` maps numbers to names."""

    path: Path
    source: str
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


def _read(path: Path) -> Datasheet:
    try:
        text = read_utf8(path).removeprefix("\ufeff")
        content = json.loads(text, object_pairs_hook=_only_once)
        half = _HALF_A_CHARACTER.search(json.dumps(content, ensure_ascii=False))
    except json.JSONDecodeError as error:
        raise ValueError(f"it isn't valid JSON: {error}") from error
    except RecursionError as error:
        raise ValueError("it has too many brackets inside each other") from error
    except UnicodeDecodeError as error:
        raise ValueError("it isn't UTF-8 text") from error
    if half:
        raise ValueError(f"it has {half[0]!r}, which is only half of a character")
    if not isinstance(content, dict):
        raise ValueError('it should start with {"source": ...')
    unknown = [name for name in content if name not in _FIELDS]
    if unknown:
        raise ValueError(f"{unknown[0]!r} isn't one of its fields, {', '.join(_FIELDS)}")
    source, package, pins = (content.get(name, "") for name in _FIELDS)
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source should say which datasheet and page the pins come from")
    if not isinstance(pins, dict) or not pins:
        raise ValueError('pins should list every pin, as in {"1": "OUT", "2": "GND"}')
    for number, name in pins.items():
        if not number.strip() or not isinstance(name, str) or not _spellings(name):
            raise ValueError(f"pin {number!r} has no name; write NC if it isn't connected")
    if not isinstance(package, str) or "package" in content and not package:
        raise ValueError("package should name one of KiCad's footprints, as Library:Name")
    footprint = FootprintId.parse(package) if package else None
    if footprint is not None and re.search(r"[/\\]", footprint.library):
        raise ValueError(f"invalid footprint ID: {package!r}")
    return Datasheet(path, source, pins, footprint)


def file_name(part: str) -> str:
    """How a file for this part is called, whatever upper and lower case it is written in."""
    return _NOT_IN_FILE_NAMES.sub("_", part).strip().casefold()


def read_datasheets(project: Path) -> tuple[dict[str, Datasheet | None], list[Diagnostic]]:
    """The project's datasheet files by part, and what is wrong with the unusable ones.

    A part whose file can't be used has None.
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
            message = f"{_shown(path)}: {error}"
            problems.append(Diagnostic("error", message, path, "invalid-datasheet-file"))
    return found, problems


def is_unconnected(name: str) -> bool:
    """Whether a datasheet says that a pin has no connection inside the part."""
    return _NO_CONNECTION.fullmatch(_plain(name)) is not None


def _plain(name: str) -> str:
    text = _RAISED.sub(r"\1", name.translate(_MINUS_SIGNS))
    return re.sub(r"[\s_]", "", text).upper()


def _words(text: str) -> set[str]:
    """Everything in a name that may be a name of its own.

    That includes the whole without its separators, as in GPIO26_ADC0 for GPIO26/ADC0, but
    not when one part is the thermal pad: the whole of VOUT/EP isn't another name.
    """
    found: set[str] = set()
    for part in _BETWEEN_NAMES.split(text):
        whole = _HYPHEN.sub("", part)
        found |= {whole} if _THERMAL_PAD.fullmatch(whole) else {whole, *_HYPHEN.split(part)}
    if not any(_THERMAL_PAD.fullmatch(word) for word in found):
        found.add(_HYPHEN.sub("", _BETWEEN_NAMES.sub("", text)))
    return found


def _forms(word: str) -> set[str]:
    """One name without its overbar, in the forms that other people write it in."""
    if _THERMAL_PAD.fullmatch(word):
        return {_THERMAL, "GND", "V-"} if _GROUND.fullmatch(word) else {_THERMAL}
    terminal = _TERMINAL.fullmatch(word)
    signs = "".join(terminal[index] for index in (1, 4, 6)) if terminal else ""
    channel = terminal[2] + terminal[5] if terminal else ""
    if terminal and max(len(signs), len(channel)) <= 1 and (terminal[3] or word == signs):
        kind = "OUT" if "O" in (terminal[3] or "") else "IN"
        return {f"{kind}{_CHANNELS.get(channel, channel)}{signs}", f"{kind}{signs}"}
    if len(word) > 1 and word[0] in "+-":
        word = word[1:] + word[0]
    names = {word, *_SAME_WORD.get(word, ())}
    if low := _ACTIVE_LOW.fullmatch(word):
        plain = low[1] or low[2]
        names |= {f"~{name}" for name in (plain, *_SAME_WORD.get(plain, ()))}
    return names | {
        rail for rail, spelled in _RAILS.items() if any(spelled.fullmatch(name) for name in names)
    }


def _spellings(name: str) -> frozenset[str]:
    """The forms in which two names for one pin meet. A name can list several with a slash.

    ``+IN A``, ``INA+`` and ``1IN+`` all give ``IN1+``, and ``IN+`` for symbols that don't
    number their channels. ``VCC`` and ``VDD`` also give ``V+``. An overbar becomes ``~``, and
    so do the letters that stand for one in ``nRESET``, ``RESET_N`` and ``NRST``.
    """
    written = _LOW_N_FIRST.sub("~", name.replace("{slash}", "/"))
    found: set[str] = set()
    for spelled in {written, _LOW_N_LAST.sub(r"~\1", written)}:
        text = _BAR.sub(r"~\1", _plain(spelled))
        text = re.sub(r"(^|[(,/])[/!](?=\w)", r"\1~", text)
        if _NO_CONNECTION.fullmatch(text):
            return frozenset({"NC"})
        for word in _words(text):
            core = word.strip("~#")
            bar = "~" if core and core != word else ""
            found |= {bar + form.lstrip("~") if bar else form for form in _forms(core) if core}
    return frozenset(found)


@dataclass(frozen=True)
class PinDifferences:
    """How a symbol's pins differ from the datasheet's.

    ``swapped`` and ``renamed`` hold the number, the symbol's name and the datasheet's.
    ``unnamed`` pins can't be compared.
    """

    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()
    swapped: tuple[tuple[str, str, str], ...] = ()
    renamed: tuple[tuple[str, str, str], ...] = ()
    unnamed: tuple[str, ...] = ()


def _without_bars(names: Mapping[str, frozenset[str]], paired: set[str]) -> dict[str, set[str]]:
    return {
        number: {
            word if word.removeprefix("~") in paired else word.removeprefix("~") for word in spelled
        }
        for number, spelled in names.items()
    }


def _with_an_inverse(names: Mapping[str, frozenset[str]]) -> set[str]:
    """Names a part has twice, once with an overbar, such as Q and its inverse."""
    words = {word for spelled in names.values() for word in spelled}
    return {word for word in words if f"~{word}" in words}


def _same_rail(one: Iterable[str], other: Iterable[str]) -> bool:
    """Whether two names are both grounds or both supplies, such as VDD and VDDIO."""
    return any(
        any(rail.fullmatch(word) for word in one) and any(rail.fullmatch(word) for word in other)
        for rail in (_GROUND, _SUPPLY)
    )


def _net(words: set[str]) -> set[str]:
    """What a name says about the connection. The thermal pad's own names say nothing."""
    return words - {_THERMAL, "NC"} if _THERMAL in words else words


def _is_ground(words: Iterable[str]) -> bool:
    return any(word == "V-" or _GROUND.fullmatch(word) for word in words)


def _same_pad(one: set[str], other: set[str]) -> bool:
    """Whether two names can both stand for one thermal pad.

    It is often called after the ground that it is soldered to. A name such as VOUT/EP says
    that it is connected to something else, and then it isn't a ground.
    """
    if _THERMAL not in one | other:
        return False
    first, second = _net(one), _net(other)
    if _THERMAL in one and _THERMAL in other and not (first and second):
        return True
    pad, net = (first, second) if _THERMAL in one else (second, first)
    return bool(first & second) or (_is_ground(net) and (not pad or _is_ground(pad)))


def _is_bare_pad(words: set[str]) -> bool:
    return _THERMAL in words and not _net(words)


def compare_pins(symbol: Mapping[str, str], datasheet: Mapping[str, str]) -> PinDifferences:
    """Which pins of a symbol the datasheet has elsewhere, or under another name.

    A name that belongs to another pin is a mistake. A name that the datasheet doesn't
    have may be a synonym, so only a person can say whether it is right. Pins without a
    name are fine if they are all of one kind, such as the outputs of KiCad's op-amps: when
    every other pin is where it belongs, so are they. A thermal pad is often called after
    its ground, but nobody means it by the name of another pin. If the datasheet gives it a
    second name, as in VOUT/EP, it counts like any other pin of that name.
    """
    drawn = {number: _spellings(name) for number, name in symbol.items()}
    listed = {number: _spellings(name) for number, name in datasheet.items()}
    paired = _with_an_inverse(drawn) | _with_an_inverse(listed)
    mine, theirs = _without_bars(drawn, paired), _without_bars(listed, paired)

    def belongs(own: set[str], right: set[str]) -> bool:
        return bool(_net(own) & _net(right)) or _same_pad(own, right)

    swapped: list[tuple[str, str, str]] = []
    renamed: list[tuple[str, str, str]] = []
    unnamed: list[str] = []
    for number, name in symbol.items():
        if number not in theirs:
            continue
        own, right = mine[number], theirs[number]
        if not own:
            if _THERMAL not in right:
                unnamed.append(number)
            continue
        if _same_pad(own, right):
            continue
        here = len(_net(own) & _net(right))
        grounded = _THERMAL in right and _is_ground(_net(own))
        better = [
            other
            for other, words in theirs.items()
            if other != number and (len(own & words) > here or (grounded and _is_ground(words)))
        ]
        entry = (number, name, datasheet[number])
        if better and own != {"NC"}:
            displaced = any(not belongs(mine.get(other, right), theirs[other]) for other in better)
            related = (
                _is_bare_pad(own)
                or _is_bare_pad(right)
                or (_THERMAL in own and right == {"NC"})
                or _same_rail(own, right)
            )
            (swapped if displaced or not related else renamed).append(entry)
        elif not here and not (_THERMAL in own and right == {"NC"}):
            renamed.append(entry)
    if unnamed and set.intersection(*(theirs[number] for number in unnamed)):
        unnamed = []
    return PinDifferences(
        missing=tuple(
            number
            for number in datasheet
            if number not in symbol and theirs[number] != {"NC"} and _THERMAL not in theirs[number]
        ),
        extra=tuple(number for number in symbol if number not in datasheet),
        swapped=tuple(swapped),
        renamed=tuple(renamed),
        unnamed=tuple(unnamed),
    )

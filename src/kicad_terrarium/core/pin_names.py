"""Whether two names for a pin mean the same, and which pins of a symbol are wrong.

Makers, KiCad and everybody else spell one name in many ways. Each spelling is turned into
the forms that it can stand for, and two names agree when they share one. New spellings
belong here, with a test for a pair that has to stay different.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

_MINUS_SIGNS = str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2212", "------")
_BAR = re.compile(r"~\{([^}]*)\}")
_RAISED = re.compile(r"[_^]\{([^}]*)\}")
_NO_CONNECTION = re.compile(r"(N[./]?C\.?|DNC|NIC|NOCONNECT(ION)?|NOTCONNECTED|DONOTCONNECT)\d*")
_THERMAL_PAD = re.compile(
    r"\d?(EXPOSED|EXP|THERMAL|TH|POWER|DIE|CENT(ER|RE)|GND|VSS|RTN|ET|E|P)*PAD(DLE)?"
    r"|\d?EP(GND|VSS)?|DAP|TAB|TP"
)
_THERMAL = "EP"
_OPEN = frozenset({"NC"})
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
    "REXT": ("RCEXT",),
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

Names = Mapping[str, set[str]]
Verdict = Literal["fits", "swapped", "renamed", "unnamed"]
NamedPin = tuple[str, str, str]


def is_unconnected(name: str) -> bool:
    """Whether a datasheet says that a pin has no connection inside the part."""
    return _NO_CONNECTION.fullmatch(_plain(name)) is not None


def is_blank(name: str) -> bool:
    """Whether a pin has no name. KiCad also writes ``~`` for that."""
    return not _spellings(name)


def is_thermal_pad(name: str) -> bool:
    """Whether a name only says that the pin is the thermal pad."""
    return _is_bare_pad(_spellings(name))


def is_ground(name: str) -> bool:
    """Whether a pin is a ground, going by its name."""
    return _is_ground(_spellings(name))


def is_rail(name: str) -> bool:
    """Whether a pin is a ground or a supply, going by its name."""
    return is_ground(name) or any(_SUPPLY.fullmatch(word) for word in _spellings(name))


def same_name(one: str, other: str) -> bool:
    """Whether two names can stand for the same pin."""
    return _agree(_spellings(one), _spellings(other))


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


def _spellings(name: str) -> set[str]:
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
            return set(_OPEN)
        for word in _words(text):
            core = word.strip("~#")
            bar = "~" if core and core != word else ""
            found |= {bar + form.lstrip("~") if bar else form for form in _forms(core) if core}
    return found


def _lists(name: str, other: str) -> bool:
    """Whether one of the names that a pin has is the other name, as in RFI (GND) for RFI."""
    return not is_blank(other) and _plain(other) in _BETWEEN_NAMES.split(_plain(name))


def _named(pins: Mapping[str, str]) -> dict[str, set[str]]:
    """The spellings of every pin of a part.

    A bare sign is an input of an amplifier. It can also be a supply, unless another pin is called
    like that supply.
    """
    names = {number: _spellings(name) for number, name in pins.items()}
    for sign in "+-":
        if not any(f"V{sign}" in spelled for spelled in names.values()):
            for number, name in pins.items():
                if _plain(name) == sign:
                    names[number].add(f"V{sign}")
    return names


def _with_an_inverse(names: Names) -> set[str]:
    """Names a part has twice, once with an overbar, such as Q and its inverse."""
    words = {word for spelled in names.values() for word in spelled}
    return {word for word in words if f"~{word}" in words}


def _without_bars(names: Names, paired: set[str]) -> dict[str, set[str]]:
    """The names without their overbars, unless the bar tells two pins of the part apart."""
    return {
        number: {
            word if word.removeprefix("~") in paired else word.removeprefix("~") for word in spelled
        }
        for number, spelled in names.items()
    }


def _same_rail(one: Iterable[str], other: Iterable[str]) -> bool:
    """Whether two names are both grounds or both supplies, such as VDD and VDDIO."""
    return any(
        any(rail.fullmatch(word) for word in one) and any(rail.fullmatch(word) for word in other)
        for rail in (_GROUND, _SUPPLY)
    )


def _net(words: set[str]) -> set[str]:
    """What a name says about the connection. The thermal pad's own names say nothing."""
    return words - {_THERMAL, *_OPEN} if _THERMAL in words else words


def _is_ground(words: Iterable[str]) -> bool:
    return any(word == "V-" or _GROUND.fullmatch(word) for word in words)


def _is_bare_pad(words: set[str]) -> bool:
    """Whether a name only says that the pin is the thermal pad."""
    return _THERMAL in words and not _net(words)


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


def _agree(own: set[str], right: set[str]) -> bool:
    return bool(_net(own) & _net(right)) or _same_pad(own, right)


def _verdict(number: str, mine: Names, theirs: Names) -> Verdict:
    """What the name of one pin is worth, given all names of the symbol and the datasheet.

    A name that the datasheet has on another pin is a mistake. It is only a doubtful name if
    that other pin is right as well, and the two are the same rail or one is the bare pad.
    """
    own, right = mine[number], theirs[number]
    if not own:
        return "fits" if _THERMAL in right else "unnamed"
    if _same_pad(own, right):
        return "fits"
    shared = len(_net(own) & _net(right))
    pad_called_ground = _THERMAL in right and _is_ground(_net(own))
    pad_left_open = _THERMAL in own and right == _OPEN
    better = [
        other
        for other, words in theirs.items()
        if other != number
        and (len(own & words) > shared or (pad_called_ground and _is_ground(words)))
    ]
    if not better or own == _OPEN:
        return "fits" if shared or pad_left_open else "renamed"
    exchanged = any(not _agree(mine.get(other, right), theirs[other]) for other in better)
    related = pad_left_open or _is_bare_pad(own) or _is_bare_pad(right) or _same_rail(own, right)
    return "swapped" if exchanged or not related else "renamed"


@dataclass(frozen=True)
class PinDifferences:
    """How a symbol's pins differ from the datasheet's.

    ``swapped`` and ``renamed`` hold the number, the symbol's name and the datasheet's.
    ``unnamed`` pins can't be compared.
    """

    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()
    swapped: tuple[NamedPin, ...] = ()
    renamed: tuple[NamedPin, ...] = ()
    unnamed: tuple[str, ...] = ()


def compare_pins(symbol: Mapping[str, str], datasheet: Mapping[str, str]) -> PinDifferences:
    """Which pins of a symbol the datasheet has elsewhere, or under another name.

    A name that belongs to another pin is a mistake. A name that the datasheet doesn't
    have may be a synonym, so only a person can say whether it is right. Pins without a
    name are fine if they are all of one kind, such as the outputs of KiCad's op-amps: when
    every other pin is where it belongs, so are they. A thermal pad is often called after
    its ground, but nobody means it by the name of another pin. If the datasheet gives it a
    second name, as in VOUT/EP, it counts like any other pin of that name.
    """
    drawn, listed = _named(symbol), _named(datasheet)
    paired = _with_an_inverse(drawn) | _with_an_inverse(listed)
    mine, theirs = _without_bars(drawn, paired), _without_bars(listed, paired)
    verdicts: dict[str, Verdict] = {
        number: "fits" if _lists(name, datasheet[number]) else _verdict(number, mine, theirs)
        for number, name in symbol.items()
        if number in theirs
    }

    def named(verdict: Verdict) -> tuple[NamedPin, ...]:
        return tuple(
            (number, symbol[number], datasheet[number])
            for number, found in verdicts.items()
            if found == verdict
        )

    unnamed = [number for number, found in verdicts.items() if found == "unnamed"]
    of_one_kind = unnamed and set.intersection(*(theirs[number] for number in unnamed))
    return PinDifferences(
        missing=tuple(
            number
            for number, right in theirs.items()
            if number not in symbol and right != _OPEN and _THERMAL not in right
        ),
        extra=tuple(number for number in symbol if number not in datasheet),
        swapped=named("swapped"),
        renamed=named("renamed"),
        unnamed=() if of_one_kind else tuple(unnamed),
    )

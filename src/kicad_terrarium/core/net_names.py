"""What the name of a net says about it: a supply, a ground, or only a signal."""

from __future__ import annotations

import re

_POSITIVE = re.compile(
    r"\+.*|\d+V\d*(_.*)?|\d+\.\d+V(_.*)?|[AD]?V(CC|DD|BUS|BAT|IN|SYS|MOT|M)([^A-Z-].*|IO|A)?",
    re.IGNORECASE,
)
_GROUND = re.compile(
    r"[ADPS]?GND[AD]?\d*([^A-Z].*)?|VSS[AD]?\d*|0V0?([^A-Z0-9].*)?|EARTH", re.IGNORECASE
)
_NEGATIVE = re.compile(r"-(V|\d).*|V(EE|NEG|-)", re.IGNORECASE)
_ONLY_A_SIGNAL = re.compile(
    r"GND|(?<![A-Z])(ADC|DET|DIV|EN|FB|GOOD|MEAS|MON|OK|PG|SEL|SENSE?|SNS)(?![A-Z])",
    re.IGNORECASE,
)


def short_name(net: str) -> str:
    """The name without the sheets that the net is in."""
    return net.rpartition("/")[2]


def is_unnamed(net: str) -> bool:
    """Whether KiCad made up the name of this net."""
    return net.startswith("Net-(")


def is_supply_net(net: str) -> bool:
    """Whether a net's name says that it is a supply above ground."""
    name = short_name(net)
    return (
        not is_unnamed(net)
        and _POSITIVE.fullmatch(name) is not None
        and _ONLY_A_SIGNAL.search(name) is None
        and not is_ground_net(net)
    )


def is_negative_net(net: str) -> bool:
    """Whether a net's name says that it is a supply below ground."""
    return _NEGATIVE.fullmatch(short_name(net)) is not None


def is_ground_net(net: str) -> bool:
    return _GROUND.fullmatch(short_name(net)) is not None

"""Validated, explicit value-to-footprint policies for passives.

``fit`` is an automation policy, not an electrical-design oracle. Its bundled
profile optimizes for comfortable hand assembly; voltage rating, dielectric,
power, tolerance, and supply availability remain engineering constraints the
schematic value alone cannot express.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.models import SymbolId
from kicad_terrarium.core.tables import validate_library_nickname

RESISTOR_SYMBOLS = {"R", "R_US", "R_Small", "R_Small_US"}
CAPACITOR_SYMBOLS = {"C", "C_US", "C_Small", "C_Small_US"}
POLARIZED_CAPACITOR_SYMBOLS = {
    "C_Polarized",
    "C_Polarized_US",
    "C_Polarized_Small",
    "C_Polarized_Small_US",
    "CP",
    "CP_Small",
}
INDUCTOR_SYMBOLS = {
    "L",
    "L_Small",
    "L_Core_Ferrite",
    "L_Ferrite",
    "L_Ferrite_Small",
    "L_Iron",
    "L_Iron_Small",
}
GENERIC_LIBRARIES = frozenset({"Device"})

_CAPACITANCE_SCALES = {"p": -12, "n": -9, "u": -6, "U": -6, "\u00b5": -6, "\u03bc": -6, "m": -3}
_RESISTANCE_SCALES = {"m": -3, "R": 0, "r": 0, "k": 3, "K": 3, "Meg": 6, "MEG": 6, "M": 6, "G": 9}
_AMBIGUOUS_COMMA = re.compile(r"\d,\d{3}(?!\d)", re.ASCII)
_SAFE_ID_PART = re.compile(r'^[^<>:"/\\|?*\x00-\x1f]+$')


def _value_pattern(scales: dict[str, int], units: str) -> re.Pattern[str]:
    """``4.7n``, ``4.7 nF`` and ``4n7``: the scale may stand in for the decimal point."""
    letters = "|".join(scales)
    return re.compile(
        rf"(?:(?P<number>[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d{{1,3}})?)\s*(?P<scale>{letters})?"
        rf"|(?P<whole>\d*)(?P<point>{letters})(?P<part>\d+))\s*(?P<unit>{units})?",
        re.ASCII,
    )


_CAPACITANCE = _value_pattern(_CAPACITANCE_SCALES, "[Ff]")
_RESISTANCE = _value_pattern(_RESISTANCE_SCALES, "[Rr]|\u03a9|\u2126|[Oo]hms?")


class SizingConfigError(ValueError):
    """A fit policy is incomplete, ambiguous, or malformed."""


def _read_value(text: str, pattern: re.Pattern[str]) -> re.Match[str] | None:
    """The whole text as one number with its unit; ``3,3K`` has a decimal comma."""
    if _AMBIGUOUS_COMMA.search(text):
        return None
    return pattern.fullmatch(text.strip().replace(",", ".", 1))


def _exact(value: re.Match[str], scales: dict[str, int]) -> Decimal:
    if value["number"] is not None:
        return Decimal(value["number"]).scaleb(scales.get(value["scale"], 0))
    return Decimal(f"{value['whole'] or 0}.{value['part']}").scaleb(scales[value["point"]])


def parse_capacitance(text: str) -> Decimal | None:
    """Exact farads from values such as ``100nF``, ``4n7``, or ``1\u00b5F``.

    A number alone is refused: ``0.1`` on a capacitor nearly always means 0.1 \u00b5F.
    """
    value = _read_value(text, _CAPACITANCE)
    if value is None or not (value["scale"] or value["point"] or value["unit"]):
        return None
    return _exact(value, _CAPACITANCE_SCALES)


def parse_resistance(text: str) -> Decimal | None:
    """Exact ohms from values such as ``10k``, ``33R``, ``4R7``, or ``100``."""
    value = _read_value(text, _RESISTANCE)
    return _exact(value, _RESISTANCE_SCALES) if value is not None else None


@dataclass(frozen=True)
class Rules:
    """One resistor package and ordered capacitor upper bounds.

    ``libraries`` are the nicknames whose plain R and C symbols the policy covers.
    """

    resistor: str
    capacitor: list[tuple[Decimal | None, str]]
    name: str = "custom"
    description: str = "User-defined footprint assignment policy."
    libraries: frozenset[str] = GENERIC_LIBRARIES


def default_rules() -> Rules:
    """The bundled hand-assembly profile; deliberately not an EE validator."""
    return Rules(
        resistor="Resistor_SMD:R_0603_1608Metric",
        capacitor=[
            (Decimal("1e-6"), "Capacitor_SMD:C_0603_1608Metric"),
            (None, "Capacitor_SMD:C_0805_2012Metric"),
        ],
        name="hand-solder",
        description=(
            "Hand-assembly baseline: 0603 resistors; generic non-polar capacitors use "
            "0603 through 1 µF, then 0805. Does not validate voltage, dielectric, power, "
            "tolerance, or stock."
        ),
    )


def _footprint(value: object, field: str, *, strict: bool) -> str:
    valid_id = False
    if isinstance(value, str):
        library, separator, name = value.partition(":")
        valid_id = bool(
            separator
            and library == library.strip()
            and name == name.strip()
            and _SAFE_ID_PART.fullmatch(library)
            and _SAFE_ID_PART.fullmatch(name)
        )
    if not isinstance(value, str) or not value.strip() or (strict and not valid_id):
        expected = "Library:Footprint" if strict else "footprint"
        raise SizingConfigError(f"{field} must be a non-empty {expected} string")
    return value


def _refuse_unknown_keys(block: dict[str, Any], known: set[str], field: str) -> None:
    unknown = sorted(set(block) - known)
    if unknown:
        raise SizingConfigError(
            f"{field} has unknown field(s): {', '.join(unknown)}; use {', '.join(sorted(known))}"
        )


def _libraries(value: object) -> frozenset[str]:
    if not isinstance(value, list) or not value:
        raise SizingConfigError("sizing.libraries must be a non-empty list of library nicknames")
    try:
        return frozenset(validate_library_nickname(str(name)) for name in value)
    except ValueError as error:
        raise SizingConfigError(f"sizing.libraries: {error}") from error


def rules_from_config(sizing: dict[str, Any], *, strict_footprints: bool = False) -> Rules:
    """Validate a legacy/custom ``sizing`` block; empty selects hand-solder."""
    if not sizing:
        return default_rules()
    if not isinstance(sizing, dict):
        raise SizingConfigError("sizing must be an object")
    _refuse_unknown_keys(sizing, {"resistor", "capacitor", "libraries"}, "sizing")
    base = default_rules()
    description = "Custom passive footprint policy."
    libraries = _libraries(sizing.get("libraries", sorted(base.libraries)))
    resistor = _footprint(
        sizing.get("resistor", base.resistor),
        "sizing.resistor",
        strict=strict_footprints,
    )
    cap_config = sizing.get("capacitor")
    if cap_config is None:
        return Rules(resistor, base.capacitor, "custom", description, libraries)
    if not isinstance(cap_config, list) or not cap_config:
        raise SizingConfigError("sizing.capacitor must be a non-empty list")

    capacitor: list[tuple[Decimal | None, str]] = []
    catch_alls = 0
    for index, raw_entry in enumerate(cap_config):
        if not isinstance(raw_entry, dict):
            raise SizingConfigError(f"sizing.capacitor[{index}] must be an object")
        _refuse_unknown_keys(raw_entry, {"max", "footprint"}, f"sizing.capacitor[{index}]")
        footprint = _footprint(
            raw_entry.get("footprint"),
            f"sizing.capacitor[{index}].footprint",
            strict=strict_footprints,
        )
        maximum = raw_entry.get("max")
        if maximum is None:
            catch_alls += 1
            threshold = None
        elif not isinstance(maximum, str) or (threshold := parse_capacitance(maximum)) is None:
            raise SizingConfigError(
                f"sizing.capacitor[{index}].max is not a valid capacitance: {maximum!r}"
            )
        elif threshold <= 0:
            raise SizingConfigError(f"sizing.capacitor[{index}].max must be positive")
        capacitor.append((threshold, footprint))
    if catch_alls != 1:
        raise SizingConfigError("sizing.capacitor needs exactly one catch-all entry without max")
    capacitor.sort(key=lambda item: (item[0] is None, item[0] or Decimal(0)))
    thresholds = [threshold for threshold, _ in capacitor if threshold is not None]
    if len(thresholds) != len(set(thresholds)):
        raise SizingConfigError("sizing.capacitor max thresholds must be unique")
    return Rules(resistor, capacitor, "custom", description, libraries)


def chosen_rules(profile: str, sizing: dict[str, Any]) -> Rules:
    """The policy a profile name stands for, given the ``sizing`` part of the settings."""
    if profile == "hand-solder":
        return default_rules()
    if profile != "custom":
        raise SizingConfigError(f"unknown fit profile {profile!r}; use hand-solder or custom")
    if not sizing:
        raise SizingConfigError("custom fit profile selected, but config has no sizing rules")
    return rules_from_config(sizing, strict_footprints=True)


@dataclass(frozen=True)
class Choice:
    """The footprint for one part, or why the policy leaves the part alone."""

    footprint: str | None = None
    reason: str | None = None


def _capacitor_footprint(farads: Decimal, rules: Rules) -> str | None:
    return next((name for limit, name in rules.capacitor if limit is None or farads <= limit), None)


def choose_footprint(symbol: SymbolId, value: str, rules: Rules) -> Choice:
    """Apply a policy to one part. A part that isn't an R, C or L gets neither answer.

    Anything beside the plain value may ask for another package, such as the
    ``2W`` of ``10;2W``, so such a part is left for the designer.
    """
    name = symbol.name
    if name in INDUCTOR_SYMBOLS:
        return Choice(reason="inductor package needs current data")
    if name in POLARIZED_CAPACITOR_SYMBOLS:
        return Choice(
            reason="polarized capacitor technology/package needs explicit selection",
        )
    if name not in RESISTOR_SYMBOLS | CAPACITOR_SYMBOLS:
        return Choice()
    library = symbol.library.removeprefix(TERRARIUM_LIBRARY_PREFIX)
    if library not in rules.libraries:
        return Choice(reason=f"the policy doesn't cover symbols from {library}")
    if name in RESISTOR_SYMBOLS:
        ohms = parse_resistance(value)
        if ohms is None or ohms < 0:
            return Choice(reason="the value isn't a plain resistance")
        return Choice(rules.resistor)
    farads = parse_capacitance(value)
    if farads is None or farads <= 0:
        return Choice(reason="the value isn't a plain capacitance with its unit")
    return Choice(_capacitor_footprint(farads, rules))

"""The parts and nets of a project, as KiCad works them out itself.

Which wires and labels belong together follows rules that only KiCad knows for certain, so
``kicad-cli`` does it. It writes ``.kicad_prl`` files into a project that has none, even when it
only reads, so it gets a copy of the sheets in a temporary folder.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ElementTree
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_terrarium.core.kicad import kicad_program

_LONGEST_WAIT = 300
_NOT_ABOUT_THE_CIRCUIT = re.compile(
    r"endpoint_off_grid|lib_symbol_.*|footprint_.*|unresolved_variable"
)
_PIN_IN_A_FINDING = re.compile(r"Symbol (\S+) Pin (\S+) \[.*\]")

PinPlace = tuple[str, str]


@dataclass(frozen=True)
class Pin:
    """``kind`` is KiCad's electrical type, such as ``input``."""

    name: str
    kind: str
    net: str


@dataclass(frozen=True)
class NetPart:
    reference: str
    value: str
    footprint: str
    symbol: str
    sheet: str
    fitted: bool
    on_board: bool
    pins: Mapping[str, Pin]


@dataclass(frozen=True)
class RuleFinding:
    """What KiCad's electrical rules check says about some pins, labels or wires."""

    kind: str
    level: str
    message: str
    places: tuple[str, ...]


@dataclass(frozen=True)
class Netlist:
    """``nets`` has the reference and pin number of each pin. No findings: there was no check.

    ``labels`` has each net's name as it's written on its sheet. If several nets have the same
    one, it keeps the names of the sheets before it.
    """

    parts: dict[str, NetPart]
    nets: dict[str, list[PinPlace]]
    labels: dict[str, str]
    findings: tuple[RuleFinding, ...] | None


def plain_name(net: str) -> str:
    """A net's name as KiCad shows it. In files it writes the slash in another way."""
    return net.replace("{slash}", "/")


def is_unnamed(net: str) -> bool:
    """Whether KiCad made up the name of this net."""
    return net.startswith(("Net-(", "unconnected-("))


def _labels(nets: Iterable[str]) -> dict[str, str]:
    """The short name of each net, from the names as they are in a file."""
    ends = {net: net.rpartition("/")[2] for net in nets}
    found = Counter(ends.values())
    return {
        plain_name(net): plain_name(end if found[end] == 1 else net) for net, end in ends.items()
    }


@contextmanager
def _copied(root: Path, sheets: Mapping[Path, str], links: Iterable[Path]) -> Iterator[Path]:
    """The root sheet in a temporary copy of the project that has only what KiCad needs.

    KiCad says nothing about a sheet that it doesn't find, so the links on the way to one have to
    be there too.
    """
    with TemporaryDirectory(prefix="kt-", ignore_cleanup_errors=True) as folder:

        def place(file: Path) -> Path:
            copy = folder / file.relative_to(root.parent)
            copy.parent.mkdir(parents=True, exist_ok=True)
            return copy

        for sheet, text in sheets.items():
            place(sheet).write_text(text, encoding="utf-8", newline="")
        for link in dict.fromkeys(links):
            place(link).symlink_to(os.readlink(link))
        project = root.with_suffix(".kicad_pro")
        if project.is_file():
            shutil.copyfile(project, place(project))
        yield place(root)


def _run_all(program: Path, runs: Sequence[Sequence[str]]) -> list[str]:
    """What KiCad says to each of these commands, all given at the same time."""
    started = [
        subprocess.Popen(
            [str(program), *run],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
        )
        for run in runs
    ]
    try:
        return [run.communicate(timeout=_LONGEST_WAIT)[0].strip() for run in started]
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"KiCad gave no answer within {_LONGEST_WAIT} seconds") from None
    finally:
        for run in started:
            run.kill()


def read_netlist(root: Path, sheets: Mapping[Path, str], links: Iterable[Path] = ()) -> Netlist:
    """Ask KiCad for the netlist and its rule check.

    ``sheets`` has the text of every sheet, and ``links`` are those that lead to a sheet.
    """
    program = kicad_program()
    if program is None:
        raise ValueError("this needs KiCad's command line program, kicad-cli, and it wasn't found")
    with _copied(root.resolve(), sheets, links) as copy:
        netlist, rules = copy.with_name("kt-netlist.xml"), copy.with_name("kt-rules.json")
        levels = ("--severity-error", "--severity-warning")
        said = _run_all(
            program,
            (
                ("sch", "export", "netlist", "--format", "kicadxml", "-o", str(netlist), str(copy)),
                ("sch", "erc", "--format", "json", *levels, "-o", str(rules), str(copy)),
            ),
        )
        if not netlist.is_file():
            reason = said[0].splitlines()[-1] if said[0] else "it gave no reason"
            raise ValueError(f"KiCad can't make a netlist of {root.name}: {reason}")
        found = rules.read_text(encoding="utf-8") if rules.is_file() else ""
        return parse_netlist(netlist.read_text(encoding="utf-8"), found)


def parse_netlist(netlist: str, rules: str = "") -> Netlist:
    """Read KiCad's netlist in its XML form, and its rule check as JSON if there is one."""
    tree = ElementTree.fromstring(netlist)
    known = {
        (part.get("lib"), part.get("part")): {
            pin.get("num", ""): (pin.get("name", ""), pin.get("type", ""))
            for pin in part.iter("pin")
        }
        for part in tree.iter("libpart")
    }
    nets: dict[str, list[PinPlace]] = {}
    pins: dict[str, dict[str, Pin]] = {}
    named = {net.get("name", ""): net for net in tree.iter("net")}
    for written, net in named.items():
        name = plain_name(written)
        for node in net.iter("node"):
            reference, number = node.get("ref", ""), node.get("pin", "")
            nets.setdefault(name, []).append((reference, number))
            pins.setdefault(reference, {})[number] = Pin("", node.get("pintype", ""), name)
    parts = {}
    for component in tree.iter("comp"):
        reference = component.get("ref", "")
        source, sheet = component.find("libsource"), component.find("sheetpath")
        key = (source.get("lib"), source.get("part")) if source is not None else (None, None)
        connected = pins.get(reference, {})
        for number, (called, kind) in known.get(key, {}).items():
            joins = connected[number].net if number in connected else ""
            connected[number] = Pin(called, kind, joins)
        marks = {item.get("name") for item in component.findall("property")}
        parts[reference] = NetPart(
            reference=reference,
            value=component.findtext("value") or "",
            footprint=component.findtext("footprint") or "",
            symbol=":".join(word or "" for word in key),
            sheet=sheet.get("names", "/") if sheet is not None else "/",
            fitted="dnp" not in marks,
            on_board="exclude_from_board" not in marks,
            pins=connected,
        )
    return Netlist(parts, nets, _labels(named), tuple(_findings(rules)) if rules else None)


def _findings(rules: str) -> Iterator[RuleFinding]:
    for sheet in json.loads(rules)["sheets"]:
        for item in sheet["violations"]:
            if _NOT_ABOUT_THE_CIRCUIT.fullmatch(item["type"]):
                continue
            places = []
            for thing in item["items"]:
                pin = _PIN_IN_A_FINDING.fullmatch(thing["description"])
                places.append(f"{pin[1]}.{pin[2]}" if pin else thing["description"])
            yield RuleFinding(item["type"], item["severity"], item["description"], tuple(places))

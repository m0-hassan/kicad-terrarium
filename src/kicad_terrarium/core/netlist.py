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
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory, mkdtemp
from threading import Lock
from types import MappingProxyType

from kicad_terrarium.core.discover import document_id, doubled_references, sheet_files
from kicad_terrarium.core.formats import kicad_for_sheets
from kicad_terrarium.core.kicad import KicadVersion, copy_settings, kicad_program
from kicad_terrarium.core.matching import number_order
from kicad_terrarium.core.net_names import short_name
from kicad_terrarium.core.project import (
    RootSheet,
    SheetTree,
    project_file_of,
    project_settings,
    with_every_use,
)
from kicad_terrarium.core.sexpr import quote

_LONGEST_WAIT = 300
_ABOVE_ALL = "6b740000-0000-4000-8000-000000000001"
_NOTE = re.compile(r"\d\d:\d\d:\d\d( [AP]M)?: ")
_NOT_ABOUT_THE_CIRCUIT = re.compile(
    r"endpoint_off_grid|lib_symbol_.*|footprint_.*|unresolved_variable"
)
_PIN_IN_A_FINDING = re.compile(r"Symbol (\S+) Pin (\S+) \[.*\]")
_NOT_ALLOWED_IN_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_beginning = Lock()
_at_work: list[subprocess.Popen[str]] = []
_in_use: list[str] = []


@dataclass(frozen=True)
class Pin:
    """``kind`` is KiCad's electrical type, such as ``input``. An open pin has no ``net``."""

    number: str
    name: str
    kind: str
    net: str

    @property
    def only_name(self) -> str:
        """The name, or nothing if it lists several, because then any of them may count."""
        name = self.name.replace("{slash}", "/").strip()
        return "" if re.search(r"[/,;|()\s]", name) else name


Place = tuple[str, Pin]


@dataclass(frozen=True)
class NetPart:
    reference: str
    value: str
    footprint: str
    symbol: str
    sheet: str
    fitted: bool
    on_board: bool
    pins: tuple[Pin, ...]
    description: str = ""

    @property
    def is_resistor(self) -> bool:
        return self._is_a("R")

    @property
    def is_capacitor(self) -> bool:
        return self._is_a("CP?")

    def _is_a(self, letters: str) -> bool:
        """Whether it has two pins and the letters of a kind, as its reference or its symbol."""
        symbol = self.symbol.partition(":")[2]
        return len(self.pins) == 2 and any(
            re.match(pattern, name)
            for pattern, name in ((rf"{letters}\d", self.reference), (rf"{letters}(_|$)", symbol))
        )


@dataclass(frozen=True)
class RuleFinding:
    """What KiCad's electrical rules check says about some pins, labels or wires."""

    kind: str
    level: str
    message: str
    places: tuple[str, ...]


@dataclass(frozen=True)
class Netlist:
    """``nets`` has the reference and the pin of everything on a net. No findings: no check.

    ``labels`` has each net's name as it's written on its sheet. If several nets have the same
    one, it keeps the names of the sheets before it. ``doubled`` counts the parts that have the
    same reference. KiCad doesn't keep them apart, so their pins are those of all of them.
    ``lost`` are pins that KiCad should mention and doesn't. Here they look open.
    """

    parts: dict[str, NetPart]
    nets: dict[str, list[Place]]
    labels: dict[str, str]
    findings: tuple[RuleFinding, ...] | None
    doubled: dict[str, int]
    lost: tuple[str, ...]

    def parts_on(self, net: str) -> set[str]:
        """The references of the parts on a net."""
        return {reference for reference, _pin in self.nets.get(net, ())}

    def others(self, net: str, part: NetPart) -> set[str]:
        """The other parts on a net."""
        return self.parts_on(net) - {part.reference}

    def behind(self, net: str, part: NetPart) -> Iterator[str]:
        """A net, and what the resistors on it lead to, always in the same order."""
        yield net
        for reference in sorted(self.others(net, part)):
            other = self.parts[reference]
            if other.is_resistor:
                yield from (pin.net for pin in other.pins if pin.net not in {"", net})

    def called(self, net: str) -> str:
        """A net's name as it's written on its sheet."""
        return self.labels.get(net, net)


def plain_name(net: str) -> str:
    """A net's name as KiCad shows it. In files it writes the slash in another way."""
    return net.replace("{slash}", "/")


def _labels(nets: Iterable[str]) -> dict[str, str]:
    """The short name of each net, from the names as they are in a file."""
    ends = {net: short_name(net) for net in nets}
    found = Counter(ends.values())
    return {
        plain_name(net): plain_name(end if found[end] == 1 else net) for net, end in ends.items()
    }


def _sheet_with(roots: Mapping[Path, RootSheet], folder: Path) -> str:
    """One more sheet that holds all root sheets of a project, as KiCad has it in its memory."""
    files = [Path(os.path.relpath(sheet, folder)).as_posix() for sheet in roots]
    inside = "".join(
        f"""(sheet (at {20 * number} 20) (size 10 10) (uuid "{called.identifier}")
        (property "Sheetname" {quote(called.name)} (at {20 * number} 20 0))
        (property "Sheetfile" {quote(file)} (at 0 0 0)))"""
        for number, (file, called) in enumerate(zip(files, roots.values(), strict=True), 1)
    )
    return f"""(kicad_sch (version 20250114) (generator "kt") (uuid "{_ABOVE_ALL}") (paper "A4")
    (lib_symbols) {inside} (sheet_instances (path "/" (page "1"))))"""


def _highest(start: Path, written: str) -> Path:
    """The uppermost folder on the way from one sheet to another."""
    place = highest = start
    for step in PurePosixPath(written).parts:
        place = place.parent if step == ".." else place / step
        highest = min(highest, place, key=lambda folder: len(folder.parts))
    return highest


@contextmanager
def _temporary_folder() -> Iterator[str]:
    with _beginning:
        place = TemporaryDirectory(prefix="kt-", ignore_cleanup_errors=True)
        _in_use.append(place.name)
    try:
        with place as folder:
            yield folder
    finally:
        _in_use.remove(place.name)


def leave_nothing() -> None:
    """Stop every ``kicad-cli`` that is at work and delete its files, for a kt that ends at once.

    Another thread that waits for one of them would go on now, but it can't begin anything new.
    """
    _beginning.acquire(timeout=1)
    for run in [*_at_work]:
        run.kill()
    for folder in [*_in_use]:
        shutil.rmtree(folder, ignore_errors=True)


@contextmanager
def _copied(root: Path, tree: SheetTree, sheets: Mapping[Path, str]) -> Iterator[Path]:
    """The root sheet in a temporary copy of the project that has only what KiCad needs.

    KiCad says nothing about a sheet that it doesn't find, so the links and folders on the way to
    one have to be there too. ``kicad-cli`` only takes a project file with the name of the root
    sheet. If the identifiers of the two differ, it goes by the sheet and loses every net without a
    name. It also takes only one root sheet, so several get a sheet above them.
    """
    folders = [root.parent, *(file.parent for file in (*sheets, *tree.links))]
    for sheet, text in sheets.items():
        folders += [_highest(sheet.parent, name) for name in sheet_files(text) if ".." in name]
    above = Path(os.path.commonpath(folders))
    with _temporary_folder() as folder:

        def place(file: Path) -> Path:
            copy = folder / file.relative_to(above)
            copy.parent.mkdir(parents=True, exist_ok=True)
            return copy

        several = len(tree.roots) > 1
        for sheet, text in sheets.items():
            if several:
                for _, identifier in tree.roots.values():
                    if identifier:
                        text = text.replace(f'"/{identifier}', f'"/{_ABOVE_ALL}/{identifier}')
            elif sheet in tree.roots and (own := document_id(text)):
                text = text.replace(own, tree.roots[sheet].identifier or own, 1)
            place(sheet).write_text(text, encoding="utf-8", newline="")
        for link in dict.fromkeys(tree.links):
            place(link).symlink_to(os.readlink(link))
        project = project_file_of(root)
        top = place(root.with_name(f"kt-{root.name}") if several else root)
        if several:
            top.write_text(_sheet_with(tree.roots, root.parent), encoding="utf-8")
        if project.is_file():
            settings = project_settings(project)
            if several:
                settings["schematic"].pop("top_level_sheets")
            top.with_suffix(".kicad_pro").write_text(json.dumps(settings), encoding="utf-8")
        yield top


def _run_all(program: Path, runs: Sequence[Sequence[str]]) -> list[str]:
    """What KiCad says to each of these commands, all given at the same time.

    Each has a temporary folder of its own, because two that share a lock file can lose messages,
    and a copy of the settings, because KiCad would write into the user's own.
    """

    def surroundings() -> dict[str, str]:
        own = mkdtemp(dir=folder)
        return {**os.environ, "TMPDIR": own, "KICAD_CONFIG_HOME": str(copy_settings(Path(own)))}

    with _temporary_folder() as folder:
        with _beginning:
            started = [
                subprocess.Popen(
                    [str(program), *run],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    encoding="utf-8",
                    errors="replace",
                    env=surroundings(),
                )
                for run in runs
            ]
            _at_work.extend(started)
        try:
            return [run.communicate(timeout=_LONGEST_WAIT)[0].strip() for run in started]
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"KiCad gave no answer within {_LONGEST_WAIT} seconds") from None
        finally:
            for run in started:
                run.kill()
                _at_work.remove(run)


def _reason(said: str) -> str:
    """KiCad's last line. Lines with a time in front are notes about KiCad itself."""
    lines = [line for line in said.splitlines() if line.strip()]
    return ([line for line in lines if not _NOTE.match(line)] or lines or ["it gave no reason"])[-1]


def _refuse_newer(program: Path, sheets: Mapping[Path, str]) -> None:
    """Raise if the sheets are from a newer KiCad, which this one doesn't say."""
    here = KicadVersion.parse(_run_all(program, [("version",)])[0])
    needed = kicad_for_sheets(sheets.values())
    if here is not None and here.major + here.is_nightly < needed:
        found = f"this computer has KiCad {here.major}"
        raise ValueError(f"the sheets need KiCad {needed}, and {found}")


def read_netlist(
    root: Path, tree: SheetTree, sheets: Mapping[Path, str], *, rules: bool = True
) -> Netlist:
    """Ask KiCad for the netlist, and for its rule check if ``rules`` says so.

    ``sheets`` has the text of every sheet.
    """
    program = kicad_program()
    if program is None:
        raise ValueError("this needs KiCad's command line program, kicad-cli, and it wasn't found")
    with _copied(root.resolve(), tree, sheets) as copy:
        netlist, checked = copy.with_name("kt-netlist.xml"), copy.with_name("kt-rules.json")
        levels = ("--severity-error", "--severity-warning")
        runs = (
            ("sch", "export", "netlist", "--format", "kicadxml", "-o", str(netlist), str(copy)),
            ("sch", "erc", "--format", "json", *levels, "-o", str(checked), str(copy)),
        )
        said = _run_all(program, runs if rules else runs[:1])
        if not netlist.is_file():
            _refuse_newer(program, sheets)
            raise ValueError(f"KiCad can't make a netlist of {root.name}: {_reason(said[0])}")
        found = checked.read_text(encoding="utf-8") if checked.is_file() else ""
        doubled = doubled_references(with_every_use(tree, sheets), tree.places)
        return parse_netlist(netlist.read_text(encoding="utf-8"), found, doubled)


def _pin_on(net: str, node: ElementTree.Element) -> Pin:
    """A pin as it's connected. KiCad writes its number behind the name again."""
    number = node.get("pin", "")
    name = node.get("pinfunction", "").removesuffix(f"_{number}")
    return Pin(number, name, node.get("pintype", "").removesuffix("+no_connect"), net)


def _merged(pins: Iterable[Pin]) -> tuple[Pin, ...]:
    """Each pin once for every net that it's on.

    A symbol can have several pins with the same number, or without one. The number is connected
    if one of them is.
    """
    alike: dict[str, dict[Pin, None]] = defaultdict(dict)
    for pin in pins:
        alike[pin.number or pin.name][pin] = None
    found = [
        pin for same in alike.values() for pin in [pin for pin in same if pin.net] or list(same)[:1]
    ]
    return tuple(sorted(found, key=lambda pin: number_order(pin.number or pin.name)))


def _lost(part: ElementTree.Element, connected: Iterable[Pin]) -> Iterator[str]:
    """The pins of a part that are on no net, not even on one for an open pin.

    A unit without any pin on a net isn't placed, unless the part has no other one. A pin that it
    shares with another unit says nothing about that.
    """
    listed = {pin.number for pin in connected}
    units = [[pin.get("num", "") for pin in unit.iter("pin")] for unit in part.iter("unit")]
    uses = Counter(number for numbers in units for number in {*numbers})
    for numbers in units:
        own = [number for number in numbers if uses[number] == 1]
        if len(units) == 1 or listed.intersection(own or numbers):
            yield from (f"{part.get('ref')}.{name}" for name in numbers if name not in listed)


def parse_netlist(
    netlist: str, rules: str = "", doubled: Mapping[str, int] = MappingProxyType({})
) -> Netlist:
    """Read KiCad's netlist in its XML form, and its rule check as JSON if there is one.

    KiCad has one list of pins for every symbol, also if two sheets have different versions of it.
    So the list only counts for pins that are on no net.
    """
    tree = ElementTree.fromstring(_NOT_ALLOWED_IN_XML.sub("", netlist))
    known = {
        (part.get("lib"), part.get("part")): [
            Pin(pin.get("num", ""), pin.get("name", ""), pin.get("type", ""), "")
            for pin in part.iter("pin")
        ]
        for part in tree.iter("libpart")
    }
    names: dict[str, None] = {}
    joined: dict[str, list[Pin]] = defaultdict(list)
    for net in tree.iter("net"):
        name = net.get("name", "")
        if name.startswith("unconnected-("):
            name = ""
        else:
            name += f" ({net.get('code')})" * (name in names)
            names[name] = None
        for node in net.iter("node"):
            joined[node.get("ref", "")].append(_pin_on(plain_name(name), node))
    parts = {}
    lost: list[str] = []
    for component in tree.iter("comp"):
        reference = component.get("ref", "")
        lost += _lost(component, joined[reference])
        source, sheet = component.find("libsource"), component.find("sheetpath")
        key = (source.get("lib"), source.get("part")) if source is not None else (None, None)
        marks = {
            item.get("name") for item in component.findall("property") if item.get("value") is None
        }
        parts[reference] = NetPart(
            reference=reference,
            value=component.findtext("value") or "",
            footprint=component.findtext("footprint") or "",
            symbol=":".join(filter(None, key)),
            sheet=sheet.get("names", "/") if sheet is not None else "/",
            fitted="dnp" not in marks,
            on_board="exclude_from_board" not in marks,
            pins=_merged([*joined[reference], *known.get(key, [])]),
            description=component.findtext("description") or "",
        )
    nets: dict[str, list[Place]] = {plain_name(name): [] for name in names}
    for reference, part in parts.items():
        for pin in part.pins:
            if pin.net:
                nets[pin.net].append((reference, pin))
    return Netlist(
        parts,
        nets,
        _labels(names),
        tuple(_findings(rules)) if rules else None,
        {reference: count for reference, count in doubled.items() if reference in parts},
        tuple(dict.fromkeys(lost)),
    )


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

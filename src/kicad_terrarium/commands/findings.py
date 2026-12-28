"""What a check found, as titled lists that name each thing once."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from kicad_terrarium.commands.layout import INDENT, Layout
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS
from kicad_terrarium.core.matching import number_order
from kicad_terrarium.core.model_files import MODELS
from kicad_terrarium.core.models import Diagnostic

MOST_LINES, MOST_NAMES = 8, 12
ELSEWHERE, NOWHERE = "missing on other computers", "missing on this computer too"
ONCE_THERE = "once their files are in the project's folder or in Downloads"
_KINDS = (SYMBOLS.stock, FOOTPRINTS.stock, MODELS)
_NOWHERE = {"missing-library", "missing-model"}
_NOT_MISSING = {
    "misplaced-model",
    "undownloaded-model",
    "unlisted-library",
    "unreadable-model",
    "unstored-model",
}
_WITHOUT_FILE = {"missing-model", "undownloaded-model"}
_UNREADABLE = "files that can't be read"
_ONLY_HERE = "paths that only work here"
_BAD_NAMES = "names that don't say the library"
_UPDATES = "an update would change these"
WITHOUT_MODELS = "The board can be made without 3D models."
TITLES = {
    "absolute-path": _ONLY_HERE,
    "backslash-path": "paths that only work on Windows",
    "bridged-part": "parts with both ends on one net",
    "crystal-capacitors": "crystals with far too large capacitors",
    "datasheet-pin-mismatch": "pin numbers that differ from the datasheet",
    "disabled-library": "libraries that are switched off",
    "doubled-pin": "pin numbers that a symbol has twice",
    "duplicate-registration": "libraries with two paths",
    "duplicate-symbol": "symbols that are defined twice",
    "edited-kicad-part": "KiCad's own parts, changed on this computer",
    "external-board": "board outside the project",
    "external-drawing-sheet": "drawing sheet outside the project",
    "external-footprint-library": "libraries that are different for others",
    "external-library": ELSEWHERE,
    "external-model": ELSEWHERE,
    "external-path": "paths that leave the project",
    "external-project-table": "library table outside the project",
    "external-simulation-model": "simulation models outside the project",
    "external-symbol-library": "libraries that are different for others",
    "footprint-changed": _UPDATES,
    "inheritance-cycle": "symbols that extend each other",
    "invalid-board": _UNREADABLE,
    "invalid-datasheet-file": "datasheet files that kt can't use",
    "invalid-footprint": _UNREADABLE,
    "invalid-footprint-id": _BAD_NAMES,
    "invalid-library": _UNREADABLE,
    "invalid-project": "what went wrong",
    "invalid-schematic": _UNREADABLE,
    "invalid-symbol-id": _BAD_NAMES,
    "invalid-table": _UNREADABLE,
    "lost-ground": "capacitors without a ground",
    "mirrored-footprint": "pads that run the wrong way round",
    "misplaced-model": "in the project or KiCad, but with a path that leads nowhere",
    "missing-cache-symbol": "parts that KiCad can't draw",
    "missing-footprint": "footprints that aren't in their library",
    "missing-library": NOWHERE,
    "missing-model": NOWHERE,
    "missing-path": "files that don't exist",
    "missing-project-table": "no library table in the project",
    "missing-symbol": "symbols that aren't in their library",
    "newer-library": "libraries for a newer KiCad",
    "newer-stock-part": "parts that need a newer KiCad",
    "nonportable-model": ELSEWHERE,
    "nonportable-path": _ONLY_HERE,
    "outside-folder": "beside the project folder",
    "package-differs": "pads that differ from the datasheet's package",
    "package-mismatch": "another package than in the datasheet",
    "package-not-compared": "packages that weren't compared",
    "pad-without-pin": "pads without a pin",
    "pin-map-not-checked": "pin maps that weren't checked",
    "pin-name-differs": "pin names that differ from the datasheet",
    "pin-pad-mismatch": "pins without a pad",
    "pins-elsewhere": "pins that are elsewhere in KiCad's own symbol",
    "plug-order": "plugs with another order than their cable",
    "project-root": "not the whole project",
    "reversed-diode": "diodes the wrong way round",
    "reversed-part": "parts the wrong way round",
    "skipped-library": "libraries that were left out",
    "split-supply": "supplies that nothing feeds",
    "start-pin": "pins that keep a processor from starting",
    "supply-mixed-up": "supply and ground mixed up",
    "swapped-lines": "swapped data lines",
    "swapped-pins": "swapped pins",
    "symbol-changed": _UPDATES,
    "table-cycle": "library tables that include each other",
    "unassigned-footprint": "parts without a footprint",
    "unchecked-footprints": "footprints that weren't compared",
    "unchecked-models": "3D models that weren't checked",
    "undownloaded-model": "still in Git LFS, so run 'git lfs pull'",
    "unknown-format": "files that this version of kt can't check",
    "unknown-stock-library": "libraries that this version of kt doesn't know",
    "unlisted-library": "in the project, but not in its library table",
    "unreadable-model": "in a format that KiCad can't read",
    "unstored-model": "embedded 3D models without their data",
    "unsupported-library-format": "libraries that KiCad can't read",
    "unsupported-library-type": "libraries that aren't files",
    "unused-datasheet-file": "datasheet files without a part",
    "usb-c-resistors": "USB-C sockets without the right resistors",
    "wrong-pin-order": "symbols for another package",
    "wrong-spelling": "wrong spelling",
}


def only_lacks_models(findings: Iterable[Diagnostic]) -> str:
    """What a project lacks if everything but 3D models is there, or nothing."""
    errors = [finding for finding in findings if finding.level == "error"]
    if not errors or any(finding.code not in _WITHOUT_FILE for finding in errors):
        return ""
    return "a 3D model" if len({finding.name for finding in errors}) == 1 else "3D models"


def title_of(finding: Diagnostic) -> str:
    """The list that a finding belongs to."""
    if finding.row in _KINDS and finding.code not in _NOT_MISSING:
        return NOWHERE if finding.code in _NOWHERE else ELSEWHERE
    code = finding.code or "other"
    return TITLES.get(code, code.replace("-", " "))


def by_name(name: str) -> list[tuple[bool, int, str]]:
    """A sorting key for the order in which people look something up."""
    return number_order(name.casefold())


def in_a_row(names: Iterable[str], most: int | None = MOST_NAMES) -> str:
    """Names in the order people count, each once, and how many more there are."""
    ordered = sorted(dict.fromkeys(names), key=by_name)
    more = len(ordered) - most if most is not None else 0
    if more <= 1:
        return ", ".join(ordered)
    return f"{', '.join(ordered[:most])} and {more} more"


def _is_warning(findings: Iterable[Diagnostic]) -> bool:
    return all(finding.level == "warning" for finding in findings)


def _show_names(page: Layout, findings: Iterable[Diagnostic]) -> bool:
    """One line for each row with all its names. True if some were left out."""
    rows: dict[str, list[str]] = {}
    for finding in findings:
        rows.setdefault(finding.row, []).append(finding.name)
    order = [*_KINDS, *rows]
    if "" in rows:
        page.text(in_a_row(rows[""]), indent=INDENT)
    named = {row: in_a_row(rows[row]) for row in sorted(rows, key=order.index) if row}
    page.rows(named, indent=INDENT)
    return any(len(set(names)) > MOST_NAMES + 1 for names in rows.values())


def _show_messages(page: Layout, messages: Sequence[str], *, precise: bool) -> bool:
    """The messages, or the first ones. True if some were left out."""
    cut = not precise and len(messages) > MOST_LINES + 1
    for message in messages[:MOST_LINES] if cut else messages:
        page.entry(message)
    if cut:
        page.text(f"and {len(messages) - MOST_LINES} more", "dim", INDENT)
    return cut


def show_gone_sheets(page: Layout, sheets: Sequence[str]) -> None:
    """The top-level sheets that are only in the project's list. Nothing needs them."""
    if sheets:
        page.gap()
    for sheet in sheets:
        page.text(f"{sheet}, so kt leaves it out.", "dim")


def show_questions(page: Layout, questions: Iterable[Diagnostic], *, precise: bool = False) -> bool:
    """What a person has to look up, because kt can't decide it. True if something was left out."""
    messages = [question.message for question in questions]
    if messages:
        page.title("what kt can't tell")
    return _show_messages(page, messages, precise=precise)


def show_updates(page: Layout, updates: Sequence[Diagnostic], *, precise: bool = False) -> bool:
    """Parts that an update from the library would change. True if something was left out."""
    if not updates:
        return False
    page.title(_UPDATES)
    if precise:
        return _show_messages(page, [item.message for item in updates], precise=True)
    _show_names(page, updates)
    return True


def show_findings(
    page: Layout, findings: Iterable[Diagnostic], *, precise: bool = False, parts_first: bool = True
) -> bool:
    """One list for each kind of finding, warnings last. True if something was left out.

    ``precise`` shows every message instead of names. ``parts_first`` puts what is wrong with
    a part before what is missing.
    """
    lists: dict[str, list[Diagnostic]] = {}
    for finding in findings:
        lists.setdefault(title_of(finding), []).append(finding)
    missing = [ELSEWHERE, NOWHERE]

    def rank(title: str) -> tuple[bool, bool, int]:
        is_missing = title in missing
        place = missing.index(title) if is_missing else 0
        return _is_warning(lists[title]), is_missing is parts_first, place

    cut = False
    for title in sorted(lists, key=rank):
        found = lists[title]
        page.title(title, "warning" if _is_warning(found) else "")
        named = [] if precise else [finding for finding in found if finding.name]
        if named:
            cut |= _show_names(page, named)
        messages = dict.fromkeys(item.message for item in found if precise or not item.name)
        cut |= _show_messages(page, list(messages), precise=precise)
    return cut

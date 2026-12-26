"""Footprints that somebody changed on the board only, for example to move the holes of a display.

KiCad allows that, but then no library has the board's version. Its next update from the library
would move everything back.
"""

import json
import os

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.models import Level
from kicad_terrarium.core.overlay import compare_versions
from kicad_terrarium.core.pads import read_holes, read_pads
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal

INSTALLED = 1_778_700_000
NAME = "Adafruit_SSD1306"
PADS = (("1", -1.27, 9.0), ("2", 1.27, 9.0))
HOLES = ((-10.0, 5.0, 3.0), (10.0, -5.0, 3.0))
MOVED = ((-11.0, 5.0, 3.0), (11.0, -5.0, 3.0))
HINT = "; kt seal keeps the design's version"


def _body(holes=HOLES, pads=PADS, *, turned=0, side="F", size=1.6, bore=1):
    """Pads and screw holes as KiCad writes them for a footprint that lies there like this."""
    up = -1 if side == "B" else 1
    drawn = [
        f'(pad "{name}" thru_hole circle (at {x} {up * y} {turned}) (size {size} {size})'
        f' (drill {bore}) (layers "*.Cu" "*.Mask"))'
        for name, x, y in pads
    ]
    drawn += [
        f'(pad "" np_thru_hole circle (at {x} {up * y} {turned}) (size {drill} {drill})'
        f' (drill {drill}) (layers "*.Cu" "*.Mask"))'
        for x, y, drill in holes
    ]
    return " ".join(drawn)


def _place(workspace, *parts, version=20260206):
    """A board with displays, given as (reference, library, body, angle, side)."""
    placed = " ".join(
        f'(footprint "{library}:{NAME}" (layer "{side}.Cu") (at 100 50 {turned})'
        f' (property "Reference" "{reference}") (path "/{reference}") {body})'
        for reference, library, body, turned, side in parts
    )
    workspace.board.write_text(f"(kicad_pcb (version {version}) {placed})")
    drawn = " ".join(
        f'(symbol (lib_id "Mine:OLED") (property "Reference" "{reference}")'
        f' (property "Footprint" "{library}:{NAME}"))'
        for reference, library, *_ in parts
    )
    pins = " ".join(f'(pin passive line (number "{number}"))' for number, _x, _y in PADS)
    copy = f'(symbol "Mine:OLED" (symbol "OLED_1_1" {pins}))'
    workspace.root.write_text(f"(kicad_sch (version 20260306) (lib_symbols {copy}) {drawn})")


def _on_front(reference, body, library="Display"):
    return reference, library, body, 0, "F"


@pytest.fixture
def display(workspace, monkeypatch):
    """A display from KiCad's library, whose holes were moved on the board."""
    share = workspace.machine / "share"
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(share))
    for name in ("Connector", "Display", "Timer"):
        workspace.footprint(share / f"footprints/{name}.pretty", "Part")
    workspace.footprint(share / "footprints/Display.pretty", NAME, _body())
    for path in (share / "footprints").rglob("*"):
        os.utime(path, (INSTALLED, INSTALLED))
    mine = workspace.machine / "Mine.pretty"
    workspace.footprint(mine, NAME, _body())
    pins = " ".join(f'(pin passive line (number "{number}"))' for number, _x, _y in PADS)
    symbols = workspace.machine / "Mine.kicad_sym"
    workspace.library(symbols, f'(symbol "OLED" (symbol "OLED_1_1" {pins}))')
    row = ("Display", "${KICAD10_FOOTPRINT_DIR}/Display.pretty", "")
    workspace.table(row, ("Mine", mine, ""), kind="fp", where="machine")
    workspace.table(("Mine", symbols, ""), where="machine")
    _place(workspace, _on_front("DS1", _body(MOVED)))
    return workspace


def _told(workspace, level=Level.PORTABLE):
    findings = audit_project(workspace.root, level).findings
    return [item.message for item in findings if item.code == "footprint-changed"]


def _seal(workspace, level=Level.PORTABLE):
    """What seal says about the footprints, after it wrote everything."""
    result = plan_seal(workspace.root, level)
    result.plan.apply()
    return [item for item in result.libraries if item.kind.stock == "footprints"]


def _copy(workspace):
    folder = workspace.project / "library/terrarium/footprints/Display.pretty"
    return (folder / f"{NAME}.kicad_mod").read_text()


def _places(pads):
    return sorted((round(pad.x, 3), round(pad.y, 3), pad.hole) for pad in pads)


@pytest.mark.parametrize("level", [Level.PORTABLE, Level.SEALED])
@pytest.mark.parametrize(("turned", "side"), [(0, "F"), (90, "F"), (0, "B"), (270, "B")])
def test_seal_keeps_holes_that_were_moved_on_the_board(display, level, turned, side):
    body = _body(MOVED, turned=turned, side=side)
    _place(display, ("DS1", "Display", body, turned, side))
    [message] = _told(display)
    assert message == (
        f"DS1: {NAME} has other holes on the board than in KiCad's library, so updating the "
        f"footprint would change them{HINT}"
    )
    [library] = _seal(display, level)
    assert (library.different, library.recovered) == ((f"Display:{NAME}",), ())
    assert _places(read_holes(_copy(display))) == sorted(MOVED)
    assert _places(read_pads(_copy(display))) == [(-1.27, 9.0, 1.0), (1.27, 9.0, 1.0)]
    assert f'"Terrarium__Display:{NAME}"' in display.board.read_text()
    assert f'"Terrarium__Display:{NAME}"' in display.root.read_text()
    assert _told(display, level) == [] and verify_project(display.root, level).diagnostics == []
    before = display.snapshot()
    [library] = _seal(display, level)
    assert library.different == () and display.snapshot() == before


@pytest.mark.parametrize(
    ("body", "what"),
    [
        (_body(((-10.0, 5.0, 3.5), (10.0, -5.0, 3.0))), "holes"),
        (_body(HOLES[:1]), "holes"),
        (_body((*HOLES, (0.0, 0.0, 3.0))), "holes"),
        (_body(pads=(("1", -2.54, 9.0), ("2", 2.54, 9.0))), "pads"),
        (_body(MOVED, (("1", 1.27, 9.0), ("2", -1.27, 9.0))), "pads and holes"),
        (_body(pads=(*PADS, ("2", 5.0, 9.0))), "pads"),
    ],
)
def test_every_other_place_counts(display, body, what):
    _place(display, _on_front("DS1", body))
    [message] = _told(display)
    assert f"has other {what} on the board" in message and message.endswith(HINT)
    assert _seal(display)[0].different == (f"Display:{NAME}",)


@pytest.mark.parametrize("bore", [{"size": 2, "bore": 1.4}, {"bore": 0.6}])
def test_another_drill_is_kept_without_a_word(display, bore):
    """Nothing is lost if somebody updates the part, so it's only worth keeping."""
    _place(display, _on_front("DS1", _body(**bore)))
    assert _told(display) == []
    assert _seal(display)[0].different == (f"Display:{NAME}",)


def test_a_footprint_that_was_moved_as_a_whole_counts(display):
    """An update puts the origin where it was, so the pads would move although they fit."""
    body = _body([(x + 5, y, d) for x, y, d in HOLES], [(name, x + 5, y) for name, x, y in PADS])
    _place(display, _on_front("DS1", body))
    assert "has other pads and holes on the board" in _told(display)[0]
    assert _seal(display)[0].different == (f"Display:{NAME}",)


def test_another_pad_shape_stays_with_kicad(display):
    _place(display, _on_front("DS1", _body(size=1.9)))
    before = display.board.read_bytes()
    assert _told(display) == [] and _seal(display) == []
    assert display.board.read_bytes() == before


def test_placements_that_differ_are_named_and_stay_with_kicad(display):
    changed = [_on_front(name, _body(MOVED)) for name in ("DS10", "DS2")]
    _place(display, _on_front("DS1", _body()), *changed)
    [message] = _told(display)
    assert message.startswith(f"DS2 and DS10: {NAME} has other holes")
    assert message.endswith("so updating the footprint would change them")
    assert _seal(display) == []
    [library] = _seal(display, Level.SEALED)
    assert library.different == () and _places(read_holes(_copy(display))) == sorted(HOLES)


def test_a_board_without_one_of_the_pads_may_be_out_of_date(display):
    _place(display, _on_front("DS1", _body(MOVED, PADS[:1])))
    [message] = _told(display)
    assert "has other pads and holes" in message and HINT not in message
    assert _seal(display) == []


def test_a_library_of_the_users_own_counts_as_it_is(display):
    _place(display, _on_front("DS1", _body(MOVED), library="Mine"))
    [message] = _told(display)
    assert "than in the library Mine, so" in message and HINT not in message
    [library] = _seal(display)
    [copy] = (display.project / "library/terrarium/footprints/Mine.pretty").iterdir()
    assert library.different == () and _places(read_holes(copy.read_text())) == sorted(HOLES)


def test_what_somebody_changed_in_kicads_library_is_no_reason(display):
    """Others have KiCad's own version there, and ``edited`` is about the one here."""
    display.footprint(display.machine / "share/footprints/Display.pretty", NAME, _body(MOVED))
    _place(display, _on_front("DS1", _body()))
    assert _told(display) == [] and _seal(display, Level.SEALED)[0].different == ()


def test_a_footprint_without_a_symbol_counts_too(display):
    board = f'(footprint "Display:{NAME}" (layer "F.Cu") (at 1 2) (property "Reference" "REF**")'
    display.board.write_text(f"(kicad_pcb (version 20260206) {board} {_body(MOVED)}))")
    display.root.write_text("(kicad_sch (version 20260306) (lib_symbols))")
    assert _told(display)[0].startswith(f"REF**: {NAME} has other holes")
    assert _seal(display)[0].different == (f"Display:{NAME}",)


@pytest.mark.parametrize("version", [20200101, 20991231])
def test_a_board_that_kt_cannot_take_footprints_from_stays_as_it_is(display, version):
    _place(display, _on_front("DS1", _body(MOVED)), version=version)
    assert _told(display) == [] and _seal(display) == []


def test_seal_shows_what_came_from_the_board(display):
    """KiCad's folder isn't named as a source, because nothing comes from there."""
    command = ["seal", str(display.root), "--dry-run"]
    told = (
        "with other pads and holes than in KiCad's library, so taken from the project's own board"
    )
    text = CliRunner().invoke(app, command).stdout
    rows = text.partition(told)[2].splitlines()[1:2]
    assert [row.split() for row in rows] == [["footprints", f"Display:{NAME}"]]
    assert "Display.pretty/" in text and str(display.machine / "share") not in text
    data = json.loads(CliRunner().invoke(app, [*command, "--json"]).stdout)
    assert data["different"] == [{"kind": "footprints", "library": "Display", "name": NAME}]
    footprints = [item for item in data["libraries"] if item["kind"] == "footprints"]
    assert [item["copied_from"] for item in footprints] == [[]]


def test_only_bare_holes_are_read_as_holes():
    paste = '(pad "" smd rect (at 0 0) (size 1 1) (layers "F.Paste"))'
    unnamed = '(pad "" thru_hole circle (at 3 0) (size 2 2) (drill 1.2) (layers "*.Cu"))'
    text = f'(footprint "{NAME}" {_body(HOLES[:1])} {paste} {unnamed})'
    assert _places(read_holes(text)) == [(-10.0, 5.0, 3.0), (3.0, 0.0, 1.2)]


@pytest.mark.parametrize(("shift", "same"), [(0.05, True), (0.2, False)])
def test_tiny_shifts_of_a_hole_do_not_count(shift, same):
    own, other = (
        f'(footprint "{NAME}" {_body(holes)})'
        for holes in (HOLES, [(x + shift, y, d) for x, y, d in HOLES])
    )
    assert bool(compare_versions(own, other)) is not same


@pytest.mark.parametrize(
    ("own", "other", "same"),
    [
        ({"1": [0], "2": [3, 6]}, {"1": [0], "2": [3], "3": [6]}, False),
        ({"1": [0, 3]}, {"1": [0]}, False),
        ({"1": [0, 3]}, {"1": [0], "2": [3]}, False),
        ({"1": [0], "S1": [3]}, {"1": [0], "SH": [3]}, True),
        ({"B12": [0]}, {"B12": [0], "A1": [0]}, True),
    ],
)
def test_a_pad_with_another_number_is_another_pad(own, other, same):
    """KiCad has renumbered many shields itself, and it puts two pads in one place of some sockets.

    A shield that is connected is reported as one that an update would take off its net.
    """
    own, other = (
        f'(footprint "{NAME}" {_body([], [(name, x, 0) for name in pads for x in pads[name]])})'
        for pads in (own, other)
    )
    assert bool(compare_versions(own, other)) is not same


def test_a_thermal_pad_can_be_drawn_in_pieces_and_with_vias():
    def pad(kind, x, y, size):
        return f'(pad "9" {kind} rect (at {x} {y}) (size {size} {size}) (layers "F.Cu"))'

    whole = [pad("smd", 0, 0, 3)]
    pieces = [pad("smd", x, y, 1.3) for x in (-0.75, 0.75) for y in (-0.75, 0.75)]
    vias = [pad("thru_hole", x, 0, 0.6).replace("(layers", "(drill 0.3) (layers") for x in (-1, 1)]
    for one, two in ((whole, pieces), (whole, [*whole, *vias]), (pieces, [*pieces, *vias])):
        first, second = (f'(footprint "{NAME}" {" ".join(pads)})' for pads in (one, two))
        assert not compare_versions(first, second) and not compare_versions(second, first)

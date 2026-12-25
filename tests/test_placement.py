"""A footprint on a board turns back into the part that its library has.

KiCad 10.0.3 placed the parts in ``fixtures/kicad10/placed``, on both sides and at odd angles.
KiCad 11.0.0-rc1 saved the same board in ``fixtures/kicad11/placed``.
"""

from dataclasses import replace
from pathlib import Path

import pytest

from kicad_terrarium.core.footprints import board_footprints, placed_reference, read_board
from kicad_terrarium.core.placement import (
    BoardFacts,
    PlacedFootprint,
    PlacementError,
    board_facts,
)
from kicad_terrarium.core.sexpr import parse

FIXTURES = Path(__file__).parent / "fixtures"
BOARD = BoardFacts(20260206, 2, frozenset(), {})
ON_THE_BACK = """\
(footprint "Parts:Pad"
		(locked yes)
		(layer "B.Cu")
		(uuid "1a")
		(at 100 50 90)
		(descr "One pad")
		(property "Reference" "R7"
			(at 0.5 1.5 270)
			(layer "B.SilkS")
			(uuid "1b")
			(effects
				(font
					(size 1 1)
				)
				(justify left mirror)
			)
		)
		(property "LCSC" "C7"
			(at 0 0 90)
			(layer "B.Fab")
			(uuid "1c")
		)
		(path "/1d/1e")
		(sheetname "/")
		(sheetfile "board.kicad_sch")
		(attr smd dnp)
		(pad "1" smd rect
			(at 1 0.5 135)
			(size 1 2)
			(layers "B.Cu" "B.Mask" "B.Paste")
			(net 1 "GND")
			(pinfunction "A")
			(pintype "passive")
			(uuid "1f")
		)
	)"""
AS_IN_THE_LIBRARY = """\
(footprint "Pad"
	(version 20260206)
	(generator "kicad-terrarium")
	(layer "F.Cu")
	(descr "One pad")
	(property "Reference" "REF**"
		(at 0.5 -1.5 0)
		(layer "F.SilkS")
		(effects
			(font
				(size 1 1)
			)
			(justify left)
		)
	)
	(attr smd)
	(pad "1" smd rect
		(at 1 -0.5 315)
		(size 1 2)
		(layers "F.Cu" "F.Mask" "F.Paste")
	)
)
"""
FROM_KICAD_6 = """\
(footprint "Parts:Pad" locked (layer "F.Cu")
    (tedit 5F68FEEE) (tstamp 2a)
    (at 100 50 180)
    (descr "One pad")
    (property "Sheetfile" "board.kicad_sch")
    (path "/2b/2c")
    (attr smd dnp)
    (fp_text reference "R7" (at 0 -1.5 180) (layer "F.SilkS")
      (effects (font (size 1 1) (thickness 0.15)))
      (tstamp 2d)
    )
    (fp_text value "10k" (at 0 1.5 180) (layer "F.Fab"))
    (fp_text user "${REFERENCE}" (at 0 0) (layer "F.Fab"))
    (fp_line (start -1 0) (end 1 0) (layer "F.SilkS") (width 0.12) (tstamp 2e))
    (pad "1" smd rect (at 1 0.5 180) (size 1 2) (layers "F.Cu" "F.Mask")
      (net 1 "GND") (pinfunction "A") (pintype "passive") (tstamp 2f))
  )"""
AS_IN_ITS_LIBRARY = """\
(footprint "Pad"
  (version 20211014)
  (generator "kicad-terrarium") (layer "F.Cu")
  (descr "One pad")
  (attr smd)
  (fp_text reference "REF**" (at 0 -1.5 0) (layer "F.SilkS")
    (effects (font (size 1 1) (thickness 0.15)))
  )
  (fp_text value "Pad" (at 0 1.5 0) (layer "F.Fab"))
  (fp_text user "${REFERENCE}" (at 0 0 180) (layer "F.Fab"))
  (fp_line (start -1 0) (end 1 0) (layer "F.SilkS") (width 0.12))
  (pad "1" smd rect (at 1 0.5 0) (size 1 2) (layers "F.Cu" "F.Mask"))
)
"""


def _part(text, board=BOARD):
    return PlacedFootprint(text, "Part", board).library_part()


def _placed(body, *, side="F", angle=0):
    return f'(footprint "Parts:Part" (layer "{side}.Cu") (at 20 10 {angle}) {body})'


def _meaning(form):
    """A form without its identifier, the same for the several ways to write one thing."""
    words = []
    for word in form.words:
        try:
            words.append(round(float(word.text), 5) + 0.0)
        except ValueError:
            words.append(word.text)
    if form.head == "at" and len(words) == 2:
        words.append(0.0)
    if form.head == "chamfer":
        words.sort()
    forms = [_meaning(item) for item in form.children if item.head != "uuid"]
    return form.head, *words, *(item for item in forms if item != ("angle", 0.0))


def _forms(text):
    root = parse(text, "footprint", everything=True)
    headers = {"generator", "generator_version", "version"}
    found = [_meaning(item) for item in root.children if item.head not in headers]
    return sorted(found, key=repr)


@pytest.mark.parametrize("saved_by", ["kicad10", "kicad11"])
@pytest.mark.parametrize("reference", ["U1", "U2", "U3", "U4"])
def test_every_placement_gives_the_part_of_the_library_back(saved_by, reference):
    """KiCad 10 makes a polygon of a rectangle at an odd angle, so U2 and U3 have none there."""
    text = (FIXTURES / saved_by / "placed/board.kicad_pcb").read_text()
    [node] = (
        item for item in board_footprints(read_board(text)) if placed_reference(item) == reference
    )
    placed = PlacedFootprint(text[node.start : node.end], "Everything", board_facts(text))
    module = FIXTURES / "kicad10/placed/Parts.pretty/Everything.kicad_mod"
    expected = _forms(module.read_text())
    if saved_by == "kicad10" and placed.turned % 90:
        expected = [form for form in expected if form[0] not in {"fp_rect", "fp_text_box"}]
    assert _forms(placed.library_part()) == expected


@pytest.mark.parametrize(
    ("version", "placed", "expected"),
    [
        (20260206, ON_THE_BACK, AS_IN_THE_LIBRARY),
        (20211014, FROM_KICAD_6, AS_IN_ITS_LIBRARY),
        (20260206, ON_THE_BACK.replace("\n", "\r\n"), AS_IN_THE_LIBRARY.replace("\n", "\r\n")),
    ],
)
def test_only_what_belongs_to_the_placement_goes(version, placed, expected):
    board = BoardFacts(version, 2, frozenset(), {})
    assert PlacedFootprint(placed, "Pad", board).library_part() == expected


@pytest.mark.parametrize(
    ("copper_layers", "before", "after"),
    [(2, 1, 1), (4, 1, 2), (4, 2, 1), (4, 3, 1), (6, 1, 4), (6, 3, 2)],
)
def test_the_inner_layers_change_places_as_far_as_the_board_has_them(copper_layers, before, after):
    line = '(fp_line (start 0 0) (end 1 0) (layer "In{}.Cu"))'
    board = BoardFacts(20260206, copper_layers, frozenset(), {})
    assert line.format(after) in _part(_placed(line.format(before), side="B"), board)
    assert line.format(before) in _part(_placed(line.format(before)), board)


@pytest.mark.parametrize("place", ["(at 20 10 90)", "(transform (translate 20 10) (rotate 90))"])
@pytest.mark.parametrize(
    ("version", "corner"), [(20260206, "(xy 21 8)"), (20260616, "(xy 2 1)"), (20261031, "(xy 2 1)")]
)
def test_the_version_of_the_board_says_from_where_a_zone_is_measured(version, corner, place):
    """Even if a script has written the place in the way of another KiCad."""
    body = f'(zone (net 0) (layers "F.Cu") (polygon (pts {corner})))'
    text = f'(footprint "A:F" (layer "F.Cu") {place} {body})'
    assert "(xy 2 1)" in _part(text, replace(BOARD, version=version))


def test_the_members_of_a_group_can_still_be_found():
    line = '(fp_line (start 0 0) (end 1 0) (layer "F.Fab") (uuid "3a"))'
    group = '(group "Pair" (uuid "3b") (members "3a"))'
    assert "uuid" not in _part(_placed(line))
    part = _part(_placed(f"{line} {group}"))
    assert line in part and group in part


def test_a_filled_zone_comes_without_its_filling():
    zone = (
        '(zone (net {}) (net_name "{}") (layer "F.Cu") (fill{} (thermal_gap 0.5))'
        " (polygon (pts (xy {}) (arc (start {}) (mid {}) (end {})))){})"
    )
    on_board = zone.format(
        1, "GND", " yes", "21 10", "21 9", "20.5 8.5", "20 9", ' (filled_polygon (layer "F.Cu"))'
    )
    part = _part(_placed(on_board, angle=90))
    assert (
        '(zone (layer "F.Cu") (fill (thermal_gap 0.5))'
        " (polygon (pts (xy 0 1) (arc (start 1 1) (mid 1.5 0.5) (end 1 0)))))"
    ) in part


def test_a_file_that_is_stored_in_the_board_comes_along():
    board = (
        '(kicad_pcb (version 20260206) (layers (0 "F.Cu" signal) (2 "B.Cu" signal))'
        ' (embedded_files (file (name "part.step") (type model) (data |AAA=|) (checksum "4a"))))'
    )
    file = '(file (name "part.step") (type model){} (checksum "4a"){})'
    part = _part(_placed(f"(embedded_files {file.format('', '')})"), board_facts(board))
    assert file.format("", " (data |AAA=|)") in part
    complete = f"(embedded_files {file.format(' (data |BBB=|)', '')})"
    assert complete in _part(_placed(complete), board_facts(board))


def test_what_kicad_11_adds_to_a_footprint_comes_along():
    line = '(fp_line (start 0 0) (end 1 0) (layer "F.Fab") (uuid "5a"))'
    ellipse = '(fp_ellipse (center 0 1) (major_radius 2) (minor_radius 1) (layer "F.Fab"))'
    constraint = '(constraint (type horizontal) (uuid "5b") (members (member "5a" start)))'
    body = '(model (type extruded) (overall_height 2) (layer "F.Fab"))'
    others = '(height 1.5) (custom_property "Lot" "7")'
    part = _part(_placed(f"{others} {line} {ellipse} {constraint} {body}"))
    assert all(form in part for form in (others, line, ellipse, constraint, body))
    assert "(attr smd)" in _part(_placed("(attr smd exclude_from_sim dnp)"))
    assert "attr" not in _part(_placed("(attr exclude_from_sim dnp)"))


def test_the_layers_of_the_board_are_counted():
    board = (
        '(kicad_pcb (version 20260206) (layers (0 "F.Cu" signal) (4 "In1.Cu" signal)'
        ' (2 "B.Cu" signal) (39 "User.1" front "Glue") (41 "User.2" user)))'
    )
    facts = board_facts(board)
    assert (facts.version, facts.copper_layers, facts.sided) == (20260206, 3, {"User.1"})


@pytest.mark.parametrize(
    ("side", "body", "reason"),
    [
        ("F", '(dimension (type aligned) (layer "F.Fab"))', r"it has a \(dimension \.\.\.\) form"),
        ("B", '(pad "1" smd rect (at 0 0) (padstack (mode custom)))', r"with \(padstack \.\.\.\)"),
        ("B", '(pad "1" smd rect (at 0 0) (tenting (front yes)))', r"with \(tenting \.\.\.\)"),
        ("B", '(fp_line (start 0 0) (end 1 0) (layer "User.1"))', r"uses the layer User\.1"),
        ("B", "(fp_line (start 0 0) (end 1 0) (end_shape arrow))", r"with \(end_shape \.\.\.\)"),
        (
            "B",
            '(fp_ellipse (center 0 1) (layer "B.Fab"))',
            r"a \(fp_ellipse \.\.\.\) form of KiCad 11",
        ),
        (
            "B",
            '(model (type extruded) (layer "B.Fab"))',
            r"has a \(model \.\.\.\) form of KiCad 11",
        ),
        ("B", '(pad "1" smd rect (at 0))', r"one of its \(at \.\.\.\) forms has no coordinates"),
    ],
)
def test_what_kt_cannot_turn_back_is_named(side, body, reason):
    board = BoardFacts(20260206, 2, frozenset({"User.1"}), {})
    with pytest.raises(PlacementError, match=reason):
        _part(_placed(body, side=side), board)
    if side == "B" and "(at 0)" not in body:
        assert body in _part(_placed(body), board)

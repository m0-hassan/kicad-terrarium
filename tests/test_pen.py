import math

import pytest

from kicad_terrarium.core.pen import SIMPLE, draw_lines
from kicad_terrarium.core.strokes import Fill, Stroke


def line(*points, tone=0, **more):
    return Stroke(points, tone, **more)


def ring(x, y, wide, high, steps=72, **more):
    angles = [math.tau * step / steps for step in range(steps + 1)]
    points = ((x + wide * math.cos(a), y + high * math.sin(a)) for a in angles)
    return line(*points, smooth=True, **more)


def drawn(*strokes):
    cells = draw_lines(strokes)
    columns, rows = (range(max(place[axis] for place in cells) + 1) for axis in (0, 1))
    lines = ("".join(cells[c, r].char if (c, r) in cells else " " for c in columns) for r in rows)
    return "\n".join(line.rstrip() for line in lines).strip("\n")


def is_dotted(text):
    return all(char.isspace() or 0x2800 < ord(char) < 0x2900 for char in text)


SQUARE = (0.5, 0.5), (6.5, 0.5), (6.5, 2.5), (0.5, 2.5), (0.5, 0.5)
TRIANGLE = (1, 0.5), (9, 2.5), (1, 4.5), (1, 0.5)


def test_straight_lines_are_box_characters_that_meet():
    middle = line((3.5, 0.5), (3.5, 4))
    assert drawn(line(*SQUARE), middle) == "┌──┬──┐\n│  │  │\n└──┼──┘\n   │"


def test_a_line_that_ends_right_before_another_one_is_led_into_it():
    assert drawn(line((3.5, 0), (3.5, 3)), line((4, 1.5), (7, 1.5))) == "   │\n   ├───\n   │"


@pytest.mark.parametrize("last", [3, 4])
def test_a_shape_with_a_leaning_side_is_dotted_all_around(last):
    sides = [line(a, b) for a, b in zip(TRIANGLE, TRIANGLE[1:last], strict=False)]
    assert is_dotted(drawn(line(*TRIANGLE)))
    whole = [*sides, line(*TRIANGLE[last - 1 :], TRIANGLE[0])] if last < 4 else sides
    assert is_dotted(drawn(*whole))


def test_only_the_shape_itself_is_dotted():
    text = drawn(line(*TRIANGLE), line((12.5, 0), (12.5, 5)), line((9, 2.5), (12, 2.5), tone=1))
    assert text.count("│") == 4 and text.count("┤") == 1
    assert "──┤" in text.splitlines()[2]


def test_a_box_with_a_leaning_line_in_it_stays_a_box():
    text = drawn(line(*SQUARE), line((2, 2), (5, 1)))
    assert text.splitlines()[0] == "┌─────┐" and text.splitlines()[2] == "└─────┘"


def dots_of(stroke):
    return {
        (2 * column + across, 4 * row + down)
        for (column, row), cell in draw_lines([stroke]).items()
        for across, column_of_dots in enumerate(((1, 2, 4, 64), (8, 16, 32, 128)))
        for down, dot in enumerate(column_of_dots)
        if ord(cell.char) & dot
    }


@pytest.mark.parametrize("high", [1.0, 1.5, 2.0, 2.25, 2.5, 3.0, 4.1, 5.7])
def test_a_round_shape_is_a_thin_closed_line_as_wide_as_the_shape(high):
    dots = dots_of(ring(8, 4, 2 * high, high))
    for axis in (0, 1):
        places = [dot[axis] for dot in dots]
        assert min(places) + max(places) == 31
        assert (max(places) - min(places)) / 2 == pytest.approx(4 * high, abs=0.5)
    for x, y in dots:
        around = {(x + a, y + b) for a in (-1, 0, 1) for b in (-1, 0, 1)} & dots
        assert len(around) == 3


@pytest.mark.parametrize("wide", [1, 1.06, 1.2])
@pytest.mark.parametrize("high", [1.0, 1.6, 2.2, 2.9, 4.4])
@pytest.mark.parametrize("middle", [(9.5, 6.5), (9.3, 6.4), (9.75, 6.6)])
def test_a_round_shape_looks_the_same_from_all_sides(middle, high, wide):
    dots = dots_of(ring(*middle, 2 * high * wide, high))
    x, y = (min(dot[axis] for dot in dots) + max(dot[axis] for dot in dots) for axis in (0, 1))
    assert dots == {(x - a, b) for a, b in dots} == {(a, y - b) for a, b in dots}
    if wide == 1:
        assert dots == {((x + 2 * b - y) / 2, (y + 2 * a - x) / 2) for a, b in dots}


def test_a_filled_circle_has_a_dot_everywhere_inside_its_line():
    line, area = (dots_of(ring(8, 4, 6, 3, fill=fill)) for fill in (Fill.NOTHING, Fill.SOLID))
    assert line < area
    for x, y in area:
        row = [a for a, b in line if b == y]
        assert min(row) <= x <= max(row)
    assert len(area) == sum(
        max(a for a, b in line if b == y) - min(a for a, b in line if b == y) + 1
        for y in {b for _a, b in line}
    )


@pytest.mark.parametrize(
    ("shape", "char"),
    [
        (ring(1.5, 0.5, 0.5, 0.25), "○"),
        (ring(1.5, 0.5, 0.5, 0.25, fill=Fill.SOLID), "•"),
        (ring(1.5, 0.5, 1.2, 0.6, fill=Fill.SOLID), "●"),
        (line((0.5, 0.2), (2.5, 0.5), (0.5, 0.8), (0.5, 0.2)), "▶"),
        (line((1, 0.9), (2, 0.9), (1.5, 0.1), (1, 0.9)), "▲"),
    ],
)
def test_what_is_as_small_as_a_character_becomes_one(shape, char):
    assert drawn(shape).strip() == char


def test_a_mark_lies_on_top_of_the_line_through_it():
    assert drawn(line((0, 0.5), (5, 0.5)), ring(2.5, 0.5, 0.5, 0.25, tone=1)) == "──○──"


def test_a_filled_shape_is_full_of_dots():
    empty, full = (draw_lines([line(*TRIANGLE, fill=fill)]) for fill in (Fill.TINT, Fill.SOLID))
    assert full[3, 2].char == "⣿" and (3, 2) not in empty


def test_a_plate_thinner_than_a_character_is_one_line():
    plate = line((0, 0.2), (6, 0.2), (6, 0.8), (0, 0.8), (0, 0.2))
    assert drawn(plate, line((3.5, 1), (3.5, 3), tone=1)) == "───┬──\n   │\n   │"


@pytest.mark.parametrize(
    "points",
    [
        ((1, 1), (1, 1)),
        ((1, 1), (1, 1), (1, 1), (1, 1)),
        ((1, 1), (2, 1), (2, 1), (1, 1)),
        ((1, 1), (1, 1), (2, 1.4), (1, 1)),
    ],
)
def test_shapes_without_an_area_do_no_harm(points):
    assert all(cell.char.strip() for cell in draw_lines([line(*points)]).values())


def test_simple_characters_stand_for_all_others():
    shapes = [line(*SQUARE), line(*TRIANGLE), ring(20, 4, 6, 3), ring(30.5, 1.5, 0.5, 0.25)]
    text = drawn(*shapes).translate(SIMPLE)
    assert text.isascii() and len(text.replace(" ", "")) > 40
    assert all(chr(0x2800 + dots).translate(SIMPLE).isascii() for dots in range(256))

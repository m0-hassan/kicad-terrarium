"""The lines of a drawing as a picture. The pixels are read back from the file itself."""

import math
import struct
import zlib

import pytest

from kicad_terrarium.core.picture import CellSize, Inks, paint
from kicad_terrarium.core.strokes import Canvas, Fill, Stroke

GREY, GOLD, GREEN = (190, 190, 190), (215, 175, 95), (95, 175, 95)
INKS = Inks((GREY, GOLD), GREEN, 24)
CELL = CellSize(18, 38)
CLEAR, INSIDE = (0, 0, 0, 0), (*GREEN, 24)
LINE, PIN = (*GREY, 255), (*GOLD, 255)


def chunks(png):
    """The parts of a PNG file, each with its right checksum."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    found, at = {}, 8
    while at < len(png):
        (size,), kind = struct.unpack(">I", png[at : at + 4]), png[at + 4 : at + 8]
        data = png[at + 8 : at + 8 + size]
        assert struct.unpack(">I", png[at + 8 + size : at + 12 + size]) == (
            zlib.crc32(kind + data),
        )
        found[kind], at = data, at + 12 + size
    assert list(found) == [b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"]
    return found


def pixels(picture):
    """Red, green, blue and opacity of every pixel, row by row."""
    parts = chunks(picture.png)
    width, height, *kind = struct.unpack(">IIBBBBB", parts[b"IHDR"])
    assert kind == [8, 3, 0, 0, 0]
    data, plate, rows = zlib.decompress(parts[b"IDAT"]), parts[b"PLTE"], []
    assert len(data) == height * (width + 1)
    for start in range(0, len(data), width + 1):
        way, row = data[start], data[start + 1 : start + 1 + width]
        assert way == 0 or way == 2 and not any(row)
        rows.append(row if way == 0 else rows[-1])
    return [
        [(*plate[3 * value : 3 * value + 3], parts[b"tRNS"][value]) for value in row]
        for row in rows
    ]


def painted(*strokes, columns=8, rows=4, cell=CELL, reach=None):
    canvas = Canvas(columns, rows)
    canvas.strokes += strokes
    canvas.reach = rows if reach is None else reach
    return paint(canvas, cell, INKS)


def runs(line):
    """What comes after what in a row or a column, and for how many pixels."""
    found = []
    for pixel in line:
        if found and found[-1][0] == pixel:
            found[-1][1] += 1
        else:
            found.append([pixel, 1])
    return [tuple(item) for item in found]


def box(left, top, right, bottom):
    return (left, top), (right, top), (right, bottom), (left, bottom), (left, top)


def circle(x, y, across, down, steps=144):
    angles = (math.tau * step / steps for step in range(steps + 1))
    return tuple((x + across * math.cos(angle), y + down * math.sin(angle)) for angle in angles)


@pytest.mark.parametrize("cell", [(18, 38), (7, 15), (8, 17), (9, 19), (13, 27), (27, 57)])
@pytest.mark.parametrize("shift", [0, 0.21, 0.5, 0.77])
def test_level_and_upright_lines_have_clean_edges_and_are_equally_thick(cell, shift):
    corners = box(1 + shift, 1 + shift, 6 + shift, 2 + shift)
    picture = painted(Stroke(corners, 0), cell=CellSize(*cell))
    rows = pixels(picture)
    assert (len(rows[0]), len(rows)) == (picture.columns * cell[0], picture.rows * cell[1])
    assert {pixel for row in rows for pixel in row} == {CLEAR, LINE}
    thick = max(1, round(cell[0] / 9))
    across = [length for ink, length in runs(rows[len(rows) // 2]) if ink == LINE]
    middle = [row[len(row) // 2] for row in rows]
    down = [length for ink, length in runs(middle) if ink == LINE]
    assert across == down == [thick, thick]


def test_a_picture_covers_only_the_cells_that_its_lines_touch():
    picture = painted(Stroke(((2.5, 1.5), (4.5, 1.5)), 0))
    assert (picture.column, picture.row, picture.columns, picture.rows) == (2, 1, 3, 1)
    beside = painted(Stroke(((0, 0), (0, 2)), 1))
    assert (beside.column, beside.row, beside.columns, beside.rows) == (-1, -1, 2, 4)


def test_a_body_has_a_tint_and_a_solid_one_its_own_color():
    body = Stroke(box(1, 0.5, 7, 3.5), 0, fill=Fill.TINT)
    dot = Stroke(circle(4, 2, 1, 0.5), 0, smooth=True, fill=Fill.SOLID)
    middle = pixels(painted(body, dot))[2 * CELL.height]
    assert [middle[x * CELL.width // 2] for x in (1, 2, 4, 8, 12)] == [
        CLEAR,
        LINE,
        INSIDE,
        LINE,
        INSIDE,
    ]


def test_a_round_line_is_soft_and_equally_thick_all_around():
    around = Stroke(circle(4, 2, 3, 3 * 18 / 38), 0, smooth=True)
    picture = painted(around)
    rows, seen = pixels(picture), set()
    for y, row in enumerate(rows):
        for x, (*color, cover) in enumerate(row):
            away = math.hypot(x + 0.5 + (picture.column - 4) * 18, y + 0.5 + (picture.row - 2) * 38)
            off = abs(away - 3 * 18)
            seen.add(cover)
            assert (off < 0.4) <= (cover > 230) and (off > 1.6) <= (cover == 0), (x, y, off, cover)
            assert cover == 0 or tuple(color) == GREY
    assert len(seen) > 20


def test_the_line_of_a_body_lies_over_the_end_of_a_pin():
    body, pin = Stroke(box(2, 0.5, 6, 3.5), 0), Stroke(((0, 2), (4, 2)), 1)
    rows = pixels(painted(pin, body))
    order = [ink for ink, _length in runs(rows[2 * CELL.height])]
    assert order == [CLEAR, PIN, LINE, PIN, CLEAR, LINE, CLEAR]


def test_a_drawing_that_is_cut_off_ends_before_its_last_row():
    body = Stroke(box(1, 0.5, 7, 9.5), 0, fill=Fill.TINT)
    picture = painted(body, rows=6, reach=5)
    rows = pixels(picture)
    assert picture.row + picture.rows == 5
    assert [ink for ink, _length in runs(rows[-1])] == [CLEAR, LINE, INSIDE, LINE, CLEAR]


def test_a_line_that_crosses_itself_and_a_single_point_are_no_trouble():
    bow = Stroke(((1, 1), (6, 3), (6, 1), (1, 3), (1, 1)), 0, fill=Fill.TINT)
    dot = Stroke(((3, 2), (3, 2)), 0, smooth=True)
    rows = pixels(painted(bow, dot, Stroke(((2, 1),) * 4, 1, fill=Fill.SOLID)))
    assert INSIDE in rows[2 * CELL.height] and LINE in rows[2 * CELL.height]

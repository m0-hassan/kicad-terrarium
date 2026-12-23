import pytest

from kicad_terrarium.core.strokes import Canvas, Cell


def text(canvas):
    rows = (
        "".join(
            canvas.cells[column, row].char if (column, row) in canvas.cells else " "
            for column in range(canvas.columns)
        )
        for row in range(canvas.rows)
    )
    return "\n".join(row.rstrip() for row in rows).rstrip()


def straight(start, end, steps=60, tone=0.5):
    (ax, ay), (bx, by) = start, end
    return [
        (ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps, tone) for i in range(steps + 1)
    ]


@pytest.mark.parametrize(
    ("start", "end", "drawn"),
    [
        ((0, 1), (7, 1), "----"),
        ((0, 3), (7, 3), "____"),
        ((0, 0), (7, 0), "''''"),
        ((0, 0), (0, 11), "|\n|\n|"),
        ((5.9, 0), (0.1, 11.9), "  /\n /\n/"),
        ((0, 0), (5.9, 11.9), "\\\n \\\n  \\"),
    ],
)
def test_a_line_looks_like_the_way_it_runs(start, end, drawn):
    canvas = Canvas(4, 3)
    canvas.line(straight(start, end))
    assert text(canvas) == drawn


def test_a_cell_belongs_to_the_line_with_the_higher_rank():
    canvas = Canvas(5, 1)
    canvas.line(straight((4, 0), (4, 3)), rank=2)
    canvas.line(straight((0, 1), (9, 1)), rank=1)
    assert text(canvas) == "--|--"
    canvas.text(1, 0, "abc", 1.0, 3)
    assert text(canvas) == "-abc-"
    assert canvas.cells[1, 0] == Cell("a", 1.0, 3)


def test_nothing_is_drawn_outside_the_canvas():
    canvas = Canvas(3, 2)
    canvas.line(straight((-20, -20), (20, 20), steps=200))
    canvas.text(-1, 0, "wide words", 0, 5)
    canvas.text(0, 7, "below", 0, 5)
    assert all(0 <= column < 3 and 0 <= row < 2 for column, row in canvas.cells)
    assert text(canvas).startswith("ide")


def test_a_single_dot_beside_a_line_is_left_out():
    canvas = Canvas(3, 1)
    canvas.line([(0, 1, 0.0), (1, 1, 0.0), (2, 0, 0.0), (4, 1, 0.0), (5, 1, 0.0)])
    assert text(canvas) == "- -"

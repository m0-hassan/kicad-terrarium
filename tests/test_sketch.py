import math

import pytest

from kicad_terrarium.core.extract import symbol_definitions
from kicad_terrarium.core.sketch import draw_sketch, read_sketch
from kicad_terrarium.core.sketch_pieces import LINE, NAME, NUMBER, PIN, words_of
from kicad_terrarium.core.strokes import Fill, limits


def pin(x, y, angle, name, number, shape="line", extra=""):
    return (
        f"(pin passive {shape} (at {x} {y} {angle}) (length 5.08) {extra}"
        f'(name "{name}" (effects (font (size 1.27 1.27))))'
        f'(number "{number}" (effects (font (size 1.27 1.27)))))'
    )


BOX = "(rectangle (start -7.62 5.08) (end 7.62 -5.08) (stroke (width 0.25)) (fill (type none)))"
PINS = (
    pin(-12.7, 2.54, 0, "SDA", 1)
    + pin(-12.7, 0, 0, "SCL", 2)
    + pin(12.7, 2.54, 180, "OUT", 10)
    + pin(12.7, -2.54, 180, "~{ALERT}", 4, "inverted")
    + pin(0, 10.16, 270, "VDD", 5)
    + pin(0, -10.16, 90, "GND", 3)
)


def symbol(name, body="", *, fields="", units=None, options=""):
    parts = units if units is not None else {"0_1": BOX, "1_1": PINS}
    inside = "".join(f'(symbol "{name}_{key}" {value})' for key, value in parts.items())
    return f'(symbol "{name}" {options} {fields} {body} {inside})'


def sketch(*blocks, name="Chip"):
    text = f"(kicad_symbol_lib (version 20251024)\n{' '.join(blocks)}\n)"
    return read_sketch(name, symbol_definitions(text))


def drawn(found, columns=40, rows=20):
    canvas = draw_sketch(found, columns, rows)
    if canvas is None:
        return None
    lines = (
        "".join(
            canvas.cells[column, row].char if (column, row) in canvas.cells else " "
            for column in range(canvas.columns)
        ).rstrip()
        for row in range(canvas.rows)
    )
    return "\n".join(lines).strip("\n")


def test_a_box_without_a_width_is_no_chip():
    line = "(rectangle (start 0 2.54) (end 0 -2.54) (stroke (width 0.25)) (fill (type none)))"
    around = pin(-5.08, 0, 0, "A", 1) + pin(0, 7.62, 270, "B", 2)
    assert "1 ────┤ A" in drawn(sketch(symbol("Chip", units={"0_1": line, "1_1": around})))


def test_a_chip_is_drawn_with_the_names_and_numbers_of_its_pins():
    expected = """\
              │5
              │
      ┌───────┴───────┐
      │      VDD      │
      │               │
1 ────┤ SDA       OUT ├──── 10
      │               │
2 ────┤ SCL           │
      │               │
      │        /ALERT │○─── 4
      │               │
      │      GND      │
      └───────┬───────┘
              │
              │3"""
    assert drawn(sketch(symbol("Chip"))) == expected


def body(text):
    """How wide and how high the box of a chip is."""
    lines = text.splitlines()
    edges = [number for number, line in enumerate(lines) if line.strip()[0] in "┌└"]
    return len(lines[edges[0]].strip()), edges[-1] - edges[0] + 1


@pytest.mark.parametrize("size", [2.54, 7.62, 25.4])
def test_chips_have_the_same_measures_however_large_their_symbol_is(size):
    box = f"(rectangle (start {-size} 5.08) (end {size} -5.08))"
    pins = pin(-size - 5.08, 2.54, 0, "IN", 1) + pin(size + 5.08, 2.54, 180, "OUT", 2)
    text = drawn(sketch(symbol("Chip", units={"0_1": box, "1_1": pins})))
    assert body(text) == (17, 5)
    assert "1 ────┤ IN        OUT ├──── 2" in text


def test_a_chip_without_names_is_smaller():
    pins = pin(-12.7, 2.54, 0, "", 1) + pin(12.7, 2.54, 180, "", 2)
    assert body(drawn(sketch(symbol("Chip", units={"0_1": BOX, "1_1": pins})))) == (9, 5)


def test_every_part_of_the_drawing_has_its_own_tone():
    canvas = draw_sketch(sketch(symbol("Chip")), 40, 20)
    found = {}
    for cell in canvas.cells.values():
        found.setdefault(int(cell.tone), set()).add(cell.char)
    assert found[NUMBER] >= set("12345")
    assert found[NAME] >= set("SDA")
    assert found[LINE] == set("┌─┐│└┘├┤┬┴")
    assert found[PIN] == set("─│○")


def test_a_derived_symbol_is_drawn_like_its_parent_and_keeps_its_own_words():
    parent = symbol(
        "Parent",
        fields='(property "Footprint" "Lib:SO-8") (property "Description" "An old part")',
    )
    blank = '(property "Footprint" "") (property "Description" "A new part")'
    child = f'(symbol "Chip" (extends "Parent") {blank})'
    found = sketch(parent, child)
    assert (found.description, found.footprint, found.pin_count) == ("A new part", "Lib:SO-8", 6)
    assert drawn(found) == drawn(sketch(parent, name="Parent"))


def test_a_part_with_several_units_shows_the_first_and_counts_them():
    units = {
        "0_1": BOX,
        "1_1": pin(-12.7, 0, 0, "A", 1),
        "2_1": pin(-12.7, 0, 0, "B", 2),
        "1_2": pin(-12.7, 0, 0, "C", 3),
    }
    found = sketch(symbol("Chip", units=units))
    assert (found.units, found.pin_count) == (2, 2)
    text = drawn(found)
    assert "A" in text and "B" not in text and "C" not in text


@pytest.mark.parametrize("hide", ["(hide yes)", "(hide)", "hide"])
def test_hidden_pins_names_and_numbers_stay_hidden(hide):
    pins = pin(-12.7, 2.54, 0, "SDA", 1) + pin(-12.7, 0, 0, "NC", 7, extra=hide)
    found = sketch(symbol("Chip", units={"0_1": BOX, "1_1": pins}))
    assert "SDA" in drawn(found) and "NC" not in drawn(found)
    assert found.pin_count == 2
    options = f"(pin_numbers {hide}) (pin_names (offset 1) {hide})"
    text = drawn(sketch(symbol("Chip", units={"0_1": BOX, "1_1": pins}, options=options)))
    assert "SDA" not in text and "1" not in text


def test_marks_inside_a_part_with_many_pins_are_left_out():
    icon = "(polyline (pts (xy -5 -1) (xy 0 2) (xy 5 -1))) (circle (center 0 0) (radius 2))"
    plain = drawn(sketch(symbol("Chip")))
    assert drawn(sketch(symbol("Chip", units={"0_1": BOX + icon, "1_1": PINS}))) == plain


def test_pins_between_two_parts_side_by_side_are_drawn_where_they_are():
    halves = "".join(
        f"(polyline (pts (xy {x - 2.54} -1) (xy {x} 1) (xy {x + 2.54} -1)))"
        for x in (-10.16, 10.16)
    )
    around = pin(-17.78, 0, 0, "A", 1) + pin(-2.54, 0, 180, "B", 2)
    around += pin(2.54, 0, 0, "C", 3) + pin(17.78, 0, 180, "D", 4)
    picture = drawn(sketch(symbol("Pair", units={"0_1": halves, "1_1": around}), name="Pair"))
    [row] = [line for line in picture.splitlines() if "1" in line]
    assert "".join(char for char in row if char.isdigit()) == "1234"
    assert row.startswith("1 ") and row.endswith(" 4")


def test_most_pins_of_a_shape_meet_the_middle_of_a_row():
    body = "(polyline (pts (xy -2.54 7.62) (xy 2.54 0) (xy -2.54 -7.62)))"
    heights = {1: 6.35, 2: 2.54, 3: 0, 4: -2.54}
    pins = "".join(pin(-7.62, y, 0, "", number) for number, y in heights.items())
    gate = sketch(symbol("Gate", units={"0_1": body, "1_1": pins}), name="Gate")
    canvas = draw_sketch(gate, 40, 20)
    rows = [stroke.points[0][1] % 1 for stroke in canvas.strokes if stroke.tone == PIN]
    assert rows == pytest.approx([0, 0.5, 0.5, 0.5])


def test_numbers_of_close_pins_step_aside_like_stairs():
    pins = "".join(pin(x, 10.16, 270, "", number) for x, number in ((0, 13), (2.54, 14)))
    found = sketch(symbol("Chip", units={"0_1": BOX, "1_1": pins}))
    assert [line.strip() for line in drawn(found).splitlines()[:3]] == ["│13", "│ │14", "│ │"]


def test_supply_pins_that_dont_fit_are_counted():
    pins = "".join(pin(2.54 * n - 25.4, 10.16, 270, f"VDD_{n}", 100 + n) for n in range(20))
    text = drawn(sketch(symbol("Chip", units={"0_1": BOX, "1_1": pins + pin(-12.7, 0, 0, "A", 1)})))
    assert "20 above" in text and "1 ────┤ A" in text


def triangle(*corners):
    points = " ".join(f"(xy {x} {y})" for x, y in (*corners, corners[0]))
    return f"(polyline (pts {points}))(polyline (pts (xy -5 5) (xy 5 5)))"


@pytest.mark.parametrize(
    ("corners", "sign"),
    [
        (((0, 0.5), (-0.4, -0.2), (0.4, -0.2)), "▲"),
        (((0, -0.5), (-0.4, 0.2), (0.4, 0.2)), "▼"),
        (((1, 0), (0, 0.4), (0, -0.4)), "▶"),
        (((-1, 0), (0, 0.4), (0, -0.4)), "◀"),
    ],
)
def test_a_small_triangle_is_one_arrowhead_that_points_the_same_way(corners, sign):
    text = drawn(sketch(symbol("Chip", units={"0_1": triangle(*corners)})))
    assert text.splitlines()[-1].strip() == sign


@pytest.mark.parametrize("quarters", [True, False])
def test_a_coil_is_a_column_of_bows(quarters):
    halves = []
    for y in (5.08, 2.54, 0, -2.54):
        if quarters:
            halves.append(f"(arc (start 0 {y}) (mid 0.9 {y - 0.37}) (end 1.27 {y - 1.27}))")
            halves.append(f"(arc (start 0 {y - 2.54}) (mid 0.9 {y - 2.17}) (end 1.27 {y - 1.27}))")
        else:
            halves.append(f"(arc (start 0 {y}) (mid 1.27 {y - 1.27}) (end 0 {y - 2.54}))")
    text = drawn(sketch(symbol("Chip", units={"0_1": "".join(halves)})))
    assert text.splitlines() == ["⠠⢄", *["  ⡇", "⠰⢎"] * 3, "  ⡇", "⠐⠊"]


@pytest.mark.parametrize(
    ("way", "bows"), [(1, [" ⡠⠤⢄ ⡠⠤⢄", "⠘   ⠛   ⠃"]), (-1, ["⢠   ⣤   ⡄", " ⠑⠒⠊ ⠑⠒⠊"])]
)
def test_a_lying_coil_is_a_row_of_bows(way, bows):
    halves = "".join(
        f"(arc (start {x} 0) (mid {x + 1.27} {1.27 * way}) (end {x + 2.54} 0))" for x in (0, 2.54)
    )
    lines = halves + "(polyline (pts (xy -5 5) (xy 5 5)))"
    text = drawn(sketch(symbol("Chip", units={"0_1": lines})))
    assert [line[8:] for line in text.splitlines()[-2:]] == bows


def test_two_short_lines_that_cross_are_a_plus_sign():
    lines = "(polyline (pts (xy -1 0) (xy 1 0)))(polyline (pts (xy 0 -1) (xy 0 1)))"
    text = drawn(
        sketch(symbol("Chip", units={"0_1": f"{lines}(polyline (pts (xy -5 5) (xy 5 5)))"}))
    )
    assert text.count("+") == 1 and "│" not in text


def test_an_amplifier_is_dotted_all_around_and_its_pins_meet_it():
    body = "(polyline (pts (xy 5.08 0) (xy -5.08 5.08) (xy -5.08 -5.08) (xy 5.08 0)))"
    pins = pin(-10.16, 2.54, 0, "+", 3) + pin(-10.16, -2.54, 0, "-", 2) + pin(10.16, 0, 180, "~", 1)
    expected = """\
      ⡤⢄⡀
      ⡇ ⠈⠑⠢⢄⡀
3 ────⡇ +   ⠈⠑⠢⢄⡀
      ⡇         ⠈⠑⠢⢄⡀
      ⡇             ⢈⡱⠤──── 1
      ⡇         ⢀⡠⠔⠊⠁
2 ────⡇ -   ⢀⡠⠔⠊⠁
      ⡇ ⢀⡠⠔⠊⠁
      ⠓⠊⠁"""
    assert drawn(sketch(symbol("Chip", units={"0_1": body, "1_1": pins}))) == expected


def test_round_shapes_are_drawn_along_their_curve():
    body = (
        "(arc (start -5.08 0) (mid 0 5.08) (end 5.08 0))"
        "(arc (start 5.08 0) (mid 0 -5.08) (end -5.08 0))"
    )
    pins = pin(-10.16, 0, 0, "", 1)
    halves = draw_sketch(sketch(symbol("Chip", units={"0_1": body, "1_1": pins})), 60, 30)
    circle = "(circle (center 0 0) (radius 5.08))"
    whole = draw_sketch(sketch(symbol("Chip", units={"0_1": circle, "1_1": pins})), 60, 30)
    shared = halves.cells.keys() & whole.cells.keys()
    assert len(shared) > 0.85 * max(len(halves.cells), len(whole.cells))


def test_an_arc_without_a_bend_is_a_line():
    body = "(arc (start -5.08 0) (mid 0 0) (end 5.08 0))"
    text = drawn(sketch(symbol("Chip", units={"0_1": body, "1_1": pin(0, -5.08, 90, "", 1)})))
    assert "─────" in text


def test_a_part_that_is_too_tall_ends_with_dots():
    text = drawn(sketch(symbol("Chip")), rows=6)
    assert len(text.splitlines()) == 6
    assert text.splitlines()[-1].strip() == "... 2 more"


def test_a_part_that_is_too_wide_or_empty_has_no_drawing():
    assert draw_sketch(sketch(symbol("Chip")), 12, 20) is None
    assert draw_sketch(sketch(symbol("Chip", units={})), 40, 20) is None


def test_symbols_that_derive_from_each_other_dont_hang():
    ring = '(symbol "Chip" (extends "Other")) (symbol "Other" (extends "Chip"))'
    assert draw_sketch(sketch(ring), 40, 20) is None


def under(stroke):
    """The cells whose middle a level or upright line covers."""
    (ax, ay), (bx, by) = stroke.points
    left, right, top, bottom = min(ax, bx), max(ax, bx), min(ay, by), max(ay, by)
    return {
        (column, row)
        for column in range(math.floor(left), math.ceil(right + 0.01))
        for row in range(math.floor(top), math.ceil(bottom + 0.01))
        if (left < column + 0.5 < right or left == right)
        and (top < row + 0.5 < bottom or top == bottom)
    }


def places(canvas, tone):
    return {place for place, cell in canvas.cells.items() if cell.tone == tone}


def test_the_lines_of_a_chip_lie_where_its_characters_are():
    canvas = draw_sketch(sketch(symbol("Chip")), 40, 20)
    pins = [stroke for stroke in canvas.strokes if stroke.tone == PIN and not stroke.smooth]
    [ring] = [stroke for stroke in canvas.strokes if stroke.smooth]
    [body] = [stroke for stroke in canvas.strokes if stroke.tone == LINE]
    [inverted] = [place for place, cell in canvas.cells.items() if cell.char == "○"]
    covered = set().union(*map(under, pins))
    assert len(pins) == 6 and covered | {inverted} == places(canvas, PIN)
    assert inverted not in covered and ring.tone == PIN
    assert {(math.floor(x), math.floor(y)) for x, y in ring.points[1:]} >= {inverted}
    assert max(x for x, _y in ring.points) - min(x for x, _y in ring.points) == pytest.approx(1)
    columns, rows = zip(*places(canvas, LINE), strict=True)
    assert body.points[0] == (min(columns) + 0.5, min(rows) + 0.5)
    assert body.points[2] == (max(columns) + 0.5, max(rows) + 0.5)
    assert body.points[0] == body.points[-1] and body.fill is Fill.TINT
    assert all(x in (body.points[0][0], body.points[2][0]) for x, _y in body.points)


def test_only_the_numbers_and_names_are_words():
    canvas = draw_sketch(sketch(symbol("Chip")), 40, 20)
    words = words_of(canvas)
    assert words.cells.keys() == places(canvas, NUMBER) | places(canvas, NAME)
    assert (words.columns, words.rows, words.strokes) == (canvas.columns, canvas.rows, [])


def test_the_lines_of_a_part_that_is_cut_off_end_above_its_last_row():
    whole, cut = (draw_sketch(sketch(symbol("Chip")), 40, rows) for rows in (20, 6))
    assert whole.reach == whole.rows
    assert cut.reach == cut.rows - 1 == max(row for _column, row in places(cut, PIN)) + 1
    assert len(whole.strokes) == 8 and len(cut.strokes) == 5
    assert all(min(y for _x, y in stroke.points) < cut.reach for stroke in cut.strokes)


@pytest.mark.parametrize("size", [1.27, 2.54, 7.62])
def test_a_pin_starts_at_the_line_of_the_body(size):
    circle = f"(circle (center 0 0) (radius {size}))"
    pins = pin(-size - 5.08, 0, 0, "", 1) + pin(0, size + 5.08, 270, "", 2, "inverted")
    canvas = draw_sketch(sketch(symbol("Chip", units={"0_1": circle, "1_1": pins})), 60, 30)
    [around] = [stroke for stroke in canvas.strokes if stroke.tone == LINE]
    left, ring, above = [stroke for stroke in canvas.strokes if stroke.tone == PIN]
    xs, ys = zip(*around.points, strict=True)
    assert left.points[0] == pytest.approx((min(xs), (min(ys) + max(ys)) / 2))
    assert left.points[1][0] < left.points[0][0] and left.points[1][1] == left.points[0][1]
    assert max(y for _x, y in ring.points) == pytest.approx(min(ys))
    assert above.points[0] == pytest.approx(((min(xs) + max(xs)) / 2, min(ys) - 0.5))


@pytest.mark.parametrize("tall", [1.25, 1.0, 0.8])
def test_a_circle_is_round_whatever_shape_the_characters_have(tall):
    circle = "(circle (center 0 0) (radius 5.08))(polyline (pts (xy -5.08 0) (xy 5.08 0)))"
    pins = pin(0, 10.16, 270, "", 1)
    part = sketch(symbol("Chip", units={"0_1": circle, "1_1": pins}))
    canvas = draw_sketch(part, 60, 30, tall)
    around, plate = [stroke for stroke in canvas.strokes if stroke.tone == LINE]
    left, right, top, bottom = limits(around.points)
    assert right - left == pytest.approx(2 * tall * (bottom - top))
    assert left <= plate.points[0][0] + 1e-6 and plate.points[1][0] <= right + 1e-6
    drawn = [place for place, cell in canvas.cells.items() if cell.tone == LINE]
    assert left >= 0 and right <= canvas.columns
    assert min(column for column, _row in drawn) == math.floor(left + 0.3)
    assert max(column for column, _row in drawn) == math.ceil(right - 0.3) - 1


def lines_of(body):
    return sketch(symbol("Chip", units={"0_1": body})).lines


@pytest.mark.parametrize(
    ("fill", "around", "along"),
    [
        ("", Fill.TINT, Fill.NOTHING),
        ("(fill (type none))", Fill.TINT, Fill.NOTHING),
        ("(fill (type background))", Fill.TINT, Fill.TINT),
        ("(fill (type outline))", Fill.SOLID, Fill.SOLID),
        ("(fill (type color) (color 0 0 0 0))", Fill.TINT, Fill.NOTHING),
    ],
)
def test_areas_are_filled_as_in_kicad_and_closed_ones_at_least_have_a_tint(fill, around, along):
    closed = (
        f"(rectangle (start 0 0) (end 5 5) {fill})",
        f"(circle (center 0 0) (radius 2) {fill})",
        f"(polyline (pts (xy 0 0) (xy 5 0) (xy 5 5) (xy 0 0)) {fill})",
    )
    open_ones = (
        f"(polyline (pts (xy 0 0) (xy 5 0) (xy 5 5)) {fill})",
        f"(arc (start -5 0) (mid 0 5) (end 5 0) {fill})",
        f"(bezier (pts (xy 0 0) (xy 0 5) (xy 5 5) (xy 5 0)) {fill})",
    )
    assert [line.fill for line in lines_of("".join(closed))] == [around] * 3
    assert [line.fill for line in lines_of("".join(open_ones))] == [along] * 3


def test_round_lines_have_no_corners():
    circle, arc = lines_of("(circle (center 1 2) (radius 5))(arc (start -5 0) (mid 0 5) (end 5 0))")
    [curve] = lines_of("(bezier (pts (xy 0 0) (xy 0 8) (xy 8 8) (xy 8 0)))")
    for line in (circle, arc, curve):
        assert line.smooth
        ways = [
            math.atan2(d - b, c - a)
            for (a, b), (c, d) in zip(line.points, line.points[1:], strict=False)
        ]
        turns = [abs(math.remainder(b - a, math.tau)) for a, b in zip(ways, ways[1:], strict=False)]
        assert max(turns) < math.radians(3)
    assert arc.points[0] == pytest.approx((-5, 0)) and arc.points[-1] == pytest.approx((5, 0))
    assert curve.points[len(curve.points) // 2] == pytest.approx((4, 6))


def bezier(*points):
    return f"(bezier (pts {' '.join(f'(xy {x} {y})' for x, y in points)}))"


def test_a_curve_without_a_width_is_drawn_as_a_line():
    flat = bezier((0, 0), (0, 2), (0, 4), (0, 0))
    assert drawn(sketch(symbol("Chip", units={"0_1": flat, "1_1": PINS}))) is not None


def test_a_dotted_edge_between_two_rows_or_columns_is_not_cut_off():
    """The outer cell gets the dots of such an edge, so the canvas has to begin there."""
    line = "(polyline (pts (xy 0 8.89) (xy -7.62 8.89) (xy -7.62 -8.89) (xy 0 -8.89)))"
    bend = "(arc (start 0 8.89) (mid 8.89 0) (end 0 -8.89))"
    pins = "".join(pin(-12.7, y, 0, "", n) for n, y in enumerate((7.62, 2.54, -2.54, -7.62), 1))
    rows = drawn(sketch(symbol("Gate", units={"0_1": line + bend, "1_1": pins}), name="Gate"))
    first, second, *_others, last = rows.splitlines()
    assert first.strip()[1:5] == "⣀⣀⣀⣀" and last.strip()[1:5] == "⠉⠉⠉⠉"
    assert second.startswith("1 ────")


@pytest.mark.parametrize(("x", "y", "angle"), [(0, 1e6, 270), (0, -1e6, 90), (1e6, 0, 180)])
def test_a_pin_far_away_is_cut_off_where_the_drawing_ends(x, y, angle):
    ring = "(circle (center 0 0) (radius 2.54))"
    found = sketch(symbol("Chip", units={"0_1": ring, "1_1": pin(x, y, angle, "A", 1)}))
    canvas = draw_sketch(found, 60, 20)
    assert canvas is not None
    left, right, top, bottom = limits(p for stroke in canvas.strokes for p in stroke.points)
    assert min(left, top) >= -3 and right <= canvas.columns + 3 and bottom <= canvas.rows + 3


def test_a_shape_as_high_as_a_house_has_no_drawing():
    line = "(polyline (pts (xy 0 0) (xy 0 1000000) (xy 1 0)))"
    assert drawn(sketch(symbol("Chip", units={"0_1": line, "1_1": PINS}))) is None

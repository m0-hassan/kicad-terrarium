import pytest

from kicad_terrarium.core.extract import symbol_definitions
from kicad_terrarium.core.sketch import NAME, NUMBER, PIN, draw_sketch, read_sketch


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


def test_a_chip_is_drawn_with_the_names_and_numbers_of_its_pins():
    expected = """\
             |5
             |
       .-----------.
 1 ----| SDA   OUT |---- 10
 2 ----| SCL       |
       |    /ALERT |o--- 4
       '-----------'
             |
             |3"""
    assert drawn(sketch(symbol("Chip")), rows=9) == expected


def test_every_part_of_the_drawing_has_its_own_tone():
    canvas = draw_sketch(sketch(symbol("Chip")), 40, 20)
    found = {}
    for cell in canvas.cells.values():
        found.setdefault(int(cell.tone), set()).add(cell.char)
    assert found[NUMBER] >= set("12345")
    assert found[NAME] >= set("SDA")
    assert found[PIN] == {"-", "|", "o"}


def test_a_derived_symbol_is_drawn_like_its_parent_and_keeps_its_own_words():
    parent = symbol(
        "Parent",
        fields='(property "Footprint" "Lib:SO-8") (property "Description" "An old part")',
    )
    child = '(symbol "Chip" (extends "Parent") (property "Description" "A new part"))'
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


@pytest.mark.parametrize("hide", ["(hide yes)", "hide"])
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


def test_a_number_is_left_out_where_it_would_cover_the_next_pin():
    pins = "".join(pin(x, 10.16, 270, "", number) for x, number in ((0, 13), (2.54, 14)))
    found = sketch(symbol("Chip", units={"0_1": BOX, "1_1": pins}))
    assert drawn(found, rows=7).splitlines()[0].strip() == "| |14"


def test_an_amplifier_has_a_tip_where_its_output_starts():
    body = "(polyline (pts (xy 5.08 0) (xy -5.08 5.08) (xy -5.08 -5.08) (xy 5.08 0)))"
    pins = pin(-10.16, 2.54, 0, "+", 3) + pin(-10.16, -2.54, 0, "-", 2) + pin(10.16, 0, 180, "~", 1)
    text = drawn(sketch(symbol("Chip", units={"0_1": body, "1_1": pins})))
    tip = next(line for line in text.splitlines() if ">" in line)
    assert tip.rstrip().endswith("- 1")
    assert "+" in text and "~" not in text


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
    assert len(shared) > 0.9 * max(len(halves.cells), len(whole.cells))


def test_an_arc_without_a_bend_is_a_line():
    body = "(arc (start -5.08 0) (mid 0 0) (end 5.08 0))"
    text = drawn(sketch(symbol("Chip", units={"0_1": body, "1_1": pin(0, -5.08, 90, "", 1)})))
    assert "-----" in text


def test_a_part_that_is_too_tall_ends_with_dots():
    text = drawn(sketch(symbol("Chip")), rows=6)
    assert len(text.splitlines()) == 6
    assert text.splitlines()[-1].strip() == "..."


def test_a_part_that_is_too_wide_or_empty_has_no_drawing():
    assert draw_sketch(sketch(symbol("Chip")), 12, 20) is None
    assert draw_sketch(sketch(symbol("Chip", units={})), 40, 20) is None


def test_symbols_that_derive_from_each_other_dont_hang():
    ring = '(symbol "Chip" (extends "Other")) (symbol "Other" (extends "Chip"))'
    assert draw_sketch(sketch(ring), 40, 20) is None

"""Which pin of a diode is its cathode, and on which side its footprint has the mark."""

import pytest

from kicad_terrarium.core.diodes import cathode_of, is_marked_alike


def _line(*corners, fill=""):
    points = " ".join(f"(xy {x} {y})" for x, y in corners)
    return f"(polyline (pts {points}) {fill})"


BAR = _line((-1.27, 1.27), (-1.27, -1.27))
TO_THE_LEFT = _line((1.27, 1.27), (1.27, -1.27), (-1.27, 0), (1.27, 1.27))
TO_THE_RIGHT = _line((-1.27, 1.27), (-1.27, -1.27), (1.27, 0), (-1.27, 1.27))
THREE_LINES = " ".join(
    _line(one, two)
    for one, two in (
        ((1.27, 1.27), (1.27, -1.27)),
        ((1.27, -1.27), (-1.27, 0)),
        ((-1.27, 0), (1.27, 1.27)),
    )
)
OPEN = [(1.27, 1.27), (1.27, -1.27), (-1.27, 0)]
FILLED = "(fill (type outline))"
FIVE_MM = "(at -3.81 0 0)", "(at 3.81 0 180)"


def _symbol(drawing, first="K", second="A", places=FIVE_MM, extra="", numbers=("1", "2")):
    pins = " ".join(
        f'(pin passive line {place} (length 2.54) (name "{name}") (number "{number}"))'
        for place, name, number in zip(places, (first, second), numbers, strict=True)
    )
    return f'(symbol "Lib:D" {extra} (symbol "D_0_1" {drawing}) (symbol "D_1_1" {pins}))'


HIDDEN = "(pin_names (offset 1.016) (hide yes))"
OLD_HIDDEN = "(pin_names (offset 1.016) hide)"


@pytest.mark.parametrize(
    ("symbol", "cathode"),
    [
        (_symbol(BAR + TO_THE_LEFT), "1"),
        (_symbol(BAR + TO_THE_LEFT, "~", "~"), "1"),
        (_symbol(BAR + TO_THE_LEFT, "", ""), "1"),
        (_symbol(TO_THE_RIGHT, "", ""), "2"),
        (_symbol(THREE_LINES, "", ""), "1"),
        (_symbol(_line(*OPEN, fill=FILLED), "", ""), "1"),
        (_symbol(_line(*OPEN), "K", "A"), "1"),
        (_symbol(_line(*OPEN), "", ""), None),
        (_symbol(BAR, "A", "K"), "2"),
        (_symbol(BAR, "", "Cathode"), "2"),
        (_symbol(BAR, "Anode", ""), "2"),
        (_symbol(BAR, "", ""), None),
        (_symbol(BAR, "A1", "A2"), None),
        (_symbol(BAR, "K", "K"), None),
        (_symbol(TO_THE_LEFT, numbers=("[1,3]", "2")), None),
        (_symbol(TO_THE_LEFT, "", "", places=("(at -3 5 0)", "(at 3 5 180)")), None),
        (_symbol(TO_THE_LEFT, "", "", places=("(at 0 5 270)", "(at 0 -5 90)")), None),
        (_symbol(TO_THE_LEFT, "", "", places=("(at 0 0 0)", "(at 0 0 0)")), None),
        (_symbol(TO_THE_LEFT, "K", "A", places=("(at x y)", "(at 1 0 0)")), "1"),
        (_symbol("", "K", "A"), "1"),
    ],
)
def test_the_triangle_points_at_the_cathode(symbol, cathode):
    assert cathode_of(symbol) == cathode


def test_a_diode_can_be_drawn_upright():
    points = [(1.27, 1.27), (-1.27, 1.27), (0, -1.27), (1.27, 1.27)]
    upright = "(at 0 3.81 270)", "(at 0 -3.81 90)"
    assert cathode_of(_symbol(_line(*points), "", "", places=upright)) == "2"


@pytest.mark.parametrize("hidden", [HIDDEN, OLD_HIDDEN])
def test_the_drawing_counts_more_than_names_that_nobody_sees(hidden):
    assert cathode_of(_symbol(TO_THE_LEFT, "A", "K", extra=hidden)) == "1"


def test_a_symbol_that_visibly_contradicts_itself_says_nothing():
    assert cathode_of(_symbol(TO_THE_LEFT, "A", "K")) is None
    assert cathode_of(_symbol(TO_THE_LEFT, "A", "K", extra="(pin_names (offset 1))")) is None


def test_two_triangles_have_to_agree():
    """A part that protects against both polarities has two that point at each other."""
    left = _line((2.5, 1.27), (2.5, -1.27), (0, 0), (2.5, 1.27))
    right = _line((-2.5, 1.27), (-2.5, -1.27), (0, 0), (-2.5, 1.27))
    same = _line((0, 1.27), (0, -1.27), (-2.5, 0), (0, 1.27))
    assert cathode_of(_symbol(left + right, "A1", "A2")) is None
    assert cathode_of(_symbol(left + right, "K", "A")) is None
    assert cathode_of(_symbol(left + same, "", "")) == "1"


SPLIT = [(1.27, 1.27), (1.27, 0.5), (1.27, -1.27), (-1.27, 0), (1.27, 1.27)]


def test_a_side_of_the_triangle_can_be_several_lines():
    from_its_middle = [(1.27, 0), (1.27, -1.27), (-1.27, 0), (1.27, 1.27), (1.27, 0)]
    pieces = _line(*SPLIT[:2]) + _line(*SPLIT[1:3]) + _line(*SPLIT[2:])
    for drawing in (_line(*SPLIT), _line(*from_its_middle), pieces):
        assert cathode_of(_symbol(drawing, "", "")) == "1"
    left = _line((2.5, 1.27), (2.5, 0.5), (2.5, -1.27), (0, 0), (2.5, 1.27))
    right = _line((-2.5, 1.27), (-2.5, -1.27), (0, 0), (-2.5, 1.27))
    assert cathode_of(_symbol(left + right, "", "")) is None


def test_lines_across_the_way_are_no_triangle():
    """The plates of a battery are drawn like this."""
    plates = _line((0, 1.27), (0, 0), (0, -1.27)) + _line((1, 0.6), (1, 0), (1, -0.6))
    assert cathode_of(_symbol(plates, "", "")) is None


def test_the_arrows_of_an_led_are_no_triangle():
    arrow = _line((-3, -0.8), (-4.6, -2.3), (-3.8, -2.3), (-4.6, -2.3), (-4.6, -1.5))
    assert cathode_of(_symbol(BAR + TO_THE_LEFT + arrow, "", "")) == "1"


PADS = '(pad "1" smd rect (at -2 0) (size 1 1)) (pad "2" smd rect (at 2 0) (size 1 1))'


def _printed(*corners, layer="F.SilkS", pads=PADS):
    lines = " ".join(
        f'(fp_line (start {x0} {y0}) (end {x1} {y1}) (layer "{layer}"))'
        for (x0, y0), (x1, y1) in zip(corners, corners[1:], strict=False)
    )
    return f'(footprint "D" {lines} {pads})'


AT_PAD_1 = [(2, 1.5), (-3, 1.5), (-3, -1.5), (2, -1.5)]
CLOSER = [(2, 1.1), (-2.7, 1.1), (-2.7, -1.1), (2, -1.1)]
AT_PAD_2 = [(-x, y) for x, y in AT_PAD_1]
AROUND = [(-3, 1.5), (3, 1.5), (3, -1.5), (-3, -1.5), (-3, 1.5)]


@pytest.mark.parametrize(
    ("one", "other", "is_alike"),
    [
        (_printed(*AT_PAD_1), _printed(*AT_PAD_1), True),
        (_printed(*AT_PAD_1), _printed(*CLOSER), True),
        (_printed(*AT_PAD_1), _printed(*AT_PAD_2), False),
        (_printed(*AT_PAD_1), _printed(*CLOSER, layer="F.Fab"), False),
        (_printed(*AT_PAD_1), _printed(*AROUND), False),
        (_printed(*AROUND), _printed(*AROUND), True),
        (_printed(*AT_PAD_1), '(footprint "D")', False),
        (_printed(*AT_PAD_1), _printed(*CLOSER, pads=PADS.replace("at 2 0", "at -2 0")), False),
        (_printed(*AT_PAD_1), _printed(*CLOSER, pads=PADS.replace("at 2", "at x")), False),
        (_printed(*AT_PAD_1), _printed(("x", 1), (0, 1)), False),
    ],
)
def test_a_footprint_that_was_drawn_anew_has_its_mark_at_the_same_pad(one, other, is_alike):
    assert is_marked_alike(one, other) is is_marked_alike(other, one) is is_alike

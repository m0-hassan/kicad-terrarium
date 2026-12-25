"""Draw a box with pins around it, laid out anew so that every text has its place.

Only the order of the pins and the gaps between them come from the symbol. The box is as wide
as the names need, and as high as there are pins beside it.
"""

from __future__ import annotations

from dataclasses import dataclass

from kicad_terrarium.core.sketch_pieces import (
    COLUMN,
    DROP,
    LEAD,
    LINE,
    NAME,
    NUMBER,
    PIN,
    ROW,
    cut_off,
    draw_outline,
    draw_pin_beside,
    limits,
    space_beside,
    stroke_pin,
)
from kicad_terrarium.core.sketch_symbol import Side, Sketch, SketchPin
from kicad_terrarium.core.strokes import Canvas, Fill, Point, Stroke

TALLEST_SPACED = 11
NARROWEST, NARROWEST_NAMED = 9, 17
_FEW = 10
_SHORTEST_CUT = 5
_BETWEEN_NAMES = 3
_BESIDE: tuple[Side, Side] = ("left", "right")
_UPRIGHT: tuple[Side, Side] = ("above", "below")


def chip_body(sketch: Sketch) -> tuple[float, float] | None:
    """Left and right of a box that holds the whole part and has its pins around it."""
    if not sketch.boxes or not any(pin.is_beside for pin in sketch.pins):
        return None
    left, right, bottom, top = limits(point for box in sketch.boxes for point in box)
    if left == right:
        return None
    outline: dict[Side, float] = {"left": left, "right": right, "above": top, "below": bottom}
    shapes = [point for curve in sketch.curves for point in curve]
    whole = any(limits(box) == (left, right, bottom, top) for box in sketch.boxes)
    inside = all(left - ROW < x < right + ROW and bottom - ROW < y < top + ROW for x, y in shapes)
    named = sketch.names and any(pin.name for pin in sketch.pins)
    if sketch.curves and not named and len(sketch.pins) <= _FEW:
        return None
    ends = (
        abs(pin.end[0 if pin.is_beside else 1] - outline[pin.side]) < COLUMN for pin in sketch.pins
    )
    return (left, right) if whole and inside and all(ends) else None


@dataclass(frozen=True)
class _Fit:
    """How wide the box is, and which texts have room in and around it.

    A name beside the box is cut after ``longest`` characters. ``room`` has the columns that
    the texts of a pin above or below need on its left and on its right, by its place. If not
    even the numbers of those pins fit, they are only ``counted``.
    """

    width: int
    longest: int
    room: dict[float, tuple[int, int]]
    named: bool
    numbered: bool
    counted: bool = False


@dataclass(frozen=True)
class _Chip:
    """Where the box and its pins go on the canvas.

    ``row_of`` has the pins beside the box by their height in the symbol, and ``column_of``
    those above and below by their place there. ``height`` counts those pins too.
    """

    fit: _Fit
    left: int
    top: int
    bottom: int
    row_of: dict[float, int]
    column_of: dict[float, int]
    height: int

    @property
    def right(self) -> int:
        return self.left + self.fit.width - 1


def _corners(chip: _Chip) -> tuple[Point, ...]:
    """The way around the box, through the middle of the characters that draw it."""
    left, right, top, bottom = (
        place + 0.5 for place in (chip.left, chip.right, chip.top, chip.bottom)
    )
    return (left, top), (right, top), (right, bottom), (left, bottom), (left, top)


def _in_one_row(names: list[int], longest: int) -> int:
    """How many columns the names of these lengths take, once the long ones are cut."""
    between = _BETWEEN_NAMES if all(names) else 0
    return sum(min(name, longest) for name in names) + between


def _fit_names(sketch: Sketch, columns: int) -> tuple[int, int] | None:
    """How much the names of one row take at most, and how long one of them can be.

    None means that there is no room for names. Only very long ones are cut.
    """
    rows: dict[float, list[int]] = {}
    for place, side in enumerate(_BESIDE):
        for pin in sketch.pins_at(side):
            rows.setdefault(pin.y, [0, 0])[place] = len(pin.name) if sketch.names else 0
    longest = max(len(pin.name) for pin in sketch.pins)
    widest = max(_in_one_row(names, longest) for names in rows.values())
    if widest + 5 <= columns:
        return widest, longest
    longest = (columns - 8) // 2 if any(map(all, rows.values())) else columns - 5
    if longest < _SHORTEST_CUT:
        return None
    return max(_in_one_row(names, longest) for names in rows.values()), longest


def _room_for_texts(sketch: Sketch, *, named: bool, numbered: bool) -> dict[float, tuple[int, int]]:
    """How many columns the texts of the pins above and below need on each side of the pin."""
    room: dict[float, tuple[int, int]] = {}
    for pin in sketch.pins:
        if not pin.is_beside:
            left, right = room.get(pin.x, (0, 0))
            name = len(pin.name) if named else 0
            number = len(pin.number) if numbered else 0
            room[pin.x] = max(left, (name - 1) // 2), max(right, name // 2, number)
    return room


def _fit_texts(sketch: Sketch, columns: int) -> _Fit | None:
    """The smallest box in which every text has its place, or else as many of them as fit."""
    names = _fit_names(sketch, columns)
    if names is None:
        return None
    widest, longest = names
    least = max(NARROWEST_NAMED if widest else NARROWEST, widest + 4)
    for named, numbered in (
        (sketch.names, sketch.numbers),
        (False, sketch.numbers),
        (False, False),
    ):
        room = _room_for_texts(sketch, named=named, numbered=numbered)
        upright = sum(left + right + 2 for left, right in room.values()) + 3
        width = max(least, upright) | 1
        if width <= columns:
            return _Fit(width, longest, room, named, numbered)
    return _Fit(min(columns, least | 1), longest, {}, False, False, counted=True)


def _rows_of_pins(sketch: Sketch, first: int, pitch: int, gap: int) -> dict[float, int]:
    """A row for every height at which there is a pin, with ``gap`` more rows between groups."""
    heights = sorted({pin.y for pin in sketch.pins if pin.is_beside}, reverse=True)
    rows: dict[float, int] = {}
    row = first
    for number, y in enumerate(heights):
        if number:
            row += pitch + gap * (heights[number - 1] - y > 1.5 * ROW)
        rows[y] = row
    return rows


def _columns_of_pins(body: tuple[float, float], fit: _Fit) -> dict[float, int]:
    """A column for every pin above or below, near its real place but with room for its text."""
    left, right = body
    places = sorted(fit.room)
    columns: dict[float, int] = {}
    free = 2
    for x in places:
        wanted = round((x - left) / (right - left) * (fit.width - 1))
        columns[x] = max(wanted, free + fit.room[x][0])
        free = columns[x] + fit.room[x][1] + 2
    free = fit.width - 3
    for x in reversed(places):
        columns[x] = min(columns[x], free - fit.room[x][1])
        free = columns[x] - fit.room[x][0] - 2
    return columns


def _lay_out(
    sketch: Sketch, body: tuple[float, float], fit: _Fit, spacing: tuple[int, int, int]
) -> _Chip:
    """Give everything its place.

    ``spacing`` says how many rows it is from one pin to the next, how many more between two
    groups, and how long the pins above and below are.
    """
    pitch, gap, drop = spacing
    above, below = (drop if sketch.pins_at(side) and not fit.counted else 0 for side in _UPRIGHT)
    text_above, text_below = (
        any(fit.counted or (fit.named and pin.name) for pin in sketch.pins_at(side))
        for side in _UPRIGHT
    )
    rows = _rows_of_pins(sketch, above + pitch + text_above, pitch, gap)
    bottom = max(rows.values()) + pitch + text_below
    left = space_beside(sketch, "left")
    columns = {x: left + column for x, column in _columns_of_pins(body, fit).items()}
    return _Chip(fit, left, above, bottom, rows, columns, bottom + 1 + below)


def _choose_chip(
    sketch: Sketch, body: tuple[float, float], columns: int, rows: int
) -> _Chip | None:
    """The layout with the most space between its pins that fits, or else the tightest one."""
    fit = _fit_texts(sketch, columns)
    if fit is None:
        return None
    for spacing in ((2, 1, DROP), (1, 1, DROP), (1, 1, 1), (1, 0, 1)):
        chip = _lay_out(sketch, body, fit, spacing)
        too_airy = spacing[0] > 1 and chip.bottom - chip.top + 1 > TALLEST_SPACED
        if chip.height <= rows and not too_airy:
            break
    return chip


def _short(name: str, longest: int) -> str:
    return name if len(name) <= longest else name[: longest - 2] + ".."


def _draw_beside(canvas: Canvas, sketch: Sketch, chip: _Chip, pin: SketchPin) -> None:
    """A pin beside the box, with its number outside and its name inside."""
    row = chip.row_of[pin.y]
    name = _short(pin.name, chip.fit.longest) if sketch.names else ""
    if pin.side == "left":
        draw_pin_beside(canvas, sketch, pin, row, chip.left - 1, chip.left - LEAD)
        canvas.text(chip.left + 2, row, name, NAME, NAME)
    else:
        draw_pin_beside(canvas, sketch, pin, row, chip.right + 1, chip.right + LEAD)
        canvas.text(chip.right - 1 - len(name), row, name, NAME, NAME)
    is_left = pin.side == "left"
    edge, end = (chip.left, chip.left - LEAD) if is_left else (chip.right, chip.right + LEAD + 1)
    stroke_pin(canvas, pin, (edge + 0.5, row + 0.5), (end, row + 0.5))


def _draw_upright(canvas: Canvas, chip: _Chip, pin: SketchPin) -> None:
    """A pin above or below the box, with its number at the free end and its name inside."""
    column = chip.column_of[pin.x]
    if pin.side == "above":
        outer, inner, inside = 0, chip.top - 1, chip.top + 1
    else:
        outer, inner, inside = chip.height - 1, chip.bottom + 1, chip.bottom - 1
    for row in range(min(outer, inner), max(outer, inner) + 1):
        canvas.text(column, row, "|", PIN, PIN)
    if pin.inverted:
        canvas.text(column, inner, "o", PIN, PIN)
    if chip.fit.numbered:
        canvas.text(column + 1, outer, pin.number, NUMBER, NUMBER)
    if chip.fit.named:
        canvas.text(column - (len(pin.name) - 1) // 2, inside, pin.name, NAME, NAME)
    edge, end = (chip.top, 0) if pin.side == "above" else (chip.bottom, chip.height)
    stroke_pin(canvas, pin, (column + 0.5, edge + 0.5), (column + 0.5, end))


def _draw_counts(canvas: Canvas, sketch: Sketch, chip: _Chip) -> None:
    """Say how many pins are above and below, where there is no room to draw them."""
    for side, row in zip(_UPRIGHT, (chip.top + 1, chip.bottom - 1), strict=True):
        pins = sketch.pins_at(side)
        if pins:
            words = f"{len(pins)} {side}"
            canvas.text(chip.left + (chip.fit.width - len(words)) // 2, row, words, NUMBER, NUMBER)


def draw_chip(sketch: Sketch, body: tuple[float, float], columns: int, rows: int) -> Canvas | None:
    """The box with its pins. A part with too many rows ends with dots, and None is too wide."""
    after = space_beside(sketch, "right")
    chip = _choose_chip(sketch, body, columns - space_beside(sketch, "left") - after, rows)
    if chip is None:
        return None
    canvas = Canvas(chip.right + 1 + after, chip.height)
    draw_outline(canvas, chip.left, chip.top, chip.fit.width, chip.bottom - chip.top + 1)
    canvas.strokes.append(Stroke(_corners(chip), LINE, fill=Fill.TINT))
    for pin in sketch.pins:
        if pin.is_beside:
            _draw_beside(canvas, sketch, chip, pin)
        elif not chip.fit.counted:
            _draw_upright(canvas, chip, pin)
    if chip.fit.counted:
        _draw_counts(canvas, sketch, chip)
    if canvas.rows > rows:
        lost = [pin for pin in sketch.pins if pin.is_beside and chip.row_of[pin.y] >= rows - 1]
        more = len(lost) + len(sketch.pins_at("below"))
        cut_off(canvas, rows, chip.left + chip.fit.width // 2, more)
    return canvas

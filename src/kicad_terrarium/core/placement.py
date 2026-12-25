"""Turn a footprint on a board back into the part that a library would have.

On the board a footprint was moved, turned and perhaps flipped, and it has the nets, texts
and identifiers of one part. Undoing that gives the same as KiCad's own export, which is
``PCB_IO_KICAD_SEXPR::FootprintSave`` after ``FOOTPRINT::Flip`` in 10.0.3.

A board file has most of a footprint just as its library has it, wherever it lies. The
angles of pads and texts also count the footprint's own angle, and before KiCad 11 the corners
of zones and reference points are places on the board. On the back, all of it is mirrored from
top to bottom, and the layers of the two sides are exchanged.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from kicad_terrarium.core.discover import file_version
from kicad_terrarium.core.footprints import read_board
from kicad_terrarium.core.measures import NUMBER, numbers
from kicad_terrarium.core.sexpr import (
    Node,
    Replacement,
    Word,
    apply_replacements,
    parse,
    quote,
)

_NM = 1_000_000
_FIRST_ZONES_MEASURED_FROM_THE_FOOTPRINT = 20260616
LIBRARY_FIELDS = ("reference", "value", "datasheet", "description")
OF_THE_PLACEMENT = frozenset(
    "at autoplace_cost180 autoplace_cost90 component_classes locked path placed sheetfile "
    "sheetname tedit transform tstamp units uuid variant".split()
)
OF_ONE_PART = frozenset(
    "filled_polygon net net_name pinfunction pintype render_cache zone_layer_connections".split()
)
OF_THE_SCHEMATIC = frozenset({"dnp", "exclude_from_sim"})
IDENTIFIERS = frozenset({"tstamp", "uuid"})
_THE_SAME_EVERYWHERE = frozenset(
    "clearance constraint custom_property descr duplicate_pad_numbers_are_jumpers "
    "embedded_fonts group height jumper_pad_groups "
    "model net_tie_pad_groups private_layers solder_mask_margin solder_paste_margin "
    "solder_paste_margin_ratio solder_paste_ratio stackup tags thermal_gap thermal_width "
    "zone_connect".split()
)
_ITEMS = frozenset(
    "fp_arc fp_circle fp_curve fp_ellipse fp_ellipse_arc fp_line fp_poly fp_rect fp_text "
    "fp_text_box pad".split()
)
_ONLY_FROM_THE_FRONT = frozenset({"constraint", "fp_ellipse", "fp_ellipse_arc"})
_POINTS = frozenset("at center end mid offset rect_delta start xy".split())
_DIFFERENT_ON_EACH_SIDE = frozenset(
    "back_post_machining backdrill end_shape front_post_machining padstack start_shape tenting "
    "tertiary_drill".split()
)
_ACROSS = {
    "top_left": "bottom_left",
    "bottom_left": "top_left",
    "top_right": "bottom_right",
    "bottom_right": "top_right",
}
_INNER_LAYER = re.compile(r"In(\d+)\.Cu")
_ONE_LEVEL = re.compile(r"^(?:\t|  )", re.MULTILINE)


class PlacementError(ValueError):
    """A footprint has something that kt can't turn back into a library part."""


@dataclass(frozen=True)
class BoardFacts:
    """What the rest of a board file says about its footprints.

    ``sided`` are the user's own layers that belong to the front or the back. ``files`` has
    the data of the files that are stored in the board, which a footprint only names.
    """

    version: int
    copper_layers: int
    sided: frozenset[str]
    files: Mapping[str, str]


def board_facts(text: str) -> BoardFacts:
    root = read_board(text)
    layers = {
        name: layer.text(1)
        for table in root.all("layers")
        for layer in table.children
        if (name := layer.text()) is not None
    }
    stored = (file for holder in root.all("embedded_files") for file in holder.all("file"))
    return BoardFacts(
        file_version(root),
        sum(name.endswith(".Cu") for name in layers),
        frozenset(name for name, kind in layers.items() if kind in {"front", "back"}),
        {
            name: text[data.start : data.end]
            for file in stored
            if (name := file.value_of("name")) and (data := file.first("data")) is not None
        },
    )


def placed_angle(footprint: Node) -> float:
    """How far a footprint is turned on its board. KiCad 11 says it in a ``transform`` form.

    The footprint has to be read with ``everything``.
    """
    transform = footprint.first("transform")
    if transform is not None:
        return numbers(transform.first("rotate"), 1)[0]
    return numbers(footprint.first("at"), 3)[2]


def one_level_out(text: str) -> str:
    """A form with less indentation, for a file where it isn't inside another one."""
    return _ONE_LEVEL.sub("", text)


def _coordinates(point: Node) -> list[Word]:
    """The two numbers of a point, and the angle if it has one."""
    numbers = [word for word in point.words if NUMBER.fullmatch(word.text)]
    if len(numbers) < 2:
        raise PlacementError(f"one of its ({point.head} ...) forms has no coordinates")
    return numbers


def _written(value: float) -> str:
    """A number the way KiCad writes it, with at most six decimals."""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _negated(number: str) -> str:
    if not float(number):
        return number
    return number[1:] if number.startswith("-") else f"-{number}"


def _arc_ends(forms: Iterable[Node]) -> dict[int, Node]:
    """A mirrored arc runs the other way round, so its two ends change places."""
    ends: dict[int, Node] = {}
    for arc in (form for form in forms if form.head in {"fp_arc", "gr_arc"}):
        start, end = arc.first("start"), arc.first("end")
        if start is not None and end is not None:
            ends |= {id(start): end, id(end): start}
    return ends


class PlacedFootprint:
    """One footprint of a board, given as its text there, and the edits that undo its placement.

    ``turned`` is its angle, and ``flipped`` says that it is on the back. Its zones and points
    are measured from the board up to KiCad 10, and ``origin`` is where the footprint lies there.
    Since KiCad 11 they are measured from the footprint itself. The board's version decides that,
    even if a script has written the place of the footprint in the other way.
    """

    def __init__(self, text: str, name: str, board: BoardFacts) -> None:
        self.text = text
        self.name = name
        self.board = board
        self.root = parse(text, "footprint", everything=True)
        self.turned = placed_angle(self.root)
        self.origin = (0.0, 0.0, 0.0)
        if board.version < _FIRST_ZONES_MEASURED_FROM_THE_FOOTPRINT:
            transform = self.root.first("transform")
            place = transform.first("translate") if transform else self.root.first("at")
            x, y = numbers(place, 2)
            self.origin = (x, y, self.turned)
        self.flipped = self.root.value_of("layer") == "B.Cu"
        named = self.root.all("constraint", "group")
        self.unwanted = OF_ONE_PART if named else OF_ONE_PART | IDENTIFIERS
        self.fields = dict(zip(LIBRARY_FIELDS, ("REF**", name, "", ""), strict=True))
        self.edits: list[Replacement] = []

    def library_part(self) -> str:
        """The ``.kicad_mod`` file that a library would have of it."""
        transform = self.root.first("transform")
        scale = transform.first("scale") if transform is not None else None
        if scale is not None and numbers(scale, 2) != [1, 1]:
            raise PlacementError("it was scaled there")
        title, *flags = self.root.words
        newline = "\r\n" if "\r\n" in self.text else "\n"
        step = "\t" if "\n\t" in self.text else "  "
        self.edits = [title.replaced_by(self.name)]
        for header in (f"(version {self.board.version})", '(generator "kicad-terrarium")'):
            self._insert(title.end, f"{newline}{step * 2}{header}")
        for flag in flags:
            self._drop(flag)
        for form in self.root.children:
            self._undo(form)
        return one_level_out(apply_replacements(self.text, self.edits)) + newline

    def _undo(self, form: Node) -> None:
        head = form.head
        extruded = head == "model" and not form.words
        if self.flipped and (extruded or head in _ONLY_FROM_THE_FRONT):
            raise PlacementError(f"it is on the back and has a ({head} ...) form of KiCad 11")
        if head in OF_THE_PLACEMENT:
            self._drop(form)
        elif head == "property" or (head == "fp_text" and form.text() in {"reference", "value"}):
            self._undo_field(form)
        elif head == "layer":
            self._turn_over(form)
        elif head == "attr":
            self._drop_words(form, OF_THE_SCHEMATIC)
        elif head in _ITEMS:
            self._undo_item(form)
        elif head in {"point", "zone"}:
            self._take_off_board(form)
        elif head == "embedded_files":
            self._fill_in(form)
        elif head not in _THE_SAME_EVERYWHERE:
            raise PlacementError(f"it has a ({head} ...) form")

    def _write(self, word: Word, text: str) -> None:
        self.edits.append((word.start, word.end, text))

    def _insert(self, place: int, text: str) -> None:
        self.edits.append((place, place, text))

    def _drop(self, item: Node | Word) -> None:
        start = item.start
        while self.text[start - 1] in " \t\r\n":
            start -= 1
        self.edits.append((start, item.end, ""))

    def _drop_words(self, form: Node, unwanted: Collection[str]) -> None:
        """Take words out of a form, and the form with them if nothing else is in there."""
        found = [word for word in form.words if word.text in unwanted]
        if found and len(found) == len(form.words) and not form.children:
            self._drop(form)
        else:
            for word in found:
                self._drop(word)

    def _kept(self, item: Node) -> list[Node]:
        """The forms in an item that stay, once those of one part are gone."""
        kept: list[Node] = []
        for form in item.children:
            if form.head in self.unwanted:
                self._drop(form)
            else:
                kept += [form, *self._kept(form)]
        return kept

    def _undo_field(self, field: Node) -> None:
        """The fields that every footprint has stay, without what this part had in them.

        The others came from the schematic. So did those that have no place of their own.
        """
        name, value = (field.text() or "").casefold(), field.word(1)
        if name in self.fields and value is not None and field.first("at") is not None:
            self.edits.append(value.replaced_by(self.fields[name]))
            self._undo_item(field)
        else:
            self._drop(field)

    def _undo_item(self, item: Node) -> None:
        """A line, a text, or a pad. It only has to be mirrored, and its angle turned back."""
        parts = self._kept(item)
        at = item.first("at")
        if at is not None:
            angle = numbers(at, 3)[2] - self.turned
            if self.flipped:
                angle = -angle if item.head == "pad" else 180 - angle
            self._set_angle(at, angle)
        if self.flipped:
            self._mirror(item, parts)

    def _set_angle(self, at: Node, degrees: float) -> None:
        numbers = _coordinates(at)
        angle = _written(round(degrees, 6) % 360)
        if len(numbers) > 2:
            self._write(numbers[2], angle)
        elif angle != "0":
            self._insert(numbers[1].end, f" {angle}")

    def _mirror(self, item: Node, parts: list[Node]) -> None:
        """Mirror an item from top to bottom, as KiCad does when it turns a part over."""
        ends = _arc_ends([item, *parts])
        for form in parts:
            if form.head in _DIFFERENT_ON_EACH_SIDE:
                raise PlacementError(f"it is on the back and has a pad with ({form.head} ...)")
            if form.head in _POINTS:
                x, y = _coordinates(form)[:2]
                new_x, new_y = _coordinates(ends.get(id(form), form))[:2]
                self._write(x, new_x.text)
                self._write(y, _negated(new_y.text))
            elif form.head in {"layer", "layers"}:
                self._turn_over(form)
            elif form.head == "chamfer":
                for corner in form.words:
                    self._write(corner, _ACROSS.get(corner.text, corner.text))
        if item.head in {"fp_text", "fp_text_box", "property"}:
            self._mirror_text(item)

    def _mirror_text(self, item: Node) -> None:
        """Text that is on one side of the board reads the other way there.

        A text box has its angle in a form of its own, without that of the footprint.
        """
        layer, angle, effects = (item.first(head) for head in ("layer", "angle", "effects"))
        if item.head == "fp_text_box":
            turned = _written((180 - numbers(angle, 1)[0]) % 360)
            if angle is not None and angle.words:
                self._write(angle.words[0], turned)
            else:
                self._insert(item.end - 1, f" (angle {turned})")
        side = (layer.text() or "") if layer is not None else ""
        if effects is None or not (side.startswith(("F.", "B.")) or side.endswith(".Cu")):
            return
        justify = effects.first("justify")
        if justify is None:
            self._insert(effects.end - 1, " (justify mirror)")
        elif any(word.text == "mirror" for word in justify.words):
            self._drop_words(justify, {"mirror"})
        else:
            self._insert(justify.end - 1, " mirror")

    def _turn_over(self, layers: Node) -> None:
        """Exchange the front and the back, and the inner copper layers from the outside in."""
        last = self.board.copper_layers - 2
        for word in layers.words if self.flipped else ():
            side, separator, rest = word.text.partition(".")
            inner = _INNER_LAYER.fullmatch(word.text)
            if word.text in self.board.sided:
                raise PlacementError(f"it is on the back and uses the layer {word.text}")
            if separator and side in {"F", "B"}:
                self._write(word, quote(f"{'B' if side == 'F' else 'F'}.{rest}"))
            elif inner is not None and last > 1:
                self._write(word, quote(f"In{min(max(last + 1 - int(inner[1]), 1), last)}.Cu"))

    def _take_off_board(self, item: Node) -> None:
        """A zone or a reference point, which is written where it is on the board.

        A zone loses its filling, because KiCad makes that anew.
        """
        for form in self._kept(item):
            if form.head in {"layer", "layers"}:
                self._turn_over(form)
        for fill in item.all("fill"):
            self._drop_words(fill, {"yes"})
        outline = [form for polygon in item.all("polygon") for form in polygon.walk()]
        for form in (*item.all("at"), *outline):
            if form.head in _POINTS:
                self._move_back(form)

    def _move_back(self, point: Node) -> None:
        """Give a place on the board as seen from the footprint, before it was turned."""
        words = _coordinates(point)[:2]
        x, y = (
            round(float(word.text) * _NM) - round(start * _NM)
            for word, start in zip(words, self.origin[:2], strict=True)
        )
        angle = math.radians(self.origin[2])
        right = round(x * math.cos(angle) - y * math.sin(angle))
        down = round(y * math.cos(angle) + x * math.sin(angle))
        for word, value in zip(words, (right, -down if self.flipped else down), strict=True):
            self._write(word, _written(value / _NM))

    def _fill_in(self, holder: Node) -> None:
        for file in holder.all("file"):
            data = self.board.files.get(file.value_of("name") or "")
            if file.first("data") is None and data is not None:
                self._insert(file.end - 1, f" {data}")

"""What KiCad accepts inside each form of its files, and the first thing in a file that it doesn't.

KiCad refuses a whole library, sheet or board when a single value in it is wrong. Its editors
never write such a file, but scripts and AI agents do. The tables below say the same as KiCad's
readers, ``SCH_IO_KICAD_SEXPR_PARSER`` and ``PCB_IO_KICAD_SEXPR_PARSER`` of 10.0.3 and of
11.0.0-rc1, taken together.

Each line has the name of a rule, the words that a form starts with, and after ``|`` the forms
that may stand in it. ``N`` is a number, ``S`` a text, ``E`` a text that isn't empty, ``T`` either
of them, ``Q`` a text in quotes, and ``A`` a right angle. ``left|right`` is one of KiCad's own
keywords, which are never quoted, or any spelling of it with ``~``. ``?`` says that a word can be
missing, ``*`` that there can be any number of it, and ``...`` that kt doesn't look at the rest.

A form follows the rule with its own name, or the one after the colon, which can also be written
out there with commas. ``*`` is any form that has no other rule. ``<`` marks the forms that have to
come first in this order. ``{2}`` says how many there have to be, and ``{2+}`` how many at least.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache, partial

from kicad_terrarium.core.measures import NUMBER
from kicad_terrarium.core.sexpr import UNREAD, Node, Word

_PIN = (
    "input|output|bidirectional|tri_state|passive|free|unspecified|power_in|power_out|"
    "open_collector|open_emitter|unconnected|no_connect"
)
_PIN_SHAPE = (
    "line|inverted|clock|inverted_clock|input_low|clock_low|output_low|edge_clock_high|non_logic"
)
_LABEL = "input|output|bidirectional|tri_state|passive"
_SHAPE = f"{_LABEL}|dot|round|diamond|rectangle"
_PAGES = "a5|a4|a3|a2|a1|a0|a|b|c|d|e|gerber|user|usletter|uslegal|usledger"
_HATCHED = "hatch|reverse_hatch|cross_hatch"
_NEW = "locked:yes|no custom_property:S,S"
_TEXT_ON_A_SHEET = (
    "at:N,N,N effects uuid:S fields_autoplaced:yes|no? exclude_from_sim:yes|no "
    "locked:yes|no custom_property:S,S"
)
_ENDINGS = "start_shape:line_ending end_shape:line_ending"
_FLAGS = "exclude_from_sim:yes|no in_bom:yes|no on_board:yes|no in_pos_files:yes|no dnp:yes|no"
_DRAWN = (
    "arc bezier circle ellipse ellipse_arc:ellipse pin polyline rectangle text:symbol_text text_box"
)

_SHARED = """
stroke | width:N type:solid|dash|dot|dash_dot|dash_dot_dot|default color:N,N,N,N
font bold|italic* | face:S size:N,N thickness:N line_spacing:N bold:yes|no? italic:yes|no?
    color:N,N,N,N
title_block | title:T date:T rev:T company:T comment:1|2|3|4|5|6|7|8|9,T
line_ending arrow|circle|square|arrow_open|none | length:N width:N stroke
"""

_SYMBOLS_AND_SHEETS = f"""
{_SHARED}
kicad_symbol_lib | version:T generator:S host:S,T? generator_version:T symbol
kicad_sch | <version:T generator:S host:S,T? generator_version:T uuid:S page:... title_block
    paper:{_PAGES}~,N?,N?,portrait? lib_symbols symbol:placed_symbol image sheet junction
    no_connect bus_entry polyline:drawn_line bus:wire wire arc circle rectangle bezier ellipse
    ellipse_arc:ellipse rule_area netclass_flag:flag text:sheet_text label global_label:shaped_label
    hierarchical_label:shaped_label directive_label:flag net_chain:... text_box:text_box table
    group:... sheet_instances:instances_of_all symbol_instances:instances_of_all
    bus_alias embedded_fonts:yes|no embedded_files:...
lib_symbols | symbol
symbol S | power:global|local? body_styles:S* pin_names pin_numbers {_FLAGS}
    duplicate_pin_numbers_are_jumpers:yes|no jumper_pin_groups:... associated_footprints:...
    pin_maps:... property extends:S symbol:unit {_DRAWN} embedded_fonts:yes|no embedded_files:...
unit S | unit_name:T {_DRAWN}
pin_names hide* | offset:N hide:yes|no
pin_numbers hide* | hide:yes|no
property private? E S | id:N at:N,N,N hide:yes|no show_name:yes|no? do_not_autoplace:yes|no?
    effects custom_property:S,S
effects hide* | font justify:left|right|top|bottom|mirror* href:S hide:yes|no?
fill | type:none|outline|background|color|{_HATCHED} color:N,N,N,N
points | xy:N,N
arc private? | start:N,N mid:N,N end:N,N radius:arc_radius stroke fill uuid:S {_ENDINGS} {_NEW}
arc_radius | at:N,N length:N angles:N,N
bezier private? | pts:points stroke fill uuid:S {_ENDINGS} {_NEW}
circle private? | center:N,N radius:N stroke fill uuid:S {_NEW}
ellipse private? | center:N,N major_radius:N minor_radius:N rotation_angle:N start_angle:N
    end_angle:N stroke fill uuid:S {_ENDINGS} {_NEW}
polyline private? | pts:points stroke fill uuid:S {_ENDINGS} {_NEW}
drawn_line | pts{{1}}:points_of_a_line stroke fill uuid:S {_ENDINGS} {_NEW}
points_of_a_line | xy{{2+}}:N,N
rectangle private? | start:N,N end:N,N radius:N stroke fill uuid:S {_NEW}
symbol_text private? S | at:N,N,N effects custom_property:S,S
text_box private? S | start:N,N end:N,N at:N,N,N size:N,N span:N,N stroke fill margins:N,N,N,N
    effects uuid:S exclude_from_sim:yes|no {_NEW}
pin {_PIN} {_PIN_SHAPE} hide* | at:N,N,A length:N hide:yes|no name:pin_text number:pin_text
    alternate:S,{_PIN},{_PIN_SHAPE} stack_icon_on_name:...
    number_display:all|first|first_and_icon|first_and_count|icon_only custom_property:S,S
pin_text S | effects
placed_symbol | lib_name:S lib_id:T at:N,N,A mirror:x|y unit:N convert:N body_style:N {_FLAGS}
    fields_autoplaced:yes|no? passthrough:S uuid:S property pin:placed_pin instances
    default_instance pin_map_override:... {_NEW}
placed_pin S | alternate:S uuid:S custom_property:S,S
instances | project:instances_of_project
instances_of_project S | path:instance
instances_of_all | path:instance
instance S | reference:S unit:N value:S footprint:S page:S variant pin_map_override:...
    symbol_override:...
default_instance | reference:S unit:N value:S footprint:S
variant | name:S {_FLAGS} field pin_map_override:... symbol_override:...
field | name:S value:S
image | at:N,N scale:N uuid:S data:S* rotate:... opacity:... {_NEW}
sheet | at:N,N size:N,N {_FLAGS} fields_autoplaced:yes|no? stroke fill uuid:S property
    pin:sheet_pin instances {_NEW}
sheet_pin S {_LABEL} | at:N,N,A effects uuid:S custom_property:S,S
junction | at:N,N diameter:N color:N,N,N,N uuid:S {_NEW}
no_connect | at:N,N uuid:S {_NEW}
bus_entry | at:N,N size:N,N stroke uuid:S {_NEW}
wire | pts:line stroke uuid:S {_ENDINGS} {_NEW}
line | xy{{2}}:N,N
rule_area | polyline {_FLAGS} instances:... {_NEW}
sheet_text S | {_TEXT_ON_A_SHEET}
label S | {_TEXT_ON_A_SHEET} property
shaped_label S | {_TEXT_ON_A_SHEET} property shape:{_SHAPE} iref:N,N
flag S | {_TEXT_ON_A_SHEET} property shape:{_SHAPE} length:N
table | column_count:N column_widths:T* row_heights:T* cells border separators uuid:S {_NEW}
cells | table_cell:text_box
border | external:yes|no header:yes|no stroke
separators | rows:yes|no cols:yes|no stroke
bus_alias S | members:S*
"""

_FLAG = "yes|no|true|false?"
_IDS = "uuid:T tstamp:T"
_CORNERS = "top_left|top_right|bottom_left|bottom_right"
_LINE = (
    "angle:N layer:T layers:... solder_mask_margin:N width:N radius:N stroke status:T net:T "
    f"fill:yes|no|solid|none|{_HATCHED}* locked:{_FLAG} {_IDS} {_ENDINGS} custom_property:S,S"
)
_TEXT = (
    f"at:N,N,N?,unlocked? layer:T,knockout? hide:{_FLAG} locked:yes|no unlocked:yes|no effects "
    f"render_cache:... {_IDS} custom_property:S,S"
)
_MODEL_PLACE = "at:three offset:three scale:three rotate:three"
_THERMAL = "zone_connect:N thermal_width:N thermal_gap:N"
_MARGINS = (
    "solder_mask_margin:N solder_paste_margin:N solder_paste_ratio:N "
    "solder_paste_margin_ratio:N clearance:N"
)
_ALLOWED = "allowed|not_allowed"
_TRACK = f"width:N layer:T layers:... solder_mask_margin:N net:T status:T locked:{_FLAG} {_IDS}"
_MEASURES = " ".join(
    f"{name}:N"
    for name in (
        "last_trace_width user_trace_width trace_clearance zone_clearance clearance_min trace_min "
        "via_size via_drill via_min_annulus via_min_size via_min_drill through_hole_min "
        "hole_to_hole_min uvia_size uvia_drill uvia_min_size uvia_min_drill segment_width "
        "edge_width mod_edge_width pcb_text_width mod_text_width pad_drill pad_to_mask_clearance "
        "solder_mask_min_width pad_to_paste_clearance pad_to_paste_clearance_ratio max_error"
    ).split()
)
_PLOT_SWITCHES = " ".join(
    f"{name}:true|false|yes|no"
    for name in (
        "disableapertmacros usegerberextensions usegerberattributes usegerberadvancedattributes "
        "creategerberjobfile pngantialias svguseinch psa4output excludeedgelayer plotframeref "
        "viasonmask useauxorigin pdf_front_fp_property_popups pdf_back_fp_property_popups "
        "pdf_metadata pdf_single_document dxfpolygonmode dxfimperialunits dxfusepcbnewfont "
        "psnegative plot_black_and_white plotinvisibletext sketchpadsonfab plotpadnumbers "
        "hidednponfab sketchdnponfab crossoutdnponfab subtractmaskfromsilk mirror"
    ).split()
)

_FOOTPRINTS_AND_BOARDS = f"""
{_SHARED}
kicad_footprint_lib | version:T generator:S generator_version:S footprint module:footprint
footprint T locked|placed* | version:T generator:S generator_version:S locked:{_FLAG}
    placed:{_FLAG} layer:T stackup:... tedit:T {_IDS} at:N,N,N? transform descr:T tags:T height:N
    property path:T sheetname:S sheetfile:S units:... autoplace_cost90:N autoplace_cost180:N
    private_layers:... net_tie_pad_groups:... duplicate_pad_numbers_are_jumpers:yes|no
    jumper_pad_groups:... {_MARGINS} {_THERMAL} attr:{
    "|".join(
        "through_hole smd virtual board_only exclude_from_pos_files exclude_from_bom "
        "exclude_from_sim allow_missing_courtyard dnp allow_soldermask_bridges".split()
    )
}* fp_text fp_text_box:box table:... fp_arc:arc_shape fp_circle:circle_shape
    fp_curve:curve_shape fp_rect:line_shape fp_line:line_shape fp_poly:curve_shape
    fp_ellipse:ellipse fp_ellipse_arc:ellipse image:... barcode:... dimension pad model zone
    group:... constraint:... point embedded_fonts:yes|no embedded_files:...
    component_classes:... variant:... custom_property:S,S
transform | translate:N,N rotate:N scale:N,N
property S S hide* | {_TEXT}
fp_text reference|value|user locked? T hide* | {_TEXT}
gr_text locked? T hide* | {_TEXT} net:T,T?
effects hide* | font justify:left|right|top|bottom|mirror* hide:{_FLAG}
line_shape locked? | <start:N,N <end:N,N {_LINE}
arc_shape locked? | <start:N,N <mid:N,N <end:N,N {_LINE}
circle_shape locked? | <center:N,N <end:N,N {_LINE}
curve_shape locked? | <pts:outline {_LINE}
ellipse locked? | center:N,N major_radius:N minor_radius:N rotation_angle:N start_angle:N
    end_angle:N {_LINE}
outline | xy:N,N arc:outline_arc
outline_arc | <start:N,N <mid:N,N <end:N,N
box locked? T | locked:{_FLAG} start:N,N end:N,N pts:outline angle:N stroke border:yes|no
    margins:N,N,N,N layer:T knockout:yes|no span:N,N effects render_cache:... {_IDS}
    custom_property:S,S
pad T thru_hole|smd|connect|np_thru_hole|non_component circle|rect|oval|trapezoid|roundrect|custom
    locked* | size:N,N at:N,N,N? rect_delta:N,N drill backdrill:... tertiary_drill:...
    layers:... net:N?,S pinfunction:T pintype:T die_length:N die_delay:N {_MARGINS} teardrops
    {_THERMAL} thermal_bridge_width:N thermal_bridge_angle:N roundrect_rratio:N chamfer_ratio:N
    chamfer:{_CORNERS}* property:T* options:pad_options padstack:... primitives
    remove_unused_layers:{_FLAG} keep_end_layers:{
    _FLAG
} tenting:... zone_layer_connections:... locked:{_FLAG} {_IDS}
    front_post_machining:... back_post_machining:... sim_electrical_type:source|sink
    custom_property:S,S
drill oval? N* oval? N* | offset:N,N
teardrops enabled|allow_two_segments|prefer_zone_connections|curved_edges* | enabled:{_FLAG}
    allow_two_segments:{_FLAG} prefer_zone_connections:{_FLAG}
    best_length_ratio:N max_length:N best_width_ratio:N max_width:N curve_points:N
    curved_edges:{_FLAG} filter_ratio:N
pad_options | anchor:circle|rect clearance:outline|convexhull
primitives | gr_arc:arc_shape gr_line:line_shape gr_circle:circle_shape gr_rect:line_shape
    gr_poly:curve_shape gr_curve:curve_shape gr_bbox:line_shape gr_vector:line_shape
model T? hide? | {_MODEL_PLACE} hide:{_FLAG} opacity:N type:T overall_height:N
    body_pcb_gap:N layer:T material:... color:... uuid:T
three | xyz{{1}}:N,N,N
zone locked? | net:T net_name:T layer:T layers:... property:... {_IDS} hatch:none|edge|full,N
    priority:N connect_pads min_thickness:N filled_areas_thickness:yes|no fill:zone_fill
    placement:... keepout polygon filled_polygon:... fill_segments:... name:T attr:...
    locked:yes|no custom_property:S,S
connect_pads yes|no|thru_hole_only? | clearance:N
zone_fill yes? | mode:segment|hatch|polygon|thieving hatch_thickness:N hatch_gap:N
    hatch_orientation:N hatch_smoothing_level:N hatch_smoothing_value:N
    hatch_border_algorithm:hatch_thickness|min_thickness hatch_min_hole_area:N arc_segments:N
    thermal_gap:N thermal_bridge_width:N smoothing:none|chamfer|fillet radius:N
    island_removal_mode:N island_area_min:N thieving:...
keepout | tracks:{_ALLOWED} vias:{_ALLOWED} pads:{_ALLOWED} copperpour:{_ALLOWED}
    footprints:{_ALLOWED}
polygon | <pts:outline
dimension locked? T? | width:N type:aligned|orthogonal|leader|center|radial layer:T {_IDS} gr_text
    pts:two_points height:N leader_length:N orientation:N format:dimension_format
    style:dimension_style feature1:... feature2:... crossbar:... arrow1a:... arrow1b:...
    arrow2a:... arrow2b:... locked:{_FLAG} custom_property:S,S
two_points | xy{{2}}:N,N
dimension_format suppress_zeroes* | prefix:T suffix:T units:N units_format:N precision:N
    override_value:T suppress_zeroes:{_FLAG}
dimension_style keep_text_aligned* | thickness:N arrow_direction:inward|outward arrow_length:N
    text_position_mode:N extension_height:N extension_offset:N keep_text_aligned:{
    _FLAG
} text_frame:N
point | at:N,N size:N layer:T uuid:T custom_property:S,S
kicad_pcb | <version:T host:... generator:S generator_version:S general:board_facts page:...
    paper:{_PAGES}~,N?,N?,portrait? title_block layers:board_layers setup property:...
    variants:... net:N,T net_chains:...
    net_class:... gr_arc:arc_shape gr_curve:curve_shape gr_line:line_shape gr_poly:curve_shape
    gr_circle:circle_shape gr_rect:line_shape gr_ellipse:ellipse gr_ellipse_arc:ellipse image:...
    barcode:... gr_text gr_text_box:box drill_chart:... stackup_table:... drill_map:... table:...
    dimension module:footprint footprint segment arc:segment group:... constraint:...
    generated:... via zone target:... point grid_item:... embedded_fonts:yes|no embedded_files:...
board_facts | thickness:N legacy_teardrops:{_FLAG} *:T*
board_layers T* | *:T,S,hide?,Q?
setup | stackup:... defaults:... zone_defaults:... drill_symbol_profile:... tenting:... covering:...
    plugging:... visible_elements:... pcbplotparams {_MEASURES} user_via:N,N user_diff_pair:N,N,N
    pcb_text_size:N,N mod_text_size:N,N pad_size:N,N aux_axis_origin:N,N grid_origin:N,N
    zone_45_only:yes|no uvias_allowed:yes|no blind_buried_vias_allowed:yes|no capping:yes|no
    filling:yes|no filled_areas_thickness:yes|no allow_soldermask_bridges_in_footprints:yes|no
pcbplotparams | {_PLOT_SWITCHES} gerberprecision:N dashed_line_dash_ratio:N
    dashed_line_gap_ratio:N svgprecision:N pngdpi:N mode:N hpglpennumber:N hpglpenspeed:N
    hpglpenoverlay:N outputformat:N drillshape:N scaleselection:N outputdirectory:T *:...
segment locked? | start:N,N mid:N,N end:N,N {_TRACK} custom_property:S,S
via locked|blind|buried|micro* | at:N,N size:N drill:N {_TRACK} remove_unused_layers:{_FLAG}
    keep_end_layers:{_FLAG} start_end_only:{_FLAG} zone_layer_connections:... padstack:...
    teardrops tenting:... covering:... plugging:... filling:... capping:... free:{_FLAG}
    backdrill:... tertiary_drill:... front_post_machining:... back_post_machining:...
    custom_property:S,S
"""


_LAST_ARC_WITH_AN_ANGLE = 20210925
_ARC = "arc_shape locked? | <start:N,N <mid:N,N <end:N,N angle:N"
_FOOTPRINTS_AND_BOARDS_BEFORE_KICAD_6 = _FOOTPRINTS_AND_BOARDS.replace(
    _ARC, "arc_shape locked? | <start:N,N <end:N,N <angle:N"
)
_OLD_BOARDS_WITH_NEW_FOOTPRINTS = _FOOTPRINTS_AND_BOARDS.replace(_ARC, _ARC.replace("<", ""))


_LONGEST_WORD = 60


@dataclass(frozen=True)
class _Slot:
    """One place for a word, or for any number of them."""

    accepts: Callable[[Word], bool]
    meaning: str
    optional: bool
    repeated: bool


@dataclass
class _Rule:
    """What may stand in one form. kt doesn't look inside if there are no ``slots``."""

    slots: tuple[_Slot, ...] | None = None
    forms: dict[str, _Rule] = field(default_factory=dict)
    first: list[str] = field(default_factory=list)
    counts: dict[str, str] = field(default_factory=dict)


def _is_number(word: Word) -> bool:
    return (
        not word.quoted
        and NUMBER.fullmatch(word.text) is not None
        and math.isfinite(float(word.text))
    )


def _is_right_angle(word: Word) -> bool:
    return _is_number(word) and int(float(word.text)) in {0, 90, 180, 270}


def _is_text(word: Word) -> bool:
    return word.quoted or not _is_number(word)


def _is_filled_text(word: Word) -> bool:
    return word.text != "" and _is_text(word)


def _is_quoted(word: Word) -> bool:
    return word.quoted


def _is_anything(_word: Word) -> bool:
    return True


def _is_keyword(choices: frozenset[str], word: Word) -> bool:
    return not word.quoted and word.text in choices


def _is_name(choices: frozenset[str], word: Word) -> bool:
    return word.text.casefold() in choices


_KINDS: dict[str, tuple[Callable[[Word], bool], str]] = {
    "N": (_is_number, "a number"),
    "A": (_is_right_angle, "0, 90, 180 or 270"),
    "S": (_is_text, "a text in quotes"),
    "E": (_is_filled_text, "a text that isn't empty"),
    "T": (_is_anything, "a text"),
    "Q": (_is_quoted, "a text in quotes"),
}


def _slot(written: str) -> _Slot:
    kind = written.rstrip("?*~")
    ending = written[len(kind) :]
    if kind in _KINDS:
        accepts, meaning = _KINDS[kind]
    else:
        *others, last = kind.split("|")
        meaning = f"{', '.join(others)} or {last}" if others else last
        accepts = partial(_is_name if "~" in ending else _is_keyword, frozenset([*others, last]))
    return _Slot(accepts, meaning, "?" in ending, "*" in ending)


@cache
def _rules(table: str) -> dict[str, _Rule]:
    """The rules of a table by their names."""
    lines = [line.partition(" |") for line in re.sub(r"\n +", " ", table).split("\n") if line]
    rules = {line.split()[0]: _Rule() for line, _bar, _forms in lines}
    for start, _bar, forms in lines:
        name, *words = start.split()
        rule = rules[name]
        rule.slots = tuple(map(_slot, words))
        for form in forms.split():
            written, _, inside = form.partition(":")
            head, _, count = written.lstrip("<").partition("{")
            if inside == "...":
                rule.forms[head] = _Rule()
            elif re.fullmatch(r"[a-z_]*", inside):
                rule.forms[head] = rules[inside or head]
            else:
                rule.forms[head] = _Rule(tuple(map(_slot, inside.split(","))))
            if written.startswith("<"):
                rule.first.append(head)
            if count:
                rule.counts[head] = count.rstrip("}")
    return rules


def _wrong_word(words: list[Word], slots: tuple[_Slot, ...]) -> tuple[int, str] | None:
    """The place of the first word that KiCad doesn't accept, and what it wants there.

    The place is after the last word if one is missing. Nothing is wanted if there are too many.
    """
    place, last = 0, len(words)
    wanted = ""
    for slot in slots:
        if place < last and slot.accepts(words[place]):
            place += 1
            while slot.repeated and place < last and slot.accepts(words[place]):
                place += 1
            wanted = slot.meaning if slot.repeated else ""
        elif slot.optional or slot.repeated:
            wanted = f"{wanted} or {slot.meaning}" if wanted else slot.meaning
        else:
            return place, slot.meaning
    return (place, wanted) if place < last else None


def _short(text: str) -> str:
    return text if len(text) <= _LONGEST_WORD else text[: _LONGEST_WORD - 3] + "..."


def _start_of(form: Node) -> str:
    """The first words of a form, to find it again."""
    texts = [(_short(word.text), word.quoted) for word in form.words[:2]]
    words = [f'"{text}"' if quoted else text for text, quoted in texts]
    more = ["..."] if form.words[2:] or form.children else []
    return f"({' '.join([form.head, *words, *more])})"


def _only_quotes_are_wrong(words: list[Word], place: int, slots: tuple[_Slot, ...]) -> bool:
    turned = words[place]._replace(quoted=not words[place].quoted)
    found = _wrong_word([*words[:place], turned, *words[place + 1 :]], slots)
    return found is None or found[0] > place


def _mistake(form: Node, rule: _Rule, complete: bool) -> tuple[int, str] | None:
    """The place in the text of the first mistake in a form, and what it is."""
    slots = rule.slots or ()
    found = _wrong_word(form.words, slots)
    if found is not None:
        place, wanted = found
        if place == len(form.words):
            return form.start, f"{_start_of(form)}, where {wanted} is missing"
        word = form.words[place]
        if wanted and _only_quotes_are_wrong(form.words, place, slots):
            wanted = f"{_short(word.text)} {'without' if word.quoted else 'in'} quotes"
        wrong = f"{_short(word.text)!r} in {_start_of(form)}"
        return word.start, f"{wrong}, where it expects {wanted}" if wanted else wrong
    for child in form.children:
        if child.head not in rule.forms and "*" not in rule.forms:
            return child.start, f"the ({_short(child.head)} ...) form in {_start_of(form)}"
    for place, head in enumerate(rule.first):
        if len(form.children) <= place or form.children[place].head != head:
            order = " and ".join(f"({name} ...)" for name in rule.first)
            return form.start, f"{_start_of(form)}, which has to start with {order}"
    for head, count in rule.counts.items():
        there, needed = len(form.all(head)), int(count.rstrip("+"))
        enough = there >= needed if count.endswith("+") else there == needed
        if not enough and (complete or head not in UNREAD):
            forms = "form" if count == "1" else "forms"
            return form.start, f"{_start_of(form)}, which needs {count} ({head} ...) {forms}"
    return None


def first_mistake(
    root: Node, version: int, *, complete: bool, opened: frozenset[str] | None = None
) -> tuple[int, str] | None:
    """The first thing in a file that KiCad doesn't accept, and its place in the text.

    ``version`` is that of its format. ``complete`` says that ``root`` was read with
    ``everything``. Otherwise the forms that aren't in the tree aren't checked. For an
    ``outline``, ``opened`` has the forms that have content there.
    """
    if root.head in {"kicad_symbol_lib", "symbol", "kicad_sch"}:
        rules = _rules(_SYMBOLS_AND_SHEETS)
    elif version > _LAST_ARC_WITH_AN_ANGLE:
        rules = _rules(_FOOTPRINTS_AND_BOARDS)
    elif any(footprint.first("version") for footprint in root.all("footprint", "module")):
        rules = _rules(_OLD_BOARDS_WITH_NEW_FOOTPRINTS)
    else:
        rules = _rules(_FOOTPRINTS_AND_BOARDS_BEFORE_KICAD_6)
    pending = [(root, rules["footprint" if root.head == "module" else root.head])]
    while pending:
        form, rule = pending.pop()
        if rule.slots is None:
            continue
        found = _mistake(form, rule, complete)
        if found is not None:
            return found
        for child in reversed(form.children):
            if opened is None or child.head in opened:
                pending.append((child, rule.forms.get(child.head) or rule.forms["*"]))
    return None

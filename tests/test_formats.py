import re

import pytest

from kicad_terrarium.core.extract import symbol_definitions
from kicad_terrarium.core.formats import (
    _RULES,
    BOARD_VERSIONS,
    changed_reading,
    check_board,
    check_part,
    check_sheet,
    check_symbols,
    kicad_needed,
    library_version_for,
    read_module,
    unsupported_feature,
)
from kicad_terrarium.core.grammar import (
    _FOOTPRINTS_AND_BOARDS,
    _FOOTPRINTS_AND_BOARDS_BEFORE_KICAD_6,
    _OLD_BOARDS_WITH_NEW_FOOTPRINTS,
    _SYMBOLS_AND_SHEETS,
    _rules,
)
from kicad_terrarium.core.sexpr import SExprError

OVERBAR = '(symbol "A" (property "Value" "~RESET~"))'
BLANK = '(symbol "A" (symbol "A_1_1" (pin passive line (name "~") (number "1"))))'
ALTERNATE = '(symbol "A" (symbol "A_1_2" (pin passive line (name "Q") (number "1"))))'
ARC = '(symbol "A" (symbol "A_0_1" (arc (start {}) (mid {}) (end {}))))'
WIDE_ARC = ARC.format("1 0", "-1 0", "0 -1")
NARROW_ARC = ARC.format("1 0", "0.7071 0.7071", "0 1")
BOLD = '(symbol "A" (text "x" (effects (font (size 1 1) (thickness 0.2) (bold yes)))))'

UUID = "11111111-1111-4111-8111-111111111111"
SYMBOLS = '(kicad_symbol_lib (version 20241209) (generator "a") {})'
FOOTPRINT = '(footprint "F" (version 20241229) (generator "a") (layer "F.Cu") {})'
SHEET = '(kicad_sch (version 20250114) (generator "a") (paper "A4") (lib_symbols {}) {})'
COPPER = '(0 "F.Cu" signal) (2 "B.Cu" signal)'
BOARD = (
    f'(kicad_pcb (version 20241229) (generator "a") (general) (paper "A4") (layers {COPPER}) {{}})'
)
PART = '(symbol {} (lib_id "A:A") (at 0 0 0) (unit 1) {})'
PAD = "(pad {} (at 0 0) (size 1 1) (drill 1) (layers *.Cu))"
MODEL = "(model {} (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))"
READABLE_SYMBOLS = [
    '(symbol "A" (symbol "A_0_1") (symbol "A_12_2"))',
    '(symbol "old:A" (symbol "A_1_1"))',
    '(symbol "A{slash}B" (symbol "A/B_1_1"))',
    '(symbol "A" (pin_names (offset 1) hide) (pin_numbers (hide yes)))',
]
UNREADABLE_SYMBOLS = {
    '(symbol "old:A" (symbol "old:A_1_1"))': "a unit called 'old:A_1_1'",
    '(symbol "A" (symbol "A_1"))': "a unit called 'A_1'",
    '(symbol "A" (symbol "B_1_1"))': "a unit called 'B_1_1'",
    '(symbol "A" (pin_numbers (offset 1)))': "(offset ...) form in (pin_numbers ...)",
    '(symbol "A" (stroke (width 0)))': '(stroke ...) form in (symbol "A" ...)',
}
UNIT = '(symbol "A" (symbol "A_1_1" {}))'
PIN = '(pin {} (at 0 0 0) (length 2.54) (name "a") (number "1"))'
READABLE_VALUES = [
    UNIT.format(PIN.format("tri_state inverted_clock hide")),
    UNIT.format("(pin input line (at -1.27 1e1 270) (name a (effects (font (size 1 1)))))"),
    UNIT.format(
        "(rectangle (start 0 0) (end 1 1) (stroke (width 0) (type dash)) (fill (type none)))"
    ),
    UNIT.format("(polyline (pts (xy 0 0) (xy 1 1) (xy 2 0)))"),
    '(symbol "A" (property "Value" "") (property private "Note" "1" (at 0 0 0) (hide yes)))',
]
UNREADABLE_VALUES = {
    UNIT.format(PIN.format("passiv line")): "'passiv' in (pin passiv line ...), where it expects",
    UNIT.format(PIN.format('"passive" line')): "'passive' in (pin \"passive\" line ...), where it",
    UNIT.format(PIN.format("passive")): "(pin passive ...), where line, inverted, clock,",
    UNIT.format(
        "(pin input line (at 0 0 45))"
    ): "'45' in (at 0 0 ...), where it expects 0, 90, 180",
    UNIT.format("(pin input line (at 0 0))"): "(at 0 0), where 0, 90, 180 or 270 is missing",
    UNIT.format("(pin input line (length long))"): "'long' in (length long), where it expects a n",
    UNIT.format(
        '(pin input line (length "2"))'
    ): "'2' in (length \"2\"), where it expects 2 without quotes",
    UNIT.format("(pin input line (number 1))"): "'1' in (number 1), where it expects 1 in quotes",
    UNIT.format("(pin input line (offset 1))"): "the (offset ...) form in (pin input line ...)",
    UNIT.format("(circle (center 0 0 0) (radius 1))"): "'0' in (center 0 0 ...)",
    UNIT.format(
        "(rectangle (fill (type solid)))"
    ): "'solid' in (type solid), where it expects none",
    UNIT.format('(text "x" (at 0 0))'): "(at 0 0), where a number is missing",
    '(symbol "A" (property "Value"))': '(property "Value"), where a text in quotes is missing',
    '(symbol "A" (property "" "x"))': '\'\' in (property "" "x"), where it expects a text that',
    '(symbol "A" (in_bom maybe))': "'maybe' in (in_bom maybe), where it expects yes or no",
}
LINE = "(fp_line {} (stroke (width 0.1) (type solid)) (layer F.SilkS))"
READABLE = [
    *map(SYMBOLS.format, READABLE_SYMBOLS),
    *map(SYMBOLS.format, READABLE_VALUES),
    SYMBOLS.format('(symbol "A")') + ' (symbol "B"))',
    FOOTPRINT.format(PAD.format('"" np_thru_hole circle') + PAD.format("A1 thru_hole custom")),
    FOOTPRINT.format(MODEL.format('"a.step"')) + "\n)",
    FOOTPRINT.replace("20241229", "2.02412e+07").format(""),
    FOOTPRINT.format(LINE.format("(start 0 0) (end 1 1)") + "(attr smd exclude_from_bom)"),
    FOOTPRINT.replace("20241229", "20210101").format(
        "(fp_arc (start 0 0) (end 1 1) (angle 90) (layer F.SilkS) (width 0.1))"
    ),
]
UNREADABLE = {
    **{SYMBOLS.format(symbol): reason for symbol, reason in UNREADABLE_SYMBOLS.items()},
    SYMBOLS.format('(symbol "A" (at 0 0 0))'): '(at ...) form in (symbol "A" ...)',
    SYMBOLS.format(
        '(symbol "A" (symbol "A_1_1" (layer A)))'
    ): '(layer ...) form in (symbol "A_1_1"',
    SYMBOLS.format(f"(uuid {UUID})"): "(uuid ...) form in (kicad_symbol_lib ...)",
    FOOTPRINT.format(
        PAD.format("smd rect")
    ): "'rect' in (pad smd rect ...), where it expects thru_hole, smd,",
    FOOTPRINT.format(
        PAD.format('"" smd')
    ): '(pad "" smd ...), where circle, rect, oval, trapezoid, roundrect or',
    FOOTPRINT.format(
        PAD.format("1 smd round")
    ): "'round' in (pad 1 smd ...), where it expects circle",
    FOOTPRINT.format(PAD.format('1 "smd" rect')): "'smd' in (pad 1 \"smd\" ...)",
    FOOTPRINT.format(MODEL.format("")): "a 3D model without a path",
    **{SYMBOLS.format(symbol): reason for symbol, reason in UNREADABLE_VALUES.items()},
    FOOTPRINT.format("(pad 1 smd rect (at 0 x) (size 1 1))"): "'x' in (at 0 x), where it expects a",
    FOOTPRINT.format("(pad 1 smd rect (at 0 0) (size 1))"): "(size 1), where a number is missing",
    FOOTPRINT.format("(attr smt)"): "'smt' in (attr smt), where it expects through_hole, smd,",
    FOOTPRINT.format(
        '(attr "smd")'
    ): "'smd' in (attr \"smd\"), where it expects smd without quotes",
    FOOTPRINT.format('(fp_text title "x" (at 0 0))'): "'title' in (fp_text title \"x\" ...), where",
    FOOTPRINT.format(
        LINE.format("(end 1 1) (start 0 0)")
    ): "to start with (start ...) and (end ...)",
    FOOTPRINT.format(LINE.format("(start 0 0)")): "to start with (start ...) and (end ...)",
    FOOTPRINT.format("(fp_arc (start 0 0) (end 1 1) (angle 90))"): "(start ...) and (mid ...) and",
    FOOTPRINT.replace("20241229", "20210101").format(
        "(fp_arc (start 0 0) (mid 1 1) (end 2 0))"
    ): "(mid ...) form in (fp_arc ...)",
}
CHILD = '(sheet (at 0 0) (size 9 9) (property "{}" "a") (property "{}" "a.kicad_sch"))'
READABLE_SHEETS = [
    *(SHEET.format(symbol, "") for symbol in READABLE_SYMBOLS),
    SHEET.format("", PART.format("", "") + "(wire (pts (xy 0 0) (xy 5 0)))"),
    SHEET.format("", "(bus_alias A (members B)) (text a (at 0 0 0))"),
    *(SHEET.format(symbol, "") for symbol in READABLE_VALUES),
    SHEET.replace('"A4"', '"User" 100 80').format("", ""),
    SHEET.format("", '(global_label "A" (shape input) (at 0 0 45) (fields_autoplaced))'),
    SHEET.format("", PART.format("", "(mirror x) (in_bom no) (dnp yes)")),
    SHEET.format("", CHILD.format("SHEETNAME", "Sheet file")),
    SHEET.replace("(lib_symbols", '(title_block (comment 9 "x")) (lib_symbols').format("", ""),
]
UNREADABLE_SHEETS = {
    SHEET.replace(
        '(version 20250114) (generator "a")', '(generator "a") (version 20250114)'
    ).format("", ""): "(kicad_sch ...), which has to start with (version ...)",
    SHEET.format("", CHILD.format("Name", "Sheetfile")): 'needs a (property "Sheetname" ...)',
    SHEET.replace("(lib_symbols", '(title_block (comment 10 "x")) (lib_symbols').format(
        "", ""
    ): "'10' in (comment 10 \"x\"), where it expects 1, 2, 3",
    SHEET.format("", '(label "A" (shape input) (at 0 0 0))'): '(shape ...) form in (label "A" ...)',
    SHEET.format("", '(text "A" (at 0 0 0) (property "a" "b"))'): "(property ...) form in (text",
    SHEET.format("", PART.format("", "").replace("(at 0 0 0)", "(at 0 0 1e999)")): "'1e999' in (at",
    SHEET.format("", "(junction (at 1e400 0))"): "'1e400' in (at 1e400 0), where it expects a num",
    **{SHEET.format(symbol, ""): reason for symbol, reason in UNREADABLE_SYMBOLS.items()},
    SHEET.format("; the resistors", ""): "';' in (lib_symbols ; the ...)",
    SHEET.format("(in_bom yes)", ""): "(in_bom ...) form in (lib_symbols ...)",
    SHEET.format("", "; the supply"): "';' in (kicad_sch ; the ...)",
    SHEET.format("", '(net 1 "GND")'): "(net ...) form in (kicad_sch ...)",
    SHEET.format("", '(net\t1 "GND")'): "(net ...) form in (kicad_sch ...)",
    SHEET.format("", PART.format("", '(layer "F.Cu")')): "(layer ...) form in (symbol ...)",
    SHEET.format("", PART.format('"R1"', "")): "'R1' in (symbol \"R1\" ...)",
    SHEET.format("", PART.format("", '(lib_source "A")')): "(lib_source ...) form in (symbol ...)",
    SHEET.format("", '(sheet (at 0 0) (size 9 9) (file "a"))'): "(file ...) form in (sheet ...)",
    **{SHEET.format(symbol, ""): reason for symbol, reason in UNREADABLE_VALUES.items()},
    SHEET.replace('"A4"', '"A9"').format("", ""): "'A9' in (paper \"A9\"), where it expects a5, a4",
    SHEET.format(
        "", "(wire (pts (xy 0 0) (xy 5 0) (xy 5 5)))"
    ): "(pts ...), which needs 2 (xy ...)",
    SHEET.format("", "(polyline (pts (xy 0 0)))"): "(pts ...), which needs 2+ (xy ...) forms",
    SHEET.format(
        "", "(polyline (stroke (width 0)))"
    ): "(polyline ...), which needs 1 (pts ...) form",
    SHEET.format("", "(wire (pts (xy 0 0) (xy 5)))"): "(xy 5), where a number is missing",
    SHEET.format("", "(junction (at 0 left))"): "'left' in (at 0 left), where it expects a number",
    SHEET.format(
        "", '(global_label "A" (shape in) (at 0 0 0))'
    ): "'in' in (shape in), where it exp",
    SHEET.format("", '(label "" (at 0 0))'): "(at 0 0), where a number is missing",
    SHEET.format(
        "", PART.format("", "(mirror xy)")
    ): "'xy' in (mirror xy), where it expects x or y",
    SHEET.format(
        "", '(symbol (lib_id "A:A") (at 0 0 30))'
    ): "'30' in (at 0 0 ...), where it expect",
    SHEET.format("", PART.format("", "(unit A)")): "'A' in (unit A), where it expects a number",
}


KICAD_5_BOARD = """(kicad_pcb (version 20171130) (host pcbnew "(5.1.9)-1") (general) (page A4)
  (layers (0 F.Cu signal) (31 B.Cu signal)) (module A:F (layer F.Cu) (tedit 5A) (tstamp 5B)))"""
PLACED = BOARD.format('(footprint "A:F" (layer "F.Cu") (at 0 0) {})')
TRACK = "(segment (start 0 0) (end 1 1) (width 0.2) (layer F.Cu) {})"
VIA = "(via {} (at 0 0) (size 0.8) (drill 0.4) (layers F.Cu B.Cu) (net 1))"
NEW_ARC = "(start 0 0) (mid 1 1) (end 2 0) (layer F.SilkS) (width 0.1)"
READABLE_BOARDS = [
    BOARD.format('(net 1 "GND")' + VIA.format("blind locked") + VIA.format("locked micro")),
    BOARD.replace(COPPER, COPPER + '(9 "Adesivo.Retro" user) (13 "Dessus.Pate" user)').format(""),
    KICAD_5_BOARD.replace(
        "(tstamp 5B)))", f"(tstamp 5B)) (module A:G (version 20221018) (fp_arc {NEW_ARC})))"
    ),
    BOARD.format('(net 1 "GND")' + TRACK.format("(net 1)")).replace("(generator", "\n(generator"),
    BOARD.format('(net 1 "GND") (gr_text "at (at noon) (size mine)" (at 0 0) (layer F.Cu))'),
    BOARD.format('(net 1 "GND") (gr_line (start 0 0) (end 1 1)) (segment (start 0 0) (end 1 1))'),
    BOARD.format("(net_chains) (grid_item)").replace("20241229", "20261031"),
    PLACED.format(PAD.format('"1" smd rect') + '(path "/1") (sheetname "/")'),
    KICAD_5_BOARD,
    BOARD.format("(setup (user_via 0.6 0.3) (pcbplotparams (mode 1) (mirror false) (unheard of)))"),
    BOARD.replace(COPPER, COPPER + '(5 "F.SilkS" user "F.Silkscreen") (39 "User.1" user)').format(
        ""
    ),
    BOARD.replace(
        COPPER, '(0 "Top" signal) (1 "GND" power) (2 "3V3" mixed) (3 "Low" jumper)'
    ).format(""),
]
UNREADABLE_BOARDS = {
    BOARD.replace("(version 20241229) ", "").format(""): "has to start with (version ...)",
    BOARD.replace('(generator "a")', '(generator "a") (generator_version 9.0)').format(
        ""
    ): "'9.0' in (generator_version 9.0), where it expects 9.0 in quotes",
    BOARD.format('(net 1 "GND")' + TRACK.format('(net 1 "GND")')): "'GND' in (net 1 \"GND\")",
    PLACED.format(PAD.format("1 smd rect").replace("(drill 1)", "(net 1)")): "(net 1), where a te",
    BOARD.format("(gr_line (layer F.Cu) (start 0 0) (end 1 1))"): "to start with (start ...) and",
    BOARD.format("(via (at 0 0) (size 0.8mm) (drill 0.4))"): "'0.8mm' in (size 0.8mm), where it",
    BOARD.format("(gr_text a (at 0,5 1) (layer F.Cu))"): "'0,5' in (at 0,5 1), where it expects a",
    BOARD.format("(gr_text a (at 1) (layer F.Cu))"): "(at 1), where a number is missing",
    PLACED.format("").replace("(at 0 0)", "(at 5 5 90 180)"): "'180' in (at 5 5 ...)",
    BOARD.format("(gr_poly (pts (xy 0 0) (xy 1 1 1)) (layer F.Cu))"): "'1' in (xy 1 1 ...)",
    BOARD.format(
        "(via (at １ ２) (size 1) (drill 0.5))"
    ): "'１' in (at １ ２), where it expects a n",
    BOARD.replace(COPPER, COPPER + '(Mask "F.Mask" user)').format(
        ""
    ): "number for the layer F.Mask",
    BOARD.format("(setup (pad_to_mask_clearance none))"): "'none' in (pad_to_mask_clearance none)",
    BOARD.format("(setup (grid 1.27))"): "the (grid ...) form in (setup ...)",
    BOARD.format("(setup (pcbplotparams (mirror off)))"): "'off' in (mirror off), where it expects",
    BOARD.replace(COPPER, "").format(""): "has 0 of copper at its start",
    BOARD.replace(COPPER, '(0 "F.Cu" signal)').format(""): "has 1 of copper at its start",
    BOARD.replace(COPPER, '(5 "F.SilkS" user)' + COPPER).format(""): "has 0 of copper at its start",
    BOARD.replace(COPPER, COPPER + '(5 "F.Silkscreen" user)').format(""): "'F.Silkscreen'",
    BOARD.format("(segment (start 0 0) (end 1 x))"): "'x' in (end 1 x), where it expects a number",
    BOARD.format("(gr_line (end 1 1) (start 0 0))"): "to start with (start ...) and (end ...)",
    BOARD.format("(via (at 0 y) (size 1) (drill 0.5))"): "'y' in (at 0 y), where it expects a num",
    BOARD.format(
        '(via (at 0 0) (size "1") (drill 0.5))'
    ): "'1' in (size \"1\"), where it expects 1 without",
    BOARD.format("(via (at 0 0) (drill wide))"): "'wide' in (drill wide), where it expects a n",
    PLACED.format("(attr smt)"): "'smt' in (attr smt), where it expects through_hole, smd,",
    BOARD.format("(wire (pts (xy 0 0) (xy 5 0)))"): "(wire ...) form in (kicad_pcb ...)",
    BOARD.format('(symbol "R1")'): "(symbol ...) form in (kicad_pcb ...)",
    BOARD.format("; the outline"): "';' in (kicad_pcb ; the ...)",
    PLACED.format("(symbol_name A)"): '(symbol_name ...) form in (footprint "A:F" ...)',
    PLACED.format(PAD.format('"1" smd round')): "'round' in (pad \"1\" smd ...)",
    BOARD.replace("20241229", "20991231").format(""): "newer than this version of kt knows",
}


@pytest.mark.parametrize("text", READABLE_BOARDS)
def test_a_board_that_kicad_opens_is_accepted(text):
    check_board(text)


@pytest.mark.parametrize(("text", "reason"), UNREADABLE_BOARDS.items())
def test_a_board_that_kicad_cannot_open_is_refused_with_the_reason(text, reason):
    with pytest.raises(SExprError, match=re.escape(reason)):
        check_board(text)


def _load(library):
    check_symbols(library)
    for definition in symbol_definitions(library).values():
        check_part(definition.block)


@pytest.mark.parametrize("text", READABLE)
def test_a_library_file_that_kicad_loads_is_accepted(text):
    read_module(text) if text.startswith("(footprint") else _load(text)


@pytest.mark.parametrize(("symbol", "reason"), UNREADABLE_VALUES.items())
def test_a_symbol_alone_is_refused_for_the_same_reason_as_its_library(symbol, reason):
    with pytest.raises(SExprError, match=re.escape(reason)):
        check_part(symbol)


def test_the_line_of_a_stray_word_is_its_own():
    with pytest.raises(SExprError, match=r"^line 3: KiCad can't read ';' in \(kicad_sch ; power"):
        check_sheet(SHEET.format("", "\n\n; power"))


def test_a_pin_without_a_name_on_a_sheet_is_fine_in_kicad_11():
    unnamed = CHILD.format("Sheetname", "Sheetfile")[:-1] + ' (pin "" input (at 0 0 0)))'
    check_sheet(SHEET.format("", unnamed))


def test_a_very_long_word_is_cut_short():
    with pytest.raises(SExprError) as error:
        check_sheet(SHEET.format("", "x" * 9999))
    assert len(str(error.value)) < 200


def test_fields_of_a_sheet_had_other_names_before_kicad_6():
    old = SHEET.replace("20250114", "20200310").format("", CHILD.format("Name", "File"))
    check_sheet(old)


def test_the_line_of_the_mistake_is_given():
    sheet = SHEET.format("", "\n(junction (at 1 1))\n(junction\n(at 0 left))")
    with pytest.raises(SExprError, match=r"^line 4: KiCad can't read 'left' in \(at 0 left\), "):
        check_sheet(sheet)


@pytest.mark.parametrize(
    "table",
    [
        _SYMBOLS_AND_SHEETS,
        _FOOTPRINTS_AND_BOARDS,
        _FOOTPRINTS_AND_BOARDS_BEFORE_KICAD_6,
        _OLD_BOARDS_WITH_NEW_FOOTPRINTS,
    ],
)
def test_every_rule_in_the_tables_is_complete_and_used(table):
    rules = _rules(table)
    assert all(rule.slots is not None for rule in rules.values())
    used = {id(form) for rule in rules.values() for form in rule.forms.values()}
    unused = {name for name, rule in rules.items() if id(rule) not in used}
    assert unused <= {"kicad_symbol_lib", "kicad_sch", "kicad_pcb", "kicad_footprint_lib"}


@pytest.mark.parametrize(("text", "reason"), UNREADABLE.items())
def test_a_library_file_that_kicad_refuses_is_refused_with_the_reason(text, reason):
    with pytest.raises(SExprError, match=re.escape(reason)):
        read_module(text) if text.startswith("(footprint") else _load(text)


@pytest.mark.parametrize("text", READABLE_SHEETS)
def test_a_sheet_that_kicad_opens_is_accepted(text):
    check_sheet(text)


@pytest.mark.parametrize(("text", "reason"), UNREADABLE_SHEETS.items())
def test_a_sheet_that_kicad_cannot_open_is_refused_with_the_reason(text, reason):
    with pytest.raises(SExprError, match=re.escape(reason)):
        check_sheet(text)


def test_what_a_newer_format_allows_is_not_known():
    form = '(net 1 "GND")'
    check_sheet(SHEET.format("", form).replace("(version 20", "(version 21", 1))


def test_an_extruded_body_needs_kicad_11_whatever_version_the_file_gives():
    _footprint, version = read_module(FOOTPRINT.format("(model (type extruded))"))
    assert kicad_needed(version, BOARD_VERSIONS) == 11


@pytest.mark.parametrize(
    ("block", "boundary"),
    [
        (OVERBAR, 20210606),
        (WIDE_ARC, 20230122),
        (BLANK, 20250318),
        (ALTERNATE, 20250827),
        (BOLD, 20260826),
    ],
)
def test_a_rule_applies_only_across_its_own_boundary(block, boundary):
    assert changed_reading(block, boundary - 1, boundary) is not None
    assert changed_reading(block, boundary, 20261130) is None
    assert changed_reading(block, 20200101, boundary - 1) is None


@pytest.mark.parametrize(
    "block",
    [
        '(symbol "CONN_1_2" (property "Value" "x"))',
        ALTERNATE.replace('(symbol "A" ', '(symbol "A" (body_styles demorgan) ', 1),
        NARROW_ARC,
        BOLD.replace("(thickness 0.2) ", ""),
    ],
)
def test_ordinary_symbols_keep_their_meaning_in_every_known_format(block):
    assert changed_reading(block, 20220101, 20261130) is None


def test_a_format_newer_than_kt_knows_is_never_assumed_to_be_harmless():
    assert "doesn't know" in (changed_reading('(symbol "A")', 20261130, 20270101) or "")
    assert changed_reading('(symbol "A")', 20270101, 20270101) is None


def test_pin_maps_and_symbol_variants_are_recognized_but_not_mentions_of_them():
    assert unsupported_feature('(symbol "A" (pin_maps (pin_map "x")))')
    assert unsupported_feature('(kicad_sch (version 20250114) (symbol (pin_map_override "x")))')
    assert unsupported_feature(
        '(kicad_sch (version 20250114) (symbol (variant (symbol_override "L:B"))))'
    )
    assert unsupported_feature('(symbol "A" (property "Note" "(pin_maps)"))') is None


@pytest.mark.parametrize(
    ("schematic", "library"),
    [
        (20211123, 20211014),
        (20230121, 20220914),
        (20231120, 20231120),
        (20250114, 20241209),
        (20260306, 20251024),
        (20261130, 20261130),
        (20240602, 20240602),
        (0, 20251024),
    ],
)
def test_a_symbol_from_a_sheet_gets_the_library_format_of_the_same_kicad(schematic, library):
    assert library_version_for(schematic) == library
    if schematic:
        assert not [rule.detail for rule in _RULES if library < rule.version <= schematic]

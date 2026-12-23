import gc
import re
import time
from pathlib import Path

import pytest

from kicad_terrarium.core import sexpr
from kicad_terrarium.core.discover import placed_symbols, reassign_footprints
from kicad_terrarium.core.repoint import repoint_libraries
from kicad_terrarium.core.sexpr import (
    UNREAD,
    SExprError,
    _RecentDocuments,
    apply_replacements,
    parse,
    quote,
)

REFORMATTED = """(kicad_sch (lib_symbols (symbol "Foo:A" (pin (number "1"))))
  (symbol (lib_id "Foo:A") (property "Reference" "U1")
    (property "Value" "Widget (custom)") (property "Footprint" "")))"""


def test_structural_discovery_does_not_depend_on_tabs_or_newlines():
    symbols = placed_symbols(REFORMATTED)
    assert len(symbols) == 1
    assert symbols[0].reference == "U1"
    assert str(symbols[0].symbol_id) == "Foo:A"


def test_exact_span_footprint_edit_preserves_unrelated_text():
    output, applied = reassign_footprints(
        REFORMATTED,
        lambda item: "Package:One" if not item.footprint else None,
    )
    assert applied == [("U1", "Package:One")]
    assert '(property "Value" "Widget (custom)")' in output
    assert output.count("Package:One") == 1


def test_repoint_never_changes_descriptions_or_values():
    text = """(kicad_sch
      (lib_symbols (symbol "old:A" (property "Description" "old:do not edit")))
      (symbol (lib_id "old:A") (property "Value" "old:A")))"""
    output = repoint_libraries(text, {"old": "new"})
    assert '(symbol "new:A"' in output
    assert '(lib_id "new:A")' in output
    assert '"old:do not edit"' in output
    assert '(property "Value" "old:A")' in output


def test_children_belong_to_their_own_parent():
    root = parse('(root (one (value "a")) (two (value "b")))', "root")
    assert root.first("one").value_of("value") == "a"
    assert [node.head for node in root.walk()] == ["root", "one", "value", "two", "value"]


def test_quoted_and_bare_values_read_the_same_and_keep_their_place():
    text = '( root yes "a b" (child deep) 1.5)'
    root = parse(text, "root")
    assert [word.text for word in root.words] == ["yes", "a b", "1.5"]
    assert [text[word.start : word.end] for word in root.words] == ["yes", '"a b"', "1.5"]
    assert root.value_of("child") == "deep"
    assert root.value_of("other") is None and root.text(9) is None and root.word(9) is None


@pytest.mark.parametrize(
    ("written", "meaning"),
    [
        (r"line\n\"quoted\"", 'line\n"quoted"'),
        (r"C:\\parts", r"C:\parts"),
        (r"\x41\102\t", "AB\t"),
        (r"\q", r"\q"),
        ("(pad 1) ; # fine", "(pad 1) ; # fine"),
    ],
)
def test_escapes_mean_what_they_mean_to_kicad(written, meaning):
    assert parse(f'(root "{written}")').text() == meaning
    assert parse(f"(root {quote(meaning)})").text() == meaning


def test_the_bracket_kicad_9_leaves_out_of_teardrop_settings_is_understood():
    text = "(pad (teardrops (curved_edges no)filter_ratio 0.9) (enabled yes)) (die_length 1))"
    pad = parse(text)
    assert [child.head for child in pad.children] == ["teardrops", "die_length"]
    settings = pad.children[0]
    assert [child.head for child in settings.children] == [
        "curved_edges",
        "filter_ratio",
        "enabled",
    ]
    assert settings.value_of("filter_ratio") == "0.9"
    assert (
        parse(text.replace(")filter", ")(filter")).first("teardrops").value_of("enabled") == "yes"
    )


def test_comment_lines_are_skipped_without_moving_anything():
    text = '(root\n  # (old "x\n  (new "# kept")\n)'
    root = parse(text)
    assert [child.head for child in root.children] == ["new"]
    new = root.children[0]
    assert text[new.start : new.end] == '(new "# kept")'


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('(root "unterminated)', "unterminated quoted string on line 1"),
        ('(root\n "two\nlines")', "unterminated quoted string on line 2"),
        ("(root\n (open)", "starts on line 1"),
        ("(root))", "unexpected"),
        ("(a)(b)", "expected one root form, found 2"),
        ("junk (a)", "unexpected text on line 1"),
        ("", "empty"),
        ("\ufeff(root)", "byte-order mark"),
        ("version https://git-lfs.github.com/spec/v1\noid sha256:0", "git lfs pull"),
    ],
)
def test_a_document_kicad_cannot_read_is_rejected_with_the_reason(text, message):
    with pytest.raises(SExprError, match=re.escape(message)):
        parse(text)


def test_forms_nothing_looks_at_are_passed_over_without_moving_the_rest():
    text = '(root (layer "F.Cu") (xy 1 2)(at)(net 3\n "GND" ) (xyz 1) (kept (uuid "a") "b"))'
    root = parse(text)
    assert [child.head for child in root.children] == ["xyz", "kept"]
    kept = root.children[1]
    assert text[kept.start : kept.end] == '(kept (uuid "a") "b")' and kept.text() == "b"


def test_a_passed_over_form_with_something_inside_is_still_read():
    root = parse('(root (at 1 (model "a")) (layer "say \\"hi\\"") (size (x 1) 2))')
    assert root.children[0].value_of("model") == "a"
    assert root.children[1].text() == 'say "hi"'
    assert root.children[2].value_of("x") == "1"


@pytest.mark.parametrize("filler", ["x" * 5000, " " * 5000, '"" ' * 2000, 'x "y"' * 1000])
def test_an_odd_form_does_not_make_reading_slow(filler):
    started = time.perf_counter()
    parse(f"(root (layer {filler}(b)))")
    with pytest.raises(SExprError):
        parse(f"(root (layer {filler}")
    assert time.perf_counter() - started < 1


def test_no_code_looks_for_a_form_that_is_passed_over():
    source = Path(sexpr.__file__).parents[1]
    texts = {
        str(path.relative_to(source)): path.read_text(encoding="utf-8")
        for path in source.rglob("*.py")
    }
    reads_everything = {path for path, text in texts.items() if "everything=True" in text}
    names = ("fingerprints", "pads", "placement", "recover", "sexpr", "sketch_symbol")
    assert reads_everything == {f"core/{name}.py" for name in names}
    used = {
        (path, name)
        for path in texts.keys() - reads_everything
        for name in UNREAD
        if f'"{name}"' in texts[path]
    }
    assert used == set()


def test_reading_leaves_the_garbage_collector_as_it_was():
    assert gc.isenabled()
    with pytest.raises(SExprError):
        parse("(broken by this test")
    assert gc.isenabled()
    gc.disable()
    try:
        parse("(fine in this test)")
        assert not gc.isenabled()
    finally:
        gc.enable()


def test_the_root_form_has_to_be_the_expected_one():
    with pytest.raises(SExprError, match="expected a wanted file, found \\(actual"):
        parse("(actual)", "wanted")


def test_replacements_may_touch_but_not_overlap():
    with pytest.raises(ValueError, match="overlapping"):
        apply_replacements("abcdef", [(1, 4, "x"), (3, 5, "y")])
    assert apply_replacements("abcdef", [(4, 5, "Y"), (1, 2, "X"), (2, 2, "+")]) == "aX+cdYf"


def test_only_recent_documents_are_remembered_up_to_a_total_size():
    recent = _RecentDocuments(limit=30)
    board = recent.read("(board 1234567890 1234567890)")
    for name in ("first", "second", "third"):
        latest = recent.read(f"({name} 1234567890)")
    assert list(recent.roots) == ["(board 1234567890 1234567890)", "(third 1234567890)"]
    assert recent.read("(third 1234567890)") is latest
    assert recent.read("(board 1234567890 1234567890)") is board
    recent.clear()
    assert recent.size == 0 and not recent.roots


def test_the_last_document_is_remembered_however_large_it_is():
    recent = _RecentDocuments(limit=1)
    board, sheet = recent.read("(board 1234567890)"), recent.read("(sheet 12345)")
    assert recent.read("(sheet 12345)") is sheet and recent.read("(board 1234567890)") is board
    recent.read("(other)")
    assert list(recent.roots) == ["(board 1234567890)", "(other)"]

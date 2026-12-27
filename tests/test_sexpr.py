import gc
import re
import time
from pathlib import Path

import pytest

from kicad_terrarium.core import sexpr
from kicad_terrarium.core.sexpr import (
    UNREAD,
    SExprError,
    _RecentDocuments,
    apply_replacements,
    outline,
    parse,
    quote,
)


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
        ("junk (a)", "doesn't start with '('"),
        (") (a)", "doesn't start with '('"),
        ("", "empty"),
        ("\ufeff(root)", "byte-order mark"),
        ("version https://git-lfs.github.com/spec/v1\noid sha256:0", "git lfs pull"),
    ],
)
def test_a_document_kicad_cannot_read_is_rejected_with_the_reason(text, message):
    with pytest.raises(SExprError, match=re.escape(message)):
        parse(text)


@pytest.mark.parametrize("rest", [")", "(b)", 'junk "', "\n(net 1) )"])
def test_what_comes_after_the_end_is_ignored_as_in_kicad(rest):
    root = parse(f"(root (kept)){rest}")
    assert root.end == len("(root (kept))")
    assert [child.head for child in root.children] == ["kept"]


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


def _spans(node):
    return [(child.head, child.start, child.end) for child in node.children]


def test_an_outline_names_every_form_and_only_opens_some():
    text = """(root (version 5)
        (symbol "A (1" b (pin in (name "(\\"" (font (size 1 1)))) (at 0 0) (symbols "B" (x)) (empty)
            # (a comment
            (symbol "A_1_1" (xy 1 2) (pin\t"1")))(tail"x"))"""
    root, full = outline(text, "root", frozenset({"symbol"})), parse(text, everything=True)
    [symbol], [same] = root.all("symbol"), full.all("symbol")
    assert _spans(root) == _spans(full) and _spans(symbol) == _spans(same)
    assert [word.text for word in symbol.words] == ["A (1", "b"]
    [unit] = symbol.all("symbol")
    assert unit.text() == "A_1_1" and [child.head for child in unit.children] == ["xy", "pin"]
    closed = [*root.all("version", "tail"), *symbol.all("pin", "at", "symbols", "empty")]
    assert len(closed) == 6 and not any(node.words or node.children for node in closed)


@pytest.mark.parametrize(
    "text",
    [
        '(root (pin (name "a" (b 1)) (symbol "A"))',
        '(root (pin (name "a) (b 1)) (symbol "A"))',
        '(root (pin (name "a\nb")))',
        "(root (pin))) (pin",
        '(other (symbol "A"))',
        "(other)",
        "root",
        "",
    ],
)
def test_an_outline_fails_like_the_whole_tree(text):
    def result(read):
        try:
            return _spans(read())
        except SExprError as error:
            return str(error)

    whole = result(lambda: parse(text, "root", everything=True))
    assert result(lambda: outline(text, "root", frozenset({"symbol"}))) == whole


def test_a_form_that_goes_very_deep_is_still_read_in_an_outline():
    deep = "(a " * 40 + "(end 1)" + ")" * 40
    root = outline(f"(root {deep} (b 2))", "root", frozenset())
    assert [child.head for child in root.children] == ["a", "b"]
    assert {node.head for node in root.walk()} >= {"root", "a", "b"}


@pytest.mark.parametrize("missing", ["", ")", "))))"])
def test_a_damaged_form_does_not_make_an_outline_slow(missing):
    pin = '(pin in line (at 0 0 0) (name "x" (effects (font (size 1 1)))))'
    started = time.perf_counter()
    broken = pin.removesuffix(missing) if missing else pin
    with pytest.raises(SExprError):
        outline(f"(root {pin * 3000}{broken}{pin * 3000}", "root", frozenset())
    with pytest.raises(SExprError):
        outline(f"(root {broken * 3000}", "root", frozenset())
    assert time.perf_counter() - started < 1


def test_no_code_looks_for_a_form_that_is_passed_over():
    source = Path(sexpr.__file__).parents[1]
    texts = {
        path.relative_to(source).as_posix(): path.read_text(encoding="utf-8")
        for path in source.rglob("*.py")
    }
    reads_everything = {path for path, text in texts.items() if "everything=True" in text}
    names = "diodes discover fingerprints formats marks pads parity placement recover".split()
    names.append("sketch_symbol")
    assert reads_everything == {f"core/{name}.py" for name in names}
    used = {
        (path, name)
        for path in texts.keys()
        - reads_everything
        - {f"core/{name}.py" for name in ("sexpr", "netlist", "report")}
        for name in UNREAD
        if f'"{name}"' in texts[path]
    }
    in_a_project_file = ("core/project.py", "uuid")
    assert used == {in_a_project_file}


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

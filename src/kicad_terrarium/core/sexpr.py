"""A tree of KiCad's S-expressions that never writes a file back.

Every node and value knows where it sits in the source text. Terrarium edits
those spans and leaves the rest of the document alone, so unknown and future
fields stay exactly as KiCad wrote them.

The rules match KiCad's own reader, ``dsnlexer.cpp``: a value means the same with
or without quotes, a line that starts with ``#`` is a comment, and a quoted
string can't continue on the next line. KiCad 9 saves teardrop settings as
``(curved_edges no)filter_ratio 0.9)``, without the opening bracket, so that one
word opens a form by itself.

Large boards are mostly coordinates and identifiers that Terrarium never looks
at. Forms named in ``UNREAD`` are checked and passed over, so they are in the
text but not in the tree. A small file can be read with ``everything`` instead.
"""

from __future__ import annotations

import gc
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import NamedTuple

Replacement = tuple[int, int, str]

_COMMENT = re.compile(r"^[ \t]*#[^\n]*", re.MULTILINE)
UNREAD = ("xy", "uuid", "layer", "width", "net", "at", "size")


def simple_forms(*heads: str) -> str:
    """A pattern for the forms with these heads that have nothing but values in them."""
    return (
        rf"\((?:{'|'.join(heads)})"
        r'(?:[ \t\r\n]+[^ \t\r\n\0()"]+|[ \t\r\n]*"[^"\\\n]*")*[ \t\r\n]*\)'
    )


_ANY_TOKEN = r'"(?:[^"\\\n]|\\.)*"|[()]|[^ \t\r\n\0()"]+|"'
_TOKEN = re.compile(f"{simple_forms(*UNREAD)}|{_ANY_TOKEN}")
_EVERY_TOKEN = re.compile(_ANY_TOKEN)
_ESCAPE = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|[0-7]{1,3}|.)", re.DOTALL)
_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}
_LFS_HEADER = "version https://git-lfs.github.com/spec/"
_REMEMBERED_CHARACTERS = 40_000_000


class SExprError(ValueError):
    """Malformed S-expression input."""


class Word(NamedTuple):
    """One value, with escapes resolved in ``text``.

    Quotes only matter for KiCad's own keywords, which are never quoted.
    """

    text: str
    start: int
    end: int
    quoted: bool

    def replaced_by(self, value: str) -> Replacement:
        return self.start, self.end, quote(value)


class Node:
    """One ``(head value ... (child ...))`` form and its place in the source."""

    __slots__ = ("children", "end", "head", "start", "words")

    def __init__(self, start: int) -> None:
        self.head = ""
        self.start = start
        self.end = start
        self.words: list[Word] = []
        self.children: list[Node] = []

    def all(self, *heads: str) -> list[Node]:
        """Direct children with one of these heads, in source order."""
        return [child for child in self.children if child.head in heads]

    def first(self, head: str) -> Node | None:
        return next((child for child in self.children if child.head == head), None)

    def word(self, index: int = 0) -> Word | None:
        """A value by position, not counting the head."""
        return self.words[index] if index < len(self.words) else None

    def text(self, index: int = 0) -> str | None:
        return self.words[index].text if index < len(self.words) else None

    def value_of(self, head: str) -> str | None:
        """The first value of the first child with this head."""
        child = self.first(head)
        return child.text() if child is not None else None

    def walk(self) -> Iterator[Node]:
        """This node and everything inside it, in source order."""
        pending = [self]
        while pending:
            node = pending.pop()
            yield node
            pending.extend(reversed(node.children))


def _unescape(raw: str) -> str:
    def resolve(match: re.Match[str]) -> str:
        code = match.group(1)
        if code[0] == "x" and len(code) > 1:
            return chr(int(code[1:], 16))
        if code[0] in "01234567":
            return chr(int(code, 8) & 0xFF)
        return _ESCAPES.get(code, code if code in '"\\' else "\\" + code)

    return _ESCAPE.sub(resolve, raw)


@contextmanager
def _collector_paused() -> Iterator[None]:
    """A large board is millions of objects, none of them garbage while it is read."""
    running = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if running:
            gc.enable()


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def read_forms(text: str, *, everything: bool = False) -> list[Node]:
    """Every top-level form in the text."""
    source = _COMMENT.sub(lambda match: " " * len(match[0]), text) if "#" in text else text
    roots: list[Node] = []
    stack: list[Node] = []
    node: Node | None = None
    expect_head = False
    for match in (_EVERY_TOKEN if everything else _TOKEN).finditer(source):
        token = match[0]
        first = token[0]
        if first == "(" and token != "(":
            if node is None:
                roots.append(Node(match.start()))
            expect_head = False
        elif first == "(":
            opened = Node(match.start())
            if node is None:
                roots.append(opened)
            else:
                node.children.append(opened)
                stack.append(node)
            node = opened
            expect_head = True
        elif first == ")":
            if node is None:
                raise SExprError(f"unexpected ')' on line {_line(text, match.start())}")
            node.end = match.end()
            node = stack.pop() if stack else None
            expect_head = False
        elif node is None:
            raise SExprError(f"unexpected text on line {_line(text, match.start())}")
        elif first == '"':
            if len(token) == 1:
                raise SExprError(f"unterminated quoted string on line {_line(text, match.start())}")
            expect_head = False
            value = token[1:-1]
            if "\\" in value:
                value = _unescape(value)
            node.words.append(Word(value, match.start(), match.end(), True))
        elif expect_head:
            node.head = token
            expect_head = False
        elif token == "filter_ratio" and node.head == "teardrops":
            unopened = Node(match.start())
            unopened.head = token
            node.children.append(unopened)
            stack.append(node)
            node = unopened
        else:
            node.words.append(Word(token, match.start(), match.end(), False))
    if node is not None:
        raise SExprError(f"unclosed form that starts on line {_line(text, node.start)}")
    return roots


def _read_document(text: str, *, everything: bool = False) -> Node:
    if text.startswith(_LFS_HEADER):
        raise SExprError("this is a Git LFS placeholder, not the file itself; run 'git lfs pull'")
    if not text.strip():
        raise SExprError("the file is empty")
    if text.startswith("\ufeff"):
        raise SExprError("it starts with a byte-order mark, which KiCad can't read")
    roots = read_forms(text, everything=everything)
    if len(roots) != 1:
        raise SExprError(f"expected one root form, found {len(roots)}")
    return roots[0]


class _RecentDocuments:
    """Documents read lately, up to a total size, because commands reread them often.

    The last one always stays. So does the largest, which doesn't count: it is usually the
    board, and takes the longest to read again.
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.size = 0
        self.roots: dict[str, Node] = {}

    def read(self, text: str) -> Node:
        root = self.roots.pop(text, None)
        if root is None:
            with _collector_paused():
                root = _read_document(text)
            self.size += len(text)
        self.roots[text] = root
        if self.size > self.limit:
            self._make_room()
        return root

    def _make_room(self) -> None:
        largest = max(self.roots, key=len)
        *older, _last = self.roots
        for text in older:
            if text is not largest and self.size - len(largest) > self.limit:
                del self.roots[text]
                self.size -= len(text)

    def clear(self) -> None:
        self.size = 0
        self.roots.clear()


_recent = _RecentDocuments(_REMEMBERED_CHARACTERS)


def parse(text: str, *heads: str, everything: bool = False) -> Node:
    """The document's only root form, which must have one of ``heads`` if given.

    Results are shared between callers, so treat every node as read-only. With
    ``everything`` the tree also has the forms in ``UNREAD``, and isn't remembered.
    """
    root = _read_document(text, everything=True) if everything else _recent.read(text)
    if heads and root.head not in heads:
        raise SExprError(f"expected a {' or '.join(heads)} file, found ({root.head} ...)")
    return root


def forget_parsed() -> None:
    """Free the documents that ``parse`` remembers."""
    _recent.clear()


def quote(value: str) -> str:
    """A value as a quoted string that KiCad reads back unchanged."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped.replace("\n", "\\n").replace("\r", "\\r") + '"'


def apply_replacements(text: str, replacements: list[Replacement]) -> str:
    """Replace source spans, which must not overlap."""
    pieces: list[str] = []
    position = 0
    for start, end, replacement in sorted(replacements, key=lambda item: item[:2]):
        if start < position:
            raise ValueError("overlapping replacements")
        pieces += (text[position:start], replacement)
        position = end
    pieces.append(text[position:])
    return "".join(pieces)

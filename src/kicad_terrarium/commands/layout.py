"""How a result looks: a headline, lists that share one left edge, and what to do next."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from kicad_terrarium.presentation import GOOD

Rows = Mapping[str, str] | Iterable[tuple[str, str]]
MARGIN, INDENT, LABEL, WIDEST = 2, 2, 15, 100
_GAP, _NARROW = 3, 28


def _shown(words: str) -> str:
    """The words without characters that would move the cursor or change colors."""
    return "".join(char if char.isprintable() else "?" for char in words)


class Layout:
    """A result that is collected line by line and printed at once.

    At a terminal, long lines go on below their own start. In a file they stay whole.
    """

    def __init__(self, console: Console) -> None:
        self.console = console
        self.lines: list[Text] = []
        self.width = None if console.soft_wrap else min(console.width, WIDEST) - 2 * MARGIN

    def headline(self, name: str, verdict: str, style: str = "") -> None:
        words = Text.assemble((_shown(name), "bold"), " ", (_shown(verdict), style))
        self.lines += self._wrapped(words)
        self.gap()

    def gap(self) -> None:
        """One blank line, however often it is asked for."""
        if self.lines and self.lines[-1]:
            self.lines.append(Text())

    def title(self, words: str, note: str = "", style: str = "bold") -> None:
        self.gap()
        told = Text.assemble((_shown(words), style), (note and f"  {note}", "dim"))
        self.lines += self._wrapped(told)

    def text(self, words: str, style: str = "", indent: int = 0) -> None:
        for line in self._wrapped(Text(_shown(words), style), indent):
            self.lines.append(Text.assemble(" " * indent, line))

    def entry(self, words: str) -> None:
        """One of several texts below a title. Its other lines go in further than its first."""
        first, *others = self._wrapped(Text(_shown(words)), 2 * INDENT)
        self.lines.append(Text.assemble(" " * INDENT, first))
        self.lines += [Text.assemble(" " * 2 * INDENT, line) for line in others]

    def rows(self, rows: Rows, *, label: str = "", value: str = "", indent: int = 0) -> None:
        """A list with a label before each entry. The entries start in the same column."""
        pairs = list(rows.items()) if isinstance(rows, Mapping) else list(rows)
        widest = max((cell_len(name) for name, _words in pairs), default=0)
        edge = max(LABEL, indent + widest + _GAP)
        for name, words in pairs:
            start = Text.assemble(" " * indent, (_shown(name), label))
            if self.width is not None and self.width - edge < _NARROW:
                self.lines.append(start)
                self.text(words, value, indent + INDENT)
                continue
            first, *others = self._wrapped(Text(_shown(words), value), edge)
            self.lines.append(Text.assemble(start, " " * (edge - start.cell_len), first))
            self.lines += [Text.assemble(" " * edge, line) for line in others]

    def bar(self, name: str, number: int, bar: str, widest: int) -> None:
        """A name with a number and a line of that length."""
        start = Text.assemble(_shown(name), " " * max(0, widest - cell_len(name)), f"{number:>6}  ")
        room = 0 if self.width is None else max(0, self.width - start.cell_len)
        drawn = bar if self.width is None or len(bar) <= room else bar[:room]
        self.lines.append(Text.assemble(start, (drawn, GOOD)))

    def steps(self, steps: Mapping[str, str]) -> None:
        """The commands that help now."""
        if steps:
            self.gap()
            self.rows(steps, label=GOOD, value="dim")

    def show(self, *, framed: bool = True) -> None:
        """Print it all, with a blank line before and after unless it is only a remark."""
        for line in self.framed() if framed else self.framed()[1:-1]:
            self.console.print(line)

    def framed(self) -> list[Text]:
        """The lines as they stand at a terminal, with a margin and a blank line around them."""
        while self.lines and not self.lines[-1]:
            self.lines.pop()
        margin = " " * MARGIN
        return [
            Text(),
            *(Text.assemble(margin, line) if line else line for line in self.lines),
            Text(),
        ]

    def _wrapped(self, text: Text, indent: int = 0) -> list[Text]:
        if self.width is None or not text:
            text.rstrip()
            return [text]
        lines = list(text.wrap(self.console, max(8, self.width - indent)))
        for line in lines:
            line.rstrip()
        return lines

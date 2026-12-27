"""Navigation model for the interactive menu.

A pure state machine, so the menu's logic is testable without a terminal:
the curses layer only renders the current Screen and feeds key presses into
these transitions. An Item's `action` is whatever happens when it is picked.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from kicad_terrarium.core.library import SymbolSource

Action = Callable[[], None]


@dataclass
class Item:
    """A menu row: a submenu (``children``) or a leaf that carries an action.

    ``note`` is said quietly beside the label. ``part`` is the symbol the row is about.
    """

    label: str
    children: list[Item] | None = None
    action: Action | None = None
    note: str = ""
    part: SymbolSource | None = None


@dataclass
class Screen:
    title: str
    items: list[Item]
    cursor: int = 0
    query: str | None = None


class Browser:
    """A stack of screens with cursor movement, drill-in, search, and back."""

    def __init__(self, root: Screen) -> None:
        self.stack: list[Screen] = [root]

    @property
    def screen(self) -> Screen:
        return self.stack[-1]

    @property
    def selected(self) -> Item | None:
        return self.screen.items[self.screen.cursor] if self.screen.items else None

    @property
    def trail(self) -> list[str]:
        """The way from the first screen to this one."""
        return [screen.title for screen in self.stack[1:]]

    def move(self, delta: int) -> None:
        """Move the cursor, wrapping at both ends (empty screens no-op)."""
        count = len(self.screen.items)
        if count:
            self.screen.cursor = (self.screen.cursor + delta) % count

    def back(self) -> bool:
        """Pop to the parent screen; False if already at the root."""
        if len(self.stack) > 1:
            self.stack.pop()
            return True
        return False

    def open(self) -> bool:
        """Open the selected submenu; False if the row is something to do instead."""
        item = self.selected
        if item is None or item.children is None:
            return False
        self.stack.append(Screen(item.label, item.children))
        return True

    def enter(self) -> Action | None:
        """Open the selected submenu (returns None), or return a leaf's action."""
        item = self.selected
        return None if item is None or self.open() else item.action

    def search(self, query: str) -> None:
        """Show what matches. A query that is still being typed stays on one screen."""
        found = search_items(self.stack[0].items, query)
        if self.screen.query is not None:
            self.stack.pop()
        self.stack.append(Screen("search", found, query=query))


def _distance(name: str, words: list[str]) -> int:
    """0 if the name is one of the words, then 1 if it begins with one, 2 if it has one, else 3."""
    if name in words:
        return 0
    if name.startswith(tuple(words)):
        return 1
    return 2 if any(word in name for word in words) else 3


def search_items(items: list[Item], query: str) -> list[Item]:
    """Every matching part with its place as the note, such as ``analog/amplifiers``.

    A part is one row, whatever can be done with it. All words have to occur in its
    name or its place, and the closest names come first.
    """
    words = query.casefold().split()
    if not words:
        return []
    found: list[Item] = []

    def visit(rows: list[Item], trail: tuple[str, ...]) -> None:
        for item in rows:
            if item.children is not None and item.part is None:
                visit(item.children, (*trail, item.label))
                continue
            place = "/".join([*trail[1:], *([item.note] if item.note else [])])
            if all(word in item.label.casefold() or word in place.casefold() for word in words):
                found.append(Item(item.label, item.children, item.action, place, item.part))

    visit(items, ())
    return sorted(found, key=lambda item: _distance(item.label.casefold(), words))

import pytest
from rich.color import Color

from kicad_terrarium.core.config import Theme
from kicad_terrarium.presentation import (
    ATTENTION,
    GOOD,
    WRONG,
    ColorMode,
    counted,
    detect_theme,
    make_console,
)


def _brightness(color: Color) -> float:
    """Relative luminance, as the web's rules for readable text count it."""
    parts = (part / 255 for part in color.get_truecolor())
    red, green, blue = (
        part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


@pytest.mark.parametrize("theme", [Theme.DARK, Theme.LIGHT])
def test_the_theme_that_was_asked_for_wins(monkeypatch, theme):
    monkeypatch.setenv("COLORFGBG", "0;15" if theme is Theme.DARK else "15;0")
    assert detect_theme(theme, make_console(ColorMode.ALWAYS)) is theme


@pytest.mark.parametrize(
    ("theme", "background"),
    [
        (Theme.DARK, "#000000"),
        (Theme.DARK, "#282828"),
        (Theme.LIGHT, "#ffffff"),
        (Theme.LIGHT, "#fbf1c7"),
    ],
)
def test_every_colored_word_can_be_read(theme, background):
    console = make_console(ColorMode.ALWAYS, theme)
    behind = _brightness(Color.parse(background))
    for name in (GOOD, ATTENTION, WRONG, "dim"):
        style = console.get_style(name)
        if style.color is None:
            assert (name, theme) == ("dim", Theme.DARK) and style.dim
            continue
        dark, bright = sorted((behind, _brightness(style.color)))
        assert (bright + 0.05) / (dark + 0.05) >= 4, name


def test_counts_read_naturally():
    assert [counted(n, "library") for n in (0, 1, 2)] == ["0 libraries", "1 library", "2 libraries"]
    assert counted(1, "custom 3D model") == "1 custom 3D model"
    assert counted(3, "error") == "3 errors"


def test_a_shell_that_says_0_columns_still_shows_everything(monkeypatch):
    """On an old console of Windows, Rich leaves one or two columns free."""
    monkeypatch.setenv("COLUMNS", "0")
    monkeypatch.setenv("LINES", "0")
    console = make_console(ColorMode.NEVER)
    assert console.width >= 78
    assert console.height > 0
    monkeypatch.setenv("COLUMNS", "120")
    assert 118 <= make_console(ColorMode.NEVER).width <= 120

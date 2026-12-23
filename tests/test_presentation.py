from kicad_terrarium.core.config import Theme
from kicad_terrarium.presentation import (
    BANNER_LINES,
    DONE,
    PLAN,
    UNCHANGED,
    counted,
    detect_theme,
    outcome,
    render_banner,
    status_line,
)


def test_theme_detection_honors_explicit_and_colorfgbg(monkeypatch):
    monkeypatch.setenv("COLORFGBG", "0;15")
    assert detect_theme(Theme.DARK) is Theme.DARK
    assert detect_theme(Theme.AUTO) is Theme.LIGHT
    monkeypatch.setenv("COLORFGBG", "not-a-number")
    assert detect_theme(Theme.LIGHT) is Theme.LIGHT
    assert detect_theme(Theme.AUTO) is Theme.DARK


def test_the_banner_has_other_colors_on_a_light_background():
    light, dark = render_banner(Theme.LIGHT), render_banner(Theme.DARK)
    assert light.plain == dark.plain == "".join(f"{line}\n" for line in BANNER_LINES)
    assert len({str(span.style) for text in (light, dark) for span in text.spans}) == 12


def test_a_status_says_what_happened():
    assert status_line(DONE, "finished").plain == "done      finished"
    assert outcome(["a.kicad_sym"], dry_run=False) is DONE
    assert outcome(["a.kicad_sym"], dry_run=True) is PLAN
    assert outcome([], dry_run=False) is outcome([], dry_run=True) is UNCHANGED


def test_counts_read_naturally():
    assert [counted(n, "library") for n in (0, 1, 2)] == ["0 libraries", "1 library", "2 libraries"]
    assert counted(1, "custom 3D model") == "1 custom 3D model"
    assert counted(3, "error") == "3 errors"

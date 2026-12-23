from kicad_terrarium.core.config import Theme
from kicad_terrarium.presentation import counted, detect_theme


def test_theme_detection_honors_explicit_and_colorfgbg(monkeypatch):
    monkeypatch.setenv("COLORFGBG", "0;15")
    assert detect_theme(Theme.DARK) is Theme.DARK
    assert detect_theme(Theme.AUTO) is Theme.LIGHT
    monkeypatch.setenv("COLORFGBG", "not-a-number")
    assert detect_theme(Theme.LIGHT) is Theme.LIGHT
    assert detect_theme(Theme.AUTO) is Theme.DARK


def test_counts_read_naturally():
    assert [counted(n, "library") for n in (0, 1, 2)] == ["0 libraries", "1 library", "2 libraries"]
    assert counted(1, "custom 3D model") == "1 custom 3D model"
    assert counted(3, "error") == "3 errors"

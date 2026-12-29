"""A seal copies the parts as they are, so it says first what is wrong with the design."""

import json

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core import audit
from kicad_terrarium.core.audit import AuditReport, mistakes_to_seal
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.verify import verify_project

MISTAKE, QUESTION = "U1: pin 2 of A has no pad on Pads:One", "Seal it anyway? [y/N]:"
runner = CliRunner()


@pytest.fixture
def lamp(workspace):
    """A project with a part from this machine. Its footprint has no pad for the second pin."""
    pins = "".join(f'(pin passive line (number "{number}"))' for number in "12")
    drawn = f'(symbol "A" (property "Value" "x") (symbol "A_1_1" {pins}))'
    library = workspace.library(workspace.machine / "Foo.kicad_sym", drawn)
    workspace.table(("Foo", library, ""))
    _draw_pads(workspace, "1")
    workspace.table(("Pads", workspace.machine / "Pads.pretty", ""), kind="fp")
    cached = drawn.replace('"A"', '"Foo:A"', 1)
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols {cached}) (symbol (lib_id "Foo:A")'
        ' (property "Reference" "U1") (property "Footprint" "Pads:One")))'
    )
    return workspace


def _draw_pads(workspace, names):
    pads = " ".join(f'(pad "{name}" smd rect)' for name in names)
    workspace.footprint(workspace.machine / "Pads.pretty", "One", pads)


def _seal(lamp, *options, typed=None):
    return runner.invoke(app, ["seal", str(lamp.root), *options], input=typed)


@pytest.fixture
def somebody(monkeypatch):
    """At the terminal, who can answer."""
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setattr("kicad_terrarium.commands.seal.can_ask", lambda: True)


def test_enter_leaves_a_design_with_a_mistake_as_it_is(lamp, somebody):
    before = lamp.snapshot()
    shown = _seal(lamp, typed="\n")
    assert shown.exit_code == 1
    for words in ("board has something to fix", MISTAKE, "kt audit ", QUESTION):
        assert words in shown.stdout
    assert "What should" not in shown.stdout
    assert shown.stdout.endswith("Nothing was changed.\n\n")
    assert lamp.snapshot() == before


def test_it_can_be_sealed_all_the_same(lamp, somebody):
    shown = _seal(lamp, typed="y\n\n")
    assert shown.exit_code == 0
    assert shown.stdout.index(QUESTION) < shown.stdout.index("What should the project's")
    assert shown.stdout.count(MISTAKE) == 1
    assert "shows 1 thing to fix" in shown.stdout
    assert verify_project(lamp.root).ok
    assert "fix" not in _seal(lamp, typed="").stdout


def test_nothing_happens_if_nobody_answers(lamp, somebody):
    before = lamp.snapshot()
    shown = _seal(lamp, typed="")
    assert shown.exit_code == 130 and "nothing was changed" in shown.stderr
    assert lamp.snapshot() == before


def test_a_design_without_a_mistake_is_sealed_at_once(lamp, somebody):
    _draw_pads(lamp, "12")
    shown = _seal(lamp, typed="\n")
    assert shown.exit_code == 0
    assert "anyway" not in shown.stdout and "fix" not in shown.stdout


def test_a_script_gets_no_question_but_is_told(lamp):
    before = lamp.snapshot()
    shown = _seal(lamp, "--dry-run")
    assert shown.exit_code == 0 and lamp.snapshot() == before
    assert "shows 1 thing to fix\n" in shown.stdout and "writes it\n" in shown.stdout
    shown = _seal(lamp)
    assert shown.exit_code == 0 and verify_project(lamp.root).ok
    assert "anyway" not in shown.stdout and "shows 1 thing to fix\n" in shown.stdout


def test_the_mistakes_are_in_json_apart_from_what_the_seal_left(lamp):
    data = json.loads(_seal(lamp, "--json").stdout)
    assert data["ok"] and data["problems"] == []
    assert [item["code"] for item in data["audit_problems"]] == ["pin-pad-mismatch"]
    assert json.loads(_seal(lamp, "--json").stdout)["audit_problems"] == []


@pytest.mark.parametrize(
    ("level", "code", "counts"),
    [
        ("error", "swapped-pins", True),
        ("warning", "swapped-pins", False),
        ("error", "edited-kicad-part", False),
        ("error", "external-footprint-library", False),
        ("error", "external-symbol-library", False),
        ("error", "missing-path", False),
    ],
)
def test_what_a_seal_repairs_or_says_itself_is_no_mistake_here(
    lamp, monkeypatch, level, code, counts
):
    found = Diagnostic(level, "words", lamp.root, code)
    monkeypatch.setattr(audit, "audit_project", lambda root: AuditReport([found]))
    assert mistakes_to_seal(lamp.root) == [found] * counts


def test_a_seal_doesnt_need_the_audit(lamp, monkeypatch):
    def stop(root):
        raise ValueError("no idea")

    monkeypatch.setattr(audit, "audit_project", stop)
    assert [item.message for item in mistakes_to_seal(lamp.root)] == ["kt audit stopped: no idea"]
    assert _seal(lamp).exit_code == 0 and verify_project(lamp.root).ok

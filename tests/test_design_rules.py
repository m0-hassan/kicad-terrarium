"""Design rules and component classes can name footprints, whose library seal gives a new name.

A rule that no longer covers its footprints would be silent about it, so it has to follow the
library, or sealing refuses.
"""

import json

import pytest

from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import WorkflowError, plan_seal


def _refused(workspace, message):
    """Sealing raises this message and changes no file."""
    before = workspace.snapshot()
    with pytest.raises(WorkflowError, match=message):
        plan_seal(workspace.root)
    assert workspace.snapshot() == before


def _named_in_rules(workspace, rule):
    source = workspace.machine / "Parts.pretty"
    workspace.footprint(source, "Pad")
    workspace.table(("Parts", source, ""), kind="fp")
    workspace.board.write_text('(kicad_pcb (version 20241229) (footprint "Parts:Pad"))')
    rules = workspace.root.with_suffix(".kicad_dru")
    rules.write_text(f'(version 1)\n(rule "mine" (condition "{rule}"))\n')
    return rules


def _assign_component_class(workspace, kind, condition):
    named = {"component_class": "HOT", "conditions": {kind: {"primary": condition}}}
    settings = {"component_class_settings": {"assignments": [named]}}
    workspace.root.with_suffix(".kicad_pro").write_text(json.dumps(settings))


def test_design_rules_follow_a_library_to_its_new_name(workspace):
    rule = "A.memberOfFootprint('{0}:Pad') || A.Library_Link == '{0}:*' || A.Reference == 'P*'"
    rules = _named_in_rules(workspace, rule.format("Parts"))
    plan_seal(workspace.root).plan.apply()
    assert rule.format("Terrarium__Parts") in rules.read_text()
    assert plan_seal(workspace.root).plan.changes == []


@pytest.mark.parametrize(
    "condition",
    [
        "A.NetName == 'Parts:Pad'",
        "A.NetName != 'Parts:Pad'",
        "'Parts:Pad' == A.NetName",
        "A.memberOfSheet('Parts:Pad') || A.memberOfGroup('Parts:Pad')",
        "A.getField('Parts:Pad') == ('Parts:Pad')",
    ],
)
def test_a_net_that_is_named_like_a_library_part_keeps_its_name(workspace, condition):
    """Otherwise the rule is about another net, and KiCad stops reporting what breaks it."""
    both = f"{condition} && A.memberOfFootprint('{{0}}:Pad')"
    rules = _named_in_rules(workspace, both.format("Parts"))
    plan_seal(workspace.root).plan.apply()
    assert both.format("Terrarium__Parts") in rules.read_text()


@pytest.mark.parametrize(
    "condition",
    [
        "A.Library_Link != '{0}:Pad'",
        "'{0}:Pad' == A.Library_Link",
        "A.intersectsCourtyard('{0}:Pad')",
        "A.insideFrontCourtyard( '{0}:Pad' )",
        "A.memberoffootprint('{0}:Pad') && !B.memberOfFootprint('{0}:Pad')",
        "A.Library_Link == ('{0}:Pad') || (A.Library_Link) == ( ('{0}:Pad') )",
        "('{0}:Pad') == A.Library_Link || ( ('{0}:Pad') ) != (B.Library_Link)",
        "A.memberOfFootprint(('{0}:Pad'))",
    ],
)
def test_everything_that_compares_with_a_library_follows_it(workspace, condition):
    rules = _named_in_rules(workspace, condition.format("Parts"))
    plan_seal(workspace.root).plan.apply()
    assert condition.format("Terrarium__Parts") in rules.read_text()


def test_an_apostrophe_in_a_rules_name_or_a_comment_opens_no_quote(workspace):
    """Otherwise the rule keeps the old library name, and stops working without a word."""
    rules = _named_in_rules(workspace, "")
    text = """(version 1)
  # that's what 'Parts:Pad' is for
(rule "don't crowd the sensor" (condition "A.memberOfFootprint('{0}:Pad')"))
(rule plain (condition A.Library_Link=='{0}:Pad'))
"""
    rules.write_text(text.format("Parts"))
    plan_seal(workspace.root).plan.apply()
    assert rules.read_text() == text.format("Terrarium__Parts")


@pytest.mark.parametrize("pattern", ["Par*:Pad", "parts:Pad", "Terrarium__*:Pad"])
def test_a_rule_that_would_cover_other_footprints_stops_the_seal(workspace, pattern):
    """Otherwise a board that breaks the designer's own rule would pass."""
    _named_in_rules(workspace, f"A.Library_Link == '{pattern}'")
    _refused(workspace, "board.kicad_dru: the rule for")


@pytest.mark.parametrize(
    ("kind", "condition", "stays"),
    [
        ("FOOTPRINT", "Parts:Pad", False),
        ("CUSTOM", "A.memberOfFootprint('Parts:Pad')", False),
        ("CUSTOM", "(A.Library_Link) == ('Parts:Pad')", False),
        ("FOOTPRINT-1", "*:Pad", True),
        ("FOOTPRINT", "Terrarium__Parts:Pad", True),
        ("CUSTOM", "A.Reference == 'P*'", True),
        ("CUSTOM", "A.getField('Net') == 'Parts:Pad'", True),
        ("FOOTPRINT_FIELD", "Parts:Pad", True),
    ],
)
def test_a_component_class_never_loses_its_parts_silently(workspace, kind, condition, stays):
    """KiCad turns the condition into a rule on the footprint's library name."""
    _named_in_rules(workspace, "A.Reference == 'P*'")
    _assign_component_class(workspace, kind, condition)
    if stays:
        plan_seal(workspace.root).plan.apply()
        assert verify_project(workspace.root).ok
    else:
        _refused(workspace, "the component class HOT: 'Parts:Pad' would")


def _without_a_library(workspace):
    """A footprint that has no library, neither in the sheet nor on the board."""
    workspace.table(("Foo", workspace.library(workspace.machine / "Foo.kicad_sym", "A"), ""))
    workspace.sheet("Foo:A", footprint="Pad")
    pad = '(property "Reference" "U1") (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))'
    workspace.board.write_text(f'(kicad_pcb (version 20241229) (footprint "Pad" {pad}))')


@pytest.mark.parametrize("name", ["Pad", "pad"])
def test_a_rule_follows_a_footprint_that_gets_a_library(workspace, name):
    _without_a_library(workspace)
    rules = workspace.root.with_suffix(".kicad_dru")
    rules.write_text(f"(version 1)\n(rule r (condition \"A.Library_Link == '{name}'\"))\n")
    plan_seal(workspace.root).plan.apply()
    assert "A.Library_Link == 'Terrarium__Board:Pad'" in rules.read_text()
    assert '(footprint "Terrarium__Board:Pad"' in workspace.board.read_text()
    assert plan_seal(workspace.root).plan.changes == []


def test_what_covers_a_footprint_without_a_library_never_stops_silently(workspace):
    _without_a_library(workspace)
    rules = workspace.root.with_suffix(".kicad_dru")
    rules.write_text("(version 1)\n(rule r (condition \"A.Library_Link == 'P*'\"))\n")
    _refused(workspace, "'P[*]' would no longer cover Pad under its new name Terrarium__Board:Pad")
    _refused(workspace, "write 'Terrarium__Board:P[*]' in the rule")
    rules.write_text(rules.read_text().replace("P*", "Terrarium__Board:P*"))
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok


def test_the_advice_for_a_pattern_without_a_colon_fits_what_it_covers(workspace):
    """It can mean the beginning of a library's name as well as a footprint without a library."""
    _without_a_library(workspace)
    advice = {
        "Pad*": "write 'Terrarium__Board:Pad[*]' in",
        "P*": "write each new name in",
        "Parts*": "no longer cover Parts:Pad .* write the library's full name",
    }
    workspace.footprint(workspace.machine / "Parts.pretty", "Pad")
    workspace.table(("Parts", workspace.machine / "Parts.pretty", ""), kind="fp")
    part = (
        '(symbol (lib_id "Foo:A") (property "Reference" "U2") (property "Footprint" "Parts:Pad"))'
    )
    workspace.root.write_text(workspace.root.read_text().rstrip().removesuffix(")") + part + ")")
    rules = workspace.root.with_suffix(".kicad_dru")
    for pattern, say in advice.items():
        rules.write_text(f"(version 1)\n(rule r (condition \"A.Library_Link == '{pattern}'\"))\n")
        _refused(workspace, say)
    rules.write_text(rules.read_text().replace("Parts*", "Terrarium__Parts*"))
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok


@pytest.mark.parametrize("instead", ["Terrarium__Board:Pad", "*Pad"])
def test_a_component_class_for_a_footprint_without_a_library_needs_its_new_name(workspace, instead):
    _without_a_library(workspace)
    _assign_component_class(workspace, "FOOTPRINT", "Pad")
    _refused(workspace, "HOT: 'Pad' would no longer cover Pad .* write 'Terrarium__Board:Pad' in")
    _assign_component_class(workspace, "FOOTPRINT", instead)
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok


def test_a_seal_that_was_cut_off_after_the_design_rules_can_be_finished(workspace):
    rules = _named_in_rules(workspace, "A.Library_Link == 'Parts:Pad'")
    rules.write_text(rules.read_text().replace("Parts:", "Terrarium__Parts:"))
    plan_seal(workspace.root).plan.apply()
    assert "'Terrarium__Parts:Pad'" in rules.read_text()
    assert verify_project(workspace.root).ok


def _sealed_before_the_rule(workspace, rule):
    """A sealed project with a rule that somebody added later, under the library's old name."""
    rules = _named_in_rules(workspace, "")
    plan_seal(workspace.root).plan.apply()
    assert plan_seal(workspace.root).plan.changes == []
    rules.write_text(f'(version 1)\n(rule "mine" (condition "{rule}"))\n')
    return rules


def test_a_rule_that_is_added_later_with_the_old_name_catches_up(workspace):
    rule = "A.memberOfFootprint('{0}:Pad') || A.memberOfFootprint('{0}:Other')"
    rules = _sealed_before_the_rule(workspace, rule.format("Parts"))
    [change] = plan_seal(workspace.root).plan.changes
    assert change.path == rules
    plan_seal(workspace.root).plan.apply()
    assert rule.format("Terrarium__Parts") in rules.read_text()
    assert plan_seal(workspace.root).plan.changes == []


def test_a_pattern_never_covers_a_new_library_silently(workspace):
    """It begins like the new name of Parts, but it only meant Parts_Old until now."""
    folders = [workspace.machine / f"{name}.pretty" for name in ("Parts", "Parts_Old")]
    for folder in folders:
        workspace.footprint(folder, "Pad")
    workspace.table(*((it.stem, it, "") for it in folders), kind="fp", where="global")
    workspace.board.write_text('(kicad_pcb (version 20241229) (footprint "Parts_Old:Pad"))')
    plan_seal(workspace.root).plan.apply()
    rules = workspace.root.with_suffix(".kicad_dru")
    rules.write_text("(rule r (condition \"A.Library_Link == 'Terrarium__Parts*'\"))\n")
    assert plan_seal(workspace.root).plan.changes == []
    board = workspace.board.read_text().rstrip().removesuffix(")")
    workspace.board.write_text(f'{board} (footprint "Parts:Pad"))')
    _refused(workspace, "suddenly cover Parts:Pad under its new name Terrarium__Parts:Pad")
    rules.write_text(rules.read_text().replace("Parts*", "Parts_Old:*"))
    plan_seal(workspace.root).plan.apply()
    assert "Terrarium__Parts_Old:*" in rules.read_text()


def test_a_library_that_kt_made_had_no_earlier_name(workspace):
    """A rule for B* never meant the footprint that is in Terrarium__Board since the first seal."""
    _without_a_library(workspace)
    rules = workspace.root.with_suffix(".kicad_dru")
    rules.write_text("(version 1)\n(rule r (condition \"A.Library_Link == 'B*'\"))\n")
    plan_seal(workspace.root).plan.apply()
    assert '"Terrarium__Board:Pad"' in workspace.board.read_text()
    assert plan_seal(workspace.root).plan.changes == []


@pytest.mark.parametrize("where", ["machine", "project"])
def test_an_old_name_in_a_rule_that_is_used_again(workspace, where):
    """A new part of the old library goes to the same copy. A library of the project doesn't."""
    rules = _sealed_before_the_rule(workspace, "A.memberOfFootprint('Parts:*')")
    parts = getattr(workspace, where) / "Parts.pretty"
    workspace.footprint(parts, "Hole")
    workspace.table(("Parts", parts, ""), kind="fp", where="machine")
    workspace.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Terrarium__Parts:Pad") (footprint "Parts:Hole"))'
    )
    plan_seal(workspace.root).plan.apply()
    expected = "Parts:*" if where == "project" else "Terrarium__Parts:*"
    assert f"'{expected}'" in rules.read_text()


@pytest.mark.parametrize(("library", "covered"), [("Resistor_SMD", False), ("*", True)])
def test_a_rule_has_to_cover_an_old_copy_beside_kicads_own_library(workspace, library, covered):
    """The level sealed copies KiCad's parts too, and later ones come from KiCad again."""
    name = "Resistor_SMD:R_0603_1608Metric"
    copies = workspace.project / "library/terrarium/footprints/Resistor_SMD.pretty"
    workspace.footprint(copies, "R_0603_1608Metric")
    row = "${KIPRJMOD}/library/terrarium/footprints/Resistor_SMD.pretty"
    managed = '(descr "Managed by kicad-terrarium; mode=sealed; source=Resistor_SMD")'
    workspace.table(("Terrarium__Resistor_SMD", row, managed), kind="fp")
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Terrarium__{name}") (footprint "{name}"))'
    )
    rules = workspace.root.with_suffix(".kicad_dru")
    rules.write_text(f"""(rule "r" (condition "A.memberOfFootprint('{library}:R_*')"))""")
    if covered:
        assert plan_seal(workspace.root).plan.changes == []
    else:
        _refused(workspace, r"'Resistor_SMD:R_\*' would no longer cover Resistor_SMD:R_0603")


@pytest.mark.parametrize(("pattern", "stays"), [("Par*:Pad", False), ("Terra*:Pad", True)])
def test_a_later_pattern_that_covers_nothing_is_named(workspace, pattern, stays):
    _sealed_before_the_rule(workspace, f"A.memberOfFootprint('{pattern}')")
    if stays:
        assert plan_seal(workspace.root).plan.changes == []
    else:
        _refused(workspace, "'Par.*:Pad' would no longer cover Parts:Pad under its new name")


def test_a_later_component_class_that_covers_nothing_is_named(workspace):
    _sealed_before_the_rule(workspace, "A.Reference == 'P*'")
    _assign_component_class(workspace, "FOOTPRINT", "Parts:Pad")
    _refused(workspace, "the component class HOT: 'Parts:Pad' would no longer cover")

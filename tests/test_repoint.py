import pytest

from kicad_terrarium.core.repoint import CacheConflictError, repoint_libraries


def _sheet(cached: str, placed: str, extra: str = "") -> str:
    return f"(kicad_sch\n\t(lib_symbols\n{cached}\t)\n{placed}{extra})\n"


def _cached(name: str, value: str = "x") -> str:
    return f'\t\t(symbol "{name}"\n\t\t\t(property "Value" "{value}")\n\t\t)\n'


def _placed(name: str) -> str:
    return f'\t(symbol (lib_id "{name}"))\n'


def test_repoint_moves_placements_and_cached_copies_together():
    text = _sheet(_cached("old:C") + _cached("keep:C"), _placed("old:C") + _placed("keep:C"))
    output = repoint_libraries(text, {"old": "new"})
    assert output == text.replace("old:C", "new:C")


@pytest.mark.parametrize("name", ["old:C", "old:C_1"])
def test_repoint_moves_the_name_of_a_copy_that_has_its_library_in_it(name):
    """KiCad finds the copy by this exact name, so without it the part loses its pins."""
    placed = f'\t(symbol (lib_name "{name}") (lib_id "old:C"))\n'
    text = _sheet(_cached(name), placed)
    assert repoint_libraries(text, {"old": "new"}) == text.replace("old:", "new:")


def test_repoint_handles_several_libraries_in_one_pass():
    text = _sheet(
        _cached("Device:R") + _cached("Connector:J"), _placed("Device:R") + _placed("Connector:J")
    )
    output = repoint_libraries(text, {"Device": "T__Device", "Connector": "T__Connector"})
    assert output == text.replace("Device:R", "T__Device:R").replace(
        "Connector:J", "T__Connector:J"
    )


def test_a_symbol_that_stays_keeps_its_name_however_the_slash_is_written():
    slash = "old:A{slash}B"
    text = _sheet(_cached(slash) + _cached("old:C"), _placed(slash) + _placed("old:C"))
    assert repoint_libraries(text, {"old": "new"}, {"old:A/B"}) == text.replace("old:C", "new:C")


def test_repoint_leaves_design_block_groups_and_text_alone():
    extra = """\t(group "Filter" (lib_id "old:Filter"))\n\t(text "old:C is a capacitor")\n"""
    text = _sheet(_cached("old:C", value="old:C"), _placed("old:C"), extra)
    output = repoint_libraries(text, {"old": "new"})
    assert extra in output
    assert '(property "Value" "old:C")' in output
    assert '(lib_id "new:C")' in output


def test_repoint_never_changes_descriptions_or_values():
    text = """(kicad_sch
      (lib_symbols (symbol "old:A" (property "Description" "old:do not edit")))
      (symbol (lib_id "old:A") (property "Value" "old:A")))"""
    output = repoint_libraries(text, {"old": "new"})
    assert '(symbol "new:A"' in output
    assert '(lib_id "new:A")' in output
    assert '"old:do not edit"' in output
    assert '(property "Value" "old:A")' in output


def test_repoint_leaves_a_symbol_that_stays_and_its_copy():
    text = _sheet(_cached("old:A") + _cached("old:B"), _placed("old:A") + _placed("old:B"))
    output = repoint_libraries(text, {"old": "new"}, {"old:B"})
    assert output == text.replace("old:A", "new:A")


def test_repoint_keeps_one_copy_when_two_cached_symbols_become_the_same():
    text = _sheet(_cached("old:C") + _cached("new:C"), _placed("old:C") + _placed("new:C"))
    output = repoint_libraries(text, {"old": "new"})
    assert output == _sheet(_cached("new:C"), _placed("new:C") * 2)


def test_repoint_refuses_to_merge_two_different_cached_symbols():
    text = _sheet(
        _cached("old:C", "one") + _cached("new:C", "two"), _placed("old:C") + _placed("new:C")
    )
    with pytest.raises(CacheConflictError, match="old:C and new:C"):
        repoint_libraries(text, {"old": "new"})

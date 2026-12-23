import pytest

from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.resolve import (
    project_rows,
    resolve_library_details,
)


def _row(name, uri, *extra, kind="KiCad"):
    return f'(lib (name "{name}")(type "{kind}")(uri "{uri}"){"".join(extra)})'


def _write(folder, *rows, kind="sym"):
    (folder / f"{kind}-lib-table").write_text(f"({kind}_lib_table {' '.join(rows)})")


def _resolve(workspace, table="sym-lib-table"):
    return resolve_library_details(find_setup(workspace.root), table_name=table)


def _paths(result):
    return {name: item.path for name, item in result.libraries.items()}


def test_a_project_library_hides_the_global_one(workspace):
    ours = workspace.library(workspace.project / "library/Dev.kicad_sym", "A")
    theirs = workspace.library(workspace.machine / "Dev.kicad_sym", "A")
    _write(workspace.settings, _row("Dev", theirs), _row("Ghost", "/nope/Ghost.kicad_sym"))
    _write(workspace.project, _row("Dev", "${KIPRJMOD}/library/Dev.kicad_sym"))
    found = _resolve(workspace)
    assert _paths(found) == {"Dev": ours}
    assert "/nope/Ghost.kicad_sym, which doesn't exist" in found.problems["Ghost"].message


def test_nested_tables_are_followed_and_cycles_stop(workspace):
    device = workspace.library(workspace.machine / "Device.kicad_sym", "A")
    stock = workspace.machine / "stock-table"
    me = workspace.settings / "sym-lib-table"
    stock.write_text(f"(sym_lib_table {_row('Device', device)}{_row('Me', me, kind='Table')})")
    _write(workspace.settings, _row("KiCad", stock, kind="Table"))
    found = _resolve(workspace)
    assert _paths(found) == {"Device": device}
    assert [item.code for item in found.diagnostics] == ["table-cycle"]


def test_the_last_row_of_a_nickname_wins_even_when_it_is_switched_off(workspace):
    first = workspace.library(workspace.machine / "First.kicad_sym", "A")
    second = workspace.library(workspace.machine / "Second.kicad_sym", "A")
    _write(workspace.settings, _row("Dev", first), _row("Dev", second))
    assert _paths(_resolve(workspace)) == {"Dev": second}
    _write(workspace.settings, _row("Dev", first), _row("Dev", second, "(disabled)"))
    found = _resolve(workspace)
    assert not found.libraries and found.problems["Dev"].code == "disabled"


def test_a_broken_project_row_never_falls_back_to_the_global_library(workspace):
    _write(workspace.settings, _row("Dev", workspace.library(workspace.machine / "D.kicad_sym")))
    nested = workspace.project / "team-table"
    for row, code in (
        (_row("Dev", "${KIPRJMOD}/gone.kicad_sym"), "missing-library"),
        (_row("Dev", "${UNSET_BY_ANYONE}/D.kicad_sym"), "unresolved-variable"),
        (_row("Dev", "http://example.org", kind="HTTP"), "unsupported-library-type"),
        (_row("Dev", "${KIPRJMOD}/gone.kicad_sym", "(disabled)"), "disabled"),
    ):
        _write(workspace.project, row)
        assert _resolve(workspace).problems["Dev"].code == code
        assert "Dev" not in _resolve(workspace).libraries
        nested.write_text(f"(sym_lib_table {row})")
        _write(workspace.project, _row("team", "${KIPRJMOD}/team-table", kind="Table"))
        assert _resolve(workspace).problems["Dev"].code == code
        assert "Dev" not in _resolve(workspace).libraries


@pytest.mark.parametrize(("kind", "part"), [("sym", "Symbol"), ("fp", "Footprint")])
def test_an_old_library_can_be_converted_in_kicad(workspace, kind, part):
    _write(workspace.settings, _row("Old", workspace.machine / "Old.lib", kind="Legacy"), kind=kind)
    problem = _resolve(workspace, f"{kind}-lib-table").problems["Old"]
    assert problem.code == "unsupported-library-type"
    assert f"Migrate Libraries under Preferences > Manage {part} Libraries" in problem.message


def test_unreadable_tables_are_reported(workspace):
    _write(workspace.settings, _row("a", "${UNSET_BY_ANYONE}/t", kind="Table"))
    _write(workspace.project, _row("b", "${KIPRJMOD}/gone", kind="Table"))
    codes = [item.code for item in _resolve(workspace).diagnostics]
    assert codes == ["unresolved-variable", "missing-table"]
    _write(workspace.project, "(oops)")
    assert "invalid-table" in [item.code for item in _resolve(workspace).diagnostics]


def test_project_rows_use_path_variables_and_keep_disabled_rows(workspace, monkeypatch):
    monkeypatch.setenv("MY_LIBS", str(workspace.machine))
    source = workspace.machine / "Mine.pretty"
    source.mkdir()
    _write(
        workspace.project,
        _row("Mine", "${MY_LIBS}/Mine.pretty"),
        _row("Old", "${UNSET_BY_ANYONE}/Old.pretty", "(disabled)"),
        kind="fp",
    )
    mine, old = project_rows(find_setup(workspace.root), table_name="fp-lib-table")
    assert (mine.entry.nickname, mine.entry.enabled, mine.path) == ("Mine", True, source)
    assert (old.entry.nickname, old.entry.enabled, old.path) == ("Old", False, None)


def test_resolution_names_every_file_it_read(workspace):
    nested = workspace.machine / "nested-table"
    nested.write_text("(sym_lib_table)")
    (workspace.settings / "kicad_common.json").write_text("{}")
    _write(workspace.settings, _row("More", nested, kind="Table"))
    before = _resolve(workspace).inputs
    _write(workspace.project)
    after = _resolve(workspace).inputs
    table = workspace.project / "sym-lib-table"
    assert set(before) == {
        workspace.settings / "kicad_common.json",
        workspace.settings / "sym-lib-table",
        nested,
        table,
    }
    assert before[table] is None and after[table] is not None

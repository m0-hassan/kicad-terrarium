from pathlib import Path

import pytest

from kicad_terrarium.core.extract import SymbolConflictError, symbol_blocks
from kicad_terrarium.core.library import find_symbol_sources
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import WorkflowError, plan_pluck, plan_seal

LIB = '(kicad_symbol_lib\n (version 20251024)\n (symbol "{name}"))\n'


def _project(tmp_path: Path, lib_id: str = "Foo:A", footprint: str = "") -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    root = tmp_path / "board.kicad_sch"
    root.write_text(
        f'(kicad_sch (lib_symbols (symbol "{lib_id}")) '
        f'(symbol (lib_id "{lib_id}") (property "Reference" "U1") '
        f'(property "Value" "x") (property "Footprint" "{footprint}")))'
    )
    (tmp_path / "board.kicad_pro").write_text("{}")
    return root


def _add_local_symbol_source(project: Path) -> None:
    symbols = project / "library/Local.kicad_sym"
    symbols.parent.mkdir()
    symbols.write_text(LIB.format(name="A"))
    (project / "sym-lib-table").write_text(
        '(sym_lib_table (lib (name "Local")(type "KiCad")'
        '(uri "${KIPRJMOD}/library/Local.kicad_sym")))'
    )


def test_pluck_rejects_same_name_different_definition(tmp_path):
    source = tmp_path / "source.kicad_sym"
    source.write_text(LIB.format(name="A"))
    root = _project(tmp_path / "project")
    plan_pluck(find_symbol_sources(source, "A")[0], root).plan.apply()

    source.write_text(LIB.format(name="A").replace('"A")', '"A" (property "Value" "different"))'))
    with pytest.raises(SymbolConflictError, match="different definitions for: A"):
        plan_pluck(find_symbol_sources(source, "A")[0], root)


def test_pluck_preserves_nested_source_identity_in_its_project_namespace(tmp_path):
    source = tmp_path / "vault/sensors/environmental.kicad_sym"
    source.parent.mkdir(parents=True)
    source.write_text(LIB.format(name="SHT41"))
    symbol = find_symbol_sources(tmp_path / "vault", "SHT41")[0]
    root = _project(tmp_path / "project")

    result = plan_pluck(symbol, root)
    result.plan.apply()

    assert result.destination == (root.parent / "library/terrarium/sensors/environmental.kicad_sym")
    assert (
        '(name "Terrarium__sensors__environmental")' in (root.parent / "sym-lib-table").read_text()
    )


def test_a_sealed_library_is_checked_for_the_parts_that_are_used(workspace):
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""), where="machine")
    workspace.sheet("Foo:A")
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).ok

    assert "Terrarium__Foo:A" in workspace.root.read_text()
    table = (workspace.project / "sym-lib-table").read_text()
    assert '(name "Foo")' not in table
    assert '(name "Terrarium__Foo")' in table
    assert "(hidden)" not in table

    workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", "Wrong")
    assert "missing-symbol" in [item.code for item in verify_project(workspace.root).diagnostics]


def test_seal_directly_registers_a_nested_project_local_source(tmp_path):
    project = tmp_path / "project"
    root = _project(project)
    parts = project / "parts"
    parts.mkdir()
    source = parts / "custom.kicad_sym"
    source.write_text(LIB.format(name="A"))
    tables = project / "tables"
    tables.mkdir()
    (tables / "local.sym-lib-table").write_text(
        '(sym_lib_table (lib (name "Foo")(type "KiCad")(uri "${KIPRJMOD}/parts/custom.kicad_sym")))'
    )
    (project / "sym-lib-table").write_text(
        '(sym_lib_table (lib (name "local")(type "Table")'
        '(uri "${KIPRJMOD}/tables/local.sym-lib-table")))'
    )

    result = plan_seal(root)
    result.plan.apply()

    assert verify_project(root).ok
    table = (project / "sym-lib-table").read_text()
    assert '(name "Foo")' in table
    assert "${KIPRJMOD}/parts/custom.kicad_sym" in table


def test_seal_does_not_replace_a_same_named_nested_table_registration(tmp_path):
    project = tmp_path / "project"
    root = _project(project)
    parts = project / "parts"
    parts.mkdir()
    (parts / "Foo.kicad_sym").write_text(LIB.format(name="A"))
    tables = project / "tables"
    tables.mkdir()
    (tables / "libraries.sym-lib-table").write_text(
        '(sym_lib_table (lib (name "Foo")(type "KiCad")(uri "${KIPRJMOD}/parts/Foo.kicad_sym")))'
    )
    (project / "sym-lib-table").write_text(
        '(sym_lib_table (lib (name "Foo")(type "Table")'
        '(uri "${KIPRJMOD}/tables/libraries.sym-lib-table")))'
    )

    with pytest.raises(WorkflowError, match="already used by a 'Table' entry"):
        plan_seal(root)

    assert not (project / "library/terrarium").exists()


def test_seal_replaces_a_copy_that_hides_the_original_under_its_own_name(workspace):
    old = workspace.library(workspace.project / "library/Foo.kicad_sym", "A")
    managed = '(descr "Managed by kicad-terrarium")'
    table = workspace.table(("Foo", "${KIPRJMOD}/library/Foo.kicad_sym", managed))
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B")
    workspace.table(("Foo", source, ""), where="machine")
    workspace.sheet("Foo:A")

    plan_seal(workspace.root).plan.apply()

    target = workspace.project / "library/terrarium/Foo.kicad_sym"
    assert set(symbol_blocks(target.read_text())) == {"A"}
    assert "Terrarium__Foo:A" in workspace.root.read_text()
    assert '(name "Foo")' not in table.read_text()
    assert '(name "Terrarium__Foo")' in table.read_text()
    assert "(hidden)" not in table.read_text()
    assert not old.exists()
    for path in (old, workspace.root, table):
        assert path.with_name(f"{path.name}.bak").is_file()
    assert verify_project(workspace.root).ok
    assert plan_seal(workspace.root).plan.changes == []


def test_seal_adds_to_a_library_that_was_plucked_into(workspace):
    target = workspace.library(workspace.project / "library/terrarium/Foo.kicad_sym", "B")
    plucked = '(descr "Managed by kicad-terrarium; mode=workbench; source=Foo")'
    uri = "${KIPRJMOD}/library/terrarium/Foo.kicad_sym"
    table = workspace.table(("Terrarium__Foo", uri, plucked))
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    workspace.table(("Foo", source, ""), where="machine")
    workspace.sheet("Foo:A", "Terrarium__Foo:B")

    plan_seal(workspace.root).plan.apply()

    assert set(symbol_blocks(target.read_text())) == {"A", "B"}
    assert 'lib_id "Terrarium__Foo:A"' in workspace.root.read_text()
    assert "(hidden)" not in table.read_text()
    assert verify_project(workspace.root).ok


def test_seal_replaces_a_row_that_points_at_this_computer(workspace):
    outside = workspace.library(workspace.machine / "Foo.kicad_sym", "A")
    table = workspace.table(("Foo", outside, '(descr "Personal source")'))
    workspace.sheet("Foo:A")

    plan_seal(workspace.root).plan.apply()

    assert '(name "Foo")' not in table.read_text()
    assert '(name "Terrarium__Foo")' in table.read_text()
    assert "(hidden)" not in table.read_text()
    assert outside.is_file()
    assert verify_project(workspace.root).ok


def test_seal_vendors_used_footprints_board_links_and_custom_models(tmp_path):
    project = tmp_path / "project"
    root = _project(project, lib_id="Local:A", footprint="Parts:Widget")
    _add_local_symbol_source(project)

    source = tmp_path / "personal/Parts.pretty"
    source.mkdir(parents=True)
    model = tmp_path / "personal/models/widget.step"
    model.parent.mkdir()
    model.write_bytes(b"STEP model")
    (source / "Widget.kicad_mod").write_text(
        f'''(footprint "Widget"
          (pad "1" thru_hole circle (at 0 0) (size 1 1) (drill 0.5) (layers "*.Cu" "*.Mask"))
          (model "{model}"))'''
    )
    (project / "fp-lib-table").write_text(
        f'(fp_lib_table (lib (name "Parts")(type "KiCad")(uri "{source}")))'
    )
    board = project / "board.kicad_pcb"
    board.write_text(f'(kicad_pcb (footprint "Parts:Widget" (model "{model}")))')

    first = plan_seal(root)
    first.plan.apply()

    destination = project / "library/terrarium/footprints/Parts.pretty/Widget.kicad_mod"
    [sealed_model] = list((project / "library/terrarium/models/Terrarium__Parts").glob("*.step"))
    assert destination.is_file()
    assert sealed_model.read_bytes() == b"STEP model"
    assert "Terrarium__Parts:Widget" in root.read_text()
    assert "Terrarium__Parts:Widget" in board.read_text()
    assert str(model) not in destination.read_text()
    assert str(model) not in board.read_text()
    table = (project / "fp-lib-table").read_text()
    assert '(name "Parts")' not in table
    assert '(name "Terrarium__Parts")' in table
    assert "${KIPRJMOD}/library/terrarium/footprints/Parts.pretty" in table

    report = verify_project(root)
    assert report.ok
    assert (report.footprint_libraries, report.footprints, report.model_files) == (1, 1, 1)

    second = plan_seal(root)
    assert second.plan.changes == []

    sealed_model.unlink()
    broken = verify_project(root)
    assert not broken.ok
    assert any(item.code == "missing-model" for item in broken.diagnostics)


def test_a_missing_model_does_not_stop_the_rest_from_being_sealed(tmp_path):
    project = tmp_path / "project"
    root = _project(project, lib_id="Local:A", footprint="Parts:Widget")
    _add_local_symbol_source(project)
    source = tmp_path / "personal/Parts.pretty"
    source.mkdir(parents=True)
    (source / "Widget.kicad_mod").write_text('(footprint "Widget" (model "/missing/widget.step"))')
    (project / "fp-lib-table").write_text(
        f'(fp_lib_table (lib (name "Parts")(type "KiCad")(uri "{source}")))'
    )

    result = plan_seal(root)
    assert result.missing_models == ("/missing/widget.step",)
    result.plan.apply()

    sealed = project / "library/terrarium/footprints/Parts.pretty/Widget.kicad_mod"
    assert '(model "/missing/widget.step")' in sealed.read_text()
    [problem] = verify_project(root).diagnostics
    assert problem.code == "nonportable-model"


def test_seal_carries_a_custom_model_from_an_unlinked_board_footprint(tmp_path):
    project = tmp_path / "project"
    root = _project(project, lib_id="Local:A")
    _add_local_symbol_source(project)
    source_model = tmp_path / "personal/mechanical.wrl"
    source_model.parent.mkdir()
    source_model.write_bytes(b"VRML model")
    source_model.with_suffix(".step").write_bytes(b"STEP companion")
    board = project / "board.kicad_pcb"
    board.write_text(f'(kicad_pcb (footprint "BoardMechanical" (model "{source_model}")))')

    result = plan_seal(root)
    assert (result.model_files, result.changed_model_files) == (1, 2)
    result.plan.apply()

    sealed_models = sorted((project / "library/terrarium/models/Board").iterdir())
    assert [path.suffix for path in sealed_models] == [".step", ".wrl"]
    assert sealed_models[0].stem == sealed_models[1].stem
    assert sealed_models[0].read_bytes() == b"STEP companion"
    assert sealed_models[1].read_bytes() == b"VRML model"
    assert str(source_model) not in board.read_text()
    assert verify_project(root).ok
    second = plan_seal(root)
    assert (second.model_files, second.changed_model_files) == (1, 0)
    assert second.plan.changes == []


def test_seal_preserves_a_project_footprint_library_and_localizes_its_model(tmp_path):
    project = tmp_path / "project"
    root = _project(project, lib_id="Local:A", footprint="ProjectParts:Widget")
    _add_local_symbol_source(project)
    footprint_library = project / "library/ProjectParts.pretty"
    footprint_library.mkdir()
    external_model = tmp_path / "personal/widget.step"
    external_model.parent.mkdir()
    external_model.write_bytes(b"project part model")
    module = footprint_library / "Widget.kicad_mod"
    module.write_text(f'(footprint "Widget" (model "{external_model}"))')
    (project / "fp-lib-table").write_text(
        '(fp_lib_table (lib (name "ProjectParts")(type "KiCad")'
        '(uri "${KIPRJMOD}/library/ProjectParts.pretty")))'
    )

    result = plan_seal(root)
    result.plan.apply()

    assert "ProjectParts:Widget" in root.read_text()
    assert "Terrarium__ProjectParts" not in root.read_text()
    assert "${KIPRJMOD}/library/terrarium/models/ProjectParts/" in module.read_text()
    assert verify_project(root).ok
    assert plan_seal(root).plan.changes == []


def test_seal_copies_a_custom_model_behind_a_stock_variable(workspace, monkeypatch):
    share = workspace.machine / "share"
    (share / "3dmodels").mkdir(parents=True)
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(share))
    monkeypatch.setenv("KICAD10_3DMODEL_DIR", str(workspace.machine))
    (workspace.machine / "mine.step").write_text("mine")
    parts = workspace.machine / "Parts.pretty"
    model = '(model "${KICAD10_3DMODEL_DIR}/mine.step")'
    workspace.footprint(parts, "Pad", model)
    workspace.table(("Parts", parts, ""), kind="fp", where="global")
    workspace.board.write_text(f'(kicad_pcb (footprint "Parts:Pad" {model}))')
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).diagnostics == []
    assert "KICAD10_3DMODEL_DIR" not in workspace.board.read_text()
    [copy] = (workspace.project / "library").rglob("*.step")
    assert copy.read_text() == "mine"


@pytest.mark.parametrize("placed", [True, False])
def test_seal_keeps_the_model_of_a_footprint_as_jlc2kicad_writes_it(workspace, placed):
    parts = workspace.machine / "footprint"
    (parts / "packages3d").mkdir(parents=True)
    (parts / "packages3d/part.step").write_text("ISO-10303-21;")
    (parts / "Pad.kicad_mod").write_text(
        '(module "Pad" (layer F.Cu) (tedit 6B2A3C12)\n'
        "  (model packages3d/part.step\n    (offset (xyz 0 0 -0.0)) (scale (xyz 1 1 1))\n  )\n)"
    )
    workspace.table(("footprint", parts, ""), kind="fp", where="global")
    workspace.library(workspace.project / "library/Parts.kicad_sym", "R")
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.kicad_sym", ""))
    workspace.sheet("Parts:R", footprint="footprint:Pad")
    if placed:
        workspace.board.write_text(
            '(kicad_pcb (footprint "footprint:Pad" (model "packages3d/part.step")))'
        )
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).diagnostics == []
    [model] = (workspace.project / "library").rglob("*.step")
    [module] = (workspace.project / "library").rglob("*.kicad_mod")
    inside = "${KIPRJMOD}/" + model.relative_to(workspace.project).as_posix()
    assert inside in module.read_text()
    assert not placed or inside in workspace.board.read_text()

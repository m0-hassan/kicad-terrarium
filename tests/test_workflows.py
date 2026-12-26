from pathlib import Path

import pytest

from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.extract import SymbolConflictError, symbol_blocks
from kicad_terrarium.core.library import find_symbol_sources
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import WorkflowError, plan_pluck, plan_seal

LIB = '(kicad_symbol_lib\n (version 20251024)\n (symbol "{name}"))\n'


def _project(tmp_path: Path, lib_id: str = "Foo:A", footprint: str = "") -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    root = tmp_path / "board.kicad_sch"
    root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "{lib_id}")) '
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


def test_seal_leaves_a_copy_alone_that_somebody_gave_another_name(workspace):
    workspace.library(workspace.project / "library/Foo.kicad_sym", "A")
    managed = '(descr "Managed by kicad-terrarium; mode=sealed; source=Foo")'
    workspace.table(("Foo", "${KIPRJMOD}/library/Foo.kicad_sym", managed))
    source = workspace.library(workspace.machine / "Foo.kicad_sym", "A", "B")
    workspace.table(("Foo", source, ""), where="machine")
    workspace.sheet("Foo:A")

    assert plan_seal(workspace.root).plan.changes == []
    assert verify_project(workspace.root).ok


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
          (model "{model.as_posix()}"))'''
    )
    (project / "fp-lib-table").write_text(
        f'(fp_lib_table (lib (name "Parts")(type "KiCad")(uri "{source.as_posix()}")))'
    )
    board = project / "board.kicad_pcb"
    board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:Widget" (model "{model.as_posix()}")))'
    )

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
        f'(fp_lib_table (lib (name "Parts")(type "KiCad")(uri "{source.as_posix()}")))'
    )

    result = plan_seal(root)
    assert result.missing_models == ("/missing/widget.step",)
    result.plan.apply()

    sealed = project / "library/terrarium/footprints/Parts.pretty/Widget.kicad_mod"
    assert '(model "/missing/widget.step")' in sealed.read_text()
    [problem] = verify_project(root).diagnostics
    assert problem.code == "missing-model"


def test_seal_carries_a_custom_model_from_an_unlinked_board_footprint(tmp_path):
    project = tmp_path / "project"
    root = _project(project, lib_id="Local:A")
    _add_local_symbol_source(project)
    source_model = tmp_path / "personal/mechanical.wrl"
    source_model.parent.mkdir()
    source_model.write_bytes(b"VRML model")
    source_model.with_suffix(".step").write_bytes(b"STEP companion")
    board = project / "board.kicad_pcb"
    board.write_text(
        '(kicad_pcb (version 20241229) (footprint "BoardMechanical"'
        f' (model "{source_model.as_posix()}")))'
    )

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
    module.write_text(f'(footprint "Widget" (model "{external_model.as_posix()}"))')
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
    workspace.board.write_text(f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" {model}))')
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
            '(kicad_pcb (version 20241229) (footprint "footprint:Pad"'
            ' (model "packages3d/part.step")))'
        )
    plan_seal(workspace.root).plan.apply()
    assert verify_project(workspace.root).diagnostics == []
    [model] = (workspace.project / "library").rglob("*.step")
    [module] = (workspace.project / "library").rglob("*.kicad_mod")
    inside = "${KIPRJMOD}/" + model.relative_to(workspace.project).as_posix()
    assert inside in module.read_text()
    assert not placed or inside in workspace.board.read_text()


def _asking(name, footprint):
    return f'(symbol "{name}" (property "Footprint" "{footprint}" (at 0 0 0)))'


def _placed(link, footprint, own_name=""):
    name = f'(lib_name "{own_name}") ' if own_name else ""
    return (
        f'(symbol {name}(lib_id "{link}") (property "Reference" "U1")'
        f' (property "Footprint" "{footprint}"))'
    )


def _sheet_of(workspace, copies, placements):
    text = "\n".join(["(kicad_sch (version 20250114) (lib_symbols", *copies, ")", *placements, ")"])
    workspace.root.write_text(text + "\n")


@pytest.fixture
def default_footprints(workspace):
    """Two outside symbols with a footprint of their own: one is used, the other isn't."""
    symbols = workspace.library(
        workspace.machine / "Foo.kicad_sym", _asking("A", "Pads:SOT"), _asking("B", "Pads:QFN")
    )
    workspace.footprint(workspace.machine / "Pads.pretty", "SOT")
    workspace.footprint(workspace.machine / "Pads.pretty", "QFN")
    workspace.table(("Foo", symbols, ""), where="machine")
    workspace.table(("Pads", workspace.machine / "Pads.pretty", ""), kind="fp", where="machine")
    return workspace


def test_a_sealed_symbol_asks_for_the_footprint_in_the_project(default_footprints):
    """Somebody who places the part again finds its footprint. KiCad compares both copies."""
    workspace = default_footprints
    _sheet_of(
        workspace,
        [
            _asking("Foo:A", "Pads:SOT"),
            _asking("A_1", "Pads:SOT"),
            _asking("Foo:B", "Pads:QFN"),
            _asking("Device:R", "Pads:SOT"),
        ],
        [
            _placed("Foo:A", "Pads:SOT"),
            _placed("Foo:A", "Pads:SOT", own_name="A_1"),
            _placed("Foo:B", "Pads:SOT"),
            _placed("Device:R", "Pads:SOT"),
        ],
    )

    result = plan_seal(workspace.root)
    result.plan.apply()

    library = (workspace.project / "library/terrarium/Foo.kicad_sym").read_text()
    assert _asking("A", "Terrarium__Pads:SOT") in library
    assert _asking("B", "Pads:QFN") in library
    sheet = workspace.root.read_text()
    assert _asking("Terrarium__Foo:A", "Terrarium__Pads:SOT") in sheet
    assert _asking("A_1", "Terrarium__Pads:SOT") in sheet
    assert _asking("Terrarium__Foo:B", "Pads:QFN") in sheet
    assert _asking("Device:R", "Pads:SOT") in sheet
    assert not any(item.replaced for item in result.libraries)
    assert plan_seal(workspace.root).plan.changes == []


@pytest.mark.parametrize("asked", ["SnapEDA:SOT", "SOT", "Pads:SOT"])
@pytest.mark.parametrize("others", [0, 1])
def test_a_symbol_from_the_web_asks_for_the_footprint_that_is_used(
    default_footprints, asked, others
):
    """It often names a library that only its website has. With two of the name, nobody knows."""
    workspace = default_footprints
    workspace.library(workspace.machine / "Foo.kicad_sym", _asking("A", asked))
    workspace.footprint(workspace.machine / "More.pretty", "SOT")
    rows = [(name, workspace.machine / f"{name}.pretty", "") for name in ("Pads", "More")]
    workspace.table(*rows, kind="fp", where="machine")
    placed = [_placed("Foo:A", f"{name}:SOT") for name in ("Pads", "More")[: 1 + others]]
    _sheet_of(workspace, [_asking("Foo:A", asked)], placed)
    plan_seal(workspace.root).plan.apply()
    is_clear = not others or asked == "Pads:SOT"
    named = "Terrarium__Pads:SOT" if is_clear else asked
    assert (
        _asking("A", named) in (workspace.project / "library/terrarium/Foo.kicad_sym").read_text()
    )
    assert _asking("Terrarium__Foo:A", named) in workspace.root.read_text()
    assert plan_seal(workspace.root).plan.changes == []


@pytest.mark.parametrize("asked", ["Pads:SOT", "Package_TO_SOT_SMD:SOT"])
def test_a_library_that_was_copied_or_is_kicads_isnt_lost(workspace, asked):
    """After the first seal, no table has it any more. The next one mustn't see a lost one there."""
    symbols = workspace.library(workspace.machine / "Foo.kicad_sym", _asking("A", asked))
    workspace.table(("Foo", symbols, ""))
    for library in ("Pads", "More"):
        workspace.footprint(workspace.machine / f"{library}.pretty", "SOT")
        workspace.footprint(workspace.machine / f"{library}.pretty", "QFN")
    rows = [(name, workspace.machine / f"{name}.pretty", "") for name in ("Pads", "More")]
    workspace.table(*rows, kind="fp")
    placed = [_placed("Foo:A", "More:SOT"), _placed("Foo:A", "Pads:QFN")]
    _sheet_of(workspace, [_asking("Foo:A", asked)], placed)
    plan_seal(workspace.root).plan.apply()
    assert _asking("Terrarium__Foo:A", asked) in workspace.root.read_text()
    assert plan_seal(workspace.root).plan.changes == []


def test_a_seal_from_before_gets_the_new_names_of_the_footprints(default_footprints):
    workspace = default_footprints
    _sheet_of(workspace, [_asking("Foo:A", "Pads:SOT")], [_placed("Foo:A", "Pads:SOT")])
    plan_seal(workspace.root).plan.apply()
    sealed = workspace.snapshot()
    library = workspace.project / "library/terrarium/Foo.kicad_sym"
    for path in (library, workspace.root):
        new = _asking("A", "Terrarium__Pads:SOT").partition(" (")[2]
        assert new in path.read_text()
        path.write_text(path.read_text().replace(new, new.replace("Terrarium__", "")))
        path.with_name(f"{path.name}.bak").unlink(missing_ok=True)

    result = plan_seal(workspace.root)
    assert {change.path.name for change in result.plan.changes} == {library.name, "board.kicad_sch"}
    assert not any(item.replaced or item.removed for item in result.libraries)
    result.plan.apply()

    assert library.read_bytes() == sealed["library/terrarium/Foo.kicad_sym"]
    assert workspace.root.read_bytes() == sealed["board.kicad_sch"]


def test_a_part_that_was_placed_again_from_outside_joins_its_sealed_copy(default_footprints):
    workspace = default_footprints
    _sheet_of(workspace, [_asking("Foo:A", "Pads:SOT")], [_placed("Foo:A", "Pads:SOT")])
    plan_seal(workspace.root).plan.apply()
    _sheet_of(
        workspace,
        [_asking("Foo:A", "Pads:SOT"), _asking("Terrarium__Foo:A", "Terrarium__Pads:SOT")],
        [_placed("Foo:A", "Pads:SOT"), _placed("Terrarium__Foo:A", "Terrarium__Pads:SOT")],
    )
    plan_seal(workspace.root).plan.apply()
    sheet = workspace.root.read_text()
    assert sheet.count(_asking("Terrarium__Foo:A", "Terrarium__Pads:SOT")) == 1
    assert '"Foo:A"' not in sheet
    assert verify_project(workspace.root).ok


@pytest.mark.parametrize("chosen", ["Pads:SOT", "Elsewhere:TO"])
def test_a_plucked_part_and_the_same_from_its_first_library_become_one(default_footprints, chosen):
    """Only the library of their footprint differs, because ``pluck`` brought that along."""
    workspace = default_footprints
    folders = [workspace.machine / f"{name}.pretty" for name in ("Pads", "Elsewhere")]
    workspace.footprint(folders[1], "TO")
    rows = [(folder.stem, folder, "") for folder in folders]
    workspace.table(*rows, kind="fp", where="machine")
    _sheet_of(workspace, [], [])
    [source] = find_symbol_sources(workspace.machine / "Foo.kicad_sym", "A")
    plan_pluck(source, workspace.root).plan.apply()
    plucked = _asking("Terrarium__Foo:A", "Terrarium__Foo:SOT")
    _sheet_of(
        workspace,
        [_asking("Foo:A", "Pads:SOT"), plucked, _asking("A_1", "Pads:SOT_changed")],
        [
            _placed("Foo:A", chosen),
            _placed("Terrarium__Foo:A", "Terrarium__Foo:SOT"),
            _placed("Foo:A", chosen, own_name="A_1"),
        ],
    )
    library = workspace.project / "library/terrarium/Foo.kicad_sym"
    before = library.read_text()

    result = plan_seal(workspace.root)
    assert not any(item.replaced or item.removed for item in result.libraries)
    result.plan.apply()

    assert library.read_text() == before
    sheet = workspace.root.read_text()
    assert sheet.count(plucked) == 1
    assert '"Foo:A"' not in sheet
    assert _asking("A_1", "Pads:SOT_changed") in sheet
    assert verify_project(workspace.root).ok
    assert plan_seal(workspace.root).plan.changes == []


def test_a_footprint_that_leaves_the_project_has_its_first_name_again(default_footprints):
    """The part got another footprint, so the seal removes the copy of the old one."""
    workspace = default_footprints
    workspace.footprint(workspace.machine / "Pads.pretty", "SOT-5")
    _sheet_of(workspace, [_asking("Foo:A", "Pads:SOT")], [_placed("Foo:A", "Pads:SOT")])
    plan_seal(workspace.root).plan.apply()
    sealed = _asking("Terrarium__Foo:A", "Terrarium__Pads:SOT")
    _sheet_of(workspace, [sealed], [_placed("Terrarium__Foo:A", "Pads:SOT-5")])

    plan_seal(workspace.root).plan.apply()

    [footprint] = workspace.project.rglob("*.kicad_mod")
    assert footprint.name == "SOT-5.kicad_mod"
    library = (workspace.project / "library/terrarium/Foo.kicad_sym").read_text()
    assert _asking("A", "Pads:SOT") in library
    assert _asking("Terrarium__Foo:A", "Pads:SOT") in workspace.root.read_text()
    assert plan_seal(workspace.root).plan.changes == []


def test_a_footprint_that_moved_to_another_library_is_found_there(default_footprints):
    """The project's symbol still names the old library, whose copy leaves the project."""
    workspace = default_footprints
    _sheet_of(workspace, [_asking("Foo:A", "Pads:SOT")], [_placed("Foo:A", "Pads:SOT")] * 2)
    plan_seal(workspace.root).plan.apply()
    moved = workspace.machine / "Moved.pretty"
    workspace.footprint(moved, "SOT")
    rows = [("Pads", workspace.machine / "Pads.pretty", ""), ("Moved", moved, "")]
    workspace.table(*rows, kind="fp", where="machine")
    symbols = workspace.machine / "Foo.kicad_sym"
    symbols.write_text(symbols.read_text().replace("Pads:SOT", "Moved:SOT"))
    _sheet_of(
        workspace,
        [_asking("Foo:A", "Moved:SOT"), _asking("Device:R", "")],
        [_placed("Foo:A", "Moved:SOT"), _placed("Device:R", "Pads:QFN")],
    )

    plan_seal(workspace.root).plan.apply()

    library = (workspace.project / "library/terrarium/Foo.kicad_sym").read_text()
    assert _asking("A", "Terrarium__Moved:SOT") in library
    assert _asking("Terrarium__Foo:A", "Terrarium__Moved:SOT") in workspace.root.read_text()


@pytest.mark.parametrize("own_library", [False, True])
def test_a_symbol_asks_for_a_copy_that_no_part_uses_right_now(default_footprints, own_library):
    """The copy is in the project already, and a library of the user's own there lacks it."""
    workspace = default_footprints
    copies = workspace.project / "library/terrarium/footprints/Pads.pretty"
    workspace.footprint(copies, "SOT")
    managed = '(descr "Managed by kicad-terrarium; mode=sealed; source=Pads")'
    folder = "${KIPRJMOD}/library/"
    rows = [("Terrarium__Pads", folder + "terrarium/footprints/Pads.pretty", managed)]
    if own_library:
        workspace.footprint(workspace.project / "library/Pads.pretty", "TO")
        rows.append(("Pads", folder + "Pads.pretty", ""))
    workspace.table(*rows, kind="fp")
    _sheet_of(workspace, [_asking("Foo:A", "Pads:SOT")], [_placed("Foo:A", "")])

    plan_seal(workspace.root).plan.apply()

    assert _asking("Terrarium__Foo:A", "Terrarium__Pads:SOT") in workspace.root.read_text()
    assert not [item for item in audit_project(workspace.root).findings if "lost" in item.code]


def test_two_parts_with_another_footprint_each_stay_apart(default_footprints):
    workspace = default_footprints
    _sheet_of(workspace, [_asking("Foo:A", "Pads:SOT")], [_placed("Foo:A", "Pads:SOT")])
    plan_seal(workspace.root).plan.apply()
    library = workspace.machine / "Foo.kicad_sym"
    library.write_text(library.read_text().replace("Pads:SOT", "Pads:QFN"))
    _sheet_of(
        workspace,
        [_asking("Foo:A", "Pads:QFN"), _asking("Terrarium__Foo:A", "Terrarium__Pads:SOT")],
        [_placed("Foo:A", "Pads:QFN"), _placed("Terrarium__Foo:A", "Terrarium__Pads:SOT")],
    )
    with pytest.raises(SymbolConflictError, match="define A differently"):
        plan_seal(workspace.root)


def test_seal_never_edits_the_symbols_that_the_user_keeps(default_footprints):
    workspace = default_footprints
    own = workspace.library(workspace.project / "library/Own.kicad_sym", _asking("A", "Pads:SOT"))
    workspace.table(("Own", "${KIPRJMOD}/library/Own.kicad_sym", ""))
    _sheet_of(workspace, [_asking("Own:A", "Pads:SOT")], [_placed("Own:A", "Pads:SOT")])
    before = own.read_bytes()
    plan_seal(workspace.root).plan.apply()
    assert own.read_bytes() == before
    assert _asking("Own:A", "Pads:SOT") in workspace.root.read_text()
    assert '(property "Footprint" "Terrarium__Pads:SOT"))' in workspace.root.read_text()

"""What `kt verify` has to catch, checked against the way KiCad 10 behaves."""

import base64
import json
import os

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core import sexpr
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal

SYMBOLS = "${KIPRJMOD}/library/Parts.kicad_sym"
FOOTPRINTS = "${KIPRJMOD}/library/Parts.pretty"
MODEL = "${KIPRJMOD}/library/part.step"
LFS = "version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 3\n"
SHEET = '(sheet (property "Sheetname" "S") (property "Sheetfile" "{}"))'


@pytest.fixture
def complete(workspace):
    """A project with one symbol, one footprint and one model, all inside it."""
    workspace.library(workspace.project / "library/Parts.kicad_sym", "R")
    (workspace.project / "library/part.step").write_text("ISO-10303-21;")
    workspace.footprint(workspace.project / "library/Parts.pretty", "Pad", f'(model "{MODEL}")')
    workspace.table(("Parts", SYMBOLS, ""))
    workspace.table(("Parts", FOOTPRINTS, ""), kind="fp")
    workspace.sheet("Parts:R", footprint="Parts:Pad")
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "{MODEL}")))'
    )
    assert verify_project(workspace.root).diagnostics == []
    return workspace


def _codes(workspace):
    return {item.code for item in verify_project(workspace.root).diagnostics}


def _errors(workspace):
    found = verify_project(workspace.root).diagnostics
    return {item.code for item in found if item.level == "error"}


def test_a_board_larger_than_the_cache_is_read_only_once(complete, monkeypatch):
    read = []
    monkeypatch.setattr(sexpr, "_recent", sexpr._RecentDocuments(limit=1))
    original = sexpr._read_document
    monkeypatch.setattr(sexpr, "_read_document", lambda *it: read.append(it[0]) or original(*it))
    assert verify_project(complete.root).diagnostics == []
    assert read.count(complete.board.read_text()) == 1


def _table(workspace, text, kind="sym"):
    (workspace.project / f"{kind}-lib-table").write_text(text)


ROW = f'(lib (name "Parts")(type "KiCad")(uri "{SYMBOLS}"))'


@pytest.mark.parametrize(
    "table",
    [
        f"(sym_lib_table {ROW}) (sym_lib_table)",
        f"(fp_lib_table {ROW})",
        f"(sym_lib_table\n  # old\n  {ROW}\n)",
        f"(sym_lib_table {ROW[:-2]} )))",
        f" (sym_lib_table {ROW})",
        f"(sym_lib_table {ROW[:-1]}(colour red)))",
        f"(sym_lib_table {ROW}",
    ],
)
def test_a_table_kicad_ignores_is_an_error(complete, table):
    _table(complete, table)
    assert _codes(complete) == {"invalid-table"}


@pytest.mark.parametrize(
    ("rows", "codes"),
    [
        (ROW.replace('"', ""), set()),
        (ROW.replace("KiCad", "kicad"), {"unsupported-library-type"}),
        (ROW + ROW[:-1] + "(disabled))", {"disabled-library"}),
        (ROW[:-1] + "(disabled))" + ROW, set()),
        (ROW + ROW, set()),
        (ROW + ROW.replace("Parts.kicad_sym", "More.kicad_sym"), {"duplicate-registration"}),
        ("", {"unlisted-library"}),
    ],
)
def test_rows_count_the_way_kicad_counts_them(complete, rows, codes):
    _table(complete, f"(sym_lib_table {rows})".replace(" )", ")"))
    assert _codes(complete) == codes


def test_rows_of_a_nested_project_table_count(complete):
    nested = '(lib (name "all")(type "Table")(uri "${KIPRJMOD}/tables/parts"))'
    _table(complete, f"(sym_lib_table {nested})")
    assert _codes(complete) == {"missing-library", "unlisted-library"}
    (complete.project / "tables").mkdir()
    (complete.project / "tables/parts").write_text(f"(sym_lib_table {ROW})")
    assert _codes(complete) == set()


@pytest.mark.parametrize(
    ("uri", "code"),
    [
        ("library/Parts.kicad_sym", "nonportable-path"),
        ("${MY_LIBS}/Parts.kicad_sym", "nonportable-path"),
        ("{project}/library/Parts.kicad_sym", "nonportable-path"),
        ("${KIPRJMOD}/${MY_LIBS}/Parts.kicad_sym", "nonportable-path"),
        ("${KIPRJMOD}/../elsewhere/Parts.kicad_sym", "external-path"),
        ("${KIPRJMOD}/library/parts.kicad_sym", "wrong-spelling"),
        ("${KIPRJMOD}/Library/Parts.kicad_sym", "wrong-spelling"),
        ("${KIPRJMOD}/library/Gone.kicad_sym", "missing-library"),
        ("${KIPRJMOD}\\library\\Parts.kicad_sym", "nonportable-path"),
    ],
)
def test_a_library_path_has_to_work_on_every_computer(complete, monkeypatch, uri, code):
    monkeypatch.setenv("MY_LIBS", str(complete.project / "library"))
    complete.table(("Parts", uri.replace("{project}", str(complete.project)), ""))
    assert _codes(complete) == {code}


def test_files_beside_the_project_come_along_with_the_repository(complete):
    """The project folder alone isn't enough, so ``seal`` still copies the parts into it."""
    shared = complete.machine.parent / "shared"
    (complete.project / "library").rename(shared)
    beside = MODEL.replace("library", "../shared")
    complete.footprint(shared / "Parts.pretty", "Pad", f'(model "{beside}")')
    for kind, uri in (("sym", SYMBOLS), ("fp", FOOTPRINTS)):
        complete.table(("Parts", uri.replace("library", "../shared"), ""), kind=kind)
    complete.board.write_text(complete.board.read_text().replace(MODEL, beside))
    assert _errors(complete) == {"external-path", "external-model"}

    (complete.machine.parent / ".git").mkdir()
    [note] = verify_project(complete.root).diagnostics
    assert (note.level, note.code) == ("warning", "outside-folder")
    assert "../shared/Parts.kicad_sym, ../shared/Parts.pretty and ../shared/part.step" in (
        note.message
    )

    plan_seal(complete.root).plan.apply()
    assert _codes(complete) == set()


@pytest.mark.parametrize(
    ("header", "code"),
    [
        ("", "invalid-library"),
        ("(version 20991231)", "invalid-library"),
        ("(version 20261130)", "newer-library"),
        ("(version 20211014)", None),
        ("(version 20251024) (unheard_of)", "invalid-library"),
    ],
)
def test_a_library_kicad_cannot_load_is_an_error(complete, header, code):
    path = complete.project / "library/Parts.kicad_sym"
    path.write_text(f'(kicad_symbol_lib {header} (symbol "R"))')
    assert code in _codes(complete) if code else _codes(complete) == set()


@pytest.mark.parametrize("name", ["R", "Unused"])
def test_one_wrong_value_makes_the_whole_library_unreadable(complete, name):
    path = complete.library(
        complete.project / "library/Parts.kicad_sym",
        f'(symbol "{name}" (symbol "{name}_1_1" (pin input line (length long))))',
        *({"R"} - {name}),
    )
    [finding] = verify_project(complete.root).diagnostics
    assert (finding.code, finding.path) == ("invalid-library", path)
    assert finding.message.startswith(
        "cannot read symbol library Parts.kicad_sym: line 2: KiCad can't read 'long' in (length"
    )


def test_a_newer_library_is_fine_once_the_schematic_needs_that_kicad_too(complete):
    path = complete.project / "library/Parts.kicad_sym"
    path.write_text('(kicad_symbol_lib (version 20261130) (symbol "R"))')
    assert _errors(complete) == set()
    text = complete.root.read_text()
    complete.root.write_text(text.replace("(kicad_sch", "(kicad_sch (version 20261130)", 1))
    assert _codes(complete) == set()


@pytest.mark.parametrize("content", ["", LFS, "(symbol", "\ufeff(kicad_symbol_lib)"])
def test_a_library_file_without_its_content_is_an_error(complete, content):
    (complete.project / "library/Parts.kicad_sym").write_text(content)
    assert _codes(complete) == {"invalid-library", "missing-symbol"}


@pytest.mark.parametrize("content", ["", LFS, "(footprint", '(kicad_pcb (footprint "x"))'])
def test_one_unreadable_footprint_hides_its_whole_library(complete, content):
    (complete.project / "library/Parts.pretty/Other.kicad_mod").write_text(content)
    assert _codes(complete) == {"invalid-footprint"}


@pytest.mark.parametrize(("content", "code"), [("", "missing-model"), (LFS, "undownloaded-model")])
def test_a_model_file_without_its_content_is_an_error(complete, content, code):
    (complete.project / "library/part.step").write_text(content)
    assert _codes(complete) == {code}


@pytest.mark.parametrize(
    ("model", "code"),
    [
        ("part.step", "misplaced-model"),
        ("${KIPRJMOD}/${MY_LIBS}/part.step", "misplaced-model"),
        ("${KIPRJMOD}/library/Part.step", "wrong-spelling"),
        ("${KIPRJMOD}/../part.step", "misplaced-model"),
        ("${KIPRJMOD}/../project.step", "external-model"),
        ("${KIPRJMOD}/library/gone.step", "missing-model"),
        ("${KIPRJMOD}/library", "missing-model"),
        ("kicad-embed://ghost.step", "unstored-model"),
    ],
)
@pytest.mark.parametrize("quotes", ['"{}"', "{}"])
def test_every_way_a_model_can_be_missing_elsewhere(complete, model, code, quotes):
    (complete.project.parent / "project.step").write_text("solid")
    written = quotes.format(model)
    complete.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model {written})))'
    )
    assert _codes(complete) == {code}


def _with_variables(workspace):
    """The project gets text variables of its own, which KiCad also fills in in paths."""
    variables = {
        "LIBS": "${KIPRJMOD}/library",
        "BASE": "${KIPRJMOD}",
        "DEEP": "$(BASE)/library",
        "RELATIVE": "library",
        "HERE": str(workspace.project / "library"),
        "CIRCLE": "${CIRCLE}/library",
        "KICADS": "${KICAD10_3DMODEL_DIR}",
    }
    settings = json.dumps({"text_variables": variables})
    workspace.root.with_suffix(".kicad_pro").write_text(settings)


@pytest.mark.parametrize(
    ("model", "code"),
    [
        ("$(KIPRJMOD)/library/part.step", None),
        ("$KIPRJMOD/library/part.step", None),
        ("${LIBS}/part.step", None),
        ("${DEEP}/part.step", None),
        ("${KIPRJMOD}/${RELATIVE}/part.step", None),
        ("library/part.step", None),
        ("./library//part.step", None),
        ("inside.step", None),
        ("../part.step", None),
        ("${KIPRJMOD}\\\\library\\\\part.step", None),
        ("..\\\\part.step", None),
        ("${KICADS}/Resistor_SMD.3dshapes/R_0603_1608Metric.step", None),
        ("$KICAD10_3DMODEL_DIR/Resistor_SMD.3dshapes/R_0603_1608Metric.step", None),
        ("Resistor_SMD.3dshapes/R_0603_1608Metric.step", None),
        ("./Resistor_SMD.3dshapes/R_0603_1608Metric.step", None),
        ("Resistor_SMD.3dshapes\\\\R_0603_1608Metric.step", None),
        ("${RELATIVE}/part.step", "nonportable-model"),
        ("${HERE}/part.step", "nonportable-model"),
        ("${CIRCLE}/part.step", "misplaced-model"),
        ("library/Part.step", "wrong-spelling"),
        ("../../outside.step", "missing-model"),
        ("${LIBS}/../../outside.step", "external-model"),
        ("Resistor_SMD.3dshapes/mine.step", "missing-model"),
    ],
)
@pytest.mark.parametrize("place", ["board", "library"])
def test_a_model_is_complete_exactly_when_kicad_finds_it_in_a_clone(complete, model, code, place):
    """``test_kicad_cli.py`` asks KiCad the same."""
    _with_variables(complete)
    (complete.project.parent / "outside.step").write_text("solid")
    library = complete.project / "library/Parts.pretty"
    (library / "inside.step").write_text("solid")
    if place == "board":
        complete.board.write_text(
            f'(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "{model}")))'
        )
    else:
        complete.footprint(library, "Pad", f'(model "{model}")')
    assert _codes(complete) == ({code} if code else set())


@pytest.mark.parametrize("library", ["", "Elsewhere:"])
def test_a_model_beside_a_library_that_others_lack_is_missing(complete, library):
    """KiCad starts from the library's folder, and for them there is none."""
    link = f'(footprint "{library}Pad" (model "../part.step"))'
    complete.board.write_text(f"(kicad_pcb (version 20241229) {link})")
    assert "misplaced-model" in _codes(complete)


@pytest.mark.parametrize("uri", ["${LIBS}/Parts", "$(DEEP)/Parts", "$KIPRJMOD/library/Parts"])
def test_a_table_can_use_the_projects_own_variables(complete, uri):
    _with_variables(complete)
    complete.table(("Parts", f"{uri}.kicad_sym", ""))
    complete.table(("Parts", f"{uri}.pretty", ""), kind="fp")
    complete.board.write_text(
        '(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "../part.step")))'
    )
    assert _codes(complete) == set()
    assert "external-footprint-library" not in {
        item.code for item in audit_project(complete.root).findings
    }
    assert plan_seal(complete.root).plan.changes == []


def test_embedded_models_need_their_data_in_the_file(complete):
    data = base64.b64encode(b"(\xb5/\xfd" + b"x" * 40).decode()
    entry = '(embedded_files (file (name "a.step") (type model) {}))'
    link = '(footprint "Parts:Pad" {} (model "kicad-embed://a.step"))'
    named = link.format(entry.format('(checksum "1")'))
    complete.board.write_text(f"(kicad_pcb (version 20241229) {named})")
    assert _codes(complete) == {"unstored-model"}
    complete.board.write_text(
        f"(kicad_pcb (version 20241229) {named} {entry.format(f'(data |{data}|)')})"
    )
    assert _codes(complete) == set()


MODELLED = (
    '(kicad_pcb (version 20241229) (footprint "Parts:Pad" (model "${{KICAD10_3DMODEL_DIR}}/{}")))'
)


@pytest.mark.parametrize(
    ("name", "codes"),
    [
        ("Resistor_SMD.3dshapes/R_0603_1608Metric.step", set()),
        ("Resistor_SMD.3dshapes/R_0603_1608Metric.wrl", set()),
        ("/Resistor_SMD.3dshapes/R_0603_1608Metric.step", set()),
        ("Connector_USB.3dshapes/USB_A_Connfly_DS1095.step", set()),
        ("Connector_USB.3dshapes/USB_A_Connfly_DS1098_Horizontal.step", {"nonportable-model"}),
        ("Capacitor_SMD.3dshapes/C_0603_1608Metric_Pad1.05x0.95mm_HandSolder.wrl", set()),
        ("Resistors_SMD.3dshapes/R_0603.wrl", set()),
        ("Pin_Headers.3dshapes/Pin_Header_Straight_1x02.wrl", set()),
        ("Connectors_WAGO.3dshapes/never drawn.wrl", set()),
        ("Resistors_SMD.3dshapes/mine.step", {"nonportable-model"}),
        ("Resistor_SMD.3dshapes/gone.step", {"missing-model"}),
        ("Resistor_SMD.3dshapes/mine.step", {"nonportable-model"}),
        ("Mine.3dshapes/mine.step", {"nonportable-model"}),
        ("mine.step", {"nonportable-model"}),
    ],
)
def test_only_the_models_that_kicad_ships_can_stay_in_its_folder(
    complete, monkeypatch, name, codes
):
    """Neither a folder variable that was changed nor a file added to KiCad's folder travels.

    A name that KiCad's own footprints use, now or in an older version, says nothing about a
    project, and neither does a folder of KiCad 4.
    """
    monkeypatch.setenv("KICAD10_3DMODEL_DIR", str(complete.machine))
    for mine in (
        "mine.step",
        "Mine.3dshapes/mine.step",
        "Resistor_SMD.3dshapes/mine.step",
        "Resistors_SMD.3dshapes/mine.step",
        "Connector_USB.3dshapes/USB_A_Connfly_DS1098_Horizontal.step",
    ):
        (complete.machine / mine).parent.mkdir(exist_ok=True)
        (complete.machine / mine).write_text("mine")
    complete.board.write_text(MODELLED.format(name))
    assert _codes(complete) == codes


def test_models_that_kicad_names_but_lacks_are_mentioned(complete):
    never, old = "Capacitor_SMD", "Resistors_SMD"
    part = "C_0603_1608Metric_Pad1.05x0.95mm_HandSolder"
    drawn = MODELLED.format("Resistor_SMD.3dshapes/R_0603_1608Metric.step")
    complete.board.write_text(drawn)
    assert verify_project(complete.root).undrawn_models == ()
    complete.board.write_text(MODELLED.format(f"{never}.3dshapes/{part}.wrl"))
    report = verify_project(complete.root)
    assert report.ok and report.undrawn_models == (part,)
    shown = CliRunner().invoke(app, ["verify", str(complete.root)])
    assert shown.exit_code == 0 and f"KiCad itself lacks the 3D model {part}." in shown.stdout
    complete.board.write_text(MODELLED.format(f"{old}.3dshapes/R_0603.wrl"))
    assert verify_project(complete.root).undrawn_models == ("R_0603",)


def test_the_list_of_models_belongs_to_the_projects_format(complete):
    """KiCad 9 may have saved it last, and nobody has a list for that."""
    text = complete.root.read_text()
    complete.root.write_text(
        text.replace("(version 20250114)", '(version 20250114) (generator_version "9.0")', 1)
    )
    complete.board.write_text(MODELLED.format("Resistor_SMD.3dshapes/R_0603_1608Metric.step"))
    assert _codes(complete) == set()


def test_stock_models_are_a_warning_without_a_list_for_this_kicad(complete, monkeypatch):
    monkeypatch.setattr("kicad_terrarium.core.model_files.stock_libraries", lambda _kicad: None)
    complete.board.write_text(MODELLED.format("Resistor_SMD.3dshapes/R_0603_1608Metric.step"))
    assert _codes(complete) == {"unchecked-models"} and _errors(complete) == set()


@pytest.mark.parametrize("copy", ["", '(lib_name "R_1")', '(lib_name "Old:R")'])
def test_a_part_without_its_symbols_copy_is_an_error(complete, copy):
    """KiCad draws and connects a part by the copy in its sheet, and never by the library."""
    placed = f'(symbol (lib_id "Parts:R") {copy} (property "Reference" "R7"))'
    complete.root.write_text(f"(kicad_sch (version 20250114) (lib_symbols) {placed})")
    report = verify_project(complete.root)
    assert [item.code for item in report.diagnostics] == ["missing-cache-symbol"]
    assert "R7" in report.diagnostics[0].message
    name = copy.partition('"')[2].partition('"')[0] or "Parts:R"
    complete.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "{name}")) {placed})'
    )
    assert _codes(complete) == set()


def test_files_that_kt_does_not_copy_are_a_warning(complete):
    placed = '(symbol (lib_id "Parts:R") (property "Reference" "U1") (property "Sim.Library" "{}"))'
    sheet = f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:R")) {placed})'
    (complete.project / "opamp.lib").write_text(".model")
    inside = ("opamp.lib", "${KIPRJMOD}/opamp.lib", "kicad-embed://opamp.lib")
    for file in (*inside, "${KICAD10_SYMBOL_DIR}/Simulation_SPICE.sp"):
        complete.root.write_text(sheet.format(file))
        assert _codes(complete) == set()
    for file in ("/Users/me/opamp.lib", "gone.lib", "${SPICE_LIB_DIR}/opamp.lib"):
        complete.root.write_text(sheet.format(file))
        assert _codes(complete) == {"external-simulation-model"} and _errors(complete) == set()
    complete.sheet("Parts:R")
    settings = {"pcbnew": {"page_layout_descr_file": "/Users/me/frame.kicad_wks"}, "schematic": {}}
    complete.root.with_suffix(".kicad_pro").write_text(json.dumps(settings))
    assert _codes(complete) == {"external-drawing-sheet"} and _errors(complete) == set()


def test_a_model_that_only_windows_finds_is_not_called_missing(complete):
    placed = '(symbol (lib_id "Parts:R") (property "Reference" "U1") (property "Sim.Library" "{}"))'
    (complete.project / "spice").mkdir()
    (complete.project / "spice/opamp.lib").write_text(".model")

    def said(written):
        file = placed.format(written.replace("\\", "\\\\"))
        complete.root.write_text(
            f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:R")) {file})'
        )
        return [item.message for item in verify_project(complete.root).diagnostics]

    assert said("spice/opamp.lib") == []
    [message] = said("spice\\opamp.lib")
    assert message == (
        "the simulation model of U1 is only found on Windows, because its path has backslashes: "
        "spice\\opamp.lib"
    )
    [message] = said("spice\\gone.lib")
    assert message == "the simulation model of U1 isn't in the project: spice\\gone.lib"


def test_a_leftover_sheet_is_not_checked_in_place_of_the_real_one(complete):
    """Its good result would be taken for the project's, for example in CI."""
    complete.sheet("Elsewhere:R", path=complete.project / "main.kicad_sch")
    sheets = {"schematic": {"top_level_sheets": [{"filename": "main.kicad_sch"}]}}
    complete.root.with_suffix(".kicad_pro").write_text(json.dumps(sheets))
    report = verify_project(complete.root)
    assert _codes(complete) == {"invalid-project"} and not report.ok
    assert "opens main.kicad_sch" in report.diagnostics[0].message


def test_a_board_that_is_spelled_differently_is_reported(complete):
    complete.board.unlink()
    (complete.project / "Board.kicad_pcb").write_text("(kicad_pcb)")
    assert _codes(complete) == {"wrong-spelling"}


@pytest.mark.parametrize("written", ["old:", "N/A", ":R_0603"])
@pytest.mark.parametrize("before_kicad_7", [False, True])
def test_a_power_symbol_needs_no_footprint_whatever_its_field_says(
    complete, written, before_kicad_7
):
    """KiCad 6 kept the reference and the footprint of every part in the top sheet as well."""
    field = "" if before_kicad_7 else f'(property "Footprint" "{written}")'
    placed = f'(symbol (lib_id "Parts:R") (property "Reference" "NAME"){field})'
    listed = f'(symbol_instances (path "/1" (reference "NAME") (footprint "{written}")))'
    sheet = (
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:R")) {placed}'
        f" {listed * before_kicad_7})"
    )
    complete.root.write_text(sheet.replace("NAME", "#PWR01"))
    assert _codes(complete) == set()
    plan_seal(complete.root).plan.apply()
    complete.root.write_text(sheet.replace("NAME", "R1"))
    assert _codes(complete) == {"invalid-footprint-id"}


def test_a_note_in_place_of_a_footprint_only_matters_on_the_board(complete):
    placed = '(symbol (lib_id "Parts:R") (on_board {}) {} (property "Reference" "H1"))'
    sheet = f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:R")) {placed})'
    field = '(property "Footprint" "N/A")'
    complete.root.write_text(sheet.format("no", field))
    assert _codes(complete) == set()
    complete.root.write_text(sheet.format("yes", field))
    report = verify_project(complete.root)
    assert [item.message for item in report.diagnostics] == [
        "H1: the footprint 'N/A' doesn't say which library it is from"
    ]


def _unpack(workspace, *names):
    (workspace.project / "library/Parts.kicad_sym").unlink()
    folder = workspace.project / "library/Parts.kicad_symdir"
    for name in names:
        workspace.library(folder / name, "R")
    workspace.table(("Parts", "${KIPRJMOD}/library/Parts.kicad_symdir", ""))
    return folder


def test_an_unpacked_library_is_only_its_own_folder(complete):
    folder = _unpack(complete, "R.kicad_sym")
    assert _codes(complete) == set()
    (folder / "sub").mkdir()
    (folder / "R.kicad_sym").rename(folder / "sub/R.kicad_sym")
    assert _codes(complete) == {"missing-symbol"}


def test_a_mac_metadata_file_breaks_an_unpacked_library_in_kicad_too(complete):
    folder = _unpack(complete, "R.kicad_sym")
    (folder / "._R.kicad_sym").write_bytes(b"\x00\x05\x16\x07")
    assert _codes(complete) == {"invalid-library"}


def test_a_library_member_that_is_a_link_out_of_the_project_is_an_error(complete):
    folder = _unpack(complete, "Q.kicad_sym")
    (folder / "R.kicad_sym").symlink_to(complete.library(complete.machine / "R.kicad_sym", "R"))
    (folder / "Q.kicad_sym").unlink()
    assert _codes(complete) == {"external-path", "missing-symbol"}


def test_links_that_stay_inside_the_project_are_fine(complete):
    library = complete.project / "library"
    (library / "Parts.kicad_sym").rename(library / "Real.kicad_sym")
    (library / "Parts.kicad_sym").symlink_to("Real.kicad_sym")
    assert _codes(complete) == set()
    (library / "Parts.kicad_sym").unlink()
    (library / "Parts.kicad_sym").symlink_to(library / "Real.kicad_sym")
    assert _codes(complete) == {"external-path"}


def test_a_footprint_name_has_to_match_its_file_exactly(complete):
    complete.sheet("Parts:R", footprint="Parts:pad")
    assert _codes(complete) == {"missing-footprint"}


OVERRIDES = {
    "instance": '(instances (project "board" (path "/1" (footprint "Other:Pad"))))',
    "default": '(default_instance (footprint "Other:Pad"))',
    "variant": '(instances (project "board" (path "/1" (variant (name "B")'
    ' (field (name "Footprint") (value "Other:Pad"))))))',
}


@pytest.mark.parametrize("where", sorted(OVERRIDES))
def test_footprints_given_only_to_an_instance_or_a_variant_count(complete, where):
    symbol = f'(symbol (lib_id "Parts:R") {OVERRIDES[where]})'
    complete.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:R")) {symbol})'
    )
    assert _codes(complete) == {"external-library"}


def test_forms_without_quotes_are_not_skipped(complete):
    complete.root.write_text(
        "(kicad_sch (version 20250114) (lib_symbols (symbol Elsewhere:R))"
        " (symbol (lib_id Elsewhere:R) (property Footprint Parts:Pad)))"
    )
    assert _codes(complete) == {"external-library"}
    complete.sheet("Parts:R")
    complete.board.write_text("(kicad_pcb (version 20241229) (module Elsewhere:Pad))")
    assert _codes(complete) == {"external-library"}


@pytest.mark.parametrize(
    ("child", "codes"),
    [
        ("sub.kicad_sch", {"external-library"}),
        ("{project}/sub.kicad_sch", {"external-library", "absolute-path"}),
        ("Sub.kicad_sch", {"external-library", "wrong-spelling"}),
        ("gone.kicad_sch", {"missing-path"}),
    ],
)
def test_every_sheet_is_followed_or_reported(complete, child, codes):
    """A disk that tells upper and lower case apart can't open the sheet with the wrong spelling."""
    complete.sheet("Elsewhere:R", path=complete.project / "sub.kicad_sch")
    complete.sheet("Parts:R", extra=SHEET.format(child.format(project=complete.project.as_posix())))
    if child == "Sub.kicad_sch" and not (complete.project / child).exists():
        codes = {"wrong-spelling"}
    assert _codes(complete) == codes


def test_a_board_that_kicad_cannot_open_is_an_error(complete):
    complete.board.write_text("(kicad_pcb (version 20991231))")
    assert _codes(complete) == {"invalid-board"}
    complete.board.write_text("(kicad_sch)")
    assert _codes(complete) == {"invalid-board"}
    complete.board.unlink()
    complete.board.symlink_to(complete.machine / "board.kicad_pcb")
    assert _codes(complete) == {"external-board"}


def test_a_schematic_from_an_unknown_kicad_is_an_error(complete):
    text = complete.root.read_text()
    complete.root.write_text(text.replace("(kicad_sch", "(kicad_sch (version 20991231)", 1))
    assert "unknown-format" in _codes(complete)


@pytest.mark.skipif(os.name != "posix", reason="needs a file nobody may read")
def test_a_file_that_cannot_be_opened_is_an_error(complete):
    library = complete.project / "library/Parts.kicad_sym"
    library.chmod(0)
    try:
        assert "invalid-library" in _codes(complete)
    finally:
        library.chmod(0o600)

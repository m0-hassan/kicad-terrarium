"""A part brings its footprint and its 3D models along when it is copied."""

import hashlib
import json
import os
import re

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.companions import Companion, Preview, Previews, State
from kicad_terrarium.core.config import Config
from kicad_terrarium.core.definitions import own_footprint
from kicad_terrarium.core.extract import held_definitions
from kicad_terrarium.core.library import choose_source, find_symbol_sources
from kicad_terrarium.core.sources import WorkflowError
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_pluck, plan_seal, plan_sprout

PAD = '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))'
OTHER_PAD = PAD.replace("(size 1 1)", "(size 2 2)")
KICADS = "Package_TO_SOT_SMD:SOT-23-6"
MANAGED = '(descr "Managed by kicad-terrarium; mode=workbench; source=Parts")'


def _part(name, footprint, parent=""):
    """A symbol that asks for a footprint. None leaves the field out."""
    extends = f' (extends "{parent}")' if parent else ""
    field = "" if footprint is None else f' (property "Footprint" "{footprint}" (at 0 0 0))'
    return f'(symbol "{name}"{extends}{field})'


def _model(path):
    return f'{PAD} (model "{path}" (offset (xyz 0 0 0)))'


def _digest(content, suffix=".step"):
    return hashlib.sha256(suffix.encode() + b"\0" + content.encode()).hexdigest()[:12]


@pytest.fixture
def vault(workspace):
    folder = workspace.machine / "vault"
    folder.mkdir()
    return folder


@pytest.fixture
def source(workspace):
    """Somebody's library with one part, its footprint and its 3D model."""
    folder = workspace.machine / "lib"
    (folder / "Parts.3dshapes").mkdir(parents=True)
    (folder / "Parts.3dshapes/SOT.step").write_text("a model")
    workspace.footprint(folder / "Parts.pretty", "SOT", _model("../Parts.3dshapes/SOT.step"))
    return workspace.library(folder / "Parts.kicad_sym", _part("A", "Parts:SOT"))


def _sprout(source, vault, symbol="A", **options):
    [chosen] = find_symbol_sources(source, symbol)
    result = plan_sprout(chosen, vault, **options)
    result.plan.apply()
    return result


def _pluck(source, root, symbol="A"):
    [chosen] = find_symbol_sources(source, symbol)
    result = plan_pluck(chosen, root)
    result.plan.apply()
    return result


def _files(folder):
    return {
        path.relative_to(folder).as_posix(): path.read_text()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


@pytest.mark.parametrize(
    ("asked", "place"),
    [
        ("Parts:SOT", "lib/Parts.pretty"),
        ("Parts:SOT", "lib/Parts"),
        ("Parts:SOT", "Parts.pretty"),
        ("footprint:SOT", "footprint"),
        ("SOT", "lib/Parts.pretty"),
        ("SOT", "lib/footprints.pretty"),
        ("SOT", "lib"),
        ("Elsewhere:SOT", "lib"),
    ],
)
@pytest.mark.parametrize("library", ["Parts.kicad_sym", "Parts.kicad_symdir/A.kicad_sym"])
def test_a_footprint_comes_along_from_wherever_people_keep_it(
    workspace, vault, asked, place, library
):
    file = workspace.library(workspace.machine / "lib" / library, _part("A", asked))
    module = workspace.footprint(workspace.machine / place, "SOT", PAD)

    [footprint] = _sprout(file.parent if file.stem == "A" else file, vault).footprints

    assert footprint == Companion("A", asked, State.COPIED, "Parts:SOT")
    assert _part("A", "Parts:SOT") in (vault / "Parts.kicad_sym").read_text()
    assert (vault / "Parts.pretty/SOT.kicad_mod").read_text() == module.read_text()


@pytest.mark.parametrize("enabled", [True, False])
def test_the_users_own_list_of_libraries_is_the_last_place(workspace, vault, enabled):
    source = workspace.library(workspace.machine / "lib/Parts.kicad_sym", _part("A", "Mine:SOT"))
    workspace.footprint(workspace.machine / "far/away.pretty", "SOT", PAD)
    off = "" if enabled else "(disabled)"
    row = ("Mine", workspace.machine / "far/away.pretty", off)
    workspace.table(row, kind="fp", where="machine")

    [footprint] = _sprout(source, vault).footprints
    assert footprint.state is (State.COPIED if enabled else State.MISSING)

    workspace.footprint(workspace.machine / "lib/Mine.pretty", "SOT", OTHER_PAD)
    second = workspace.machine / "second"
    _sprout(source, second)
    assert OTHER_PAD in (second / "Parts.pretty/SOT.kicad_mod").read_text()


def test_a_borrowed_part_brings_what_only_the_project_knows_about(workspace, vault):
    """Its table says where the footprint is, and the path to the 3D model starts there."""
    outside = workspace.machine / "lib/Parts.kicad_sym"
    workspace.library(outside, _part("A", "Pads:SOT"))
    workspace.table(("Parts", "${KIPRJMOD}/../machine/lib/Parts.kicad_sym", ""))
    folder = workspace.machine / "far/away.pretty"
    workspace.footprint(folder, "SOT", _model("${KIPRJMOD}/3d/SOT.step"))
    workspace.table(("Pads", folder, ""), kind="fp")
    (workspace.project / "3d").mkdir()
    (workspace.project / "3d/SOT.step").write_text("a model")
    workspace.sheet("Parts:A", footprint="Pads:SOT")

    plan_sprout(choose_source(workspace.root, "A"), vault).plan.apply()

    assert _part("A", "Parts:SOT") in (vault / "Parts.kicad_sym").read_text()
    [module] = (vault / "Parts.pretty").iterdir()
    assert _model("../Parts.3dshapes/SOT.step") in module.read_text()
    assert (vault / "Parts.3dshapes/SOT.step").read_text() == "a model"


@pytest.mark.parametrize(
    ("row", "folder"),
    [("Own", "fp/any.pretty"), ("Terrarium__Own", "library/terrarium/footprints/Own.pretty")],
)
def test_a_project_says_itself_where_its_footprints_are(workspace, vault, row, folder):
    source = workspace.library(workspace.project / "library/Parts.kicad_sym", _part("A", "Own:SOT"))
    workspace.footprint(workspace.project / folder, "SOT", PAD)
    workspace.footprint(workspace.project / "library/Own.pretty", "SOT", OTHER_PAD)
    workspace.table((row, f"${{KIPRJMOD}}/{folder}", ""), kind="fp")

    [footprint] = _sprout(source, vault).footprints

    assert footprint.name == "Parts:SOT"
    assert OTHER_PAD not in (vault / "Parts.pretty/SOT.kicad_mod").read_text()


def test_what_comes_with_kicad_stays_there(workspace, vault):
    library, _colon, name = KICADS.partition(":")
    source = workspace.library(workspace.machine / "lib/Parts.kicad_sym", _part("A", KICADS))
    workspace.footprint(workspace.machine / f"lib/{library}.pretty", name, PAD)

    result = _sprout(source, vault)
    assert result.footprints == [Companion("A", KICADS, State.KICADS, KICADS)]
    assert list(_files(vault)) == ["Parts.kicad_sym"]
    assert _part("A", KICADS) in (vault / "Parts.kicad_sym").read_text()

    [footprint] = _pluck(vault, workspace.root).footprints
    assert footprint.state is State.KICADS
    assert not (workspace.project / "fp-lib-table").exists()


@pytest.fixture
def renamed(workspace, monkeypatch):
    """Another project's own name for KiCad's library, and a part of it that uses the name."""
    library, _colon, name = KICADS.partition(":")
    shipped = workspace.machine / "share/footprints"
    workspace.footprint(shipped / f"{library}.pretty", name, PAD)
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(shipped.parent))
    monkeypatch.setattr("kicad_terrarium.core.companions.edited_parts", lambda *_: ())
    folder = workspace.machine / "other"
    folder.mkdir()
    (folder / "other.kicad_pro").write_text("{}")
    workspace.sheet(path=folder / "other.kicad_sch")
    row = f'(name "Pinned")(type "KiCad")(uri "${{KICAD10_FOOTPRINT_DIR}}/{library}.pretty")'
    (folder / "fp-lib-table").write_text(f"(fp_lib_table (version 7) (lib {row}))")
    return workspace.library(folder / "Parts.kicad_sym", _part("A", f"Pinned:{name}"))


def test_a_name_that_only_one_project_has_for_kicads_library_stays_there(renamed, workspace):
    """The other project has never heard of it, so its part would have no footprint."""
    [footprint] = _pluck(renamed, workspace.root).footprints
    assert (footprint.state, footprint.name) == (State.KICADS, KICADS)
    copy = workspace.project / "library/terrarium/Parts.kicad_sym"
    assert _part("A", KICADS) in copy.read_text()
    assert _pluck(renamed, workspace.root).plan.changes == []


def test_where_kicads_name_means_another_library_the_footprint_comes_along(renamed, workspace):
    library, _colon, name = KICADS.partition(":")
    own = workspace.project / "own.pretty"
    workspace.footprint(own, name, OTHER_PAD)
    workspace.table((library, "${KIPRJMOD}/own.pretty", ""), kind="fp")
    [footprint] = _pluck(renamed, workspace.root).footprints
    assert footprint.state is State.COPIED
    assert footprint.name.endswith(f"Parts:{name}")


def test_a_library_that_only_has_the_name_of_kicads_is_somebodys_own(workspace, vault):
    library, _colon, name = KICADS.partition(":")
    source = workspace.library(workspace.machine / "lib/Parts.kicad_sym", _part("A", KICADS))
    own = workspace.machine / "own.pretty"
    workspace.footprint(own, name, PAD)
    workspace.table((library, own, ""), kind="fp", where="machine")
    [footprint] = _sprout(source, vault).footprints
    assert (footprint.state, footprint.name) == (State.COPIED, f"Parts:{name}")


def test_a_part_comes_without_a_footprint_that_is_not_here(workspace, vault):
    source = workspace.library(workspace.machine / "lib/Parts.kicad_sym", _part("A", "Lost:SOT"))
    workspace.footprint(workspace.machine / "lib/Lost.pretty", "SOT-1", PAD)
    workspace.footprint(workspace.machine / "lib/footprints.pretty", "SOT", PAD)

    result = _sprout(source, vault)

    assert result.footprints == [Companion("A", "Lost:SOT", State.MISSING, "Lost:SOT")]
    assert list(_files(vault)) == ["Parts.kicad_sym"]
    assert _part("A", "Lost:SOT") in (vault / "Parts.kicad_sym").read_text()

    workspace.footprint(workspace.machine / "lib/Lost.pretty", "SOT", PAD)
    [footprint] = _sprout(source, vault).footprints
    assert footprint.name == "Parts:SOT"
    assert _part("A", "Parts:SOT") in (vault / "Parts.kicad_sym").read_text()
    assert _part("A", "Lost:SOT") not in (vault / "Parts.kicad_sym").read_text()


@pytest.mark.parametrize("asked", [None, "", "~", "N/A", "../SOT", "a|b:SOT", ":SOT", "Parts:"])
def test_a_part_that_names_no_footprint_is_copied_as_it_is(workspace, vault, asked):
    workspace.footprint(workspace.machine / "lib/Parts.pretty", "SOT", PAD)
    source = workspace.library(workspace.machine / "lib/Parts.kicad_sym", _part("A", asked))
    assert _sprout(source, vault).footprints == [Companion("A", asked or "", State.NONE, "")]
    assert _files(vault).keys() == {"Parts.kicad_sym"}
    assert _part("A", asked) in (vault / "Parts.kicad_sym").read_text()


def test_only_the_name_of_the_footprint_changes_in_a_symbol(workspace, vault):
    block = (
        '(symbol "A"\r\n   (property  "Footprint"\t"" (at 0 0 0))\r\n'
        '  (property "Footprint" Mine:SOT (at 0 0 0) (hide yes)) (text "Mine:SOT" (at 0 0 0))\r\n'
        '  (property "Description" "asks for Mine:SOT"))'
    )
    file = workspace.machine / "lib/Parts.kicad_sym"
    workspace.library(file, "B")
    file.write_bytes(f"(kicad_symbol_lib (version 20251024)\r\n{block}\r\n)\r\n".encode())
    workspace.footprint(workspace.machine / "lib/Mine.pretty", "SOT", PAD)
    _sprout(file, vault)
    written = (vault / "Parts.kicad_sym").read_bytes().decode()
    expected = block.replace(" Mine:SOT (at", ' "Parts:SOT" (at')
    assert expected.replace("\r\n", "\n") in written.replace("\r\n", "\n")


@pytest.mark.parametrize("own", [None, "", "Parts:SOT", "Parts:QFN"])
def test_a_derived_part_brings_what_it_and_its_parents_ask_for(workspace, vault, own):
    folder = workspace.machine / "lib"
    source = workspace.library(
        folder / "Parts.kicad_sym", _part("Base", "Parts:SOT"), _part("A", own, "Base")
    )
    workspace.footprint(folder / "Parts.pretty", "SOT", PAD)
    workspace.footprint(folder / "Parts.pretty", "QFN", OTHER_PAD)

    result = _sprout(source, vault, library="mine")

    names = ["mine:SOT", *([own.replace("Parts", "mine")] if own else [])]
    assert [item.name for item in result.footprints] == names
    text = (vault / "mine.kicad_sym").read_text()
    assert _part("Base", "mine:SOT") in text
    assert _part("A", own and own.replace("Parts", "mine"), "Base") in text
    assert {path.stem for path in (vault / "mine.pretty").iterdir()} == {
        name.partition(":")[2] for name in names
    }


@pytest.mark.parametrize("library", [None, "sensors/air"])
def test_everything_about_a_part_is_side_by_side_in_the_vault(source, vault, library):
    result = _sprout(source, vault, library=library)
    place = library or "Parts"
    name = place.rpartition("/")[2]
    files = _files(vault)
    assert files.keys() == {
        f"{place}.kicad_sym",
        f"{place}.pretty/SOT.kicad_mod",
        f"{place}.3dshapes/SOT.step",
    }
    assert _part("A", f"{name}:SOT") in files[f"{place}.kicad_sym"]
    assert _model(f"../{name}.3dshapes/SOT.step") in files[f"{place}.pretty/SOT.kicad_mod"]
    [footprint] = result.footprints
    assert footprint.models == (f"../{name}.3dshapes/SOT.step",)

    assert _sprout(source, vault, library=library).plan.changes == []
    assert _files(vault) == files


def test_a_vault_can_be_a_single_file(source, workspace):
    vault = workspace.machine / "mine/All.kicad_sym"
    _sprout(source, vault)
    assert _files(vault.parent).keys() == {
        "All.kicad_sym",
        "All.pretty/SOT.kicad_mod",
        "All.3dshapes/SOT.step",
    }
    assert _part("A", "All:SOT") in vault.read_text()
    [footprint] = _pluck(vault, workspace.root).footprints
    assert footprint.name == "Terrarium__All:SOT"


@pytest.mark.parametrize("name", ["SOT", "sot"])
def test_another_footprint_with_the_name_is_never_replaced(source, vault, workspace, name):
    workspace.footprint(vault / "Parts.pretty", name, OTHER_PAD)
    before = _files(vault)
    with pytest.raises(WorkflowError, match="is another footprint than .* with --library"):
        _sprout(source, vault)
    assert _files(vault) == before

    assert _sprout(source, vault, library="second").footprints[0].name == "second:SOT"
    with pytest.raises(WorkflowError, match="is another footprint than .*; rename one of the two,"):
        _sprout(source, workspace.library(vault / "Parts.kicad_sym"))

    workspace.footprint(workspace.project / "library/terrarium/footprints/Parts.pretty", name)
    row = ("Terrarium__Parts", "${KIPRJMOD}/library/terrarium/footprints/Parts.pretty", MANAGED)
    workspace.table(row, kind="fp")
    with pytest.raises(WorkflowError, match="is another footprint than .* that nothing needs, and"):
        _pluck(source, workspace.root)


@pytest.mark.parametrize("copied", ["nothing", "symbol", "footprint", "both"])
def test_a_copy_from_before_gets_what_it_lacks(source, vault, workspace, copied):
    """Older versions of kt copied the symbol alone, and people copy footprints themselves."""
    if copied in {"symbol", "both"}:
        workspace.library(vault / "Parts.kicad_sym", "Kept", _part("A", "Old:SOT"))
        source.write_text(source.read_text().replace("Parts:SOT", "Old:SOT"))
        (source.parent / "Parts.pretty").rename(source.parent / "Old.pretty")
    if copied in {"footprint", "both"}:
        module = next(source.parent.rglob("SOT.kicad_mod")).read_text()
        windows = module.replace("\n", "\r\n").encode()
        workspace.footprint(vault / "Parts.pretty", "SOT").write_bytes(windows)
    _sprout(source, vault)
    files = _files(vault)
    assert _part("A", "Parts:SOT") in files["Parts.kicad_sym"]
    assert "Old:SOT" not in files["Parts.kicad_sym"]
    assert ('"Kept"' in files["Parts.kicad_sym"]) is (copied in {"symbol", "both"})
    assert "../Parts.3dshapes/SOT.step" in files["Parts.pretty/SOT.kicad_mod"]
    assert files["Parts.3dshapes/SOT.step"] == "a model"


def test_a_symbol_that_somebody_changed_stays_a_conflict(source, vault, workspace):
    changed = _part("A", "Parts:SOT").replace("(at 0 0 0)", "(at 1 0 0)")
    workspace.library(vault / "Parts.kicad_sym", changed)
    with pytest.raises(ValueError, match="different definitions for: A"):
        _sprout(source, vault)
    assert _files(vault).keys() == {"Parts.kicad_sym"}


@pytest.mark.parametrize("there", [True, False])
def test_a_footprint_that_was_copied_elsewhere_counts(source, vault, workspace, there):
    """The vault moves between computers, and the source's footprint may only be on one."""
    source.write_text(source.read_text().replace("Parts:SOT", "Far:SOT"))
    (source.parent / "Parts.pretty").rename(source.parent / "Far.pretty")
    _sprout(source, vault)
    (source.parent / "Far.pretty/SOT.kicad_mod").unlink()
    if not there:
        (vault / "Parts.pretty/SOT.kicad_mod").unlink()

    result = _sprout(source, vault)

    assert result.plan.changes == []
    [footprint] = result.footprints
    assert footprint.name == "Parts:SOT"
    assert footprint.state is (State.COPIED if there else State.MISSING)


ESCAPED = pytest.param("ESCAPED", marks=pytest.mark.skipif(os.sep == "/", reason="only Windows"))


@pytest.mark.parametrize("written", ["models/x.step", "ABSOLUTE", ESCAPED, "${MINE}/x.step"])
def test_a_model_comes_along_from_wherever_the_footprint_finds_it(
    workspace, vault, monkeypatch, written
):
    folder = workspace.machine / "lib"
    source = workspace.library(folder / "Parts.kicad_sym", _part("A", "Parts:SOT"))
    model = folder / "Parts.pretty/models/x.step"
    model.parent.mkdir(parents=True)
    model.write_text("a model")
    monkeypatch.setenv("MINE", str(model.parent))
    absolute = {"ABSOLUTE": model.as_posix(), "ESCAPED": str(model).replace("\\", "\\\\")}
    path = absolute.get(written, written)
    workspace.footprint(folder / "Parts.pretty", "SOT", _model(path))
    _sprout(source, vault)
    assert (vault / "Parts.3dshapes/x.step").read_text() == "a model"
    assert _model("../Parts.3dshapes/x.step") in (vault / "Parts.pretty/SOT.kicad_mod").read_text()


@pytest.mark.parametrize(
    "written", ["${KIPRJMOD}/3d/x.step", "${MODELS}/x.step", "3d/x.step", "3d\\\\x.step"]
)
def test_a_projects_own_paths_are_read_in_that_project(workspace, vault, tmp_path, written):
    other = tmp_path / "other"
    (other / "3d").mkdir(parents=True)
    (other / "3d/x.step").write_text("a model")
    settings = {"text_variables": {"MODELS": "${KIPRJMOD}/3d"}}
    (other / "other.kicad_pro").write_text(json.dumps(settings))
    (other / "other.kicad_sch").write_text("(kicad_sch (version 20250114))")
    source = workspace.library(other / "library/Parts.kicad_sym", _part("A", "Parts:SOT"))
    workspace.footprint(other / "library/Parts.pretty", "SOT", _model(written))
    (workspace.project / "3d").mkdir()
    (workspace.project / "3d/x.step").write_text("another model")

    [footprint] = _pluck(source, workspace.root).footprints

    [path] = footprint.models
    copy = workspace.project / path.removeprefix("${KIPRJMOD}/")
    assert copy.read_text() == "a model"


def test_models_of_kicad_and_inside_the_footprint_stay_as_they_are(workspace, vault):
    shipped = "${KICAD10_3DMODEL_DIR}/Package_TO_SOT_SMD.3dshapes/SOT-23-6.step"
    nobodys = "${KISYS3DMOD}/Housings_SOIC.3dshapes/SOIC-8_3.9x4.9mm_Pitch1.27mm.wrl"
    inside = "kicad-embed://x.step"
    folder = workspace.machine / "lib"
    source = workspace.library(folder / "Parts.kicad_sym", _part("A", "Parts:SOT"))
    body = "".join(f'(model "{path}")' for path in (shipped, nobodys, inside))
    module = workspace.footprint(folder / "Parts.pretty", "SOT", body)
    [footprint] = _sprout(source, vault).footprints
    assert (vault / "Parts.pretty/SOT.kicad_mod").read_text() == module.read_text()
    assert not (vault / "Parts.3dshapes").exists()
    assert footprint.models == (inside,)
    assert footprint.kicad_models == (shipped,)
    assert footprint.missing_models == ()


def test_a_model_that_is_not_here_is_named_and_can_come_later(source, vault):
    model = source.parent / "Parts.3dshapes/SOT.step"
    model.unlink()
    [footprint] = _sprout(source, vault).footprints
    assert footprint.state is State.COPIED
    assert footprint.missing_models == ("../Parts.3dshapes/SOT.step",)
    assert footprint.models == ()

    model.write_text("a model")
    [footprint] = _sprout(source, vault, library="other").footprints
    assert footprint.models == ("../other.3dshapes/SOT.step",)
    [footprint] = _sprout(source, vault).footprints
    assert footprint.models == ("../Parts.3dshapes/SOT.step",)
    assert (vault / "Parts.3dshapes/SOT.step").read_text() == "a model"


@pytest.mark.parametrize(
    ("there", "content"),
    [("SOT.step", "another model"), ("sot.STEP", "another model"), ("sot.STEP", "a model")],
)
def test_two_models_with_one_name_can_be_in_the_vault(source, vault, there, content):
    """Names that only differ in case are one name on most Mac and Windows disks."""
    folder = vault / "Parts.3dshapes"
    folder.mkdir()
    (folder / there).write_text(content)
    [footprint] = _sprout(source, vault).footprints
    name = f"SOT-{_digest('a model')}.step"
    assert footprint.models == (f"../Parts.3dshapes/{name}",)
    assert _files(folder) == {there: content, name: "a model"}
    assert _sprout(source, vault).plan.changes == []


def test_a_drawing_brings_the_exact_model_beside_it(source, vault, workspace):
    folder = source.parent / "Parts.3dshapes"
    (folder / "SOT.wrl").write_text("a drawing")
    workspace.footprint(source.parent / "Parts.pretty", "SOT", _model("../Parts.3dshapes/SOT.wrl"))
    _sprout(source, vault)
    assert (vault / "Parts.3dshapes/SOT.wrl").read_text() == "a drawing"
    assert (vault / "Parts.3dshapes/SOT.step").read_text() == "a model"


def test_a_model_path_with_two_meanings_stops_the_copy(workspace, vault):
    library = workspace.project / "library"
    source = workspace.library(library / "Parts.kicad_sym", _part("A", "Parts:SOT"))
    workspace.footprint(library / "Parts.pretty", "SOT", _model("x.step"))
    (library / "Parts.pretty/x.step").write_text("one")
    (workspace.project / "x.step").write_text("two")
    with pytest.raises(WorkflowError, match=r"^3D model x\.step could be either of two"):
        _sprout(source, vault)
    assert _files(vault) == {}


@pytest.mark.parametrize("text", ["(footprint", "(kicad_footprint_lib)", "(kicad_pcb)", ""])
def test_a_broken_footprint_stops_the_copy_and_is_named(source, vault, text):
    module = source.parent / "Parts.pretty/SOT.kicad_mod"
    module.write_text(text)
    with pytest.raises(WorkflowError, match=r"cannot read the footprint .*SOT\.kicad_mod: "):
        _sprout(source, vault)
    assert _files(vault) == {}


def test_a_plucked_part_is_complete_and_stays_through_a_seal(source, workspace):
    result = _pluck(source, workspace.root)
    files = _files(workspace.project)
    module = files["library/terrarium/footprints/Parts.pretty/SOT.kicad_mod"]
    model = f"library/terrarium/models/Terrarium__Parts/SOT-{_digest('a model')}.step"
    assert files[model] == "a model"
    assert _model(f"${{KIPRJMOD}}/{model}") in module
    symbols = files["library/terrarium/Parts.kicad_sym"]
    assert _part("A", "Terrarium__Parts:SOT") in symbols
    table = files["fp-lib-table"]
    assert '(name "Terrarium__Parts")' in table and "(hidden)" not in table
    assert "${KIPRJMOD}/library/terrarium/footprints/Parts.pretty" in table
    [footprint] = result.footprints
    assert footprint.models == (f"${{KIPRJMOD}}/{model}",)
    assert verify_project(workspace.root).ok
    assert _pluck(source, workspace.root).plan.changes == []
    assert plan_seal(workspace.root).plan.changes == []

    workspace.sheet("Terrarium__Parts:A", footprint="Terrarium__Parts:SOT")
    workspace.board.write_text(
        module.replace('"SOT"', '"Terrarium__Parts:SOT"', 1).join(
            ["(kicad_pcb (version 20241229) ", ")"]
        )
    )
    assert verify_project(workspace.root).ok
    assert plan_seal(workspace.root).plan.changes == []


@pytest.mark.parametrize("group", ["", "sensors/"])
def test_a_part_from_a_sealed_project_gets_its_old_names_back(
    source, workspace, vault, tmp_path, group
):
    """No trace of kt's own folder or of the digest stays with a part that moves on."""
    start = _sprout(source, vault, library=f"{group}Air").destination.parents[len(group) and 1]
    _pluck(start, workspace.root)

    other = tmp_path / "other"
    other.mkdir()
    (other / "other.kicad_pro").write_text("{}")
    (other / "other.kicad_sch").write_text("(kicad_sch (version 20250114))")
    result = _pluck(workspace.project, other / "other.kicad_sch")
    assert result.nickname == f"Terrarium__{group.replace('/', '__')}Air"
    assert result.footprints[0].name == f"{result.nickname}:SOT"
    assert (other / f"library/terrarium/{group}Air.kicad_sym").is_file()
    assert (other / f"library/terrarium/footprints/{group}Air.pretty/SOT.kicad_mod").is_file()
    assert verify_project(other / "other.kicad_sch").ok

    fresh = workspace.machine / "fresh"
    fresh.mkdir()
    _sprout(other, fresh)
    assert _files(fresh) == {
        "Air.kicad_sym": (start / f"{group}Air.kicad_sym").read_text(),
        "Air.pretty/SOT.kicad_mod": (start / f"{group}Air.pretty/SOT.kicad_mod").read_text(),
        "Air.3dshapes/SOT.step": "a model",
    }


@pytest.mark.parametrize("asked", ["Pads:SOT", "Parts:SOT", KICADS])
def test_a_part_that_came_with_a_seal_is_recognised(workspace, asked):
    """``seal`` names a footprint library after the original and not after the symbol's library."""
    name = asked.partition(":")[2]
    symbols, pads = "library/terrarium/Parts.kicad_sym", "library/terrarium/footprints/Pads.pretty"
    workspace.library(workspace.project / symbols, _part("A", f"Terrarium__Pads:{name}"))
    module = workspace.footprint(workspace.project / pads, name, PAD)
    workspace.table(("Terrarium__Parts", f"${{KIPRJMOD}}/{symbols}", MANAGED))
    workspace.table(("Terrarium__Pads", f"${{KIPRJMOD}}/{pads}", ""), kind="fp")
    source = workspace.library(workspace.machine / "Parts.kicad_sym", _part("A", asked))

    result = _pluck(source, workspace.root)
    assert result.plan.changes == []
    assert result.footprints == [Companion("A", asked, State.COPIED, f"Terrarium__Pads:{name}")]

    module.unlink()
    result = _pluck(source, workspace.root)
    if asked == KICADS:
        assert result.footprints == [Companion("A", asked, State.KICADS, asked)]
        assert _part("A", asked) in (workspace.project / symbols).read_text()
    else:
        lost = Companion("A", asked, State.MISSING, f"Terrarium__Pads:{name}")
        assert result.footprints == [lost]
        assert result.plan.changes == []


def _borrow(workspace, asked, folder):
    """Let the design take the part from a library elsewhere on this computer."""
    source = workspace.library(folder / "Parts.kicad_sym", _part("A", asked))
    workspace.footprint(folder / "Pads.pretty", "SOT", PAD)
    workspace.table(("Parts", source, ""), where="machine")
    workspace.table(("Pads", folder / "Pads.pretty", ""), kind="fp", where="machine")
    workspace.sheet("Parts:A", footprint="Pads:SOT")
    return source


def test_a_sealed_footprint_that_the_library_has_corrected_is_not_called_up_to_date(workspace):
    source = _borrow(workspace, "Pads:SOT", workspace.machine)
    plan_seal(workspace.root).plan.apply()
    assert _pluck(source, workspace.root).plan.changes == []

    workspace.footprint(workspace.machine / "Pads.pretty", "SOT", OTHER_PAD)
    before = workspace.snapshot()
    with pytest.raises(WorkflowError, match="is another footprint than"):
        _pluck(source, workspace.root)
    assert workspace.snapshot() == before


def test_a_part_that_the_design_takes_from_the_vault_is_there_already(workspace, vault):
    _borrow(workspace, "Pads:SOT", vault)
    result = plan_sprout(choose_source(workspace.root, "A"), vault)
    assert result.plan.changes == []
    assert result.footprints == [Companion("A", "Pads:SOT", State.COPIED, "Pads:SOT")]


def test_a_vault_below_a_projects_folder_is_no_part_of_the_project(workspace, tmp_path):
    vault = workspace.project / "vault"
    workspace.library(vault / "Parts.kicad_sym", _part("A", "Parts:SOT"))
    workspace.footprint(vault / "Parts.pretty", "SOT", PAD)
    _pluck(vault, workspace.root)
    workspace.footprint(vault / "Parts.pretty", "SOT", OTHER_PAD)

    (tmp_path / "other").mkdir()
    other = workspace.sheet(path=tmp_path / "other/other.kicad_sch")
    other.with_suffix(".kicad_pro").write_text("{}")
    _pluck(vault, other)
    copy = other.parent / "library/terrarium/footprints/Parts.pretty/SOT.kicad_mod"
    assert OTHER_PAD in copy.read_text()


@pytest.mark.parametrize("newer", ["symbol", "footprint"])
def test_a_part_that_the_kicad_there_cannot_read_stays_out(source, vault, workspace, newer):
    if newer == "symbol":
        source.write_text(source.read_text().replace("20251024", "20261130"))
    else:
        workspace.footprint(source.parent / "Parts.pretty", "SOT", f"(version 20261031) {PAD}")
    before = workspace.snapshot()
    said = r"needs KiCad 11, and KiCad 10 couldn't open the library {} any more with it{}$"
    with pytest.raises(
        WorkflowError,
        match=said.format("Terrarium__Parts", "; save the project with KiCad 11 first"),
    ):
        _pluck(source, workspace.root)
    with pytest.raises(WorkflowError, match=said.format("Parts", "")):
        _sprout(source, vault)
    assert workspace.snapshot() == before
    assert _files(vault) == {}

    workspace.root.write_text("(kicad_sch (version 20261130) (lib_symbols))")
    assert _pluck(source, workspace.root).plan.changes


def test_another_model_behind_the_same_path_is_never_replaced(source, vault, workspace):
    _sprout(source, vault)
    _pluck(source, workspace.root)
    before = _files(vault), workspace.snapshot()
    (source.parent / "Parts.3dshapes/SOT.step").write_text("another model")
    for bring, place in ((_sprout, vault), (_pluck, workspace.root)):
        with pytest.raises(WorkflowError, match="has another 3D model than"):
            bring(source, place)
    assert (_files(vault), workspace.snapshot()) == before


def test_a_copy_keeps_the_model_that_its_source_has_lost(source, vault, workspace):
    workspace.library(source, _part("A", "Parts:SOT"), _part("B", "Parts:SOT"))
    _sprout(source, vault)
    _pluck(source, workspace.root)
    (source.parent / "Parts.3dshapes/SOT.step").unlink()
    for bring, place in ((_sprout, vault), (_pluck, workspace.root)):
        assert bring(source, place).plan.changes == []
        [footprint] = bring(source, place, "B").footprints
        assert len(footprint.models) == 1
        assert footprint.missing_models == ()


def test_a_seal_gives_the_board_a_model_that_came_later(source, workspace):
    model = source.parent / "Parts.3dshapes/SOT.step"
    model.rename(model.with_suffix(".away"))
    _pluck(source, workspace.root)
    lost = "../Parts.3dshapes/SOT.step"
    workspace.sheet("Terrarium__Parts:A", footprint="Terrarium__Parts:SOT")
    workspace.board.write_text(
        f'(kicad_pcb (version 20241229) (footprint "Terrarium__Parts:SOT" {_model(lost)}))'
    )
    model.with_suffix(".away").rename(model)
    _pluck(source, workspace.root)
    assert not verify_project(workspace.root).ok

    result = plan_seal(workspace.root)
    result.plan.apply()
    assert result.missing_models == ()
    assert lost not in workspace.board.read_text()
    assert verify_project(workspace.root).ok


@pytest.mark.parametrize(
    ("placed", "name"),
    [
        (["Pads:SOT", "", "Pads:SOT"], "Parts:SOT"),
        (["Pads:SOT", "Pads:SO8"], ""),
        ([KICADS], ""),
        ([""], ""),
    ],
)
@pytest.mark.parametrize("asked", ["", None])
def test_the_footprint_that_only_the_design_names_comes_along(
    workspace, vault, placed, name, asked
):
    """A symbol can have an empty field for the footprint or no such field."""
    source = _borrow(workspace, asked, workspace.machine)
    workspace.footprint(workspace.machine / "Pads.pretty", "SO8", OTHER_PAD)
    parts = "".join(
        f'(symbol (lib_id "Parts:A") (property "Reference" "U{number}")'
        f' (property "Footprint" "{footprint}"))'
        for number, footprint in enumerate(placed, 1)
    )
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "Parts:A")) {parts})'
    )

    chosen = choose_source(workspace.root, "A")
    seen = Previews(chosen.library).look("A", "")
    assert seen == (Preview(State.COPIED, "SOT", 1) if name else Preview(State.NONE))
    result = plan_sprout(chosen, vault)
    result.plan.apply()
    assert [(item.asked, item.name) for item in result.footprints] == [("", name)]
    [copy] = held_definitions((vault / "Parts.kicad_sym").read_text(), vault).values()
    assert own_footprint(copy) == name
    assert (vault / "Parts.pretty/SOT.kicad_mod").is_file() == bool(name)
    assert _part("A", asked) in source.read_text()
    assert plan_sprout(choose_source(workspace.root, "A"), vault).plan.changes == []


@pytest.mark.parametrize(
    ("asked", "placed", "name", "other"),
    [
        (KICADS, "Pads:SOT", "Parts:SOT", "Pads:SOT"),
        ("Lost:QFN", "Pads:SOT", "Parts:SOT", "Pads:SOT"),
        ("Pads:SO8", "Pads:SOT", "Parts:SO8", "Pads:SOT"),
        ("Pads:SOT", "Pads:SOT", "Parts:SOT", ""),
        ("Pads:SOT", "Terrarium__Pads:SOT", "Parts:SOT", ""),
        (KICADS, "Resistor_SMD:R_0603_1608Metric", KICADS, "Resistor_SMD:R_0603_1608Metric"),
        (KICADS, "Terrarium__Resistor_SMD:R_0603_1608Metric", KICADS, None),
        (KICADS, "Lost:QFN", KICADS, "Lost:QFN"),
        ("", KICADS, "", KICADS),
    ],
)
def test_a_footprint_that_only_this_project_has_never_stays_behind(
    workspace, vault, asked, placed, name, other
):
    """The symbol's own choice comes first, unless KiCad has that one or it isn't here."""
    source = _borrow(workspace, asked, workspace.machine)
    workspace.footprint(workspace.machine / "Pads.pretty", "SO8", OTHER_PAD)
    workspace.sheet("Parts:A", "Parts:A", footprint=placed)
    chosen = choose_source(workspace.root, "A")
    seen = Previews(chosen.library).look("A", asked)
    assert seen.name == name.rpartition(":")[2]
    for changes in (True, False):
        result = plan_sprout(chosen, vault)
        assert bool(result.plan.changes) == changes
        [item] = result.footprints
        assert (item.asked, item.name) == (asked, name)
        assert item.in_design == (placed if other is None else other)
        assert item.is_from_design == (name == "Parts:SOT" and other != "")
        result.plan.apply()
    assert _part("A", name) in (vault / "Parts.kicad_sym").read_text()
    assert _part("A", asked) in source.read_text()


SHIPPED = "${KICAD10_3DMODEL_DIR}/Package_TO_SOT_SMD.3dshapes/SOT-23-6.step"
NEVER_DRAWN = "${KICAD10_3DMODEL_DIR}/Package_TO_SOT_SMD.3dshapes/Diodes_SOT-553.step"


@pytest.mark.parametrize(
    ("body", "model"),
    [
        (_model("../Parts.3dshapes/SOT.step"), State.COPIED),
        (_model("kicad-embed://SOT.step"), State.COPIED),
        (_model(SHIPPED) + _model("../Parts.3dshapes/SOT.step"), State.COPIED),
        (_model(SHIPPED), State.KICADS),
        (_model(SHIPPED.replace("${KICAD10_3DMODEL_DIR}/", ":KICAD7_3DMODEL_DIR:")), State.KICADS),
        (_model(NEVER_DRAWN), State.NONE),
        (PAD + PAD + PAD.replace('"1"', '""'), State.NONE),
        (_model("/gone/SOT.step") + _model(SHIPPED), State.MISSING),
    ],
)
def test_a_look_ahead_says_what_a_copy_will_bring(source, vault, workspace, body, model):
    workspace.footprint(source.parent / "Parts.pretty", "SOT", body)
    [chosen] = find_symbol_sources(source, "A")
    before = _files(workspace.machine)
    seen = Previews(chosen.library).look("A", "Parts:SOT")
    assert seen == Preview(State.COPIED, "SOT", 1, model)
    assert _files(workspace.machine) == before
    [copied] = _sprout(source, vault).footprints
    assert copied.state is State.COPIED
    assert bool(copied.missing_models) == (model is State.MISSING)
    assert bool(copied.kicad_models and not copied.models) == (
        model is State.KICADS or model is State.MISSING
    )
    assert not copied.kicad_models or copied.kicad_models == (SHIPPED,)


def test_a_body_that_kicad_11_draws_itself_is_a_model_too(source, workspace):
    workspace.footprint(source.parent / "Parts.pretty", "SOT", f"{PAD} (model (type extruded))")
    [chosen] = find_symbol_sources(source, "A")
    assert Previews(chosen.library).look("A", "Parts:SOT").model is State.COPIED


@pytest.mark.parametrize("asked", ["", "~", "N/A", "Parts:a/b"])
def test_a_look_ahead_at_a_part_without_a_footprint(source, asked):
    [chosen] = find_symbol_sources(source, "A")
    assert Previews(chosen.library).look("A", asked) == Preview(State.NONE)


def test_a_look_ahead_at_kicads_own_and_at_a_lost_footprint(source, workspace, monkeypatch):
    [chosen] = find_symbol_sources(source, "A")
    look = Previews(chosen.library).look
    assert look("A", KICADS) == Preview(State.KICADS, "SOT-23-6", None, State.KICADS)
    assert look("A", "Lost:QFN") == Preview(State.MISSING, "QFN")

    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(workspace.machine / "share"))
    library, _colon, name = KICADS.partition(":")
    folder = workspace.machine / f"share/footprints/{library}.pretty"
    workspace.table((library, folder, ""), kind="fp", where="machine")
    for path, model in ((SHIPPED, State.KICADS), (NEVER_DRAWN, State.NONE)):
        workspace.footprint(folder, name, _model(path))
        seen = Previews(chosen.library).look("A", KICADS)
        assert seen == Preview(State.KICADS, "SOT-23-6", 1, model)


def test_a_part_from_a_subfolder_gets_the_first_name_of_its_library_back(workspace, vault):
    workspace.library(vault / "sensors/Air.kicad_sym", _part("A", "Air:SOT"), _part("B", "Air:SO8"))
    for name in ("SOT", "SO8"):
        workspace.footprint(vault / "sensors/Air.pretty", name, PAD)
    _pluck(vault, workspace.root)
    _pluck(vault, workspace.root, "B")
    copy = "Terrarium__sensors__Air"
    workspace.root.write_text(
        f'(kicad_sch (version 20250114) (lib_symbols (symbol "{copy}:A") (symbol "{copy}:B"))'
        f' (symbol (lib_id "{copy}:A") (property "Reference" "U1") (property "Footprint" ""))'
        f' (symbol (lib_id "{copy}:B") (property "Reference" "U2")'
        f' (property "Footprint" "{copy}:SO8")))'
    )
    plan_seal(workspace.root).plan.apply()
    symbols = workspace.project / "library/terrarium/sensors/Air.kicad_sym"
    assert _part("A", "Air:SOT") in symbols.read_text()

    result = _pluck(vault, workspace.root)
    assert result.completed
    assert _part("A", f"{copy}:SOT") in symbols.read_text()


def test_a_footprint_library_in_another_spelling_is_refused(source, vault, workspace):
    workspace.footprint(vault / "parts.pretty", "X", PAD)
    with pytest.raises(WorkflowError, match=r"parts\.pretty, and .* only in upper and lower case"):
        _sprout(source, vault)
    assert _files(vault).keys() == {"parts.pretty/X.kicad_mod"}


@pytest.mark.parametrize(
    ("place", "extra", "reason"),
    [
        ("${NOWHERE}/Parts.kicad_sym", "", "${NOWHERE} isn't defined on this computer"),
        ("/gone/Parts.kicad_sym", "(disabled)", "it is switched off"),
        (None, "", "Parts isn't registered in KiCad here"),
    ],
)
def test_a_borrowed_part_that_is_not_found_comes_with_the_reason(workspace, place, extra, reason):
    if place is not None:
        workspace.table(("Parts", place, extra))
    workspace.sheet("Parts:A")
    with pytest.raises(ValueError, match=rf"'A' was not found .*{re.escape(reason)}$"):
        choose_source(workspace.root, "A")


def test_footprints_beside_a_link_to_the_library_are_found(source, vault, workspace):
    link = workspace.machine / "links/Parts.kicad_sym"
    link.parent.mkdir()
    link.symlink_to(source)
    assert [item.name for item in _sprout(link, vault).footprints] == ["Parts:SOT"]
    workspace.footprint(link.parent / "Parts.pretty", "SOT", OTHER_PAD)
    with pytest.raises(WorkflowError, match="is another footprint than"):
        _sprout(link, vault)


def test_a_footprint_folder_that_nobody_registered_is_left_alone(source, workspace):
    workspace.footprint(workspace.project / "library/terrarium/footprints/Parts.pretty", "X", PAD)
    before = workspace.snapshot()
    with pytest.raises(WorkflowError, match="Parts.pretty"):
        _pluck(source, workspace.root)
    assert workspace.snapshot() == before


def test_a_footprint_library_with_a_second_name_is_left_alone(source, workspace):
    _pluck(source, workspace.root)
    table = workspace.project / "fp-lib-table"
    row = re.search(r"\(lib .*\)", table.read_text())
    table.write_text(
        table.read_text().replace(
            row[0], row[0] + row[0].replace("Terrarium__Parts", "Also").replace("Managed", "Not")
        )
    )
    workspace.library(source, _part("B", "Parts:QFN"))
    workspace.footprint(source.parent / "Parts.pretty", "QFN", PAD)
    before = workspace.snapshot()
    with pytest.raises(WorkflowError, match="Also"):
        _pluck(source, workspace.root, "B")
    assert workspace.snapshot() == before


def test_a_broken_table_only_matters_for_a_footprint_that_comes_along(source, workspace):
    (workspace.project / "fp-lib-table").write_text("(fp_lib_table (lib")
    before = workspace.snapshot()
    with pytest.raises(ValueError, match="fp-lib-table: KiCad ignores this table"):
        _pluck(source, workspace.root)
    assert workspace.snapshot() == before

    plain = workspace.library(source.parent / "Plain.kicad_sym", _part("B", None))
    assert _pluck(plain, workspace.root, "B").nickname == "Terrarium__Plain"


@pytest.fixture
def kt(monkeypatch, vault):
    monkeypatch.setattr("kicad_terrarium.commands.common.load_config", lambda: Config(vault=vault))

    def run(*arguments, code=0):
        result = CliRunner().invoke(app, [str(item) for item in arguments])
        assert result.exit_code == code, result.output
        return result.stdout

    return run


def test_the_result_names_everything_that_came_along(kt, source, workspace, vault):
    preview = kt("sprout", "A", "--from", source, "--dry-run")
    assert "A would go into your vault" in preview
    assert "Nothing is written yet." in preview
    assert _files(vault) == {}

    lines = [" ".join(line.split()) for line in kt("sprout", "A", "--from", source).splitlines()]
    assert [line for line in lines if line] == [
        "A is in your vault now",
        "library Parts.kicad_sym",
        "footprint SOT",
        "3D model SOT.step",
    ]
    lines = [
        " ".join(line.split()) for line in kt("pluck", "A", "--into", workspace.root).split("\n")
    ]
    assert "footprint SOT" in lines and "3D model SOT.step" in lines
    assert "in KiCad Terrarium__Parts:A" in lines
    assert "A is in your vault already" in kt("sprout", "A", "--from", source)


def test_the_result_says_what_is_not_here_and_what_kicad_has(kt, workspace):
    folder = workspace.machine / "lib"
    shipped = "${KICAD10_3DMODEL_DIR}/Package_TO_SOT_SMD.3dshapes/SOT-23-6.step"
    source = workspace.library(
        folder / "Parts.kicad_sym",
        _part("A", KICADS),
        _part("B", "Lost:SOT"),
        _part("C", "Parts:SOT"),
        _part("D", None),
    )
    body = f'(model "{shipped}") (model "/gone/x.step")'
    workspace.footprint(folder / "Parts.pretty", "SOT", body)

    def said(symbol):
        return " ".join(kt("sprout", symbol, "--from", source).split())

    assert f"footprint {KICADS}, which comes with KiCad" in said("A")
    assert "footprint Lost:SOT isn't here, so the symbol comes without it" in said("B")
    both = said("C")
    assert "3D model SOT-23-6.step, which comes with KiCad" in both
    assert "3D model /gone/x.step isn't here" in both
    assert "footprint none, because the symbol doesn't name one" in said("D")


def test_a_file_that_is_no_3d_model_stays_where_it_is(kt, workspace, vault):
    """A stranger's footprint could name a private file of whoever copies the part."""
    folder = workspace.machine / "lib"
    source = workspace.library(folder / "Parts.kicad_sym", _part("A", "Parts:SOT"))
    (folder / "id_rsa").write_text("PRIVATE KEY")
    workspace.footprint(folder / "Parts.pretty", "SOT", _model("../id_rsa"))
    said = " ".join(kt("sprout", "A", "--from", source).split())
    assert "3D model ../id_rsa has a format that KiCad can't read" in said
    assert sorted(_files(vault)) == ["Parts.kicad_sym", "Parts.pretty/SOT.kicad_mod"]


def test_the_same_facts_as_json(kt, source, workspace, vault):
    answer = json.loads(kt("sprout", "A", "--from", source, "--json"))
    assert answer["footprints"] == [
        {
            "symbol": "A",
            "asked_for": "Parts:SOT",
            "in_design": "",
            "state": "copied",
            "name": "Parts:SOT",
            "models": ["../Parts.3dshapes/SOT.step"],
            "kicad_models": [],
            "missing_models": [],
        }
    ]
    paths = [item["path"] for item in answer["changes"] if item["action"] == "write"]
    assert paths == ["Parts.kicad_sym", "Parts.pretty/SOT.kicad_mod", "Parts.3dshapes/SOT.step"]

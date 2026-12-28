"""A part that no library here has comes from the project's own sheets and board."""

import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.extract import symbol_blocks
from kicad_terrarium.core.kinds import SYMBOLS
from kicad_terrarium.core.models import Level
from kicad_terrarium.core.recover import FootprintCopies, RecoveryError, SymbolCopies
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal

FIXTURES = Path(__file__).parent / "fixtures"
PIN = '(pin passive line (at 0 {} 90) (length 1.27) (name "{}") (number "{}"))'
SENSOR = f"""\
		(symbol "Old:Sensor"
			(property "Value" "Sensor"
				(at 0 0 0)
			)
			(symbol "Sensor_1_1"
				{PIN.format("2.54", "A", 1)}
			)
		)"""
SENSOR_IN_A_LIBRARY = f"""\
(symbol "Sensor"
		(property "Value" "Sensor"
			(at 0 0 0)
		)
		(symbol "Sensor_1_1"
			{PIN.format("2.54", "A", 1)}
		)
	)"""
MANAGED = '(descr "Managed by kicad-terrarium; mode=sealed; source=Old")'
PAD = '(pad "1" smd rect (at 0 {}) (size {} 1) (layers "F.Cu" "F.Mask") (net 1 "GND"))'


def _sheet(*copies, parts, version=20260306):
    """A schematic with these copies, and parts given as (reference, library ID, copy)."""
    placed = "\n".join(
        f'\t(symbol (lib_name "{copy}") (lib_id "{symbol}") (property "Reference" "{reference}"))'
        for reference, symbol, copy in parts
    )
    body = "\n".join(copies)
    return f"(kicad_sch\n\t(version {version})\n\t(lib_symbols\n{body}\n\t)\n{placed}\n)\n"


def _board(*footprints, version=20260206):
    return f"(kicad_pcb (version {version})\n" + "\n".join(footprints) + "\n)\n"


def _placed(reference, body, name="Old:Pad", angle=0):
    return (
        f'\t(footprint "{name}" (layer "F.Cu") (at 20 10 {angle})'
        f' (property "Reference" "{reference}" (at 0 0 {angle}) (layer "F.Fab")) {body})'
    )


def _by_kicad_11(board):
    """The same board, with the place and the angle of each footprint as KiCad 11 writes them."""
    place = r"(transform (translate 20 10) (rotate \1) (scale 1 1))"
    board = re.sub(r"\(at 20 10 (\d+)\)", place, board)
    return board.replace("(version 20260206)", "(version 20261031)")


def _symbol(*sheets, symbols=("Old:Sensor",)):
    texts = {Path(f"/project/{index}.kicad_sch"): text for index, text in enumerate(sheets)}
    return SymbolCopies(texts).library_part(symbols)


def _seal(workspace, level=Level.PORTABLE):
    result = plan_seal(workspace.root, level)
    result.plan.apply()
    return result


def _refused(workspace, message):
    before = workspace.snapshot()
    with pytest.raises(ValueError, match=message):
        plan_seal(workspace.root)
    assert workspace.snapshot() == before


@pytest.fixture
def lost(workspace):
    """A project with a symbol and a footprint from the library Old, which isn't here."""
    workspace.root.write_text(
        f"(kicad_sch (version 20260306) (lib_symbols\n{SENSOR}\n\t)\n"
        '\t(symbol (lib_id "Old:Sensor") (property "Reference" "U1")'
        ' (property "Footprint" "Old:Pad")))\n'
    )
    workspace.board.write_text(_board(_placed("U1", PAD.format(0, 1))))
    return workspace


def test_a_symbol_comes_out_the_way_a_library_has_it():
    found = _symbol(_sheet(SENSOR, parts=[("U1", "Old:Sensor", "Old:Sensor")]))
    assert (found.block, found.version) == (SENSOR_IN_A_LIBRARY, "20251024")


@pytest.mark.parametrize("name", ["Sensor", "A{slash}B"])
@pytest.mark.parametrize("value", ["{}", "{}_3"])
def test_a_symbol_that_was_edited_in_the_sheet_gets_its_real_name_back(name, value):
    shown = name.replace("{slash}", "/")
    edited = (
        SENSOR.replace('"Value" "Sensor"', f'"Value" "{value.format(shown)}"')
        .replace('"Old:Sensor"', f'"{name}_3"')
        .replace("Sensor_1_1", f"{name}_3_1_1")
    )
    found = _symbol(
        _sheet(edited, parts=[("U1", f"Old:{name}", f"{name}_3")]), symbols=[f"Old:{shown}"]
    )
    assert found.block == SENSOR_IN_A_LIBRARY.replace(
        '"Value" "Sensor"', f'"Value" "{shown}"'
    ).replace('"Sensor', f'"{name}')


@pytest.mark.parametrize(
    ("version", "library", "value"),
    [(20230121, "20220914", '""'), (20250114, "20241209", '""'), (20260306, "20251024", '"~"')],
)
def test_an_older_sheet_writes_a_tilde_for_nothing(version, library, value):
    copy = SENSOR.replace('"Value" "Sensor"', '"Value" "~"').replace('(name "A")', '(name "~")')
    found = _symbol(_sheet(copy, parts=[("U1", "Old:Sensor", "Old:Sensor")], version=version))
    assert found.version == library
    assert f'"Value" {value}' in found.block and f"(name {value})" in found.block


def test_of_symbols_that_connect_alike_the_one_that_most_parts_have_is_taken():
    edited = SENSOR.replace('"Old:Sensor"', '"Sensor_1"').replace("(at 0 0 0)", "(at 9 9 0)")
    typed = SENSOR.replace('"Old:Sensor"', '"Sensor_2"').replace("pin passive", "pin input")
    first = _sheet(SENSOR, edited, parts=[("U1", "Old:Sensor", "Old:Sensor")])
    second = _sheet(
        edited,
        typed,
        parts=[(name, "Old:Sensor", "Sensor_1") for name in ("U2", "U3")]
        + [("U4", "Old:Sensor", "Sensor_2")],
    )
    assert "(at 9 9 0)" in _symbol(first, second).block
    assert "(at 0 0 0)" in _symbol(first).block


def test_a_copy_that_no_part_uses_does_not_count():
    unused = SENSOR.replace('"Old:Sensor"', '"Sensor_1"').replace('(number "1")', '(number "2")')
    sheet = _sheet(SENSOR, unused, parts=[("U1", "Old:Sensor", "Old:Sensor")])
    assert _symbol(sheet).block == SENSOR_IN_A_LIBRARY
    assert _symbol(sheet, symbols=["Old:Other"]) is None
    assert _symbol(_sheet(parts=[("U1", "Old:Sensor", "Old:Sensor")])) is None


def test_symbols_with_different_pins_are_refused_with_the_parts_that_have_them():
    other = SENSOR.replace('"Old:Sensor"', '"Sensor_1"').replace('(number "1")', '(number "2")')
    parts = [
        ("U10", "Old:Sensor", "Sensor_1"),
        ("U2", "Old:Sensor", "Old:Sensor"),
        ("U1", "Old:Sensor", "Old:Sensor"),
    ]
    with pytest.raises(RecoveryError, match=r"one for U1 and U2, one for U10\. In KiCad, ch"):
        _symbol(_sheet(SENSOR, other, parts=parts))


def test_a_pin_that_kicad_never_connects_makes_another_symbol():
    """Otherwise the version of the first part would win, and take the others off their nets."""
    closed = SENSOR.replace('"Old:Sensor"', '"Sensor_1"').replace("(pin passive", "(pin no_connect")
    parts = [("U1", "Old:Sensor", "Sensor_1"), ("U2", "Old:Sensor", "Old:Sensor")]
    for order in (parts, parts[::-1]):
        with pytest.raises(RecoveryError, match="versions of it with different pins"):
            _symbol(_sheet(SENSOR, closed, parts=order))


def _two_units(name, *heights):
    """A copy of a symbol that is drawn in two units, with one pin each."""
    title = name.removeprefix("Old:")
    units = "\n".join(
        f'\t\t\t(symbol "{title}_{unit}_1" {PIN.format(height, "P", unit)})'
        for unit, height in enumerate(heights, 1)
    )
    return f'\t\t(symbol "{name}"\n{units}\n\t\t)'


def _half_updated(first, second):
    """Two parts. Only the second unit of U1 has the later version of the symbol."""
    placed = "\n".join(
        f'\t(symbol (lib_name "{copy}") (lib_id "Old:Sensor") (unit {unit})'
        f' (property "Reference" "{reference}"))'
        for reference, unit, copy in [
            ("U1", 1, "Sensor_1"),
            ("U2", 1, "Sensor_1"),
            ("U1", 2, "Old:Sensor"),
        ]
    )
    copies = f"{_two_units('Sensor_1', *first)}\n{_two_units('Old:Sensor', *second)}"
    return f"(kicad_sch (version 20260306)\n\t(lib_symbols\n{copies}\n\t)\n{placed}\n)\n"


def test_a_version_only_has_to_fit_the_units_that_are_placed():
    found = _symbol(_half_updated((1, 2), (1, 5))).block
    assert "(at 0 1 90)" in found and "(at 0 5 90)" in found


def test_units_that_no_version_fits_are_refused_with_their_letters():
    with pytest.raises(RecoveryError, match=r"one for U1A and U2A, one for U1B\. In KiCad"):
        _symbol(_half_updated((1, 2), (4, 5)))


@pytest.mark.parametrize("saved_by", ["kicad10", "kicad11"])
def test_the_placement_on_the_front_without_an_angle_stands_for_its_twins(saved_by):
    board = (FIXTURES / saved_by / "placed/board.kicad_pcb").read_text()
    text = FootprintCopies(board).library_part("Everything", ["Parts:Everything"])
    assert '(property "Reference" "REF**"\n\t\t(at 0 -4 0)' in text
    assert "fp_rect" in text and '(pad "2" thru_hole oval\n\t\t(at 1 -0.75 90)' in text


def test_the_version_that_most_placements_have_is_taken():
    parts = [_placed("U1", PAD.format(0, 1))]
    parts += [_placed(f"U{index}", PAD.format("0 90", 2), angle=90) for index in (2, 3)]
    copies = FootprintCopies(_board(*parts))
    assert "(size 2 1)" in copies.library_part("Pad", ["Old:Pad"])
    assert "(size 1 1)" in FootprintCopies(_board(*parts[:2])).library_part("Pad", ["Old:Pad"])
    assert copies.library_part("Pad", ["Other:Pad"]) is None
    assert FootprintCopies(None).library_part("Pad", ["Old:Pad"]) is None


def test_an_angle_of_zero_counts_as_none():
    """KiCad leaves it out, and kt writes it when it has turned a placement back."""

    def pads(angle, right):
        turned = f" {angle}" if angle else ""
        return "".join(
            f'(pad "{name}" smd roundrect (at {x} 0{turned}) (size 1 1) (layers F.Cu))'
            for name, x in ((1, -1), (2, right))
        )

    moved = [_placed(f"R{number}", pads(0, 1.5)) for number in (1, 2, 3)]
    kept = [_placed(f"R{number}", pads(0, 1)) for number in (4, 5)]
    turned = [_placed(f"R{number}", pads(90, 1), angle=90) for number in (6, 7)]
    part = FootprintCopies(_board(*moved, *kept, *turned)).library_part("Pad", ["Old:Pad"])
    assert "(at 1 0)" in part and "(at 1.5 0)" not in part


@pytest.mark.parametrize("place", ["", " (at 20 10 90)"])
def test_the_place_of_a_footprint_is_never_taken_for_that_of_its_pad(place):
    """KiCad writes it first, but a script can write it last, or leave it out."""
    turned = " 90" if place else ""
    pad = '(pad "1" smd rect (at 3 0{}) (size 1 1) (layers "F.Cu"))'
    board = _board(f'(footprint "Old:Pad" (layer "F.Cu") {pad.format(turned)}{place})')
    library = f'(footprint "Pad" (layer "F.Cu") {pad.format("")})'
    copies = FootprintCopies(board)
    assert copies.agree_with(["Old:Pad"], library)
    assert "(at 3 0" in copies.library_part("Pad", ["Old:Pad"])


@pytest.mark.parametrize("saved", [str, _by_kicad_11])
@pytest.mark.parametrize(
    ("before", "after", "reason"),
    [
        ('"1" smd', '"1" surface', "can't read 'surface' in (pad \"1\" surface ...), where it"),
        ("(at 0 0)", "(at 0 left)", "the board's copy has a mistake: (at ...) has something other"),
    ],
)
def test_a_copy_that_kicad_cannot_read_is_refused(saved, before, after, reason):
    text = saved(_board(_placed("R1", PAD.format(0, 1)))).replace(before, after)
    with pytest.raises(RecoveryError, match=re.escape(reason)):
        FootprintCopies(text).library_part("Pad", ["Old:Pad"])


def test_a_pad_called_01_is_another_pad_than_1():
    other = PAD.format(0, 1).replace('"1"', '"01"')
    parts = [_placed("U1", PAD.format(0, 1)), _placed("U2", other), _placed("U3", other)]
    assert '(pad "01"' in FootprintCopies(_board(*parts)).library_part("Pad", ["Old:Pad"])


def test_a_loose_copy_does_not_count_beside_a_part_of_the_design():
    loose = [_placed("R3", ""), _placed("R3", "")]
    linked = _placed("R3", '(path "/1") ' + PAD.format(0, 1))
    copies = FootprintCopies(_board(*loose, linked))
    assert "(size 1 1)" in copies.library_part("Pad", ["Old:Pad"])
    assert "(pad" not in FootprintCopies(_board(*loose)).library_part("Pad", ["Old:Pad"])


def test_the_pads_count_before_the_drawing_and_the_drawing_before_the_texts():
    line = '(fp_line (start 0 0) (end {} 0) (layer "F.Fab"))'
    note = '(fp_text user "{}" (at 0 0) (layer "F.Fab"))'
    bodies = [
        PAD.format(0, 1) + line.format(5) + note.format("odd"),
        PAD.format(0, 1) + line.format(6) + note.format("odd"),
        PAD.format(0, 1) + line.format(6) + note.format("usual"),
        PAD.format(0, 1) + line.format(6) + note.format("usual"),
        PAD.format(0, 2) + line.format(5) + note.format("odd"),
        PAD.format(0, 2) + line.format(5) + note.format("odd"),
        PAD.format(0, 2) + line.format(5) + note.format("odd"),
    ]
    board = _board(*(_placed(f"U{index}", body) for index, body in enumerate(bodies)))
    text = FootprintCopies(board).library_part("Pad", ["Old:Pad"])
    assert "(size 1 1)" in text and "(end 6 0)" in text and '"usual"' in text


def test_pads_that_look_alike_only_because_the_part_is_turned_are_not():
    turned, original = (_placed(f"U{a}", PAD.format("0 90", 1), angle=a) for a in (90, 0))
    text = FootprintCopies(_board(turned, original)).library_part("Pad", ["Old:Pad"])
    assert '(pad "1" smd rect (at 0 0 90)' in text


@pytest.mark.parametrize("saved", [str, _by_kicad_11])
def test_placements_are_only_twins_at_the_same_angle(saved):
    """The pad of the first is turned in the library, and those of the others only on the board."""
    angles = {"U1": 0, "U2": 90, "U3": 90}
    placed = (_placed(name, PAD.format("0 90", 1), angle=angles[name]) for name in angles)
    text = FootprintCopies(saved(_board(*placed))).library_part("Pad", ["Old:Pad"])
    assert '(pad "1" smd rect (at 0 0 0)' in text


@pytest.mark.parametrize("saved", [str, _by_kicad_11])
def test_a_pad_that_was_moved_on_the_board_is_noticed_at_every_angle(saved):
    library = f'(footprint "Pad" (version 20260206) (layer "F.Cu") {PAD.format("0 0", 1)})'
    board = _board(
        _placed("U1", PAD.format("0 90", 1), angle=90),
        _placed("U2", PAD.format("0.5 90", 1), angle=90),
        _placed("U3", PAD.format("0 0", 1)),
    )
    [(_drift, parts)] = FootprintCopies(saved(board)).drifts(["Old:Pad"], library).items()
    assert parts == ["U2"]


def test_a_placement_that_was_scaled_is_no_twin_of_the_others():
    board = _by_kicad_11(_board(*(_placed(f"U{index}", PAD.format(0, 1)) for index in range(2))))
    scaled = board.replace("(scale 1 1)", "(scale 2 2)", 1)
    assert "(size 1 1)" in FootprintCopies(scaled).library_part("Pad", ["Old:Pad"])
    with pytest.raises(RecoveryError, match=r"because it was scaled there\. In KiCad, save"):
        FootprintCopies(board.replace("(scale 1 1)", "(scale 2 2)")).library_part(
            "Pad", ["Old:Pad"]
        )


def test_a_placement_that_kt_cannot_turn_back_does_not_count_beside_others():
    dimension = '(dimension (type aligned) (layer "F.Fab"))'
    odd = _placed("U1", dimension)
    copies = FootprintCopies(_board(odd, odd, _placed("U2", PAD.format(0, 1))))
    assert "(size 1 1)" in copies.library_part("Pad", ["Old:Pad"])
    with pytest.raises(RecoveryError, match=r"it has a \(dimension \.\.\.\) form.*Footprints\.\."):
        FootprintCopies(_board(odd)).library_part("Pad", ["Old:Pad"])


@pytest.mark.parametrize(
    ("version", "reason"),
    [(20200623, "saved before KiCad 6. Open the board"), (20270101, "of a newer KiCad than 11")],
)
def test_a_board_in_another_format_is_refused_with_the_next_step(version, reason):
    copies = FootprintCopies(_board(_placed("U1", PAD.format(0, 1)), version=version))
    with pytest.raises(RecoveryError, match=reason):
        copies.library_part("Pad", ["Old:Pad"])
    assert copies.library_part("Pad", ["Other:Pad"]) is None


@pytest.mark.parametrize("where", ["project", "machine"])
@pytest.mark.parametrize("reason", ["no row", "no file", "no part", "old format", "no variable"])
def test_seal_takes_a_lost_part_from_the_project(lost, reason, where):
    for kind, uri in (("sym", "Old.kicad_sym"), ("fp", "Old.pretty")):
        path = lost.machine / uri
        if reason == "no part" and kind == "sym":
            lost.library(path, "Renamed")
        elif reason == "no part":
            lost.footprint(path, "Renamed")
        if reason != "no row":
            row = ("Old", f"${{NOPE}}/{uri}" if reason == "no variable" else path, "")
            table = lost.table(row, kind=kind, where=where)
            if reason == "old format":
                table.write_text(table.read_text().replace('"KiCad"', '"Legacy"'))
    result = _seal(lost)
    assert [library.recovered for library in result.libraries] == [("Old:Sensor",), ("Old:Pad",)]
    kept = {library.kind.stock: (library.kept, library.changed) for library in result.libraries}
    assert kept == {"symbols": (1, True), "footprints": (1, True)}

    sealed = lost.project / "library/terrarium"
    assert symbol_blocks((sealed / "Old.kicad_sym").read_text()) == {"Sensor": SENSOR_IN_A_LIBRARY}
    part = (sealed / "footprints/Old.pretty/Pad.kicad_mod").read_text()
    assert '"REF**"' in part and "net" not in part
    for name in ("sym-lib-table", "fp-lib-table"):
        table = (lost.project / name).read_text()
        assert '(name "Old")' not in table and "hidden" not in table
        assert '(name "Terrarium__Old")' in table
    assert verify_project(lost.root, Level.PORTABLE).diagnostics == []
    before = lost.snapshot()
    again = _seal(lost)
    assert again.plan.changes == [] and lost.snapshot() == before
    assert not any(library.recovered for library in again.libraries)


def test_a_library_that_is_here_comes_first(lost):
    mine = lost.library(lost.machine / "Old.kicad_sym", '(symbol "Sensor" (property "Value" "2"))')
    lost.footprint(lost.machine / "Old.pretty", "Pad", '(descr "2")')
    lost.table(("Old", mine, ""), where="machine")
    lost.table(("Old", lost.machine / "Old.pretty", ""), kind="fp", where="machine")
    result = _seal(lost)
    assert not any(library.recovered for library in result.libraries)
    sealed = lost.project / "library/terrarium"
    assert '"Value" "2"' in (sealed / "Old.kicad_sym").read_text()
    assert '(descr "2")' in (sealed / "footprints/Old.pretty/Pad.kicad_mod").read_text()


def test_the_other_parts_still_come_from_the_library(lost):
    mine = lost.library(lost.machine / "Old.kicad_sym", "Relay", "Unused")
    lost.table(("Old", mine, ""), where="machine")
    relay = '\t(symbol (lib_id "Old:Relay") (property "Reference" "K1"))\n'
    text = lost.root.read_text().replace("\n\t)\n", '\n\t\t(symbol "Old:Relay")\n\t)\n' + relay)
    lost.root.write_text(text)
    [symbols, _footprints] = _seal(lost).libraries
    assert (symbols.kept, symbols.recovered, symbols.origins) == (2, ("Old:Sensor",), (mine,))
    sealed = lost.project / "library/terrarium/Old.kicad_sym"
    assert symbol_blocks(sealed.read_text())["Relay"] == '(symbol "Relay" (property "Value" "x"))'


def test_a_lost_part_that_was_added_later_joins_the_others(lost):
    _seal(lost)
    relay = '\t(symbol (lib_id "Old:Relay") (property "Reference" "K1"))\n'
    text = lost.root.read_text().replace("\n\t)\n", '\n\t\t(symbol "Old:Relay")\n\t)\n' + relay)
    lost.root.write_text(text)
    board = lost.board.read_text()
    lost.board.write_text(board.replace("\n)\n", _placed("K1", PAD.format(1, 1), "Old:Coil") + ")"))
    assert [library.recovered for library in _seal(lost).libraries] == [
        ("Old:Relay",),
        ("Old:Coil",),
    ]
    sealed = lost.project / "library/terrarium"
    assert set(symbol_blocks((sealed / "Old.kicad_sym").read_text())) == {"Relay", "Sensor"}
    assert {path.stem for path in sealed.rglob("*.kicad_mod")} == {"Coil", "Pad"}
    assert verify_project(lost.root, Level.PORTABLE).diagnostics == []
    assert _seal(lost).plan.changes == []


def test_a_library_that_the_user_keeps_in_the_project_gets_what_it_lacks(lost):
    mine = lost.library(lost.project / "parts/Old.kicad_sym", "Mine")
    folder = lost.project / "parts/Old.pretty"
    own = lost.footprint(folder, "Mine")
    lost.table(("Old", "${KIPRJMOD}/parts/Old.kicad_sym", ""))
    lost.table(("Old", "${KIPRJMOD}/parts/Old.pretty", ""), kind="fp")
    before = own.read_bytes()
    result = _seal(lost)
    assert [library.recovered for library in result.libraries] == [("Old:Sensor",), ("Old:Pad",)]
    assert [(library.kept, library.nickname) for library in result.libraries] == [(2, "Old")] * 2
    blocks = symbol_blocks(mine.read_text())
    assert blocks["Mine"] == '(symbol "Mine" (property "Value" "x"))'
    assert blocks["Sensor"] == SENSOR_IN_A_LIBRARY
    assert own.read_bytes() == before and '"REF**"' in (folder / "Pad.kicad_mod").read_text()
    assert not (lost.project / "library/terrarium").exists()
    assert verify_project(lost.root, Level.PORTABLE).diagnostics == []
    assert _seal(lost).plan.changes == []


def test_a_model_of_a_footprint_from_the_board_comes_in_too(lost):
    model = lost.machine / "knob.step"
    model.write_text("ISO-10303-21;")
    lost.board.write_text(_board(_placed("U1", f'{PAD.format(0, 1)} (model "{model.as_posix()}")')))
    assert _seal(lost).model_files == 1
    part = lost.project / "library/terrarium/footprints/Old.pretty/Pad.kicad_mod"
    assert "${KIPRJMOD}/library/terrarium/models/Terrarium__Old/knob-" in part.read_text()
    assert verify_project(lost.root, Level.PORTABLE).diagnostics == []


def test_kicads_own_library_without_the_part_is_no_reason_to_stop(lost, monkeypatch):
    """KiCad renames and removes parts, and a project keeps the names that it was made with."""
    share = lost.machine / "share"
    monkeypatch.setenv("KICAD_TERRARIUM_SHARE", str(share))
    lost.library(share / "symbols/Device.kicad_sym", "R")
    lost.table(("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym", ""), where="machine")
    for file in (lost.root, lost.board):
        file.write_text(file.read_text().replace("Old:", "Device:"))
    symbols = _seal(lost).libraries[0]
    assert (symbols.nickname, symbols.recovered) == ("Terrarium__Device", ("Device:Sensor",))
    assert verify_project(lost.root, Level.PORTABLE).diagnostics == []


def test_a_library_that_is_switched_off_is_not_lost(lost):
    lost.table(("Old", lost.library(lost.machine / "Old.kicad_sym", "Sensor"), "(disabled)"))
    _refused(lost, "missing definition.*: Sensor; .*switched off")
    lost.table(("Old", lost.machine / "Old.kicad_sym", ""))
    lost.footprint(lost.machine / "Old.pretty", "Pad")
    lost.table(("Old", lost.machine / "Old.pretty", "(disabled)"), kind="fp")
    _refused(lost, "missing footprint Pad; .*switched off")


def test_a_footprint_that_is_nowhere_stays_and_everything_else_is_sealed(lost):
    """It keeps its name everywhere, although another one of its library gets a new one."""
    lost.root.write_text(lost.root.read_text().replace('"Old:Pad"', '"Old:Gone"'))
    lost.board.write_text(_board(_placed("U1", PAD.format(0, 1))))
    rules = lost.board.with_suffix(".kicad_dru")
    rule = "(version 1)\n(rule a (condition \"A.Library_Link == 'Old:{}'\"))\n"
    rules.write_text(rule.format("Gone"))
    result = _seal(lost)
    [(name, left)] = result.left_footprints.items()
    assert (name, left.parts) == ("Old:Gone", ("U1",))
    assert left.reason.startswith("Old isn't registered in the project's fp-lib-table")
    assert left.reason.endswith("; the board has no copy of it, and Downloads has none either")
    assert [item.recovered for item in result.libraries] == [("Old:Sensor",), ("Old:Pad",)]
    assert (
        '"Old:Gone"' in lost.root.read_text() and '"Terrarium__Old:Pad"' in lost.board.read_text()
    )
    assert rules.read_text() == rule.format("Gone")
    assert _seal(lost).plan.changes == []


def test_a_lost_footprint_that_only_a_design_variant_names_stays_too(lost):
    variant = (
        '(instances (project "board" (path "/1" (variant (name "B")'
        ' (field (name "Footprint") (value "Old:Other"))))))'
    )
    lost.root.write_text(lost.root.read_text().replace('"Old:Pad")))', f'"Old:Pad") {variant}))'))
    result = _seal(lost)
    assert [(name, left.parts) for name, left in result.left_footprints.items()] == [
        ("Old:Other", ())
    ]
    assert (
        '"Old:Other"' in lost.root.read_text() and '"Terrarium__Old:Pad"' in lost.root.read_text()
    )
    codes = {item.code for item in verify_project(lost.root, Level.PORTABLE).diagnostics}
    assert codes == {"external-library"}


def _without_symbol(workspace, name="Old:Sensor", level=Level.PORTABLE):
    """Seal, and return why the only symbol that is left keeps its name. A second seal rests."""
    before = workspace.root.read_text()
    result = _seal(workspace, level)
    [(left, about)] = result.left_symbols.items()
    assert left == name and before.count(f'"{name}"') == workspace.root.read_text().count(
        f'"{name}"'
    )
    again = _seal(workspace, level)
    assert again.plan.changes == [] and list(again.left_symbols) == [name]
    return about


def test_a_symbol_that_is_nowhere_stays_and_everything_else_is_sealed(lost):
    gone = """\t(symbol (lib_id "Old:Gone") (unit {}) (property "Reference" "{}"))\n"""
    placed = "".join(gone.format(*part) for part in [(1, "U10"), (2, "U10"), (1, "U9")])
    lost.root.write_text(
        lost.root.read_text().replace("\t(symbol (lib_id", f"{placed}\t(symbol (lib_id")
    )
    before = lost.root.read_text()
    answer = CliRunner().invoke(app, ["seal", str(lost.root), "--json"])
    assert answer.exit_code == 1
    [left] = json.loads(answer.stdout)["left_symbols"]
    reason = left["reason"]
    assert (left["symbol"], left["parts"]) == ("Old:Gone", ["U9", "U10"])
    assert reason.startswith("Old isn't registered in the project's sym-lib-table")
    assert reason.endswith("; the sheets have no copy of it either")
    after = before.replace('"Old:Sensor"', '"Terrarium__Old:Sensor"')
    assert lost.root.read_text() == after.replace('"Old:Pad"', '"Terrarium__Old:Pad"')
    page = CliRunner().invoke(app, ["seal", str(lost.root)]).stdout
    told = "symbols that kt can't copy, so they stay as they are\n    Old:Gone     U9, U10\n"
    assert told in page and "give these parts another symbol, and seal again." in page
    assert "can't draw or connect U9, U10\n" in page and "other computers" not in page
    assert plan_seal(lost.root).plan.changes == []


def test_a_symbol_that_the_sheets_have_with_different_pins_stays(lost):
    other = SENSOR.replace("Sensor_1_1", "Sensor_1_1_1").replace('"Old:Sensor"', '"Sensor_1"')
    other = other.replace('(number "1")', '(number "2")')
    parts = [("U1", "Old:Sensor", "Old:Sensor"), ("U2", "Old:Sensor", "Sensor_1")]
    more = SENSOR.replace("Sensor", "More")
    parts.append(("U3", "Old:More", "Old:More"))
    lost.root.write_text(_sheet(SENSOR, other, more, parts=parts))
    about = _without_symbol(lost)
    assert about.parts == ("U1", "U2")
    assert about.reason.startswith("no library here has it, and the sheets have versions of it")
    assert '(lib_id "Terrarium__Old:More")' in lost.root.read_text()
    page = CliRunner().invoke(app, ["seal", str(lost.root)]).stdout
    assert "Change Symbols" in page and "another symbol" not in page


def test_the_projects_copy_of_a_lost_symbol_is_only_for_parts_with_its_pins(lost):
    """A part that came later under the same name can be another one."""
    _seal(lost)
    copy = SENSOR.replace("Old:", "Terrarium__Old:")
    later = SENSOR.replace('"Old:Sensor"', '"Sensor_1"').replace("Sensor_1_1", "Sensor_1_1_1")
    parts = [("U1", "Terrarium__Old:Sensor", "Terrarium__Old:Sensor")]
    parts.append(("U2", "Old:Sensor", "Sensor_1"))
    lost.root.write_text(_sheet(copy, later.replace('(number "1")', '(number "2")'), parts=parts))
    result = _seal(lost)
    assert list(result.left_symbols) == ["Old:Sensor"] and not result.plan.changes
    [left] = result.left_symbols.values()
    assert left.parts == ("U2",) and "the project's own copy has other pins than U2" in left.reason
    lost.root.write_text(_sheet(copy, later, parts=parts))
    assert not _seal(lost).left_symbols
    assert '"Old:Sensor"' not in lost.root.read_text()


@pytest.fixture
def later(lost):
    """The sealed project with a second part of the same name, whose copy has other pins."""
    _seal(lost)
    copy = SENSOR.replace("Old:", "Terrarium__Old:")
    second = SENSOR.replace('(number "1")', '(number "2")')
    names = "Terrarium__Old:Sensor", "Old:Sensor"
    parts = [(f"U{index}", name, name) for index, name in enumerate(names, 1)]
    lost.root.write_text(_sheet(copy, second, parts=parts))
    return lost


def test_a_part_that_is_lost_does_not_stop_the_others_of_its_sheet(later):
    """Both would have one name after the seal. But one of them keeps the name that it has."""
    assert list(_seal(later).left_symbols) == ["Old:Sensor"]


def test_a_library_that_is_switched_off_may_have_the_pins(later):
    rows = [("Terrarium__Old", "${KIPRJMOD}/library/terrarium/Old.kicad_sym", MANAGED)]
    elsewhere = later.library(later.machine / "Old.kicad_sym", "Sensor")
    later.table(*rows, ("Old", elsewhere, "(disabled)"))
    _refused(later, "missing definition.*: Sensor; .*registers Old, but it is switched off")


def test_a_copy_that_was_lost_comes_from_the_sheets_and_not_from_a_newer_library(later):
    """The library has other pins by now, and another part has this version."""
    mine = later.library(later.project / "library/terrarium/Old.kicad_sym", "More")
    newer = SENSOR_IN_A_LIBRARY.replace('(number "1")', '(number "3")')
    more = SENSOR.replace("Sensor", "More")
    later.table(
        ("Terrarium__Old", "${KIPRJMOD}/library/terrarium/Old.kicad_sym", MANAGED),
        ("Old", later.library(later.machine / "Old.kicad_sym", newer, "More"), ""),
    )
    parts = [("U1", "Terrarium__Old:Sensor", "Terrarium__Old:Sensor")]
    parts.append(("U2", "Old:More", "Old:More"))
    copy = SENSOR.replace("Old:", "Terrarium__Old:")
    later.root.write_text(_sheet(copy, more, parts=parts))
    result = _seal(later)
    assert not result.left_symbols
    [symbols] = (library for library in result.libraries if library.kind is SYMBOLS)
    assert symbols.recovered == ("Terrarium__Old:Sensor",)
    assert '(number "1")' in symbol_blocks(mine.read_text())["Sensor"]


def test_a_symbol_is_not_lost_if_only_its_parent_is_and_that_is_found(lost):
    """The sheets have two versions of it, but nobody needs these."""
    child = '(symbol "Sensor" (extends "Base"))'
    lost.table(("Old", lost.library(lost.project / "parts/Old.kicad_sym", child), ""))
    other = SENSOR.replace('"Old:Sensor"', '"Sensor_1"').replace("Sensor_1_1", "Sensor_1_1_1")
    copies = SENSOR, other.replace('(number "1")', '(number "2")'), SENSOR.replace("Sensor", "Base")
    parts = [("U1", "Old:Sensor", "Old:Sensor"), ("U2", "Old:Sensor", "Sensor_1")]
    lost.root.write_text(_sheet(*copies, parts=[*parts, ("U3", "Old:Base", "Old:Base")]))
    result = _seal(lost)
    assert not result.left_symbols and verify_project(lost.root).ok
    [mine] = (library for library in result.libraries if library.kind is SYMBOLS)
    assert mine.recovered == ("Old:Base",)


@pytest.mark.parametrize("reason", ["pins", "format"])
def test_a_symbol_whose_parent_was_found_stays_the_one_of_the_design(lost, reason):
    """The found parent can have other pins, or be too new for the library of the child."""
    child = '(symbol "Sensor" (extends "Base") (property "Value" "~"))'
    version = "20251024" if reason == "pins" else "20211014"
    source = lost.library(lost.machine / "Old.kicad_sym", child, version=version)
    lost.table(("Old", source, ""))
    parent = SENSOR.replace("Sensor", "Base")
    if reason == "pins":
        parent = parent.replace('(number "1")', '(number "2")')
    parts = [("U1", "Old:Sensor", "Old:Sensor"), ("U2", "Old:Base", "Old:Base")]
    lost.root.write_text(_sheet(SENSOR, parent, parts=parts))
    result = _seal(lost)
    assert not result.left_symbols
    sealed = symbol_blocks((lost.project / "library/terrarium/Old.kicad_sym").read_text())
    assert "extends" not in sealed["Sensor"] and '(number "1")' in sealed["Sensor"]


def test_a_symbol_of_the_project_that_lacks_its_parent_stays(lost):
    child = '(symbol "Sensor" (extends "Base"))'
    mine = lost.library(lost.project / "parts/Old.kicad_sym", child)
    lost.table(("Old", mine, ""))
    before = mine.read_text()
    reason = _without_symbol(lost).reason
    assert reason == f"it is derived from Base, which is missing; looked in {mine}"
    assert mine.read_text() == before


def test_a_library_of_single_files_and_one_that_others_use_are_not_changed(lost):
    folder = lost.project / "parts/Old"
    lost.library(folder / "Mine.kicad_sym", "Mine")
    lost.table(("Old", "${KIPRJMOD}/parts/Old", ""))
    assert "is an unpacked library, which kt can't add to" in _without_symbol(lost).reason
    assert [file.name for file in folder.iterdir()] == ["Mine.kicad_sym"]
    packed = lost.library(lost.project / "parts/Old.kicad_sym", "Mine")
    before = packed.read_text()
    lost.table(("Old", packed, ""), ("Second", packed, ""))
    assert "also registered as Second" in _without_symbol(lost).reason
    assert packed.read_text() == before


def test_a_symbol_that_an_older_library_cannot_take_stays(lost):
    bold = '(symbol "Mine" (property "Value" "" (effects (font (thickness 0.3) (bold yes)))))'
    mine = lost.library(lost.project / "parts/Old.kicad_sym", bold)
    lost.table(("Old", mine, ""))
    lost.root.write_text(lost.root.read_text().replace("(version 20260306)", "(version 20261031)"))
    before = mine.read_text()
    assert "can't share a library" in _without_symbol(lost).reason and mine.read_text() == before


def test_seal_says_what_it_took_from_the_project_itself(lost):
    run = CliRunner()
    told = (
        "in no library here, so taken from the project's own sheets and board\n"
        "    symbols      Old:Sensor\n"
        "    footprints   Old:Pad\n"
    )
    preview = run.invoke(app, ["seal", str(lost.root), "--dry-run", "--json"])
    assert json.loads(preview.stdout)["recovered"] == [
        {"kind": "symbols", "library": "Old", "name": "Sensor"},
        {"kind": "footprints", "library": "Old", "name": "Pad"},
    ]
    for options in (["--dry-run"], []):
        answer = run.invoke(app, ["seal", str(lost.root), *options])
        assert answer.exit_code == 0 and told in answer.stdout
    assert "no library here" not in run.invoke(app, ["seal", str(lost.root)]).stdout
    done = run.invoke(app, ["seal", str(lost.root), "--json"])
    assert json.loads(done.stdout)["recovered"] == []


def test_a_long_list_of_parts_is_cut_short(workspace):
    workspace.sheet(*(f"Old:P{index}" for index in range(16)))
    answer = CliRunner().invoke(app, ["seal", str(workspace.root)])
    assert "from the project's own sheets\n    symbols      Old:P0, Old:P1, " in answer.stdout
    assert "Old:P11 and 4 more\n" in answer.stdout

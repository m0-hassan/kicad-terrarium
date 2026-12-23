from dataclasses import replace

import pytest

from kicad_terrarium.core.overlay import PadDifferences, compare_pads
from kicad_terrarium.core.pads import Pad

LEFT = [("1", -1.1, -0.95), ("2", -1.1, 0), ("3", -1.1, 0.95)]
SOT5 = [*LEFT, ("4", 1.1, 0.95), ("5", 1.1, -0.95)]
SOT6 = [*LEFT, ("4", 1.1, 0.95), ("5", 1.1, 0), ("6", 1.1, -0.95)]


def drawn(places, width=1.3, height=0.6, hole=0.0):
    return [Pad(name, x, y, width, height, hole) for name, x, y in places]


@pytest.mark.parametrize("turns", range(4))
def test_a_footprint_may_be_drawn_at_another_angle_and_origin(turns):
    pads = [replace(pad, x=pad.x + 3, y=pad.y - 7) for pad in drawn(SOT5)]
    for _ in range(turns):
        pads = [pad.turned() for pad in pads]
    assert not compare_pads(pads, drawn(SOT5))


def test_the_six_pad_footprint_is_not_the_five_pin_package():
    found = compare_pads(drawn(SOT6), drawn(SOT5))
    assert found.extra == ("6",) and found.moved == (("5", pytest.approx(0.95)),)
    found = compare_pads(drawn(SOT5), drawn(SOT6))
    assert found.missing == ("6",) and [name for name, _ in found.moved] == ["5"]


def test_a_mirror_image_is_recognised():
    assert compare_pads([pad.flipped() for pad in drawn(SOT5)], drawn(SOT5)).mirrored
    assert not compare_pads(drawn(SOT6), drawn(SOT5)).mirrored


def test_two_swapped_pads_are_found():
    names = {"1": "2", "2": "1"}
    swapped = [replace(pad, name=names.get(pad.name, pad.name)) for pad in drawn(SOT5)]
    assert {name for name, _ in compare_pads(swapped, drawn(SOT5)).moved} == {"1", "2"}


def test_longer_pads_for_hand_soldering_are_the_same_package():
    longer = [replace(pad, x=pad.x * 1.3, width=2.0) for pad in drawn(SOT5)]
    assert not compare_pads(longer, drawn(SOT5))
    assert not compare_pads(drawn(SOT5), longer)


def test_pads_partly_in_place_are_doubtful_and_pads_beside_it_are_wrong():
    def spread(offset):
        moved = [replace(pad, x=pad.x + (offset if pad.x > 0 else -offset)) for pad in drawn(SOT5)]
        return compare_pads(moved, drawn(SOT5))

    assert not spread(0.3)
    found = spread(0.45)
    assert (found.wrong, len(found.askew)) == (0, 5)
    assert spread(0.6).wrong


def test_a_pad_that_is_off_both_ways_shares_less():
    def off(across, down):
        square = [Pad("1", -2, 0, 1, 1), Pad("2", 2, 0, 1, 1)]
        moved = [
            replace(pad, x=pad.x + across * side, y=pad.y + down * side)
            for pad, side in zip(square, (-1, 1), strict=True)
        ]
        return compare_pads(moved, square)

    assert not off(0.2, 0)
    assert not off(0.1, 0.1)
    assert off(0.2, 0.2).askew and not off(0.2, 0.2).wrong
    assert off(0.35, 0.1).wrong


def test_the_middle_of_the_package_pad_has_to_be_covered():
    def short(offset):
        return [
            replace(pad, x=pad.x + (offset if pad.x > 0 else -offset), width=0.7)
            for pad in drawn(SOT5)
        ]

    assert not compare_pads(short(0.3), drawn(SOT5))
    assert compare_pads(short(0.4), drawn(SOT5)).wrong


def test_a_pad_much_smaller_than_the_package_needs_is_doubtful():
    short = [replace(pad, width=0.5) if pad.name == "2" else pad for pad in drawn(SOT5)]
    assert compare_pads(short, drawn(SOT5)) == PadDifferences(small=("2",))


@pytest.mark.parametrize(("hole", "fits"), [(1.0, True), (0.8, True), (0.7, False), (0, False)])
def test_a_pin_needs_a_hole_that_it_fits_through(hole, fits):
    row = [(str(n), 2.54 * n, 0) for n in range(4)]
    found = compare_pads(drawn(row, 1.7, 1.7, hole), drawn(row, 1.7, 1.7, 1.0))
    assert bool(found) != fits and len(found.no_hole) == (0 if fits else 4)


def test_holes_have_less_play_than_pads():
    inches = drawn([(str(n), 2.54 * n, 0) for n in range(10)], 1.7, 1.7, 1.0)
    metric = drawn([(str(n), 2.5 * n, 0) for n in range(10)], 1.7, 1.7, 1.0)
    assert compare_pads(inches, metric).wrong


def test_a_thermal_pad_may_have_another_name_vias_or_several_pieces():
    package = [*drawn(SOT5), Pad("6", 0, 0, 1.6, 1.6)]
    renamed = [*drawn(SOT5), Pad("EP", 0, 0, 1.4, 1.4)]
    vias = [Pad("6", x, y, 0.5, 0.5, 0.2) for x in (-0.5, 0.5) for y in (-0.5, 0.5)]
    pieces = [Pad("6", x, y, 0.6, 0.6) for x in (-0.5, 0.5) for y in (-0.5, 0.5)]
    for other in (renamed, [*package, *vias], [*drawn(SOT5), *pieces]):
        assert not compare_pads(other, package)
        assert not compare_pads(package, other)
    assert compare_pads(drawn(SOT5), package) == PadDifferences(missing=("6",))


@pytest.mark.parametrize("size", [0.6, 1.4])
def test_a_thermal_pad_may_have_the_name_of_the_pin_it_is_connected_to(size):
    package = [*drawn(SOT5), Pad("6", 0, 0, 1.0, 1.4)]
    assert not compare_pads([*drawn(SOT5), Pad("2", 0, 0, size, 1.4)], package)
    elsewhere = compare_pads([*drawn(SOT5), Pad("2", 0, 3, size, 1.4)], package)
    assert elsewhere == PadDifferences(missing=("6",))


@pytest.mark.parametrize(("hole", "fits"), [(1.0, True), (0.65, False), (0, False)])
def test_a_pad_with_another_name_needs_the_same_hole(hole, fits):
    row = [Pad(str(n), 2.54 * n, 0, 1.8, 1.8, 1.0) for n in range(3)]
    found = compare_pads([*row[:2], replace(row[2], name="A1", hole=hole)], row)
    assert found == (PadDifferences() if fits else PadDifferences(no_hole=("A1",)))


def test_a_thermal_pad_with_another_name_may_still_be_too_small():
    package = [*drawn(SOT5), Pad("6", 0, 0, 1.6, 1.6)]
    for name in ("6", "EP"):
        found = compare_pads([*drawn(SOT5), Pad(name, 0, 0, 0.6, 0.6)], package)
        assert found == PadDifferences(small=(name,))


def test_a_tab_that_belongs_to_a_pin_needs_the_name_of_that_pin():
    def with_tabs(*names):
        return [*drawn(SOT5), *(Pad(name, 5 * n, 5, 1.3, 0.6) for n, name in enumerate(names))]

    assert not compare_pads(with_tabs("2", "2"), with_tabs("2", "2"))
    assert not compare_pads(with_tabs("2", "8"), with_tabs("2", "2"))
    assert [name for name, _ in compare_pads(with_tabs("2", "3"), with_tabs("2", "2")).moved] == [
        "2"
    ]


def test_a_name_with_several_places_needs_a_pad_at_each_of_them():
    shield = [(-4, 3), (4, 3), (-4, -3), (4, -3)]
    package = [*drawn(SOT5), *(Pad("SH", x, y, 1, 1, 0.6) for x, y in shield)]
    numbered = [Pad(f"S{n}", x, y, 1, 1, 0.6) for n, (x, y) in enumerate(shield)]
    assert not compare_pads([*drawn(SOT5), *numbered], package)
    assert compare_pads(package[:-1], package).moved
    half = [*package[:-1], replace(package[-1], name="S4")]
    assert not compare_pads(half, package)


def test_the_cut_off_middle_lead_of_a_power_part_may_be_left_out():
    leads = [Pad("1", -5, -2.3, 2.2, 1.2), Pad("3", -5, 2.3, 2.2, 1.2), Pad("2", 1.3, 0, 6.4, 5.8)]
    with_lead = [*leads, Pad("2", -5, 0, 2.2, 1.2)]
    assert not compare_pads(with_lead, leads)
    assert compare_pads(leads, with_lead) == PadDifferences(bare=("2",))
    without_tab = [pad for pad in with_lead if pad.width < 6]
    assert compare_pads(without_tab, with_lead).wrong
    assert compare_pads([pad.flipped() for pad in with_lead], with_lead).mirrored


def test_extra_pads_are_fine_for_mounting_and_for_a_pin_that_is_there():
    assert not compare_pads([*drawn(SOT5), Pad("MP", 5, 5, 1, 1)], drawn(SOT5))
    assert not compare_pads([*drawn(SOT5), Pad("2", 5, 5, 1, 1)], drawn(SOT5))
    assert compare_pads([*drawn(SOT5), Pad("7", 5, 5, 1, 1)], drawn(SOT5)).extra == ("7",)


def test_footprints_without_a_common_pad_name_are_not_the_same():
    letters = [replace(pad, name="ABCDE"[n]) for n, pad in enumerate(drawn(SOT5))]
    found = compare_pads(letters, drawn(SOT5))
    assert (len(found.missing), len(found.extra)) == (5, 5)
    assert compare_pads([], drawn(SOT5)).missing == ("1", "2", "3", "4", "5")
    assert not compare_pads([], [])

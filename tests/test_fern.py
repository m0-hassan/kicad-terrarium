import pytest

from kicad_terrarium.core import fern
from kicad_terrarium.core.fern import GROWING, Breeze, Pose, draw_fern, root_column, stand
from kicad_terrarium.core.strokes import Canvas


def picture(time, breeze=None, size=(60, 26), **options):
    canvas = Canvas(*size)
    draw_fern(canvas, breeze or Breeze(1), time, **options)
    return canvas.cells


def room(columns, rows, part=(31, 11), words=5):
    """What is free beside a part of this size with words under it."""
    under = [root_column(columns, rows) - 6] * (words + 1)
    return tuple([0] * (rows - len(under) - part[1]) + [part[0]] * part[1] + under)


def test_the_fern_grows_and_then_keeps_its_size():
    young, grown, later = (len(picture(time)) for time in (0, GROWING, 3 * GROWING))
    assert young < grown / 3
    assert abs(grown - later) < grown / 5


def test_the_wind_moves_the_leaves_but_not_the_root():
    before, after = picture(10.0), picture(10.7)
    assert before != after
    ground = [place for place in before if place[1] == 25]
    assert ground and all(before[place].char == after[place].char for place in ground)


def test_a_gust_pushes_and_dies_down():
    calm, windy = Breeze(1), Breeze(1)
    windy.gust(5.0, 1.0)
    assert windy(5.7) > calm(5.7) + 0.5
    assert windy(9.0) == calm(9.0)


def test_gusts_are_planned_one_after_the_other_and_forgotten():
    breeze = Breeze(3)
    kept = []
    for step in range(3000):
        breeze.plan(step / 10)
        kept.append(len(breeze._gusts))
    assert 1 <= max(kept) <= 4


def test_the_same_seed_gives_the_same_wind():
    first, second = Breeze(7), Breeze(7)
    for breeze in (first, second):
        for step in range(200):
            breeze.plan(step / 10)
    assert [first(t / 7) for t in range(150)] == [second(t / 7) for t in range(150)]


def test_the_lower_frond_can_make_room():
    left = {column for column, row in picture(8.0) if row > 15}
    without = {column for column, row in picture(8.0, low=0.0) if row > 15}
    assert min(left) < min(without) - 5


def test_the_fern_fits_every_size():
    for size in ((8, 4), (30, 13), (150, 60)):
        cells = picture(9.0, size=size)
        assert cells and all(0 <= c < size[0] and 0 <= r < size[1] for c, r in cells)
        assert all(cell.char.isascii() and cell.char.isprintable() for cell in cells.values())


SIZES = [(30, 13), (44, 21), (56, 27), (68, 37), (110, 50)]
PARTS = [(12, 5), (31, 11), (31, 15), (40, 9), (24, 60)]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("part", [None, *PARTS])
def test_no_wind_pushes_a_leaf_over_the_edge_or_into_the_part(monkeypatch, size, part):
    """Every leaf is as long as its room allows, so hardly a dot has to be taken away."""
    space = (0,) * size[1]
    if part is not None:
        space = room(*size, (min(part[0], size[0]), min(part[1], size[1] - 6)))
    draw = {"room": space, "pose": stand(*size, space), "low": 0.0 if part else 1.0}
    picture(20, size=size, **draw)
    seen, is_free = [], fern._is_free
    monkeypatch.setattr(fern, "_is_free", lambda *a: seen.append(is_free(*a)) or seen[-1])
    breeze = Breeze(4)
    for step in range(25):
        breeze.plan(20 + step * 0.7)
        cells = picture(20 + step * 0.7, breeze, size, **draw)
        assert all(space[row] <= column < size[0] for column, row in cells)
    assert seen.count(False) <= 0.005 * len(seen)


def test_the_fern_bends_over_a_part_if_there_is_room_and_stands_beside_it_if_not():
    over, beside = (picture(20, size=(56, 27), room=room(56, 27, (31, n))) for n in (12, 20))
    assert min(column for column, _row in over) < 15
    assert min(column for column, _row in beside) > 31
    assert min(row for _column, row in beside) < 4


def test_a_part_that_needs_the_whole_side_leaves_only_what_grows_beside_the_words():
    cells = picture(20, size=(44, 21), room=room(44, 21, (44, 15)), low=0.0)
    assert cells and min(row for _column, row in cells) >= 15


def test_leaves_get_shorter_little_by_little():
    space = room(56, 27)
    lengths = fern._reaches(56, 27, space, fern._TALL, stand(56, 27, space))
    assert len(lengths) > 15
    for side in (0, 1):
        steps = [abs(a[side] - b[side]) for a, b in zip(lengths, lengths[1:], strict=False)]
        assert max(steps[:-1]) < 2


def test_a_pose_changes_step_by_step_and_arrives():
    old, new = Pose(1, 100, 100, 100, 1), Pose(0, 60, 20, 30, 0.5)
    halfway = old.toward(new, 0.5)
    assert halfway == Pose(0.5, 80, 60, 65, 0.75)
    pose = old
    for _step in range(30):
        pose = pose.toward(new, 0.4)
    assert pose is new


@pytest.mark.parametrize("size", [*SIZES, (47, 23), (120, 24)])
def test_without_a_part_the_fern_makes_its_wide_arch(size):
    pose = stand(*size, (0,) * size[1])
    assert pose.free == 1
    cells = picture(20, size=size, low=0.0)
    columns, rows = [c for c, _r in cells], [r for _c, r in cells]
    assert max(columns) - min(columns) >= 0.9 * 2 * (max(rows) - min(rows)) * 0.8

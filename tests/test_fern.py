from kicad_terrarium.core.fern import GROWING, Breeze, draw_fern
from kicad_terrarium.core.strokes import Canvas


def picture(time, breeze=None, size=(60, 26), low=1.0):
    canvas = Canvas(*size)
    draw_fern(canvas, breeze or Breeze(1), time, low)
    return canvas.cells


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

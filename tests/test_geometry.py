import math

from studio.geometry import TIP_WIDTH, polyline


def test_polyline_plain():
    ops, tri = polyline([[0, 0], [1, 0], [1, 1]])
    assert ops == [("move", (0.0, 0.0)), ("line", (1.0, 0.0)), ("line", (1.0, 1.0))]
    assert tri is None


def test_polyline_corner_is_clamped_and_rounded():
    ops, _ = polyline([[0, 0], [1, 0], [1, 1]], corner=5)
    assert ops[1] == ("line", (0.5, 0.0))
    assert ops[2] == ("quad", (1.0, 0.0), (1.0, 0.5))


def test_polyline_tip_shortens_the_line():
    ops, tri = polyline([[0, 0], [2, 0]], tip=0.5)
    assert tri[0] == (2.0, 0.0)
    assert math.isclose(tri[1][0], 1.5) and math.isclose(tri[1][1] - tri[2][1], 0.5 * TIP_WIDTH)
    assert math.isclose(ops[-1][1][0], 1.55)


def test_polyline_closed_has_no_tip():
    _, tri = polyline([[0, 0], [1, 0], [1, 1]], tip=0.3, closed=True)
    assert tri is None


def test_cover_crop():
    from studio.geometry import cover_crop

    assert cover_crop(1000, 1000, 2.0, 0.45) == (0, 200, 1000, 500)
    assert cover_crop(1000, 1000, 2.0, 0.0) == (0, 0, 1000, 500)  # clamped to the picture
    assert cover_crop(1000, 500, 1.0) == (250, 0, 500, 500)


def test_trimmed():
    from studio.geometry import trimmed

    assert trimmed({}) is None
    assert trimmed({"draw_from": 0.0, "draw_to": 1.0}) is None
    assert trimmed({"draw_from": 0.7, "draw_to": 0.4}) == (0.7, 0.7)
    assert trimmed({"draw_to": 1.5, "draw_from": 0.2}) == (0.2, 1.0)

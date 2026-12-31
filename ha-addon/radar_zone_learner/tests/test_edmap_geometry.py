"""Map geometry and the estimate of a sensor's direction, on made-up flats."""
import base64
import math
import random
import unittest

from radar_zone_learner.core import mapgeom as G
from radar_zone_learner.core import poseest as E
from radar_zone_learner.core.grids import GridGeom
from radar_zone_learner.core.params import DEFAULT_PARAMS
from tests import editor_fixtures as F

GEOM = GridGeom(DEFAULT_PARAMS)
POSE = {"x_cm": 48, "y_cm": 280, "heading_deg": 90, "mirror": False}


def floor_of(rows, scale=1):
    """A floor from text, one character per ``scale`` x ``scale`` cells of 10 cm."""
    w, h = len(rows[0]) * scale, len(rows) * scale
    out = bytearray((w * h + 7) // 8)
    for j in range(h):
        for i in range(w):
            if rows[j // scale][i // scale] == "#":
                k = j * w + i
                out[k >> 3] |= 1 << (k & 7)
    return G.Floor({"cell_cm": 10, "w": w, "h": h, "bits_b64": base64.b64encode(bytes(out)).decode()})


# a room with an alcove and a corridor, 50 cm per character: no direction looks like another one
FLAT = floor_of(["............",
                 ".#######....",
                 ".#######....",
                 ".###########",
                 ".###########",
                 ".#######....",
                 ".####.......",
                 ".####.......",
                 "............"], 5)


def walk_on(floor, pose, seconds=6000, seed=3, far=5.0, keep=lambda x, y: True):
    """[[x, y, s]] of the radar's grid for somebody who walks all over the floor in view."""
    rng, g = random.Random(seed), {}
    n = 0
    while n < seconds:
        r, a = far * math.sqrt(rng.random()), math.radians(rng.uniform(-60, 60))
        x, y = r * math.sin(a), r * math.cos(a)
        if floor.at(*G.to_map(pose, x, y)) and keep(x, y):
            c = GEOM.cell_of(x, y)
            g[c] = g.get(c, 0) + 1
            n += 1
    return [[round(GEOM.cell_xy(c)[0] * 100), round(GEOM.cell_xy(c)[1] * 100), float(v)] for c, v in sorted(g.items())]


class ShapeTest(unittest.TestCase):
    def test_scale_is_the_median_and_names_what_disagrees(self):
        rooms = F.example_map()["rooms"]
        self.assertEqual(G.scale_from_rooms(rooms), (50.0, []))
        rooms[2]["w_m"] = 9.0
        self.assertEqual(G.scale_from_rooms(rooms), (50.0, ["r3/w"]))
        self.assertIsNone(G.scale_from_rooms([dict(r, w_m=None, h_m=None) for r in rooms]))

    def test_area_and_crossing(self):
        self.assertEqual(G.poly_area_m2([[120, 100], [420, 100], [420, 250], [120, 250]]), 4.5)
        self.assertTrue(G.poly_is_simple([[0, 0], [100, 0], [100, 100], [50, 30], [0, 100]]))
        for bad in ([[0, 0], [100, 100], [100, 0], [0, 100]],                    # a bow tie
                    [[0, 0], [100, 0], [50, 0], [50, 50]],                       # an edge that runs back
                    [[0, 0], [100, 0], [100, 100], [50, 0], [0, 100]]):          # a corner on another edge
            self.assertFalse(G.poly_is_simple(bad), bad)

    def test_sector_and_share(self):
        s = G.sector_poly(POSE, 600, 120)
        self.assertEqual(s[0], [48.0, 280.0])
        self.assertTrue(G.point_in_poly(300, 280, s))
        self.assertFalse(G.point_in_poly(20, 280, s))                            # behind the sensor
        self.assertFalse(G.point_in_poly(660, 280, s))                           # too far
        self.assertEqual(G.cover_share([[200, 200], [300, 200], [300, 300], [200, 300]], s), 1.0)
        half = G.cover_share([[548, 200], [748, 200], [748, 360], [548, 360]], s)
        self.assertAlmostEqual(half, 0.48, delta=0.03)
        self.assertEqual(G.cover_share([[700, 0], [800, 0], [800, 90], [700, 90]], s), 0.0)

    def test_cells_of_a_zone_lie_in_the_zone_for_every_pose(self):
        poly = [[120, 100], [420, 100], [420, 250], [260, 250], [260, 180], [120, 180]]
        for heading in (60, 90, 117):
            for mirror in (False, True):
                pose = dict(POSE, x_cm=51, y_cm=283, heading_deg=heading, mirror=mirror)      # no middle of a cell on an edge
                cells = G.zone_cells(poly, pose, GEOM)
                self.assertAlmostEqual(len(cells) * 0.04, G.poly_area_m2(poly), delta=0.35)
                self.assertTrue(all(G.point_in_poly(*G.to_map(pose, *GEOM.cell_xy(c)), poly) for c in cells))

    def test_a_tiny_zone_has_cells_and_one_behind_the_sensor_has_none(self):
        self.assertTrue(1 <= len(G.zone_cells([[200, 200], [208, 200], [208, 208], [200, 208]], POSE, GEOM)) <= 4)
        self.assertEqual(G.zone_cells([[0, 200], [20, 200], [20, 300], [0, 300]], POSE, GEOM), frozenset())

    def test_with_a_height_the_cells_still_lie_in_the_zone(self):
        poly = [[250, 180], [420, 180], [420, 380], [250, 380]]
        pose = dict(POSE, x_cm=51, y_cm=283, heading_deg=90, mirror=True, height_cm=220)
        cells = G.zone_cells(poly, pose, GEOM)
        self.assertTrue(cells)
        self.assertTrue(all(G.point_in_poly(*G.to_map(pose, *GEOM.cell_xy(c)), poly) for c in cells))
        self.assertNotEqual(cells, G.zone_cells(poly, dict(pose, height_cm=None), GEOM))
        self.assertEqual(G.zone_cells(poly, dict(pose, height_cm=100), GEOM), G.zone_cells(poly, dict(pose, height_cm=None), GEOM))
        self.assertTrue(G.zone_cells([[300, 280], [306, 280], [306, 286], [300, 286]], pose, GEOM))

    def test_right_below_the_radar(self):
        self.assertEqual(G.to_map({"x_cm": 0, "y_cm": 0, "heading_deg": 90, "mirror": False, "height_cm": 250}, 0.0, 1.0), (0.0, 0.0))

    def test_floor(self):
        fl = G.Floor(F.example_map()["floor"])
        self.assertEqual((fl.at(50, 50), fl.at(30, 50), fl.at(-5, 50), fl.at(5000, 50)), (True, False, False, False))
        self.assertEqual(fl.distance_cm(50, 50), 0)
        self.assertAlmostEqual(fl.distance_cm(15, 100), 25)
        self.assertEqual(fl.distance_cm(-100, 100), math.inf)
        self.assertEqual(fl.count(), 64 * 48 + 56 * 40 + 64 * 32)
        with self.assertRaises(ValueError):
            G.Floor({"cell_cm": 10, "w": 9, "h": 9, "bits_b64": "AAAA"})


class EstimateTest(unittest.TestCase):
    def test_found_with_and_without_mirroring(self):
        for heading, mirror in ((90, False), (90, True), (105, True)):
            pose = {"x_cm": 55, "y_cm": 200, "heading_deg": heading, "mirror": mirror}
            e = E.estimate(walk_on(FLAT, pose), FLAT, 55, 200, 7)
            self.assertEqual((e.status, e.mirror, e.at_ms), ("found", mirror, 7), e)
            self.assertLessEqual(E.turn(e.heading_deg, heading), 6, e)
            self.assertGreater(e.share, 0.95)

    def test_a_spot_tapped_beside_the_sensor_never_swaps_left_and_right(self):
        """Up to a metre beside: the answer may be "not sure" or "does not fit", but not the wrong side."""
        wide = floor_of(["............", ".########...", ".########...", ".########...", ".########...", ".########...", "............"], 5)
        bend = floor_of(["............", ".##########.", ".##########.", ".##########.", ".####.......", ".####.......", ".####.......", "............"], 5)
        right = 0
        for fl, x, y, heading in ((FLAT, 55, 200, 90), (FLAT, 55, 120, 100), (FLAT, 55, 330, 60), (wide, 55, 80, 110), (bend, 55, 150, 90), (bend, 540, 120, 270)):
            for mirror in (False, True):
                walked = walk_on(fl, {"x_cm": x, "y_cm": y, "heading_deg": heading, "mirror": mirror})
                for off, a in ((0, 0), *((d, a) for d in (70, 100) for a in range(0, 360, 45))):
                    e = E.estimate(walked, fl, x + off * math.cos(math.radians(a)), y + off * math.sin(math.radians(a)), 0)
                    self.assertIn(e.mirror, (None, mirror), (x, y, heading, off, a, e))
                    right += e.status == "found"
        self.assertGreater(right, 40)

    def test_walking_on_one_side_of_the_axis_never_swaps_left_and_right(self):
        """A metre beside, and people walk mostly to the left or to the right of the sensor's axis: from there the wrong side fits too."""
        bend = floor_of(["............", ".##########.", ".##########.", ".##########.", ".####.......", ".####.......", ".####.......", "............"], 5)
        right = 0
        for fl, x, y, heading, angles in ((FLAT, 55, 200, 90, (45, 90, 315)), (FLAT, 55, 120, 100, (0, 270, 315)), (bend, 55, 150, 90, (45, 315))):
            for keep in (lambda u, v: u > 0, lambda u, v: u < 0, lambda u, v: u > -0.5, lambda u, v: u < 0.3):
                for mirror in (False, True):
                    walked = walk_on(fl, {"x_cm": x, "y_cm": y, "heading_deg": heading, "mirror": mirror}, keep=keep)
                    for off, a in ((0, 0), *((100, a) for a in angles)):
                        e = E.estimate(walked, fl, x + off * math.cos(math.radians(a)), y + off * math.sin(math.radians(a)), 0)
                        self.assertIn(e.mirror, (None, mirror), (x, y, heading, off, a, e))
                        right += e.status == "found"
        self.assertGreater(right, 10)                                         # it still answers where it can
        far = walk_on(FLAT, {"x_cm": 55, "y_cm": 330, "heading_deg": 60, "mirror": True}, seed=11, keep=lambda u, v: u > 0.5)
        for off, a in ((100, 7), (110, 7), (110, 29)):
            e = E.estimate(far, FLAT, 55 + off * math.cos(math.radians(a)), 330 + off * math.sin(math.radians(a)), 0)
            self.assertIn(e.mirror, (None, True), (off, a, e))

    def test_too_little_says_how_much(self):
        pose = {"x_cm": 55, "y_cm": 200, "heading_deg": 90, "mirror": False}
        e = E.estimate(walk_on(FLAT, pose, 540), FLAT, 55, 200, 0)
        self.assertEqual((e.status, e.heading_deg, e.walk_s, e.need_s), ("too_little", None, 540, 1800))
        self.assertIn("9 minutes", e.text)
        self.assertEqual(E.estimate([[10, 110, 5000.0]], FLAT, 55, 200, 0).status, "too_little")            # one place is no walking

    def test_no_floor_and_nothing_fits(self):
        walk = walk_on(FLAT, {"x_cm": 55, "y_cm": 200, "heading_deg": 90, "mirror": False})
        self.assertEqual(E.estimate(walk, None, 55, 200, 0).status, "no_floor")
        self.assertEqual(E.estimate(walk, floor_of(["....", "...."], 5), 55, 200, 0).status, "no_floor")
        small = floor_of(["....", ".##.", "...."], 5)
        self.assertEqual(E.estimate(walk, small, 55, 60, 0).status, "no_fit")

    def test_two_directions_fit(self):
        hall = floor_of(["#" * 24] * 24, 5)
        pose = {"x_cm": 600, "y_cm": 600, "heading_deg": 90, "mirror": False}
        e = E.estimate(walk_on(hall, pose), hall, 600, 600, 0)
        self.assertEqual((e.status, e.mirror), ("two_fit", None))
        self.assertIsNotNone(e.other_deg)

    def test_symmetric_walking_leaves_left_and_right_open(self):
        lane = floor_of(["............", ".###########", "............"], 5)       # a corridor seen from its end
        e = E.estimate(walk_on(lane, {"x_cm": 55, "y_cm": 75, "heading_deg": 90, "mirror": False}), lane, 55, 75, 0)
        self.assertEqual((e.status, e.mirror), ("mirror_unclear", None), e)
        self.assertLessEqual(E.turn(e.heading_deg, 90), 4)
        known = E.estimate(walk_on(lane, {"x_cm": 55, "y_cm": 75, "heading_deg": 90, "mirror": True}), lane, 55, 75, 0, mirror=True)
        self.assertEqual((known.status, known.mirror), ("found", True))

    def test_first_heading_looks_into_the_room(self):
        self.assertLessEqual(E.turn(E.first_heading(55, 200, FLAT), 90), 30)
        self.assertLessEqual(E.turn(E.first_heading(340, 160, FLAT), 270), 35)
        self.assertEqual(E.first_heading(5, 5, None), 0)


def found(deg, mirror=False, status="found"):
    from radar_zone_learner.core.maptypes import PoseEstimate
    return PoseEstimate(status, deg, None if status != "found" else mirror, 0.95, 0.6, text="t")


class PoseTrackerTest(unittest.TestCase):
    AUTO = {"x_cm": 1, "y_cm": 2, "heading_deg": 90, "heading_mode": "auto", "mirror": False, "mirror_mode": "auto"}

    def heading(self, t, pose=None):
        p = t.in_force("s1", pose or self.AUTO)
        return p["heading_deg"], p["mirror"]

    def test_applied_when_it_differs(self):
        t = E.PoseTracker()
        self.assertIsNone(t.update("s1", found(92), self.AUTO, 1, False, "R", "a"))
        self.assertEqual(self.heading(t), (90, False))
        a = E.PoseTracker().update("s1", found(130, True), self.AUTO, 1, False, "R", "a")
        self.assertEqual((a.text, a.id[:8]), ("R: direction 90\u00b0 to 130\u00b0, left and right swapped", "pose:s1:"))

    def test_by_hand_is_never_changed(self):
        t = E.PoseTracker()
        hand = dict(self.AUTO, heading_mode="hand", mirror_mode="hand")
        self.assertIsNone(t.update("s1", found(200, True), hand, 1, True, "R", "a"))
        self.assertEqual(self.heading(t, hand), (90, False))
        self.assertEqual(t.estimate_of("s1").heading_deg, 200)                    # the hint
        half = dict(self.AUTO, heading_mode="hand")
        self.assertIsNone(t.update("s1", found(200, True), half, 1, True, "R", "a"))         # judged for another direction
        self.assertIsNotNone(t.update("s1", found(95, True), half, 1, True, "R", "a"))
        self.assertEqual(self.heading(t, half), (90, True))

    def test_a_turned_sensor_needs_two_nights(self):
        t = E.PoseTracker()
        t.update("s1", found(91), self.AUTO, 1, True, "R", "a")                   # confirmed as drawn
        self.assertIsNone(t.update("s1", found(150), self.AUTO, 2, False, "R", "a"))
        self.assertIsNone(t.update("s1", found(150), self.AUTO, 3, True, "R", "a"))
        t = E.PoseTracker(t.export())                                             # a restart between the nights
        self.assertIsNone(t.update("s1", found(220), self.AUTO, 4, True, "R", "a"))          # not the same answer
        self.assertEqual(self.heading(t)[0], 90)
        a = t.update("s1", found(224), self.AUTO, 5, True, "R", "a")
        self.assertIn("seems to have been turned", a.why)
        self.assertTrue(t.turned(a.id))
        self.assertEqual(self.heading(t)[0], 224)

    def test_a_new_position_is_a_new_question(self):
        t = E.PoseTracker()
        t.update("s1", found(91), self.AUTO, 1, True, "R", "a")
        a = t.update("s1", found(150), self.AUTO, 2, False, "R", "b")
        self.assertIsNotNone(a)
        self.assertFalse(t.turned(a.id))

    def test_the_side_judged_from_the_old_spot_does_not_stay(self):
        for status in ("mirror_unclear", "two_fit", "no_fit", "too_little"):
            t = E.PoseTracker()
            t.update("s1", found(91, True), self.AUTO, 1, True, "R", "a")
            self.assertEqual(self.heading(t), (91, True))
            t.update("s1", found(91, status=status), self.AUTO, 2, False, "R", "a")
            self.assertEqual(self.heading(t), (91, True))                         # the same spot: once clear is clear
            t.update("s1", found(91, status=status), self.AUTO, 3, False, "R", "b")
            self.assertEqual(self.heading(t), (91, False), status)

    def test_undo_is_remembered(self):
        t = E.PoseTracker()
        a = t.update("s1", found(150), self.AUTO, 1, True, "R", "a")
        self.assertTrue(t.undo(a.id))
        self.assertFalse(t.undo(a.id))
        self.assertEqual(self.heading(t), (90, False))
        self.assertIsNone(t.update("s1", found(152), self.AUTO, 2, True, "R", "a"))
        self.assertTrue(t.adjustments()[0].undone)
        self.assertFalse(t.adjustments()[0].can_undo)

    def test_broken_stored_data_start_again(self):
        for bad in ({"n": 1}, {"n": 1, "log": [], "sources": {"s1": 5}}, {"n": 1, "sources": {}, "log": [{"id": 1}]}):
            self.assertEqual(E.PoseTracker(bad).export(), {"n": 0, "sources": {}, "log": []})


if __name__ == "__main__":
    unittest.main()

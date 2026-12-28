"""What the LD2454 tells the room light: ``sights`` after every batch, and the quick message of the node (contract 3.1, 6.1)."""
import json
import unittest

from radar_zone_learner.core import mapgeom
from radar_zone_learner.core.maptypes import IgnoreArea
from tests.test_edmap_source import POSE, ZONE, Pair, cfg


def quick(**more):
    m = {"v": 1, "b": "000000a1", "n": 1, "t": 0, "s": 5, "a0": 230, "a1": 30, "q": 45200, "p": [0, 500, 2000, -35], **more}
    return json.dumps({k: v for k, v in m.items() if v is not None}).encode()


class SightsTest(unittest.TestCase):
    def test_called_at_the_end_of_every_batch_in_both_modes(self):
        p, got = Pair(), {"s1": [], "s2": []}
        for s in (p.a, p.b):
            s.on_batch = lambda src: got[src.id].append(src.sights(p.ms))
        p.run(8)
        self.assertEqual(len(got["s1"]), len(got["s2"]))
        self.assertGreater(len(got["s1"]), 10)
        self.assertTrue(all(g == () for g in got["s1"]))
        for v in got.values():
            v.clear()
        p.run(2, (0.5, 2.0))
        self.assertEqual([[(s.track, s.x_cm, s.y_cm, s.hits, s.age_ms) for s in g] for g in got["s1"]],
                         [[(s.track, s.x_cm, s.y_cm, s.hits, s.age_ms) for s in g] for g in got["s2"]])
        first = got["s2"][0][0]
        self.assertEqual((first.source, first.hits), ("s2", 5))
        self.assertEqual((round(first.x_cm, 6), round(first.y_cm, 6)), tuple(round(v, 6) for v in mapgeom.to_map(POSE, 0.5, 2.0)))
        self.assertEqual([g[0].hits for g in got["s2"]], [5, 10, 10, 10])
        p.run(1)
        self.assertEqual(got["s2"][-1], ())

    def test_from_the_first_detection_on(self):
        p = Pair()
        p.run(8)
        t0 = p.ms
        got = []
        p.b.on_batch = lambda src: got.append([s.hits for s in src.sights(p.ms)])
        p.run(0.5, lambda t: (0.5, 2.0) if p.ms == t0 + 200 else None)
        p.run(0.5, lambda t: (0.5, 2.0) if p.ms in (t0 + 600, t0 + 700) else None)
        p.run(1.5)
        p.run(0.5, lambda t: (0.5, 2.0) if p.ms == t0 + 2600 else None)
        self.assertEqual(got[:2], [[1], [3]])
        self.assertEqual(got[-1], [1])

    def test_ignore_areas_and_the_mode_off(self):
        p = Pair()
        p.b.configure(cfg("s2", False), [ZONE], None, {"m0001": 20}, (IgnoreArea("i1", 0.5, 2.0, 0.4),))
        p.run(8)
        p.run(1, (0.5, 2.0))
        self.assertEqual((len(p.a.sights(p.ms)), p.b.sights(p.ms)), (1, ()))
        p.a.configure(cfg("s1", True, enabled=False), [], None, {}, ())
        self.assertEqual(p.a.sights(p.ms), ())

    def test_a_broken_receiver_does_not_reach_the_learner(self):
        p = Pair()
        p.a.on_batch = lambda src: 1 / 0
        p.run(1)
        self.assertGreater(p.learner.tap_errors, 0)


class QuickTest(unittest.TestCase):
    def setUp(self):
        self.p = Pair()
        self.p.run(8)
        self.dev = self.p.ms - 1_767_571_200_000 + 60_000        # uptime now, as ``Pair`` counts it

    def ask(self, src=None, late=0, **more):
        return (src or self.p.b).quick(quick(**{"t": self.dev, **more}), self.p.ms + late)

    def test_a_good_one(self):
        for src in (self.p.a, self.p.b):
            s = self.ask(src)
            self.assertEqual((s.source, s.track, s.hits), (src.id, -1, 3))
            self.assertEqual((s.x_cm, s.y_cm), mapgeom.to_map(POSE, 0.5, 2.0))
            self.assertLess(s.age_ms, 200)
        self.assertIsNotNone(self.ask(n=2, later=1))                       # an unknown key

    def test_not_usable(self):
        for more in ({"v": 2}, {"v": True}, {"v": None}, {"b": "000000A1"}, {"b": 5}, {"b": "000000a1\n"}, {"n": -1}, {"n": 1.0}, {"t": "1"}, {"a0": 10},
                     {"a1": -1}, {"a0": 120001}, {"q": None}, {"p": None}, {"p": [0, 1, 2]}, {"p": [3, 1, 2, 3]}, {"p": [0, 40000, 2, 3]},
                     {"p": [0, 1, 2, None]}, {"x": "y" * 300}):
            self.assertIsNone(self.ask(**more), more)
        for raw in (b"", b"\xff", b"[]", b"5", b"{", b"[" * 200, None, "text"):
            self.assertIsNone(self.p.b.quick(raw, self.p.ms))
        self.assertIsNotNone(self.ask())

    def test_repeated_old_and_foreign(self):
        self.assertIsNotNone(self.ask(n=5))
        for n in (5, 4):
            self.assertIsNone(self.ask(n=n))
        self.assertIsNone(self.ask(n=6, b="000000b2"))                     # not the board the frames come from
        self.assertIsNone(self.ask(n=7, a0=3300, a1=3100))
        self.assertIsNone(self.ask(n=8, late=3500))                        # it lay somewhere on its way
        self.assertIsNotNone(self.ask(n=9, late=300))

    def test_before_the_first_frames_any_board_is_right(self):
        p = Pair()
        self.assertIsNotNone(p.b.quick(quick(b="000000b2", t=5), p.ms))

    def test_the_filters_of_the_frames(self):
        self.p.b.configure(cfg("s2", False), [ZONE], None, {"m0001": 20}, (IgnoreArea("i1", 0.5, 2.0, 0.4),))
        self.assertIsNone(self.ask())
        self.assertIsNotNone(self.ask(n=2, p=[0, 1500, 2000, 0]))

        class Nowhere:
            def distance_cm(self, x, y):
                return 1000.0
        self.p.b.configure(cfg("s2", False), [ZONE], Nowhere(), {"m0001": 20}, ())
        self.assertIsNone(self.ask(n=3, p=[0, -1500, 5000, 0]))
        self.assertIsNotNone(self.ask(n=4, p=[0, 0, 2500, 0]))             # in a zone the owner drew
        self.p.b.configure(cfg("s2", False, enabled=False), [], None, {}, ())
        self.assertIsNone(self.ask(n=5))


if __name__ == "__main__":
    unittest.main()

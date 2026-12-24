"""The LD2454 as a source: both modes see the same, its own grids, what it says about its state."""
import unittest

from radar_zone_learner.core import Learner, mapgeom
from radar_zone_learner.core.maptypes import SourceMessage
from radar_zone_learner.core.params import DEFAULT_P6, DEFAULT_PARAMS
from radar_zone_learner.core.source_ld2454 import Ld2454Source
from radar_zone_learner.core.sources import registry
from radar_zone_learner.core.types import FixedOffsetTime, FramesMessage, NodeStatus
from replay.batcher import Batcher, format_frames

T0 = 1_767_571_200_000
POSE = {"x_cm": 0, "y_cm": 300, "heading_deg": 90, "mirror": False}
ZONE = {"id": "m0001", "poly_cm": [[150, 200], [350, 200], [350, 400], [150, 400]], "margin_cm": 25, "count_passers": False}


def cfg(sid, attached, **kw):
    return {"id": sid, "type": "ld2454", "name": sid, "node_prefix": "node_" + sid, "attached": attached, "enabled": True, "pose": POSE,
            "range_cm": 600, "fov_deg": 120, **kw}


class Pair:
    """The same payloads for the learner with a tap and for a node of its own."""

    def __init__(self):
        tm = FixedOffsetTime(0)
        self.learner = Learner(DEFAULT_PARAMS, tm)
        self.a = Ld2454Source("s1", True, DEFAULT_PARAMS, DEFAULT_P6, tm)
        self.b = Ld2454Source("s2", False, DEFAULT_PARAMS, DEFAULT_P6, tm)
        self.a.attach(self.learner)
        self.learner.taps = [self.a]
        for s, att in ((self.a, True), (self.b, False)):
            s.configure(cfg(s.id, att), [ZONE], None, {"m0001": 20}, ())
        self.ms, self.seq, self.b0 = T0, 0, Batcher(60_000)

    def run(self, secs, at=None, pw=3, frames=True):
        for _ in range(int(secs * 2)):
            for k in range(5):
                dev = self.ms - T0 + 60_000
                xy = at(dev / 1000.0 - 60) if callable(at) else at
                self.b0.add(self.seq, dev, ((0, int(xy[0] * 1000), int(xy[1] * 1000), 0),) if xy else (), dev)
                self.seq += 1
                self.ms += 100
            dev = self.ms - T0 + 60_000
            args = (1, 1, pw, "A") if pw & 1 else (None, None, pw, "N")
            raw = format_frames(self.b0.close(dev), dev, "000000a1", *args).encode()
            if frames:
                self.learner.handle(FramesMessage(raw, self.ms))
                self.b.on_message(SourceMessage("s2", "frames", "t", raw, False, self.ms), self.ms)
            if self.ms % 1000 == 0:
                self.learner.tick(self.ms)
                self.a.tick(self.ms)
                self.b.tick(self.ms)

    def states(self):
        return self.a.now(self.ms).state, self.b.now(self.ms).state


class SourceTest(unittest.TestCase):
    def test_both_modes_see_the_same(self):
        p = Pair()
        p.run(8)
        self.assertEqual(p.states(), ("live", "live"))
        seen = set()
        for at in (lambda t: (0.0, 0.8 + (t - 8) * 0.5), (0.0, 2.5), None, (0.0, 2.6), (1.9, 1.2), None):
            for _ in range(8):
                p.run(1, at)
                a, b = p.a.votes()["m0001"], p.b.votes()["m0001"]
                self.assertEqual((a.valid, a.occ, a.held, a.left_s, a.via, len(a.people)), (b.valid, b.occ, b.held, b.left_s, b.via, len(b.people)))
                self.assertEqual([(q.x_cm, q.y_cm) for q in p.a.people()], [(q.x_cm, q.y_cm) for q in p.b.people()])
                seen.add((a.occ, a.held))
        self.assertEqual(seen, {(True, False), (True, True), (False, False)})
        a, b = (sum(s for _, _, s in src.heat("walk")) for src in (p.a, p.b))
        self.assertGreater(b, 3)
        self.assertAlmostEqual(a, b, delta=2)
        self.assertGreater(sum(s for _, _, s in p.b.heat("presence")), b)            # the learner adds a stay when it has ended

    def test_people_are_in_map_centimetres(self):
        p = Pair()
        p.run(8)
        p.run(4, (0.5, 2.0))
        q = p.b.people()[0]
        self.assertEqual((q.source, round(q.x_cm), round(q.y_cm)), ("s2", *(round(v) for v in mapgeom.to_map(POSE, 0.5, 2.0))))

    def test_states(self):
        p = Pair()
        self.assertEqual(p.states(), ("waiting", "waiting"))
        p.run(8)
        p.run(20, None, frames=False)
        self.assertEqual(p.states(), ("silent", "silent"))
        self.assertFalse(p.b.votes()["m0001"].valid)
        p.run(6)
        self.assertEqual(p.states(), ("live", "live"))
        p.run(4, None, pw=0)
        self.assertEqual(p.b.now(p.ms).state, "off")
        p.run(25, None, frames=False)
        self.assertEqual(p.b.now(p.ms).state, "off")                 # it reports twice a minute only
        p.learner.handle(NodeStatus(False, p.ms))
        p.b.on_message(SourceMessage("s2", "status", "t", b"offline", True, p.ms), p.ms)
        self.assertEqual(p.states(), ("offline", "offline"))
        p.b.configure(cfg("s2", False, enabled=False), [], None, {}, ())
        self.assertEqual((p.b.now(p.ms).state, p.b.topics(), p.b.votes()), ("disabled", (), {}))

    def test_messages_that_mean_nothing(self):
        p = Pair()
        p.run(8)
        for m in (SourceMessage("s2", "frames", "t", b"\xff{", False, p.ms), SourceMessage("s2", "status", "t", b"\xff", False, p.ms),
                  SourceMessage("s2", "other", "t", b"1", False, p.ms), SourceMessage("s2", "frames", "t", b"{}", True, p.ms)):
            p.b.on_message(m, p.ms)
        self.assertEqual(p.b.now(p.ms).state, "live")
        self.assertEqual(p.b.unit.obs.counters["parse_errors"], 1)

    def test_its_grids_survive_a_restart_but_not_another_board(self):
        p = Pair()
        p.run(8)
        p.run(6, lambda t: (0.0, 1.0 + (t - 8) * 0.7))
        data = p.b.export()
        self.assertIsNone(p.a.export())
        self.assertGreater(sum(s for _, _, s in p.b.heat("walk")), 3)
        for prefix, same in (("node_s2", True), ("node_x", False)):
            s = Ld2454Source("s2", False, DEFAULT_PARAMS, DEFAULT_P6, FixedOffsetTime(0))
            s.configure(cfg("s2", False, node_prefix=prefix), [ZONE], None, {"m0001": 20}, ())
            s.load(data)
            self.assertEqual(s.heat("walk") == p.b.heat("walk"), same)
        for bad in (None, 5, {"node_prefix": "node_x"}, dict(data, node_prefix="node_x", walk="?"), dict(data, node_prefix="node_x", nc=3)):
            s.load(bad)
            self.assertEqual(s.heat("walk"), [])

    def test_the_night_fades_by_the_hours_seen(self):
        p = Pair()
        p.run(8)
        p.run(6, lambda t: (0.0, 1.0 + (t - 8) * 0.7))
        u = p.b.unit
        before = sum(u.walk)
        u.obs.obs_s_since_extraction = DEFAULT_PARAMS.hl_slow_h * 3600.0
        p.b.nightly(p.ms)
        self.assertAlmostEqual(sum(u.walk), before / 2, places=3)
        p.b.nightly(p.ms)
        self.assertAlmostEqual(sum(u.walk), before / 2, places=3)

    def test_a_new_delay_keeps_the_zone_a_new_shape_starts_it_again(self):
        p = Pair()
        p.run(8)
        p.run(4, (0.0, 2.5))
        p.b.configure(cfg("s2", False), [ZONE], None, {"m0001": 60}, ())
        self.assertTrue(p.b.votes()["m0001"].occ)
        p.b.configure(cfg("s2", False), [dict(ZONE, margin_cm=0)], None, {"m0001": 60}, ())
        self.assertFalse(p.b.votes()["m0001"].valid)
        p.run(5, (0.0, 2.5))
        self.assertTrue(p.b.votes()["m0001"].occ)

    def test_the_type_is_registered(self):
        self.assertIs(registry()["ld2454"], Ld2454Source)


if __name__ == "__main__":
    unittest.main()

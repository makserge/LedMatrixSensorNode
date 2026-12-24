"""0.8.0: ``Learner.explain_view`` and ``ZoneEval.explain``: why a zone is on, held or off, and what a watched place misses."""
import json
import random
import unittest
from dataclasses import replace

from radar_zone_learner.core import movedfrom
from radar_zone_learner.core.params import DEFAULT_P7
from radar_zone_learner.core.types import SpotName

from .test_labels import BED, press, setup
from .test_learner import BASE_MS, sit_fn
from .test_p5_items import places
from .test_zoneeval import FAR, IN, Tr, make, resume, run


def cand(**kw):
    c = {"cid": "c0003-1", "cls": "dwell", "cells": frozenset(), "cx": 1.0, "cy": 3.0, "n": 9, "core_days": 2, "streak": 1,
         "minutes": 80.0, "conf": 0.2, "outcome": "failed",
         "gates": {"g1_class": True, "g2_core_days": False, "g3_ld_ghost": True, "g4_covis": True, "g5_stable": False,
                   "g6_move": True, "g7_suppression": True, "conf": False}}
    c.update(kw)
    return c


class ZoneExplainTest(unittest.TestCase):
    def rig(self):
        ze = make()
        resume(ze, 0)
        return ze

    def test_occupied_held_and_cleared(self):
        ze = self.rig()
        self.assertIsNone(ze.explain("z0009"))
        tr = Tr(1, *IN)
        t = run(ze, tr, 10_000, 10, IN)
        ze.on_time(t, 1_767_571_200_000 + t)
        e = ze.explain("z0001")
        self.assertEqual((e["valid"], e["occ"], e["people"], e["lost_s"], e["left_s"]), (True, True, 1, None, None))
        last = t - 100
        ze.on_time(last + 60_000, 1_767_571_200_000 + last + 60_000)
        e = ze.explain("z0001")
        self.assertEqual((e["occ"], e["people"], e["lost_s"], e["left_s"], e["door"]), (True, 0, 60, 240, False))
        ze.on_time(last + 300_001, 1_767_571_200_000 + last + 300_001)
        e = ze.explain("z0001")
        self.assertEqual((e["occ"], e["lost_s"], e["left_s"], e["missed"]), (False, None, None, None))

    def test_a_walk_through_is_remembered_as_too_fast_and_a_glimpse_as_too_brief(self):
        ze = self.rig()
        tr = Tr(1, *IN)
        t = run(ze, tr, 10_000, 8, IN, vx=1.2)
        self.assertIsNone(ze.explain("z0001")["missed"])          # the approach is not over yet
        run(ze, tr, t, 10, FAR, vx=1.2)
        self.assertEqual(ze.explain("z0001")["missed"][1], "fast")
        self.assertFalse(ze.explain("z0001")["occ"])
        tr2 = Tr(2, *IN)
        t = run(ze, tr2, 20_000, 2, IN)                          # two slow detections, then the radar loses the person
        ze.on_time(t + 20_000, 1_767_571_200_000 + t + 20_000)
        self.assertEqual(ze.explain("z0001")["missed"][1], "brief")

    def test_an_enter_is_no_miss_and_a_removed_zone_is_forgotten(self):
        ze = self.rig()
        t = run(ze, Tr(1, *IN), 10_000, 5, IN)
        self.assertIsNone(ze.explain("z0001")["missed"])
        ze2 = self.rig()
        tr = Tr(1, *IN)
        run(ze2, tr, run(ze2, tr, 10_000, 2, IN), 10, FAR)
        self.assertIsNotNone(ze2.explain("z0001")["missed"])
        ze2.sync([], [])
        self.assertEqual(ze2._missed, {})
        self.assertTrue(t)


class ExplainViewTest(unittest.TestCase):
    def test_a_marked_spot(self):
        L, f = setup()
        self.assertEqual(L.explain_view()["zones"], [])
        L.handle(SpotName("Sofa", BASE_MS + 10000))
        f.targets_until(40000, sit_fn(random.Random(3), BED))
        press(L, f)
        f.targets_until(50000, sit_fn(random.Random(4), BED))
        before = json.dumps(L.export_state(), sort_keys=True, default=str)
        v = L.explain_view()
        self.assertEqual(json.dumps(L.export_state(), sort_keys=True, default=str), before)          # read-only
        json.dumps(v)                                                                                 # plain data
        self.assertEqual((v["state"], v["nights"], v["review_nights"], v["min_days"]), ("learning", 0, 7, 4))
        z = v["zones"][0]
        self.assertEqual((z["id"], z["name"], z["src"], z["learned"], z["delay_s"], z["delay_src"]),
                         ("l0001", "Sofa", "mark", None, 300, "default"))
        self.assertTrue(z["state"]["occ"])
        self.assertEqual(len(v["live"]), 1)

    def test_what_a_watched_place_misses(self):
        L = places(1)
        L.ns.candidates = [cand(), cand(cid="c0003-2", cx=-4.0, cy=1.5), cand(cid="c0003-3", cx=5.0, cy=5.0, outcome="suggested")]
        w = L.explain_view()["watched"]
        self.assertEqual([c["id"] for c in w], ["c0003-1"])          # -2 is the open suggestion's place, -3 is a suggestion
        self.assertEqual(w[0]["missing"], [("days", 2, 4), ("nights", 1, 3)])
        g = dict(cand()["gates"], g1_class=False, g2_core_days=True, g5_stable=True, conf=True)
        L.ns.candidates = [cand(n=3, gates=g), cand(cid="c0003-4", cx=-1.0, cy=6.5, gates=g, minutes=12.0)]
        self.assertEqual([c["missing"] for c in L.explain_view()["watched"]], [[("minutes", 12, 20)], [("stays", 3, 6)]])

    def test_a_place_held_back_by_gate_7_names_the_answer_that_holds_it_back(self):
        L = places(1)
        L.p7params = replace(DEFAULT_P7, enabled=True)
        pos = (1.0, 3.0)
        cells = frozenset(L.geom.cells_within(pos[0], pos[1], 0.3))
        g = dict(cand()["gates"], g2_core_days=True, g5_stable=True, conf=True, g7_suppression=False)
        L.ns.candidates = [cand(gates=g, cells=cells)]
        missing = lambda: L.explain_view()["watched"][0]["missing"]
        self.assertEqual(missing(), [])                               # the answer was taken back since the nightly run
        zone = {"zid": "z0009", "ref": None, "cells": cells, "cx": pos[0], "cy": pos[1]}
        movedfrom.add(L, "moved_from", zone)
        self.assertEqual(missing(), [("moved", 4, 6)])                # 6 stays on 4 days, and no word of a rejection
        L.ns.candidates[0]["cls"] = "short"
        self.assertEqual(missing(), [("moved", 1, L.p.short_min_stays)])
        L.ns.candidates[0]["cls"] = "dwell"
        L.zone7.mf[0]["why"] = "retired"
        self.assertEqual(missing(), [("retired", 4, 6)])
        L.p5.masks["s0099-1"] = {"cells": cells, "cx": pos[0], "cy": pos[1]}
        self.assertEqual(missing(), [("rejected", 0, 0), ("retired", 4, 6)])
        movedfrom.clear(L)
        self.assertEqual(missing(), [("rejected", 0, 0)])


if __name__ == "__main__":
    unittest.main()

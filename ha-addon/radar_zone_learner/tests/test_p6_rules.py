"""0.7.3: the rule scenarios of ``replay/p6_rules.py`` (a real learner, a zone, scripted people) and the still-person model.

The scenarios are the automated form of the 0.7.1 field report (a seated person flickers, 'Mark spot here' with nobody present, a pass
at walking speed, the ingest counters after an outage). The numbers asserted here have margins: they must hold on Windows and Linux
(the floats of a simulated person differ in the last bit between platforms; a pinned fixture goes through ``tests/digest_util.py``).
"""
import dataclasses
import random
import unittest

from radar_zone_learner.core.params import DEFAULT_P6
from replay import p6_rules as R
from replay.p6_people import REAL_STILL, StillPerson, StillProfile

from .digest_util import digest

OLD = dataclasses.replace(DEFAULT_P6, leave_k=1, leave_n=1)


def detections(seed, n, profile=REAL_STILL):
    p = StillPerson(random.Random(seed), (1.5, 2.0), 0, n * 100, profile)
    return [p(t * 100) for t in range(n)], p


class StillPersonTest(unittest.TestCase):
    def test_the_documented_default_profile(self):
        self.assertEqual(REAL_STILL, StillProfile())
        self.assertEqual((REAL_STILL.visible_s, REAL_STILL.dropout_s), ((10.0, 20.0), (2.0, 10.0)))
        self.assertEqual((REAL_STILL.jitter_m, REAL_STILL.outlier_p, REAL_STILL.outlier_m, REAL_STILL.detect_p),
                         (0.12, 0.05, (0.6, 1.2), 0.5))

    def test_the_same_rng_gives_the_same_detections_and_a_platform_independent_digest(self):
        a, _ = detections(1, 6000)
        b, _ = detections(1, 6000)
        self.assertEqual(a, b)
        self.assertEqual(digest(a), "b289c589f79966c80c8e58b76074a4855e90a76dee48f8dddec3cd86838c98df")

    def test_dropouts_visible_spells_and_outliers(self):
        dets, p = detections(2, 12000)
        spells = p.log
        self.assertGreater(len(spells), 10)
        starts = [t for t, _ in spells] + [12000 * 100]
        for (t, kind), nxt in zip(spells, starts[1:]):
            lo, hi = REAL_STILL.visible_s if kind == "visible" else REAL_STILL.dropout_s
            if nxt < 12000 * 100:
                self.assertTrue(lo * 1000 - 1 <= nxt - t <= hi * 1000 + 1, (kind, nxt - t))
            if kind == "dropout":
                self.assertEqual([d for i, d in enumerate(dets) if t <= i * 100 < nxt and d], [])
        pts = [d[0] for d in dets if d]
        far = [q for q in pts if ((q[0] - 1.5) ** 2 + (q[1] - 2.0) ** 2) ** 0.5 > 0.55]
        self.assertTrue(0.02 <= len(far) / len(pts) <= 0.09, len(far) / len(pts))          # outliers: 5 % (and the tail of the jitter)
        self.assertTrue(all(((q[0] - 1.5) ** 2 + (q[1] - 2.0) ** 2) ** 0.5 <= 1.25 + 0.7 for q in pts))

    def test_nothing_outside_the_stay(self):
        p = StillPerson(random.Random(1), (0.0, 0.0), 1000, 2000, dataclasses.replace(REAL_STILL, detect_p=1.0))
        self.assertEqual((p(0), p(999), p(2000), p(5000)), ([], [], [], []))
        self.assertEqual(len(p(1000)), 1)


class StillJitterTest(unittest.TestCase):
    def test_the_old_rule_flickers_like_the_field_report(self):
        offs = [R.still_jitter(s, OLD) for s in range(1, 6)]
        self.assertTrue(all(r["leaves_seated"] >= 3 for r in offs), [r["leaves_seated"] for r in offs])
        self.assertTrue(sum(r["transitions_25s"] for r in offs) / 5 >= 2.5)         # the report: 4 transitions in the first 25 s

    def test_the_new_rule_does_not_flicker(self):
        for s in range(1, 9):
            r = R.still_jitter(s)
            self.assertEqual((r["enters_seated"], r["leaves_seated"], r["off_s"]), (1, 0, 0.0), r["events"])
            self.assertEqual(r["leaves_after"], 1, r["events"])
            self.assertIn(r["leave_via"][0], ("edge", "hold_expired"))

    def test_the_offline_rule_replay_equals_the_evaluator_for_the_old_rule(self):
        for s in (1, 2, 3):
            tr = []
            r = R.still_jitter(s, OLD, trace=tr)
            cl = [t for t in R.replay_rule(tr, R.RULES[0]) if t < r["t_sit1_ms"]]
            self.assertEqual(len(cl), r["leaves_seated"])

    def test_the_chosen_rule_has_no_flicker_in_the_offline_table_either(self):
        tr = []
        r = R.still_jitter(4, trace=tr)
        for name in ("3 of 3", "10 of 10"):
            rule = [x for x in R.RULES if x.name == name][0]
            self.assertEqual([t for t in R.replay_rule(tr, rule) if t < r["t_sit1_ms"]], [], name)


class WalkOutTest(unittest.TestCase):
    def test_the_latency_increase_is_about_a_second_for_10_of_10(self):         # 0.7.4 (0.7.3: 3 of 3, at most half a second)
        for v in R.SPEEDS_OUT:
            inc = []
            for s in (1, 2, 3, 4, 5):
                new, old = R.walk_out(s, v), R.walk_out(s, v, p6=OLD)
                self.assertEqual(new["via"], "edge")
                inc.append(new["latency_s"] - old["latency_s"])
                self.assertGreaterEqual(inc[-1], 0.0)                                    # (two frames later, never earlier)
                self.assertLessEqual(inc[-1], 1.5)                                        # (a slow walker's noise can delay one run: 1.3 s seen)
            self.assertLessEqual(sum(inc) / len(inc), R.LATENCY_INCREASE_MAX_S)

    def test_the_old_rule_leaves_with_the_first_detection_outside(self):
        for s in (1, 2, 3):
            self.assertLessEqual(R.walk_out(s, 0.7, p6=OLD)["latency_s"], 0.15)


class WalkPastTest(unittest.TestCase):
    def test_fast_and_side_passes_do_not_turn_the_zone_on(self):
        for s in (1, 2, 3):
            self.assertFalse(R.walk_past(s, 1.2, 0.0)["on"])
            self.assertFalse(R.walk_past(s, 1.0, 0.0)["on"])
            self.assertFalse(R.walk_past(s, 0.8, 0.3)["on"])
            self.assertFalse(R.walk_past(s, 0.8, 0.6)["on"])

    def test_a_pass_at_the_threshold_speed_through_the_zone_turns_it_on(self):
        """Measured (0.7.3): at 0.8 m/s the filtered speed is about at the 0.8 m/s limit, so enough detections count (field defect Z7)."""
        self.assertGreaterEqual(sum(R.walk_past(s, 0.8, 0.0)["on"] for s in range(1, 6)), 3)


class MarkNobodyTest(unittest.TestCase):
    def test_a_person_who_walked_out_leaves_no_stay_to_mark(self):
        for after in (30, 65, 90):
            r = R.mark_person(1, after, None)
            self.assertEqual((r["ok"], r["reason"]), (False, "no_stay"))

    def test_a_lost_still_person_is_marked_inside_the_grace_and_not_after_it(self):
        self.assertTrue(R.mark_person(1, 30, None, vanish=True)["ok"])
        for after in (65, 90):
            for prof in (None, REAL_STILL):
                r = R.mark_person(1, after, prof, vanish=True)
                self.assertEqual((r["ok"], r["reason"]), (False, "no_stay"))

    def test_a_static_ghost_alive_for_20_seconds_is_accepted(self):
        """Measured (0.7.3, rule unchanged): the acceptance does not separate a ghost from a person by its jitter."""
        for g in (30, 60):
            self.assertTrue(R.mark_ghost(1, g, 40)["ok"])
        self.assertTrue(R.mark_ghost(1, 120, 40, jitter_m=0.12)["ok"])


class OutageTest(unittest.TestCase):
    def test_the_counters_rise_by_the_real_gap_only(self):
        row = R.check_outage()
        self.assertEqual(row["status"], "PASS", row["counters"])
        c = row["counters"]
        self.assertEqual((c["idle_10min"]["frames_lost"], c["idle_10min"]["seq_gaps"], c["idle_10min"]["batches"]), (0, 0, 120))
        self.assertEqual((c["dropped_3_batches"]["frames_lost"], c["dropped_3_batches"]["seq_gaps"]), (15, 1))
        self.assertEqual(c["reboot_after_6s"]["foreign_boot"], 2)         # the first two batches of the new boot are held back
        self.assertEqual((c["reboot_after_20s"]["boots"], c["reboot_after_20s"]["foreign_boot"]), (1, 0))


class CliTest(unittest.TestCase):
    def test_the_gates_pass_with_three_seeds(self):
        for name in ("still_jitter", "walk_out", "outage"):
            row = R.SCENARIOS[name](3)
            self.assertEqual(row["status"], "PASS", row)
        self.assertTrue(R.render([R.check_walk_out(1)]))


if __name__ == "__main__":
    unittest.main()

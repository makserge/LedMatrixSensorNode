"""0.7.3: the everyday quality counters (``core/quality.py``): the per-day, per-zone counts that replace hand tests of the radar, their
state (``zone7.qt`` / ``zone7.qy``), the status attributes, the pooled counts in the nightly line and the privacy scan."""
import copy
import json
import unittest

from radar_zone_learner.core import tuningagg as T
from radar_zone_learner.core.learner import Learner
from radar_zone_learner.core.p7state import Q_KEYS, Zone7, parse_q
from radar_zone_learner.core.params import DEFAULT_P5, DEFAULT_P6, DEFAULT_P7, DEFAULT_PARAMS
from radar_zone_learner.core.quality import ATTR_ZONES_MAX, FLIP_MS, SHORT_S, Quality
from radar_zone_learner.core.types import FixedOffsetTime, ZoneEvent

from .p7_harness import D0, day_ms, make, p7on, set_run
from .test_tuningagg import busy_learner
from .test_zoneeval import IN, Tr, make as make_eval, resume, run


def ev(kind, via="", t=0, dwell=0, zid="z0001", track=1):
    return ZoneEvent(zid, kind, via, t, track, dwell, "")


def fresh():
    z7 = Zone7()
    return z7, Quality(z7)


def row(z7, zid="z0001", snap="qt"):
    return getattr(z7, snap)["z"][zid]


class CounterTest(unittest.TestCase):
    def test_a_period_of_8_seconds_is_short_and_one_of_10_is_not(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 1000, 8)], [], D0)
        q.feed([ev("leave", "edge", 2000, 9)], [], D0)
        q.feed([ev("leave", "edge", 3000, 10)], [], D0)
        q.feed([ev("leave", "hold_expired", 4000, 600)], [], D0)
        r = row(z7)
        self.assertEqual((r["periods"], r["short_periods"], r["occ_s"]), (4, 2, 8 + 9 + 10 + 600))
        self.assertEqual(SHORT_S, 10)

    def test_a_flip_is_an_on_within_30_seconds_of_an_off(self):
        z7, q = fresh()
        q.feed([ev("enter", "", 0), ev("leave", "edge", 5000, 5)], [], D0)
        q.feed([ev("enter", "", 5000 + FLIP_MS)], [], D0)                  # exactly 30 s later: a flip
        self.assertEqual((row(z7)["enters"], row(z7)["flips"]), (2, 1))
        q.feed([ev("leave", "edge", 100_000, 60), ev("enter", "", 100_000 + FLIP_MS + 1)], [], D0)
        self.assertEqual((row(z7)["enters"], row(z7)["flips"]), (3, 1))     # 30.001 s later: not a flip
        q.feed([ev("enter", "", 200_000)], [], D0)                         # an enter without an earlier off of its own
        self.assertEqual(row(z7)["flips"], 1)

    def test_a_flip_is_counted_per_zone_and_once(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 1000, 3, zid="z0001"), ev("enter", "", 2000, zid="z0002"),
                ev("enter", "", 3000, zid="z0001"), ev("enter", "", 4000, zid="z0001")], [], D0)
        self.assertEqual(row(z7, "z0001")["flips"], 1)
        self.assertEqual(row(z7, "z0002")["flips"], 0)

    def test_a_clock_that_went_back_is_never_a_flip(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 900_000, 3), ev("enter", "", 1000)], [], D0)     # the device rebooted: its clock restarted
        self.assertEqual(row(z7)["flips"], 0)

    def test_the_four_ways_to_leave_are_told_apart(self):
        z7, q = fresh()
        for via in ("edge", "edge", "hold_expired", "door_death", "early", "unknown"):
            q.feed([ev("leave", via, 1, 50)], [], D0)
        r = row(z7)
        self.assertEqual((r["edge_leaves"], r["hold_leaves"], r["door_leaves"], r["early_leaves"]), (2, 1, 1, 1))
        self.assertEqual(r["periods"], 6)                                  # an unknown way still ends a period

    def test_gaps_and_the_longest_gap_that_ended_with_a_return(self):
        z7, q = fresh()
        q.feed([], [("gap", "z0001", 0.0), ("gap", "z0001", 0.0), ("gap_end", "z0001", 12.4), ("gap_end", "z0001", 5.0)], D0)
        self.assertEqual((row(z7)["gaps"], row(z7)["gap_max_s"]), (2, 12))

    def test_every_counter_is_present_and_an_int(self):
        z7, q = fresh()
        q.feed([ev("enter")], [], D0)
        self.assertEqual(tuple(row(z7)), Q_KEYS)
        self.assertTrue(all(type(v) is int for v in row(z7).values()))


class DayTest(unittest.TestCase):
    def test_the_day_is_frozen_when_the_local_date_changes(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 1, 20)], [], D0)
        q.feed([ev("enter")], [], D0 + 1)                                  # the first step of the next local day
        self.assertEqual(z7.qy["d"], D0)
        self.assertEqual(z7.qy["z"]["z0001"]["periods"], 1)
        self.assertEqual(z7.qt["d"], D0 + 1)
        self.assertEqual(row(z7)["periods"], 0)                            # today starts at zero
        self.assertEqual(z7.qy["z"]["z0001"]["enters"], 0)                 # and yesterday is not touched by today

    def test_a_day_without_a_counted_event_stores_nothing(self):
        z7, q = fresh()
        q.roll(D0)
        q.feed([], [], D0 + 1)
        self.assertTrue(z7.is_default())

    def test_a_day_that_was_not_the_day_before_is_dropped(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 1, 20)], [], D0)
        q.roll(D0 + 3)                                                     # the app was not running on the days between
        self.assertIsNone(z7.qy)
        self.assertIsNone(z7.qt)

    def test_yesterday_is_dropped_once_it_is_older_than_that(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 1, 20)], [], D0)
        q.roll(D0 + 1)
        self.assertEqual(z7.qy["d"], D0)
        q.roll(D0 + 2)
        self.assertIsNone(z7.qy)

    def test_a_clock_that_went_back_freezes_nothing(self):
        z7, q = fresh()
        q.feed([ev("enter")], [], D0 + 5)
        q.roll(D0 + 4)
        self.assertEqual(z7.qt["d"], D0 + 5)
        self.assertIsNone(z7.qy)

    def test_the_learner_freezes_at_local_midnight_and_the_attributes_follow(self):
        L = make()
        L.quality.feed([ev("leave", "hold_expired", 1, 30), ev("leave", "edge", 2, 4)], [], D0)
        L.tick(day_ms(0, 23 * 60 + 59))
        a = L._attributes()
        self.assertEqual(a["zone_quality_today"]["date"], "2026-01-05")
        self.assertEqual(a["zone_quality_today"]["zones"]["z0001"]["periods"], 2)
        self.assertEqual(a["zone_quality_yesterday"], {"date": "2026-01-04", "zones": {}})
        L.tick(day_ms(1, 0))                                               # local midnight
        a = L._attributes()
        self.assertEqual(a["zone_quality_yesterday"]["date"], "2026-01-05")
        z = a["zone_quality_yesterday"]["zones"]["z0001"]
        self.assertEqual((z["periods"], z["short_periods"], z["hold_leaves"], z["edge_leaves"], z["occ_s"]), (2, 1, 1, 1, 34))
        self.assertEqual(a["zone_quality_today"], {"date": "2026-01-06", "zones": {}})

    def test_the_local_date_not_the_utc_date_decides(self):
        L = Learner(DEFAULT_PARAMS, FixedOffsetTime(2 * 3600), None, DEFAULT_P5, DEFAULT_P6, p7on())
        from radar_zone_learner.core.types import NodeStatus
        L.handle(NodeStatus(True, day_ms(0, 22 * 60)))                     # 22:00 UTC = 00:00 local of the next day
        L.quality.feed([ev("enter")], [], L.tm.local(L.now).date_ord)
        L.tick(day_ms(0, 22 * 60 + 5))
        self.assertEqual(L._attributes()["zone_quality_today"]["date"], "2026-01-06")

    def test_not_tracked_without_p7(self):
        L = make(p7params=DEFAULT_P7)                                      # the default has P7 off
        self.assertFalse(L.p7on)
        L._zone_outputs([])
        self.assertTrue(L.zone7.is_default())
        self.assertNotIn("zone_quality_today", L._attributes())


class StateTest(unittest.TestCase):
    def filled(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 1, 20), ev("enter")], [("gap", "z0001", 0.0), ("gap_end", "z0001", 7.0)], D0)
        q.feed([ev("enter", zid="z0002")], [], D0 + 1)
        return z7

    def test_both_snapshots_survive_the_export_and_the_load(self):
        z7 = self.filled()
        d = json.loads(json.dumps(z7.export()))
        z2 = Zone7()
        z2.load(d, 2800)
        self.assertEqual((z2.qt, z2.qy), (z7.qt, z7.qy))
        self.assertEqual(z2.reset_count, 0)
        self.assertEqual(z2.export(), z7.export())

    def test_an_old_state_without_the_keys_loads_clean(self):
        z7 = self.filled()
        d = z7.export()
        d.pop("qt")
        d.pop("qy")
        z2 = Zone7()
        z2.load(d, 2800)
        self.assertEqual((z2.qt, z2.qy, z2.reset_count), (None, None, 0))
        z3 = Zone7()
        z3.load({"v": 1, "z": {}, "mf": [], "rm": {}, "snz": {}, "ac": {}}, 2800)
        self.assertEqual((z3.qt, z3.qy, z3.reset_count), (None, None, 0))

    def test_a_damaged_snapshot_is_dropped_alone_and_zone7_is_not_reset(self):
        z7 = self.filled()
        for bad in ({"d": "x", "z": {}}, {"d": 5}, [], "no", {"d": D0, "z": {"bad id": {}}},
                    {"d": D0, "z": {"z0001": {"periods": -1}}}, {"d": D0, "z": {"z0001": {"periods": True}}},
                    {"d": D0, "z": {"z0001": {"periods": 10 ** 12}}}, {"d": D0, "z": {"z0001": 7}}):
            d = z7.export()
            d["qy"] = bad
            z2 = Zone7()
            z2.load(d, 2800)
            self.assertIsNone(z2.qy, bad)
            self.assertEqual(z2.qt, z7.qt)
            self.assertEqual(z2.reset_count, 0, bad)

    def test_unknown_counters_of_a_newer_writer_are_ignored_and_missing_ones_are_zero(self):
        snap = parse_q({"d": D0, "z": {"z0001": {"periods": 3, "future_counter": 9}}})
        self.assertEqual(snap["z"]["z0001"]["periods"], 3)
        self.assertEqual(snap["z"]["z0001"]["flips"], 0)
        self.assertNotIn("future_counter", snap["z"]["z0001"])

    def test_the_learner_keeps_the_snapshots_over_a_restart(self):
        L = make()
        L.quality.feed([ev("leave", "edge", 1, 20)], [], D0)
        L.tick(day_ms(1, 5))
        L.quality.feed([ev("enter")], [], D0 + 1)
        state = json.loads(json.dumps(L.export_state()))
        L2 = Learner(DEFAULT_PARAMS, FixedOffsetTime(0), state, DEFAULT_P5, DEFAULT_P6, p7on())
        self.assertEqual((L2.zone7.qt, L2.zone7.qy), (L.zone7.qt, L.zone7.qy))
        self.assertEqual(L2.zone7.qy["z"]["z0001"]["periods"], 1)

    def test_a_learner_that_never_counted_exports_no_quality_key(self):
        L = make()
        L.tick(day_ms(1, 5))
        z = L.export_state().get("p5", {}).get("zone7", {})
        self.assertNotIn("qt", z)
        self.assertNotIn("qy", z)

    def test_the_number_of_zones_in_a_snapshot_is_bounded(self):
        z7, q = fresh()
        q.feed([ev("enter", zid="z%04d" % i) for i in range(1, 200)], [], D0)
        self.assertEqual(len(z7.qt["z"]), 64)


class AttributeTest(unittest.TestCase):
    def test_at_most_20_zones_the_busiest_first_and_empty_zones_left_out(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 1, 20, zid="z%04d" % i) for i in range(1, 31)], [], D0)
        q.feed([ev("leave", "edge", 1, 20, zid="z0030")], [], D0)
        q.feed([ev("enter", zid="z0099")], [], D0)
        z7.qt["z"]["z0098"] = {k: 0 for k in Q_KEYS}
        a = Quality.attr(z7.qt)
        self.assertEqual(len(a["zones"]), ATTR_ZONES_MAX)
        self.assertIn("z0030", a["zones"])                                # two periods: first
        self.assertNotIn("z0098", a["zones"])
        self.assertEqual(a["date"], "2026-01-05")
        self.assertLess(len(json.dumps(a, separators=(",", ":"))), 4500)

    def test_the_attribute_is_json_with_the_named_counters(self):
        z7, q = fresh()
        q.feed([ev("enter"), ev("leave", "edge", 1, 4)], [], D0)
        z = json.loads(json.dumps(Quality.attr(z7.qt)))["zones"]["z0001"]
        self.assertEqual(set(z), set(Q_KEYS))

    def test_pooled_sums_over_zones_and_takes_the_longest_gap(self):
        z7, q = fresh()
        q.feed([ev("leave", "edge", 1, 4, zid="z0001"), ev("leave", "hold_expired", 1, 40, zid="z0002")],
               [("gap_end", "z0001", 9.0), ("gap_end", "z0002", 30.0)], D0)
        p = Quality.pooled(z7.qt)
        self.assertEqual((p["periods"], p["short_periods"], p["occ_s"], p["gap_max_s"]), (2, 1, 44, 30))
        self.assertEqual(tuple(p), Q_KEYS)


class EvaluatorNotesTest(unittest.TestCase):
    """The evaluator's passive notes (a member vanished, a vanished member came back) and that they change nothing."""

    def occupied(self):
        ze = make_eval("short_task")                                       # delay 60 s
        resume(ze, 0)
        tr = Tr(1, *IN)
        t = run(ze, tr, 10_000, 5, IN)
        ze.drain()
        ze.drain_notes()
        return ze, t - 100

    def test_a_vanish_and_a_return_are_noted_with_the_seconds_between(self):
        ze, last = self.occupied()
        ze.on_time(last + 2_500, 0)
        self.assertEqual(ze.drain_notes(), [("gap", "z0001", 0.0)])
        run(ze, Tr(2, *IN), last + 20_100, 3, IN)
        notes = ze.drain_notes()
        self.assertEqual([(n[0], n[1]) for n in notes], [("gap_end", "z0001")])
        self.assertAlmostEqual(notes[0][2], 20.3, places=1)
        self.assertEqual(ze.drain_notes(), [])

    def test_a_vanish_that_ends_in_a_leave_is_a_gap_without_an_end(self):
        ze, last = self.occupied()
        ze.on_time(last + 2_500, 0)
        ze.on_time(last + 61_000, 0)
        self.assertEqual([e.via for e in ze.drain()], ["hold_expired"])
        self.assertEqual([n[0] for n in ze.drain_notes()], ["gap"])

    def test_the_notes_are_bounded_when_nobody_drains_them(self):
        ze, last = self.occupied()
        for _ in range(2000):
            ze._note("gap", "z0001", 0.0)
        self.assertEqual(len(ze.drain_notes()), 500)

    def test_the_learner_counts_the_evaluators_events_and_notes(self):
        L = make()
        ze = L.zone_eval
        ze._events.append(ev("leave", "hold_expired", 5, 7))
        ze._note("gap", "z0001", 0.0)
        L.tick(day_ms(0, 5))
        r = L.zone7.qt["z"]["z0001"]
        self.assertEqual((r["periods"], r["short_periods"], r["hold_leaves"], r["gaps"]), (1, 1, 1, 1))


class TuningLineTest(unittest.TestCase):
    def learner(self, with_q=True):
        L = busy_learner()
        set_run(L, 32)
        if with_q:
            L.zone7.qy = {"d": D0 + 31, "z": {"z0001": dict(zip(Q_KEYS, (9, 3, 1, 5, 2, 1, 0, 4, 31, 3600, 10))),
                                              "z0002": dict(zip(Q_KEYS, (2, 0, 0, 1, 1, 0, 0, 1, 80, 100, 2)))}}
        else:
            L.zone7.qy = None
        return L

    def test_the_nightly_line_carries_yesterdays_counters_pooled_over_zones(self):
        L = self.learner()
        d = json.loads(T.nightly(L, 32).text)
        self.assertEqual(d["q"], dict(zip(Q_KEYS, (11, 3, 1, 6, 3, 1, 0, 5, 80, 3700, 12))))
        self.assertEqual(d["v"], 1)

    def test_no_q_when_no_zone_had_anything_to_count(self):
        d = json.loads(T.nightly(self.learner(False), 32).text)
        self.assertNotIn("q", d)
        L = self.learner(False)
        L.zone7.qy = {"d": D0 + 31, "z": {"z0001": {k: 0 for k in Q_KEYS}}}
        self.assertNotIn("q", json.loads(T.nightly(L, 32).text))

    def test_a_snapshot_of_another_day_is_not_used(self):
        L = self.learner()
        L.zone7.qy["d"] = D0 + 20
        self.assertNotIn("q", json.loads(T.nightly(L, 32).text))

    def test_the_line_stays_under_its_size_cap(self):
        text = T.nightly(self.learner(), 32).text
        self.assertLessEqual(len(text.encode()), 2048)
        self.assertEqual(T.scan(text), [])

    def test_the_pooled_record_sums_q_and_takes_the_longest_gap_over_nights(self):
        a = json.loads(T.nightly(self.learner(), 32).text)
        b = copy.deepcopy(a)
        b["q"]["gap_max_s"] = 200
        b["q"]["periods"] = 1
        p = T.pool([a, b])
        self.assertEqual(p["sum"]["q"]["periods"], 12)
        self.assertEqual(p["sum"]["q"]["gap_max_s"], 200)
        self.assertEqual(p["sum"]["q"]["occ_s"], 7400)
        self.assertEqual(T.scan(p), [])
        self.assertEqual(T.pool([b])["sum"]["q"], b["q"])
        self.assertEqual(T.pool([{"v": 1, "sn": 1}, a])["sum"]["q"], a["q"])         # a night before the counters existed

    def test_the_privacy_scan_of_the_line_and_the_pooled_record(self):
        """The P7-9 privacy test pattern for ``q``: counts only, no id, no name, no date, no position."""
        L = self.learner()
        d = json.loads(T.nightly(L, 32).text)
        pooled = T.pool([d, d])
        for obj in (d, pooled):
            text = json.dumps(obj)
            self.assertNotIn("z0001", text)
            self.assertNotIn("z0002", text)
            self.assertNotIn("2026", text)
            self.assertEqual(T.scan(obj), [])
        self.assertEqual(set(d["q"]), set(Q_KEYS))
        self.assertTrue(all(type(v) is int for v in d["q"].values()))
        self.assertEqual(set(pooled["sum"]["q"]), set(Q_KEYS))

    def test_the_scan_finds_an_id_a_date_a_name_or_a_nested_key_inside_q(self):
        d = json.loads(T.nightly(self.learner(), 32).text)
        for mutate in (lambda q: q.update({"z0001": 1}), lambda q: q.pop("flips"), lambda q: q.update({"date": 1}),
                       lambda q: q.update({"periods": "2026-01-05"}), lambda q: q.update({"periods": [1, 2]}),
                       lambda q: q.update({"periods": {"z0001": 1}}), lambda q: q.update({"name": 1}),
                       lambda q: q.update({"x": 1})):
            bad = copy.deepcopy(d)
            mutate(bad["q"])
            self.assertTrue(T.scan(bad), bad["q"])
            pooled = T.pool([d])
            mutate(pooled["sum"]["q"])
            self.assertTrue(T.scan(pooled), pooled["sum"]["q"])

    def test_the_scan_finds_a_position_pair_hidden_in_q(self):
        d = json.loads(T.nightly(self.learner(), 32).text)
        d["q"]["occ_s"] = [120, 340]
        self.assertTrue(T.scan(d, {(120, 340)}))
        self.assertTrue(T.scan(d))

    def test_every_whitelisted_q_path_passes_the_forbidden_key_test(self):
        for path in T.whitelist():
            if path.startswith("q."):
                self.assertFalse(T._FORBIDDEN_KEY.search(path.split(".", 1)[1]), path)


if __name__ == "__main__":
    unittest.main()

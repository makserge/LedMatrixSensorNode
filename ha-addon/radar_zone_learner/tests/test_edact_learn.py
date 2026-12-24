"""Map editor, part B: what adjusts itself (``core/maplearn.py``), with made-up absences and tracks."""
import copy
import json
import random
import unittest
from pathlib import Path

from radar_zone_learner.core import maplearn
from radar_zone_learner.core.maplearn import MapLearning
from radar_zone_learner.core.maptypes import HiddenSpell, MapZoneEvent, TrackSummary
from radar_zone_learner.core.types import FixedOffsetTime
from tests import editor_fixtures as F
from tests._tmp import tmpdir

DAY = 86_400_000


class Rig(unittest.TestCase):
    def setUp(self):
        self.stored = None
        self.saves = 0
        self.now = F.T0 + 12 * 3_600_000
        self.doc = F.example_map()
        self.typed(180)
        self.boot()

    def typed(self, secs, mode="auto"):
        self.doc = copy.deepcopy(self.doc)
        self.doc["zones"][0]["leave"].update(after_s=secs, after_mode=mode)

    def save(self, data):
        self.saves += 1
        self.stored = json.loads(json.dumps(data, allow_nan=False))

    def boot(self):
        self.learn = MapLearning(FixedOffsetTime(0), lambda: self.stored, self.save)
        self.learn.set_map(self.doc, self.now)

    def delay(self):
        return self.learn.overrides().delays.get("m0001")

    def absence(self, secs, hold=False):
        """Everybody leaves and somebody is back after ``secs``; ``hold``: vanished inside, the delay was waited in the hold."""
        d = self.delay() or self.doc["zones"][0]["leave"]["after_s"]
        at = self.now + (d * 1000 if hold else 0)
        self.learn.on_events([MapZoneEvent("m0001", "leave", at, at if hold else at + d * 1000)], at)
        self.now += int(secs * 1000)
        self.learn.on_events([MapZoneEvent("m0001", "enter", self.now, self.now, 1)], self.now)

    def spell(self, secs):
        self.learn.on_spells([HiddenSpell("m0001", "s1", secs, self.now)])


class DelayTest(Rig):
    def test_raised_after_three_returns_between_one_and_two_delays(self):
        v = self.learn.overrides().version
        for secs in (3600, 200, 100, 7200, 240):
            self.absence(secs)
        self.assertIsNone(self.delay())
        self.absence(210)
        self.assertEqual(self.delay(), 270)
        self.assertGreater(self.learn.overrides().version, v)
        (a,) = self.learn.adjustments()
        self.assertEqual((a.text, a.zone, a.can_undo), ("Sofa: leave delay 3 min to 4 min 30 s", "m0001", True))
        self.assertIn("In 3 of the last 6 longer absences", a.why)

    def test_a_hold_that_is_over_is_counted_from_the_last_sighting(self):
        for _ in range(3):
            self.absence(300, hold=True)
        self.assertEqual(self.delay(), 330)

    def test_long_absences_and_short_losses_do_not_raise(self):
        for _ in range(20):
            self.absence(1000)
            self.spell(170)
            self.spell(400)                       # longer than the delay, but another sensor held the zone: no "left" event
        self.assertIsNone(self.delay())

    def test_many_short_losses_do_not_hide_the_returns(self):
        for _ in range(3):
            for _ in range(20):
                self.spell(20)
            self.absence(250)
        self.assertEqual(self.delay(), 285)

    def test_lowered_after_forty_absences_and_never_below_what_was_typed(self):
        for _ in range(3):
            self.absence(250)
        up = self.delay()
        self.assertGreater(up, 180)
        for _ in range(39):
            self.absence(4000)
        self.assertEqual(self.delay(), up)
        self.absence(4000)
        self.assertTrue(180 <= self.delay() < up)
        for _ in range(400):
            self.absence(4000)
        self.assertIn(self.delay(), (None, 180))

    def test_somebody_who_sits_still_keeps_the_light(self):
        """The radar loses him for 10 to 40 s again and again, and now and then for longer, but never for the time that was typed."""
        r = random.Random(1)
        for _ in range(1500):
            self.spell(r.uniform(105, 140) if r.random() < 0.03 else r.uniform(10, 40))
        self.assertIsNone(self.delay())

    def test_raised_again_after_it_was_lowered_it_stays(self):
        for _ in range(3):
            self.absence(250)
        for _ in range(40):
            self.absence(4000)
        for _ in range(3):
            self.absence(250)
        up, n = self.delay(), len(self.learn.adjustments())
        self.assertGreater(up, 180)
        for _ in range(400):
            self.absence(4000)
        self.assertEqual((self.delay(), len(self.learn.adjustments())), (up, n))

    def test_not_lowered_when_the_shorter_delay_would_miss_returns(self):
        for k in range(100):
            self.spell(160) if k % 20 == 0 else self.absence(4000)
        self.assertIsNone(self.delay())

    def test_never_above_three_times_and_no_swinging(self):
        for k in range(300):
            self.absence((self.delay() or 180) * 1.5)
        self.assertEqual(self.delay(), 540)
        self.typed(400)
        self.learn.set_map(self.doc, self.now)
        for k in range(300):
            self.absence((self.delay() or 400) * 1.5)
        self.assertEqual(self.delay(), 900)

    def test_the_owners_number_wins(self):
        for _ in range(3):
            self.absence(250)
        self.assertIsNotNone(self.delay())
        self.learn.set_map(copy.deepcopy(self.doc), self.now)
        self.assertIsNotNone(self.delay())                                      # a save that changes something else
        self.typed(200)
        self.learn.set_map(self.doc, self.now)
        self.assertIsNone(self.delay())
        self.assertFalse(self.learn.adjustments()[0].can_undo)
        self.typed(200, "fixed")
        self.learn.set_map(self.doc, self.now)
        for _ in range(60):
            self.absence(300)
        self.assertIsNone(self.delay())

    def test_undo_and_never_again(self):
        for _ in range(3):
            self.absence(250)
        first = self.learn.adjustments()[0].id
        for _ in range(3):
            self.absence(self.delay() * 1.5)
        self.assertEqual(len(self.learn.adjustments()), 2)
        self.assertTrue(self.learn.undo(first, self.now))
        self.assertIsNone(self.delay())
        self.assertEqual([a.undone for a in self.learn.adjustments()], [True, True])
        self.assertFalse(self.learn.undo(first, self.now))
        self.assertFalse(self.learn.undo("d-none", self.now))
        self.learn.tick(self.now)
        self.boot()
        for _ in range(30):
            self.absence(250)
        self.assertIsNone(self.delay())


class IgnoreTest(Rig):
    def still(self, x=0.4, y=5.6, minutes=50, source="s1", **kw):
        kw = {"walked_in": False, "walked_out": False, "span_m": 0.2, **kw}
        self.learn.on_tracks([TrackSummary(source, 1, self.now - minutes * 60_000, self.now, x, y, **kw)])

    def nights(self, n=1):
        for _ in range(n):
            self.now += DAY
            self.learn.tick(self.now)

    def ghost(self, days=3, **kw):
        self.learn.tick(self.now)
        for _ in range(days):
            self.still(**kw)
            self.nights()

    def areas(self, source="s1"):
        return self.learn.overrides().ignore.get(source, ())

    def test_a_still_spot_is_ignored_after_two_hours_on_three_days(self):
        self.ghost(2, minutes=300)
        self.assertEqual(self.areas(), ())
        self.ghost(1, x=0.5)
        (a,) = self.areas()
        self.assertAlmostEqual(a.x_m, 0.41, places=2)
        self.assertEqual((a.r_m, self.areas("s2")), (0.4, ()))
        adj = self.learn.adjustments()[0]
        self.assertEqual((adj.id, adj.source), (a.id, "s1"))
        self.assertIn("on 3 days", adj.why)

    def test_too_little(self):
        self.ghost(5, minutes=20)
        self.ghost(3, span_m=0.9, x=2.0)
        self.ghost(3, source="s9")
        self.assertEqual(self.learn.overrides().ignore, {})

    def test_a_person_who_walked_in_once_or_leaves_at_last(self):
        for kw in ({"walked_in": True}, {"walked_out": True}):
            self.setUp()
            self.still(minutes=5, **kw)                                          # e.g. somebody who goes to bed; lost and found again after it
            self.ghost(5)
            self.assertEqual(self.areas(), ())

    def test_the_end_of_a_walk_can_be_a_span_away_unless_another_sensor_saw_nobody(self):
        walk = {"walked_in": True, "minutes": 1, "span_m": 1.4, "x": 0.4, "y": 3.8}
        self.still(**walk)
        self.ghost(4)
        self.assertEqual(self.areas(), ())
        self.setUp()
        self.still(**walk)
        self.ghost(4, unseen_by_other_s=2900)
        self.assertEqual(len(self.areas()), 1)
        self.assertIn("Another sensor saw nobody", self.learn.adjustments()[0].why)

    def test_undone_is_never_proposed_there_again(self):
        self.ghost(3)
        self.assertTrue(self.learn.undo(self.areas()[0].id, self.now))
        self.learn.tick(self.now)
        self.boot()
        self.assertEqual(self.areas(), ())
        self.ghost(10)
        self.assertEqual(self.areas(), ())
        self.ghost(3, x=3.0)
        self.assertEqual(len(self.areas()), 1)

    def test_a_moved_sensor_starts_again(self):
        self.ghost(3)
        self.learn.on_source_moved("s1", self.now)
        self.assertEqual(self.areas(), ())
        self.assertFalse(self.learn.adjustments()[0].can_undo)
        self.ghost(3)
        self.assertEqual(len(self.areas()), 1)

    def test_evidence_grows_old(self):
        self.ghost(2, minutes=300)
        self.nights(20)
        self.ghost(2, minutes=300)
        self.assertEqual(self.areas(), ())


class StoreTest(Rig):
    def test_it_goes_on_after_a_restart(self):
        for _ in range(3):
            self.absence(250)
        self.learn.tick(self.now)
        d, v = self.delay(), self.learn.overrides().version
        self.boot()
        self.assertEqual((self.delay(), self.learn.overrides().version, len(self.learn.adjustments())), (d, v, 1))

    def test_how_often_it_is_written(self):
        self.learn.tick(self.now)
        n = self.saves
        for _ in range(100):
            self.now += 1000
            self.absence(20)
            self.learn.tick(self.now)
        self.assertLessEqual(self.saves - n, 5)

    def test_a_broken_file_and_a_full_disk(self):
        good = copy.deepcopy(self.stored)
        for bad in ({}, {"schema": 2}, {"schema": 1, "version": 1, "seq": 0, "night": None, "zones": {"m0001": {}}, "sources": {}, "adjustments": []},
                    {"schema": 1, "version": 1, "seq": 0, "night": None, "zones": {}, "sources": {"s1": {"areas": [{"id": 1, "x": "a", "y": 1}],
                     "spots": [], "walks": [], "never": []}}, "adjustments": []}):
            self.stored = bad
            with self.assertLogs("radar_zone_learner.maplearn"):
                self.boot()
            self.assertEqual(self.learn.overrides().ignore, {})
        self.stored = good

        def full(data):
            raise OSError(28, "full")
        self.learn._save = full
        with self.assertLogs("radar_zone_learner.maplearn"):
            self.learn.tick(self.now)

    def test_reset_and_deleted_things(self):
        for _ in range(3):
            self.absence(250)
        v = self.learn.overrides().version
        self.learn.reset()
        self.assertGreater(self.learn.overrides().version, v)
        self.assertEqual((self.delay(), self.learn.adjustments()), (None, ()))
        for _ in range(3):
            self.absence(250)
        self.learn.set_map(None, self.now)
        self.assertEqual((self.delay(), self.learn.adjustments()), (None, ()))

    def test_without_a_map_nothing_is_written(self):
        learn = MapLearning(FixedOffsetTime(0), lambda: None, self.save)
        n = self.saves
        learn.set_map(None, self.now)
        learn.reset()
        for _ in range(3):
            self.now += DAY
            learn.tick(self.now)
        self.assertEqual(self.saves, n)

    def test_the_map_file_and_the_document_stay_as_they_are(self):
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "map.json"
        path.write_text(json.dumps(self.doc))
        before, doc = path.read_bytes(), copy.deepcopy(self.doc)
        self.learn = MapLearning(FixedOffsetTime(0), lambda: None, lambda d: (Path(tmp.name) / "learn.json").write_text(json.dumps(d)))
        self.learn.set_map(self.doc, self.now)
        for _ in range(50):
            self.absence(250)
            self.learn.tick(self.now)
        self.assertTrue(self.learn.adjustments())
        self.assertEqual((path.read_bytes(), self.doc), (before, doc))
        self.assertEqual(sorted(p.name for p in Path(tmp.name).iterdir()), ["learn.json", "map.json"])
        source = Path(maplearn.__file__).read_text(encoding="utf-8")
        for word in ("open(", "pathlib", "import os", "atomic_write"):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()

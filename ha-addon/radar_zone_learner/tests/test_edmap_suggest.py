"""Suggested zones: what is a place, what is not, what is said about it; the way from a simulated radar to the answer over the API. Made-up data."""
import base64
import json
import math
import random
import unittest
from unittest import mock

from radar_zone_learner.core import mapgeom, poseest, suggest
from radar_zone_learner.core.maptypes import IgnoreArea, Overrides
from radar_zone_learner.core.params import DEFAULT_PARAMS
from radar_zone_learner.core.source_ld2454 import RadarUnit, Tap
from radar_zone_learner.core.suggest import Evidence
from radar_zone_learner.core.types import FixedOffsetTime
from tests import editor_fixtures as F
from tests.test_edmap_flat import FlatRig, walk

TM = FixedOffsetTime(0)
DAY0 = 20_000                                        # days since 1970
POSE = {"x_cm": 400, "y_cm": 0, "heading_deg": 180, "mirror": False}      # looks down; map x = 400 + 100 x, y = 100 y
SIZE = (1000, 800)


def at(day, hour, minute=0):
    return (DAY0 + day) * 86400 + hour * 3600 + minute * 60


def ordinal(day):
    return TM.local(at(day, 12) * 1000).date_ord


def visits(x, y, days, hour=19, n=4, secs=300, seed=1, spread=0.1):
    """``n`` stays a day around one spot, ten minutes apart."""
    r = random.Random(seed)
    return [(at(d, hour, 10 * k), secs, x + r.gauss(0, spread), y + r.gauss(0, spread)) for d in days for k in range(n)]


def ghosts(stays, why="ld_off"):
    return [(*s, why) for s in stays]


def floor_of(rooms):
    bits = bytearray(1000)
    for k in range(8000):
        x, y = k % 100 * 10 + 5, k // 100 * 10 + 5
        if any(a <= x < c and b <= y < d for a, b, c, d in rooms):
            bits[k >> 3] |= 1 << (k & 7)
    return mapgeom.Floor({"cell_cm": 10, "w": 100, "h": 80, "bits_b64": base64.b64encode(bytes(bits)).decode()})


def run(stays, gh=(), *, days=range(7), pose=POSE, key="own", floor=None, rooms=(), no=(), ignore=(), more=()):
    ev = [Evidence(key, "Radar", pose, stays, gh, [ordinal(d) for d in days], ignore), *more]
    return suggest.suggest(ev, floor, SIZE, rooms, no, TM.local)


def middle(p):
    q = p["poly_cm"]
    return (q[0][0] + q[2][0]) / 2, (q[0][1] + q[2][1]) / 2


class PlacesTest(unittest.TestCase):
    def test_a_place_where_somebody_stays_and_what_is_said(self):
        r = run(visits(1.0, 3.0, range(6)))
        self.assertEqual(len(r["places"]), 1)
        p = r["places"][0]
        self.assertLess(math.dist(middle(p), (500, 300)), 15)
        self.assertEqual((p["minutes"], p["days"], r["watched_days"], r["text"]), (120, 6, 7, ""))
        self.assertEqual(p["why"], "Somebody was seen staying here for about 2 h in all, on 6 of 7 days watched, mostly in the evening.")
        for (x0, y0), (x1, y1) in ((p["poly_cm"][0], p["poly_cm"][2]),):
            self.assertTrue(80 <= x1 - x0 <= 130 and 80 <= y1 - y0 <= 130, p)
        self.assertTrue(mapgeom.poly_is_simple(p["poly_cm"]))

    def test_the_time_of_day_is_said_only_when_the_data_say_it(self):
        half = visits(1.0, 3.0, range(6), 19) + visits(1.0, 3.0, range(6), 9)
        self.assertNotIn("mostly", run(half)["places"][0]["why"])
        for hour, words in ((8, "in the morning"), (14, "in the afternoon"), (1, "at night"), (23, "at night")):
            self.assertIn("mostly " + words, run(visits(1.0, 3.0, range(6), hour, n=2))["places"][0]["why"])

    def test_two_places_and_one_wide_one(self):
        two = run(visits(-1.0, 3.0, range(6)) + visits(1.0, 3.0, range(6), 9, seed=2))["places"]
        self.assertEqual(sorted(round(middle(p)[0], -2) for p in two), [300, 500])
        sofa = [s for x in (0.0, 0.3, 0.6, 0.9) for s in visits(x, 3.0, range(6), 19, seed=int(10 * x))]
        one = run(sofa)["places"]
        self.assertEqual(len(one), 1)
        self.assertGreater(one[0]["poly_cm"][1][0] - one[0]["poly_cm"][0][0], 130)
        ends = visits(0.0, 3.0, range(6), spread=0.05) + visits(0.7, 3.0, range(6), 9, seed=2, spread=0.05)      # both ends of a sofa
        self.assertEqual(len(run(ends)["places"]), 1)

    def test_too_little_is_said_with_how_much_there_is(self):
        r = run(visits(1.0, 3.0, range(2)), days=range(2))
        self.assertEqual((r["places"], r["watched_days"]), ([], 2))
        self.assertIn("Not enough data yet: 2 days watched, somebody seen staying for about 40 minutes in all.", r["text"])
        self.assertIn("at least 3 days", r["text"])
        self.assertIn("0 days watched, nobody seen staying", run([], days=())["text"])
        r = run(visits(1.0, 3.0, range(5), n=1, secs=120))                       # 10 minutes in 5 days
        self.assertEqual(r["places"], [])
        self.assertIn("No place stands out yet: 7 days watched", r["text"])
        self.assertEqual(suggest.suggest([], None, SIZE, (), (), TM.local)["text"], "Place a sensor on the map first.")

    def test_long_on_one_day_is_no_habit(self):
        r = run(visits(1.0, 3.0, [2], n=6, secs=3000))
        self.assertEqual(r["places"], [])
        self.assertIn("1 place was left out: less than 20 minutes or fewer than 3 days so far.", r["left_out"])

    def test_flickering_is_left_out(self):
        many = visits(1.0, 3.0, range(6), n=20, secs=20)
        r = run(many)
        self.assertEqual(r["places"], [])
        self.assertIn("seconds only", r["left_out"][0])
        self.assertEqual(len(run([(t, 70, x, y) for t, _, x, y in many])["places"]), 1)

    def test_reflections(self):
        stays = visits(1.0, 3.0, range(6))
        self.assertNotIn("second sensor", run(stays)["places"][0]["why"])
        r = run(stays, ghosts(stays))                                                # it agrees half of the time: said, not hidden
        self.assertIn("saw nobody for about 50 % of the time", r["places"][0]["why"])
        r = run(stays, ghosts(stays * 3))
        self.assertEqual(r["places"], [])
        self.assertIn("probably a reflection", r["left_out"][0])
        for why in ("identical", "home_empty"):                                      # what no person does weighs more
            self.assertEqual(run(stays, ghosts(stays[::2], why))["places"], [], why)
        few = run(stays, ghosts(stays[:7], "identical") + ghosts(stays[:6]))["places"]             # 18 % and 16 %: neither is a quarter
        self.assertNotIn("second sensor", few[0]["why"])
        r = run(stays, ghosts(visits(-2.0, 4.0, range(6))))                          # a place only the radar knows
        self.assertEqual(len(r["places"]), 1)
        self.assertIn("1 place was left out: the radar saw something", r["left_out"][0])

    def test_outside_the_floor_and_ignored(self):
        stays = visits(1.0, 3.0, range(6))
        r = run(stays, floor=floor_of([(0, 0, 440, 800)]))
        self.assertEqual(r["places"], [])
        self.assertIn("About 2 h of staying lies outside the floor", r["left_out"][0])
        self.assertEqual(len(run(stays, floor=floor_of([(0, 0, 490, 800)]))["places"]), 1)     # a sofa has no floor for a vacuum
        self.assertEqual(run(stays, ignore=[(1.0, 3.0, 0.6)])["places"], [])
        self.assertEqual(run(visits(-5.0, 3.0, range(6)))["places"], [])                       # beside the picture

    def test_a_place_does_not_reach_into_the_next_room(self):
        room = [400, 0, 520, 800]
        p = run(visits(1.0, 3.0, range(6)), rooms=[room, [520, 0, 1000, 800]])["places"][0]["poly_cm"]
        self.assertEqual(p[1][0], 520)

    def test_two_radars_that_see_the_same_person_count_once(self):
        stays = visits(1.0, 3.0, range(6), spread=0.05)
        other = {"x_cm": 1000, "y_cm": 300, "heading_deg": 270, "mirror": True}
        same = [(t, s, *mapgeom.to_radar(other, *mapgeom.to_map(POSE, x, y))) for t, s, x, y in stays]
        e2 = Evidence("node_two", "Second", other, same, (), [ordinal(d) for d in range(7)])
        r = run(stays, more=[e2])
        self.assertEqual([p["minutes"] for p in r["places"]], [120])
        self.assertEqual(sorted(r["places"][0]["at"]), ["node_two", "own"])
        later = Evidence("node_two", "Second", other, [(t + 7200, *more) for t, *more in same], (), e2.watched)
        self.assertEqual([p["minutes"] for p in run(stays, more=[later])["places"]], [240])

    def test_what_was_refused_stays_away_also_when_the_direction_is_corrected(self):
        stays = visits(1.0, 3.0, range(6)) + visits(-1.0, 3.0, range(6), 9)
        a = next(p for p in run(stays)["places"] if middle(p)[0] > 400)
        no = [{"at": a["at"]}]
        self.assertEqual([middle(p)[0] < 400 for p in run(stays, no=no)["places"]], [True])
        self.assertEqual(len(run(stays, no=no, pose={**POSE, "heading_deg": 150})["places"]), 1)
        self.assertEqual(len(run(stays, no=no, key="node_two")["places"]), 2)                  # another radar's coordinates

    def test_a_long_stay_is_spread_over_its_hours(self):
        r = run([(at(d, 17), 3 * 3600, 1.0, 3.0) for d in range(4)])["places"][0]             # 17:00 to 20:00
        self.assertEqual(r["minutes"], 720)
        self.assertIn("mostly in the evening", r["why"])

    def test_words(self):
        self.assertEqual([suggest.about(60 * m) for m in (1, 4, 22, 88, 100, 150, 400, 569, 600, 6000)],
                         ["1 minute", "4 minutes", "20 minutes", "90 minutes", "1.5 h", "2.5 h", "6.5 h", "9.5 h", "10 h", "100 h"])

    def test_what_the_page_sends_is_checked(self):
        self.assertEqual(suggest.clean_at({"own": [1, 2.346]}), {"own": [1.0, 2.35]})
        for bad in (None, {}, [], {"own": [1]}, {"own": [1, "2"]}, {"own": [1, True]}, {"a b": [1, 2]}, {"own": [1, 1e9]}, {"k%d" % i: [1, 2] for i in range(17)}):
            self.assertIsNone(suggest.clean_at(bad), bad)
        good = {"id": "n3", "ms": 5, "at": {"own": [1.0, 2.0]}}
        self.assertEqual(suggest.clean_no({"no": [good, 7, {"id": "x"}, {**good, "id": "n1x"}, {**good, "ms": "5"}]}), (good,))
        self.assertEqual(suggest.clean_no({"no": 3}), ())


class UnitStaysTest(unittest.TestCase):
    """A further radar keeps the same kind of stays as the learner's own."""

    def unit(self):
        return RadarUnit(DEFAULT_PARAMS, TM, Tap())

    def test_they_survive_a_restart_and_old_files_are_taken(self):
        u = self.unit()
        old = {k: v for k, v in u.export().items() if k in ("nc", "walk", "presence")}
        u.load(old)
        self.assertEqual((u.bh.stays, u.obs.coverage), ([], {}))
        u.bh.stays = [{"t0": 300, "dur": 60, "x": 1, "y": 200, "exit": "still"}]
        u.bh.ghost_events = [{"t": 600, "dur": 60, "x": 1, "y": 200, "why": "ld_off", "ld": 0.1}]
        u.obs.coverage = {719163: [0.0] * 23 + [3600.0]}
        data = json.loads(json.dumps(u.export()))
        v = self.unit()
        v.load(data)
        self.assertEqual((v.bh.stays, v.bh.ghost_events, v.obs.coverage),
                         ([{"t0": 300, "dur": 60, "x": 1, "y": 200}], [{"t": 600, "dur": 60, "x": 1, "y": 200, "why": "ld_off"}], u.obs.coverage))
        for bad in ({"stays": [[1, 2, 3]]}, {"stays": [[1, 2, 3, "4"]]}, {"ghosts": [[1, 2, 3, 4, "<b>"]]}, {"coverage": {"1": [1]}}):
            with self.assertRaises(ValueError):
                self.unit().load({**data, **bad})

    def test_old_stays_go(self):
        u = self.unit()
        u.now = at(40, 4) * 1000
        u.bh.stays = [{"t0": at(d, 12), "dur": 60, "x": 1, "y": 200} for d in (5, 30)]
        u.fade()
        self.assertEqual([s["t0"] for s in u.bh.stays], [at(30, 12)])


class ApiTest(FlatRig, unittest.TestCase):
    def tearDown(self):
        self.assertEqual((self.svc.shell_errors, self.svc.core_errors, getattr(self.learner, "tap_errors", 0)), (0, 0, 0))

    def ask(self, doc=None):
        r = self.api.suggest({"map": doc or self.layer.doc})
        self.assertEqual(r.status, 200, r.body)
        json.loads(r.data())
        return r.body

    def teach(self, x_cm, y_cm, days=4, pose=None):
        """Stays of the learner's own radar from the days before today, around a spot of the map."""
        pose = pose or self.layer.doc["sources"][0]["pose"]
        x, y = mapgeom.to_radar(pose, x_cm, y_cm)
        now = self.clock.wall_ms // 1000
        for d in range(days, 0, -1):
            for k in range(3):
                self.learner.bh.stays.append({"t0": (now - d * 86400) // 300 * 300 + 600 * k, "dur": 300, "x": int(x * 100), "y": int(y * 100), "ld": 1.0,
                                              "day": "2026-01-01"})
            self.learner.obs.coverage[TM.local((now - d * 86400) * 1000).date_ord] = [3600.0] * 24

    def test_a_simulated_evening_seen_by_both_radars(self):
        self.start_flat()
        go = walk((60, 215), (300, 215), stay=400)
        self.enter(lambda t: (lambda at: at and (at[0] + 6 * math.sin(t / 3), at[1] + 6 * math.cos(t / 5)))(go(t)))      # nobody sits like a stone
        self.run_s(420)
        self.enter()
        self.run_s(1000)                                                             # until nothing can continue the stay any more
        got, _ = self.layer.seen(self.layer.doc["sources"], self.layer.doc["floor"])
        for g, s in zip(got, self.layer.doc["sources"]):
            self.assertEqual(len(g["stays"]), 1, s["name"])
            st = g["stays"][0]
            self.assertLess(math.dist(mapgeom.to_map(s["pose"], st["x"] / 100, st["y"] / 100), (300, 215)), 20)
            self.assertAlmostEqual(st["dur"], 400, delta=20)
        r = self.ask()
        self.assertEqual(r["places"], [])
        self.assertIn("Not enough data yet: 1 day watched, somebody seen staying for about 7 minutes in all", r["text"])            # not 14
        self.layer.save(self.clock.clock_ms())
        self.assertEqual(len(json.loads((self.layer.store.dir / "sources.json").read_text())["units"]["s2"]["stays"]), 1)

    def test_nothing_is_learned_from_guests(self):
        self.start_flat()
        self.learner._paused_on = True
        self.learner._apply_pause = lambda now: None
        self.enter(walk((60, 215), (300, 215), stay=60))
        self.run_s(80)
        self.enter()
        self.run_s(1000)
        self.assertEqual(self.layer.sources["s2"].stays()["stays"], [])

    def test_what_was_collected_before_there_was_a_map(self):
        self.boot()
        doc = self.flat()
        doc["picture"]["sha"] = self.api.put_picture(F.example_png()).body["sha"]
        doc["sources"] = [dict(doc["sources"][0], id="new1")]
        self.teach(500, 420, pose=doc["sources"][0]["pose"])
        self.assertIsNone(self.layer.doc)
        r = self.ask(doc)
        self.assertEqual(len(r["places"]), 1)
        self.assertLess(math.dist(middle(r["places"][0]), (500, 420)), 20)
        self.assertIsNone(self.layer.doc)                                            # asking changes nothing
        self.assertFalse((self.layer.store.dir / "map.json").exists())

    def test_the_direction_is_looked_for_before_the_first_save_and_is_the_one_after_it(self):
        self.boot()
        doc = self.flat()
        doc["picture"]["sha"] = self.api.put_picture(F.example_png()).body["sha"]
        s = doc["sources"][0] = dict(doc["sources"][0], id="new1")
        doc["sources"] = [s]
        s["pose"] = dict(s["pose"], heading_mode="auto", mirror_mode="auto", heading_deg=200)
        true = dict(s["pose"], heading_deg=90, mirror=False)
        floor, geom = mapgeom.Floor(doc["floor"]), self.learner.grids.geom
        for c in range(geom.nc):                                                     # walked wherever there is floor
            x, y = geom.cell_xy(c)
            m = mapgeom.to_map(true, x, y)
            if floor.at(*m):
                self.learner.grids.g["walk"][c] = 60.0
        self.teach(500, 420, pose=true)
        with mock.patch.object(poseest, "estimate", side_effect=poseest.estimate) as est:
            r = self.ask(doc)
            self.ask(doc)
            self.assertEqual(est.call_count, 1)                                      # not again for the same question
        self.assertLess(abs(r["poses"][0]["heading_deg"] - 90), 10)
        self.assertLess(math.dist(middle(r["places"][0]), (500, 420)), 80)
        self.assertIn("Left and right", r["cautions"][0])                            # this flat looks the same from both sides
        self.assertEqual(self.save(doc).status, 200)
        pose = self.api.state()["sources"][0]["pose"]
        self.assertEqual(pose, r["poses"][0])

    def test_a_direction_that_is_a_guess_is_said(self):
        self.start_flat()
        self.teach(300, 215)
        self.assertEqual(self.ask()["cautions"], [])                                 # both set by hand
        doc = json.loads(json.dumps(self.layer.doc))
        doc["sources"][0]["pose"]["heading_mode"] = "auto"
        self.assertIn("only a guess", self.ask(doc)["cautions"][0])
        doc["sources"][0]["pose"].update(heading_mode="hand", mirror_mode="auto")
        self.assertIn("Left and right", self.ask(doc)["cautions"][0])

    def test_refused_is_remembered_and_can_be_taken_back(self):
        self.start_flat()
        self.teach(300, 215)
        p = self.ask()["places"][0]
        before = self.layer.doc
        r = self.api.not_a_place({"at": p["at"]})
        self.assertEqual((r.status, r.body), (200, {"ok": True, "id": "n1"}))
        got = self.ask()
        self.assertEqual((got["places"], [g["id"] for g in got["refused"]]), ([], ["n1"]))
        self.assertIn("Nothing new to suggest", got["text"])
        self.assertLess(math.dist(got["refused"][0]["at_cm"], (300, 215)), 20)
        self.layer._no = ()
        self.layer._load_map(self.clock.clock_ms())                                  # a restart
        self.assertEqual(self.ask()["places"], [])
        self.assertEqual(self.api.offer_again({"id": "n1"}).status, 200)
        self.assertEqual(self.api.offer_again({"id": "n1"}).status, 404)
        self.assertEqual(self.api.offer_again({"id": ["n1"]}).status, 404)
        self.assertEqual(len(self.ask()["places"]), 1)
        self.assertEqual(self.api.not_a_place({"at": p["at"]}).body["id"], "n2")
        self.assertEqual((self.layer.doc["zones"], self.layer.doc["rev"]), (before["zones"], before["rev"]))
        self.layer.reset()
        self.assertEqual(self.layer._no, ())
        self.assertEqual(json.loads((self.layer.store.dir / "places.json").read_text())["no"], [])

    def test_a_full_disk_and_wrong_requests(self):
        self.start_flat()
        with mock.patch.object(self.layer.store, "save_places", side_effect=OSError):
            self.assertEqual(self.api.not_a_place({"at": {"own": [1, 2]}}).status, 500)
        self.assertEqual(self.layer._no, ())
        self.assertEqual(self.api.not_a_place({"at": "x"}).status, 400)
        self.assertEqual(self.api.suggest({}).status, 400)
        self.assertEqual(self.api.suggest({"map": {"picture": 3}}).status, 422)

    def test_an_ignored_spot_of_the_radar_is_no_place(self):
        self.start_flat()
        self.teach(300, 215)
        self.assertEqual(len(self.ask()["places"]), 1)
        x, y = mapgeom.to_radar(self.layer.doc["sources"][0]["pose"], 300, 215)
        self.learn.over = Overrides(1, {}, {"s1": (IgnoreArea("ig-1", x, y, 0.4),)})
        self.assertEqual(self.ask()["places"], [])

    def test_over_http(self):
        self.start_flat()
        self.teach(300, 215)
        limit = self.http.body_limit("api/suggest")
        body = json.dumps({"map": self.layer.doc}).encode()
        self.assertLess(len(body), limit)
        r = self.http.post("api/suggest", body)
        self.assertEqual((r.status, len(r.body["places"])), (200, 1))
        r = self.http.post("api/suggest/no", json.dumps({"at": r.body["places"][0]["at"]}).encode())
        self.assertEqual(r.status, 200)
        self.assertEqual(self.http.post("api/suggest/again", json.dumps({"id": r.body["id"]}).encode()).status, 200)
        for path in ("api/suggest/no", "api/suggest/again"):
            self.assertIsNotNone(self.http.body_limit(path))


if __name__ == "__main__":
    unittest.main()

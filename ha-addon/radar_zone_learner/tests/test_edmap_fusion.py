"""Fusion of several sensors, vote by vote, also of a kind that only knows 'somebody is there'."""
import unittest

from radar_zone_learner.core.fusion import Fusion, clusters, count_people
from radar_zone_learner.core.maptypes import PersonNow, ZoneVote

Z = {"id": "m0001", "poly_cm": [[0, 0], [100, 0], [100, 100]], "margin_cm": 25, "count_passers": False}


def yes(now, *people, held=False, left=None):
    return ZoneVote(True, True, held, left, now, tuple(people), "")


def no(via=""):
    return ZoneVote(True, False, False, None, None, (), via)


GONE = ZoneVote(False)


def at(src, x, y=0.0, tid=1):
    return PersonNow(src, tid, x, y)


class Rig:
    def __init__(self, cover=("a", "b"), delay=20):
        self.f, self.now, self.events = Fusion(), 1_000_000, []
        self.f.configure([Z], {"m0001": cover}, {"m0001": delay})

    def stay(self, minutes=120, cover=("a",)):
        self.f.configure([dict(Z, leave={"stay_min": minutes})], {"m0001": cover}, {"m0001": 20})
        self.step(a=no())
        self.step(a=yes(self.now))
        return self

    def step(self, secs=1, movers=(), **votes):
        self.now += secs * 1000
        ev, out = self.f.step(self.now, {s: {"m0001": v} for s, v in votes.items()}, movers)
        self.events += ev
        return out["m0001"]

    def kinds(self):
        return [(e.kind, e.via) for e in self.events]


class FusionTest(unittest.TestCase):
    def test_the_first_state_is_no_event(self):
        for first, state in ((lambda r: yes(r.now), "occupied"), (lambda r: no(), "free")):
            r = Rig()
            self.assertEqual(r.step(a=GONE, b=GONE).state, "starting")
            self.assertEqual((r.step(a=first(r), b=GONE).state, r.events), (state, []))

    def test_nobody_ever_says_anything(self):
        r = Rig()
        self.assertEqual(r.step(40, a=GONE).state, "starting")
        self.assertEqual((r.step(31, a=GONE).state, r.events), ("unavailable", []))

    def test_a_leave_by_one_while_the_other_sees_is_none(self):
        r = Rig()
        r.step(a=no(), b=no())
        r.step(a=yes(r.now), b=yes(r.now))
        self.assertEqual(r.step(a=no("edge"), b=yes(r.now)).state, "occupied")
        z = r.step(a=no("edge"), b=no("door"))
        self.assertEqual((z.state, r.kinds()), ("free", [("enter", ""), ("leave", "door")]))
        e = r.events[-1]
        self.assertEqual((e.due_ms - e.at_ms, e.sources), (20_000, ("b",)))

    def test_a_carry_ends_at_the_last_sighting_plus_the_delay(self):
        r = Rig()
        r.step(a=no(), b=no())
        r.step(a=yes(r.now), b=no())                                                     # a does see this zone
        seen = r.now
        r.step(a=no(), b=yes(seen))
        z = r.step(15, a=no(), b=GONE)
        self.assertEqual((z.state, z.people, z.left_s, z.sources), ("held", 0, 4, ("b",)))
        self.assertEqual(r.step(3, a=no(), b=GONE).state, "held")
        self.assertEqual(r.step(2, a=no(), b=GONE).state, "free")
        self.assertEqual(r.kinds(), [("enter", ""), ("leave", "hold_expired")])
        self.assertEqual(r.events[-1].due_ms, r.events[-1].at_ms)

    def test_a_radar_that_comes_back_empty_does_not_cut_the_carry(self):
        r = Rig(("b",))
        r.step(b=yes(r.now))
        r.step(b=GONE)
        self.assertEqual(r.step(b=no()).state, "held")
        self.assertEqual(r.step(25, b=no()).state, "free")
        self.assertEqual(r.kinds(), [("leave", "hold_expired")])

    def test_the_only_sensor_gone_for_good_is_unavailable_and_silent(self):
        r = Rig(("b",))
        r.step(b=yes(r.now))
        self.assertEqual(r.step(b=GONE).state, "held")
        self.assertEqual((r.step(30, b=GONE).state, r.events), ("unavailable", []))

    def test_a_sensor_behind_a_wall_does_not_clear_the_zone(self):
        r = Rig()
        r.step(a=no(), b=no())
        r.step(a=yes(r.now), b=no())
        self.assertEqual(r.step(a=GONE, b=no()).state, "held")
        self.assertEqual(r.step(30, a=GONE, b=no()).state, "unavailable")               # b has never seen anybody here
        self.assertEqual(r.kinds(), [("enter", "")])
        self.assertEqual(r.f.seen(), {"m0001": ["a"]})
        again = Rig()                                                                    # the same after a restart
        again.f.configure([Z], {"m0001": ("a", "b")}, {"m0001": 20}, r.f.seen())
        self.assertFalse(again.step(a=GONE, b=no()).valid)
        self.assertEqual(again.step(a=no(), b=no()).state, "free")
        self.assertEqual(again.step(a=GONE, b=yes(again.now)).state, "occupied")         # so it does see it
        self.assertEqual((again.step(a=GONE, b=no("edge")).state, again.kinds()[-1]), ("free", ("leave", "edge")))
        again.f.forget("b")
        self.assertEqual(again.f.seen(), {"m0001": ["a"]})
        chosen = Rig()                                                                   # the owner says that b sees it
        chosen.f.configure([dict(Z, sources=["a", "b"])], {"m0001": ("a", "b")}, {"m0001": 20})
        chosen.step(a=yes(chosen.now), b=no())
        chosen.step(a=GONE, b=no())
        self.assertEqual(chosen.step(30, a=GONE, b=no()).state, "free")

    def test_no_sensor(self):
        r = Rig(())
        z = r.step(a=yes(r.now))
        self.assertEqual((z.state, z.valid, r.events), ("no_sensor", False, []))

    def test_a_changed_shape_starts_again_a_changed_delay_does_not(self):
        r = Rig()
        r.step(a=yes(r.now), b=no())
        r.f.configure([Z], {"m0001": ("a", "b")}, {"m0001": 60})
        self.assertEqual((r.step(a=yes(r.now), b=no()).delay_s, r.events), (60, []))
        r.f.configure([dict(Z, margin_cm=0)], {"m0001": ("a", "b")}, {"m0001": 60})
        self.assertEqual((r.step(a=GONE, b=GONE).state, r.events), ("starting", []))

    def test_a_stay_lasts_until_somebody_walks_away(self):
        r = Rig().stay()
        z = r.step(3600, a=no("hold_expired"))
        self.assertEqual((z.state, z.people, z.moved, z.sources, z.occupied), ("held", 0, False, ("a",), True))
        self.assertEqual(z.left_s, 3599)
        inside, at_the_edge, old = (60, 40, r.now + 1000, 60, 40), (110, 50, r.now + 1000, 60, 40), (500, 0, z.stay_ms, 60, 40)
        self.assertFalse(r.step(movers=(inside, at_the_edge, old), a=no("hold_expired")).moved)
        passer = (300, 0, r.now + 1000, 260, 0)                                                            # began 1.6 m away
        self.assertFalse(r.step(movers=(passer,), a=no("hold_expired")).moved)
        z = r.step(movers=((500, 0, r.now + 1000, 240, 0),), a=no("hold_expired"))                         # ... and 1.4 m
        self.assertEqual((z.state, z.moved, z.left_s), ("held", True, 20))
        self.assertEqual(r.step(19, movers=((500, 0, r.now + 19000, 60, 40),), a=no("hold_expired")).left_s, 1)       # a longer walk does not start it again
        self.assertEqual(r.step(1, a=no("hold_expired")).state, "free")
        self.assertEqual((r.kinds(), r.events[-1].due_ms - r.events[-1].at_ms), ([("enter", ""), ("leave", "moved")], 0))
        self.assertEqual(r.step(1, a=no("hold_expired")).state, "free")

    def test_a_sighting_inside_stops_the_leaving(self):
        r = Rig().stay()
        r.step(60, movers=((500, 0, r.now + 60000, 60, 40),), a=no("hold_expired"))
        self.assertEqual(r.step(5, a=yes(r.now + 5000)).state, "occupied")
        self.assertEqual((r.step(600, a=no("hold_expired")).state, r.kinds()), ("held", [("enter", "")]))

    def test_a_stay_has_a_limit(self):
        r = Rig().stay(5)
        self.assertEqual(r.step(298, a=no("hold_expired")).state, "held")
        self.assertEqual((r.step(2, a=no("hold_expired")).state, r.kinds()[-1]), ("free", ("leave", "limit")))
        r = Rig().stay(5)
        self.assertEqual(r.step(400, a=yes(r.now, held=True, left=9)).state, "held")                       # its own hold is never cut
        self.assertEqual((r.step(1, a=no("hold_expired")).state, r.kinds()), ("free", [("enter", ""), ("leave", "limit")]))

    def test_somebody_seen_walking_out_leaves_as_ever(self):
        r = Rig().stay()
        self.assertEqual((r.step(a=no("edge")).state, r.kinds()[-1]), ("free", ("leave", "edge")))
        self.assertEqual(r.events[-1].due_ms - r.events[-1].at_ms, 20_000)
        r = Rig().stay(cover=("a", "b"))
        r.step(a=yes(r.now), b=yes(r.now))
        z = r.step(a=no("edge"), b=yes(r.now, held=True, left=15))                                         # the other one has only lost them
        self.assertTrue(z.moved)
        self.assertEqual((r.step(20, a=no("edge"), b=no("hold_expired")).state, r.kinds()[-1]), ("free", ("leave", "moved")))

    def test_a_stay_survives_a_short_silence_only(self):
        for secs, state in ((15, "held"), (40, "free")):
            r = Rig().stay()
            r.step(600, a=no("hold_expired"))
            self.assertEqual(r.step(1, a=GONE).state, "unavailable")
            self.assertEqual((r.step(secs, a=no("hold_expired")).state, r.kinds()), (state, [("enter", "")]))

    def test_switching_the_rule_off_ends_the_stay(self):
        r = Rig().stay()
        r.step(600, a=no("hold_expired"))
        r.f.configure([Z], {"m0001": ("a",)}, {"m0001": 20})
        self.assertEqual((r.step(a=no("hold_expired")).state, r.kinds()[-1]), ("free", ("leave", "hold_expired")))

    def test_a_sensor_without_positions_counts_one(self):
        r = Rig()
        self.assertEqual(r.step(a=yes(r.now), b=no()).people, 1)                         # a contact, a PIR
        self.assertEqual(r.step(a=yes(r.now), b=yes(r.now, at("b", 0), at("b", 300, tid=2))).people, 2)

    def test_people_are_counted_once(self):
        self.assertEqual(count_people([at("a", 0), at("b", 70)]), 1)
        self.assertEqual(count_people([at("a", 0), at("b", 90)]), 2)
        self.assertEqual(count_people([at("a", 0), at("a", 10, tid=2)]), 2)              # one radar, two tracks
        self.assertEqual(count_people([at("a", 0), at("a", 40, tid=2), at("b", 35), at("b", 2, tid=2)]), 2)
        self.assertEqual(count_people([at("a", 0), at("b", 60), at("c", 30)]), 1)
        got = clusters([at("a", 0), at("a", 50, tid=2), at("b", 45)])                     # the nearest pair goes together
        self.assertEqual(sorted(sorted(p.x_cm for p in g) for g in got), [[0], [45, 50]])


if __name__ == "__main__":
    unittest.main()

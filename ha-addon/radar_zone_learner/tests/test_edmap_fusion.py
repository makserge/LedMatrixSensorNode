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
        """Somebody comes in, sits down for 6 s and is lost."""
        self.f.configure([dict(Z, leave={"stay_min": minutes})], {"m0001": cover}, {"m0001": 20})
        self.step(a=no())
        for _ in range(7):
            self.step(trails=[(("a", 1), 60, 40, 300, 40)], a=yes(self.now + 1000))
        return self

    def step(self, secs=1, trails=(), **votes):
        self.now += secs * 1000
        ev, out = self.f.step(self.now, {s: {"m0001": v} for s, v in votes.items()}, [(*t, self.now) for t in trails])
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

    def test_a_seat_keeps_the_zone_until_its_person_leaves(self):
        r = Rig().stay()
        z = r.step(3000, a=no("hold_expired"))
        self.assertEqual((z.state, z.people, z.sources, z.left_s), ("held", 0, ("a",), 7200 - 3000))
        for x in (500, 400, 300, 180, 60, 180, 300, 400):                                   # somebody else, through the zone and out
            z = r.step(trails=[(("a", 2), x, 40, 500, 40)], a=no("edge"))
        self.assertEqual((z.state, r.kinds()), ("held", [("enter", "")]))
        for x in (90, 130, 170):                                                            # the one who sat: first seen at the seat
            self.assertEqual(r.step(trails=[(("a", 3), x, 40, 90, 40)], a=no("edge")).state, "held")
        z = r.step(trails=[(("a", 3), 200, 40, 90, 40)], a=yes(r.now, held=True, left=15))  # an old hold for them counts no more
        self.assertEqual((z.state, r.kinds()), ("free", [("enter", ""), ("leave", "moved")]))
        self.assertEqual(r.events[-1].due_ms - r.events[-1].at_ms, 20_000)
        self.assertEqual(r.step(a=yes(r.now, held=True, left=14)).state, "free")

    def test_a_passer_does_not_switch_it_on(self):
        r = Rig().stay()
        r.f.configure([dict(Z, leave={"stay_min": 120}, margin_cm=20)], {"m0001": ("a",)}, {"m0001": 20})
        r.events = []
        r.step(a=no())
        r.step(a=yes(r.now))
        self.assertEqual(r.step(a=yes(r.now)).state, "free")
        self.assertEqual(r.step(5, a=yes(r.now, held=True, left=15)).state, "free")         # lost inside: still nobody who stays
        for state in ("free", "free", "occupied"):
            self.assertEqual(r.step(a=yes(r.now)).state, state)
        self.assertEqual(r.kinds(), [("enter", "")])
        self.assertEqual((r.step(a=no("edge")).state, r.kinds()[-1]), ("free", ("leave", "edge")))

    def test_back_in_a_zone_that_is_only_held(self):
        r = Rig(("a",), 300)
        r.f.configure([dict(Z, count_passers=True)], {"m0001": ("a",)}, {"m0001": 300})
        r.step(a=no())
        r.step(a=yes(r.now))
        lost = lambda: yes(r.now, held=True, left=200)
        r.step(a=lost())
        r.step(8, a=yes(r.now))                                                             # a gap of the radar
        self.assertEqual((r.f.is_free("m0001"), r.kinds()), (False, [("enter", "")]))
        r.step(a=lost())
        self.assertTrue(r.f.is_free("m0001"))                                               # a sighting does not wait for the next second
        self.assertEqual(r.step(10, a=yes(r.now)).state, "occupied")
        r.step(a=yes(r.now))
        self.assertEqual(r.kinds(), [("enter", ""), ("enter", "back")])
        r = Rig().stay()                                                                    # who has a seat is not back, they are there
        r.step(100, a=lost())
        for _ in range(4):
            r.step(a=yes(r.now))
        self.assertEqual(r.kinds(), [("enter", "")])

    def test_lost_before_they_had_a_seat(self):
        r = Rig()
        r.f.configure([dict(Z, leave={"stay_min": 5})], {"m0001": ("a",)}, {"m0001": 3})     # shorter than the wait
        r.step(a=no())
        for x in (60, 120, 60, 120):
            r.step(trails=[(("a", 1), x, 40, 300, 40)], a=yes(r.now + 1000))
        for _ in range(60):
            z = r.step(a=no())
        self.assertEqual((z.state, r.kinds()), ("held", [("enter", "")]))
        r.step(240, a=no())
        self.assertEqual(r.kinds(), [("enter", ""), ("leave", "limit")])

    def test_a_seat_has_a_limit(self):
        r = Rig().stay(5)
        self.assertEqual(r.step(299, a=no("hold_expired")).state, "held")
        self.assertEqual((r.step(1, a=no("hold_expired")).state, r.kinds()[-1]), ("free", ("leave", "limit")))
        self.assertEqual(r.events[-1].due_ms, r.events[-1].at_ms)

    def test_at_night_a_seat_has_its_own_limit(self):
        lost = no("hold_expired")
        def rig():
            r = Rig()
            r.f.configure([dict(Z, leave={"stay_min": 240, "stay_night_min": 30})], {"m0001": ("a",)}, {"m0001": 20})
            r.step(a=no())
            for _ in range(7):
                r.step(trails=[(("a", 1), 60, 40, 300, 40)], a=yes(r.now + 1000))
            return r
        def step(r, secs, night):
            r.now += 1000 * secs
            ev, out = r.f.step(r.now, {"a": {"m0001": lost}}, (), ["m0001"] if night else [])
            r.events += ev
            return out["m0001"]
        r = rig()                                                                       # by day
        self.assertEqual((step(r, 3600, False).left_s, step(r, 3600, False).state), (4 * 3600 - 3600, "held"))
        self.assertEqual(step(r, 1, True).left_s, 1800)                                 # the night begins: two hours unseen do not end it at once
        self.assertEqual((step(r, 1799, True).state, step(r, 1, True).state, r.kinds()[-1]), ("held", "free", ("leave", "limit")))
        r = rig()                                                                       # seen at night, then the day begins
        step(r, 1, True)
        self.assertEqual((step(r, 600, True).left_s, step(r, 1, False).left_s), (1200, 4 * 3600 - 602))

    def test_a_seat_survives_a_short_silence_only(self):
        for secs, state in ((15, "held"), (40, "free")):
            r = Rig().stay()
            r.step(600, a=no("hold_expired"))
            self.assertEqual(r.step(1, a=GONE).state, "unavailable")
            self.assertEqual((r.step(secs, a=no("hold_expired")).state, r.kinds()), (state, [("enter", "")]))

    def test_switching_the_rule_off_ends_the_seat(self):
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

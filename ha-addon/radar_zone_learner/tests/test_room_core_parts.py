"""The parts under the decision: places and margins, settling, darkness, and who switched."""
import unittest

from radar_zone_learner.core import origin as G
from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.core.roomdark import RoomDark
from radar_zone_learner.core.roompresence import Presence, outside_cm

SQUARE = ((0, 0), (100, 0), (100, 100), (0, 100))


def now(ms):
    return R.Now(ms, ms, 0, 1)


class PlaceTest(unittest.TestCase):
    def test_margin(self):
        for margin, x, inside in ((0, 99, True), (0, 101, False), (20, 119, True), (20, 121, False), (-20, 81, False), (-20, 79, True)):
            self.assertEqual(outside_cm(x, 50, R.Area("m0001", SQUARE, margin)) <= 0, inside, (margin, x))
        self.assertAlmostEqual(outside_cm(130, 140, R.Area("m0001", SQUARE)), 50.0)

    def test_the_bed_wins(self):
        p = Presence(now(0))
        p.configure(R.Areas((R.Area("a", SQUARE),), (R.Area("b", SQUARE),)), 900_000)
        self.assertEqual(p.place_of(50, 50)[0], "bed")
        self.assertEqual(p.place_of(500, 50)[0], "other")


class SettleTest(unittest.TestCase):
    def setUp(self):
        self.p = Presence(now(0))
        self.p.configure(R.Areas((R.Area("a", SQUARE),), (R.Area("b", tuple((x + 300, y) for x, y in SQUARE)),)), 900_000)
        self.p.set_sensors("live")
        self.t = 0

    def see(self, secs, *who, step=1):
        """``who``: (track, x) seen every ``step`` seconds."""
        for k in range(int(secs / step)):
            self.t += int(step * 1000)
            self.p.advance(now(self.t))
            self.p.sights([R.Sight("s1", tr, x, 50, 5) for tr, x in who])

    def test_twenty_seconds_and_gaps(self):
        self.see(20, (1, 50))
        self.assertFalse(self.p.desk.settled)
        self.see(1, (1, 50))
        self.assertTrue(self.p.desk.settled)
        self.setUp()
        self.see(15, (1, 50))
        self.see(12)                                           # nobody at all: does not count, does not start again
        self.see(5, (2, 50))
        self.assertFalse(self.p.desk.settled)
        self.see(3, (2, 50))
        self.assertTrue(self.p.desk.settled)
        self.setUp()
        self.see(15, (1, 50))
        self.see(12, (2, 200))                                 # somebody elsewhere: starts again
        self.see(18, (1, 50))
        self.assertFalse(self.p.desk.settled)

    def test_the_end(self):
        self.see(30, (1, 50))
        self.see(4, (1, 200))
        self.assertTrue(self.p.desk.settled)
        self.see(3, (1, 200))
        self.assertFalse(self.p.desk.settled)
        self.setUp()
        self.see(30, (1, 50), (2, 60))
        self.see(30, (1, 200), (2, 60))
        self.assertTrue(self.p.desk.settled)
        self.setUp()
        self.see(30, (1, 50))
        self.see(290, (2, 200))                                # another number: after 5 min only
        self.assertTrue(self.p.desk.settled)
        self.see(15, (2, 200))
        self.assertFalse(self.p.desk.settled)
        self.setUp()
        self.see(30, (1, 50))
        self.see(890)
        self.assertTrue(self.p.desk.settled)
        self.see(15)
        self.assertTrue(self.p.empty and not self.p.desk.settled)

    def test_getting_up(self):
        self.see(200, (1, 350))
        self.assertTrue(self.p.sleeper)
        self.see(5, (1, 420))                                  # 20 cm outside: turning over
        self.assertFalse(self.p.up)
        self.see(1, (1, 200))
        self.see(1, (1, 350))
        self.assertFalse(self.p.up)
        self.see(3, (1, 200))
        self.assertTrue(self.p.up)
        self.see(50, (1, 200))
        self.assertTrue(self.p.sleeper)
        self.see(15, (1, 200))
        self.assertFalse(self.p.sleeper)

    def test_a_blind_time_is_not_watched(self):
        self.see(5, (1, 200))
        self.p.set_sensors("fault")
        self.see(3000, step=10)
        self.assertEqual((self.p.unseen, self.p.departed), (0, False))
        self.p.set_sensors("live")
        self.see(14)
        self.assertFalse(self.p.departed)
        self.see(2)
        self.assertTrue(self.p.departed)

    def test_departed_needs_a_last_sighting_outside_the_places(self):
        for x, gone in ((50, False), (350, False), (200, True)):
            self.setUp()
            self.see(3, (1, x))
            self.see(60)
            self.assertEqual(self.p.departed, gone, x)
        self.setUp()
        self.see(3, (1, 200), (2, 50))                         # both at once: the one at the desk may still be there
        self.see(60)
        self.assertFalse(self.p.departed)


class DarkTest(unittest.TestCase):
    def setUp(self):
        self.d, self.t = RoomDark(0), 0
        self.d.configure("sensor.x", 20)

    def run_(self, secs, lux=None, lit=False):
        for k in range(secs):
            self.t += 1000
            if k == 0 and lux is not None:
                self.d.reading(lux, self.t)
            self.d.step(self.t, lit)
        return self.d.dark, self.d.need, self.d.bright

    def test_nothing_is_known_before_the_first_value(self):
        self.assertEqual(self.run_(500), (None, False, False))
        self.assertEqual(self.run_(1, 19), (True, False, False))
        self.assertEqual(self.run_(299), (True, False, False))
        self.assertEqual(self.run_(2), (True, True, False))
        self.assertEqual(self.run_(500, 24.9), (False, True, False))
        self.assertEqual(self.run_(100, 25, True), (False, True, False))
        self.assertEqual(self.run_(59), (False, True, False))
        self.assertEqual(self.run_(3), (False, False, False))

    def test_after_a_change_of_a_lamp(self):
        self.run_(400, 5)
        self.d.lamp_changed(self.t, 60_000)
        self.assertIsNone(self.run_(84)[0])
        self.assertTrue(self.run_(2)[0])
        self.d.lamp_changed(self.t, 20_000, own=True)          # the app's own: it was dark, so it still is
        self.assertTrue(self.run_(1)[0])
        self.run_(10, 300)
        self.assertTrue(self.d.dark)
        self.assertFalse(self.run_(40)[0])
        self.d.lamp_changed(self.t, 0, own=True)
        self.assertTrue(self.run_(1)[0])                       # light was needed (it still is: ``need`` lasts)
        self.run_(1000)
        self.assertFalse(self.d.need)
        self.d.lamp_changed(self.t, 0, own=True)
        self.assertIsNone(self.run_(1)[0])

    def test_bright_against_the_baseline(self):
        self.run_(60, 45)
        self.assertEqual(self.d.baseline, 45)
        self.assertFalse(self.run_(1200, 60)[2])               # not a whole threshold more
        self.assertFalse(self.run_(899, 66)[2])
        self.assertTrue(self.run_(3)[2])
        self.d.lamp_changed(self.t)
        self.assertFalse(self.d.bright)

    def test_bad_numbers(self):
        self.run_(10, 5)
        for bad in (None, -1.0, float("nan")):
            self.d.reading(bad, self.t)
            self.assertEqual(self.d.lux, 5)

    def test_the_standby_light_is_taken_off(self):
        self.run_(60, 10)
        self.d.standby(True, self.t)
        self.d.lamp_changed(self.t, 20_000)
        self.run_(40, 18)
        self.assertEqual(self.d.value, 10)
        self.d.standby(False, self.t)
        self.assertEqual(self.d.value, 18)
        self.d.standby(True, self.t)
        self.run_(40, 60)
        self.assertEqual(self.d.value, 50)                     # at most half the threshold


def sent(on, level=None, start=0.0, fade=0, mono=0, **more):
    return G.Sent(R.Command(1, "cornice", "light.x", on, level, start, fade, "C6"), mono, **more)


def st(on, level=None, resync=False):
    return R.LampState("cornice", True, on, level, R.Ctx(), resync)


class OwnTest(unittest.TestCase):
    def test_the_way_of_a_fade(self):
        s = sent(True, 100, 30, 20_000)
        for state, ms, want in ((st(True, 60), 5000, True), (st(True, 28), 5000, True), (st(True, 27), 5000, False), (st(True, 100), 29_999, True),
                                (st(True, 100), 30_001, False), (st(False), 5000, False), (st(True), 100, True)):
            self.assertEqual(G.own([s], state, ms) is not None, want, (state, ms))
        s = sent(False, None, 30, 20_000)
        for state, ms, want in ((st(True, 10), 5000, True), (st(True, 40), 5000, False), (st(False), 5000, True), (st(False), 22_000, True),
                                (st(True, 1), 24_000, False)):
            self.assertEqual(G.own([s], state, ms) is not None, want, (state, ms))
        self.assertIsNone(G.own([sent(False)], st(True), 100))
        self.assertIsNone(G.own([], st(True), 100))

    def test_after_the_target_only_the_target(self):
        s = sent(True, 100, 0, 20_000, done=True)
        self.assertIsNotNone(G.own([s], st(True, 50), 10_000))
        self.assertIsNone(G.own([s], st(True, 50), 25_000))

    def test_replaced(self):
        old, new = sent(True, 100, 0, 20_000, replaced=10_000), sent(False, None, 50, 0, 10_000)
        self.assertIsNone(G.own([old, new], st(True, 60), 11_000))       # against the newest command
        new = sent(True, 30, 50, 20_000, 10_000)
        self.assertIs(G.own([old, new], st(True, 60), 12_000), old)
        self.assertIsNone(G.own([old, new], st(True, 60), 13_500))
        self.assertIs(G.own([old, new], st(True, 40), 13_500), new)

    def test_told_after_a_gap(self):
        self.assertIsNotNone(G.own([sent(True, 100)], st(True, 100, True), 500_000))
        self.assertIsNone(G.own([sent(True, 100)], st(True, 90, True), 500_000))
        self.assertIsNone(G.own([sent(True, 100, done=True)], st(True, 100, True), 500_000))

    def test_what_is_a_change(self):
        for on, level, state, want in ((True, 50, st(True, 51), False), (True, 50, st(True, 51.2), True), (True, None, st(True, 50), False),
                                       (False, None, st(False), False), (False, None, st(True), True), (True, 5, st(False), True)):
            self.assertEqual(G.differs(on, level, state), want)


if __name__ == "__main__":
    unittest.main()

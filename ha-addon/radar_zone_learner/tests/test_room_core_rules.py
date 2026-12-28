"""The rules of the room light, numbered as in section 8 of the contract (T1 to T30)."""
import unittest

from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.core.roomlight import RoomLight
from tests.room_sim import AREAS, IDS, House, daylight, settings

NIGHT = "23:30"


class ArrivalTest(unittest.TestCase):
    def test_01_the_sconce_in_the_same_call(self):
        h = House(outside=0, standby=False)
        self.assertEqual(h.commands, [])
        out = h.do(h.core.on_sights((R.Sight("s1", 7, 200, 200, 1),), h.now))
        out += h.do(h.core.on_sights((R.Sight("s1", 7, 200, 200, 2),), h.now))
        self.assertEqual([o for o in out if isinstance(o, R.Command)], [])
        out = h.do(h.core.on_sights((R.Sight("s1", 7, 200, 200, 3),), h.now))
        c, = [o for o in out if isinstance(o, R.Command)]
        self.assertEqual((c.rule, c.role, c.entity_id, c.on, c.level, c.fade_ms), ("S4", "sconce", IDS["sconce"], True, None, 0))
        h.do(h.core.on_sights((R.Sight("s1", 7, 200, 200, 1),), h.now))
        self.assertEqual(h.rules(), ["S4"])

    def test_01_by_the_quick_message(self):
        h = House(standby=False)
        h.do(h.core.on_sights((R.Sight("s1", -1, 200, 200, 3, 3500),), h.now))       # too old
        self.assertEqual(h.rules(), [])
        h.do(h.core.on_sights((R.Sight("s1", -1, 200, 200, 3, 120),), h.now))
        self.assertEqual(h.rules(), ["S4"])
        self.assertEqual(h.core.pres.tracks, {})

    def test_02_at_night_and_with_a_sleeper_only_the_path(self):
        h = House(at=NIGHT)
        h.come()
        self.assertEqual([(c.rule, c.level, c.fade_ms) for c in h.commands], [("C4", 3, 0)])
        h = House(at="14:00")
        p = h.come("bed")
        h.run(200)
        h.lose(p)
        h.run(1000)
        self.assertTrue(h.view().empty and h.view().sleeper)
        h.press("cornice", False)
        h.run(60)
        h.clear()
        h.come()
        h.run(20)
        self.assertEqual(h.rules()[-1:], ["C4"])
        self.assertNotIn("S4", h.rules())

    def test_03_first_seen_in_bed(self):
        for at, rule in (("19:00", "S4"), (NIGHT, "C4")):
            h = House(at=at, standby=False)
            p = h.come("bed")
            h.run(10)
            self.assertEqual(h.rules(), [])
            p.at = "floor"
            h.run(1)
            self.assertEqual(h.rules(), [rule])
        h = House(standby=False)
        p = h.come("bed")
        h.run(5)
        h.lose(p)
        h.run(4)
        h.find(p, "floor")
        self.assertEqual(h.rules(), ["S4"])

    def test_04_an_unknown_light_is_waited_for(self):
        for stays in (True, False):
            h = House(standby=False)
            h.press("ceiling", True)
            h.press("ceiling", False)
            h.core.wish = None
            h.run(10)
            h.clear()
            p = h.come()
            self.assertIsNone(h.view().dark)
            if not stays:
                h.go(p)
            h.run(14)
            self.assertEqual(h.rules(), [])
            h.run(4)
            self.assertEqual(h.rules(), ["S4"] if stays else [])

    def test_05_the_ceiling_light(self):
        h = House(standby=False)
        h.press("ceiling", True)
        h.run(60)
        h.clear()
        h.come()
        h.run(60)
        self.assertEqual(h.rules(), [])
        self.assertEqual([x.why for x in h.lines("decision")], ["It is light enough (152 lx)."])
        h.press("sconce", True)
        h.press("ceiling", False)
        h.run(300)
        self.assertEqual(h.rules(), [])

    def test_by_day_nothing(self):
        h = House(at="12:00", outside=300)
        h.come("desk")
        h.run(600)
        self.assertEqual(h.rules(), [])

    def test_without_a_sconce_the_cornice(self):
        for more, away in (({"sconce": R.LampCfg()}, False), ({}, True)):
            h = House(standby=False, **more)
            if away:
                h.avail["sconce"] = False
                h.tell("sconce")
            h.come()
            self.assertEqual([(c.rule, c.level) for c in h.commands], [("C5", 30)])
        h = House(standby=False)                               # a held one is no missing one
        h.press("sconce", True)
        h.press("sconce", False)
        h.core.wish = None
        h.run(30)
        h.come()
        h.run(20)
        self.assertEqual(h.rules(), [])

    def test_the_start_of_the_app_is_no_arrival_by_day(self):
        h = House(ready=False)
        h.run(1)
        h.come()
        h.run(3)
        self.assertEqual(h.rules(), ["C4"])                    # somebody may have been there all the time: only the faint light


class StayTest(unittest.TestCase):
    def desk(self, **more):
        h = House(standby=False, **more)
        p = h.come("desk")
        h.run(120)
        return h, p

    def test_06_twenty_walks(self):
        h, p = self.desk()
        self.assertEqual(h.rules(), ["S4", "C6"])
        for _ in range(20):
            h.move(p, "bed")
            h.run(300)
            h.move(p, "desk")
            h.run(120)
        self.assertTrue(all(c.on for c in h.commands))
        self.assertEqual({c.fade_ms for c in h.commands if c.rule in ("C6", "C8")}, {20_000})
        self.assertEqual(h.rules()[2:], ["C8", "C6"] * 20)

    def test_07_dusk_at_the_desk(self):
        lux = [100.0]
        h = House(at="16:00", outside=lambda s: lux[0])
        p = h.come("desk")
        h.run(600)
        lux[0] = 15.0
        h.run(290)
        self.assertEqual(h.rules(), [])
        h.run(20)
        self.assertEqual([(c.rule, c.level, c.fade_ms) for c in h.commands], [("C6", 100, 60_000)])
        lux[0] = 0.0
        h.until("23:30", 2000)
        self.assertEqual(h.rules(), ["C6"])
        self.assertEqual((h.level(), h.view().place), (100, "desk"))
        self.assertIsNotNone(p)

    def test_08_dead_band(self):
        lux = [40.0]
        h = House(at="16:00", outside=lambda s: lux[0])
        h.come("desk")
        h.run(120)
        for k in range(60):
            lux[0] = 20.0 if k % 2 else 24.0
            h.run(60)
        self.assertEqual(h.rules(), [])

    def test_09_brighter(self):
        lux = [5.0]
        h = House(at="07:30", outside=lambda s: lux[0])
        h.come("desk")
        h.run(3600, 2000)
        self.assertEqual(sorted(h.rules()), ["C6", "S4"])      # 5 + 45 + 60 lx: its own light does not count
        h.clear()
        lux[0] = 24.0                                          # above 2.5 T, but not a whole T more
        h.run(1200, 2000)
        self.assertEqual(h.rules(), [])
        lux[0] = 200.0
        h.run(880, 1000)
        self.assertEqual(h.rules(), [])
        h.run(40)
        self.assertEqual([(c.rule, c.on, c.fade_ms) for c in h.commands], [("C3", False, 60_000), ("S3", False, 0)])
        h.run(3600, 2000)
        self.assertEqual(len(h.commands), 2)

    def test_10_the_desk_at_six(self):
        for second in (False, True):
            h = House(at="02:00")
            p = h.come("bed")
            q = h.come("bed") if second else None
            h.until("06:14", 2000)
            h.clear()
            h.move(p, "desk")
            h.run(120)
            self.assertEqual((h.commands[0].rule, h.level()), ("C7", 3))
            h.run(240)                                         # 5 min at the desk after 05:00: it need not be dark any more
            self.assertEqual(h.level(), 3 if second else 100)
            self.assertNotIn("S4", h.rules())
            self.assertEqual(q is not None, second)

    def test_11_to_bed_with_and_without_somebody_at_the_desk(self):
        for second in (False, True):
            h, p = self.desk()
            if second:
                h.come("desk")
            h.move(p, "bed")
            h.clear()
            h.run(300)
            self.assertEqual([(c.rule, c.level) for c in h.commands], [] if second else [("C8", 30)])

    def test_12_a_nap(self):
        h = House()
        p = h.come("bed")
        h.run(240)
        self.assertTrue(h.view().sleeper)
        h.clear()
        h.lose(p)
        h.run(1200)
        self.assertTrue(h.view().empty)
        h.clear()
        h.find(p, "bed")
        h.run(120)
        self.assertEqual([c.rule for c in h.commands if c.on], [])
        lux = [150.0]
        h = House(at="14:00", outside=lambda s: lux[0])
        p = h.come("bed")
        h.run(1800)
        self.assertFalse(h.view().quiet)
        h.move(p, "desk")
        h.run(600)
        lux[0] = 5.0
        h.run(330)
        self.assertEqual(h.rules(), ["C6"])

    def test_15_one_of_two_leaves(self):
        h, p = self.desk()
        h.come("bed")
        h.run(300)
        h.clear()
        h.move(p, "floor")
        h.go(p)
        h.run(3600, 2000)
        self.assertEqual([c.rule for c in h.commands], ["C8"])           # nobody is at the desk any more
        self.assertEqual((h.lamps["sconce"][0], h.level()), (True, 30))

    def test_a_lost_person_at_the_desk_keeps_the_light(self):
        h, p = self.desk()
        h.clear()
        h.lose(p)
        h.run(14 * 60)
        self.assertEqual(h.commands, [])
        h.find(p)
        h.run(60)
        self.assertEqual(h.commands, [])
        h.lose(p)
        h.run(16 * 60)
        self.assertEqual(sorted(h.rules()), ["C2", "S2"])


class NightTest(unittest.TestCase):
    def asleep(self, at="22:30", **more):
        h = House(at=at, **more)
        p = h.come("desk")
        h.run(120)
        h.press("sconce", False)
        h.move(p, "bed")
        h.run(400)
        return h, p

    def test_13_and_14_the_toilet(self):
        h, p = self.asleep()
        self.assertEqual(h.level(), 30)
        h.press("cornice", False)                              # the last lamp, in bed
        h.until("03:00", 2000)
        self.assertTrue(h.view().quiet)
        self.assertEqual([c for c in h.commands if c.on and c.rule not in ("S4", "C6", "C8")], [])
        h.clear()
        p.at = "floor"
        h.run(5)
        self.assertEqual([(c.rule, c.level) for c in h.commands], [("C7", 3)])
        h.go(p)
        h.run(90)
        self.assertEqual(h.rules(), ["C7", "C9"])
        h.run(120)
        h.clear()
        p = h.come("floor")
        self.assertEqual([(c.rule, c.level) for c in h.commands], [("C4", 3)])
        h.run(5)
        p.at = "bed"
        h.run(90)
        self.assertEqual(h.rules(), ["C4", "C9"])
        self.assertEqual(h.level(), 0)

    def test_14_off_before_he_counts_as_a_sleeper(self):
        h = House(at="22:30")
        p = h.come("desk")
        h.run(120)
        h.press("sconce", False)
        h.press("cornice", False)
        h.move(p, "bed")
        h.until("03:00", 2000)
        h.clear()
        self.assertIsNone(h.core.lamps["cornice"].hold)
        p.at = "floor"
        h.run(5)
        self.assertEqual(h.rules(), ["C7"])

    def test_reading_in_bed_then_lights_out(self):
        h, p = self.asleep()
        h.press("cornice", True, 60)                           # ends the sleeper
        h.run(1800)
        self.assertFalse(h.view().sleeper)
        h.press("cornice", False)
        h.run(120)
        self.assertTrue(h.view().sleeper and h.view().quiet)
        h.until("04:00", 2000)
        h.clear()
        p.at = "floor"
        h.run(3)
        self.assertEqual(h.rules(), ["C7"])

    def test_two_in_bed_one_gets_up(self):
        h, p = self.asleep()
        h.come("bed")
        h.press("cornice", False)
        h.until("03:00", 2000)
        h.clear()
        p.at = "floor"
        h.run(5)
        self.assertEqual(h.rules(), ["C7"])
        h.go(p)
        h.run(600)
        self.assertTrue(h.view().sleeper)
        self.assertEqual(h.rules(), ["C7", "C9"])

    def test_a_sleeper_found_outside_the_bed(self):
        h, p = self.asleep()
        h.press("cornice", False)
        h.run(200)
        h.lose(p)
        h.run(300)
        h.clear()
        h.find(p, "floor")
        self.assertEqual(h.rules(), ["C7"])

    def test_after_four_hours_without_a_sighting(self):
        h, p = self.asleep()
        h.lose(p)
        h.run(4 * 3600 - 60, 5000)
        self.assertTrue(h.view().sleeper)
        h.run(120)
        self.assertFalse(h.view().sleeper)


class HandTest(unittest.TestCase):
    def lit(self, at="19:00", where="desk", **more):
        h = House(at=at, **{"standby": False, **more})
        p = h.come(where)
        h.run(120)
        h.clear()
        return h, p

    def test_16_dark_and_staying(self):
        h, p = self.lit()
        h.press("sconce", False)
        h.press("cornice", False)
        h.run(3 * 3600, 2000)
        self.assertEqual(h.rules(), [])
        self.assertTrue(h.view().quiet)
        h.move(p, "floor")
        h.run(30)
        h.move(p, "desk")
        h.run(600)
        self.assertEqual(h.rules(), [])

    def test_quiet_ends_at_the_desk_only_on_a_new_day(self):
        h, p = self.lit(at="04:30")
        h.press("cornice", False)
        h.until("04:58")
        self.assertTrue(h.view().quiet)
        h.until("05:01")
        self.assertFalse(h.view().quiet)
        self.assertEqual(h.rules(), [])                        # the hold stays

    def test_17_switched_off_and_left(self):
        h, p = self.lit(where="floor")
        self.assertEqual(h.lamps["sconce"][0], True)
        h.press("sconce", False)
        h.run(3)
        h.go(p)
        h.run(300)
        h.come()
        h.run(1)
        self.assertEqual(h.rules(), ["S4"])

    def test_17_all_lamps_one_after_the_other_and_left(self):
        h, p = self.lit()
        h.press("cornice", False)
        h.run(5)
        h.press("sconce", False)
        h.move(p, "floor")
        h.go(p)
        h.run(300)
        h.come("desk")
        h.run(60)
        self.assertEqual(h.rules(), ["S4", "C6"])

    def test_17_only_the_sconce(self):
        h, p = self.lit()
        h.press("sconce", False)
        h.run(120)
        h.move(p, "floor")
        h.go(p)
        h.run(300)
        q = h.come()
        h.run(60)
        self.assertEqual(h.rules(), [])
        h.go(q)
        h.run(1000)
        h.come()
        h.run(1)
        self.assertEqual(h.rules(), ["C2", "S4"])

    def test_back_within_the_minute_is_staying(self):
        h, p = self.lit(where="floor")
        h.press("sconce", False)
        h.go(p)
        h.run(40)
        h.come()
        h.run(60)
        self.assertEqual(h.rules(), [])
        self.assertTrue(h.view().quiet)

    def test_18_the_habit_at_the_switch(self):
        h = House(standby=False)
        h.come()
        h.run(2)
        h.press("sconce", False)
        self.assertIsNone(h.core.lamps["sconce"].hold)
        h.run(60)
        self.assertEqual((h.rules(), h.view().quiet, h.core.wish), (["S4"], False, None))
        h.press("sconce", True)
        self.assertIsNotNone(h.core.lamps["sconce"].hold)
        h.run(600)
        self.assertEqual((h.rules(), h.lamps["sconce"][0]), (["S4"], True))
        h = House(standby=False)                               # on again within the 10 s in which a state could be the app's
        h.come()
        h.run(2)
        h.press("sconce", False)
        h.run(1)
        h.press("sconce", True)
        self.assertIsNotNone(h.core.lamps["sconce"].hold)
        h = House(standby=False)                               # after 5 s it is a wish
        h.come()
        h.run(7)
        h.press("sconce", False)
        self.assertIsNotNone(h.core.lamps["sconce"].hold)
        self.assertIsNotNone(h.core.wish)

    def test_19_a_held_lamp_is_left_alone(self):
        h, p = self.lit()
        h.press("cornice", True, 50)
        h.press("ceiling", True)
        h.move(p, "bed")
        h.run(1200)
        h.move(p, "desk")
        h.run(1200)
        self.assertEqual(h.rules(), [])
        h.go(p)
        h.run(14 * 60)
        self.assertEqual(h.rules(), [])
        h.run(100)
        self.assertEqual(sorted(h.rules()), ["C2", "K1", "S2"])
        self.assertTrue(all(not c.on for c in h.commands))
        self.assertTrue(all(x.hold is None for x in h.core.lamps.values()))

    def test_20_from_the_phone_in_an_empty_room(self):
        h = House(standby=False)
        h.run(1200)
        h.press("ceiling", True, ctx=R.Ctx("x", "", "user1"))
        self.assertEqual(h.lines("change")[0].origin, "ha_user")
        h.run(14 * 60 + 50)
        self.assertEqual(h.rules(), [])
        h.run(20)
        self.assertEqual(h.rules(), ["K1"])

    def test_auto(self):
        h, p = self.lit()
        h.press("cornice", False)
        h.press("sconce", False)
        h.run(100)
        self.assertTrue(h.view().quiet)
        h.do(h.core.release("cornice", h.now))
        h.run(5)
        self.assertEqual(h.rules(), ["C6"])
        self.assertIsNotNone(h.core.lamps["sconce"].hold)
        h.do(h.core.release(None, h.now))
        self.assertIsNone(h.core.lamps["sconce"].hold)
        self.assertEqual(h.rules(), ["C6"])

    def test_23_wave_and_voice(self):
        for kind in ("wave", "voice", "panel", "wall"):
            h, p = self.lit()
            h.press("cornice", True, 40, label=kind)
            v = h.view().lamps[2]
            self.assertTrue(v.held and v.held_why, kind)
            self.assertEqual((h.lines("change")[-1].origin, h.lines("change")[-1].level), (kind, 40))

    def test_a_hand_stops_the_fade(self):
        h = House(standby=False)
        h.come("desk")
        h.run(28)
        self.assertTrue(10 < h.level() < 90)
        h.press("cornice", False)
        self.assertEqual([x.role for x in h.halts], ["cornice"])
        h.run(300)
        self.assertEqual((h.level(), h.rules()), (0, ["S4", "C6"]))


class StandbyTest(unittest.TestCase):
    def test_21_an_evening(self):
        h = House(at="18:00")
        self.assertEqual(h.commands, [])
        h.run(600)
        self.assertEqual([(c.rule, c.level) for c in h.commands], [("C11", 2)])
        self.assertEqual(h.view().lamps[2].kind, "standby")
        h.clear()
        h.come("floor")
        self.assertEqual(h.rules(), ["S4"])
        h.people[0].at = "desk"
        h.run(60)
        self.assertEqual(h.rules(), ["S4", "C6"])
        h.go(h.people[0])
        h.run(17 * 60)
        self.assertEqual(h.rules(), ["S4", "C6", "C2", "S2"])
        self.assertEqual(h.level(), 2)
        h.until("22:59", 5000)
        self.assertEqual(len(h.commands), 4)
        h.run(90)
        self.assertEqual(h.rules()[-1], "C10")
        h.run(60)
        self.assertEqual(h.level(), 0)
        h.run(8 * 3600, 5000)
        self.assertEqual(len(h.commands), 5)                   # dark at 06:30, and nobody there

    def test_21_somebody_is_there_at_eleven(self):
        h = House(at="22:00")
        h.run(900)
        h.come("floor")
        h.clear()
        h.until("23:30")
        self.assertEqual((h.rules(), h.level()), ([], 2))

    def test_21_not_after_going_to_bed(self):
        h = House(at="21:00")
        p = h.come("bed")
        h.run(300)
        p.at = "floor"
        h.run(10)
        h.go(p)
        h.clear()
        h.run(3600, 2000)
        self.assertNotIn("C11", h.rules())
        self.assertEqual(h.level(), 0)

    def test_21_not_after_it_was_switched_off(self):
        h = House(at="18:00")
        h.run(1200)
        self.assertEqual(h.level(), 2)
        h.press("cornice", False, ctx=R.Ctx("x", "", "user1"))
        self.assertIsNone(h.core.lamps["cornice"].hold)
        h.clear()
        h.run(2 * 3600, 2000)
        self.assertEqual(h.rules(), [])
        h.run(24 * 3600, 5000)
        self.assertIn("C11", h.rules())                        # the next day

    def test_not_before_noon_not_in_the_light_and_not_when_unwanted(self):
        for more in ({"at": "06:30"}, {"outside": 100}, {"standby": False}):
            h = House(**{"at": "18:00", **more})
            h.run(3600, 2000)
            self.assertEqual(h.rules(), [], more)

    def test_its_own_light_does_not_count(self):
        h = House(at="18:00", outside=19.4)                    # 19 lx, with it 20
        h.run(1200)
        self.assertEqual(h.level(), 2)
        self.assertEqual(h.told_lux, 20)
        self.assertTrue(h.view().dark)


class AlarmTest(unittest.TestCase):
    def test_22_the_light_alarm(self):
        for dismissed_by in ("alarm", None):
            h = House(at="23:30")
            p = h.come("bed")
            h.until("07:20", 2000)
            self.assertTrue(h.view().sleeper)
            h.clear()
            h.wake_up_light()
            h.run(120)
            self.assertEqual((h.rules(), h.level()), ([], 100))
            self.assertEqual({x.origin for x in h.lines("change")}, {"alarm"})
            self.assertTrue(h.view().sleeper)
            h.lose(p)
            h.run(16 * 60)
            self.assertEqual(h.rules(), [])                    # an empty-looking room does not switch it off
            h.find(p, "bed")
            h.press("cornice", False, label=dismissed_by, label_ms=300)
            h.run(90)
            self.assertEqual(h.core.lamps["cornice"].hold is None, True)     # by the label, or by lights out in bed
            h.clear()
            p.at = "floor"
            h.run(3)
            self.assertEqual([(c.rule, c.level) for c in h.commands], [("C7", 3)])

    def test_the_alarm_is_over_after_an_hour(self):
        h = House(at="07:00", standby=False)
        h.wake_up_light()
        h.run(3500, 2000)
        self.assertEqual(h.rules(), [])
        h.run(300)
        self.assertEqual(h.rules(), ["C2"])

    def test_alarm_off_keeps_no_wish(self):
        h = House(at="07:00", standby=False)
        h.come("floor")
        h.run(60)
        h.press("cornice", True, 50, label="alarm")
        h.run(10)
        h.press("cornice", False, label="alarm")
        self.assertEqual((h.core.wish, h.view().quiet, h.core.lamps["cornice"].hold, h.core.lamps["cornice"].alarm), (None, False, None, None))


class OriginTest(unittest.TestCase):
    def house(self, **more):
        h = House(at="12:00", outside=100, standby=False, **more)
        h.come("floor")
        h.run(60)
        h.clear()
        return h

    def last(self, h):
        x = [x for x in h.log if x.kind in ("change", "conflict")][-1]
        return x.origin, x.name

    def test_24_a_late_label(self):
        h = House(standby=False)
        h.come("floor")
        h.run(30)
        h.press("cornice", True, 30)
        h.run(1)
        h.clear()
        h.label("cornice", "alarm")
        x, = h.lines("change")
        self.assertEqual((x.origin, x.fixes is not None), ("alarm", True))
        self.assertIsNotNone(h.core.lamps["cornice"].alarm)
        h.run(300)
        h.clear()
        h.press("sconce", False)
        h.press("cornice", False, label="alarm", label_ms=1000)
        self.assertIsNotNone(h.core.wish)
        h.run(2)
        self.assertEqual((h.core.wish, h.core.lamps["cornice"].hold), (None, None))
        h.press("ceiling", True, label="wall", label_ms=1600)
        h.clear()
        h.run(3)
        self.assertEqual(h.lines("change"), [])                # too late
        h.label("ceiling", "wave")                             # a label without a change
        h.run(5)
        self.assertEqual(h.lines("change"), [])

    def test_24_a_late_label_gives_a_sleeper_back(self):
        h = House(at="23:30")
        h.come("bed")
        h.run(600)
        self.assertTrue(h.view().sleeper and h.view().quiet)
        h.press("cornice", True, 10, label="alarm", label_ms=800)
        self.assertFalse(h.view().sleeper)
        h.run(1)
        self.assertTrue(h.view().sleeper and h.view().quiet)

    def test_25_an_automation(self):
        h = House(standby=False)
        p = h.come("floor")
        h.run(30)
        h.clear()
        ctx = R.Ctx("run1", "", "")
        h.mark("automation", "Evening light", ctx)
        h.press("sconce", False, ctx=R.Ctx("c9", "run1", ""))
        lamp = h.core.lamps["sconce"]
        self.assertEqual((lamp.hold, lamp.rest is not None, self.last(h)), (None, True, ("automation", "Evening light")))
        self.assertEqual([p[:2] for p in h.view().problems], [("conflict-sconce", "Sconce: also switched by the automation Evening light.")])
        h.run(20)
        h.go(p)
        h.run(5)
        self.assertIsNotNone(lamp.rest)
        h.run(20)
        self.assertIsNone(lamp.rest)                           # everybody has left
        h.come()
        h.run(1)
        self.assertEqual(h.rules(), ["S4"])
        h.press("sconce", False, ctx=R.Ctx("c10", "run1", ""))           # against a fresh command
        self.assertIsNotNone(lamp.hold)

    def test_25_the_rest_is_over_after_ten_minutes(self):
        h = House(standby=False)
        h.come("desk")
        h.run(100)
        h.press("cornice", False, ctx=R.Ctx("c9", "p", ""))
        h.clear()
        h.run(595)
        self.assertEqual(h.rules(), [])
        h.run(10)
        self.assertEqual(h.rules(), ["C6"])
        h.run(24 * 3600, 5000)
        self.assertEqual(h.view().problems, ())

    def test_26_every_origin_and_its_neighbour(self):
        C = R.Ctx
        h = self.house()
        h.mark("automation", "Morning", C("a1"))
        h.mark("script", "Movie", C("s1", "x"))
        cases = [
            (dict(ctx=C("a1")), ("automation", "Morning")), (dict(ctx=C("k", "s1")), ("automation", "Movie")),
            (dict(ctx=C("k", "p9")), ("automation", "")), (dict(ctx=C("k", "p9", "u")), ("ha_user", "")),
            (dict(ctx=C("k", "", "u")), ("ha_user", "")), (dict(ctx=C("k")), ("unknown", "")),
            (dict(ctx=C("a1"), label="wall"), ("wall", "")), (dict(ctx=C("a1"), label="wave"), ("automation", "Morning")),
            (dict(ctx=C("k", "", "u"), label="wall"), ("wall", "")), (dict(ctx=C("k", "", "u"), label="voice"), ("ha_user", "")),
            (dict(label="voice"), ("voice", "")), (dict(label="panel"), ("panel", ""))]
        for more, want in cases:
            h.press("ceiling", **more)
            self.assertEqual(self.last(h), want, more)
            h.run(15)
        h.mark("zone_list", roles=("ceiling",))
        h.press("sconce")
        self.assertEqual(self.last(h)[0], "unknown")
        h.press("ceiling")
        self.assertEqual(self.last(h)[0], "zone_list")
        h.run(11)
        h.press("ceiling")
        self.assertEqual(self.last(h)[0], "unknown")
        h.run(5)
        h.label("ceiling", "wall")
        h.run(2)
        h.press("ceiling")
        self.assertEqual(self.last(h)[0], "unknown")           # the label was 2 s earlier

    def test_26_the_apps_own_states(self):
        h = House(standby=False)
        h.come("desk")
        h.run(120)
        self.assertEqual([x for x in h.log if x.kind == "change"], [])
        self.assertEqual(h.core.origins.own_user, "supervisor")
        h.press("sconce", False, ctx=R.Ctx("k", "", "supervisor"))       # its user, but not its command
        self.assertEqual(self.last(h), ("unknown", ""))

    def test_a_level_outside_the_way_is_no_step_of_the_fade(self):
        h = House(standby=False)
        p = h.come("desk")
        h.run(100)
        h.move(p, "bed")
        h.run(190)
        self.assertEqual(h.rules()[-1], "C8")
        self.assertLess(h.level(), 100)
        h.press("cornice", True, 10)
        self.assertIsNotNone(h.core.lamps["cornice"].hold)

    def test_small_steps_by_hand_add_up(self):
        h = House(standby=False)
        h.press("cornice", True, 50)
        h.run(200)
        h.do(h.core.release(None, h.now))
        for k in range(1, 5):
            h.press("cornice", True, 50 + 0.4 * k)
        self.assertIsNotNone(h.core.lamps["cornice"].hold)


class SensorTest(unittest.TestCase):
    def test_27_the_radar_is_switched_off(self):
        h = House(standby=False)
        h.come("desk")
        h.run(120)
        h.press("ceiling", True)
        h.clear()
        h.sensors = "off"
        h.run(3590, 2000)
        self.assertEqual(h.rules(), [])
        h.run(20)
        self.assertEqual(sorted(h.rules()), ["C1", "S1"])
        self.assertTrue(h.lamps["ceiling"][0])
        self.assertLess(h.core.pres.unseen, 5000)

    def test_27_a_fault_changes_nothing(self):
        h = House(standby=False)
        h.come("desk")
        h.run(120)
        h.clear()
        h.sensors = "fault"
        h.run(3 * 3600, 5000)
        self.assertEqual(h.rules(), [])
        self.assertEqual([p[0] for p in h.view().problems], ["radar"])
        self.assertEqual(h.view().place, "unknown")
        h.people = []
        h.sensors = "live"
        h.run(14 * 60)
        self.assertEqual(h.rules(), [])
        h.run(120)
        self.assertEqual(sorted(h.rules()), ["C2", "S2"])

    def test_a_long_fault_forgets_who_sat_at_the_desk(self):
        for secs, rules in ((600, ["C6"]), (1000, [])):
            h = House(standby=False)
            p = h.come("desk")
            h.run(60)
            h.sensors = "fault"
            h.run(secs)
            p.at = "floor"
            h.press("cornice", False)
            h.core.release("cornice", h.now)
            h.clear()
            h.sensors = "live"
            h.run(4)
            self.assertEqual(h.rules(), rules)

    def test_an_uncertain_arrival(self):
        h = House(standby=False)
        p = h.come("floor")
        h.run(5)
        h.sensors = "fault"
        h.run(1000)
        h.press("sconce", False)
        h.core.release(None, h.now)
        h.run(60)
        h.clear()
        h.sensors = "live"
        h.run(3)
        self.assertEqual(h.rules(), ["C4"])
        self.assertIsNotNone(p)

    def test_29_the_light_sensor(self):
        h = House(at="12:00", outside=100)
        v = h.view()
        self.assertEqual((v.light_from, v.light_why, v.dark, v.lux), ("sensor", "", False, 100.0))
        h.sensor = False
        h.run(6 * 3600, 5000)
        self.assertEqual(h.view().light_from, "sensor")        # an old value is no fault
        h.do(h.core.on_light(R.LightReading(None), h.now))
        h.run(590)
        self.assertEqual(h.view().light_from, "sensor")
        h.run(20)
        v = h.view()
        self.assertEqual((v.light_from, v.dark, [p[0] for p in v.problems]), ("sun", True, ["light_sensor"]))
        for elevation, dark in ((4.0, True), (7.0, False), (4.0, False), (2.0, True)):
            h.do(h.core.on_light(R.SunReading(elevation), h.now))
            self.assertEqual(h.view().dark, dark)
        h.do(h.core.on_light(R.SunReading(None), h.now))
        v = h.view()
        self.assertEqual((v.light_from, v.dark, [p[0] for p in v.problems]), ("none", None, ["light_sensor", "no_sun"]))
        h.come()
        h.run(60)
        self.assertEqual(h.rules(), [])
        h.do(h.core.on_light(R.LightReading(0.0), h.now))
        self.assertEqual(h.view().light_from, "none")
        h.do(h.core.on_light(R.LightReading(7.0), h.now))
        self.assertEqual(h.view().light_from, "sensor")

    def test_29_always_zero(self):
        for elevation, want in ((30.0, "sun"), (8.0, "sensor")):
            h = House(at="12:00", outside=0, standby=False)
            h.do(h.core.on_light(R.SunReading(elevation), h.now))
            h.run(23 * 3600, 20000)
            self.assertEqual(h.view().light_from, "sensor")
            h.run(3600, 20000)
            self.assertEqual(h.view().light_from, want)

    def test_29_no_sensor_chosen(self):
        h = House(light_entity=None, sensor=False)
        v = h.view()
        self.assertEqual((v.light_from, v.problems, v.dark), ("sun", (), True))
        h.come()
        self.assertEqual(h.rules(), ["S4"])


class LampTest(unittest.TestCase):
    def test_30_it_does_not_obey(self):
        h = House(standby=False)
        h.obey["sconce"] = False
        p = h.come("floor")
        h.run(9)
        self.assertEqual(h.rules(), ["S4"])
        h.run(3)
        self.assertEqual(h.rules(), ["S4", "S4"])
        self.assertNotEqual(h.commands[0].id, h.commands[1].id)
        h.run(10)
        self.assertEqual([x[0] for x in h.view().problems], ["lamp-sconce"])
        h.run(300)
        self.assertEqual(h.rules(), ["S4", "S4"])
        p.at = "desk"
        h.run(60)
        self.assertEqual(h.rules()[2:], ["C6"])                # the others go on

        def again(gone=30):
            p.at = "floor"
            h.run(2)
            h.clear()
            h.go(p)
            h.run(gone)
            h.people.append(p)
            h.run(30)
            return h.rules().count("S4")
        h.press("cornice", False)
        h.run(100)
        self.assertEqual(again(130), 2)                        # 1 minute is over; he had switched the last lamp off
        h.run(60)
        self.assertEqual(again(), 0)                           # now 5 minutes
        h.run(200)
        h.obey["sconce"] = True
        self.assertEqual(again(), 1)
        self.assertEqual([x[0] for x in h.view().problems], [])
        self.assertEqual(h.core.lamps["sconce"].fails, 0)

    def test_30_refused_at_once(self):
        h = House(standby=False)
        h.obey["sconce"] = False
        h.come()
        h.do(h.core.on_result(R.Result(999, False, "other"), h.now))
        h.do(h.core.on_result(R.Result(h.commands[0].id, True), h.now))
        self.assertEqual(h.view().problems, ())
        h.do(h.core.on_result(R.Result(h.commands[0].id, False, "Home Assistant refused it."), h.now))
        self.assertEqual([x[2] for x in h.view().problems], ["Home Assistant refused it."])
        h.run(120)
        self.assertEqual(h.rules(), ["S4"])

    def test_a_lamp_that_is_away_and_comes_back(self):
        h = House(standby=False)
        h.come("desk")
        h.run(120)
        h.press("sconce", False)
        h.clear()
        for r in ("sconce", "cornice"):
            h.avail[r] = False
            h.tell(r)
        self.assertEqual([x[0] for x in h.view().problems], ["lamp-sconce", "lamp-cornice"])
        h.run(30)
        for r in ("sconce", "cornice"):
            h.avail[r] = True
            h.tell(r)
        self.assertIsNotNone(h.core.lamps["sconce"].hold)
        self.assertEqual(h.core.lamps["cornice"].kind, "work")
        h.avail["cornice"] = False
        h.tell("cornice")
        h.avail["cornice"], h.lamps["cornice"] = True, [True, 20.0]
        h.tell("cornice")
        self.assertEqual((h.core.lamps["cornice"].kind, h.core.lamps["cornice"].hold), (None, None))
        self.assertEqual(h.lines("change"), [])
        self.assertEqual(h.rules(), [])


class ModeTest(unittest.TestCase):
    def test_nothing_before_configure(self):
        n = R.Now(1, 1, 1, 1)
        core = RoomLight(None, n)
        for name, arg in (("on_sights", ()), ("on_lamp", R.LampState("sconce", True)), ("on_light", R.LightReading(1.0)), ("on_mark", R.HaMark("back")),
                          ("on_label", R.LabelSeen("sconce", "wall")), ("on_result", R.Result(1, False)), ("tick", "live"), ("release", None)):
            self.assertEqual(getattr(core, name)(arg, n), ())
        self.assertEqual(core.configure(R.RoomSettings(), R.Areas(), "off", n), ())
        self.assertEqual(len(core.view(n).lamps), 3)
        self.assertIsInstance(core.export(n), dict)

    def test_show_sends_nothing_and_says_what_it_would_do(self):
        h = House(at="18:00", active="show")
        h.run(600)
        p = h.come("desk")
        h.run(300)
        self.assertEqual((h.commands, h.halts), ([], []))
        self.assertEqual([x.rule for x in h.lines("switch")], ["C11", "S4", "C6"])
        v = h.view()
        self.assertEqual([(x.on, x.would, x.level) for x in v.lamps], [(False, False, None), (True, True, None), (True, True, 100)])
        self.assertIn("would be at 100 %", v.now)
        h.press("cornice", True, 55)
        self.assertEqual([(x.on, x.would, x.level, x.held) for x in h.view().lamps][2], (True, False, 55, True))
        h.mark("automation", "A", R.Ctx("a"))
        h.press("ceiling", True, ctx=R.Ctx("a"))
        self.assertIsNone(h.core.lamps["ceiling"].rest)
        self.assertIsNotNone(p)

    def test_show_and_control_decide_the_same(self):
        logs = []
        for active in ("show", "control"):
            h = House(at="17:30", active=active)
            p = h.come("desk")
            h.run(1200)
            h.move(p, "bed")
            h.run(600)
            h.move(p, "floor")
            h.go(p)
            h.run(2400)
            h.come("floor")
            h.run(60)
            logs.append([(x.ms, x.rule, x.role, x.on, x.level) for x in h.lines("switch")])
        self.assertEqual(logs[0], logs[1])
        self.assertGreaterEqual(len(logs[0]), 6)

    def test_pause(self):
        h = House(standby=False)
        p = h.come("desk")
        h.run(30)
        h.clear()
        h.set_active("paused")
        self.assertEqual([x.role for x in h.halts], ["cornice"])
        h.run(3600, 2000)
        h.go(p)
        h.run(600)
        self.assertEqual(h.commands, [])
        h.set_active("control")
        h.run(5)
        self.assertEqual(h.rules(), ["C6"])                    # the fade that the pause had stopped; he still counts as sitting there
        h.run(1000)
        self.assertEqual(sorted(h.rules()), ["C2", "C6", "S2"])

    def test_off_forgets(self):
        h = House()
        h.come("desk")
        h.run(30)
        h.press("ceiling", True)
        h.clear()
        h.set_active("off")
        self.assertEqual([x.role for x in h.halts], ["cornice"])
        h.run(1200)
        self.assertEqual((h.commands, h.log), ([], []))
        self.assertEqual(h.core.export(h.now)["lamps"], {})

    def test_from_show_to_control_nothing_is_taken_for_lit(self):
        h = House(active="show", standby=False)
        h.come("desk")
        h.run(120)
        h.set_active("control")
        h.run(5)
        self.assertEqual(h.rules(), ["C6"])                    # the sconce is for an arrival
        self.assertEqual([x.would for x in h.view().lamps], [False] * 3)

    def test_another_lamp_is_chosen(self):
        h = House(standby=False)
        h.come("desk")
        h.run(120)
        h.press("sconce", False)
        h.settings = settings(sconce=R.LampCfg("switch.other"), standby=False)
        h.set_active("control")
        self.assertIsNone(h.core.lamps["sconce"].hold)
        self.assertFalse(h.core.lamps["sconce"].avail)
        self.assertEqual(h.core.lamps["cornice"].kind, "work")

    def test_nothing_while_home_assistant_is_away(self):
        h = House(standby=False)
        h.mark("lost")
        h.come("desk")
        h.run(40)
        self.assertEqual(h.rules(), [])
        h.mark("back")
        h.run(1)
        self.assertEqual(h.rules(), ["C6"])

    def test_a_command_confirmed_only_after_a_gap(self):
        h = House(standby=False)
        p = h.come("floor")
        h.mark("lost")
        h.gen["sconce"] += 1
        h.lamps["sconce"][0] = True
        h.run(40)
        h.tell("sconce", resync=True)
        h.mark("back")
        self.assertEqual((h.core.lamps["sconce"].kind, h.core.lamps["sconce"].hold), ("arrival", None))
        self.assertIsNotNone(p)


class RestartTest(unittest.TestCase):
    """T28: the app starts again in every state of 7.2."""

    def kept(self, h, down=5):
        before = h.view()
        h.restart(down)
        h.run(2)
        after = h.view()
        for name in ("sleeper", "quiet", "empty"):
            self.assertEqual(getattr(before, name), getattr(after, name), name)
        self.assertEqual([(x.kind, x.held, x.on, x.level) for x in before.lamps], [(x.kind, x.held, x.on, x.level) for x in after.lamps])
        return before

    def test_empty_with_a_standby_light(self):
        h = House(at="18:00")
        h.run(600)
        h.clear()
        self.kept(h, 30)
        h.run(600)
        self.assertEqual(h.commands, [])
        h.come()
        self.assertEqual(h.rules(), ["S4"])                    # it had been empty: a certain arrival
        h = House(at="18:00")
        h.run(600)
        h.restart(3600)                                        # nobody watched for an hour, but it had been empty before
        h.run(2)
        h.clear()
        h.come()
        self.assertEqual(h.rules(), ["S4"])

    def test_at_the_desk(self):
        h = House(standby=False)
        h.come("desk")
        h.run(120)
        h.clear()
        self.assertEqual(self.kept(h).lamps[2].kind, "work")
        h.run(120)
        self.assertEqual(h.commands, [])

    def test_a_long_stop_makes_the_next_sighting_uncertain(self):
        for down, rules in ((60, []), (1200, ["C4"])):
            h = House(standby=False)
            p = h.come("floor")
            h.run(30)
            h.press("sconce", False)
            h.run(30)
            h.do(h.core.release(None, h.now))
            h.clear()
            h.restart(down)
            h.run(5)
            self.assertEqual(h.rules(), rules, down)
            self.assertIsNotNone(p)

    def test_asleep_and_quiet(self):
        h = House(at="22:30")
        p = h.come("bed")
        h.run(900)
        self.assertTrue(self.kept(h).quiet)
        h.until("03:00", 2000)
        h.clear()
        p.at = "floor"
        h.run(4)
        self.assertEqual(h.rules(), ["C4"] if h.core.pres.arrival_mono else ["C7"])

    def test_a_hold_and_its_age(self):
        h = House(standby=False)
        p = h.come("desk")
        h.run(60)
        h.press("cornice", True, 50)
        h.go(p)
        h.run(60)
        h.clear()
        self.kept(h, 600)
        h.run(13 * 60)
        self.assertEqual(h.rules(), [])                        # the time without the app is no time in which nobody was seen
        self.assertTrue(h.view().lamps[2].held)
        h.run(180)
        self.assertEqual(sorted(h.rules()), ["C2", "S2"])

    def test_a_wish_and_an_alarm(self):
        h = House(standby=False)
        p = h.come("floor")
        h.run(60)
        h.press("sconce", False)
        h.run(5)
        h.restart(5)
        h.run(130)
        self.assertTrue(h.view().quiet)
        h.wake_up_light()
        h.run(100)
        h.restart(5)
        self.assertIsNotNone(h.core.lamps["cornice"].alarm)
        self.assertIsNotNone(p)

    def test_a_lamp_switched_meanwhile(self):
        h = House(standby=False)
        h.come("desk")
        h.run(120)
        state = h.core.export(h.now)
        h.lamps["cornice"] = [True, 40.0]
        h.clear()
        h.core = RoomLight(state, h.now)
        h.open()
        lamp = h.core.lamps["cornice"]
        self.assertEqual((lamp.kind, lamp.hold, lamp.rest is not None), (None, None, True))
        self.assertEqual(h.lines("change"), [])

    def test_the_two_minutes_after_a_start_of_home_assistant(self):
        h = House(standby=False)
        h.come("desk")
        h.run(120)
        h.ha_restart()
        h.run(60)
        h.press("cornice", False)
        lamp = h.core.lamps["cornice"]
        self.assertEqual((lamp.hold, lamp.kind, lamp.rest is not None, h.core.wish), (None, None, True, None))
        h.run(65)
        h.press("sconce", False)
        self.assertIsNotNone(h.core.lamps["sconce"].hold)

    def test_an_own_command_within_these_two_minutes(self):
        h = House(standby=False)
        h.ha_restart()
        h.come("desk")
        h.run(60)
        self.assertEqual([x.kind for x in h.core.lamps.values()], [None, "arrival", "work"])
        self.assertTrue(all(x.rest is None for x in h.core.lamps.values()))

    def test_a_broken_file(self):
        h = House(at="22:30")
        h.come("bed")
        h.run(600)
        h.press("sconce", True)
        good = h.core.export(h.now)
        for bad in (None, 5, "x", [], {}, {"a": 1}, {"lamps": 5}, {"lamps": {"sconce": 3}}):
            core = RoomLight(bad, h.now)
            core.configure(h.settings, AREAS, "control", h.now)
            v = core.view(h.now)
            self.assertEqual((v.sleeper, v.quiet, v.empty, [x.held for x in v.lamps]), (False, False, False, [False] * 3))
        for key in good:
            for bad in (None, "x", -1, 10 ** 30, 1.5, [], {}, True):
                core = RoomLight({**good, key: bad}, h.now)
                core.configure(h.settings, AREAS, "control", h.now)
                core.tick("live", h.now)
                core.view(h.now)
        row = good["lamps"]["sconce"]
        for key in row:
            for bad in (None, "x", -1, 10 ** 30, [], {}, {"age": 1}, {"age": "x", "origin": "wall"}, float("nan")):
                core = RoomLight({**good, "lamps": {"sconce": {**row, key: bad}}}, h.now)
                core.configure(h.settings, AREAS, "control", h.now)
                core.tick("live", h.now)
                core.view(h.now)

    def test_the_state_waits_for_the_settings(self):
        h = House(at="22:30")
        h.come("bed")
        h.run(600)
        state = h.core.export(h.now)
        core = RoomLight(state, h.now)
        core.configure(R.RoomSettings(), R.Areas(), "off", h.now)
        self.assertEqual(core.export(h.now), state)
        core.configure(h.settings, R.Areas(), "waiting", h.now)          # the map comes a moment later
        core.configure(h.settings, AREAS, "control", h.now)
        self.assertTrue(core.view(h.now).sleeper)

    def test_saves(self):
        h = House(at="22:30", standby=False)
        p = h.come("desk")
        h.run(60)
        n = h.saves
        h.run(600)
        self.assertEqual(h.saves, n)
        for fn in (lambda: h.press("cornice", False), lambda: (h.move(p, "bed"), h.run(300)), lambda: h.do(h.core.release(None, h.now))):
            n = h.saves
            fn()
            self.assertGreater(h.saves, n)


class Waits(unittest.TestCase):
    def wait(self, h, cond, secs=4000):
        for _ in range(secs):
            if cond():
                return
            h.run(1)
        self.fail("it does not happen; last commands %s" % h.rules()[-4:])


class LostInBedTest(unittest.TestCase):
    """The radar loses somebody who lies still before he counts as settled there."""

    def test_lost_after_the_last_lamp_was_switched_off(self):
        for secs in (30, 100, 170):
            h = House(at="22:00")
            p = h.come()
            h.run(20)
            h.move(p, "bed")
            h.run(20)
            h.press("sconce", False)
            h.run(secs - 20)
            h.lose(p)
            h.until("22:40", 2000)
            v = h.view()
            self.assertEqual((h.rules(), h.level(), v.sleeper, v.quiet, v.empty), (["S4"], 0, True, True, True), secs)
            self.assertIsNone(h.core.lamps["sconce"].hold)
            h.come()                                           # somebody else
            h.run(20)
            self.assertEqual(h.rules(), ["S4", "C4"], secs)

    def test_lost_while_a_lamp_is_lit(self):
        for secs in (30, 100, 170):
            h = House(at="21:00")
            p = h.come()
            h.run(20)
            h.move(p, "bed")
            h.run(secs)
            h.lose(p)
            h.run(1500)
            self.assertEqual((h.rules(), h.view().sleeper), (["S4", "S2"], True), secs)

    def test_the_same_over_a_restart(self):
        h = House(at="21:00")
        p = h.come()
        h.run(20)
        h.move(p, "bed")
        h.run(60)
        h.lose(p)
        h.run(60)
        h.restart(5)
        h.run(1500)
        self.assertEqual((h.rules(), h.view().sleeper), (["S4", "S2"], True))

    def test_only_past_the_bed(self):
        h = House(at="19:00")
        p = h.come()
        h.run(60)
        h.move(p, "bed")
        h.run(4)
        h.go(p)
        h.run(1000)
        self.assertEqual((h.rules(), h.view().sleeper), (["S4", "S2", "C11"], False))
        h.come()
        self.assertEqual(h.rules()[-1], "S4")

    def test_by_day_nobody_is_taken_to_sleep(self):
        h = House(at="12:00", outside=300)
        p = h.come()
        h.move(p, "bed")
        h.run(100)
        h.lose(p)
        h.run(1000)
        self.assertTrue(h.view().empty)
        self.assertFalse(h.view().sleeper)

    def partner(self, lamp, on_s, at="floor"):
        h = House(at="21:00")
        p = h.come()
        h.run(20)
        h.move(p, "bed")
        h.press("sconce", False)
        h.run(400)
        h.lose(p)
        h.until("21:40")
        q = h.come()
        h.run(5)
        h.press(lamp, True)
        self.assertFalse(h.view().sleeper)
        if at != "floor":
            h.find(p, "bed")
            h.run(5)
            p.at = "floor"
            h.run(5)
        h.run(on_s)
        h.press(lamp, False)
        h.run(5)
        h.go(q)
        if at != "floor":
            h.go(p)
        h.run(400)
        h.clear()
        h.come()
        return h

    def test_a_lamp_on_and_off_does_not_wake_him(self):
        for lamp in ("ceiling", "sconce"):
            h = self.partner(lamp, 40)
            self.assertEqual((h.rules(), h.view().sleeper), (["C4"], True), lamp)

    def test_a_lamp_for_long_or_somebody_who_got_up(self):
        for more in ((700,), (40, "bed")):
            h = self.partner("ceiling", *more)
            self.assertEqual((h.rules(), h.view().sleeper), (["S4"], False), more)


class DarkWishTest(unittest.TestCase):
    """Who switched the last lamp off: has he left, or does he sit still?"""

    def lit(self):
        h = House(at="20:00", standby=False)
        p = h.come()
        h.run(300)
        h.clear()
        return h, p

    def test_left_some_time_after_the_switch(self):
        for secs in (3, 10, 25, 50):
            h, p = self.lit()
            h.press("sconce", False)
            h.run(secs)
            h.go(p)
            h.run(240)
            self.assertFalse(h.view().quiet)
            h.come()
            self.assertEqual(h.rules(), ["S4"], secs)

    def test_left_after_he_had_stayed(self):
        h, p = self.lit()
        h.press("sconce", False)
        h.run(90)
        h.go(p)
        h.run(240)
        h.come()
        h.run(20)
        self.assertEqual(h.rules(), [])                        # the hold stays until the room has been empty

    def test_lost_for_a_minute_and_a_half(self):
        for before, lost in ((5, 70), (5, 90), (120, 20), (120, 90)):
            h, p = self.lit()
            h.press("sconce", False)
            h.run(before)
            h.lose(p)
            h.run(lost)
            h.find(p)
            h.run(20)
            self.assertEqual(h.rules(), [], (before, lost))
            self.assertTrue(h.core.lamps["sconce"].hold and h.view().quiet)

    def test_the_ceiling_light_was_the_last(self):
        h = House(at="20:00", standby=False)
        h.press("ceiling", True)
        p = h.come()
        h.run(300)
        h.press("ceiling", False)
        h.run(120)
        h.lose(p)
        h.run(20)
        h.find(p)
        h.run(5)
        self.assertEqual(h.rules(), [])

    def test_a_restart_in_between(self):
        h, p = self.lit()
        h.press("sconce", False)
        h.run(25)
        h.go(p)
        h.run(60)
        h.restart(5)
        self.assertFalse(h.core.pres.departed)
        h.run(120)
        h.come()
        self.assertEqual(h.rules(), ["S4"])


class FailedCommandTest(Waits):
    """The lamp fails once and works again: the same rule brings it to its level after the wait."""

    def spoil(self, h, rule, obeyed_s=0):
        self.wait(h, lambda: [c.rule for c in h.commands if c.role == "cornice"][-1:] == [rule])
        h.run(obeyed_s)
        h.obey["cornice"] = False
        self.wait(h, lambda: h.core.lamps["cornice"].failed)
        h.obey["cornice"] = True

    def test_path_off(self):
        h = House(at="01:00")
        p = h.come()
        h.run(20)
        h.move(p, "bed")
        self.spoil(h, "C9")
        self.assertEqual((h.level(), h.view().lamps[2].kind), (3, "path"))
        h.run(100)
        self.assertEqual((h.level(), h.rules()[-1], h.view().problems), (0, "C9", ()))

    def test_standby_off(self):
        h = House(at="19:00")
        h.until("19:30")
        self.assertEqual(h.level(), 2)
        p = h.come()
        h.run(20)
        h.move(p, "bed")
        h.press("sconce", False)
        self.spoil(h, "C10")
        h.run(100)
        self.assertEqual(h.level(), 0)

    def test_softer_in_bed(self):
        for obeyed_s in (0, 5):
            h = House(standby=False)
            p = h.come("desk")
            h.run(60)
            h.move(p, "bed")
            self.spoil(h, "C8", obeyed_s)
            self.assertEqual(h.view().lamps[2].kind, "work")
            h.run(120)
            self.assertEqual((h.level(), h.view().lamps[2].kind), (30, "soft"))

    def test_bright(self):
        for obeyed_s in (0, 20):
            h = House(at="15:00", standby=False)
            h.come("desk")
            h.run(60)
            h.press("sconce", False)
            h.run(60)
            h.outside = 300.0
            self.spoil(h, "C3", obeyed_s)
            self.assertGreater(h.level(), 20)
            h.run(180)
            self.assertEqual(h.level(), 0)

    def test_empty(self):
        h = House(standby=False)
        p = h.come("desk")
        h.run(60)
        h.go(p)
        self.spoil(h, "C2", 5)
        h.run(120)
        self.assertEqual((h.level(), h.lamps["sconce"][0]), (0, False))

    def test_in_the_middle_of_the_way_to_the_desk_light(self):
        for refused in (False, True):
            h = House(standby=False)
            h.come("desk")
            h.run(28)
            self.assertTrue(10 < h.level() < 90)
            h.obey["cornice"] = False
            if refused:
                h.gen["cornice"] += 1                          # the drive has given up
                h.do(h.core.on_result(R.Result(h.commands[-1].id, False, "refused"), h.now))
            self.wait(h, lambda: h.core.lamps["cornice"].failed)
            h.obey["cornice"] = True
            self.assertEqual(h.view().lamps[2].kind, "soft")
            h.run(120)
            self.assertEqual((h.level(), h.view().lamps[2].kind, h.view().problems), (100, "work", ()))

    def test_somebody_else_changes_it_meanwhile(self):
        h = House(at="01:00")
        p = h.come()
        h.run(20)
        h.move(p, "bed")
        self.spoil(h, "C9")
        h.press("cornice", True, 40)
        h.clear()
        h.run(600)
        self.assertEqual((h.rules(), h.level()), ([], 40))


class FadeTest(Waits):
    """What happens to the cornice in the middle of a fade of the app."""

    def to_bed(self):
        h = House(at="20:00")
        p = h.come("desk")
        h.run(60)
        h.press("sconce", False)
        h.move(p, "bed")
        self.wait(h, lambda: "C8" in h.rules())
        h.run(8)
        h.clear()
        self.assertTrue(60 < h.level() < 90)
        return h

    def hand(self, h, level, ctx=R.Ctx(), on=True):
        """The drive goes on until the app says halt, unlike with ``press``."""
        h.lamps["cornice"] = [on, float(level) if on else None]
        h.tell("cornice", ctx)

    def test_against_the_fade(self):
        h = self.to_bed()
        self.hand(h, 90)
        h.run(60)
        self.assertEqual((h.level(), [x.role for x in h.halts], h.rules()), (90, ["cornice"], []))
        self.assertIsNotNone(h.core.lamps["cornice"].hold)

    def test_on_again_while_it_goes_out(self):
        h = House(at="15:00", standby=False)
        h.come("desk")
        h.run(60)
        h.press("sconce", False)
        h.run(60)
        h.outside = 300.0
        self.wait(h, lambda: "C3" in h.rules())
        h.run(40)
        self.hand(h, 100)
        h.run(100)
        self.assertEqual(h.level(), 100)
        self.assertIsNotNone(h.core.lamps["cornice"].hold)

    def test_far_ahead_of_the_fade(self):
        h = House(standby=False)
        h.come("desk")
        h.run(26)
        self.assertLess(h.level(), 40)
        self.hand(h, 80)
        h.run(60)
        self.assertEqual(h.level(), 80)

    def test_a_known_user_and_a_label(self):
        h = self.to_bed()
        self.assertEqual(h.core.origins.own_user, "supervisor")
        self.hand(h, h.level() - 3, R.Ctx("x", "", "owner"))
        self.assertEqual(h.lines("change")[-1].origin, "ha_user")
        self.assertEqual(h.core.origins.own_user, "supervisor")
        h = self.to_bed()
        h.label("cornice", "panel")
        self.hand(h, h.level() - 12)
        self.assertEqual(h.lines("change")[-1].origin, "panel")
        h = self.to_bed()                                      # the topic of the lamp itself: also the app's own steps are on it
        for _ in range(10):
            h.label("cornice", "panel")
            h.run(1)
        h.run(20)
        self.assertEqual((h.lines("change"), h.level()), ([], 30))

    def test_a_user_on_the_way_is_not_learned(self):
        h = House(standby=False)
        h.come("desk")
        h.run(26)
        self.hand(h, h.level() + 2, R.Ctx("x", "", "owner"))
        self.assertEqual(h.core.origins.own_user, "supervisor")

    def test_the_step_after_a_hand_off(self):
        h = House(standby=False)
        h.come("desk")
        h.run(28)
        level, rule = h.level(), "C6"
        self.hand(h, 0, on=False)
        hold = h.core.lamps["cornice"].hold
        h.clear()
        self.hand(h, level + 3)                                # it was on its way
        self.assertEqual([(c.rule, c.on, c.fade_ms) for c in h.commands], [(rule, False, 0)])
        self.assertEqual(h.lines("change"), [])
        h.run(300)
        self.assertEqual((h.level(), len(h.commands)), (0, 1))
        self.assertIs(h.core.lamps["cornice"].hold, hold)

    def test_off_and_on_by_hand_in_a_fade(self):
        h = House(standby=False)
        h.come("desk")
        h.run(28)
        level = h.lamps["cornice"][1]
        self.hand(h, 0, on=False)
        h.run(1)
        h.clear()
        self.hand(h, level)                                    # the lamp comes back as it was: no step of the app
        h.run(60)
        self.assertEqual((h.commands, h.lamps["cornice"][1]), ([], level))
        self.assertEqual(len(h.lines("change")), 1)

    def test_off_by_hand_while_it_goes_out(self):
        h = House(at="15:00", standby=False)
        h.come("desk")
        h.run(60)
        h.press("sconce", False)
        h.run(60)
        h.outside = 300.0
        self.wait(h, lambda: "C3" in h.rules())
        h.run(30)
        h.clear()
        self.hand(h, 0, on=False)
        self.assertEqual([x.role for x in h.halts], ["cornice"])
        h.run(60)
        self.assertEqual((h.level(), h.commands), (0, []))

    def test_unavailable_for_a_moment(self):
        for secs in (0, 1, 40):
            h = House(standby=False)
            p = h.come("desk")
            h.run(28)
            h.clear()
            level = h.lamps["cornice"][1]
            h.avail["cornice"] = False
            h.tell("cornice")
            self.assertEqual([x.role for x in h.halts], ["cornice"])
            h.run(secs)
            h.avail["cornice"] = True
            h.tell("cornice")
            if not secs:
                self.hand(h, level + 2.5)                      # a step that was on its way
            h.run(60)
            self.assertEqual((h.lines("change"), h.level()), ([], 100), secs)
            self.assertEqual([x.kind for x in h.core.lamps.values()][2], "work")
            h.press("sconce", False)
            h.move(p, "bed")
            h.run(300)
            self.assertEqual(h.level(), 30)

    def test_a_restart_of_the_app_or_of_home_assistant(self):
        for what in ("app", "ha"):
            h = House(standby=False)
            h.come("desk")
            h.run(28)
            if what == "app":
                h.restart(5)
            else:
                h.mark("lost")
                h.gen["cornice"] += 1
                h.do(h.core.on_result(R.Result(h.commands[-1].id, False, "not there"), h.now))
                h.lamps["cornice"][1] += 5                     # nobody saw this step
                h.run(20)
                h.mark("restarted")
                h.states()
                h.mark("back")
            h.run(150)
            self.assertEqual((h.level(), h.core.lamps["cornice"].hold, h.lines("change")), (100, None, []), what)

    def test_a_restart_and_a_level_that_is_not_on_the_way(self):
        h = self.to_bed()
        h.gen["cornice"] += 1
        h.lamps["cornice"] = [True, 10.0]
        h.clear()
        h.restart(5)
        h.run(300)
        self.assertIsNotNone(h.core.lamps["cornice"].rest)
        self.assertEqual((h.level(), h.rules()), (10, []))


class FadeAndHandTest(Waits):
    """A hand in a fade against the lamp's own reports."""
    hand = FadeTest.hand

    def to_desk(self, secs, start=None):
        h = House(at="20:00", standby=False)
        p = h.come()
        h.run(5)
        if start == "app":
            h.restart(5)
        elif start == "ha":
            h.ha_restart(5)
        h.move(p, "desk")
        self.wait(h, lambda: "C6" in h.rules())
        h.run(secs)
        self.assertTrue(10 < h.level() < 95)
        h.clear()
        return h

    def test_off_or_back_soon_after_a_start(self):
        for start in ("app", "ha"):
            for level in (0, 12):
                h = self.to_desk(8, start)
                self.assertTrue(h.core.origins.in_grace(h.now.mono))
                self.hand(h, level, on=level > 0)
                self.assertEqual([x.role for x in h.halts], ["cornice"], (start, level))
                h.run(60)
                self.assertEqual((h.level(), h.rules()), (level, []), (start, level))
                self.assertIsNotNone(h.core.lamps["cornice"].rest)

    def test_off_and_on_at_full_by_hand(self):
        for label, after in ((None, 1.5), ("wall", 1.5), (None, 0.4), ("wall", 0.4)):
            h = self.to_desk(16)
            h.press("cornice", False, label=label)
            h.run(after, 100)
            h.press("cornice", True, 100, label=label)
            h.run(30)
            self.assertEqual((h.level(), h.commands), (100, []), (label, after))
            self.assertIsNotNone(h.core.lamps["cornice"].hold)

    def test_a_near_level_with_a_label_is_no_late_step(self):
        h = self.to_desk(8)
        level = h.level()
        h.press("cornice", False, label="wall")
        h.run(0.3, 100)
        h.press("cornice", True, level + 3, label="wall")
        h.run(5)
        self.assertEqual((h.level(), h.commands), (level + 3, []))

    @staticmethod
    def tells_the_target_first(h):
        """A lamp with a transition of its own: the integration tells the target at once, then what the lamp really does."""
        plain = h._obey

        def obey(c):
            if c.role != "cornice" or not c.fade_ms:
                return plain(c)
            h.gen[c.role] += 1
            gen, to = h.gen[c.role], float(c.level) if c.on else 0.0
            h.at(200, h._own_step, c.role, gen, c.on, c.level)
            for k in range(1, 5):
                h.at(c.fade_ms * k // 5, h._own_step, c.role, gen, True, max(1.0, c.from_level + (to - c.from_level) * k / 5))
            h.at(c.fade_ms + 300, h._own_step, c.role, gen, c.on, c.level)
        h._obey = obey

    def test_a_lamp_that_tells_the_target_first(self):
        h = House(at="20:00", standby=False)
        self.tells_the_target_first(h)
        p = h.come("desk")
        h.run(60)
        self.assertEqual((h.level(), h.rules()), (100, ["S4", "C6"]))
        h.press("sconce", False)
        h.clear()
        h.move(p, "bed")
        h.run(240)
        self.assertEqual((h.level(), h.rules(), h.view().sleeper, h.lines("change")), (30, ["C8"], True, []))
        h = House(at=NIGHT, standby=False)
        self.tells_the_target_first(h)
        p = h.come()
        h.run(5)
        h.move(p, "bed")
        h.run(120)
        self.assertEqual((h.level(), h.rules(), h.lines("change"), h.core.lamps["cornice"].hold), (0, ["C4", "C9"], [], None))
        h = House(at="15:00", standby=False)                   # off from full light
        self.tells_the_target_first(h)
        h.come("desk")
        h.run(60)
        h.press("sconce", False)
        h.run(60)
        h.clear()
        h.outside = 300.0
        self.wait(h, lambda: "C3" in h.rules())
        h.run(70)
        self.assertEqual((h.level(), h.rules(), h.lines("change")), (0, ["C3"], []))

    def test_off_by_hand_at_a_lamp_that_tells_the_target_first(self):
        h = House(at="20:00", standby=False)
        self.tells_the_target_first(h)
        h.come("desk")
        self.wait(h, lambda: "C6" in h.rules())
        h.run(9)
        h.press("cornice", False)
        h.run(60)
        self.assertEqual((h.level(), h.rules()), (0, ["S4", "C6"]))
        self.assertIsNotNone(h.core.lamps["cornice"].hold)

    def test_off_by_hand_before_the_first_step_of_a_fade_to_off(self):
        h = House(at="15:00", standby=False)
        h.come("desk")
        h.run(60)
        h.press("sconce", False)
        h.run(60)
        h.clear()
        h.outside = 300.0
        self.wait(h, lambda: "C3" in h.rules())
        self.assertGreater(h.level(), 0)
        self.hand(h, 0, on=False)                              # the steps of the drive are not stopped by the hand
        h.run(5)
        self.assertEqual(h.level(), 0)
        h.run(70)
        self.assertEqual((h.level(), [x.role for x in h.halts], h.rules()), (0, ["cornice"], ["C3"]))

    def test_a_hand_ends_what_the_drive_may_still_try(self):
        h = House(standby=False)
        h.come()
        h.run(10)
        h.press("sconce", False)
        self.assertEqual([x.role for x in h.halts], ["sconce"])

    def test_a_lamp_that_cannot_be_that_faint(self):
        h = House(at="19:00")
        plain = h._set
        h._set = lambda role, on, level, ctx=R.Ctx(): plain(role, on, max(14, level) if role == "cornice" and level is not None else level, ctx)
        p = h.come("desk")
        h.run(60)
        h.go(p)
        h.clear()
        h.until("22:00")
        self.assertEqual((h.level(), h.rules().count("C2"), h.view().lamps[2].kind, h.view().problems), (14, 2, "standby", ()))
        h.come()
        self.assertEqual(h.rules()[-1], "S4")


class LongSleepTest(unittest.TestCase):
    def test_a_sleeper_after_a_restart_ends_too(self):
        for by_wish in (False, True):
            h = House(at="20:00", standby=False)
            p = h.come()
            h.run(10)
            h.move(p, "bed")
            h.run(40)
            h.lose(p)
            h.run(5)
            h.restart(5)
            if by_wish:
                h.press("sconce", False)
            h.go(p)
            h.run(1000)
            self.assertTrue(h.view().sleeper, by_wish)
            h.run(4 * 3600, 5000)
            self.assertFalse(h.view().sleeper, by_wish)

    def test_never_seen_in_the_bed(self):
        h = House(standby=False)
        self.assertIsNone(h.core.pres.bed.last_w)
        self.assertIsNone(h.core.export(h.now)["bed_age"])
        h.core.pres.fall_asleep()
        h.run(4 * 3600 + 10, 5000)
        self.assertFalse(h.view().sleeper)


class LogTest(unittest.TestCase):
    def test_one_decision_for_an_arrival_without_the_sconce(self):
        h = House(at=NIGHT)
        h.come()
        h.run(60)
        self.assertEqual([(x.why, x.role, x.rule) for x in h.lines("decision")], [("It is night.", "sconce", "S4")])
        x = h.lines("switch")[0]
        self.assertEqual((x.rule, x.role, x.on, x.level, x.lux), ("C4", "cornice", True, 3, 2.0))

    def test_a_fade_by_somebody_else_is_one_line(self):
        h = House()
        for k in range(1, 11):
            h.press("cornice", True, 10 * k)
            h.run(1)
        self.assertEqual(len(h.lines("change")), 1)

    def test_too_many_arrivals(self):
        h = House(standby=False)
        for _ in range(45):
            p = h.come("floor")
            h.run(3)
            h.go(p)
            h.run(30)
        self.assertEqual(len([x for x in h.lines("problem") if "times within an hour" in x.text]), 1)

    def test_the_texts_hold_no_loose_ends(self):
        h = House(at="17:00", outside=daylight(), sensor=True)
        p = h.come("desk")
        h.run(3600, 2000)
        h.press("cornice", label="wave")
        h.go(p)
        h.run(3600, 2000)
        for x in h.log:
            for text in (x.text, x.why):
                self.assertNotIn("None", text)
                self.assertTrue(text == "" or (text[0].isupper() and text.endswith((".", "!"))), text)
            self.assertEqual(set(x.json()), {"ms", "kind", "text", "why", "role", "rule", "origin", "name", "on", "level", "lux", "fixes"})


if __name__ == "__main__":
    unittest.main()

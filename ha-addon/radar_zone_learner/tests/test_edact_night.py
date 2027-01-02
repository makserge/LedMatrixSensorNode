"""The night light of a zone: when it is used, what it leaves on, what a saved one may look like."""
import unittest

from radar_zone_learner.core import actionmodel as M
from radar_zone_learner.core import mapmodel, remotezone
from tests.test_edact_runner import D, Rig, zone

STRIP, LAMP = "light.strip", "switch.desk"


def night(pct=30, **more):
    return {"from": "22:00", "until": "sunrise", "lamps": [{"entity_id": STRIP, "brightness_pct": pct}], **more}


def lamp(on):
    return {"action": "switch.turn_" + ("on" if on else "off"), "target": {"entity_id": [LAMP]}, "data": {}}


def room(zid="m0001", pct=30, name="Sofa", **more):
    return {**zone(zid, enter=(lamp(True),), leave=(lamp(False),), name=name, **more), "night": night(pct)}


class NightTest(Rig):
    ON, OFF, DAY = ("turn_on", {"brightness_pct": 30}), "turn_off", "turn_on"

    def at(self, hours):
        """Goes to this time of the first day, without ticks."""
        self.clock.advance(hours * 3600 - (self.clock.wall_ms // 1000) % 86400)

    def sun(self, up):
        self.api.now["sun.sun"] = "above_horizon" if up else "below_horizon"

    def test_the_hours_for_the_limit_of_a_seat(self):
        self.use(room())
        self.sun(False)
        self.at(21.9)
        self.assertEqual((self.runner.at_night("m0001"), self.runner.at_night("m0009")), (False, False))
        self.at(24 + 5)
        self.assertTrue(self.runner.at_night("m0001"))                       # before the sun was read: until 7:00
        self.runner.run_jobs()
        self.at(24 + 7.5)                                                # a dark winter morning
        self.runner.at_night("m0001")
        self.runner.run_jobs()
        self.assertTrue(self.runner.at_night("m0001"))
        self.sun(True)
        self.clock.advance(301)
        self.runner.at_night("m0001")
        self.runner.run_jobs()
        self.assertFalse(self.runner.at_night("m0001"))

    def test_from_ten_in_the_evening_until_sunrise(self):
        self.sun(False)
        for hours, got in ((21.9, self.DAY), (22.1, self.ON), (24 + 5, self.ON)):
            self.setUp()
            self.sun(False)
            self.at(hours)
            self.use(room())
            self.event("enter")
            self.assertEqual(self.took(), [got], hours)
        self.setUp()
        self.sun(True)
        self.at(5)
        self.use(room())
        self.event("enter")
        self.assertEqual(self.took(), [self.DAY])

    def test_whoever_is_there_keeps_the_lamp_they_have(self):
        self.at(21.99)
        self.use(room())
        self.event("enter")
        self.assertEqual(self.took(), [self.DAY])
        self.run_for(600)                                                        # past ten
        self.assertEqual(self.took(), [])
        self.api.now[LAMP] = "on"
        self.event("leave")
        self.run_for(D // 2)
        self.event("enter")                                                      # back within the delay, and the lamp is still on
        self.assertEqual(self.took(), [])
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.OFF])
        self.event("enter")
        self.assertEqual(self.took(), [self.ON])
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.OFF, self.OFF])                      # the strip, and the list as always
        self.assertEqual([t for t in self.said() if "night" in t], ["Sofa: left, the night light"])

    def test_back_at_night_and_the_lamp_of_the_day_is_off(self):
        """2027-01-02: switched off by hand, out, and back within the delay: not the lamp of the day."""
        self.at(21.99)
        self.use(room())
        self.event("enter")
        self.run_for(600)
        self.took()
        self.api.now.update({LAMP: "off", STRIP: "on"})                          # the strip is on for another zone, darker
        self.restart(state="free")
        self.run_for(D // 2)
        self.event("enter")
        self.assertEqual(self.took(), [self.ON])
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.OFF, self.OFF])

    def test_back_after_sunrise_and_the_night_lamp_is_off(self):
        self.sun(False)
        self.at(24 + 7)
        self.use(room())
        self.event("enter")
        self.sun(True)
        self.api.now[STRIP] = "off"
        self.event("leave")
        self.run_for(D // 2)
        self.event("enter")
        self.assertEqual(self.took(), [self.ON, self.DAY])

    def test_back_within_the_delay_the_night_lamp_is_looked_at(self):
        self.at(23)
        self.use(room())
        self.event("enter")
        for state, got in (("on", []), ("off", [self.ON])):
            self.took()
            self.api.now[STRIP] = state
            self.event("leave")
            self.run_for(D // 2)
            self.event("enter")
            self.assertEqual(self.took(), got)

    def test_zones_that_share_a_lamp(self):
        self.at(23)
        self.use(room(pct=30), room("m0002", 100, "Desk"))
        self.event("enter")
        self.event("enter", "m0002")
        self.assertEqual(self.took(), [self.ON, ("turn_on", {"brightness_pct": 100})])
        self.event("leave", "m0002")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.ON, self.OFF])                       # as dark as the sofa wants it; the desk lamp off
        self.event("enter", "m0002")
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [("turn_on", {"brightness_pct": 100}), self.OFF])      # only the list of the sofa
        self.event("enter")                                                      # does not make it darker for the desk
        self.assertEqual(self.took(), [])
        self.assertEqual(self.said()[-1], "Sofa: entered, the night light is on already")
        self.event("leave", "m0002")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.ON, self.OFF])
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.OFF, self.OFF])

    def test_the_conditions_count(self):
        self.at(23)
        self.api.now["s.lux"] = "900"
        self.use(room(enter_if=[{"type": "state", "entity_id": "s.lux", "op": "below", "value": "300"}]))
        self.event("enter")
        self.run_for(30)
        self.assertEqual(self.took(), [])
        self.api.now["s.lux"] = "3"
        self.run_for(11)
        self.assertEqual(self.took(), [self.ON])

    def test_a_list_that_does_not_run_still_gives_the_night_lamp_back(self):
        self.at(23)
        self.api.now["s.door"] = "on"
        self.use(room(leave_if=[{"type": "state", "entity_id": "s.door", "op": "is", "value": "off"}]))
        self.event("enter")
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.ON, self.OFF])
        self.assertEqual(self.said()[-1], "Sofa: left, the actions did not run")

    def test_home_assistant_does_not_answer(self):
        self.at(23)
        self.use(room())
        self.event("enter")
        self.took()
        self.event("leave")
        self.api.down = True
        self.run_for(D + 30)
        self.assertEqual(self.took(), [])
        self.api.down = False
        self.run_for(40)
        self.assertEqual(self.took(), [self.OFF, self.OFF])

    def test_a_restart_remembers_it(self):
        self.at(23)
        self.use(room())
        self.event("enter")
        self.run_for(5)
        self.took()
        self.restart()
        self.assertEqual(self.took(), [])
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.OFF, self.OFF])

    def test_taken_away_while_it_is_on(self):
        self.at(23)
        self.use(room())
        self.event("enter")
        self.took()
        gone = room()
        del gone["night"]
        self.runner.set_map({"zones": [gone]}, self.clock.wall_ms)
        self.run_for(1)
        self.assertEqual(self.took(), [self.OFF])
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), [self.OFF])

    def test_a_zone_with_nothing_but_a_night_light(self):
        only = {**zone(enter=(), leave=()), "night": night()}
        for hours, got in ((12, []), (23, [self.ON, self.OFF])):
            self.setUp()
            self.at(hours)
            self.use(only)
            self.event("enter")
            self.event("leave")
            self.run_for(D + 1)
            self.assertEqual(self.took(), got)


class NightModelTest(unittest.TestCase):
    def check(self, n, old=None, cat=None):
        z = {"enter": {"steps": []}, "leave": {"steps": []}, "night": n}
        out, issues = M.validate_zone(z, old, cat, False, "zones/0")
        return out.get("night"), [(i.path, i.code) for i in issues if i.level == "error"]

    def test_the_window(self):
        n = night()
        for minute, sun, got in ((1320, None, True), (1319, None, False), (60, "below_horizon", True), (480, "below_horizon", True), (300, "above_horizon", False),
                                 (419, None, True), (420, "unavailable", False), (720, None, False)):
            self.assertEqual(M.is_night(n, minute, sun), got, (minute, sun))
        late = night(**{"from": "01:00"})
        self.assertEqual([M.is_night(late, m, "below_horizon") for m in (59, 60, 1400)], [False, True, False])
        fixed = night(until="06:30")
        self.assertEqual([M.is_night(fixed, m, None) for m in (1320, 0, 389, 390, 1000)], [True, True, True, False, False])
        early = night(**{"from": "01:00", "until": "06:30"})
        self.assertEqual([M.is_night(early, m, None) for m in (59, 60, 390)], [False, True, False])

    def test_what_may_be_saved(self):
        good = night()
        self.assertEqual(self.check(good, {"night": good}), (good, []))
        self.assertEqual(self.check(good)[1], [("zones/0/night/lamps/0", "no_catalog")])
        self.assertEqual(self.check({**good, "from": "7:05", "x": 1}, {"night": good})[0]["from"], "07:05")
        for bad, where in ((night(**{"from": "25:00"}), "from"), (night(until=None), "until"), (night(until="22:00"), "until"), (night(lamps=[]), "lamps"),
                           (night(lamps=[{"entity_id": "lock.door"}]), "lamps/0"), (night(lamps=["light.a"]), "lamps/0"), (night(pct=0), "lamps/0"),
                           (night(lamps=[{"entity_id": LAMP, "brightness_pct": 5}]), "lamps/0")):
            self.assertIn("zones/0/night/" + where, [p for p, _ in self.check(bad, {"night": good})[1]], bad)

    def test_from_afar(self):
        doc = {"rev": 3, "zones": [{"id": "m0001", "enter": {"conditions": [], "steps": []}, "leave": {"conditions": [], "steps": []}}]}
        got = remotezone.change(doc, {"rev": 3, "zone": "m0001", "night": night()})
        self.assertEqual(got["zones"][0]["night"], night())
        self.assertNotIn("night", remotezone.change(got, {"rev": 3, "zone": "m0001", "night": None})["zones"][0])
        with self.assertRaises(remotezone.Refused):
            remotezone.change(doc, {"rev": 3, "zone": "m0001", "night": "x"})
        self.assertNotIn("night", mapmodel.shape_only(got)["zones"][0])


if __name__ == "__main__":
    unittest.main()

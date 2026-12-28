"""The event stream of Home Assistant for the room light, against a made-up Supervisor on 127.0.0.1. Nothing here is a real home."""
import json
import threading
import time
import unittest
from unittest import mock

from radar_zone_learner.core.roomtypes import Ctx, HaMark, LampState, LightReading, SunReading
from radar_zone_learner.shell import hastream
from radar_zone_learner.shell.haapi import HaApi, HaError
from radar_zone_learner.shell.hastream import HaStream
from tests.fake_supervisor import TOKEN, FakeSupervisor
from tests.fakes import quiet_logs

ROLES = {"sconce": "switch.sconce", "cornice": "light.cornice"}
LUX = "sensor.lux"


class Rig(unittest.TestCase):
    waits = (0.02,) * 6
    first_s = 0.3

    def setUp(self):
        quiet_logs(self)
        self.sup = FakeSupervisor()
        self.addCleanup(self.sup.close)
        self.sup.set("switch.sconce", "off")
        self.sup.set("light.cornice", "on", brightness=51, supported_features=32)
        self.sup.set(LUX, "7")
        self.sup.set("sun.sun", "below_horizon", elevation=-12.5)
        for name, value in (("WAITS_S", self.waits), ("FIRST_S", self.first_s), ("POLL_S", 0.03)):
            p = mock.patch.object(hastream, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.got = []
        self.api = HaApi(TOKEN, self.sup.url)

    def go(self, roles=ROLES, light=LUX):
        self.stream = HaStream(self.api, self.got.extend)
        self.abilities = []
        self.stream.on_attributes = lambda role, attrs: self.abilities.append((role, attrs.get("supported_features")))
        self.stream.watch(roles, light)
        self.addCleanup(self.stream.stop)
        self.stream.start()

    def until(self, what, secs=5.0):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if what():
                return
            time.sleep(0.005)
        self.fail("not seen: %s" % (self.got,))

    def marks(self):
        return [g.kind for g in self.got if isinstance(g, HaMark)]

    def ready(self):
        self.until(lambda: self.marks()[-1:] == ["back"] and self.stream.mode != "down" and (self.stream.mode == "poll" or self.sup.streams))

    def last(self, role):
        return [g for g in self.got if isinstance(g, LampState) and g.role == role][-1]


class StreamTest(Rig):
    def test_the_first_states_and_then_the_events_in_order(self):
        self.go()
        self.ready()
        self.assertEqual(self.got[0], HaMark("restarted"))
        self.assertEqual(self.got[-1], HaMark("back"))
        self.assertEqual([(g.role, g.on, g.level, g.resync) for g in self.got[1:3]], [("sconce", False, None, True), ("cornice", True, 20.0, True)])
        self.assertEqual(self.got[3:5], [LightReading(7.0), SunReading(-12.5)])
        self.assertIn(("cornice", 32), self.abilities)
        self.assertEqual(self.stream.mode, "stream")
        n = len(self.got)
        self.sup.say("automation_triggered", {"name": "Evening\nlight", "entity_id": "automation.x"}, {"id": "a1", "parent_id": None, "user_id": None})
        self.sup.put("switch.sconce", "on", ctx=("a2", "a1", None))
        self.sup.put("light.cornice", "off", brightness=None)
        self.sup.put(LUX, "unavailable")
        self.sup.put("sun.sun", "below_horizon", elevation=-3)
        self.sup.put("switch.sconce", "unavailable")
        self.until(lambda: len(self.got) >= n + 6)
        self.assertEqual(self.got[n:], [
            HaMark("automation", "Evening light", Ctx("a1", "", "")), LampState("sconce", True, True, None, Ctx("a2", "a1", "")),
            LampState("cornice", True, False, None, Ctx("c1", "", "")), LightReading(None), SunReading(-3.0),
            LampState("sconce", False, False, None, Ctx("c1", "", ""))])

    def test_what_is_not_new_or_not_ours_is_left_out(self):
        self.go()
        self.ready()
        n = len(self.got)
        self.sup.put("light.cornice", "on", brightness=51, color_temp=300)       # only another attribute
        self.sup.put("light.lamp", "off")
        self.sup.say("state_changed", {"entity_id": "light.other", "new_state": {"state": "on", "attributes": {"group": ["light.cornice"]}}})
        self.sup.raw(b"data: {broken light.cornice\n\n: a comment\n\ndata: ping\n\ndata: [\"light.cornice\"]\n\n")
        self.sup.say("call_service", {"entity_id": "light.cornice"})
        self.sup.put("light.cornice", "on", brightness=255)
        self.until(lambda: len(self.got) > n)
        self.assertEqual([(g.role, g.level) for g in self.got[n:]], [("cornice", 100.0)])

    def test_events_that_came_while_the_states_were_read(self):
        self.sup.hold_states = threading.Event()
        self.go()
        self.until(lambda: self.sup.streams)
        self.sup.put("switch.sconce", "on")                          # older than the state that will be read: told only once
        self.sup.put("switch.sconce", "off")
        self.sup.hold_states.set()
        self.ready()
        self.sup.put("switch.sconce", "on", ctx=("press", None, None))
        self.until(lambda: self.last("sconce").on)
        states = [g for g in self.got if isinstance(g, LampState) and g.role == "sconce"]
        self.assertEqual([(s.on, s.resync) for s in states], [(False, True), (True, False)])
        self.assertEqual(states[1].ctx.id, "press")

    def test_a_break_is_told_and_the_states_are_read_again(self):
        self.go()
        self.ready()
        self.sup.down = True
        self.sup.end_streams()
        self.until(lambda: self.marks()[-1] == "lost")
        self.assertEqual(self.stream.mode, "down")
        self.sup.set("switch.sconce", "on")                          # somebody pressed meanwhile
        time.sleep(0.1)
        n = len(self.got)
        self.sup.down = False
        self.until(lambda: self.marks()[-1] == "back")
        self.assertEqual(self.marks()[2:], ["lost", "restarted", "back"])
        self.assertIsInstance(self.got[n], HaMark)
        self.assertEqual((self.last("sconce").on, self.last("sconce").resync), (True, True))

    def test_a_connection_that_breaks_is_not_a_restart(self):
        self.go()
        self.ready()
        self.until(lambda: self.stream._lines is not None)
        with mock.patch.object(type(self.stream._lines), "readline", side_effect=ConnectionResetError):
            self.stream._lines.wake()
            self.until(lambda: "lost" in self.marks())
        self.until(lambda: self.marks()[-1] == "back")
        self.assertNotIn("restarted", self.marks()[1:])

    def test_home_assistant_says_that_it_has_started(self):
        self.go()
        self.ready()
        self.sup.set("switch.sconce", "on")
        self.sup.say("homeassistant_started", {})
        self.until(lambda: self.marks() == ["restarted", "back"] * 2)
        self.assertTrue(self.last("sconce").on)

    def test_no_line_in_time_is_a_break(self):
        with mock.patch.object(hastream, "READ_TIMEOUT_S", 0.2):
            self.go()
            self.ready()
            self.until(lambda: self.sup.opened >= 2)
        self.assertIn("lost", self.marks())

    def test_a_line_that_is_too_long_and_half_a_line(self):
        self.go()
        self.ready()
        n = len(self.got)
        with mock.patch.object(hastream, "LINE_MAX", 5000):
            self.sup.raw(b"data: ping\n")                            # the limit is in force from the next line on
            self.sup.raw(b"data: {\"event_type\": \"state_changed\", \"x\": \"light.cornice")
            for _ in range(5):
                self.sup.raw(b"z" * 3000)
            self.sup.raw(b"\"}\n")
            self.sup.put("light.cornice", "off", brightness=None)
            self.until(lambda: len(self.got) > n)
            self.assertFalse(self.last("cornice").on)
        half = json.dumps({"event_type": "state_changed", "data": {"entity_id": "switch.sconce", "new_state": {"state": "on"}}}).encode()
        self.sup.raw(b"data: " + half)                                # no end of line, then the end
        self.sup.end_streams()
        self.until(lambda: self.sup.opened >= 2 and self.marks()[-1] == "back")
        self.assertFalse(self.last("sconce").on)

    def test_refused_or_mute_it_asks_once_a_second(self):
        for status, mute in ((404, False), (401, False), (200, True)):
            with self.subTest(status=status, mute=mute):
                self.got.clear()
                self.sup.stream_status, self.sup.mute = status, mute
                self.sup.set("switch.sconce", "off")
                self.go()
                self.until(lambda: self.stream.mode == "poll", 10)
                self.sup.set("switch.sconce", "on", ctx=("p", None, None))
                self.until(lambda: self.last("sconce").on)
                self.assertEqual((self.last("sconce").resync, self.last("sconce").ctx.id), (False, "p"))
                n = len(self.got)
                time.sleep(0.15)
                self.assertEqual(len(self.got), n)
                self.sup.down = True
                self.until(lambda: self.marks()[-1] == "lost")
                self.sup.down = False
                self.until(lambda: self.marks()[-2:] == ["restarted", "back"])
                self.stream.stop()

    def test_the_stream_is_tried_again_while_asking(self):
        self.sup.stream_status = 404
        with mock.patch.object(hastream, "AGAIN_S", 0.3):
            self.go()
            self.until(lambda: self.stream.mode == "poll")
            self.sup.stream_status = 200
            self.until(lambda: self.stream.mode == "stream")
        self.assertNotIn("lost", self.marks())

    def test_a_change_of_what_is_watched_and_a_call_for_all_states(self):
        self.go({}, None)
        self.ready()
        self.assertFalse([g for g in self.got if isinstance(g, (LampState, LightReading))])
        self.stream.watch(ROLES, LUX)
        self.until(lambda: LightReading(7.0) in self.got)
        self.assertEqual(self.sup.opened, 1)                         # the stream went on
        self.sup.put("switch.sconce", "on")
        self.until(lambda: self.last("sconce").on)
        n = len(self.got)
        self.stream.resync()
        self.until(lambda: len(self.got) >= n + 4)
        self.assertTrue(all(g.resync for g in self.got[n:] if isinstance(g, LampState)))
        self.assertEqual(self.marks(), ["restarted", "back"])
        n = len(self.got)
        self.stream.watch({"sconce": "switch.none"}, None)
        self.until(lambda: len(self.got) >= n + 2)
        self.assertFalse(self.last("sconce").available)

    def test_stop_is_quick_and_nothing_comes_after_it(self):
        self.go()
        self.ready()
        t = time.monotonic()
        self.stream.stop()
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertFalse(self.stream._thread.is_alive())
        n = len(self.got)
        self.sup.put("switch.sconce", "on")
        time.sleep(0.05)
        self.assertEqual(len(self.got), n)

    def test_the_token_is_nowhere(self):
        with self.assertLogs("radar_zone_learner", "DEBUG") as logs:
            for status in (401, 404, 500, 502):
                self.sup.stream_status = status
                with self.assertRaises(HaError) as err:
                    self.api.open_stream(hastream.PATH, 1)
                self.assertNotIn(TOKEN, repr(err.exception) + err.exception.text)
                self.assertIsNone(err.exception.__cause__)
            self.sup.stream_status = 404
            self.go()
            self.until(lambda: self.stream.mode == "poll")
        self.assertNotIn(TOKEN, "\n".join(logs.output) + repr(self.got))
        with self.assertRaises(HaError) as err:
            HaApi(None, self.sup.url).open_stream(hastream.PATH, 1)
        self.assertEqual(err.exception.kind, "no_access")


class ReadingTest(unittest.TestCase):
    def test_numbers(self):
        for text, want in (("0", 0.0), ("7.5", 7.5), ("-1", None), ("nan", None), ("inf", None), ("unknown", None), ("", None), ("300000", None)):
            self.assertEqual(hastream.light_reading({"state": text}), LightReading(want), text)
        self.assertEqual(hastream.sun_reading({"state": "x", "attributes": None}), SunReading(None))
        self.assertEqual(hastream.sun_reading(None), SunReading(None))
        for b, want in ((255, 100.0), (None, None), ("x", None), (True, None), (0, 0.0)):
            self.assertEqual(hastream.lamp_state("cornice", {"state": "on", "attributes": {"brightness": b}}).level, want)
        self.assertEqual(hastream.lamp_state("cornice", {"state": "unknown", "context": {"id": 5}}), LampState("cornice", False))


if __name__ == "__main__":
    unittest.main()

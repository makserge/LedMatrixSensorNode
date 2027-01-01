"""Map editor, part B: when the lists run and when they do not (``shell/actions.py``), on a clock of the test and without threads."""
import json
import unittest
from pathlib import Path

from radar_zone_learner.core.maptypes import MapZoneEvent, ZoneNow
from radar_zone_learner.core.types import FixedOffsetTime
from radar_zone_learner.shell.actions import ActionRunner, CannotTest
from radar_zone_learner.shell.haapi import HaError
from tests._tmp import tmpdir
from tests.fakes import FakeClock

D = 60


def act(name):
    return {"action": "script." + name, "target": {}, "data": {}}


def zone(zid="m0001", enter=("on",), leave=("off",), *, enter_if=(), leave_if=(), loss=None, name="Sofa"):
    def steps(names):
        return [{"delay_s": n} if isinstance(n, int) else n if isinstance(n, dict) else act(n) for n in names]
    return {"id": zid, "name": name, "enter": {"conditions": list(enter_if), "steps": steps(enter)},
            "leave": {"after_s": D, "after_mode": "auto", "conditions": list(leave_if), "steps": steps(leave)},
            "on_sensor_loss": {"mode": "run_leave", "after_min": loss} if loss else {"mode": "nothing"}}


class Api:
    available = True

    def __init__(self):
        self.calls, self.errors, self.now, self.during = [], {}, {}, None
        self.down = False

    def known(self):
        return None

    def catalog(self, fresh=False):
        raise HaError("unreachable", "no")

    def states(self, ids):
        if self.down:
            raise HaError("unreachable", "Home Assistant cannot be reached.")
        return {i: self.now[i] for i in ids if i in self.now}

    def render(self, template, names):
        return template.replace("{{ people }}", str(names["people"])).replace("{{ zone }}", names["zone"]).replace("{{ event }}", names["event"])

    def call(self, service, target, data):
        if self.during:
            self.during()
        if self.down:
            raise HaError("unreachable", "Home Assistant cannot be reached.")
        name = service.partition(".")[2]
        self.calls.append(name if not data else (name, data))
        if name in self.errors:
            raise self.errors[name]
        return ""


class Rig(unittest.TestCase):
    def setUp(self):
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.clock = FakeClock()                                     # 2026-01-05 00:00 UTC
        self.api = Api()
        self.state = {}
        self.boot()

    def boot(self):
        self.runner = ActionRunner(self.api, FixedOffsetTime(0), self.dir, clock_ms=self.clock.clock_ms, monotonic=self.clock.monotonic, threads=0)

    def use(self, *zones, state="free"):
        self.doc = {"zones": list(zones)}
        self.runner.set_map(self.doc, self.clock.wall_ms)
        self.runner.start()
        for z in zones:
            self.state.setdefault(z["id"], state)
        self.run_for(1)

    def restart(self, away=5, state=None):
        """The app stops and starts again ``away`` seconds later; the sensor needs 3 s."""
        self.runner.stop()
        self.clock.advance(away)
        self.boot()
        self.runner.set_map(self.doc, self.clock.wall_ms)
        self.runner.start()
        old, self.state = dict(self.state), {z: "starting" for z in self.state}
        self.run_for(3)
        self.state = {z: state or old[z] for z in old}
        self.run_for(1)

    def tick(self):
        self.runner.tick(self.clock.wall_ms, {z: ZoneNow(z, s, None, int(s == "occupied"), delay_s=D) for z, s in self.state.items()})
        self.runner.run_jobs()

    def run_for(self, secs):
        for _ in range(int(secs)):
            self.clock.advance(1)
            self.tick()

    def event(self, kind, zid="m0001", delay=None):
        now = self.clock.wall_ms
        delay = (D if kind == "leave" else 0) if delay is None else delay
        self.state[zid] = "occupied" if kind == "enter" else "free"
        self.runner.on_events([MapZoneEvent(zid, kind, now, now + delay * 1000, int(kind == "enter"))], now)
        self.tick()

    def took(self):
        out, self.api.calls = self.api.calls, []
        return out

    def said(self):
        return [e.text for e in self.runner.view()["activity"]]

    def last_why(self):
        return self.runner.view()["activity"][-1].why


class EventTest(Rig):
    def test_enter_at_once_and_leave_after_the_delay(self):
        self.use(zone())
        self.assertEqual(self.took(), [])
        self.event("enter")
        self.assertEqual(self.took(), ["on"])
        self.run_for(100)
        self.event("leave")
        self.run_for(D - 1)
        self.assertEqual(self.took(), [])
        self.run_for(1)
        self.assertEqual(self.took(), ["off"])
        self.run_for(1000)
        self.assertEqual(self.took(), [])
        self.assertEqual(self.said(), ["Sofa: entered, 1 action ran, all ok", "Sofa: left, 1 action ran, all ok"])
        self.assertEqual(self.runner.last_run_text("m0001"), "Ran at 00:02: Script: Off.")

    def test_a_leave_delay_that_is_over_already_is_not_waited_again(self):
        self.use(zone())
        self.event("enter")
        self.event("leave", delay=0)
        self.assertEqual(self.took(), ["on", "off"])

    def test_back_within_the_delay_nothing_runs(self):
        self.use(zone())
        self.event("enter")
        self.took()
        self.event("leave")
        self.run_for(D - 5)
        self.event("enter")
        self.run_for(300)
        self.assertEqual(self.took(), [])
        self.event("leave")
        self.run_for(D)
        self.assertEqual(self.took(), ["off"])

    def test_back_within_the_delay_after_a_list_that_did_not_run_completely(self):
        self.use(zone(enter_if=[{"type": "time", "after": "00:01", "before": None}]))
        self.event("enter")
        self.assertEqual(self.took(), [])
        self.assertIn("It was 00:00", self.last_why())
        self.event("leave")
        self.run_for(59)
        self.event("enter")
        self.assertEqual(self.took(), ["on"])

    def test_waits_and_the_order_of_the_steps(self):
        self.use(zone(leave=("a", 600, "b")))
        self.event("enter")
        self.event("leave", delay=0)
        self.assertEqual(self.took(), ["on", "a"])
        run = self.runner.view()["runs"][0]
        self.assertEqual((run["state"], [s["state"] for s in run["steps"]]), ("waiting", ["ok", "running", "waiting"]))
        self.assertEqual(run["resume_ms"], self.clock.wall_ms + 600_000)
        self.run_for(599)
        self.assertEqual(self.took(), [])
        self.run_for(1)
        self.assertEqual(self.took(), ["b"])

    def test_the_opposite_event_cancels_a_list_in_its_wait(self):
        self.use(zone(enter=("a", 300, "b"), leave=("c", 300, "d")))
        self.event("enter")
        self.run_for(100)
        self.event("leave")
        self.run_for(300)
        self.assertEqual(self.took(), ["a", "c"])
        self.assertIn("Sofa: entered, the list was stopped before its end", self.said())
        self.event("enter")
        self.run_for(1000)
        self.assertEqual(self.took(), ["a", "b"])

    def test_the_opposite_event_during_a_call(self):
        self.use(zone(enter=("a", "b"), leave=("c",)))

        def leave():
            self.api.during = None
            self.state["m0001"] = "free"
            now = self.clock.wall_ms
            self.runner.on_events([MapZoneEvent("m0001", "leave", now, now)], now)
            self.api.calls.append("event")
        self.api.during = leave
        self.event("enter")
        self.assertEqual(self.took(), ["event", "a", "c"])                    # "b" is not sent, "c" waits for the end of "a"

    def test_a_failed_step_is_told_and_the_list_goes_on(self):
        self.use(zone(enter=("a", "b", "c")))
        self.api.errors["b"] = HaError("refused", "Home Assistant refused it: lamp is broken")
        self.event("enter")
        self.assertEqual(self.took(), ["a", "b", "c"])
        view = self.runner.view()
        self.assertEqual(self.said()[-1], "Sofa: entered, 1 of 3 actions failed")
        self.assertIn("lamp is broken", view["problems"][0]["why"])
        self.assertEqual([s["state"] for s in view["runs"][0]["steps"]], ["ok", "failed", "ok"])
        self.api.errors.clear()
        self.event("leave", delay=0)
        self.event("enter")
        self.assertEqual(self.runner.view()["problems"], [])

    def test_a_call_that_may_have_been_done_is_not_repeated(self):
        self.use(zone(enter=("toggle",)))
        self.api.errors["toggle"] = HaError("unsure", "broke")
        self.event("enter")
        self.run_for(100)
        self.assertEqual(self.took(), ["toggle"])

    def test_templates_and_an_empty_list(self):
        say = {"action": "script.say", "target": {}, "data": {"text": ["{{ people }} in {{ zone }}, {{ event }}"], "n": "{{ people }}", "x": "7"}}
        self.use(zone(enter=(say,), leave=()))
        self.event("enter")
        self.assertEqual(self.took(), [("say", {"text": ["1 in Sofa, entered"], "n": 1, "x": "7"})])
        self.event("leave", delay=0)
        self.event("enter")
        self.assertEqual(len(self.took()), 1)
        self.assertNotIn("left", " ".join(self.said()))

    def test_state_condition(self):
        self.use(zone(enter_if=[{"type": "state", "entity_id": "sun.sun", "op": "is", "value": "below_horizon"}]))
        self.event("enter")
        self.event("leave", delay=0)
        self.assertEqual(self.took(), ["off"])
        self.api.now["sun.sun"] = "below_horizon"
        self.event("enter")
        self.assertEqual(self.took(), ["on"])

    def test_one_of_several_states_is_enough(self):
        self.use(zone(enter_if=[{"type": "state", "entity_id": "sensor.lux", "op": "below", "value": "300"},
                                {"type": "state", "entity_id": "switch.ceiling", "op": "is", "value": "on", "or": True}]))
        self.api.now.update({"sensor.lux": "1600", "switch.ceiling": "off"})
        self.event("enter")
        self.event("leave", delay=0)
        self.assertEqual(self.took(), ["off"])
        self.api.now["switch.ceiling"] = "on"                                     # the lamp itself makes the room bright
        self.event("enter")
        self.assertEqual(self.took(), ["on"])


class HeldTest(Rig):
    """Somebody is there, and the conditions of the "entered" list become true later."""
    DARK = {"type": "state", "entity_id": "s.lux", "op": "below", "value": "300"}

    def bright(self, **kw):
        self.api.now["s.lux"] = "1600"
        self.use(zone(enter_if=[self.DARK], **kw))
        self.event("enter")
        self.run_for(300)
        self.assertEqual(self.took(), [])

    def test_it_gets_dark_while_somebody_is_there(self):
        self.bright()
        self.assertEqual(self.said(), ["Sofa: entered, the actions wait for their conditions"])      # said once
        run = self.runner.view()["runs"][0]
        self.assertEqual((run["state"], run["resume_ms"], run["held"]), ("waiting", None, "s.lux was 1600; the list runs only when it is below 300."))
        self.api.now["s.lux"] = "299"
        self.run_for(11)
        self.assertEqual(self.took(), ["on"])
        self.assertEqual(self.said()[-1], "Sofa: its conditions have become true, 1 action ran, all ok")
        for lux in ("1600", "20", "1600", "20"):                                 # once; a lamp switched off by hand stays off
            self.api.now["s.lux"] = lux
            self.run_for(60)
        self.assertEqual(self.took(), [])
        self.event("leave", delay=0)
        self.event("enter")
        self.assertEqual(self.took(), ["off", "on"])

    def test_gone_before_it_got_dark(self):
        self.bright()
        self.event("leave")
        self.api.now["s.lux"] = "5"
        self.run_for(D - 5)
        self.assertEqual(self.took(), [])
        self.event("enter")                                                      # back within the leave delay
        self.assertEqual(self.took(), ["on"])

    def test_it_writes_nothing_while_it_waits(self):
        self.bright()
        file = self.dir / "map" / "runtime.json"
        file.unlink()
        self.run_for(120)
        self.assertFalse(file.exists())

    def test_over_a_restart_and_a_silence(self):
        for gap in (self.restart, self.silence):
            with self.subTest(gap.__name__):
                self.setUp()
                self.bright()
                gap()
                self.run_for(60)
                self.assertEqual(self.took(), [])
                self.api.now["s.lux"] = "5"
                self.run_for(11)
                self.assertEqual(self.took(), ["on"])
                self.event("leave", delay=0)
                self.assertEqual(self.took(), ["off"])

    def test_a_restart_in_the_leave_delay(self):
        for twice in (False, True):
            with self.subTest(twice):
                self.setUp()
                self.bright()
                self.event("leave")
                self.run_for(10)
                if twice:
                    self.restart(state="free")
                self.api.down = True                                             # the whole computer was started again
                self.restart(state="occupied")
                self.run_for(60)
                self.api.down = False
                self.run_for(60)
                self.assertEqual(self.took(), [])
                self.api.now["s.lux"] = "5"
                self.run_for(11)
                self.assertEqual(self.took(), ["on"])

    def test_a_list_that_ran_is_not_run_again_after_a_restart_in_the_leave_delay(self):
        self.api.now["s.lux"] = "5"
        self.use(zone(enter_if=[self.DARK]))
        self.event("enter")
        self.event("leave")
        self.restart(state="occupied")
        self.run_for(60)
        self.assertEqual(self.took(), ["on"])

    def silence(self):
        self.state["m0001"] = "unavailable"
        self.run_for(300)
        self.state["m0001"] = "occupied"
        self.run_for(1)

    def test_gone_in_a_silence(self):
        self.bright()
        self.state["m0001"] = "unavailable"
        self.run_for(10)
        self.api.now["s.lux"] = "5"
        self.state["m0001"] = "free"
        self.run_for(D + 2)
        self.assertEqual(self.took(), ["off"])

    def test_home_assistant_is_away_for_long(self):
        self.bright()
        self.api.down = True
        self.api.now["s.lux"] = "5"
        self.run_for(600)
        self.assertEqual(self.took(), [])
        self.api.down = False
        self.run_for(11)
        self.assertEqual(self.took(), ["on"])

    def test_home_assistant_goes_away_at_the_first_action(self):
        self.bright()
        self.api.now["s.lux"] = "5"
        self.api.during = lambda: setattr(self.api, "down", True)
        self.run_for(300)
        run = self.runner.view()["runs"][0]
        self.assertEqual((self.took(), run["state"], run["held"]), ([], "waiting", "Home Assistant cannot be reached."))
        self.api.down, self.api.during = False, None
        self.run_for(11)
        self.assertEqual(self.took(), ["on"])

    def test_home_assistant_is_away_while_it_is_set_up_anew(self):
        def change():
            self.use(zone(enter_if=[{**self.DARK, "value": "301"}]))
        for gap in (self.restart, self.silence, change):
            with self.subTest(gap.__name__):
                self.setUp()
                self.bright()
                self.api.down = True
                gap()
                self.run_for(120)
                self.api.now["s.lux"], self.api.down = "5", False
                self.run_for(11)
                self.assertEqual(self.took(), ["on"])

    def test_its_later_waits_show_their_time(self):
        self.bright(enter=("on", 300, "dim"))
        self.api.now["s.lux"] = "5"
        self.run_for(11)
        run = self.runner.view()["runs"][0]
        self.assertEqual((run["state"], run["held"], run["resume_ms"] is None), ("waiting", "", False))
        self.run_for(300)
        self.assertEqual(self.took(), ["on", "dim"])

    def test_the_pause_in_a_silence_ends_it_too(self):
        self.bright()
        self.state["m0001"] = "unavailable"
        self.run_for(5)
        self.runner.set_paused(True)
        self.runner.set_paused(False)
        self.state["m0001"] = "occupied"
        self.api.now["s.lux"] = "5"
        self.run_for(30)
        self.assertEqual(self.took(), [])

    def test_the_lists_are_changed_meanwhile(self):
        self.bright()
        self.use(zone(leave=("out",), enter_if=[self.DARK]))                      # the other list: goes on waiting
        self.use(zone(enter=("other",), leave=("out",), enter_if=[{**self.DARK, "value": "100"}]))
        self.api.now["s.lux"] = "200"
        self.run_for(30)
        self.assertEqual(self.took(), [])
        self.api.now["s.lux"] = "99"
        self.run_for(30)
        self.assertEqual(self.took(), ["other"])

    def test_the_pause_ends_it(self):
        self.bright()
        self.runner.set_paused(True)
        self.api.now["s.lux"] = "5"
        self.run_for(30)
        self.runner.set_paused(False)
        self.run_for(30)
        self.assertEqual(self.took(), [])

    def test_a_left_list_is_still_skipped(self):
        self.api.now["s.lux"] = "1600"
        self.use(zone(leave_if=[self.DARK]))
        self.event("enter")
        self.event("leave", delay=0)
        self.api.now["s.lux"] = "5"
        self.run_for(60)
        self.assertEqual(self.took(), ["on"])
        self.assertEqual(self.said()[-1], "Sofa: left, the actions did not run")


class BackTest(Rig):
    """Back within the leave delay: the lamps are looked at."""
    def lamp(self, **more):
        on = {"action": "switch.turn_on", "target": {"entity_id": ["switch.desk"]}, "data": {}}
        off = {"action": "switch.turn_off", "target": {"entity_id": ["switch.desk"]}, "data": {}}
        self.api.now["switch.desk"] = "on"
        self.use(zone(enter=("hello", on), leave=(off,), **more))
        self.event("enter")
        self.assertEqual(self.took(), ["hello", "turn_on"])

    def away(self):
        self.event("leave")
        self.run_for(D // 2)
        self.event("enter")
        self.run_for(2)

    def test_a_lamp_that_is_on_is_left_alone(self):
        self.lamp()
        for _ in range(3):
            self.away()
        self.assertEqual(self.took(), [])
        self.assertEqual(self.said()[-1], "Sofa: back within the leave delay, nothing to do")

    def test_a_lamp_that_is_off_is_switched_on_and_nothing_else(self):
        self.lamp()
        self.api.now["switch.desk"] = "off"
        self.run_for(600)
        self.assertEqual(self.took(), [])                                        # by hand, while somebody is there: it stays off
        self.away()
        self.assertEqual(self.took(), ["turn_on"])
        self.assertEqual(self.said()[-1], "Sofa: back, a lamp was off, 1 action ran, all ok")
        self.event("leave")
        self.run_for(D + 1)
        self.assertEqual(self.took(), ["turn_off"])
        self.event("enter")
        self.assertEqual(self.took(), ["hello", "turn_on"])

    def test_the_conditions_count(self):
        self.api.now["s.lux"] = "20"
        self.lamp(enter_if=[{"type": "state", "entity_id": "s.lux", "op": "below", "value": "300"}])
        self.api.now.update({"s.lux": "1600", "switch.desk": "off"})
        self.away()
        self.run_for(60)
        self.assertEqual(self.took(), [])
        self.api.now["s.lux"] = "20"
        self.run_for(11)
        self.assertEqual(self.took(), ["turn_on"])
        self.api.now.update({"s.lux": "1600", "switch.desk": "off"})
        self.away()
        self.event("leave")                                                      # gone while it still waited
        self.run_for(D + 1)
        self.assertEqual(self.took(), ["turn_off"])

    def test_no_answer_or_an_unavailable_lamp_sends_nothing(self):
        self.lamp()
        self.api.now["switch.desk"] = "unavailable"
        self.away()
        self.assertEqual(self.took(), [])
        self.api.now["switch.desk"] = "off"
        self.event("leave")
        self.api.down = True
        self.event("enter")
        self.api.down = False
        self.run_for(30)
        self.assertEqual(self.took(), [])

    def test_a_silent_sensor_or_a_restart_does_not_begin_the_whole_list_again(self):
        for how in ("silence", "restart"):
            with self.subTest(how):
                self.setUp()
                self.api.now["s.lux"] = "20"
                self.lamp(enter_if=[{"type": "state", "entity_id": "s.lux", "op": "below", "value": "300"}])
                self.api.now.update({"s.lux": "1600", "switch.desk": "off"})
                self.away()                                                      # it waits for the dark
                if how == "restart":
                    self.restart(state="occupied")
                else:
                    self.state["m0001"] = "unavailable"
                    self.run_for(5)
                    self.state["m0001"] = "occupied"
                self.api.now["s.lux"] = "20"
                self.run_for(30)
                self.assertEqual(self.took(), [])


class NoAnswerTest(Rig):
    def test_an_entered_list_is_dropped_after_20_s(self):
        self.use(zone())
        self.api.down = True
        self.event("enter")
        self.run_for(25)
        self.api.down = False
        self.run_for(100)
        self.assertEqual(self.took(), [])
        self.assertEqual(self.said(), ["Sofa: entered, the actions did not run"])

    def test_an_entered_list_runs_when_home_assistant_is_back_in_time(self):
        self.use(zone(enter_if=[{"type": "state", "entity_id": "a.b", "op": "is", "value": "on"}]))
        self.api.now["a.b"] = "on"
        self.api.down = True
        self.event("enter")
        self.run_for(5)
        self.api.down = False
        self.run_for(15)
        self.assertEqual(self.took(), ["on"])

    def test_a_left_list_is_tried_for_ten_minutes(self):
        self.use(zone())
        self.event("enter")
        self.took()
        self.api.down = True
        self.event("leave", delay=0)
        self.run_for(500)
        self.api.down = False
        self.run_for(60)
        self.assertEqual(self.took(), ["off"])

    def test_and_dropped_if_somebody_returns(self):
        self.use(zone())
        self.event("enter")
        self.took()
        self.api.down = True
        self.event("leave", delay=0)
        self.run_for(100)
        self.event("enter")
        self.api.down = False
        self.run_for(700)
        self.assertEqual(self.took(), [])                                       # the light is still on

    def test_a_later_step_is_tried_three_times(self):
        self.use(zone(enter=("a", 5, "b", "c")))
        self.event("enter")
        self.assertEqual(self.took(), ["a"])
        self.api.down = True
        self.run_for(6)
        self.api.down = False
        self.run_for(10)
        self.assertEqual(self.took(), ["b", "c"])
        self.event("leave", delay=0)
        self.took()
        self.event("enter")
        self.took()
        self.api.down = True
        self.run_for(10)                                                        # 5 s, then b at 5, 7, 9
        self.api.down = False
        self.run_for(10)
        self.assertEqual(self.took(), ["c"])

    def test_a_left_list_waits_for_home_assistant_as_long_as_the_zone_is_empty(self):
        self.use(zone())
        self.event("enter")
        self.took()
        self.api.down = True
        self.event("leave")
        self.run_for(D + 3000)
        self.assertIn("wait for Home Assistant", self.runner.view()["problems"][0]["text"])
        self.assertEqual(sum("wait for" in t for t in self.said()), 1)
        self.api.down = False
        self.run_for(301)
        self.assertEqual((self.took(), self.runner.view()["problems"]), (["off"], []))

    def test_home_assistant_is_away_at_a_later_step_of_a_left_list(self):
        for leave, before, away in (((60, "off"), D + 30, 300), ((60, "off"), D + 30, 60), (("chime", "off"), D, 3000), (("chime", 60, "off", "tv"), D + 30, 5000)):
            with self.subTest(leave=leave, away=away):
                self.setUp()
                self.use(zone(leave=leave))
                self.event("enter")
                self.took()
                call = self.api.call

                def once(*a):                                                   # away right after the first call
                    out = call(*a)
                    self.api.down = True
                    return out
                self.api.call = once
                self.event("leave")
                self.run_for(before)
                self.api.down, self.api.call = True, call
                self.run_for(away)
                if away >= 3000:
                    self.assertIn("wait for Home Assistant", self.runner.view()["problems"][0]["text"])
                self.api.down = False
                self.run_for(3600)
                self.assertEqual(self.took(), [n for n in leave if isinstance(n, str)])         # each of them once
                self.assertEqual(self.runner.view()["problems"], [])

    def test_home_assistant_away_at_a_later_step_and_somebody_returns(self):
        self.use(zone(leave=(60, "off")))
        self.event("enter")
        self.took()
        self.event("leave")
        self.run_for(D + 30)
        self.api.down = True
        self.run_for(200)
        self.api.down = False
        self.event("enter")
        self.run_for(3600)
        self.assertEqual(self.took(), ["on"])

    def test_home_assistant_away_for_good_at_a_later_step(self):
        self.use(zone(leave=(60, "off", "tv")))
        self.event("enter")
        self.event("leave")
        self.run_for(D + 30)
        self.api.down = True
        self.run_for(13 * 3600)
        self.assertEqual((self.runner.view()["runs"], self.said()[-1]), ([], "Sofa: left, 1 of 1 action failed"))

    def test_what_home_assistant_does_not_know_yet_is_tried_again_by_a_left_list(self):
        self.use(zone(leave=("a", "off", "b")))
        self.event("enter")
        self.took()
        self.api.errors["off"] = HaError("refused", "Action not found", not_done=True)
        self.event("leave", delay=0)
        self.assertEqual(self.took(), ["a", "off", "b"])
        self.api.errors.clear()
        self.run_for(1000)
        self.assertEqual((self.took(), self.runner.view()["problems"]), (["off"], []))          # only this one
        self.event("enter")
        self.api.errors["off"] = HaError("refused", "Action not found", not_done=True)
        self.event("leave", delay=0)
        self.run_for(3600)
        self.assertEqual(self.took(), ["on", "a", "off", "b", "off", "off"])                    # and not for ever
        self.event("enter")
        self.event("leave", delay=0)
        self.took()
        self.event("enter")                                                                     # somebody is back: no more tries
        self.run_for(1000)
        self.assertEqual(self.took(), ["on"])

    def test_no_access_is_not_tried_again(self):
        self.use(zone())
        self.api.errors["on"] = HaError("no_access", "not allowed")
        self.event("enter")
        self.run_for(30)
        self.assertEqual(self.took(), ["on"])
        self.assertEqual(self.runner.view()["problems"][0]["why"], "Script: On: not allowed")


class SilenceTest(Rig):
    def silence(self, secs, state="unavailable"):
        old, self.state["m0001"] = self.state["m0001"], state
        self.run_for(secs)
        return old

    def test_nothing_runs_from_silence_and_the_state_after_it_is_compared(self):
        self.use(zone())
        self.event("enter")
        self.took()
        self.silence(5000)
        self.assertEqual(self.took(), [])
        self.state["m0001"] = "occupied"
        self.run_for(200)
        self.assertEqual(self.took(), [])
        self.silence(50)
        self.state["m0001"] = "free"
        self.run_for(D)
        self.assertEqual(self.took(), [])
        self.run_for(2)
        self.assertEqual(self.took(), ["off"])
        self.silence(50)
        self.state["m0001"] = "held"
        self.run_for(1)
        self.assertEqual(self.took(), ["on"])

    def test_a_leave_that_was_seen_ends_in_silence_too(self):
        for loss in (None, 5):
            self.setUp()
            self.use(zone(loss=loss))
            self.event("enter")
            self.event("leave")
            self.took()
            self.run_for(10)
            self.silence(8 * 3600)                                              # the night schedule switched the radar off
            self.assertEqual(self.took(), ["off"])
            self.state["m0001"] = "free"
            self.run_for(200)
            self.assertEqual(self.took(), [])
            self.event("enter")
            self.assertEqual(self.took(), ["on"])

    def test_back_in_the_leave_delay_behind_a_short_silence(self):
        self.use(zone())
        self.event("enter")
        self.event("leave")
        self.took()
        self.run_for(10)
        self.silence(20)
        self.state["m0001"] = "occupied"
        self.run_for(200)
        self.assertEqual(self.took(), [])
        self.event("leave")
        self.run_for(10)
        self.silence(20)
        self.state["m0001"] = "free"
        self.run_for(D - 32)
        self.assertEqual(self.took(), [])
        self.run_for(3)
        self.assertEqual(self.took(), ["off"])                                  # and the delay did not begin again

    def test_a_wait_of_a_left_list_ends_in_silence_too(self):
        for loss in (None, 1):
            self.setUp()
            self.use(zone(leave=("a", 100, "b"), loss=loss))
            self.event("enter")
            self.event("leave", delay=0)
            self.took()
            self.silence(300)
            self.assertEqual(self.took(), ["b"])
            self.state["m0001"] = "free"
            self.run_for(200)
            self.assertEqual(self.took(), [])

    def test_the_wait_of_an_entered_list_stands_still(self):
        self.use(zone(enter=("a", 300, "b")))
        self.event("enter")
        self.took()
        self.silence(500)
        self.assertEqual(self.took(), [])
        self.state["m0001"] = "occupied"
        self.run_for(1)
        self.assertEqual(self.took(), ["b"])
        self.event("leave", delay=0)
        self.event("enter")
        self.took()
        self.silence(8 * 3600)
        self.state["m0001"] = "occupied"
        self.run_for(100)
        self.assertEqual(self.took(), [])                                       # not hours later
        self.assertIn("too old", self.said()[-1])
        self.event("leave", delay=0)
        self.assertEqual(self.took(), ["off"])

    def test_run_the_left_list_when_no_sensor_watches(self):
        self.use(zone(loss=15, leave=("off", 60, "tv")))
        self.event("enter")
        self.took()
        self.silence(15 * 60)
        self.assertEqual(self.took(), [])
        self.run_for(62)
        self.assertEqual(self.took(), ["off", "tv"])
        self.run_for(5000)
        self.assertEqual(self.took(), [])                                       # once
        self.state["m0001"] = "occupied"
        self.run_for(1)
        self.assertEqual(self.took(), ["on"])

    def test_an_empty_zone_needs_no_left_list_when_no_sensor_watches(self):
        self.use(zone(loss=15))
        self.silence(2000, "no_sensor")
        self.assertEqual(self.took(), [])


class RestartTest(Rig):
    def test_all_four_combinations(self):
        for before in ("enter", "leave"):
            for after in ("occupied", "free"):
                with self.subTest(before=before, after=after):
                    self.setUp()
                    self.use(zone())
                    self.event("enter")
                    if before == "leave":
                        self.event("leave", delay=0)
                    self.took()
                    self.restart(state=after)
                    at_once = self.took()
                    self.run_for(D - 2)
                    self.assertEqual(self.took(), [])
                    self.run_for(300)
                    want = {("enter", "free"): ([], ["off"]), ("leave", "occupied"): (["on"], [])}.get((before, after), ([], []))
                    self.assertEqual((at_once, self.took()), want)

    def test_the_first_state_ever_is_taken_silently(self):
        for state in ("occupied", "free"):
            self.setUp()
            self.use(zone(), state=state)
            self.run_for(300)
            self.assertEqual(self.took(), [])
        self.runner.stop()
        (self.dir / "map" / "runtime.json").write_text('{"zones": [')
        with self.assertLogs("radar_zone_learner.actions"):
            self.boot()
        self.runner.set_map(self.doc, 0)
        self.runner.start()
        self.state["m0001"] = "occupied"
        self.run_for(300)
        self.assertEqual(self.took(), [])

    def test_a_restart_in_the_leave_delay(self):
        self.use(zone())
        self.event("enter")
        self.event("leave")
        self.took()
        self.restart()
        self.run_for(D + 1)
        self.assertEqual(self.took(), ["off"])

    def test_a_restart_in_the_leave_delay_and_no_sensor_after_it(self):
        for loss, down in ((None, False), (1, False), (None, True)):
            with self.subTest(loss=loss, down=down):
                self.setUp()
                self.use(zone(loss=loss))
                self.event("enter")
                self.event("leave")
                self.took()
                self.run_for(10)
                if down:                                                        # due, and waiting for Home Assistant
                    self.api.down = True
                    self.run_for(D)
                self.restart(state="unavailable")
                self.restart(state="unavailable")                               # and once more before anything ran
                self.api.down = False
                self.run_for(8 * 3600)
                self.assertEqual(self.took(), ["off"])

    def test_a_restart_in_the_leave_delay_and_somebody_is_back(self):
        self.use(zone())
        self.event("enter")
        self.event("leave")
        self.took()
        self.restart(state="occupied")
        self.run_for(20)
        self.state["m0001"] = "unavailable"
        self.run_for(8 * 3600)
        self.assertEqual(self.took(), [])

    def test_a_restart_a_day_after_a_departure_leaves_it_to_the_sensor(self):
        self.use(zone())
        self.event("enter")
        self.event("leave")
        self.took()
        self.restart(away=24 * 3600, state="unavailable")
        self.run_for(1000)
        self.assertEqual(self.took(), [])
        self.state["m0001"] = "free"
        self.run_for(D + 1)
        self.assertEqual(self.took(), ["off"])

    def test_a_restart_in_a_pause_in_the_leave_delay(self):
        for state in ("free", "unavailable"):
            with self.subTest(state=state):
                self.setUp()
                self.use(zone())
                self.event("enter")
                self.event("leave")
                self.took()
                self.runner.set_paused(True)
                self.restart(state=state)
                self.run_for(500)
                self.assertEqual(self.took(), [])
                self.runner.set_paused(False)
                self.run_for(500)
                self.assertEqual(self.took(), ["off"])

    def test_a_restart_before_another_try_of_a_refused_step(self):
        for state in ("free", "unavailable"):
            for leave, wait in ((("off",), 5), (("a", "off", "b"), 5), (("off", 600, "b"), 100)):
                with self.subTest(state=state, leave=leave):
                    self.setUp()
                    self.use(zone(leave=leave))
                    self.event("enter")
                    self.api.errors["off"] = HaError("refused", "Action not found", not_done=True)
                    self.event("leave", delay=0)
                    self.run_for(wait)
                    self.took()
                    self.api.errors.clear()
                    self.restart(state=state)
                    self.run_for(8 * 3600)
                    self.assertEqual(self.took(), (["b"] if 600 in leave else []) + ["off"])     # only what is still to come
                    self.assertEqual(self.runner.view()["problems"], [])

    def test_a_restart_does_not_give_a_refused_step_tries_for_ever(self):
        self.use(zone())
        self.event("enter")
        self.took()
        self.api.errors["off"] = HaError("refused", "Action not found", not_done=True)
        self.event("leave", delay=0)
        for _ in range(6):
            self.run_for(5)
            self.restart()
            self.run_for(400)
        self.assertEqual(self.took(), ["off"] * 3)

    def test_a_broken_rest_in_the_file_is_left_out(self):
        self.use(zone(leave=("a", 600, "b")))
        self.event("enter")
        self.event("leave", delay=0)
        self.took()
        self.runner.stop()
        path = self.dir / "map" / "runtime.json"
        good = json.loads(path.read_text())
        for bad in ({"only": [7]}, {"only": []}, {"only": "b"}, {"unknown": [-1]}, {"unknown": None}, {"round": 9}, {"round": "x"}):
            data = json.loads(json.dumps(good))
            data["zones"]["m0001"]["rest"].update(bad)
            path.write_text(json.dumps(data))
            self.boot()
            self.runner.set_map(self.doc, 0)
            self.assertIsNone(self.runner._zones["m0001"].rest, bad)

    def test_a_restart_in_a_wait_goes_on_with_the_rest(self):
        self.use(zone(leave=("a", 600, "b")))
        self.event("enter")
        self.event("leave", delay=0)
        self.run_for(100)
        self.took()
        self.restart(away=50)
        self.run_for(440)
        self.assertEqual(self.took(), [])
        self.run_for(20)
        self.assertEqual(self.took(), ["b"])
        self.restart()
        self.run_for(700)
        self.assertEqual(self.took(), [])

    def test_the_rest_is_dropped_when_somebody_is_there_or_the_list_was_changed(self):
        for change in ("state", "list"):
            self.setUp()
            self.use(zone(enter=(), leave=("a", 600, "b")))
            self.event("enter")
            self.event("leave", delay=0)
            self.took()
            if change == "list":
                self.runner.stop()
                self.doc = {"zones": [zone(enter=(), leave=("a", 600, "c"))]}
                self.boot()
                self.runner.set_map(self.doc, 0)
                self.runner.start()
                self.run_for(1000)
            else:
                self.restart(state="occupied")
                self.run_for(1000)
            self.assertEqual(self.took(), [])

    def test_the_rest_of_an_old_entered_list_is_dropped_and_of_a_left_list_not(self):
        self.use(zone(enter=("a", 60, "b"), leave=("c", 60, "d")))
        self.event("enter")
        self.restart(away=3600)
        self.run_for(100)
        self.assertEqual(self.took(), ["a"])
        self.event("leave", delay=0)
        self.restart(away=3600)
        self.assertEqual(self.took(), ["c", "d"])

    def test_the_rest_of_a_left_list_does_not_wait_for_a_sensor_for_ever(self):
        self.use(zone(leave=("a", 60, "b")))
        self.event("enter")
        self.event("leave", delay=0)
        self.took()
        self.restart(state="unavailable")
        self.run_for(300)
        self.assertEqual(self.took(), ["b"])

    def test_after_stop_nothing_is_called_and_a_call_in_flight_is_not_made_twice(self):
        self.use(zone(enter=("a", "b")))
        self.api.during = self.runner.stop
        self.event("enter")
        self.assertEqual(self.took(), ["a"])
        self.api.during = None
        self.restart()
        self.assertEqual(self.took(), ["b"])

    def test_the_file_holds_no_action(self):
        self.use(zone(enter=("secretlamp", 60, "b")))
        self.event("enter")
        text = (self.dir / "map" / "runtime.json").read_text()
        self.assertNotIn("secretlamp", text)
        data = json.loads(text)
        self.assertEqual(data["zones"]["m0001"]["rest"]["i"], 1)
        # What somebody writes into it cannot make a list of its own.
        data["zones"]["m0001"]["rest"]["steps"] = [act("evil")]
        data["zones"]["m0001"]["last"] = "leave"
        self.runner.stop()
        (self.dir / "map" / "runtime.json").write_text(json.dumps(data))
        self.took()
        self.boot()
        self.use(zone(enter=("secretlamp", 60, "b")))
        self.run_for(100)
        self.assertEqual(self.took(), ["secretlamp", "b"])


class MapTest(Rig):
    def test_a_save_cancels_only_what_changed(self):
        two = zone("m0002", enter=("x", 60, "y"), name="Bed")
        self.use(zone(enter=("a", 60, "b")), two)
        self.event("enter")
        self.event("enter", "m0002")
        self.runner.set_map({"zones": [zone(enter=("a", 60, "c")), dict(two, name="Big bed")]}, 0)
        self.run_for(100)
        self.assertEqual(self.took(), ["a", "x", "y"])
        self.assertIn("Big bed: entered, 2 actions ran, all ok", self.said())

    def test_a_changed_left_list_keeps_its_leave_delay(self):
        self.use(zone())
        self.event("enter")
        self.event("leave")
        self.took()
        self.run_for(30)
        self.runner.set_map({"zones": [zone(leave=("new",))]}, 0)
        self.run_for(D - 31)
        self.assertEqual(self.took(), [])
        self.run_for(1)
        self.assertEqual(self.took(), ["new"])

    def test_a_deleted_zone_and_a_deleted_map(self):
        self.use(zone(leave=("a", 60, "b")))
        self.event("enter")
        self.event("leave", delay=0)
        self.took()
        self.runner.set_map(None, 0)
        self.run_for(100)
        self.assertEqual((self.took(), self.runner.view()["runs"][0]["state"]), ([], "cancelled"))
        self.assertEqual(json.loads((self.dir / "map" / "runtime.json").read_text())["zones"], {})

    def test_without_a_map_no_file(self):
        self.runner.set_map(None, 0)
        self.runner.start()
        self.tick()
        self.runner.stop()
        self.assertFalse((self.dir / "map").exists())


class PauseTest(Rig):
    def test_paused_events_are_only_remembered(self):
        self.use(zone(enter=("a", 60, "b")))
        self.event("enter")
        self.runner.set_paused(True)
        self.run_for(100)
        self.assertEqual(self.took(), ["a"])
        self.event("leave")
        self.run_for(100)
        self.event("enter")
        self.restart()
        self.assertTrue(self.runner.paused)
        self.runner.set_paused(False)
        self.run_for(100)
        self.assertEqual(self.took(), [])
        self.event("leave")
        self.run_for(D)
        self.assertEqual(self.took(), ["off"])

    def test_a_pause_in_the_leave_delay_does_not_lose_the_left_list(self):
        self.use(zone())
        self.event("enter")
        self.took()
        self.event("leave")
        self.run_for(5)
        self.runner.set_paused(True)
        self.run_for(D)
        self.assertEqual(self.took(), [])
        self.runner.set_paused(False)
        self.run_for(1)
        self.assertEqual(self.took(), ["off"])
        self.event("enter")
        self.event("leave")
        self.runner.set_paused(True)
        self.event("enter")
        self.took()
        self.runner.set_paused(False)
        self.run_for(1000)
        self.assertEqual(self.took(), [])                                       # came back in the pause

    def test_paused_and_no_sensor(self):
        self.use(zone(loss=1))
        self.event("enter")
        self.took()
        self.runner.set_paused(True)
        self.state["m0001"] = "unavailable"
        self.run_for(300)
        self.assertEqual(self.took(), [])

    def test_paused_the_state_after_a_silence_is_only_remembered(self):
        self.use(zone())
        self.event("enter")
        self.took()
        self.runner.set_paused(True)
        self.state["m0001"] = "unavailable"
        self.run_for(10)
        self.state["m0001"] = "free"
        self.run_for(5)
        self.runner.set_paused(False)
        self.run_for(300)
        self.assertEqual(self.took(), [])
        self.event("enter")
        self.assertEqual(self.took(), ["on"])

    def test_tries_without_an_answer_are_no_flapping(self):
        self.use(zone())
        self.event("enter")
        self.api.down = True
        for _ in range(3):
            self.event("leave", delay=0)
            self.run_for(590)
            self.event("enter")
        self.assertNotIn("Sofa: actions stopped for 10 min", self.said())

    def test_flapping_zone(self):
        self.use(zone())
        for _ in range(35):
            self.event("enter")
            self.event("leave", delay=0)
            self.run_for(5)
        self.assertEqual(self.took(), ["on", "off"] * 30)
        self.assertEqual(self.runner.view()["problems"][0]["id"], "flap-m0001")
        self.assertIn("Sofa: actions stopped for 10 min", self.said())
        self.event("enter")
        self.run_for(565)
        self.assertEqual(self.took(), [])
        self.run_for(15)
        self.assertEqual(self.took(), ["on"])                                   # somebody is there: brought in line after the brake
        self.assertEqual(self.runner.view()["problems"], [])


    def test_a_busy_kitchen_is_not_flapping(self):
        self.use(zone())
        for _ in range(60):                                                     # 25 visits an hour
            self.event("enter")
            self.run_for(44)
            self.event("leave", delay=10)
            self.run_for(100)
        self.assertEqual(self.took(), ["on", "off"] * 60)

    def test_a_departure_in_the_brake_and_no_sensor_after_it(self):
        for how in ("event", "state", "restart", "back"):
            with self.subTest(how=how):
                self.setUp()
                self.use(zone(enter=("on", 600, "dim")))
                for i in range(61):
                    self.event("enter")
                    self.run_for(25)
                    if i < 60:
                        self.event("leave")
                        self.run_for(10)
                self.assertIn("Sofa: actions stopped for 10 min", self.said())
                self.took()
                if how == "state":                                              # a silence, and empty after it: no event says so
                    self.state["m0001"] = "unavailable"
                    self.run_for(5)
                    self.state["m0001"] = "free"
                else:
                    self.event("leave")
                self.run_for(30)
                if how == "back":
                    self.event("enter")
                    self.run_for(5)
                self.state["m0001"] = "unavailable"
                self.run_for(60)
                if how == "restart":
                    self.restart()
                self.run_for(4 * 3600)
                self.assertEqual(self.took(), [] if how == "back" else ["off"])

    def test_the_brake_does_not_forget_what_was_switched_on(self):
        """Always back within the leave delay, and the list never complete: the "left" list never ran."""
        for enter, gone in ((("on", 600, "dim"), True), (("on", "bad"), True), (("on", "bad"), False)):
            self.setUp()
            self.api.errors["bad"] = HaError("refused", "dead bulb")
            self.use(zone(enter=enter))
            for _ in range(61):
                self.event("enter")
                self.run_for(20)
                self.event("leave")
                self.run_for(10)
            self.assertIn("Sofa: actions stopped for 10 min", self.said())
            self.took()
            if not gone:
                self.event("enter")
            self.run_for(1000)
            self.assertEqual(self.took(), ["off"] if gone else ["on", "bad"])


class HandTest(Rig):
    def test_a_test_skips_waits_and_conditions_and_changes_nothing(self):
        self.use(zone(enter=("a", 600, "b"), enter_if=[{"type": "time", "after": "12:00", "before": None}]))
        rid = self.runner.test("m0001", "enter")
        self.runner.run_jobs()
        self.assertEqual(self.took(), ["a", "b"])
        run = self.runner.view()["runs"][0]
        self.assertEqual((run["id"], run["state"], run["test"], [s["state"] for s in run["steps"]]), (rid, "ok", True, ["ok", "skipped", "ok"]))
        self.run_for(300)
        self.assertEqual(self.took(), [])

    def test_what_cannot_be_tested(self):
        self.use(zone(leave=()))
        for args, code in ((("m0009", "enter"), "unknown_zone"), (("m0001", "x"), "unknown_zone"), (("m0001", "leave"), "empty")):
            with self.assertRaises(CannotTest) as got:
                self.runner.test(*args)
            self.assertEqual(got.exception.code, code)
        self.runner.test("m0001", "enter")
        with self.assertRaises(CannotTest):
            self.runner.test("m0001", "enter")

    def test_a_blocked_action_is_not_called_even_from_a_saved_map(self):
        self.use(zone(enter=({"action": "homeassistant.restart", "target": {}, "data": {}},)))
        self.event("enter")
        self.assertEqual(self.took(), [])
        self.assertIn("not allowed", self.last_why())


if __name__ == "__main__":
    unittest.main()

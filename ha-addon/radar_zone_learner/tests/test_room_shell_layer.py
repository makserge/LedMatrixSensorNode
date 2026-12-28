"""``RoomLayer`` with a core that only does what the test says, and a made-up Supervisor on 127.0.0.1."""
import json
import queue
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from radar_zone_learner.core import roomsettings
from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.core.maptypes import SourceMessage, SourceNow
from radar_zone_learner.core.types import FixedOffsetTime
from radar_zone_learner.shell import hastream, roomlayer
from radar_zone_learner.shell.api_room import RoomApi
from radar_zone_learner.shell.haapi import HaApi, HaError
from radar_zone_learner.shell.roomlayer import RoomLayer
from radar_zone_learner.shell.roomstore import RoomStore
from tests._tmp import tmpdir
from tests.fake_supervisor import TOKEN, FakeSupervisor
from tests.fakes import FakeClock, quiet_logs

DOC = {"rev": 1, "sources": [{"id": "s1", "type": "ld2454", "attached": True, "enabled": True, "node_prefix": "own"},
                             {"id": "s2", "type": "ld2454", "attached": False, "enabled": True, "node_prefix": "node_two"},
                             {"id": "s3", "type": "ld2454", "attached": False, "enabled": False, "node_prefix": "node_three"}],
       "zones": [{"id": "m0001", "name": "Desk", "poly_cm": [[0, 0], [100, 0], [100, 100]], "margin_cm": 20, "enter": {"steps": []}, "leave": {"steps": []}},
                 {"id": "m0002", "name": "Bed", "poly_cm": [[200, 0], [300, 0], [300, 100]], "margin_cm": 20, "enter": {"steps": []}, "leave": {"steps": []}}]}


def doc_with(step):
    doc = json.loads(json.dumps(DOC))
    doc["zones"][1]["leave"]["steps"] = [{"delay_s": 5}, step]
    return doc


def settings(**more):
    s = roomsettings.defaults()
    s["lamps"]["sconce"] = {"entity_id": "switch.sconce", "labels": [{"topic": "wall/topic", "kind": "wall", "text": ""}]}
    s["lamps"]["cornice"] = {"entity_id": "light.cornice", "labels": [{"topic": "panel/light", "kind": "alarm", "text": "sunrise"},
                                                                       {"topic": "panel/light", "kind": "panel", "text": ""}]}
    return {**s, "mode": "control", "desk_zones": ["m0001"], "bed_zones": ["m0002"], "light_entity": "sensor.lux", **more}


class Core:
    """Keeps what it was told; ``next`` = the outputs of the next call of a method."""
    made = []

    def __init__(self, state, now):
        self.state, self.told, self.next, self.boom = state, [], {}, set()
        Core.made.append(self)

    def _call(self, name, *args):
        self.told.append((name, *args[:-1]))
        if name in self.boom:
            raise RuntimeError("broken " + name)
        return self.next.pop(name, ())

    def of(self, name):
        return [t[1:] for t in self.told if t[0] == name]

    def export(self, now):
        return {"holds": {"sconce": 5}}

    def view(self, now):
        return R.CoreView("Now.", "Because.", "nobody", False, False, False, None, "none", "", None, tuple(R.LampView(r) for r in R.ROLES),
                          (("light_sensor", "No light.", "Why."),))


for name in ("configure", "on_sights", "on_lamp", "on_light", "on_mark", "on_label", "on_result", "tick", "release"):
    setattr(Core, name, lambda self, *args, _n=name: self._call(_n, *args))


def command(n=1, role="sconce", on=True, level=None, fade=0):
    return R.Command(n, role, "light.cornice" if role == "cornice" else "switch." + role, on, level, 0.0, fade, "S4")


class LayerRig(unittest.TestCase):
    made_up_core = True

    def setUp(self):
        quiet_logs(self)
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.sup = FakeSupervisor()
        self.addCleanup(self.sup.close)
        self.sup.obey = True
        self.sup.set("switch.sconce", "off")
        self.sup.set("light.cornice", "off", supported_features=0)
        self.sup.set("sensor.lux", "5")
        for target, name, value in ((roomlayer, "RoomLight", Core), (hastream, "WAITS_S", (0.02,)))[not self.made_up_core:]:
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.clock, self.events, self.paused = FakeClock(), queue.Queue(maxsize=200), False
        self.layers = []

    def make(self, stored=None, doc=DOC, token=TOKEN):
        if stored is not None:
            RoomStore(self.data).save_settings(stored)
        self.api = HaApi(token, self.sup.url)
        self.room = RoomLayer(self.api, None, self.events, FixedOffsetTime(0), RoomStore(self.data), clock_ms=self.clock.clock_ms,
                              monotonic=self.clock.monotonic, node_prefix="own")
        self.api.on_call = self.room.zone_call
        self.room.is_paused = lambda: self.paused
        self.changes = []
        self.room.topics_changed = lambda: self.changes.append(self.room.topics())
        self.addCleanup(self.room.stop)
        if doc is not None:
            self.room.set_map(doc, 0)
        self.room.start(0)
        self.core = self.room.core
        return self.room

    def pump(self):
        while not self.events.empty():
            self.events.get_nowait().run()

    def until(self, what, secs=5):
        end = time.monotonic() + secs
        while True:
            self.pump()
            if what():
                return
            self.assertLess(time.monotonic(), end, self.room.view)
            time.sleep(0.003)

    def tick(self, seconds=1.0, **states):
        self.clock.advance(seconds)
        states = states or {"s1": "live", "s2": "live"}
        self.room.tick(self.clock.clock_ms(), {k: SourceNow(k, v, None) for k, v in states.items()}, self.paused)

    def ready(self):
        self.until(lambda: ("on_mark", R.HaMark("back")) in self.core.told)

    def message(self, topic, payload=b"", channel="label", retain=False):
        self.room.on_message(SourceMessage("room", channel, topic, payload, retain, 0), 0)

    def threads(self):
        return sorted(t.name for t in threading.enumerate() if t.name.startswith("rzl-room"))

    def problems(self):
        return [p["id"] for p in self.room.view["problems"]]


class OffTest(LayerRig):
    def test_off_is_nothing(self):
        self.make()
        self.message("wall/topic")
        self.room.on_batch((R.Sight("s1", 1, 0, 0, 3),), 0)
        self.room.zone_call("switch.turn_on", {"entity_id": ["switch.sconce"]})
        for _ in range(12):
            self.tick()
        self.room.set_map(None, 0)
        self.assertEqual((self.threads(), self.room.topics(), self.changes, self.sup.paths, self.room.wants_sights), ([], (), [], [], False))
        self.assertTrue(self.events.empty())
        self.room.stop()
        self.assertFalse((self.data / "map").exists())
        self.assertEqual(set(self.room.view) | {"now_ms"}, set(R.LIVE_KEYS))
        self.assertEqual((self.room.view["active"], self.room.lamps_in_control()), ("off", frozenset()))

    def test_from_off_to_show_and_back(self):
        self.make()
        ok, now = self.room.apply(settings(mode="show"), 0, [])
        self.assertEqual((ok, now["rev"], now["mode"], self.room.active), (True, 1, "show", "show"))
        self.assertEqual(self.threads(), ["rzl-room-files", "rzl-room-ha"])
        self.ready()
        self.assertEqual(len(self.changes), 1)
        self.assertTrue(self.room.apply_mode("off", 1, [])[0])
        self.assertEqual((self.room.active, self.room.topics(), self.changes[-1]), ("off", (), ()))
        self.until(lambda: "rzl-room-ha" not in self.threads())
        self.assertTrue(self.room.apply_mode("show", 2, [])[0])
        self.until(lambda: self.core.of("on_mark").count((R.HaMark("back"),)) == 2)


class InForceTest(LayerRig):
    def test_what_is_in_force(self):
        self.make(settings())
        self.assertEqual(self.room.active, "control")
        self.assertEqual(self.room.lamps_in_control(), {"switch.sconce", "light.cornice"})
        self.assertEqual([a.zone for a in self.core.of("configure")[-1][1].bed], ["m0002"])
        self.paused = True
        self.tick()
        self.assertEqual((self.room.active, self.room.view["now"]), ("paused", "The room light is paused."))
        self.paused = False
        self.tick()
        self.room.set_map(doc_with({"action": "switch.turn_off", "target": {"entity_id": ["switch.sconce"]}, "data": {}}), 0)
        self.tick()
        self.assertEqual((self.room.active, self.problems()), ("show", ["lamp_in_lists", "light_sensor"]))
        self.assertEqual(self.room.now_in_force()[1][0]["path"], "zones/1/leave/steps/1")
        self.assertTrue(self.room.apply_mode("show", 0, [])[0])
        self.assertEqual((self.room.lamps_in_control(), self.problems()), (frozenset(), ["light_sensor"]))

    def test_waiting(self):
        self.make(settings(), doc=None)
        self.tick()
        self.assertEqual((self.room.active, self.problems()), ("waiting", ["no_map", "light_sensor"]))
        self.room.set_map(DOC, 0)
        self.assertEqual(self.room.active, "control")
        self.room.stop()
        self.make(settings(), token=None)
        self.tick()
        self.assertEqual((self.room.active, self.problems()[0], self.threads()), ("waiting", "no_access", ["rzl-room-files"]))
        self.room.stop()
        self.make({**settings(), "lamps": roomsettings.defaults()["lamps"]})
        self.tick()
        self.assertEqual((self.room.active, self.problems()[0]), ("waiting", "no_lamps"))

    def test_a_token_that_is_not_accepted(self):
        self.make(settings(), token="other")
        self.until(lambda: self.room.stream.trouble == "no_access")
        self.tick()
        self.assertEqual((self.room.active, self.problems()[0]), ("waiting", "no_access"))

    def test_an_area_that_is_known_later(self):
        doc = doc_with({"action": "light.turn_off", "target": {"area_id": ["living"]}, "data": {}})
        with mock.patch.object(HaApi, "catalog", side_effect=HaError("unreachable", "no")) as ask:
            self.make(settings(), doc=doc)
            self.assertEqual(self.room.active, "show")               # not in control before that is known
            for _ in range(40):
                self.tick()
                self.room._asking.join(5)
            self.assertEqual(ask.call_count, 2)                      # every 30 s
        self.assertIn("lists_unknown", self.problems())
        self.api._catalog = {"services": [], "devices": [], "areas": [], "entities": []}
        self.tick()
        self.assertEqual(self.room.active, "control")
        cat = {"services": [], "devices": [], "areas": [], "entities": [
            {"id": "light.cornice", "name": "Strip", "device_id": "d1", "area_id": "living"}, {"id": "switch.sconce", "name": "S", "device_id": "d2", "area_id": None}]}
        self.api._catalog = cat
        self.tick()
        self.assertEqual(self.room.active, "show")
        self.ready()
        self.core.told.clear()
        for target in ({"area_id": ["living"]}, {"device_id": "d2"}, {"entity_id": "switch.sconce"}, {"entity_id": ["light.x"]}, {"device_id": ["d9"]}, {}):
            self.room.zone_call("x.y", target)
        self.pump()
        self.assertEqual([m.roles for m, in self.core.of("on_mark")], [("cornice",), ("sconce",), ("sconce",)])

    def test_the_sensors(self):
        self.make(settings())
        for states, want in (({"s1": "live", "s2": "off"}, "live"), ({"s1": "off", "s2": "off"}, "off"), ({"s1": "off", "s2": "silent"}, "fault"),
                             ({"s1": "waiting", "s2": "warming_up"}, "fault"), ({"s3": "live"}, "fault")):
            self.tick(**states)
            self.assertEqual(self.core.of("tick")[-1], (want,), states)
        self.assertTrue(self.room.apply(settings(sources=["s2"]), 0, [])[0])
        self.tick(s1="live", s2="off")
        self.assertEqual(self.core.of("tick")[-1], ("off",))
        self.room.on_batch((R.Sight("s1", 1, 0, 0, 3), R.Sight("s2", 2, 0, 0, 3)), 0)
        self.assertEqual([s.source for s in self.core.of("on_sights")[-1][0]], ["s2"])
        self.assertEqual([t.topic for t in self.room.topics()], ["node_two/radar/ld2454/sighting", "panel/light", "wall/topic"])

    def test_topics_and_labels(self):
        self.make(settings())
        self.assertEqual([(t.topic, t.key, t.channel, t.qos, t.max_bytes) for t in self.room.topics()], [
            ("own/radar/ld2454/sighting", "room", "quick:s1", 0, 256), ("node_two/radar/ld2454/sighting", "room", "quick:s2", 0, 256),
            ("panel/light", "room", "label", 1, 1024), ("wall/topic", "room", "label", 1, 1024)])
        self.message("wall/topic", b"x", retain=True)
        self.message("wall/other", b"x")
        self.message("panel/light", b"\xffsunrise 30")
        self.message("panel/light", b"wave")
        self.assertEqual([m for m, in self.core.of("on_label")], [R.LabelSeen("cornice", "alarm"), R.LabelSeen("cornice", "panel")])
        s = settings()
        s["lamps"]["ceiling"] = {"entity_id": "switch.ceiling", "labels": [{"topic": "wall/topic", "kind": "voice", "text": ""}]}
        self.assertTrue(self.room.apply(s, 0, [])[0])
        self.message("wall/topic", b"x")
        self.assertEqual([m for m, in self.core.of("on_label")[2:]], [R.LabelSeen("ceiling", "voice"), R.LabelSeen("sconce", "wall")])

    def test_the_map_is_deleted(self):
        self.make(settings(sources=["s1"], rev=6))
        self.room.set_map(None, 0)
        s = json.loads((self.data / "map" / "room.json").read_text())
        self.assertEqual((s["rev"], s["mode"], s["desk_zones"], s["bed_zones"], s["sources"]), (7, "off", [], [], "auto"))
        self.assertEqual((s["lamps"]["sconce"]["entity_id"], self.room.active), ("switch.sconce", "off"))

    def test_a_zone_is_deleted(self):
        self.make(settings())
        doc = json.loads(json.dumps(DOC))
        del doc["zones"][1]
        self.room.set_map(doc, 0)
        self.tick()
        self.assertIn("The map has no zone Bed any more.", [p["text"] for p in self.room.view["problems"]])
        self.assertEqual((self.room.settings.bed_zones, self.core.of("configure")[-1][1].bed), (("m0002",), ()))


    def test_a_sensor_is_deleted(self):
        self.make(settings(sources=["s2"]))
        self.tick()
        self.assertNotIn("sensor_gone", self.problems())
        doc = json.loads(json.dumps(DOC))
        del doc["sources"][1]
        self.room.set_map(doc, 0)
        self.tick()
        self.assertIn("sensor_gone", self.problems())


class DoingTest(LayerRig):
    def test_a_command_is_sent_in_control_only(self):
        self.make(settings())
        self.ready()
        self.core.next["on_sights"] = (command(),)
        self.room.on_batch((R.Sight("s1", 1, 0, 0, 3),), 0)
        self.until(lambda: self.sup.calls)
        self.assertEqual(self.sup.calls, [("switch.turn_on", {"entity_id": "switch.sconce"})])
        self.until(lambda: self.core.of("on_result"))
        self.assertEqual(self.core.of("on_result"), [(R.Result(1, True),)])
        self.until(lambda: any(s.role == "sconce" and s.on and s.ctx.user == "supervisor" for s, in self.core.of("on_lamp")))
        self.assertFalse(any(m.kind == "zone_list" for m, in self.core.of("on_mark")))        # not taken for a list of a zone
        for prepare in (lambda: self.room.apply_mode("show", 0, []), lambda: setattr(self, "paused", True)):
            prepare()
            self.core.next["tick"] = self.core.next["on_sights"] = (command(2),)
            with self.assertLogs("radar_zone_learner.room", "ERROR"):
                self.room.on_batch((), 0)
                self.tick()
        time.sleep(0.05)
        self.assertEqual(len(self.sup.calls), 1)

    def test_the_pause_is_in_force_at_once_and_stops_a_fade(self):
        self.make(settings())
        self.ready()
        self.core.next["tick"] = (command(1, "cornice", level=100, fade=60_000),)
        self.tick()
        self.until(lambda: self.sup.calls)
        self.paused = True
        self.core.next["configure"] = (R.Halt("cornice"),)
        self.room.on_batch((), 0)
        self.assertEqual((self.room.active, self.core.of("configure")[-1][2]), ("paused", "paused"))
        n = len(self.sup.calls)
        time.sleep(1.8)                                              # a step of this fade is due every 1.5 s
        self.assertEqual(len(self.sup.calls), n)
        self.paused = False
        self.tick()
        self.assertEqual(self.room.active, "control")

    def test_log_and_state(self):
        self.make(settings())
        self.core.next["tick"] = (R.LogLine(5, "decision", "Somebody came in."), R.SaveState())
        self.tick()
        self.assertEqual(self.room.view["log"][0]["text"], "Somebody came in.")
        path = self.data / "map" / "room_state.json"
        self.until(path.exists)
        saved = json.loads(path.read_text())
        self.assertEqual(saved, {"schema": 1, "saved_ms": self.clock.wall_ms, "core": {"holds": {"sconce": 5}}})
        self.core.next["tick"] = (R.SaveState(),)
        with mock.patch.object(self.room.store, "put_state") as put:
            for _ in range(9):
                self.tick()
            put.assert_not_called()
            self.tick()
            put.assert_called_once()
        self.clock.advance(100)
        self.room.stop()
        self.assertEqual(json.loads(path.read_text())["saved_ms"], self.clock.wall_ms)
        self.make()
        self.assertEqual(self.core.state["holds"], {"sconce": 5})
        path.write_text('{"schema": 7, "core": {}}')
        self.room.stop()

    def test_a_full_queue_blocks_nobody_and_the_states_are_read_again(self):
        self.make(settings())
        self.ready()
        while not self.events.full():
            self.events.put(SimpleNamespace(run=lambda: None))
        self.sup.put("switch.sconce", "on")
        end = time.monotonic() + 3
        while not self.room.resync_wanted.is_set():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.005)
        self.room.zone_call("switch.turn_on", {"entity_id": ["switch.sconce"]})       # returns at once
        self.pump()
        self.assertFalse(any(s.on for s, in self.core.of("on_lamp")))
        self.tick()
        self.until(lambda: any(s.on and s.resync for s, in self.core.of("on_lamp")))

    def test_an_error_in_the_core_is_contained_and_logged_once(self):
        self.make(settings())
        self.ready()
        self.core.boom = {"tick", "on_lamp"}
        with self.assertLogs("radar_zone_learner.room", "ERROR") as logs:
            for _ in range(5):
                self.tick()
        self.assertEqual(len(logs.output), 1)
        self.sup.put("switch.sconce", "on")
        self.sup.put("sensor.lux", "9")
        self.until(lambda: (R.LightReading(9.0),) in self.core.of("on_light"))

    def test_home_assistant_is_down(self):
        self.make(settings())
        self.ready()
        self.sup.down = True
        self.sup.end_streams()
        self.until(lambda: (R.HaMark("lost"),) in self.core.of("on_mark"))
        self.tick()
        self.assertNotIn("ha_down", self.problems())
        self.tick(20)
        self.assertIn("ha_down", self.problems())
        self.sup.down = False
        self.until(lambda: self.core.of("on_mark")[-1] == (R.HaMark("back"),))
        self.until(lambda: self.room.stream.mode == "stream")
        self.tick()
        self.assertNotIn("ha_down", self.problems())
        self.assertEqual([x["text"] for x in self.room.view["log"][:2]], ["No longer: Home Assistant does not answer.", "Home Assistant does not answer."])

    def test_stop_is_quick_with_a_slow_home_assistant(self):
        self.make(settings())
        self.ready()
        self.sup.slow["light.turn_on"] = 1.0
        self.core.next["tick"] = (command(1, "cornice", level=100), command(2))
        self.tick()
        self.until(lambda: len(self.sup.calls) == 2)
        t = time.monotonic()
        self.room.stop()
        self.assertLess(time.monotonic() - t, 2.5)
        self.assertEqual(self.threads(), [])


class SavingTest(LayerRig):
    def test_conflict_bad_settings_and_a_full_disk(self):
        self.make(settings(mode="show", rev=4))
        self.assertEqual(self.room.apply(settings(), 3, [])[0], False)
        self.assertEqual(self.room.apply(settings(desk_zones=["m0009"]), 4, [])[0], False)
        with mock.patch.object(RoomStore, "save_settings", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            self.room.apply(settings(), 4, [])
        self.assertEqual((self.room.settings.rev, self.room.settings.mode, self.room.active), (4, "show", "show"))
        self.assertTrue(self.room.apply(settings(), 4, [])[0])
        self.assertEqual((self.room.view["rev"], self.room.view["mode"]), (5, "control"))

    def test_off_and_only_show_with_a_full_disk(self):
        self.make(settings(rev=4))
        api = RoomApi(self.room, self.api, lambda fn, *args: fn(*args))
        full = mock.patch.object(RoomStore, "save_settings", side_effect=OSError(28, "full"))
        for mode in ("show", "off"):
            with full, self.assertLogs("radar_zone_learner.room", "ERROR"):
                r = api.mode({"mode": mode})
            self.assertEqual((r.status, self.room.active, self.room.settings.mode, self.room.lamps_in_control()), (200, mode, mode, frozenset()))
            self.assertEqual([i["code"] for i in r.body["issues"]], ["not_stored"])
            self.assertIn("unsaved", self.problems())
        with full, self.assertLogs("radar_zone_learner.room", "ERROR"):
            self.assertEqual(api.mode({"mode": "show"}).status, 500)            # from off: this can wait
        self.assertEqual(self.room.active, "off")
        self.assertEqual(api.mode({"mode": "show"}).body["issues"], [])
        self.assertNotIn("unsaved", self.problems())

    def test_a_damaged_file(self):
        (self.data / "map").mkdir()
        (self.data / "map" / "room.json").write_text("{")
        self.make()
        self.assertEqual((self.room.active, self.problems(), self.threads()), ("off", ["file"], []))
        self.assertTrue(self.room.apply_mode("off", 0, [])[0])
        self.assertEqual(self.problems(), [])

    def test_settings_that_cannot_be_used_can_be_repaired_from_the_page(self):
        RoomStore(self.data).save_settings(settings())
        with mock.patch("radar_zone_learner.core.roomsettings.load", side_effect=OverflowError):
            self.make()
        self.assertIsNotNone(self.room.core)
        self.assertEqual((self.room.active, self.problems()), ("off", ["file"]))
        self.assertTrue((self.data / "map" / "room.json.corrupt").exists())
        self.assertTrue(self.room.apply(settings(), 0, [])[0])
        self.assertEqual(self.room.settings.mode, "control")
        self.assertNotIn("file", self.problems())


if __name__ == "__main__":
    unittest.main()

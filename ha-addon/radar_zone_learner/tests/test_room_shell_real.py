"""The shell with the real decisions: the app's own commands against presses at the wall, a lost connection, restarts, the pause; then the
whole way from the frames of a made-up radar to a call in a made-up Home Assistant, and the page's requests."""
import json
import threading
import time
import unittest
from unittest import mock

from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.shell import hastream
from radar_zone_learner.shell.editor_wiring import wire_editor
from radar_zone_learner.shell.haapi import HaApi
from radar_zone_learner.shell.roomstore import RoomStore
from radar_zone_learner.core.types import FixedOffsetTime
from tests.fake_supervisor import TOKEN, FakeSupervisor
from tests.test_edmap_flat import SIT, FlatRig, walk
from tests.test_room_shell_layer import LayerRig, settings

DOOR = (R.Sight("s1", 1, 500, 500, 3),)


class RealRig(LayerRig):
    made_up_core = False

    def setUp(self):
        super().setUp()
        self.clock.wall_ms += 18 * 3600 * 1000                       # an evening

    def make(self, stored=None, **kw):
        out = super().make(stored, **kw)
        self.until(lambda: self.room.active in ("off", "waiting") or (self.room.stream.mode == "stream" and self.lamp("sconce")["available"]))
        return out

    def quiet_time(self, seconds, step=1.0):
        for _ in range(int(seconds / step)):
            self.tick(step)
            self.pump()

    def empty_room(self):
        """Nobody for longer than the grace after the start and ``empty_min``."""
        self.quiet_time(16 * 60)
        self.assertTrue(self.room.view["empty"])

    def arrive(self):
        self.room.on_batch(DOOR, 0)
        self.until(lambda: "switch.turn_on" in self.sup.names())
        self.until(lambda: self.lamp("sconce")["on"])

    def lamp(self, role):
        self.room._make_view()
        return next(x for x in self.room.view["lamps"] if x["role"] == role)

    def lines(self, kind):
        return [x for x in self.room.store.tail(100) if x["kind"] == kind]

    def press(self, eid, state, ctx=("press", None, None), **attributes):
        n = len(self.room.store.tail(500))
        self.sup.put(eid, state, ctx=ctx, **attributes)
        self.until(lambda: len(self.room.store.tail(500)) > n)


class HandTest(RealRig):
    def setUp(self):
        super().setUp()
        self.make(settings(standby=False))
        self.empty_room()
        self.assertEqual(self.sup.calls, [])

    def test_the_echo_of_a_command_is_not_a_press_and_a_press_seconds_later_is_one(self):
        self.arrive()
        self.assertEqual(self.lines("change"), [])                   # the echo carries a user of Home Assistant and is still the app's
        self.assertEqual((self.lamp("sconce")["kind"], self.lamp("sconce")["held"]), ("arrival", False))
        self.quiet_time(3)
        self.press("switch.sconce", "off")                           # by habit: obeyed, no hold
        self.assertEqual([(x["origin"], x["on"]) for x in self.lines("change")], [("unknown", False)])
        self.assertEqual((self.lamp("sconce")["on"], self.lamp("sconce")["held"]), (False, False))
        self.quiet_time(2)
        self.press("switch.sconce", "on", ("tap", None, "someone"))
        self.assertEqual((self.lines("change")[0]["origin"], self.lamp("sconce")["held"]), ("ha_user", True))
        self.assertEqual(self.sup.names(), ["switch.turn_on"])

    def test_a_press_before_the_echo(self):
        """The lamp is slow; somebody presses while the call is on its way."""
        self.sup.obey = False
        self.room.on_batch(DOOR, 0)
        self.until(lambda: self.sup.calls)
        self.sup.put("switch.sconce", "on", ctx=("call1", None, "supervisor"))
        self.sup.put("switch.sconce", "off", ctx=("wall", None, None))
        self.sup.put("switch.sconce", "on", ctx=("wall", None, None))
        self.until(lambda: self.lamp("sconce")["on"] and len(self.lines("change")) >= 1)
        self.assertNotIn("switch.turn_off", self.sup.names())

    def test_off_by_hand_while_a_step_of_a_fade_is_on_its_way(self):
        """The call that is under way switches the lamp on again: it must go off again, and stay off."""
        self.arrive()
        desk = (R.Sight("s1", 1, 60, 30, 3),)

        def sit(until, step=0.05):
            end = time.monotonic() + 10
            while not until() and time.monotonic() < end:
                self.room.on_batch(desk, 0)
                self.tick(step)
                self.pump()
                time.sleep(0.02)
            self.assertTrue(until())
        self.sup.slow["light.turn_on"] = 0.4
        sit(lambda: "light.turn_on" in self.sup.names(), 1.0)
        sit(lambda: self.sup.names().count("light.turn_on") >= 4)        # it came a moment ago and is carried out in 0.4 s
        self.sup.put("light.cornice", "off", ctx=("wall", None, None), brightness=None)
        sit(lambda: "light.turn_off" in self.sup.names())
        sit(lambda: self.sup.states["light.cornice"][0] == "off")
        end = time.monotonic() + 1.5
        sit(lambda: time.monotonic() > end)
        self.assertEqual(self.sup.states["light.cornice"][0], "off")
        self.assertEqual(self.sup.names().count("light.turn_off"), 1)
        self.assertEqual([x["on"] for x in self.lines("change")], [False])
        self.assertTrue(self.lamp("cornice")["held"])

    def second_try_pending(self):
        """The call got no answer, the lamp is on all the same: done for the core, while the drive waits to try again."""
        self.sup.refuse["switch.turn_on"] = (504, "")
        self.room.on_batch(DOOR, 0)
        self.until(lambda: "switch.turn_on" in self.sup.names())
        self.sup.put("switch.sconce", "on", ctx=("w", None, None))
        self.until(lambda: self.lamp("sconce")["on"] and self.room.core.lamps["sconce"].sent[-1].done)
        return self.sup.names().count("switch.turn_on")

    def later(self, secs=2.6):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            self.pump()
            time.sleep(0.01)
        return self.sup.names().count("switch.turn_on")

    def test_no_second_try_once_it_only_shows(self):
        n = self.second_try_pending()
        self.assertTrue(self.room.apply_mode("show", self.room.settings.rev, [])[0])
        self.assertEqual((self.later(), self.room.active), (n, "show"))

    def test_no_second_try_in_a_pause(self):
        n = self.second_try_pending()
        self.paused = True
        self.tick()
        self.assertEqual((self.later(), self.room.active), (n, "paused"))

    def test_no_second_try_after_a_hand_off(self):
        n = self.second_try_pending()
        self.press("switch.sconce", "off", ("w2", None, None))
        self.assertEqual((self.later(), self.sup.states["switch.sconce"][0]), (n, "off"))

    def test_a_press_that_was_missed_while_the_connection_was_gone(self):
        self.arrive()
        self.quiet_time(60)
        with mock.patch.object(type(self.room.stream._lines), "readline", side_effect=ConnectionResetError):
            self.sup.set("switch.sconce", "off", ctx=("press", None, None))
            self.room.stream._lines.wake()
            self.until(lambda: not self.lamp("sconce")["on"])
        self.assertTrue(self.lamp("sconce")["held"])
        self.assertEqual(self.lines("change")[0]["origin"], "unknown")

    def test_home_assistant_restarts(self):
        """Lamps that change with a restart are nobody's doing."""
        self.arrive()
        self.quiet_time(60)
        self.sup.down = True
        self.sup.end_streams()
        self.until(lambda: self.room.stream.mode == "down")
        self.quiet_time(30)
        n = len(self.sup.calls)
        self.sup.set("switch.sconce", "unavailable")
        self.sup.down = False
        self.until(lambda: not self.lamp("sconce")["available"])
        self.sup.put("switch.sconce", "off", ctx=("boot", None, None))
        self.until(lambda: self.lamp("sconce")["available"])
        self.sup.put("light.cornice", "on", ctx=("boot", None, None), brightness=100)
        self.until(lambda: self.lamp("cornice")["on"])
        self.assertEqual((self.lamp("sconce")["held"], self.lamp("cornice")["held"]), (False, False))
        self.quiet_time(5)
        self.assertEqual(len(self.sup.calls), n)

    def test_a_wall_label_and_a_foreign_automation(self):
        self.arrive()
        self.quiet_time(30)
        self.message("wall/topic", b"1")
        self.press("switch.sconce", "off")
        self.assertEqual(self.lines("change")[0]["origin"], "wall")
        self.sup.say("automation_triggered", {"name": "Evening light"}, {"id": "auto", "parent_id": None, "user_id": None})
        self.press("light.cornice", "on", ("auto", None, None), brightness=200)
        self.assertEqual((self.lines("conflict")[0]["origin"], self.lines("conflict")[0]["name"]), ("automation", "Evening light"))
        self.assertFalse(self.lamp("cornice")["held"])
        self.tick()
        self.assertIn("conflict-cornice", self.problems())

    def test_a_list_of_a_zone_that_calls_a_lamp(self):
        self.api.call("light.turn_on", {"entity_id": ["light.cornice"]}, {"brightness_pct": 50})
        self.until(lambda: self.lamp("cornice")["on"])
        self.until(lambda: self.lines("conflict"))
        self.assertEqual(self.lines("conflict")[0]["origin"], "zone_list")

    def test_the_app_restarts_with_a_hold(self):
        self.arrive()
        self.quiet_time(30)
        self.press("light.cornice", "on", brightness=128)
        self.assertTrue(self.lamp("cornice")["held"])
        self.quiet_time(12)
        n = len(self.sup.calls)
        self.room.stop()
        self.pump()
        self.clock.advance(40)
        self.make()
        self.quiet_time(5)
        self.assertEqual((self.lamp("cornice")["held"], self.lamp("sconce")["held"], self.lamp("sconce")["kind"]), (True, False, "arrival"))
        self.assertEqual(len(self.sup.calls), n)                     # and nothing is switched because of it

    def test_the_pause(self):
        self.paused = True
        self.room.on_batch(DOOR, 0)
        self.assertEqual(self.room.active, "paused")
        for _ in range(720):
            self.tick(5)
            self.pump()
        self.assertEqual(self.sup.calls, [])
        self.paused = False
        self.quiet_time(3)
        self.assertEqual(self.sup.calls, [])

    def test_home_assistant_refuses_or_is_slow(self):
        self.sup.refuse["switch.turn_on"] = (400, "no")
        self.room.on_batch(DOOR, 0)
        self.until(lambda: self.sup.calls)
        self.until(lambda: "lamp-sconce" in self.problems() or self.tick(0.01))
        self.assertIn("lamp-sconce", self.problems())
        n = len(self.sup.calls)
        self.quiet_time(20)
        self.assertEqual(len(self.sup.calls), n)


class ShowTest(RealRig):
    def test_show_decides_and_logs_and_switches_nothing(self):
        texts = []
        for mode in ("show", "control"):
            self.make(settings(mode=mode, standby=True))
            self.sup.calls.clear()
            self.empty_room()
            self.room.on_batch(DOOR, 0)
            self.until(lambda: any(x["rule"] == "S4" for x in self.lines("switch")))
            texts.append([(x["rule"], x["role"], x["on"], x["level"]) for x in self.lines("switch")])
            if mode == "show":
                self.assertEqual([p for p in self.sup.paths if "/services/" in p], [])
                self.assertTrue(self.lamp("sconce")["would"])
            else:
                self.until(lambda: "switch.turn_on" in self.sup.names())
            self.room.stop()
            self.pump()
            for f in (self.data / "map").iterdir():
                f.unlink()
        self.assertEqual(texts[0], texts[1])
        self.assertEqual(texts[0][-1][:3], ("C11", "cornice", True))


class HomeRig(FlatRig):
    """The app as ``service.main`` wires it, with the flat of the editor's tests; the test is the worker thread."""

    def wire(self):
        self.sup = FakeSupervisor()
        self.addCleanup(self.sup.close)
        self.sup.obey = True
        self.sup.set("switch.sconce", "off")
        self.sup.set("light.cornice", "off", supported_features=32)
        self.sup.set("sensor.lux", "5")
        p = mock.patch.object(hastream, "WAITS_S", (0.02,))
        p.start()
        self.addCleanup(p.stop)
        self.http = wire_editor(self.layer, self.mqtt, self.events, self.settings, FixedOffsetTime(0), api=HaApi(TOKEN, self.sup.url),
                                clock_ms=self.clock.clock_ms, monotonic=self.clock.monotonic)
        self.api, self.room_api, self.room = self.http.map_api, self.http.room_api, self.layer.room
        for part in (self.api, self.room_api, self.http.actions_api):
            part.call = lambda fn, *a: fn(*a)
        self.addCleanup(lambda: self.layer.shutdown(self.clock.clock_ms()))

    def post(self, path, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        r = self.http.post(path, data)
        return r.status, r.body

    def get(self, path, **query):
        r = self.http.get(path, {k: [v] for k, v in query.items()})
        return r.status, r.body

    def until(self, what, secs=5):
        end = time.monotonic() + secs
        while True:
            self.pump()
            if what():
                return
            self.assertLess(time.monotonic(), end, self.room.view)
            time.sleep(0.001)

    def wanted(self, **more):
        return settings(**{"bed_zones": [], "empty_min": 5, "standby": False, **more})

    def set_up_room(self, **more):
        self.start_flat()
        status, body = self.post("api/room", {"rev": 0, "settings": self.wanted(**more)})
        self.assertEqual(status, 200, body)
        self.until(lambda: self.room.stream is not None and self.room.stream.mode == "stream")
        self.pump()

    def step(self):
        self.clock.advance(0.5)
        for n in self.nodes:
            n.step(self.people)
        self.svc.step(0)
        self.pump()


class EndToEndTest(HomeRig, unittest.TestCase):
    def tearDown(self):
        self.assertEqual((self.svc.shell_errors, self.svc.core_errors, getattr(self.learner, "tap_errors", 0)), (0, 0, 0))

    def test_from_the_frames_to_the_lamp(self):
        self.set_up_room()
        self.run_s(320)
        self.assertTrue(self.get("api/room/live")[1]["empty"])
        self.assertEqual(self.sup.calls, [])
        self.enter(walk(*SIT, stay=60))
        for _ in range(8):
            t = time.perf_counter()
            self.step()
            if any(x["rule"] == "S4" for x in self.room.store.tail(5)):
                break
        while not self.sup.calls and time.perf_counter() - t < 2:
            time.sleep(0.0005)
        took = time.perf_counter() - t
        self.assertEqual(self.sup.calls, [("switch.turn_on", {"entity_id": "switch.sconce"})])
        self.assertLess(took, 0.1)

    def test_the_quick_message_is_faster_than_the_frames(self):
        self.set_up_room()
        self.run_s(320)
        payload = {"v": 1, "b": "000000a0", "n": 4, "t": int((self.clock.mono - self.nodes[0].t0) * 1000), "s": 5, "a0": 230, "a1": 30, "q": 45200,
                   "p": [0, 100, 1500, -35]}
        topic = self.settings_prefix() + "/radar/ld2454/sighting"
        self.assertIn((topic, 0), self.client.subscriptions)
        self.client.fire_message(topic, json.dumps(payload).encode(), retain=True)
        self.client.fire_message(topic, b"{")
        self.pump()
        self.assertEqual(self.sup.calls, [])
        t = time.perf_counter()
        self.client.fire_message(topic, json.dumps(payload).encode())
        self.pump()
        while not self.sup.calls and time.perf_counter() - t < 2:
            time.sleep(0.0005)
        took = time.perf_counter() - t
        self.assertEqual(self.sup.names(), ["switch.turn_on"])
        self.assertLess(took, 0.1)

    def settings_prefix(self):
        return self.layer.node_prefix

    def test_the_switch_zone_actions_stops_it(self):
        self.set_up_room()
        self.run_s(320)
        self.client.fire_message("radar_zones/map/actions/set", b"OFF")
        self.pump()
        self.enter(walk(*SIT, stay=60))
        self.run_s(10)
        self.assertEqual((self.sup.calls, self.get("api/room/live")[1]["active"]), ([], "paused"))

    def test_without_settings_there_is_nothing_of_it(self):
        self.start_flat()
        self.run_s(5)
        self.assertFalse([p for p in self.sup.paths if "/stream" in p or "/states/" in p or "/services/" in p])       # the catalogue only
        self.assertFalse([t for t in threading.enumerate() if t.name.startswith("rzl-room")])
        self.assertFalse([t for t, _ in self.client.subscriptions if "sighting" in t])
        self.assertFalse(list((self.dir / "map").glob("room*")))
        self.assertEqual(self.get("api/room/live")[1]["active"], "off")


class RoutesTest(HomeRig, unittest.TestCase):
    def use(self, target, action="light.turn_off"):
        """The stored map with a list that switches a lamp."""
        doc = json.loads(json.dumps(self.layer.doc))
        doc["zones"][0]["leave"]["steps"] = [{"action": action, "target": target, "data": {}}]
        return self.post("api/map", {"rev": self.layer.doc["rev"], "force": False, "map": doc})

    def test_keys_and_a_save(self):
        self.start_flat()
        status, body = self.get("api/room")
        self.assertEqual((status, set(body), set(body["settings"]), set(body["defaults"]), set(body["live"])),
                         (200, set(R.ROOM_KEYS), set(R.SETTINGS_KEYS), set(R.SETTINGS_KEYS), set(R.LIVE_KEYS)))
        json.dumps(body, allow_nan=False)
        kept = (self.dir / "map" / "map.json").read_bytes()
        for bad in ({}, {"rev": -1}, {"rev": True}, {"rev": "0"}):
            self.assertEqual(self.post("api/room", bad)[1]["error"], "bad_rev")
        self.assertEqual(self.post("api/room", {"rev": 0, "settings": 5})[0], 422)
        status, body = self.post("api/room", {"rev": 0, "settings": self.wanted(dark_below_lx=0)})
        self.assertEqual((status, body["issues"][0]["path"]), (422, "dark_below_lx"))
        self.assertFalse((self.dir / "map" / "room.json").exists())
        status, body = self.post("api/room", {"rev": 0, "settings": self.wanted()})
        self.assertEqual((status, body["settings"]["rev"], [i["code"] for i in body["issues"]]), (200, 1, ["no_bed"]))
        status, body = self.post("api/room", {"rev": 0, "settings": self.wanted()})
        self.assertEqual((status, body["error"], body["settings"]["rev"]), (409, "conflict", 1))
        with mock.patch.object(RoomStore, "save_settings", side_effect=OSError(28, "x")):
            self.assertEqual(self.post("api/room", {"rev": 1, "settings": self.wanted()})[1]["error"], "not_stored")
        for mode in ("show", "off", "control"):
            status, body = self.post("api/room/mode", {"mode": mode})
            self.assertEqual((status, body["settings"]["mode"]), (200, mode))
        self.assertEqual(self.post("api/room/mode", {"mode": "x"})[0], 400)
        for role, want in (("sconce", 200), (None, 200), ("x", 400), (5, 400), ([], 400)):
            self.assertEqual(self.post("api/room/auto", {"role": role})[0], want)
        self.assertEqual(self.post("api/room/auto", {})[0], 400)
        self.assertGreater(len(self.get("api/room/log")[1]["log"]), 0)
        self.assertEqual(len(self.get("api/room/log", n="1")[1]["log"]), 1)
        for n in ("0", "501", "x", "-1", "1.5"):
            self.assertEqual(self.get("api/room/log", n=n)[0], 400)
        self.assertEqual((self.dir / "map" / "map.json").read_bytes(), kept)
        self.assertEqual(json.loads((self.dir / "map" / "room.json").read_text())["rev"], 4)

    def test_a_topic_of_the_app_is_no_label(self):
        self.start_flat()
        s = self.wanted()
        topic = self.topics.frames
        s["lamps"]["sconce"]["labels"][0]["topic"] = topic
        self.assertEqual(self.post("api/room", {"rev": 0, "settings": s})[0], 422)
        (self.dir / "map" / "room.json").write_text(json.dumps({**s, "mode": "show"}))
        self.room._start()                                           # an edited file: the learner keeps its topic
        with self.assertNoLogs("radar_zone_learner.map", "ERROR"):
            self.layer._set_topics()
        self.assertNotIn((topic, 1), self.client.subscriptions)

    def test_a_lamp_in_a_list_of_a_zone(self):
        self.start_flat()
        self.sup.states["light.cornice"] = ("off", "Strip")
        self.assertEqual(self.use({"entity_id": ["light.cornice"]})[0], 200)
        status, body = self.post("api/room", {"rev": 0, "settings": self.wanted()})
        self.assertEqual((status, body["error"], body["uses"][0]["path"]), (409, "lamp_in_lists", "zones/0/leave/steps/0"))
        self.assertEqual(self.post("api/room", {"rev": 0, "settings": self.wanted(mode="show")})[0], 200)
        self.assertEqual([u["zone_name"] for u in self.get("api/room")[1]["uses"]], ["Sofa"])
        self.assertEqual(self.post("api/room/mode", {"mode": "control"})[1]["error"], "lamp_in_lists")
        self.assertEqual(self.use({"entity_id": ["light.two"]})[0], 200)
        self.assertEqual(self.post("api/room/mode", {"mode": "control"})[0], 200)
        status, body = self.use({"entity_id": ["light.cornice"]})
        self.assertEqual((status, body["issues"][-1]["code"], body["issues"][-1]["path"]), (422, "room_lamp", "zones/0/leave/steps/0"))
        self.assertIn("Strip is controlled on the page Room", body["text"])
        self.assertEqual(self.use({"entity_id": ["light.two"]})[0], 200)

    def test_without_the_catalogue(self):
        self.start_flat()
        self.sup.down = True
        self.room_api.api._catalog = None
        status, body = self.post("api/room", {"rev": 0, "settings": self.wanted()})
        self.assertEqual((status, [i["code"] for i in body["issues"]]), (200, ["no_bed", "no_catalog"]))

    def test_a_zone_that_is_gone_does_not_keep_the_mode(self):
        self.set_up_room(desk_zones=["m0002"], sources=["s2"])
        doc = json.loads(json.dumps(self.layer.doc))
        del doc["zones"][1], doc["sources"][1]
        self.assertEqual(self.post("api/map", {"rev": doc["rev"], "force": False, "map": doc})[0], 200)
        for mode in ("show", "control", "off"):
            self.assertEqual(self.post("api/room/mode", {"mode": mode})[0], 200, mode)
        self.assertEqual(self.room.settings.desk_zones, ("m0002",))

    def test_delete_map(self):
        self.set_up_room()
        self.assertEqual(self.post("api/map/delete", {"rev": self.layer.doc["rev"]})[0], 200)
        s = json.loads((self.dir / "map" / "room.json").read_text())
        self.assertEqual((s["mode"], s["desk_zones"], s["lamps"]["sconce"]["entity_id"]), ("off", [], "switch.sconce"))
        self.assertFalse([t for t in self.room.topics()])


class SocketTest(HomeRig, unittest.TestCase):
    """The page's way, over a socket: the token and the sizes."""

    def test_token_and_size(self):
        import http.client
        from radar_zone_learner.shell.webpage import PageServer
        srv = PageServer(self.layer, 0, "127.0.0.1")
        srv.editor = self.http
        self.assertTrue(srv.start())
        self.addCleanup(srv.stop)

        def ask(path, body, token):
            c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
            try:
                c.request("POST", "/" + path, body, {"X-RZL-Token": token})
                r = c.getresponse()
                return r.status, r.read()
            finally:
                c.close()
        for path in ("api/room", "api/room/mode", "api/room/auto"):
            self.assertEqual(ask(path, b"{}", "x")[0], 403)
            self.assertEqual(ask(path, b"{", self.http.token)[0], 400)
        self.assertEqual(ask("api/room", b" " * (R.MAX_ROOM_BYTES + 1), self.http.token)[0], 413)
        self.assertEqual(ask("api/room/auto", b" " * 4097, self.http.token)[0], 413)
        self.assertNotIn(TOKEN.encode(), json.dumps(self.get("api/room")[1]).encode())


if __name__ == "__main__":
    unittest.main()

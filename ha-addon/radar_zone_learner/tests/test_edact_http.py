"""Map editor, part B: the real client, runner and routes against the made-up Supervisor (``tests/fake_supervisor.py``)."""
import json
import logging
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from radar_zone_learner.core import Learner
from radar_zone_learner.core.maptypes import MapZoneEvent, ZoneNow
from radar_zone_learner.core.maplearn import MapLearning
from radar_zone_learner.core.params import DEFAULT_PARAMS
from radar_zone_learner.core.types import FixedOffsetTime
from radar_zone_learner.shell.actions import ActionRunner
from radar_zone_learner.shell.api_actions import ActionsApi
from radar_zone_learner.shell.editor_http import EditorHttp
from radar_zone_learner.shell.editor_wiring import wire_editor
from radar_zone_learner.shell.haapi import HaApi, HaError
from radar_zone_learner.shell.maplayer import MapLayer
from tests import editor_fixtures as F
from tests._tmp import tmpdir
from tests.fake_supervisor import TOKEN, FakeSupervisor
from tests.p7s_harness import P7Harness


def keys(value, path=""):
    """The names in a JSON value, without what is in free data."""
    if isinstance(value, dict):
        return {k: keys(v) for k, v in value.items()}
    return type(value).__name__ if not isinstance(value, list) else [keys(value[0])] if value else []


class Base(unittest.TestCase):
    def setUp(self):
        self.ha = FakeSupervisor()
        self.addCleanup(self.ha.close)
        self.api = HaApi(TOKEN, self.ha.url)


class ClientTest(Base):
    def test_catalogue(self):
        c = self.api.catalog()
        example = F.example_catalog()
        self.assertEqual(set(c), set(example))
        for key in ("services", "entities", "devices", "areas"):
            self.assertEqual(set(c[key][0]) - {"features", "color_modes"}, set(example[key][0]) - {"features", "color_modes"}, key)
        by = {s["id"]: s for s in c["services"]}
        self.assertEqual(set(by), {"light.turn_on", "light.turn_off", "scene.turn_on", "media_player.turn_off", "notify.phone",
                                   "homeassistant.restart", "weather.get"})
        on = by["light.turn_on"]
        self.assertEqual([(f["key"], f["name"], f["advanced"]) for f in on["fields"]],
                         [("brightness_pct", "Brightness", False), ("flash", "Flash", True)])
        self.assertEqual(set(on["fields"][0]), set(example["services"][0]["fields"][0]))
        self.assertEqual((by["light.turn_off"]["name"], by["light.turn_off"]["target"]), ("Turn off", {"entity": [{"domain": ["light"]}]}))
        self.assertIsNone(by["notify.phone"]["target"])
        ents = {e["id"]: e for e in c["entities"]}
        self.assertEqual(ents["light.lamp"], {"id": "light.lamp", "name": "Floor lamp", "area_id": "living", "device_id": "dev1", "state": "on"})
        self.assertEqual(ents["light.two"]["name"], "Second lamp")
        self.assertEqual(ents["scene.tv"]["state"], "scening")
        self.assertEqual((c["devices"], c["areas"]), ([{"id": "dev1", "name": "Lamp device", "area_id": "living"}],
                                                      [{"id": "living", "name": "Living room"}]))

    def test_what_an_entity_can_do(self):
        self.ha.attributes = {"light.lamp": {"supported_features": 44, "supported_color_modes": ["brightness", 5, "x" * 99]},
                              "light.two": {"supported_features": True, "supported_color_modes": "brightness", "device_class": 5}, "scene.tv": {"supported_features": -1},
                              "switch.x": {"device_class": "outlet"}}
        ents = {e["id"]: e for e in self.api.catalog()["entities"]}
        self.assertEqual((ents["light.lamp"]["features"], ents["light.lamp"]["color_modes"][0], len(ents["light.lamp"]["color_modes"])), (44, "brightness", 2))
        self.assertLessEqual(len(ents["light.lamp"]["color_modes"][1]), 32)
        for e in ("light.two", "scene.tv"):
            self.assertFalse({"features", "color_modes", "device_class"} & set(ents[e]), e)
        self.assertEqual(ents["switch.x"]["device_class"], "outlet")

    def test_cache(self):
        self.api.catalog()
        n = len(self.ha.paths)
        self.api.catalog()
        self.assertEqual(len(self.ha.paths), n)
        self.api.catalog(fresh=True)
        self.assertGreater(len(self.ha.paths), n)

    def test_without_the_registries_entities_are_left(self):
        self.ha.registries = False
        with self.assertLogs("radar_zone_learner.haapi"):
            c = self.api.catalog()
        self.assertEqual((c["ok"], c["devices"], c["areas"], len(c["entities"])), (True, [], [], 6))
        self.assertIn("choose entities", c["text"])

    def test_answers_that_are_not_as_expected(self):
        for services in ({}, [5, {"domain": "x"}, {"domain": "a", "services": {"b": None, "c": {"fields": {"d": 5}, "target": 3}}}], None):
            self.ha.services = services
            self.assertTrue(self.api.catalog(True)["ok"])

    def kind(self, fn, *args):
        with self.assertRaises(HaError) as got:
            fn(*args)
        self.assertNotIn(TOKEN, got.exception.text + repr(got.exception) + str(got.exception.__cause__))
        return got.exception.kind

    def test_errors(self):
        call = ("light.turn_on", {}, {})
        self.ha.down = True
        self.assertEqual(self.kind(self.api.call, *call), "unreachable")
        self.ha.down = False
        self.ha.refuse["light.turn_on"] = (400, "bad value\n" + TOKEN)
        self.assertEqual(self.kind(self.api.call, *call), "refused")
        self.ha.cut.add("scene.turn_on")
        self.assertEqual(self.kind(self.api.call, "scene.turn_on", {}, {}), "unsure")
        self.assertEqual(self.kind(self.api.render, "boom {{ x }}", {}), "refused")
        self.assertEqual(self.kind(HaApi("other", self.ha.url).catalog), "no_access")
        self.assertEqual(self.kind(HaApi(None, self.ha.url).catalog), "no_access")
        self.assertEqual(self.kind(HaApi(TOKEN, "http://127.0.0.1:9/").call, *call), "unreachable")

    def test_a_long_action_goes_on_by_itself(self):
        self.ha.gate = threading.Event()
        self.api.call_timeout_s = 0.2
        self.assertIn("Still running", self.api.call("light.turn_on", {}, {}))
        self.assertEqual(self.ha.names(), ["light.turn_on"])                    # once

    def test_call_body_states_and_template(self):
        self.api.call("light.turn_on", {"entity_id": ["light.lamp"]}, {"brightness_pct": 5})
        self.assertEqual(self.ha.calls, [("light.turn_on", {"entity_id": ["light.lamp"], "brightness_pct": 5})])
        self.assertEqual(self.api.states(["sun.sun", "a.gone", "../x"]), {"sun.sun": "below_horizon"})
        self.assertEqual(self.api.render("in {{ zone }}", {"zone": "Sofa"}), "in Sofa")
        self.api.catalog()
        self.api.call("weather.get", {}, {})
        self.assertIn("/core/api/services/weather/get?return_response", self.ha.paths)


class RoutesTest(Base):
    def setUp(self):
        super().setUp()
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "map").mkdir()
        self.settings = types.SimpleNamespace(allow_system_actions=False, data_dir=self.dir)
        self.make()

    def make(self):
        self.runner = ActionRunner(self.api, FixedOffsetTime(0), self.dir, clock_ms=lambda: time.time_ns() // 1_000_000, monotonic=time.monotonic)
        self.learning = MapLearning(FixedOffsetTime(0), lambda: None, lambda d: None)
        self.side = ActionsApi(self.runner, self.learning, self.api, self.settings, lambda fn, *a: fn(*a))
        self.http = EditorHttp(F.FakeMapApi(), self.side, "0")
        self.addCleanup(self.runner.stop)

    def post(self, path, body):
        r = self.http.post(path, json.dumps(body).encode())
        return r.status, json.loads(r.data())

    def doc(self, enter=(), leave=()):
        d = F.example_map()
        z = d["zones"][0]
        z["enter"] = {"conditions": [], "steps": list(enter)}
        z["leave"].update(steps=list(leave), conditions=[])
        d["zones"] = [z]
        return d

    def until(self, fn):
        end = time.monotonic() + 5
        while not fn():
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.01)

    LAMP = {"action": "light.turn_on", "target": {"entity_id": ["light.lamp"]}, "data": {}}
    OFF = {"action": "light.turn_off", "target": {"entity_id": ["light.lamp"]}, "data": {}}

    def test_catalogue_route(self):
        body = json.loads(self.http.get("api/catalog", {}).data())
        self.assertNotIn("homeassistant.restart", [s["id"] for s in body["services"]])
        self.settings.allow_system_actions = True
        body = json.loads(self.http.get("api/catalog", {}).data())
        self.assertIn("homeassistant.restart", [s["id"] for s in body["services"]])
        self.ha.down = True
        r = self.http.get("api/catalog", {"fresh": ["1"]})
        self.assertEqual((r.status, r.body["ok"], r.body["error"]), (200, False, "unreachable"))
        self.api._token = None
        self.assertEqual(self.http.get("api/catalog", {"fresh": ["1"]}).body["error"], "no_access")

    def test_check(self):
        status, body = self.post("api/check", {"steps": [{"service": "light.turn_on", "target": {"entity_id": "light.lamp"}}, {"delay": "00:10"}],
                                               "conditions": []})
        self.assertEqual((status, body["ok"], body["steps"][0], body["texts"]),
                         (200, True, self.LAMP, ["Light: Turn on (Floor lamp)", "Wait 10 minutes"]))
        status, body = self.post("api/check", {"steps": [{"action": "light.no"}, {"choose": []}]})
        self.assertEqual((body["ok"], [i["path"] for i in body["issues"]], body["steps"]),
                         (False, ["steps/1", "steps/0/action"][::-1], [{"action": "light.no"}, {"choose": []}]))
        for junk in ({}, {"steps": 5}, {"conditions": {"a": 1}}):
            self.assertEqual(self.post("api/check", junk)[0], 200)

    def test_check_zones(self):
        doc, issues = self.side.check_zones(self.doc([{"service": "light.turn_on", "entity_id": "light.lamp"}]), None)
        self.assertEqual((doc["zones"][0]["enter"]["steps"], doc["rev"], issues), ([self.LAMP], 17, []))
        bad, issues = self.side.check_zones(self.doc([{"action": "homeassistant.restart"}]), doc)
        self.assertIsNone(bad)
        self.assertEqual((issues[0].path, issues[0].code), ("zones/0/enter/steps/0/action", "blocked"))
        self.ha.down = True
        self.api._catalog = None
        self.assertEqual(self.side.check_zones(doc, doc), (doc, []))                          # the shape can be saved
        self.assertEqual(self.side.check_zones(self.doc([self.LAMP], [self.OFF]), doc)[1][0].code, "no_catalog")

    def test_a_service_made_a_moment_ago_is_found(self):
        self.api.catalog()
        self.ha.services.append({"domain": "script", "services": {"new": {"fields": {}}}})
        doc, issues = self.side.check_zones(self.doc([{"action": "script.new"}]), None)
        self.assertEqual((issues, doc is not None), ([], True))

    def test_an_only_sensor_zone_does_not_ask_home_assistant(self):
        self.assertEqual(self.side.check_zones(self.doc(), None)[1], [])
        self.assertEqual(self.ha.paths, [])

    def test_test_pause_and_undo(self):
        self.runner.set_map(self.doc([self.LAMP, {"delay_s": 600}, self.OFF]), 0)
        self.runner.start()
        status, body = self.post("api/test", {"zone": "m0001", "event": "enter"})
        self.assertEqual((status, body["ok"]), (202, True))
        self.until(lambda: self.runner.view()["runs"] and self.runner.view()["runs"][0]["state"] == "ok")
        self.assertEqual(self.ha.names(), ["light.turn_on", "light.turn_off"])
        live = json.loads(self.http.get("api/live", {}).data())
        self.assertEqual(live["runs"][0]["id"], body["run"])
        self.assertEqual(set(live["runs"][0]), set(F.example_live()["runs"][0]))
        self.assertIn("Sofa: tested by hand, 2 actions ran, all ok", [e["text"] for e in live["activity"]])
        self.assertEqual(self.post("api/test", {"zone": "m0001", "event": "leave"})[1]["error"], "empty")
        self.assertEqual(self.post("api/test", {"zone": "m0009", "event": "leave"})[0], 404)
        self.assertEqual(self.post("api/test", {"zone": "m0001", "event": "enter", "steps": [self.OFF]})[0], 202)   # only by reference
        for bad in ({}, {"zone": 5, "event": "enter"}, {"zone": "m0001", "event": "x"}):
            self.assertEqual(self.post("api/test", bad)[0], 400)
        self.assertEqual(self.post("api/actions/pause", {"on": True}), (200, {"ok": True, "paused": True}))
        self.assertTrue(json.loads(self.http.get("api/state", {}).data())["actions"]["paused"])
        self.assertEqual(self.post("api/actions/pause", {"on": 1})[0], 400)
        self.assertEqual(self.post("api/learn/undo", {"id": "d-m0001-1"})[0], 404)

    def test_without_access(self):
        self.api._token = None
        self.make()
        self.runner.set_map(self.doc([self.LAMP]), 0)
        self.assertEqual(self.post("api/test", {"zone": "m0001", "event": "enter"})[1]["error"], "no_access")
        live = json.loads(self.http.get("api/live", {}).data())
        self.assertEqual(live["problems"][-1]["id"], "no-access")
        self.assertEqual(set(live["problems"][-1]), set(F.example_live()["problems"][0]))
        self.assertFalse(json.loads(self.http.get("api/state", {}).data())["actions"]["available"])

    def test_one_slow_lamp_holds_nothing_up_and_nothing_overtakes_it(self):
        self.ha.gate = threading.Event()
        d = self.doc([self.LAMP], [self.OFF])
        d["zones"].append({**d["zones"][0], "id": "m0002", "enter": {"conditions": [], "steps": [
            {"action": "scene.turn_on", "target": {"entity_id": ["scene.tv"]}, "data": {}}]}})
        self.runner.set_map(d, 0)
        self.runner.start()
        now = time.time_ns() // 1_000_000
        t0 = time.monotonic()
        self.runner.on_events([MapZoneEvent("m0001", "enter", now, now)], now)
        self.assertTrue(self.ha.entered.wait(5))
        self.runner.on_events([MapZoneEvent("m0001", "leave", now, now), MapZoneEvent("m0002", "enter", now, now)], now)
        zones = {z: ZoneNow(z, "free", None) for z in ("m0001", "m0002")}
        self.runner.tick(now, zones)
        self.assertLess(time.monotonic() - t0, 2)                                  # the worker does not wait for Home Assistant
        self.until(lambda: "scene.turn_on" in self.ha.names())
        self.assertEqual(self.ha.names(), ["light.turn_on", "scene.turn_on"])
        self.ha.gate.set()
        self.until(lambda: len(self.ha.calls) == 3)
        self.assertEqual(self.ha.names()[-1], "light.turn_off")

    def test_the_token_is_nowhere(self):
        logs = []

        class Keep(logging.Handler):
            def emit(self, record):
                logs.append(self.format(record))
        handler = Keep()
        root = logging.getLogger("radar_zone_learner")
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        self.ha.refuse["light.turn_on"] = (500, "secret " + TOKEN)
        self.runner.set_map(self.doc([self.LAMP]), 0)
        self.runner.start()
        self.post("api/test", {"zone": "m0001", "event": "enter"})
        self.until(lambda: self.runner.view()["problems"] or self.runner.view()["activity"])
        out = b"".join(self.http.get(p, {}).data() for p in ("api/live", "api/state", "api/catalog"))
        self.runner.stop()
        out += (self.dir / "map" / "runtime.json").read_bytes() + "".join(logs).encode()
        self.assertIn(b"secret ***", out)
        self.assertNotIn(TOKEN.encode(), out)


class ServiceTest(P7Harness, unittest.TestCase):
    """The real service, layer and wiring; only the state of the zones is made up."""
    layer_class = MapLayer

    def make_learner(self):
        return Learner(DEFAULT_PARAMS, FixedOffsetTime(0))

    def test_a_remote_command_is_checked_against_home_assistant(self):
        ha = FakeSupervisor()
        self.addCleanup(ha.close)
        http = wire_editor(self.layer, self.mqtt, self.events, self.settings, FixedOffsetTime(0), api=HaApi(TOKEN, ha.url),
                           clock_ms=self.clock.clock_ms, monotonic=self.clock.monotonic)
        self.svc.start()
        self.connect()
        doc = F.example_map()
        doc["picture"]["sha"] = http.map_api.put_picture(F.example_png()).body["sha"]
        doc["zones"] = [{**doc["zones"][0], "enter": {"conditions": [], "steps": []}, "leave": {**doc["zones"][0]["leave"], "conditions": [], "steps": []}}]
        self.assertEqual(self.layer.apply_map(doc, 0, True, self.clock.clock_ms())[0], True)

        def send(steps):
            self.client.fire_message("radar_zones/map/zone/set", json.dumps({"rev": self.layer.doc["rev"], "zone": "m0001", "enter": {"steps": steps}}).encode())
            n, end = (self.layer._remote or {"n": 0})["n"], time.monotonic() + 15
            while (self.layer._remote or {"n": 0})["n"] == n and time.monotonic() < end:
                self.svc.step(0)
                self.pump()
                time.sleep(0.005)
            self.layer._remote_thread.join(5)
            return self.layer._remote
        on = {"action": "light.turn_on", "target": {"entity_id": ["light.lamp"]}, "data": {"brightness_pct": 40}}
        self.client.fire_message("radar_zones/map/control/set", b"ON")
        self.pump()
        self.assertTrue(send([on])["ok"])
        self.assertEqual(self.layer.doc["zones"][0]["enter"]["steps"], [on])
        got = send([{**on, "target": {"entity_id": ["light.nowhere"]}}])
        self.assertTrue(got["ok"])
        self.assertIn("light.nowhere is not in Home Assistant now", got["why"])
        rev = self.layer.doc["rev"]
        got = send([{**on, "data": {"brightness_pct": "much"}}])
        self.assertEqual((got["ok"], got["text"], self.layer.doc["rev"]), (False, "Brightness must be a number.", rev))
        self.assertEqual(ha.calls, [])                          # nothing was switched by any of this

    def test_from_an_event_to_home_assistant_and_a_clean_stop(self):
        ha = FakeSupervisor()
        self.addCleanup(ha.close)
        wire_editor(self.layer, self.mqtt, self.events, self.settings, FixedOffsetTime(0), api=HaApi(TOKEN, ha.url),
                    clock_ms=self.clock.clock_ms, monotonic=self.clock.monotonic)
        doc = F.example_map()
        doc["zones"] = doc["zones"][:1]
        doc["zones"][0]["enter"]["conditions"] = []
        self.addCleanup(self.layer.actions.stop)
        self.layer._set_doc(doc, self.clock.clock_ms())
        self.layer.actions.start()

        def second(state, *events):
            self.clock.advance(1)
            now = self.clock.clock_ms()
            step = [MapZoneEvent("m0001", e, now, now, 1) for e in events], {"m0001": ZoneNow("m0001", state, now)}, [], []
            with mock.patch.object(MapLayer, "_map_step", return_value=step):
                self.layer._map_tick(now)
        second("free")
        second("occupied", "enter")
        end = time.monotonic() + 5
        while len(ha.calls) < 2 and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(ha.names(), ["light.turn_on", "scene.turn_on"])
        self.layer.actions.stop()
        second("free", "leave")
        time.sleep(0.1)
        self.assertEqual(len(ha.calls), 2)
        data = json.loads((self.settings.data_dir / "map" / "runtime.json").read_text())
        self.assertEqual(data["zones"]["m0001"]["last"], "enter")
        self.assertTrue((self.settings.data_dir / "map" / "learn.json").exists())
        self.assertFalse((self.settings.data_dir / "map" / "map.json").exists())


if __name__ == "__main__":
    unittest.main()

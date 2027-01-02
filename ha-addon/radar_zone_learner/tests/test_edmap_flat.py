"""A made-up flat with two radars, end to end: HTTP answers, the real service, a fake broker, two simulated nodes.

People walk in map centimetres; every node turns what is in its sector into its own coordinates (with its own mirroring) and sends real
payloads. Nothing here comes from a real flat."""
import base64
import json
import math
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from radar_zone_learner.core import Learner, mapgeom
from radar_zone_learner.core.maptypes import IgnoreArea, Issue, Overrides, SourceMessage
from radar_zone_learner.core.params import DEFAULT_PARAMS
from radar_zone_learner.core.types import FixedOffsetTime
from radar_zone_learner.shell import maplayer
from radar_zone_learner.shell.editor_wiring import wire_editor
from radar_zone_learner.shell.maplayer import MapLayer
from radar_zone_learner.shell.webpage import PageServer, render_page
from replay.batcher import Batcher, format_frames
from tests import editor_fixtures as F
from tests.p7s_harness import P7Harness


class Node:
    """A board with an LD2454: 10 frames a second, a payload twice a second."""

    def __init__(self, rig, prefix, pose, boot="000000a1"):
        self.rig, self.prefix, self.pose, self.boot = rig, prefix, dict(pose), boot
        self.on = self.powered = True
        self.send = rig.client.fire_message
        self.t0, self.seq, self.b = rig.clock.mono - 60, 0, Batcher(60_000)
        self.next = 60_000

    def sees(self, x_cm, y_cm):
        x, y = mapgeom.to_radar(self.pose, x_cm, y_cm)
        return (x, y) if y > 0 and math.hypot(x, y) <= 6 and abs(math.degrees(math.atan2(x, y))) <= 60 else None

    def step(self, people):
        now = int((self.rig.clock.mono - self.t0) * 1000)
        while self.next <= now:
            t = self.rig.clock.mono - (now - self.next) / 1000.0 - self.rig.zero
            targets = []
            for i, p in enumerate(people):
                at = p(t)
                xy = self.sees(*at) if at is not None and self.powered else None
                if xy is not None:
                    targets.append((i, int(xy[0] * 1000), int(xy[1] * 1000), 0))
            self.b.add(self.seq, self.next, tuple(targets), self.next)
            self.seq += 1
            self.next += 100
        batch = self.b.close(now)
        if self.on:
            args = (1, 1 if any(p(self.rig.t) for p in people) else 0, 3, "A") if self.powered else (None, None, 0, "N")
            payload = format_frames(batch, now, self.boot, *args)
            self.send(self.prefix + "/radar/ld2454/frames", payload.encode())


def walk(*points, speed=100.0, stay=0.0, start=0.0):
    """A person: through ``points`` (cm) at ``speed`` cm/s from ``start``, then stays for ``stay`` s and is gone."""
    legs, t = [], start
    for a, b in zip(points, points[1:]):
        d = math.dist(a, b) / speed
        legs.append((t, t + d, a, b))
        t += d
    end = t + stay

    def at(now):
        if now < start or now > end:
            return None
        for t0, t1, a, b in legs:
            if now <= t1:
                f = (now - t0) / (t1 - t0)
                return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
        return points[-1]
    at.end = end
    return at


class RecordingActions:
    """Part B's runner, reduced to what it was told."""
    def __init__(self):
        self.paused, self.events, self.docs, self.zones = False, [], [], {}

    def start(self): pass
    def stop(self): pass
    def set_map(self, doc, now_ms): self.docs.append(doc)
    def on_events(self, events, now_ms): self.events += events
    def tick(self, now_ms, zones): self.zones = zones
    def set_paused(self, on): self.paused = on
    def at_night(self, zone): return zone in getattr(self, "night", ())
    def last_run_text(self, zone): return ""


class RecordingLearning(RecordingActions):
    def __init__(self):
        super().__init__()
        self.over, self.spells, self.tracks, self.moved, self.resets = Overrides(), [], [], [], 0

    def on_spells(self, s): self.spells += s
    def on_tracks(self, t): self.tracks += t
    def on_source_moved(self, source, now_ms): self.moved.append(source)
    def tick(self, now_ms): pass
    def overrides(self): return self.over
    def adjustments(self): return ()
    def activity(self): return ()
    def undo(self, i, now_ms): return False
    def reset(self): self.resets += 1


class CheckedActions:
    """Part B's side of a save."""
    def check_zones(self, doc, old): return doc, []


class FlatRig(P7Harness):
    layer_class = MapLayer

    def make_learner(self):
        return Learner(DEFAULT_PARAMS, FixedOffsetTime(0))

    def wire(self):
        self.http = wire_editor(self.layer, self.mqtt, self.events, self.settings, FixedOffsetTime(0),
                                clock_ms=self.clock.clock_ms, monotonic=self.clock.monotonic)
        self.api = self.http.map_api
        self.worker_call = self.api.call
        self.api.call = lambda fn, *a: fn(*a)                    # the tests are the worker thread
        self.api.actions_api = CheckedActions()
        self.layer.remote_zone = lambda payload: None            # the thread; ``remote`` below does its work on the tests' thread
        self.act, self.learn = RecordingActions(), RecordingLearning()
        self.layer.attach_map(self.act, self.learn, self.mqtt)

    def setUp(self):
        super().setUp()
        self.clock.wall_ms = 1_767_571_200_000 + 12 * 3600 * 1000
        self.wire()
        errors = mock.patch.object(maplayer.log, "exception", side_effect=lambda *a: self.fail("contained error: %s" % (a,)))
        errors.start()                                           # what ``_map_safe`` would only log
        self.addCleanup(errors.stop)
        self.zero = self.clock.mono
        self.nodes, self.people = [], []

    @property
    def t(self):
        return self.clock.mono - self.zero

    def boot(self):
        self.svc.start()
        self.connect()

    def run_s(self, seconds):
        for _ in range(int(round(seconds * 2))):
            self.clock.advance(0.5)
            for n in self.nodes:
                n.step(self.people)
            self.svc.step(0)
            self.pump()

    def enter(self, *people):
        """These people exist from now on (their times start at 0 = now)."""
        t0 = self.t
        self.people = [lambda t, p=p: p(t - t0) for p in people]

    def flat(self):
        """The living room has two radars that look at each other; the second one is mirrored."""
        doc = F.example_map()
        doc["sources"][0]["node_prefix"] = self.settings.node_prefix
        doc["sources"][0]["pose"].update(heading_mode="hand", mirror_mode="hand")
        doc["sources"][1].update(name="Window radar")
        doc["sources"][1]["pose"].update(x_cm=640, y_cm=280, heading_deg=270, mirror=True, mirror_mode="hand")
        doc["zones"] = [dict(doc["zones"][0], id="new1", name="Sofa", poly_cm=[[200, 150], [400, 150], [400, 280], [200, 280]]),
                        dict(doc["zones"][0], id="new2", name="Desk", poly_cm=[[700, 600], [900, 600], [900, 700], [700, 700]])]
        for z in doc["zones"]:
            z["leave"] = dict(z["leave"], after_s=20)
        return doc

    def save(self, doc, rev=None, force=False):
        doc = dict(doc)
        up = self.api.put_picture(F.example_png())
        self.assertEqual(up.status, 200)
        doc["picture"] = dict(doc["picture"], sha=up.body["sha"])
        return self.api.save({"rev": self.layer.doc["rev"] if rev is None and self.layer.doc else rev or 0, "force": force, "map": doc})

    def start_flat(self, change=None):
        self.boot()
        doc = self.flat()
        if change:
            change(doc)
        r = self.save(doc)
        self.assertEqual((r.status, r.body.get("text")), (200, None))
        self.nodes = [Node(self, s["node_prefix"], s["pose"], "000000a%d" % i) for i, s in enumerate(doc["sources"])]
        for n in self.nodes:
            self.client.fire_message(n.prefix + "/sensors/status", b"online", retain=True)
        self.run_s(8)

    def zone(self, zid="m0001"):
        return next(z for z in self.api.live()["zones"] if z["id"] == zid)

    def kinds(self, zid="m0001"):
        return [e.kind for e in self.act.events if e.zone == zid]

    def mqtt_last(self, topic):
        pubs = self.client.published_to(topic)
        v = pubs[-1][1] if pubs else None
        return v.decode() if isinstance(v, bytes) else v


SIT = ((60, 215), (300, 215))


class FlatTest(FlatRig, unittest.TestCase):
    def tearDown(self):
        self.assertEqual((self.svc.shell_errors, self.svc.core_errors, getattr(self.learner, "tap_errors", 0)), (0, 0, 0))

    def enter_at(self, node, offset):
        """One radar, somebody appears in the zone ``offset`` s after a tick -> s until the "entered" list may start."""
        self.start_flat()
        self.nodes = [self.nodes[node]]
        self.run_s(4 + offset)
        self.act.events.clear()
        self.assertEqual(self.zone()["state"], "free")
        self.enter(lambda t: (300, 215))
        waited = 0
        while not self.act.events and waited < 5:
            self.run_s(0.5)
            waited += 0.5
        self.assertEqual(self.zone()["state"], "occupied")
        self.run_s(3)
        self.assertEqual(self.kinds(), ["enter"])                                      # once
        return waited

    def test_an_enter_does_not_wait_for_the_tick(self):
        """A board sends twice a second, the tick comes once a second: the batch that shows somebody is enough."""
        self.assertEqual(self.enter_at(0, 0.0), 0.5)

    def test_an_enter_does_not_wait_for_the_tick_either_half_a_second_later(self):
        self.assertEqual(self.enter_at(0, 0.5), 0.5)

    def test_an_enter_of_a_radar_that_only_the_map_has_does_not_wait(self):
        self.assertEqual(self.enter_at(1, 0.0), 0.5)

    def test_an_enter_of_a_radar_that_only_the_map_has_does_not_wait_either_half_a_second_later(self):
        self.assertEqual(self.enter_at(1, 0.5), 0.5)

    def test_batches_without_an_enter_do_not_look_at_the_zones_more_often(self):
        self.start_flat()
        self.enter(lambda t: (300, 215))
        self.run_s(3)
        with mock.patch.object(self.layer, "_zones_tick", wraps=self.layer._zones_tick) as look:
            self.run_s(10)
        self.assertLessEqual(look.call_count, 11)

    def test_the_live_data_is_off_until_it_is_switched_on(self):
        def change(d):
            d["sources"][0]["beam2"] = {"turn_deg": 45, "range_cm": 300, "fov_deg": 150}
        self.start_flat(change)
        state, data, prefix = "radar_zones/map/live", "radar_zones/map/live/data", self.settings.node_prefix
        self.enter(walk(*SIT, stay=60))
        self.run_s(5)
        self.assertEqual((self.mqtt_last(state), self.mqtt_last(data)), ("OFF", "{}"))
        self.client.fire_message(state + "/set", b"ON", retain=True)                   # an old command means nothing
        self.run_s(1)
        self.assertEqual(self.mqtt_last(state), "OFF")
        self.client.fire_message(state + "/set", b"ON")
        report = b'{"state":2,"moving_cm":90,"moving_energy":0,"still_cm":150,"still_energy":40,"distance_cm":150}'
        self.client.fire_message(prefix + "/radar/ld2412/data", report)
        self.run_s(1)
        got = json.loads(self.mqtt_last(data))
        self.assertEqual(self.mqtt_last(state), "ON")
        self.assertEqual(got["sensors"][0]["beam2"], {"turn_deg": 45, "range_cm": 300, "fov_deg": 150, "state": 2, "moving_cm": None, "still_cm": 150})
        self.assertNotIn("beam2", got["sensors"][1])
        self.assertEqual((len(got["people"]), got["zones"][0]["name"], got["zones"][0]["state"]), (1, "Sofa", "occupied"))
        self.assertEqual(self.api.live()["sources"][0]["beam2"]["still_cm"], 150)
        lines = got["activity"]
        self.assertIn("Sofa: someone came in", [e["text"] for e in lines])
        self.assertEqual(lines, sorted(lines, key=lambda e: e["ms"]))
        self.assertTrue(all(set(e) == {"id", "ms", "text", "why"} for e in lines) and len(lines) <= 15)
        self.client.fire_message(prefix + "/radar/ld2412/data", b"rubbish")
        self.run_s(5)                                                                  # the board says nothing more
        self.assertIsNone(json.loads(self.mqtt_last(data))["sensors"][0]["beam2"]["state"])
        self.client.fire_message(state + "/set", b"OFF")
        self.run_s(1)
        self.assertEqual((self.mqtt_last(state), self.mqtt_last(data)), ("OFF", "{}"))

    def test_remote_control_turns_a_radar_and_nothing_else(self):
        self.start_flat()
        self.run_s(2)
        state, prefix = "radar_zones/map/control", self.settings.node_prefix
        before = json.loads(json.dumps(self.layer.doc))
        rev, pose = before["rev"], before["sources"][0]["pose"]

        def send(retain=False, **kw):
            self.client.fire_message("radar_zones/map/pose/set", json.dumps({"rev": rev, "node": prefix, "heading_deg": 200, "mirror": True, **kw}).encode(), retain=retain)
            self.run_s(1)
        self.assertEqual(self.mqtt_last(state), "OFF")
        send()                                                                         # the switch is off
        self.client.fire_message(state + "/set", b"ON", retain=True)
        send()
        self.assertEqual((self.mqtt_last(state), self.layer.doc), ("OFF", before))
        self.client.fire_message(state + "/set", b"ON")
        self.run_s(1)
        self.assertEqual(self.mqtt_last(state), "ON")
        send(retain=True)
        for bad in ({"rev": rev - 1}, {"node": "other"}, {"node": None}, {"heading_deg": "x"}, {"mirror": "yes"}, {"x_cm": 10 ** 9}):
            send(**bad)
        for raw in (b"rubbish", b"[]", b"{}", b"\xff"):
            self.client.fire_message("radar_zones/map/pose/set", raw)
        self.run_s(1)
        self.assertEqual(self.layer.doc, before)
        send(zones=[], tilt_deg=35)
        now = self.layer.doc
        self.assertEqual(now["sources"][0]["pose"], {**pose, "heading_deg": 200, "heading_mode": "hand", "mirror": True, "mirror_mode": "hand", "tilt_deg": 35})
        self.assertEqual((now["rev"], now["zones"], now["rooms"], now["sources"][1:]), (rev + 1, before["zones"], before["rooms"], before["sources"][1:]))
        self.assertIn("by remote control", str(self.api.live()["activity"]))
        self.client.fire_message(state + "/set", b"OFF")
        self.run_s(1)
        rev += 1
        send(heading_deg=10)
        self.assertEqual((self.mqtt_last(state), self.layer.doc["rev"]), ("OFF", rev))

    def remote(self, **kw):
        self.client.fire_message("radar_zones/map/zone/set", json.dumps({"rev": self.layer.doc["rev"], "zone": self.layer.doc["zones"][0]["id"], **kw}).encode())
        self.run_s(1)
        thread = self.layer._remote_thread
        if thread is not None:
            thread.join(5)
        for payload in self.sent[self.done:]:
            self.api.remote_zone(payload)
        self.done = len(self.sent)
        self.run_s(1)

    def test_heat_maps_outlive_a_restart(self):
        self.start_flat()
        self.assertEqual(list((self.layer.store.dir).glob("heat*")), [])                 # off: nothing is kept
        self.layer.set_switches(heat=True)
        self.enter(walk(*SIT, stay=20))
        self.run_s(40)
        day = self.layer.heat_today()
        self.assertTrue(day["seen"] and day["begin"] and day["end"] and day["sensors"])
        self.assertEqual(day["visits"][0][1:3], ["m0001", "enter"])
        self.layer.save(self.clock.clock_ms())
        again = type(self.layer.store)(self.layer.store.dir.parent)
        self.assertEqual((again.heat_on(), again.load_heat(day["day"])), (True, day))
        self.layer.set_switches(heat=False)
        self.assertEqual((self.layer.heat_today(), again.heat_on(), again.heat_days()), (None, False, [day["day"]]))    # what was collected stays
        self.layer.delete_map(self.layer.doc["rev"], self.clock.clock_ms())
        self.assertEqual((again.heat_on(), again.heat_days()), (False, []))

    def test_remote_control_of_zones(self):
        lamp = {"action": "light.turn_on", "target": {"entity_id": ["light.sofa"]}, "data": {"brightness_pct": 40}}
        off = {"action": "light.turn_off", "target": {"entity_id": ["light.sofa"]}, "data": {}}
        lock = {"action": "lock.unlock", "target": {"entity_id": ["lock.door"]}, "data": {}}
        dark = {"type": "state", "entity_id": "sensor.lux", "op": "below", "value": "30"}

        def change(d):
            for z, steps in zip(d["zones"], ([], [lock])):
                z["enter"], z["leave"] = {"conditions": [], "steps": steps}, {**z["leave"], "conditions": [], "steps": []}
        self.start_flat(change)
        self.sent, self.done = [], 0
        self.layer.remote_zone = self.sent.append
        self.run_s(2)
        before = json.loads(json.dumps(self.layer.doc))
        first, second = before["zones"]
        box = [[500, 200], [600, 200], [600, 300], [500, 300]]
        self.remote(after_s=20)                                                        # the switch is off
        self.assertEqual((self.layer.doc, self.sent), (before, []))
        self.client.fire_message("radar_zones/map/control/set", b"ON")
        self.client.fire_message("radar_zones/map/live/set", b"ON")
        self.run_s(1)

        def enter(*steps, **kw):
            return {"enter": {"steps": list(steps), **kw}}
        bad = ({}, {"after_s": 2}, {"after_s": 20.5}, {"after_s": None}, {"after_mode": "x"}, {"stay_min": 4}, {"stay_min": True}, {"stay_night_min": 4}, {"rev": 0, "after_s": 20},
               {"rev": True, "after_s": 20}, {"zone": "m9999", "after_s": 20}, {"zone": None, "after_s": 20}, {"poly_cm": [[0, 0], [1, 1]]}, {"poly_cm": "x"},
               {"name": ""}, {"count_passers": "x"}, {"margin_cm": 9999}, {"zone": "new", "name": "Door"}, {"zone": "new", "poly_cm": box}, {"sources": []},
               {"id": "x", "after_s": 20}, {"on_sensor_loss": {"mode": "nothing"}}, {"enter": []}, {"enter": {}}, {"enter": {"steps": None}}, {"leave": {"after_s": 5}},
               enter(lock), enter(lamp, lock), enter({**lamp, "action": "light.toggle"}), enter({**lamp, "action": "LIGHT.turn_on"}), enter({**lamp, "service": "lock.unlock"}),
               enter({**lamp, "target": {"entity_id": ["lock.door"]}}), enter({**lamp, "target": {"entity_id": ["all"]}}), enter({**lamp, "target": {"entity_id": []}}),
               enter({**lamp, "target": {"area_id": ["living"]}}), enter({**lamp, "target": {**lamp["target"], "device_id": ["d"]}}), enter({**lamp, "target": {}}),
               enter({**lamp, "data": {"entity_id": "lock.door"}}), enter({**lamp, "data": {"area_id": "living"}}), enter({**lamp, "data": {"brightness_pct": "{{ 1 }}"}}),
               enter({**lamp, "data": {"rgb_color": ["{{ 1 }}"]}}), enter({**lamp, "entity_id": "lock.door"}), enter({**lamp, "data": None}), enter("x"),
               enter({"action": "scene.turn_on", "target": {"entity_id": ["scene.x"]}}), enter({"action": "homeassistant.turn_on", "target": lamp["target"]}),
               {"zone": second["id"], **enter(lamp)}, {"zone": second["id"], "enter": {"conditions": []}})     # a list of the owner with a lock in it
        for kw in bad:
            self.remote(**kw)
            self.assertEqual(self.layer.doc, before, kw)
        live = json.loads(self.mqtt_last("radar_zones/map/live/data"))
        self.assertEqual((live["remote"]["n"], live["remote"]["ok"]), (len(bad), False))
        self.assertIsNone(live["zones"][1]["enter"])
        self.assertNotIn("lock.door", json.dumps(live))

        self.remote(after_s=5, after_mode="fixed", stay_min=60, count_passers=True, enter={"steps": [lamp], "conditions": [dark]}, leave={"steps": [{"delay_s": 3}, off]})
        self.assertEqual(self.layer.doc["zones"][0], {**first, "count_passers": True, "enter": {"conditions": [dark], "steps": [lamp]}, "leave": {
            **first["leave"], "after_s": 5, "after_mode": "fixed", "stay_min": 60, "steps": [{"delay_s": 3}, off]}})
        self.assertEqual(self.layer.doc["zones"][1], second)
        either = [dark, {**dark, "op": "is", "value": "on", "or": True}]
        self.remote(enter={"conditions": either})
        self.assertEqual(self.layer.doc["zones"][0]["enter"], {"conditions": either, "steps": [lamp]})
        light = {"from": "22:00", "until": "sunrise", "lamps": [{"entity_id": "switch.lamp"}]}
        self.remote(night=light)
        self.assertEqual(self.layer.doc["zones"][0]["night"], light)
        self.assertEqual(json.loads(self.mqtt_last("radar_zones/map/live/data"))["zones"][0]["night"], light)
        self.remote(stay_min=240, stay_night_min=30)
        self.assertEqual(json.loads(self.mqtt_last("radar_zones/map/live/data"))["zones"][0]["stay_night_min"], 30)
        self.remote(stay_night_min=None)
        self.assertEqual((self.layer.doc["zones"][0]["leave"]["stay_min"], "stay_night_min" in self.layer.doc["zones"][0]["leave"]), (240, False))
        self.remote(stay_night_min=30)
        self.remote(night=None)                                                        # without a night light there is no night
        self.assertNotIn("stay_night_min", self.layer.doc["zones"][0]["leave"])
        self.assertNotIn("night", self.layer.doc["zones"][0])
        self.remote(stay_min=None, enter={"conditions": []})
        self.assertNotIn("stay_min", self.layer.doc["zones"][0]["leave"])
        self.assertEqual(self.layer.doc["zones"][0]["enter"], {"conditions": [], "steps": [lamp]})
        self.remote(zone=second["id"], after_s=30)                                     # its times may change, its lists stay
        self.assertEqual(self.layer.doc["zones"][1], {**second, "leave": {**second["leave"], "after_s": 30}})
        self.remote(zone="new", name="Door", poly_cm=box, after_s=30, enter={"steps": [lamp]})
        door = self.layer.doc["zones"][-1]
        self.assertEqual((len(self.layer.doc["zones"]), door["name"], door["poly_cm"], door["enter"]["steps"], door["leave"]),
                         (3, "Door", box, [lamp], {"after_s": 30, "after_mode": "auto", "conditions": [], "steps": []}))
        self.assertEqual((self.layer.doc["sources"], self.layer.doc["rooms"]), (before["sources"], before["rooms"]))
        live = json.loads(self.mqtt_last("radar_zones/map/live/data"))
        self.assertTrue(live["remote"]["ok"])
        self.assertEqual([(z["id"], z["enter"]["steps"]) for z in live["zones"] if z["name"] == "Door"], [(door["id"], [lamp])])
        self.assertIn("Door was added by remote control", str(self.api.live()["activity"]))
        doc = self.layer.doc                                                            # switched off while Home Assistant was asked
        self.client.fire_message("radar_zones/map/control/set", b"OFF")
        self.run_s(1)
        self.api.remote_zone(json.dumps({"rev": doc["rev"], "zone": door["id"], "after_s": 9}).encode())
        self.assertEqual(self.layer.doc, doc)

    def test_a_height_moves_people_and_zones_alike(self):
        def change(d):
            for s in d["sources"]:
                s["pose"].update(height_cm=230, tilt_deg=30)
        self.start_flat(change)
        self.enter(walk(*SIT, stay=30))
        self.run_s(8)
        self.assertEqual(self.zone()["state"], "occupied")
        p = self.api.live()["people"]
        self.assertEqual(len(p), 1)                                                    # both radars put them at the same spot
        self.assertLess(math.hypot(p[0]["x_cm"] - 300, p[0]["y_cm"] - 215), 25)

    def test_overlap_is_one_person_and_two_are_two(self):
        self.start_flat()
        self.assertEqual([s["state"] for s in self.api.live()["sources"]], ["live", "live"], self.api.live()["sources"])
        self.assertEqual(self.zone()["state"], "free")
        self.enter(walk(*SIT, stay=60))
        self.run_s(12)
        z = self.zone()
        self.assertEqual((z["state"], z["people"], z["sources"]), ("occupied", 1, ["s1", "s2"]))
        people = self.api.live()["people"]
        self.assertEqual(len(people), 1)
        self.assertEqual(people[0]["sources"], ["s1", "s2"])
        self.assertLess(math.dist((people[0]["x_cm"], people[0]["y_cm"]), (300, 215)), 25)            # the mirrored one agrees
        self.enter(walk((300, 215), (300, 215.1), stay=60), walk((60, 215), (390, 170), stay=60))
        self.run_s(12)
        self.assertEqual((self.zone()["people"], len(self.api.live()["people"])), (2, 2))
        self.assertEqual(self.kinds(), ["enter"])
        self.assertEqual(self.mqtt_last("radar_zones/map/m0001/people"), "2")

    def test_a_radar_with_the_wrong_mirroring_would_show_two(self):
        self.start_flat()
        self.nodes[1].pose["mirror"] = False                         # the board is not mounted as drawn
        self.enter(walk((60, 215), (300, 165), stay=60))
        self.run_s(12)
        self.assertEqual(len(self.api.live()["people"]), 2)

    def test_leaving_runs_after_the_delay_and_the_event_carries_it(self):
        self.start_flat()
        self.enter(walk((60, 215), (300, 215), (300, 400), (300, 520), stay=300))
        self.run_s(3)
        self.assertEqual(self.kinds(), ["enter"])
        self.run_s(40)
        self.assertEqual(self.kinds(), ["enter", "leave"])
        e = self.act.events[-1]
        self.assertEqual((e.via, e.due_ms - e.at_ms), ("edge", 20_000))
        self.assertEqual(self.zone()["state"], "free")

    def test_somebody_who_vanishes_is_held_for_the_delay(self):
        self.start_flat()
        self.enter(walk(*SIT, stay=10))
        self.run_s(18)
        z = self.zone()
        self.assertEqual(z["state"], "held")
        self.assertLessEqual(z["left_s"], 20)
        self.assertIn("Nobody is visible now", z["why"])
        self.run_s(25)
        self.assertEqual((self.zone()["state"], self.act.events[-1].via), ("free", "hold_expired"))
        self.assertEqual(self.act.events[-1].due_ms, self.act.events[-1].at_ms)

    def test_a_zone_that_stays_on_until_somebody_walks_away(self):
        def change(d):
            d["zones"][0]["leave"]["stay_min"] = 30
        self.start_flat(change)
        self.enter(walk(*SIT, stay=10))                              # sits down and is lost
        self.run_s(120)
        z = self.zone()
        self.assertEqual((z["state"], self.kinds()), ("held", ["enter"]))
        self.assertIn("stays on until they walk away", z["why"])
        self.enter(walk((560, 330), (560, 330.1), stay=30))          # a dot that stands still elsewhere
        self.run_s(45)
        self.enter(walk((600, 480), (600, 180)))                     # walks past
        self.run_s(40)
        self.enter(walk((480, 250), (640, 480)))                     # first seen near the zone, and goes away
        self.run_s(40)
        self.assertEqual((self.zone()["state"], self.kinds()), ("held", ["enter"]))
        self.enter(walk((300, 215), (640, 480)))                     # first seen on the seat: it is theirs
        self.run_s(25)
        e = self.act.events[-1]
        self.assertEqual((self.zone()["state"], e.kind, e.via, e.due_ms - e.at_ms), ("free", "leave", "moved", 20_000))
        self.assertIn("who sat here walk away", str(self.api.live()["activity"]))

    def sitter(self, zone=None):
        """Somebody sits down in the zone and is lost; the rule keeps it on."""
        def change(d):
            d["zones"][0]["leave"]["stay_min"] = 30
        self.start_flat(change)
        self.nodes = self.nodes[:1]
        self.enter(walk(*SIT, stay=10))
        self.run_s(60)
        self.assertEqual((self.zone()["state"], self.kinds()), ("held", ["enter"]))

    def test_a_visitor_who_leaves_does_not_switch_off_for_the_one_who_sits(self):
        self.sitter()
        for way in (((480, 340), (380, 240), (480, 340)), ((120, 215), (300, 215), (120, 215)), ((120, 180), (300, 200), (520, 300))):
            self.enter(walk(*way))
            self.run_s(60)
            self.assertEqual((self.zone()["state"], self.kinds()), ("held", ["enter"]), way)
        self.enter(walk((300, 215), (560, 330)))                     # the one who sat gets up
        self.run_s(40)
        self.assertEqual((self.zone()["state"], self.kinds()), ("free", ["enter", "leave"]))

    def test_of_two_who_sit_the_first_may_leave(self):
        self.sitter()
        self.enter(walk((120, 180), (260, 180), stay=8))             # a second one sits down and is lost too
        self.run_s(60)
        for state, kinds in (("held", ["enter"]), ("free", ["enter", "leave"])):
            self.enter(walk((280, 215), (560, 330)))
            self.run_s(60)
            self.assertEqual((self.zone()["state"], self.kinds()), (state, kinds))

    def two(self, second):
        """One sits and is still seen, the second one is first seen in the zone already."""
        def change(d):
            d["zones"][0]["leave"]["stay_min"] = 30
        self.start_flat(change)
        self.nodes = self.nodes[:1]
        self.enter(walk(*SIT, stay=25), second)
        self.run_s(70)

    def test_a_visitor_first_seen_inside_does_not_switch_off_either(self):
        self.two(walk((390, 170), (370, 170), (390, 200), (560, 330), start=15))
        self.assertEqual((self.zone()["state"], self.kinds()), ("held", ["enter"]))
        self.enter(walk((300, 215), (560, 330)))
        self.run_s(40)
        self.assertEqual((self.zone()["state"], self.kinds()), ("free", ["enter", "leave"]))

    def test_the_first_leaves_while_the_second_is_seen(self):
        self.start_flat(lambda d: d["zones"][0]["leave"].update(stay_min=30))
        self.nodes = self.nodes[:1]
        self.enter(walk(*SIT, (300, 215.1), (560, 330)), walk((560, 200), (385, 160), stay=10, start=0))
        self.run_s(60)
        self.assertEqual((self.zone()["state"], self.kinds()), ("held", ["enter"]))
        self.enter(walk((385, 160), (600, 250)))                     # now the second one
        self.run_s(40)
        self.assertEqual((self.zone()["state"], self.kinds()), ("free", ["enter", "leave"]))

    def test_one_person_alone_leaves_as_ever(self):
        self.sitter()
        self.enter(walk((300, 215), (560, 330)))
        self.run_s(40)
        self.assertEqual(self.zone()["state"], "free")
        self.enter(walk((560, 330), (300, 215), (560, 330)))         # in and out in one go: a passer
        self.run_s(50)
        self.assertEqual((self.zone()["state"], self.kinds()), ("free", ["enter", "leave"]))
        self.enter(walk((560, 330), (300, 215), stay=4), walk((300, 215), (560, 330), start=8))
        self.run_s(50)
        self.assertEqual((self.zone()["state"], self.kinds()), ("free", ["enter", "leave"] * 2))

    def test_a_silent_radar_neither_clears_nor_holds(self):
        self.start_flat()
        self.enter(walk(*SIT, stay=60))
        self.run_s(12)
        self.nodes[1].on = False                                     # one goes silent while the other still sees the person
        self.run_s(30)
        z = self.zone()
        self.assertEqual((z["state"], z["sources"], self.kinds()), ("occupied", ["s1"], ["enter"]))
        self.assertEqual(self.api.live()["sources"][1]["state"], "silent")
        self.run_s(70)                                               # gone at 60 s: the silent one must not hold the zone
        self.assertEqual((self.zone()["state"], self.kinds()), ("free", ["enter", "leave"]))
        self.assertIn("source-s2", [p["id"] for p in self.api.live()["problems"]])

    def test_the_only_one_that_saw_it_goes_silent(self):
        def narrow(doc):
            doc["zones"][0]["sources"] = ["s1", "s2"]
        self.start_flat(narrow)
        self.nodes[0].sees = lambda x, y: None                       # it lives and sees nobody, ever
        self.enter(walk(*SIT, stay=600))
        self.run_s(12)
        self.assertEqual(self.zone()["sources"], ["s2"])
        self.nodes[1].on = False
        self.run_s(17)
        self.assertEqual(self.zone()["state"], "held")               # not cleared at once by the other one
        self.assertIn("went silent while someone was inside", self.zone()["why"])
        self.run_s(25)
        self.assertEqual((self.zone()["state"], self.kinds()), ("free", ["enter", "leave"]))

    def test_a_radar_in_the_next_room_does_not_clear_the_zone(self):
        def through_the_wall(doc):
            doc["zones"] = [dict(doc["zones"][0], poly_cm=[[480, 200], [660, 200], [660, 360], [480, 360]])]
            doc["sources"][1]["pose"].update(x_cm=1100, y_cm=280, heading_deg=270, mirror=False)
        self.start_flat(through_the_wall)
        self.assertEqual(self.api.state()["zones_info"]["m0001"]["covered_by"], ["s1", "s2"])
        sees = self.nodes[1].sees
        self.nodes[1].sees = lambda x, y: sees(x, y) if x > 680 else None
        self.enter(walk((100, 280), (560, 280), stay=3600))
        self.run_s(15)
        self.nodes[0].on = False
        self.run_s(90)
        self.assertEqual((self.zone()["state"], self.kinds()), ("unavailable", ["enter"]))
        self.assertIn("Window radar has never seen anybody here, perhaps there is a wall between", self.zone()["why"])
        self.layer._save_sources()
        self.assertEqual(self.layer.store.load_sources()["seen"], {"m0001": ["s1"]})

    def test_somebody_on_a_sofa_without_floor_under_it(self):
        def hole(doc):
            f = doc["floor"] = dict(doc["floor"])
            bits = bytearray(base64.b64decode(f["bits_b64"]))
            for k in (j * f["w"] + i for j in range(4, 14) for i in range(20, 40)):
                bits[k >> 3] &= ~(1 << (k & 7))
            f["bits_b64"] = base64.b64encode(bytes(bits)).decode()
            doc["sources"].pop(1)
            doc["zones"] = [dict(doc["zones"][0], poly_cm=[[200, 40], [400, 40], [400, 140], [200, 140]])]
        self.start_flat(hole)
        self.enter(walk((100, 280), (300, 170), (300, 80), stay=3600))
        self.run_s(120)
        self.assertEqual((self.zone()["state"], self.kinds(), len(self.api.live()["people"])), ("occupied", ["enter"], 1))

    def test_the_own_radar_going_silent_is_not_called_switched_off(self):
        """The learner's 'not observing' of a node without ``radar/state`` may mean both; the frames say which."""
        self.start_flat()
        self.nodes[0].on = False
        seen = set()
        for _ in range(100):
            self.run_s(1)
            seen.add(self.api.live()["sources"][0]["state"])
        self.assertEqual(seen, {"live", "silent"})
        self.assertEqual([e["text"] for e in self.api.live()["activity"]], ["Living room radar went silent"])

    def test_all_silent_is_unavailable_without_an_event(self):
        self.start_flat()
        self.enter(walk(*SIT, stay=600))
        self.run_s(12)
        for n in self.nodes:
            n.on = False
        self.run_s(60)
        self.assertEqual((self.zone()["state"], self.kinds()), ("unavailable", ["enter"]))
        self.assertEqual(self.mqtt_last("radar_zones/map/m0001/availability"), "offline")
        self.assertIn("Nothing is switched because of it", self.zone()["why"])
        for n in self.nodes:
            n.on = True
        self.run_s(12)
        self.assertEqual((self.zone()["state"], self.kinds()), ("occupied", ["enter"]))               # taken as it is, silently
        self.assertEqual(self.mqtt_last("radar_zones/map/m0001/availability"), "online")

    def test_offline_and_switched_off(self):
        self.start_flat()
        self.client.fire_message("node_two/sensors/status", b"offline")
        self.nodes[1].on = False
        self.run_s(2)
        self.assertEqual(self.api.live()["sources"][1]["state"], "offline")
        self.client.fire_message("node_two/sensors/status", b"online")
        self.nodes[1].on, self.nodes[1].powered = True, False
        self.run_s(3)
        self.assertEqual(self.api.live()["sources"][1]["state"], "off")
        self.assertEqual(self.zone()["state"], "free")               # the other one watches it
        self.run_s(120)
        self.assertNotIn("source-s2", [p["id"] for p in self.api.live()["problems"]])                 # off is no fault

    def test_a_zone_nobody_covers(self):
        self.start_flat()
        z = self.zone("m0002")
        self.assertEqual((z["state"], self.api.state()["zones_info"]["m0002"]["covered_by"]), ("no_sensor", []))
        self.assertIn("zone-m0002", [p["id"] for p in self.api.live()["problems"]])

    def test_restart_with_somebody_inside_makes_no_event(self):
        self.start_flat()
        self.enter(walk(*SIT, stay=600))
        self.run_s(12)
        self.layer.save(self.clock.clock_ms())
        self.svc.shutdown()
        self.assertEqual(self.mqtt_last("radar_zones/map/m0001/availability"), "offline")
        before = (self.dir / "map" / "map.json").read_bytes()
        self.layer = MapLayer(self.topics, self.mqtt.publish, self.dir, monotonic=self.clock.monotonic, clock_ms=self.clock.clock_ms,
                              p6params=self.p6, share_root=self.share_root)
        self.wire()
        self.layer.bind(lambda *a, **k: None, self.learner)
        self.layer.start(self.clock.clock_ms())
        self.assertEqual((self.zone()["state"], self.layer.doc["rev"]), ("starting", 1))
        self.assertEqual((self.dir / "map" / "map.json").read_bytes(), before)
        now, layer = self.clock.clock_ms, self.layer                 # the further radar alone; the old service is gone

        def send(topic, payload):
            layer.on_event(SourceMessage("s2", "frames", topic, payload, False, now()), now())
        self.nodes[1].send = send
        for _ in range(24):
            self.clock.advance(0.5)
            self.nodes[1].step(self.people)
            layer.tick(now())
        self.assertEqual((self.zone()["state"], self.act.events), ("occupied", []))

    def test_what_is_outside_the_floor_or_in_an_ignore_area_is_not_there(self):
        self.start_flat(lambda d: d["zones"][0].update(poly_cm=[[200, 150], [400, 150], [400, 500], [200, 500]]))
        x, y = mapgeom.to_radar(self.nodes[0].pose, 300, 215)
        x2, y2 = mapgeom.to_radar(self.nodes[1].pose, 300, 215)
        self.learn.over = Overrides(1, {}, {"s1": (IgnoreArea("i1", x, y, 0.5),), "s2": (IgnoreArea("i2", x2, y2, 0.5),)})
        self.run_s(1)
        self.enter(walk((300, 215), (300, 215.1), stay=100))         # a fan
        self.run_s(15)
        self.assertEqual((self.zone()["state"], self.api.live()["people"]), ("free", []))
        self.assertEqual([len(s["ignore"]) for s in self.api.state()["sources"]], [1, 1])
        self.enter(walk((300, 420), (300, 420.1), stay=100))
        self.run_s(12)
        self.assertEqual(self.zone()["state"], "occupied")

    def test_a_reflection_behind_the_wall_is_not_there(self):
        self.start_flat(lambda d: d["zones"][0].update(poly_cm=[[200, 10], [500, 10], [500, 280], [200, 280]]))
        fl = self.layer._floor
        self.assertGreater(fl.distance_cm(400, -5), 40)
        self.enter(walk((400, -5), (400, -5.1), stay=100))
        self.run_s(12)
        self.assertEqual((self.zone()["state"], self.api.live()["people"]), ("free", []))

    def test_a_learned_delay_is_used_without_touching_the_map_file(self):
        self.start_flat()
        file = self.dir / "map" / "map.json"
        before = file.read_bytes()
        self.enter(walk(*SIT, stay=600))
        self.run_s(12)
        self.learn.over = Overrides(1, {"m0001": 55}, {})
        self.run_s(3)
        z = self.zone()
        self.assertEqual((z["state"], z["delay_s"], self.api.state()["zones_info"]["m0001"]["delay_s"]), ("occupied", 55, 55))
        self.layer.save(self.clock.clock_ms())
        self.assertEqual(file.read_bytes(), before)

    def test_moving_one_zone_starts_only_that_zone_again(self):
        def two(doc):
            doc["zones"][1]["poly_cm"] = [[420, 200], [520, 200], [520, 300], [420, 300]]
        self.start_flat(two)
        self.enter(walk((60, 215), (300, 215), stay=600), walk((470, 330), (470, 250), stay=600))
        self.run_s(12)
        since = self.zone("m0002")["since_ms"]
        doc = json.loads(json.dumps(self.layer.doc))
        doc["zones"][0]["poly_cm"] = [[190, 150], [410, 150], [410, 280], [190, 280]]
        self.assertEqual(self.save(doc).status, 200)
        self.run_s(1)
        self.assertEqual((self.zone()["state"], self.zone("m0002")["since_ms"]), ("starting", since))
        self.run_s(8)
        self.assertEqual((self.zone()["state"], self.kinds(), self.kinds("m0002")), ("occupied", ["enter"], ["enter"]))

    def test_tracks_and_hidden_spells_reach_the_learning(self):
        self.start_flat()
        self.enter(walk((60, 280), (300, 215), stay=20))
        self.run_s(40)
        mine = [t for t in self.learn.tracks if t.source == "s2" and t.final]
        self.assertTrue(mine)
        self.assertTrue(any(t.walked_in for t in mine))
        self.assertFalse(mine[-1].walked_out)
        self.assertEqual(max(t.unseen_by_other_s for t in mine), 0)
        x, y = mapgeom.to_radar(self.nodes[1].pose, 300, 215)
        self.assertLess(math.dist((mine[0].x_m, mine[0].y_m), (x, y)), 1.2)

    def test_a_fan_only_one_radar_sees_is_evidence(self):
        self.start_flat()
        self.nodes[0].sees = lambda x, y: None
        self.enter(walk((300, 215), (300, 215.1), stay=30))
        self.run_s(40)
        t = [t for t in self.learn.tracks if t.source == "s2"][-1]
        self.assertFalse(t.walked_in)
        self.assertGreater(t.unseen_by_other_s, 20)
        self.assertLess(t.span_m, 0.1)

    def test_the_hidden_time_between_two_sightings_is_measured(self):
        self.start_flat()
        first, again = walk(*SIT, stay=10), walk((300, 215), (300, 215.1), stay=20, start=24.4)
        self.enter(lambda t: first(t) or again(t))
        self.run_s(35)
        got = [s for s in self.learn.spells if s.zone == "m0001"]
        self.assertTrue(got)
        self.assertTrue(all(8 <= s.secs <= 20 for s in got), got)
        self.assertEqual(self.kinds(), ["enter"])


class HttpSideTest(FlatRig, unittest.TestCase):
    def test_shapes_of_the_answers(self):
        self.start_flat()
        self.enter(walk(*SIT, stay=60))
        self.run_s(12)
        want, got = F.example_state(), self.api.state()
        self.assertEqual(set(got), set(want) - {"token", "version", "now_ms", "actions"})
        for key in ("sources", "found", "learned_places"):
            if got[key]:
                self.assertEqual(set(got[key][0]), set(want[key][0]), key)
        self.assertEqual(set(got["sources"][0]["estimate"]), set(want["sources"][0]["estimate"]))
        self.assertEqual(set(got["zones_info"]["m0001"]), set(want["zones_info"]["m0001"]))
        want, got = F.example_live(), self.api.live()
        self.assertEqual(set(got), set(want) - {"now_ms", "paused", "runs"})
        for key in ("sources", "people", "zones", "activity"):
            self.assertEqual(set(got[key][0]), set(want[key][0]), key)
        json.dumps([self.http.get("api/state", {}).body, self.http.get("api/live", {}).body], allow_nan=False, default=str)

    def test_conflict_force_and_a_bad_map(self):
        self.start_flat()
        doc = dict(self.layer.doc)
        self.assertEqual(self.save(doc, rev=1).body["rev"], 2)
        r = self.save(doc, rev=1)
        self.assertEqual((r.status, r.body["error"], r.body["rev"], r.body["map"]["rev"]), (409, "conflict", 2, 2))
        self.assertEqual(self.save(doc, rev=1, force=True).body["rev"], 3)
        bad = dict(doc, zones=[dict(doc["zones"][0], name="")])
        r = self.save(bad, rev=3)
        self.assertEqual((r.status, r.body["issues"][0]["path"], self.layer.doc["rev"]), (422, "zones/0/name", 3))
        r = self.api.save({"rev": 3, "map": dict(doc, picture=dict(doc["picture"], sha="ffffffffffff"))})
        self.assertEqual((r.status, r.body["issues"][0]["code"]), (422, "no_picture"))
        self.assertEqual(self.api.save({"map": doc}).status, 400)
        self.assertEqual(self.api.save({"rev": 3, "map": None}).status, 422)

    def test_two_saves_at_the_same_moment(self):
        self.start_flat()
        real, doc = self.api.actions_api.check_zones, dict(self.layer.doc)
        for force, status, rev in ((False, 409, 2), (True, 200, 4)):
            def meanwhile(d, old):                                   # between the check and the worker somebody else saves
                self.api.actions_api.check_zones = real
                self.layer.apply_map(dict(old), old["rev"], False, self.clock.clock_ms())
                return d, []
            self.api.actions_api.check_zones = meanwhile
            self.assertEqual((self.save(doc, force=force).status, self.layer.doc["rev"]), (status, rev))

    def test_part_bs_objection_stops_the_save(self):
        self.start_flat()
        self.api.actions_api.check_zones = lambda doc, old: (None, [Issue("zones/0/enter", "no_target", "Choose a device.")])
        r = self.save(self.layer.doc)
        self.assertEqual((r.status, r.body["text"], self.layer.doc["rev"]), (422, "Choose a device.", 1))

    def test_a_full_disk_changes_nothing(self):
        self.start_flat()
        with mock.patch.object(self.layer.store, "save", side_effect=OSError("full")):
            self.assertEqual(self.save(self.layer.doc).status, 500)
        self.assertEqual((self.layer.doc["rev"], len(self.act.docs)), (1, 1))

    def test_entities_come_and_go(self):
        self.start_flat()
        cfg = json.loads(self.mqtt_last("homeassistant/binary_sensor/radar_zones_map_m0001/config"))
        self.assertEqual((cfg["device_class"], cfg["default_entity_id"], cfg["device"]["name"]), ("occupancy", "binary_sensor.radar_zone_sofa", "Sofa"))
        self.assertTrue(self.mqtt_last("homeassistant/switch/radar_zones_map_actions/config"))
        self.assertFalse([p for p in self.client.published if p[0].endswith("/config") and "zones_map" in p[0] and p[3]])       # not retained
        doc = json.loads(json.dumps(self.layer.doc))
        doc["zones"].pop(0)
        self.save(doc)
        self.assertIn(self.mqtt_last("homeassistant/binary_sensor/radar_zones_map_m0001/config"), ("",))
        self.assertIn(self.mqtt_last("radar_zones/map/m0001/occupancy"), ("", None))
        self.assertIn(self.mqtt_last("radar_zones/map/m0001/availability"), ("",))
        self.assertEqual(self.api.delete({"rev": 1}).status, 409)
        self.assertEqual(self.api.delete({"rev": 2}).status, 200)
        self.assertIn(self.mqtt_last("homeassistant/switch/radar_zones_map_actions/config"), ("",))
        self.assertFalse((self.dir / "map" / "map.json").exists())
        self.assertEqual((self.api.state()["map"], self.act.docs[-1], self.layer.sources), (None, None, {}))
        self.assertNotIn(("node_two/radar/ld2454/frames", 0), self.client.subscriptions)
        n = len(self.client.published)
        self.run_s(5)
        self.assertEqual([p for p in self.client.published[n:] if "zones/map" in p[0] or "zones_map" in p[0]], [])

    def test_a_renamed_zone_keeps_its_entity(self):
        """Home Assistant keeps the id an entity was created with; the page must name that one, and a new zone must not ask for it."""
        self.start_flat()
        doc = json.loads(json.dumps(self.layer.doc))
        doc["zones"][0]["name"] = "Couch"
        doc["zones"].append(dict(doc["zones"][1], id="new1", name="Sofa"))
        self.assertEqual(self.save(doc).status, 200)
        info = self.api.state()["zones_info"]
        self.assertEqual({z: i["entity_id"] for z, i in info.items()}, {"m0001": "binary_sensor.radar_zone_sofa", "m0002": "binary_sensor.radar_zone_desk",
                                                                       "m0003": "binary_sensor.radar_zone_m0003"})
        cfg = json.loads(self.mqtt_last("homeassistant/binary_sensor/radar_zones_map_m0001/config"))
        self.assertEqual((cfg["default_entity_id"], cfg["device"]["name"]), ("binary_sensor.radar_zone_sofa", "Couch"))
        self.layer = MapLayer(self.topics, self.mqtt.publish, self.dir, monotonic=self.clock.monotonic, clock_ms=self.clock.clock_ms,
                              p6params=self.p6, share_root=self.share_root)
        self.wire()
        self.layer.start(self.clock.clock_ms())
        self.assertEqual(self.api.state()["zones_info"]["m0001"]["entity_id"], "binary_sensor.radar_zone_sofa")

    def test_the_learners_page_knows_the_map(self):
        """'No zones, it controls nothing' would be wrong once zones are drawn."""
        self.boot()
        self.nodes = [Node(self, self.settings.node_prefix, {"x_cm": 60, "y_cm": 280, "heading_deg": 90, "mirror": False})]
        self.run_s(20)
        page = render_page(self.layer.facts, "en", self.layer.hhmm, self.layer.day, self.clock.clock_ms())
        self.assertIn("There are no zones yet", page)
        self.assertIn("draw the zones", page)
        self.save(self.flat())
        self.run_s(20)
        for lang, words in (("en", "Zones on your map: 2, occupied now: 0."), ("ru", "Зон на вашей карте: 2, занято сейчас: 0.")):
            page = render_page(self.layer.facts, lang, self.layer.hhmm, self.layer.day, self.clock.clock_ms())
            self.assertIn(words, page)
            self.assertIn("href='./'", page)
            self.assertNotIn("Mark spot here&#x27;. The zone", page)

    def test_the_switch(self):
        self.start_flat()
        self.assertEqual(self.mqtt_last("radar_zones/map/actions"), "ON")
        self.client.fire_message("radar_zones/map/actions/set", b"OFF")
        self.run_s(1)
        self.assertEqual((self.act.paused, self.mqtt_last("radar_zones/map/actions")), (True, "OFF"))
        self.client.fire_message("radar_zones/map/actions/set", b"ON", retain=True)
        self.run_s(1)
        self.assertTrue(self.act.paused)                             # an old command says nothing about now

    def test_states_are_said_again_after_a_reconnect_and_only_changes_otherwise(self):
        self.start_flat()
        n = len(self.client.published_to("radar_zones/map/m0001/occupancy"))
        self.run_s(20)
        self.assertEqual(len(self.client.published_to("radar_zones/map/m0001/occupancy")), n)
        self.client.fire_connect(0)
        self.run_s(2)
        self.assertGreater(len(self.client.published_to("radar_zones/map/m0001/occupancy")), n)

    def test_the_search_finds_other_nodes(self):
        self.boot()
        r = self.api.scan()
        self.assertEqual(r.status, 202)
        self.client.fire_message("hall_node/radar/ld2454/frames", b"{}")
        self.run_s(1)
        s = self.api.state()
        self.assertTrue(s["scanning"])
        self.assertEqual([(f["node_prefix"], f["attached"]) for f in s["found"]], [(self.settings.node_prefix, True), ("hall_node", False)])
        self.run_s(12)
        self.assertFalse(self.api.state()["scanning"])
        self.assertNotIn(("+/radar/ld2454/frames", 0), self.client.subscriptions)
        self.assertEqual(self.api.state()["map"], None)

    def test_a_search_does_not_take_the_data_of_a_known_node(self):
        self.start_flat()
        self.api.scan()
        self.enter(walk(*SIT, stay=60))
        self.run_s(8)
        self.assertTrue(self.api.state()["scanning"])
        self.assertEqual([f["used_by"] for f in self.api.state()["found"]], ["s1", "s2"])
        self.assertEqual(self.zone()["sources"], ["s1", "s2"])
        self.run_s(5)
        self.assertEqual([s["state"] for s in self.api.live()["sources"]], ["live", "live"])

    def test_a_sensor_turned_on_the_wall_is_followed_after_two_nights(self):
        from tests.test_edmap_geometry import FLAT, walk_on
        doc = self.flat()
        doc["sources"][1]["pose"].update(x_cm=55, y_cm=200, heading_deg=90, heading_mode="auto", mirror=False, mirror_mode="auto")
        self.boot()
        self.assertEqual(self.save(doc).status, 200)
        floor = self.layer._configure
        self.layer._configure = lambda *a, **k: (floor(*a, **k), setattr(self.layer, "_floor", FLAT))
        self.layer._floor, src = FLAT, self.layer.sources["s2"]
        file = (self.dir / "map" / "map.json").read_bytes()
        day, night = 86_400_000, self.clock.clock_ms() // 86_400_000 * 86_400_000 + (3 * 3600 + 45 * 60) * 1000
        self.layer._look_at_directions(night - 3_600_000)            # before it is due
        turned = []
        for n, heading in enumerate((90, 60, 60, 60)):
            src.heat = lambda kind, h=heading: walk_on(FLAT, {"x_cm": 55, "y_cm": 200, "heading_deg": h, "mirror": False})
            self.layer._look_at_directions(night + n * day)
            self.layer._look_at_directions(night + n * day + 60_000)                         # once a night
            turned.append((src.cfg["pose"]["heading_deg"], list(self.learn.moved)))
        self.assertEqual([m for _, m in turned], [[], [], ["s2"], ["s2"]])
        self.assertEqual(turned[1][0], turned[0][0])
        self.assertLessEqual(abs(turned[2][0] - 60), 6)
        self.assertEqual((self.dir / "map" / "map.json").read_bytes(), file)

    def test_heat_picture_and_undo(self):
        self.start_flat()
        self.enter(walk((60, 280), (600, 280), (60, 280), (600, 280), stay=1))
        self.run_s(20)
        for sid in ("s1", "s2"):
            r = self.api.heat(sid, "walk")
            self.assertEqual((r.status, r.body["cell_cm"]), (200, 20))
            self.assertGreater(sum(c[2] for c in r.body["cells"]), 8, sid)
            self.assertGreaterEqual(sum(c[2] for c in self.api.heat(sid, "presence").body["cells"]), sum(c[2] for c in r.body["cells"]) - 1)
        self.assertEqual(self.api.heat("s9", "walk").status, 404)
        self.assertEqual(self.api.picture(None).body[:4], b"\x89PNG")
        self.assertEqual(self.api.put_picture(b"GIF89a").status, 422)
        self.assertEqual(self.api.undo_pose("pose:s1:9").status, 404)

    def test_the_direction_is_found_applied_and_can_be_undone(self):
        from tests.test_edmap_geometry import FLAT, walk_on
        self.start_flat()
        doc = json.loads(json.dumps(self.layer.doc))
        doc["floor"] = None
        doc["sources"][1]["pose"].update(x_cm=55, y_cm=200, heading_deg=40, heading_mode="auto", mirror=False, mirror_mode="auto")
        self.assertEqual(self.save(doc).status, 200)
        true = {"x_cm": 55, "y_cm": 200, "heading_deg": 90, "mirror": True}
        src = self.layer.sources["s2"]
        src.heat = lambda kind: walk_on(FLAT, true)
        self.layer._floor = FLAT
        before = (self.dir / "map" / "map.json").read_bytes()
        self.layer._configure = (lambda real: lambda *a, **k: (real(*a, **k), setattr(self.layer, "_floor", FLAT))[0])(self.layer._configure)
        self.layer._estimate(["s2"], self.clock.clock_ms(), False)
        self.run_s(1)
        s2 = self.api.state()["sources"][1]
        self.assertLessEqual(abs(s2["pose"]["heading_deg"] - 90), 6)
        self.assertTrue(s2["pose"]["mirror"])
        self.assertEqual(s2["estimate"]["status"], "found")
        self.assertEqual((self.dir / "map" / "map.json").read_bytes(), before)               # the owner's file is his
        self.assertTrue((self.dir / "map" / "sources.json").exists())
        adj = self.api.live()["adjusted"][0]
        self.assertEqual(self.api.undo_pose(adj["id"]).status, 200)
        self.assertEqual(self.api.state()["sources"][1]["pose"]["heading_deg"], 40)

    def test_forget_all_keeps_the_map_and_the_tap(self):
        self.start_flat()
        self.enter(walk((60, 280), (600, 280), (60, 280), stay=1))
        self.run_s(15)
        self.assertTrue(self.api.heat("s2", "walk").body["cells"])
        before = (self.dir / "map" / "map.json").read_bytes()
        self.svc.forget_all()
        self.assertEqual((self.dir / "map" / "map.json").read_bytes(), before)
        self.assertEqual((self.learn.resets, self.api.heat("s2", "walk").body["cells"]), (1, []))
        self.assertEqual([t.id for t in self.svc.learner.taps], ["s1"])
        self.enter(walk(*SIT, stay=60))
        self.run_s(20)
        self.assertEqual(self.zone()["sources"], ["s1", "s2"])


class OverTheWireTest(FlatRig, unittest.TestCase):
    """The page's way: a real socket, page threads, the service as the worker."""

    def setUp(self):
        super().setUp()
        self.api.call = self.worker_call
        self.srv = PageServer(self.layer, 0, "127.0.0.1")
        self.srv.editor = self.http
        self.assertTrue(self.srv.start())
        self.addCleanup(self.srv.stop)

    def ask(self, path, data=None):
        out = []

        def go():
            body = data if data is None or isinstance(data, bytes) else json.dumps(data).encode()
            req = urllib.request.Request("http://127.0.0.1:%d/%s" % (self.srv.port, path), data=body, headers={"X-RZL-Token": self.http.token})
            try:
                with urllib.request.urlopen(req, timeout=10) as a:
                    out.append((a.status, a.read()))
            except urllib.error.HTTPError as exc:
                with exc:
                    out.append((exc.code, exc.read()))
        t = threading.Thread(target=go)
        t.start()
        while t.is_alive():
            self.svc.step(0.02)
        status, raw = out[0]
        return status, json.loads(raw) if raw[:1] == b"{" else raw

    def test_first_run_to_a_working_zone(self):
        self.boot()
        up = self.ask("api/picture", F.example_png())
        self.assertEqual((up[0], up[1]["w"], up[1]["h"]), (200, 640, 440))
        doc = self.flat()
        doc["picture"]["sha"] = up[1]["sha"]
        status, ans = self.ask("api/map", {"rev": 0, "force": False, "map": doc})
        self.assertEqual((status, ans["rev"], [z["id"] for z in ans["map"]["zones"]]), (200, 1, ["m0001", "m0002"]))
        self.assertEqual(self.ask("api/map", {"rev": 0, "force": False, "map": doc})[0], 409)
        self.assertEqual(self.ask("picture.png?v=" + up[1]["sha"])[1][:4], b"\x89PNG")
        self.nodes = [Node(self, s["node_prefix"], s["pose"], "000000a%d" % i) for i, s in enumerate(doc["sources"])]
        self.run_s(8)
        self.enter(walk(*SIT, stay=60))
        self.run_s(12)
        self.assertEqual((self.zone(ans["map"]["zones"][0]["id"])["state"], len(self.api.live()["people"])), ("occupied", 1))
        status, heat = self.ask("api/heat?source=s2&kind=presence")
        self.assertEqual((status, heat["source"], bool(heat["cells"])), (200, "s2", True))
        self.assertEqual(self.ask("api/scan", {})[0], 202)
        self.assertEqual(self.ask("api/live")[1]["switches"], {"live": False, "control": False, "heat": False})
        for bad in ({}, {"live": 1}, {"control": "on"}, {"live": None, "control": True}, {"other": True}):
            self.assertEqual(self.ask("api/switches", bad)[0], 400, bad)
        self.assertEqual(self.ask("api/switches", {"live": True, "control": True}), (200, {"ok": True, "live": True, "control": True, "heat": False}))
        self.assertEqual(self.mqtt_last("radar_zones/map/control"), "ON")
        self.assertEqual(self.ask("api/switches", {"control": False})[1], {"ok": True, "live": True, "control": False, "heat": False})
        self.assertEqual((self.ask("api/live")[1]["switches"], self.mqtt_last("radar_zones/map/control")), ({"live": True, "control": False, "heat": False}, "OFF"))
        self.assertEqual(self.ask("api/learn/undo", {"id": "pose:s1:1"})[0], 404)
        self.assertEqual((self.ask("api/heatmap")[1]["cells"], self.ask("api/heatmap?layer=x")[0], self.ask("api/heatmap?days=2")[0]), ([], 400, 400))
        self.assertTrue(self.ask("api/switches", {"heat": True})[1]["heat"])
        self.run_s(5)
        heat = self.ask("api/heatmap")[1]
        self.assertEqual((len(heat["days"]), sum(n for _, _, n in heat["cells"])), (1, 5))
        self.assertLess(math.dist(heat["cells"][0][:2], SIT[-1]), 30)
        full = self.ask("api/heatmap/file")[1]
        self.assertEqual((full["schema"], full["zones"][0]["name"], full["days"][0]["sensors"][0][1]), (1, ans["map"]["zones"][0]["name"], "s1"))
        self.assertEqual(self.ask("api/heatmap/delete", {})[0], 200)
        self.assertEqual(self.ask("api/heatmap")[1]["cells"], [])
        self.assertEqual(self.ask("api/map/delete", {"rev": 1})[0], 200)


if __name__ == "__main__":
    unittest.main()

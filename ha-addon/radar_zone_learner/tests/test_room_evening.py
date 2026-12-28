"""One whole evening of the room light through the real wiring, second by second (contract, section 8).

Real: the service, the learner, the map, ``RoomLayer``, ``RoomLight``, the event stream, the lamp threads, the files and the HTTP routes.
Made up: two radars that send frames through a fake broker, Home Assistant on 127.0.0.1 whose lamps do what they are told at once, and a light
sensor that sees the daylight and the lamps. Real delays, real lamps and a real radar are not in here.
"""
import json
import time
import unittest

from tests.test_edmap_flat import walk
from tests.test_room_shell_layer import settings
from tests.test_room_shell_real import HomeRig

DOOR, DESK, BED, FLOOR = (60, 215), (300, 215), (540, 215), (420, 215)
LUX = {"switch.ceiling": 120, "switch.sconce": 60}                   # what a lamp adds; the strip: 1.5 lx a percent
BRIGHT, DUSK = 90, 4


class EveningTest(HomeRig, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.clock.wall_ms += 9 * 3600 * 1000 + 30 * 60 * 1000       # 21:30
        self.daylight, self.lux, self.sent = BRIGHT, None, 0
        self.sup.set("switch.ceiling", "off")
        self.sup.set("sensor.lux", str(BRIGHT))

    def tearDown(self):
        self.assertEqual((self.svc.shell_errors, self.svc.core_errors, getattr(self.learner, "tap_errors", 0)), (0, 0, 0))

    # ------------------------------------------------------------ the home
    def places(self, doc):
        for zone, name, x in ((doc["zones"][0], "Desk", 300), (doc["zones"][1], "Bed", 540)):
            zone.update(name=name, margin_cm=10, poly_cm=[[x - 60, 150], [x + 60, 150], [x + 60, 280], [x - 60, 280]])
            for event in ("enter", "leave"):
                zone[event].update(conditions=[], steps=[])

    def begin(self, **more):
        self.start_flat(self.places)
        s = settings(desk_zones=["m0001"], bed_zones=["m0002"], mode="show", **more)
        s["lamps"]["ceiling"]["entity_id"] = "switch.ceiling"
        s["lamps"]["cornice"]["labels"] = [{"topic": "panel/voice", "kind": "voice", "text": ""}]
        self.assertEqual(self.post("api/room", {"rev": 0, "settings": s})[0], 200)
        self.assertEqual(self.post("api/room/mode", {"mode": "control"})[0], 200)
        self.until(lambda: self.room.stream is not None and self.room.stream.mode == "stream" and self.told())
        send = self.room.drive.send

        def count(command):
            self.sent += 1
            send(command)
        self.room.drive.send = count

    def told(self):
        """Does the app know every lamp and the light as they are in Home Assistant?"""
        core = self.room.core
        lamps = {lamp.entity: lamp for lamp in core.lamps.values()}
        return all(lamps[e].known and lamps[e].on == (self.sup.states[e][0] == "on") for e in lamps) and core.light.lux == float(self.sup.states["sensor.lux"][0])

    def settle(self):
        """Until every command has arrived and everything Home Assistant says is known: the made-up seconds are much shorter than real ones."""
        while True:
            self.until(lambda: len(self.sup.calls) == self.sent and self.told())
            strip = self.sup.attributes["light.cornice"].get("brightness") if self.sup.states["light.cornice"][0] == "on" else 0
            lux = self.daylight + sum(v for e, v in LUX.items() if self.sup.states[e][0] == "on") + round((strip or 0) / 2.55 * 1.5)
            if lux == self.lux:
                return
            self.lux = lux
            self.sup.put("sensor.lux", str(lux))

    def go(self, seconds):
        for _ in range(int(seconds * 2)):
            self.step()
            self.settle()

    def by_hand(self, eid, state, topic, label_first):
        """A press; the relay or the panel also says so over MQTT, a moment before or after Home Assistant tells the change."""
        n = len(self.lines("change"))
        if label_first:
            self.client.fire_message(topic, b"1")
            self.pump()
        self.sup.put(eid, state, ctx=("press", None, None))
        self.until(lambda: len(self.lines("change")) > n)
        if not label_first:
            self.client.fire_message(topic, b"1")
        self.go(1)                                                   # the page is told once a second

    # ------------------------------------------------------------ what is seen of it
    def lines(self, kind):
        return [x for x in self.get("api/room/log", n="500")[1]["log"] if x["kind"] == kind]

    def rules(self):
        return [(x["rule"], x["role"], x["on"], x["level"]) for x in reversed(self.lines("switch"))]

    def new(self):
        """The calls since the last question: (service, brightness, fade)."""
        out = [(s, b["entity_id"], b.get("brightness_pct"), b.get("transition")) for s, b in self.sup.calls[getattr(self, "asked", 0):]]
        self.asked = len(self.sup.calls)
        return out

    def live(self):
        return self.get("api/room/live")[1]

    def test_the_evening(self):
        self.begin()
        doc = (self.dir / "map" / "map.json").read_bytes()
        strip, sconce = "light.cornice", "switch.sconce"

        # still light: he comes in and sits down
        self.enter(walk(DOOR, DESK, stay=9999))
        self.go(120)
        self.assertEqual((self.new(), self.live()["place"], self.live()["dark"]), ([], "desk", False))
        self.assertEqual(self.lines("decision")[0]["rule"], "S4")    # and the log says why nothing came on

        # it gets dark while he sits there
        self.daylight = DUSK
        self.go(290)
        self.assertEqual(self.new(), [])
        self.go(20)
        self.assertEqual(self.new(), [("light.turn_on", strip, 100, 60.0)])
        self.go(120)                                                 # the app's own light is not daylight
        self.assertEqual(self.new(), [])

        # he leaves; the room is empty 15 minutes later
        self.enter(walk(DESK, DOOR))
        self.go(14 * 60)
        self.assertEqual(self.new(), [])
        self.go(90)
        self.assertEqual(self.new(), [("light.turn_on", strip, 2, 20.0)])
        self.assertTrue(self.live()["empty"])

        # back: the sconce at once, the desk 20 s later
        self.go(120)
        self.enter(walk(DOOR, DESK, stay=9999))
        self.go(2)
        self.assertEqual(self.new(), [("switch.turn_on", sconce, None, None)])
        self.go(40)
        self.assertEqual(self.new(), [("light.turn_on", strip, 100, 20.0)])

        # he switches the sconce off at the wall: nobody touches it again
        self.by_hand(sconce, "off", "wall/topic", True)
        self.assertEqual((self.lines("change")[0]["origin"], [x["held"] for x in self.live()["lamps"]]), ("wall", [False, True, False]))

        # desk, bed, desk, bed: nothing goes off, the strip gets softer once he has lain down
        self.enter(walk(DESK, BED, stay=60))
        self.go(60)
        self.enter(walk(BED, DESK, stay=60))
        self.go(60)
        self.assertEqual(self.new(), [])
        self.enter(walk(DESK, BED, stay=99999))
        self.go(200)
        self.assertEqual(self.new(), [("light.turn_on", strip, 30, 20.0)])
        self.assertTrue(self.live()["sleeper"])

        # "light off", says he: dark, and it stays dark, also when the standby light would be due
        self.go(60)
        self.by_hand(strip, "off", "panel/voice", False)
        self.go(300)
        self.assertEqual((self.new(), self.live()["quiet"]), ([], True))

        # after 23:00 he gets up and goes back to bed
        while self.time_model_sec() < 23 * 3600 + 600:
            self.go(30)
        self.assertEqual(self.new(), [])
        self.enter(walk(BED, FLOOR, stay=20))
        self.go(8)
        self.assertEqual(self.new(), [("light.turn_on", strip, 3, None)])
        self.enter(walk(FLOOR, BED, stay=99999))
        self.go(90)
        self.assertEqual(self.new(), [("light.turn_off", strip, None, 20.0)])

        # the whole evening once more, as the page tells it
        self.assertEqual(self.rules(), [("C6", "cornice", True, 100), ("C2", "cornice", True, 2), ("S4", "sconce", True, None), ("C6", "cornice", True, 100),
                                        ("C8", "cornice", True, 30), ("C7", "cornice", True, 3), ("C9", "cornice", False, None)])
        self.assertFalse(self.lines("conflict"))
        self.assertEqual(self.lines("problem"), [])
        self.assertEqual([(x["origin"], x["fixes"] is not None) for x in self.lines("change")][::-1], [("wall", False), ("unknown", False), ("voice", True)])
        self.assertNotIn("switch.ceiling", [b["entity_id"] for _, b in self.sup.calls])
        self.assertEqual((self.dir / "map" / "map.json").read_bytes(), doc)
        json.dumps(self.live(), allow_nan=False)

    def time_model_sec(self):
        return self.clock.wall_ms // 1000 % 86400


if __name__ == "__main__":
    unittest.main()

"""``room.json`` strict and tolerant, the areas, and lamps in the lists of the zones (contract, section 4)."""
import copy
import unittest

from radar_zone_learner.core import roomsettings as S
from radar_zone_learner.core import roomtypes as R
from tests.editor_fixtures import example_catalog, example_map


def doc(**more):
    def zone(i, **kw):
        return {"id": f"m000{i}", "name": f"Zone {i}", "poly_cm": [[0, 0], [100, 0], [100, 100]], "margin_cm": 20, "enter": {"steps": []},
                "leave": {"steps": []}, **kw}
    return {"rev": 3, "zones": [zone(1), zone(2), zone(3)], "sources": [{"id": "s1", "node_prefix": "node_one"}, {"id": "s2", "node_prefix": "two"}],
            **more}


def good(**more):
    raw = S.defaults()
    raw["lamps"] = {"ceiling": {"entity_id": "switch.ceiling", "labels": []},
                    "sconce": {"entity_id": "switch.sconce", "labels": [{"topic": "stat/sconce/RZL", "kind": "wall", "text": ""}]},
                    "cornice": {"entity_id": "light.cornice", "labels": [{"topic": "panel/alarm/light", "kind": "alarm", "text": "on"}]}}
    raw.update(mode="control", desk_zones=["m0001"], bed_zones=["m0002"], light_entity="sensor.panel_illuminance")
    raw.update(more)
    return raw


def codes(raw, d=None):
    s, issues = S.validate(raw, d or doc())
    assert (s is None) == any(i.level == "error" for i in issues)
    return {(i.path, i.code) for i in issues}


class StrictTest(unittest.TestCase):
    def test_the_defaults_are_the_ones_of_the_owner(self):
        d = S.defaults()
        self.assertEqual(tuple(d), R.SETTINGS_KEYS)
        self.assertEqual((d["mode"], d["rev"], d["levels"], d["night_from"], d["night_to"], d["standby_until"], d["empty_min"], d["standby"]),
                         ("off", 0, {"desk": 100, "bed": 30, "path": 3, "standby": 2}, "23:00", "07:00", "23:00", 15, True))
        self.assertEqual(S.load(d), (R.RoomSettings(), []))
        self.assertEqual(S.validate(d, None), (R.RoomSettings(), []))

    def test_there_and_back(self):
        s, issues = S.validate(good(rev=9, sources=["s1"]), doc())
        self.assertEqual((issues, s.rev, s.sources), ([], 0, ("s1",)))
        self.assertEqual(S.to_json(s), {**good(sources=["s1"]), "rev": 0})
        self.assertEqual(S.load(S.to_json(s)), (s, []))

    def test_every_wrong_value_is_named(self):
        lamps = good()["lamps"]
        cases = [
            ({"schema": 2}, ("schema", "bad_schema")), ({"schema": True}, ("schema", "bad_schema")), ({"mode": "on"}, ("mode", "bad_mode")),
            ({"mode": ["off"]}, ("mode", "bad_mode")), ({"hello": 1}, ("hello", "unknown_key")), ({"lamps": 3}, ("lamps", "bad_lamps")),
            ({"lamps": {**lamps, "desk": {}}}, ("lamps/desk", "unknown_key")),
            ({"lamps": {**lamps, "cornice": {"entity_id": "switch.x", "labels": []}}}, ("lamps/cornice/entity_id", "bad_entity")),
            ({"lamps": {**lamps, "sconce": {"entity_id": "cover.x", "labels": []}}}, ("lamps/sconce/entity_id", "bad_entity")),
            ({"lamps": {**lamps, "sconce": {"entity_id": "switch.ceiling", "labels": []}}}, ("lamps/sconce/entity_id", "twice")),
            ({"lamps": {"ceiling": lamps["ceiling"], "cornice": lamps["cornice"]}}, ("lamps/sconce", "missing")),
            ({"desk_zones": ["m0009"]}, ("desk_zones", "unknown_zone")), ({"desk_zones": "m0001"}, ("desk_zones", "bad_list")),
            ({"desk_zones": ["m0002"]}, ("bed_zones", "both")), ({"bed_zones": [[]]}, ("bed_zones", "bad_list")),
            ({"sources": []}, ("sources", "bad_list")), ({"sources": ["s9"]}, ("sources", "unknown_source")), ({"sources": None}, ("sources", "bad_list")),
            ({"light_entity": "light.x"}, ("light_entity", "bad_entity")), ({"dark_below_lx": 0}, ("dark_below_lx", "bad_number")),
            ({"dark_below_lx": True}, ("dark_below_lx", "bad_number")), ({"dark_below_lx": float("nan")}, ("dark_below_lx", "bad_number")),
            ({"levels": {"desk": 100, "bed": 30, "path": 3}}, ("levels", "bad_number")),
            ({"levels": {"desk": 100, "bed": 30, "path": 2, "standby": 3}}, ("levels", "bad_order")),
            ({"levels": {"desk": 101, "bed": 30, "path": 3, "standby": 2}}, ("levels", "bad_number")),
            ({"levels": {"desk": 100.5, "bed": 30, "path": 3, "standby": 2}}, ("levels", "bad_number")),
            ({"night_from": "24:00"}, ("night_from", "bad_time")), ({"night_from": "7:00"}, ("night_from", "bad_time")),
            ({"night_to": "23:00"}, ("night_to", "same_time")), ({"standby_until": "12:00"}, ("standby_until", "bad_time")),
            ({"standby": 1}, ("standby", "bad_value")), ({"empty_min": 4}, ("empty_min", "bad_number")), ({"empty_min": "15"}, ("empty_min", "bad_number")),
        ]
        for more, want in cases:
            with self.subTest(more=more):
                self.assertIn(want, codes(good(**more)))
        for key in R.SETTINGS_KEYS:
            raw = good()
            del raw[key]
            self.assertEqual((key, "missing") in codes(raw), key not in ("schema", "rev"), key)
        for raw in (None, 3, [], "x"):
            self.assertIsNone(S.validate(raw, doc())[0])

    def test_topics(self):
        def one(topic="a/b", kind="wall", text="", **more):
            raw = good()
            raw["lamps"]["sconce"]["labels"] = [{"topic": topic, "kind": kind, "text": text, **more}]
            return {c for p, c in codes(raw) if p.startswith("lamps/sconce/labels/0")}
        self.assertEqual(one(), set())
        self.assertEqual(one("stat/tasmota_1/RESULT", text="x" * 64), set())
        for bad in ("", "x" * 129, "+/a", "a/#", "#", "$SYS/a", "a/$b", "a/b+", "a\nb", 5, None, "radar_zones/zone/x", "radar_zones", "node_one/radar/x",
                    "node_one/sensors/status"):
            self.assertEqual(one(bad), {"bad_topic"}, bad)
        self.assertEqual(one("node_one/led"), set())
        self.assertEqual(one(kind="tap"), {"bad_kind"})
        self.assertEqual(one(text="x" * 65), {"bad_text"})
        self.assertEqual(one(more=1), {"unknown_key"})
        raw = good()
        raw["lamps"]["sconce"]["labels"] = [{"topic": f"t/{i}", "kind": "wall", "text": ""} for i in range(5)]
        self.assertIn(("lamps/sconce/labels", "too_many"), codes(raw))

    def test_control_needs_a_lamp_and_should_have_a_bed(self):
        none = {r: {"entity_id": None, "labels": []} for r in R.ROLES}
        self.assertIn(("mode", "no_lamps"), codes(good(lamps=none)))
        self.assertEqual(codes(good(lamps=none, mode="show")), set())
        s, issues = S.validate(good(bed_zones=[]), doc())
        self.assertEqual([(i.code, i.level, i.text) for i in issues], [("no_bed", "warning", "Without a bed the sconce also comes on when somebody sleeps.")])
        self.assertEqual(s.mode, "control")


class TolerantTest(unittest.TestCase):
    def test_each_wrong_value_costs_only_itself(self):
        base = S.load(good(rev=4))[0]
        self.assertEqual(base.rev, 4)
        one = lambda **kw: S.load(good(rev=4, **kw))
        same = {"rev": lambda s: s.rev, "mode": lambda s: s.mode, "sources": lambda s: s.sources, "light_entity": lambda s: s.light_entity,
                "dark_below_lx": lambda s: s.dark_below_lx, "levels": lambda s: s.levels, "standby": lambda s: s.standby,
                "standby_until": lambda s: s.standby_until, "empty_min": lambda s: s.empty_min, "desk_zones": lambda s: s.desk_zones}
        for key, bad, want in (("mode", "x", "off"), ("sources", ["x"], None), ("light_entity", 5, None), ("dark_below_lx", "9", 20.0),
                               ("levels", {"desk": 1, "bed": 2, "path": 3, "standby": 4}, R.Levels()), ("standby", "yes", True),
                               ("standby_until", "24:00", 1380), ("empty_min", 90, 15), ("desk_zones", ["m0001", "x", 4], ("m0001",))):
            s, notes = one(**{key: bad})
            self.assertEqual(same[key](s), want, key)
            self.assertEqual(len(notes), 1, key)
            for other in same:
                if other != key:
                    self.assertEqual(same[other](s), same[other](base), (key, other))
        self.assertEqual(S.load(good(rev=-1))[0].rev, 0)
        s, notes = one(night_from="23:61")
        self.assertEqual((s.night_from, s.night_to, len(notes)), (1380, 420, 1))
        self.assertEqual(one(desk_zones=["m0002"])[0].desk_zones, ())               # it stays the bed
        self.assertEqual(one(later=5), (base, []))

    def test_a_number_too_large_for_a_float(self):
        huge = 10 ** 400
        for key, value in (("empty_min", huge), ("empty_min", -huge), ("dark_below_lx", huge), ("levels", {"desk": huge, "bed": 30, "path": 3, "standby": 2})):
            raw = {**S.to_json(R.RoomSettings()), key: value}
            got, notes = S.load(raw)
            self.assertEqual((got, len(notes)), (R.RoomSettings(), 1), key)
            self.assertIsNone(S.validate(raw, None)[0])

    def test_lamps_and_labels(self):
        raw = good()
        raw["lamps"]["sconce"]["entity_id"] = "switch.ceiling"
        raw["lamps"]["cornice"]["labels"] += [{"topic": "#", "kind": "wall", "text": ""}, 5, {"topic": "ok", "kind": "wave"}]
        s, notes = S.load(raw)
        self.assertEqual((s.ceiling.entity_id, s.sconce.entity_id, s.cornice.entity_id), ("switch.ceiling", None, "light.cornice"))
        self.assertEqual([x.topic for x in s.cornice.labels], ["panel/alarm/light", "ok"])
        self.assertEqual(len(notes), 3)

    def test_other_files(self):
        for raw in (None, [], "x"):
            self.assertEqual(S.load(raw)[0], R.RoomSettings())
        s, notes = S.load(good(schema=2))
        self.assertEqual((s, len(notes)), (R.RoomSettings(), 1))
        for key in good():
            for bad in (None, 5, "x", [], {}, [None], {"a": 1}, float("inf"), True):
                S.validate(good(**{key: bad}), doc())
                self.assertEqual(S.load(S.to_json(S.load(good(**{key: bad}))[0]))[1], [])


class AreasTest(unittest.TestCase):
    def test_a_zone_that_is_gone_is_left_out(self):
        s = S.load(good(desk_zones=["m0001", "m0009"]))[0]
        a = S.areas(s, doc())
        self.assertEqual(a.desk, (R.Area("m0001", ((0, 0), (100, 0), (100, 100)), 20),))
        self.assertEqual([x.zone for x in a.bed], ["m0002"])
        self.assertEqual(S.areas(s, None), R.Areas())


class UsesTest(unittest.TestCase):
    LAMP = "light.floor_lamp"

    def uses(self, step, catalog=True, ids=None, event="leave"):
        d = doc()
        d["zones"][1][event]["steps"] = [{"delay_s": 5}, step]
        return S.find_uses(d, ids or [self.LAMP, "switch.other", None], example_catalog() if catalog else None)

    def test_by_entity(self):
        for catalog in (True, False):
            got = self.uses({"action": "light.turn_on", "target": {"entity_id": ["light.x", self.LAMP]}, "data": {}}, catalog)
            self.assertEqual(got, [{"entity_id": self.LAMP, "zone": "m0002", "zone_name": "Zone 2", "event": "leave", "step": 1, "via": "entity",
                                    "path": "zones/1/leave/steps/1"}])

    def test_by_device_and_area(self):
        for key, value, via in (("device_id", "dev1", "device"), ("area_id", "living_room", "area")):
            step = {"action": "light.turn_off", "target": {key: [value]}, "data": {}}
            self.assertEqual([u["via"] for u in self.uses(step)], [via])
            self.assertEqual(self.uses(step, catalog=False), [])
            self.assertEqual(self.uses({**step, "action": "media_player.turn_off"}), [])      # not for a lamp
            self.assertEqual([u["via"] for u in self.uses({**step, "action": "homeassistant.turn_off"})], [via])

    def test_all_and_the_data(self):
        step = {"action": "light.turn_off", "target": {"entity_id": ["all"]}, "data": {}}
        self.assertEqual([u["entity_id"] for u in self.uses(step, False, [self.LAMP, "switch.other"])], [self.LAMP])
        for data in ({"entities": {self.LAMP: "on"}}, {"entity_id": "{{ 'light.floor_lamp' if x }}"}):
            self.assertEqual(len(self.uses({"action": "scene.apply", "target": {}, "data": data})), 1)
        for data in ({"entity_id": "light.floor_lamp_2"}, {"entity_id": "xlight.floor_lamp"}, {"message": self.LAMP}):
            self.assertEqual(self.uses({"action": "scene.apply", "target": {}, "data": data}), [])

    def test_the_example_map(self):
        d = example_map()
        before = copy.deepcopy(d)
        for u in S.find_uses(d, [self.LAMP], example_catalog()):
            _, i, event, _, k = u["path"].split("/")
            self.assertEqual((d["zones"][int(i)]["id"], u["step"]), (u["zone"], int(k)))
        self.assertEqual(d, before)
        self.assertEqual(S.find_uses(None, [self.LAMP], None), [])


if __name__ == "__main__":
    unittest.main()

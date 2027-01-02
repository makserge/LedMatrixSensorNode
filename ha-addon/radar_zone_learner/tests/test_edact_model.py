"""Map editor, part B: the checks and texts of the lists of actions (``core/actionmodel.py``)."""
import copy
import json
import unittest

from radar_zone_learner.core import actionmodel as M
from tests import editor_fixtures as F

CAT = F.example_catalog()
LAMP = {"entity_id": ["light.floor_lamp"]}


def lst(steps, conditions=(), cat=CAT, allow=False):
    return M.validate_list(steps, list(conditions), cat, allow, "")


def codes(issues, level="error"):
    return [i.code for i in issues if i.level == level]


class StepTest(unittest.TestCase):
    def one(self, step, **kw):
        steps, _, issues = lst([step], **kw)
        return (steps[0] if steps else None), issues

    def refused(self, step, code, **kw):
        _, issues = self.one(step, **kw)
        self.assertIn(code, codes(issues), step)

    def test_the_example_zones_are_clean_already(self):
        for z in F.example_map()["zones"]:
            clean, issues = M.validate_zone(z, None, CAT, False, "zones/0")
            self.assertEqual(issues, [])
            self.assertEqual(clean, {k: z[k] for k in ("enter", "leave", "on_sensor_loss")})

    def test_what_people_paste(self):
        want = {"action": "light.turn_on", "target": LAMP, "data": {"brightness_pct": 60}}
        for raw in ({"service": "light.turn_on", "target": {"entity_id": "light.floor_lamp"}, "data": {"brightness_pct": "60"}},
                    {"action": "Light.Turn_On", "entity_id": "light.floor_lamp", "data": {"brightness_pct": 60}, "metadata": {}, "alias": "x"},
                    {"action": "light.turn_on", "data": {"entity_id": "light.floor_lamp", "brightness_pct": 60}, "enabled": True}):
            self.assertEqual(self.one(raw), (want, []))

    def test_waits(self):
        for raw, secs in ((90, 90), ("00:01:30", 90), ("01:00", 3600), ({"minutes": 2, "seconds": 5}, 125), ("45", 45), ({"hours": "6"}, 21600)):
            self.assertEqual(self.one({"delay": raw}), ({"delay_s": secs}, []), raw)
        for raw in (0, -5, 21601, "x", None, True, {}, {"weeks": 1}, {"seconds": -1}, [], 1e14, "1:99", "٣"):
            self.refused({"delay": raw}, "bad_wait")
        self.refused({"delay_s": 5, "action": "light.turn_on"}, "bad_step")

    def test_what_belongs_into_a_script(self):
        for k in ("if", "choose", "repeat", "wait_template", "wait_for_trigger", "parallel", "sequence", "stop", "event", "condition",
                  "variables", "response_variable"):
            _, issues = self.one({k: [], "action": "light.turn_on"})
            self.assertEqual(codes(issues), ["use_script"])
            self.assertIn("script", issues[0].text)
        self.refused({"action": "light.turn_on", "target": LAMP, "enabled": False}, "disabled_step")
        self.refused({"action": "light.turn_on", "target": LAMP, "timeout": 5}, "unknown_key")

    def test_blocked_services_in_every_spelling(self):
        for s in ("homeassistant.restart", "HomeAssistant.Restart", " homeassistant.stop ", "hassio.host_reboot", "backup.create",
                  "recorder.purge", "recorder.purge_entities", "shell_command.rm", "python_script.x"):
            self.refused({"action": s}, "blocked")
        self.assertNotIn("blocked", codes(self.one({"action": "homeassistant.restart"}, allow=True)[1]))
        for s in ("light", "light.turn_on/../../x", "a.b.c", "{{ x }}.y", "", None, 5, ["light.turn_on"], "light.turn_on\n."):
            self.refused({"action": s}, "bad_action")

    def test_against_the_catalogue(self):
        self.refused({"action": "light.explode"}, "unknown_service")
        self.refused({"action": "notify.mobile_app_pixel", "data": {}}, "missing_field")
        self.refused({"action": "light.turn_on"}, "missing_target")
        self.refused({"action": "light.turn_on", "target": LAMP, "data": {"brightness_pct": "much"}}, "not_a_number")
        self.assertEqual(self.one({"action": "light.turn_on", "target": LAMP, "data": {"brightness_pct": "{{ people * 20 }}"}})[1], [])
        for raw, code in (({"action": "light.turn_on", "target": LAMP, "data": {"brightness_pct": 400}}, "out_of_range"),
                          ({"action": "light.turn_on", "target": LAMP, "data": {"glow": 1}}, "unknown_field"),
                          ({"action": "light.turn_on", "target": {"entity_id": ["light.gone"]}}, "unknown_entity"),
                          ({"action": "light.turn_on", "target": {"area_id": ["attic"]}}, "unknown_area"),
                          ({"action": "light.turn_on", "target": {"entity_id": ["media_player.tv"]}}, "wrong_kind")):
            step, issues = self.one(raw)
            self.assertIsNotNone(step)
            self.assertEqual((codes(issues), codes(issues, "warning")), ([], [code]))

    def test_selectors(self):
        def check(selector, value):
            return M._check_field({"key": "k", "selector": selector}, value, "p")
        sel = {"select": {"options": ["a", {"value": "b", "label": "B"}]}}
        self.assertIsNone(check(sel, "b")[1])
        self.assertEqual(check(sel, "c")[1].code, "not_an_option")
        self.assertEqual(check(sel, ["a"])[1].code, "not_an_option")
        self.assertIsNone(check({"select": {"options": ["a"], "multiple": True}}, ["a"])[1])
        self.assertIsNone(check({"select": {"options": ["a"], "custom_value": True}}, "z")[1])
        self.assertEqual(check({"boolean": None}, "off"), (False, None))
        self.assertEqual(check({"boolean": {}}, 3)[1].code, "bad_value")
        self.assertEqual(check({"color_rgb": None}, [1, 2, 300])[1].code, "bad_value")
        self.assertEqual(check({"entity": {}}, "lamp")[1].code, "bad_value")
        self.assertEqual(check({"text": None}, {"a": 1})[1].code, "bad_value")
        self.assertIsNone(check({"something_new": {}}, {"a": 1})[1])

    def test_targets(self):
        for t in ({"entity_id": ["Lamp"]}, {"entity_id": ["{{ x }}"]}, {"device_id": ["a/b"]}, {"entity_id": [5]}, {"entity_id": {"a": 1}}):
            self.refused({"action": "light.turn_on", "target": t}, "bad_id")
        self.refused({"action": "light.turn_on", "target": {"floor_id": "x"}}, "bad_target")
        self.refused({"action": "light.turn_on", "target": "light.floor_lamp"}, "bad_target")
        self.assertEqual(self.one({"action": "light.turn_on", "target": {"entity_id": "all"}})[1], [])

    def test_limits(self):
        step = {"action": "light.turn_off", "target": LAMP}
        self.assertEqual(codes(lst([step] * 20)[2]), [])
        self.assertEqual(codes(lst([step] * 21)[2]), ["too_many"])
        self.refused({"action": "notify.mobile_app_pixel", "data": {"message": "ж" * 2100}}, "too_big")
        deep = []
        for _ in range(500):
            deep = [deep]
        for bad in (deep, float("inf"), "\ud800", {"a": float("nan")}):
            self.refused({"action": "notify.mobile_app_pixel", "data": {"message": bad}}, "bad_value")


class ConditionTest(unittest.TestCase):
    def test_validation(self):
        good = [{"type": "time", "after": "7:05", "before": None}, {"type": "state", "entity_id": "sun.sun", "op": "is_not", "value": "x"}]
        _, conds, issues = lst([], good)
        self.assertEqual((conds[0], issues), ({"type": "time", "after": "07:05", "before": None}, []))
        for bad in ({"type": "time"}, {"type": "time", "after": "24:00"}, {"type": "time", "after": "08:00", "before": "08:00"}, 5,
                    {"type": "sun"}, {"type": "state", "entity_id": "x", "value": "on"}, {"type": "state", "entity_id": "a.b", "value": True},
                    {"type": "state", "entity_id": "a.b", "op": "gt", "value": "1"}, {"type": "time", "after": [1]},
                    {"type": "state", "entity_id": "a.b", "op": "above", "value": "dark"},
                    {"type": "state", "entity_id": "a.b", "op": "below", "value": "nan"}):
            self.assertEqual(len(codes(lst([], [bad])[2])), 1, bad)
        self.assertEqual(codes(lst([], good * 3)[2]), ["too_many"])

    def test_time_window(self):
        def holds(after, before, minute):
            return M.conditions_hold([{"type": "time", "after": after, "before": before}], minute, {})[0]
        night = [holds("17:00", "01:00", m) for m in (1019, 1020, 1439, 0, 59, 60, 720)]
        self.assertEqual(night, [False, True, True, True, True, False, False])
        self.assertEqual([holds("08:00", "09:00", m) for m in (479, 480, 539, 540)], [False, True, True, False])
        self.assertEqual([holds(None, "09:00", m) for m in (0, 540)], [True, False])
        self.assertEqual([holds("09:00", None, m) for m in (539, 1439)], [False, True])
        self.assertIn("It was 12:00", M.conditions_hold([{"type": "time", "after": "17:00", "before": "01:00"}], 720, {})[1])

    def test_state(self):
        def holds(op, value, states):
            return M.conditions_hold([{"type": "state", "entity_id": "a.b", "op": op, "value": value}], 0, states)
        self.assertTrue(holds("is", "on", {"a.b": "on"})[0])
        self.assertFalse(holds("is", "on", {"a.b": "off"})[0])
        self.assertTrue(holds("is_not", "on", {"a.b": "off"})[0])
        self.assertFalse(holds("is_not", "on", {})[0])                           # cannot be read: does not run
        self.assertFalse(holds("is_not", "on", {"a.b": "unavailable"})[0])
        self.assertTrue(holds("is", "unavailable", {"a.b": "unavailable"})[0])
        self.assertIn("a.b was off", holds("is", "on", {"a.b": "off"})[1])

    def test_threshold(self):
        def holds(op, value, now):
            states = {} if now is None else {"a.b": now}
            return M.conditions_hold([{"type": "state", "entity_id": "a.b", "op": op, "value": value}], 0, states)
        self.assertEqual([holds("below", "30", n)[0] for n in ("0.0", "29.9", "30", "31")], [True, True, False, False])
        self.assertEqual([holds("above", "30", n)[0] for n in ("31", "30", "-5")], [True, False, False])
        for now in (None, "unavailable", "unknown", "on", "inf"):                 # no number: the list does not run
            self.assertFalse(holds("below", "30", now)[0], now)
            self.assertFalse(holds("above", "30", now)[0], now)
        self.assertIn("a.b was 45", holds("below", "30", "45")[1])
        _, conds, issues = lst([], [{"type": "state", "entity_id": "a.b", "op": "below", "value": " 7,5 "}])
        self.assertEqual((conds[0]["value"], [i.level for i in issues]), ("7.5", ["warning"]))   # a.b is in no catalogue

    def test_or(self):
        """`or` joins a condition to the one before it; of such a group one is enough, and all groups must hold."""
        def is_on(entity, **kw):
            return {"type": "state", "entity_id": entity, "op": "is", "value": "on", **kw}
        a, b, c, d = is_on("a.a"), is_on("a.b", **{"or": True}), is_on("a.c"), is_on("a.d", **{"or": True})
        for on in range(16):
            A, B, C, D = (bool(on & 1 << i) for i in range(4))
            states = {"a." + n: "on" if v else "off" for n, v in zip("abcd", (A, B, C, D))}
            self.assertEqual(M.conditions_hold([a, b, c, d], 0, states)[0], (A or B) and (C or D), states)
            self.assertEqual(M.conditions_hold([a, b, c], 0, states)[0], (A or B) and C, states)
            self.assertEqual(M.conditions_hold([c, a, b], 0, states)[0], C and (A or B), states)
        self.assertTrue(M.conditions_hold([a, b], 0, {"a.b": "on"})[0])           # one that cannot be read does not spoil the other
        dark = {"type": "state", "entity_id": "s.lux", "op": "below", "value": "300"}
        self.assertEqual(M.conditions_hold([dark, b, {"type": "time", "after": "17:00", "before": None, "or": True}], 720, {"s.lux": "1600"}),
                         (False, "None of these was true: s.lux was 1600 (wanted: below 300); The state of a.b could not be read; It was 12:00 (wanted: from 17:00)."))
        self.assertEqual(M.conditions_hold([dark], 0, {"s.lux": "1600"})[1], "s.lux was 1600; the list runs only when it is below 300.")

    def test_or_is_checked_and_cleaned(self):
        time = {"type": "time", "after": "07:00", "before": None}
        self.assertEqual(lst([], [{**time, "or": True}, {**time, "or": True}, {**time, "or": False}, time])[1:], ([time, {**time, "or": True}, time, time], []))
        for bad in (None, 1, "true", [], {}):
            self.assertEqual(codes(lst([], [time, {**time, "or": bad}])[2]), ["bad_condition"], bad)


class ZoneTest(unittest.TestCase):
    def setUp(self):
        self.zone = F.example_map()["zones"][0]

    def check(self, zone, old, cat):
        return M.validate_zone(zone, old, cat, False, "zones/0")

    def test_without_home_assistant_only_unchanged_lists_pass(self):
        moved = copy.deepcopy(self.zone)
        moved["leave"]["after_s"] = 100
        moved["enter"]["conditions"] = []
        self.assertEqual(self.check(moved, self.zone, None)[1], [])
        moved["enter"]["steps"][0]["data"]["brightness_pct"] = 5
        _, issues = self.check(moved, self.zone, None)
        self.assertEqual([(i.code, i.path) for i in issues], [("no_catalog", "zones/0/enter/steps")])
        self.assertEqual(codes(self.check(self.zone, None, None)[1]), ["no_catalog", "no_catalog"])
        moved["enter"]["steps"] = []
        self.assertEqual(self.check(moved, self.zone, None)[1], [])               # taking actions away needs no catalogue

    def test_an_integration_that_is_away_does_not_refuse_an_unchanged_list(self):
        cat = F.example_catalog()
        cat["services"] = [s for s in cat["services"] if s["id"] != "scene.turn_on"]
        _, issues = self.check(self.zone, self.zone, cat)
        self.assertEqual((codes(issues), codes(issues, "warning")), ([], ["unknown_service"]))
        self.assertEqual(codes(self.check(self.zone, None, cat)[1]), ["unknown_service"])

    def test_a_blocked_action_is_refused_even_when_it_is_unchanged(self):
        self.zone["enter"]["steps"] = [{"action": "homeassistant.restart", "target": {}, "data": {}}]
        self.assertIn("blocked", codes(self.check(self.zone, self.zone, CAT)[1]))

    def test_delay_and_loss(self):
        for value in (2, 901, "60", None, True, 5.5, 10 ** 400):
            self.zone["leave"]["after_s"] = value
            self.assertEqual(codes(self.check(self.zone, None, CAT)[1]), ["out_of_range"], value)
        self.zone["leave"]["after_s"] = 60
        self.assertNotIn("stay_min", self.check(self.zone, None, CAT)[0]["leave"])
        for value in (4, 721, "60", True, 5.5):
            self.zone["leave"]["stay_min"] = value
            self.assertEqual(codes(self.check(self.zone, None, CAT)[1]), ["out_of_range"], value)
        self.zone["leave"]["stay_min"] = 120
        self.assertEqual(self.check(self.zone, None, CAT)[0]["leave"]["stay_min"], 120)
        for loss, n in (({"mode": "run_leave", "after_min": 0}, 1), ({"mode": "x"}, 1), (7, 1), (None, 0), ({"mode": "run_leave", "after_min": 5}, 0)):
            self.zone["on_sensor_loss"] = loss
            self.assertEqual(len(self.check(self.zone, None, CAT)[1]), n, loss)

    def test_the_longest_stay_at_night(self):
        self.zone["leave"].update(stay_min=240, stay_night_min=30)
        self.assertEqual([i.code for i in self.check(self.zone, None, CAT)[1]], ["no_night"])
        self.zone["night"] = {"from": "22:00", "until": "sunrise", "lamps": [{"entity_id": "light.sofa"}]}
        self.assertEqual(self.check(self.zone, None, CAT)[0]["leave"]["stay_night_min"], 30)
        self.zone["leave"]["stay_night_min"] = None
        self.assertNotIn("stay_night_min", self.check(self.zone, None, CAT)[0]["leave"])
        self.zone["leave"]["stay_night_min"] = 4
        self.assertIn("leave/stay_night_min", self.check(self.zone, None, CAT)[1][0].path)

    def test_never_raises_and_its_result_is_json(self):
        junk = [None, True, 0, -1, 1.5, 10 ** 400, "", "x", "\ud800", [], [[]], [None], {}, {"a": 1}, {"entity_id": [None]}, [{"action": {}}],
                [{"action": "light.turn_on", "data": {"brightness_pct": {}}, "target": {"entity_id": [[1]]}}], {"steps": 5, "conditions": "x"},
                {"steps": [{"delay": {"hours": []}}], "conditions": [{"type": "state", "op": []}]}, {"mode": []}, {"after_mode": [], "after_s": {}}]
        for a in junk:
            for old in (None, self.zone, a):
                out, issues = M.validate_zone(a, old, CAT, False, "z")
                for key in ("enter", "leave", "on_sensor_loss"):
                    out, issues = M.validate_zone({**self.zone, key: a}, old, CAT, False, "z")
                    json.dumps([i.json() for i in issues])
            for key in ("action", "target", "data", "entity_id", "delay", "data_template"):
                lst([{"action": "light.turn_on", key: a}])
            for key in ("type", "after", "entity_id", "value", "op"):
                for kind in ("time", "state"):
                    lst([], [{"type": kind, "entity_id": "a.b", "value": "x", key: a}])
            lst(a, [a])


class TextTest(unittest.TestCase):
    def test_texts(self):
        steps = F.example_map()["zones"][0]["leave"]["steps"]
        self.assertEqual([M.describe_step(s, CAT) for s in steps],
                         ["Light: Turn off (Floor lamp)", "Wait 10 minutes", "Media player: Turn off (TV)"])
        self.assertEqual(M.describe_step(steps[0], None), "Light: Turn off (light.floor_lamp)")
        self.assertEqual(M.wait_text(3661), "1 hour 1 minute 1 second")
        many = {"action": "light.turn_on", "target": {"entity_id": ["light.a", "light.b"], "area_id": ["living_room", "x"]}, "data": {}}
        self.assertEqual(M.short_step(many, CAT), "light.a, light.b, Living room and 1 more on")
        self.assertEqual(M.short_step({"action": "scene.turn_on", "target": {"entity_id": ["scene.evening_tv"]}, "data": {}}, CAT),
                         "scene Evening TV")


if __name__ == "__main__":
    unittest.main()

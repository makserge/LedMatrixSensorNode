"""Made-up data for the tests of all three parts of the map editor (FROZEN). No real flat, sensor or event is in here.

``example_map`` is a valid document, ``example_state`` / ``example_live`` / ``example_catalog`` are full answers of the API: what part A
and part B must produce and what part C must show. ``POSE_VECTORS`` ties ``core/mapgeom.py`` to ``editor_assets/geom.js``.
"""
import base64
import copy
import struct
import zlib

T0 = 1_767_571_200_000                       # 2026-01-05 00:00 UTC

# (pose, radar metres, map centimetres)
_P = {"x_cm": 100, "y_cm": 200}
POSE_VECTORS = (
    ({**_P, "heading_deg": 0, "mirror": False}, (1.0, 2.0), (0.0, 0.0)),
    ({**_P, "heading_deg": 90, "mirror": False}, (1.0, 2.0), (300.0, 100.0)),
    ({**_P, "heading_deg": 180, "mirror": False}, (1.0, 2.0), (200.0, 400.0)),
    ({**_P, "heading_deg": 270, "mirror": False}, (1.0, 2.0), (-100.0, 300.0)),
    ({**_P, "heading_deg": 90, "mirror": True}, (1.0, 2.0), (300.0, 300.0)),
    ({**_P, "heading_deg": 180, "mirror": True}, (1.0, 2.0), (0.0, 400.0)),
    ({**_P, "heading_deg": 0, "mirror": False, "height_cm": 220, "tilt_deg": 45}, (1.0, 2.0), (0.0, 40.0)),      # 1.2 m above the trunk: 1.6 m along the floor
    ({**_P, "heading_deg": 90, "mirror": True, "height_cm": 100}, (1.0, 2.0), (300.0, 300.0)),                    # as high as the trunk: nothing to correct
)

ROOMS = (("r1", "Living room", (20, 20, 340, 260), 6.4, 4.8), ("r2", "Bedroom", (340, 20, 620, 220), None, None),
         ("r3", "Kitchen", (20, 260, 340, 420), 6.4, None))
FLOOR_W, FLOOR_H = 128, 88                   # 10 cm cells of a 640 x 440 px picture at 50 px per metre


def floor_bits() -> str:
    """Row by row; cell ``i`` is bit ``i & 7`` (least significant first) of byte ``i >> 3``."""
    out = bytearray((FLOOR_W * FLOOR_H + 7) // 8)
    for r in range(FLOOR_H):
        for c in range(FLOOR_W):
            x, y = (c + 0.5) * 5, (r + 0.5) * 5
            if any(b[0] <= x < b[2] and b[1] <= y < b[3] for _, _, b, _, _ in ROOMS):
                i = r * FLOOR_W + c
                out[i >> 3] |= 1 << (i & 7)
    return base64.b64encode(bytes(out)).decode("ascii")


def example_png(w: int = 640, h: int = 440) -> bytes:
    """A plain PNG (8 bit, palette)."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0)) + chunk(b"PLTE", b"\xbc\xd7\xf5")
            + chunk(b"IDAT", zlib.compress(bytes((w + 1) * h))) + chunk(b"IEND", b""))


_MAP = {
    "schema": 1, "rev": 17, "next_zone": 4, "next_source": 3,
    "picture": {"sha": "0123456789ab", "w": 640, "h": 440, "px_per_m": 50.0, "scale_from": "rooms"},
    "rooms": [{"id": i, "name": n, "box_px": list(b), "w_m": w, "h_m": h} for i, n, b, w, h in ROOMS],
    "floor": {"cell_cm": 10, "w": FLOOR_W, "h": FLOOR_H, "bits_b64": floor_bits()},
    "sources": [
        {"id": "s1", "type": "ld2454", "name": "Living room radar", "node_prefix": "led_matrix_node", "attached": True, "enabled": True,
         "pose": {"x_cm": 48, "y_cm": 280, "heading_deg": 90, "heading_mode": "auto", "mirror": False, "mirror_mode": "auto"},
         "range_cm": 600, "fov_deg": 120},
        {"id": "s2", "type": "ld2454", "name": "Bedroom radar", "node_prefix": "node_two", "attached": False, "enabled": True,
         "pose": {"x_cm": 1232, "y_cm": 240, "heading_deg": 270, "heading_mode": "hand", "mirror": False, "mirror_mode": "auto"},
         "range_cm": 600, "fov_deg": 120}],
    "zones": [
        {"id": "m0001", "name": "Sofa", "poly_cm": [[120, 100], [420, 100], [420, 250], [120, 250]], "count_passers": False,
         "margin_cm": 25, "sources": "auto", "on_sensor_loss": {"mode": "nothing"},
         "enter": {"conditions": [{"type": "time", "after": "17:00", "before": "01:00"}],
                   "steps": [{"action": "light.turn_on", "target": {"entity_id": ["light.floor_lamp"]}, "data": {"brightness_pct": 60}},
                             {"action": "scene.turn_on", "target": {"entity_id": ["scene.evening_tv"]}, "data": {}}]},
         "leave": {"after_s": 300, "after_mode": "auto", "conditions": [],
                   "steps": [{"action": "light.turn_off", "target": {"entity_id": ["light.floor_lamp"]}, "data": {}},
                             {"delay_s": 600},
                             {"action": "media_player.turn_off", "target": {"entity_id": ["media_player.tv"]}, "data": {}}]}},
        {"id": "m0002", "name": "Bed", "poly_cm": [[880, 70], [1210, 70], [1210, 300], [880, 300]], "count_passers": False,
         "margin_cm": 25, "sources": ["s2"], "on_sensor_loss": {"mode": "run_leave", "after_min": 15},
         "enter": {"conditions": [{"type": "state", "entity_id": "sun.sun", "op": "is", "value": "below_horizon"}],
                   "steps": [{"action": "notify.mobile_app_pixel", "target": {}, "data": {"message": "Somebody is in {{ zone }}"}}]},
         "leave": {"after_s": 60, "after_mode": "fixed", "conditions": [], "steps": []}},
        {"id": "m0003", "name": "Kitchen table", "poly_cm": [[220, 600], [480, 600], [480, 770], [220, 770]], "count_passers": True,
         "margin_cm": 0, "sources": "auto", "on_sensor_loss": {"mode": "nothing"},
         "enter": {"conditions": [], "steps": []}, "leave": {"after_s": 120, "after_mode": "auto", "conditions": [], "steps": []}}],
}

_EST = {"status": "found", "heading_deg": 90, "mirror": False, "share": 0.93, "next_share": 0.71, "other_deg": None, "walk_s": 21600,
        "need_s": 1800, "at_ms": T0, "text": "93 % of 6 h of walking falls on the floor of the map; the next best direction gives 71 %."}

_STATE = {
    "token": "test-token", "version": "0.0.0", "now_ms": T0 + 71_640_000, "rev": 17, "map": None,
    "picture": {"sha": "0123456789ab", "url": "./picture.png?v=0123456789ab"},
    "sources": [
        {"id": "s1", "pose": {"x_cm": 48, "y_cm": 280, "heading_deg": 90, "mirror": False}, "estimate": _EST, "sector_cm": [],
         "has_positions": True, "ignore": [{"id": "ig1", "x_m": 0.4, "y_m": 5.6, "r_m": 0.4}]},
        {"id": "s2", "pose": {"x_cm": 1232, "y_cm": 240, "heading_deg": 270, "mirror": False},
         "estimate": dict(_EST, status="too_little", heading_deg=None, mirror=None, share=0.0, next_share=0.0, walk_s=540,
                          text="Only 9 minutes of walking seen; 30 are needed. It will be checked by itself, nothing to do."),
         "sector_cm": [], "has_positions": True, "ignore": []}],
    "found": [{"node_prefix": "led_matrix_node", "type": "ld2454", "attached": True, "used_by": "s1"},
              {"node_prefix": "node_three", "type": "ld2454", "attached": False, "used_by": None}],
    "scanning": False,
    "zones_info": {"m0001": {"entity_id": "binary_sensor.radar_zone_sofa", "area_m2": 4.5, "covered_by": ["s1"], "delay_s": 300},
                   "m0002": {"entity_id": "binary_sensor.radar_zone_bed", "area_m2": 7.6, "covered_by": ["s2"], "delay_s": 60},
                   "m0003": {"entity_id": "binary_sensor.radar_zone_kitchen_table", "area_m2": 4.4, "covered_by": [], "delay_s": 120}},
    "learned_places": [{"id": "l0001", "name": "Desk", "poly_cm": [[470, 340], [650, 340], [650, 490], [470, 490]]}],
    "actions": {"available": True, "reason": "", "paused": False, "allow_system": False},
}

_LIVE = {
    "now_ms": T0 + 71_640_000, "rev": 17, "paused": False, "switches": {"live": False, "control": False, "heat": False},
    "sources": [{"id": "s1", "state": "live", "last_ms": T0 + 71_639_000, "why": ""},
                {"id": "s2", "state": "silent", "last_ms": T0 + 71_460_000, "why": "No data for 3 min; its board is offline (node_two)."}],
    "people": [{"x_cm": 172, "y_cm": 208, "sources": ["s1"]}],
    "zones": [{"id": "m0001", "state": "occupied", "people": 1, "since_ms": T0 + 70_920_000, "left_s": None, "sources": ["s1"],
               "delay_s": 300, "why": "Someone has been inside for 12 min (seen by Living room radar). Ran at 19:42: Floor lamp on."},
              {"id": "m0002", "state": "unavailable", "people": 0, "since_ms": None, "left_s": None, "sources": [], "delay_s": 60,
               "why": "Bedroom radar is silent and no other sensor covers this zone. Its actions are paused, nothing was switched."},
              {"id": "m0003", "state": "no_sensor", "people": 0, "since_ms": None, "left_s": None, "sources": [], "delay_s": 120,
               "why": "No sensor covers this zone. Its actions do not run."}],
    "runs": [{"id": "r12", "zone": "m0001", "event": "leave", "state": "waiting", "test": False, "started_ms": T0 + 71_600_000,
              "resume_ms": T0 + 72_200_000, "held": "", "steps": [{"text": "Light: Turn off (Floor lamp)", "state": "ok", "error": ""},
                                                      {"text": "Wait 10 minutes", "state": "running", "error": ""},
                                                      {"text": "Media player: Turn off (TV)", "state": "waiting", "error": ""}]}],
    "activity": [{"id": "b7", "ms": T0 + 70_920_000, "kind": "run", "text": "Sofa: entered, 2 actions ran, all ok",
                  "why": "Light: Turn on (Floor lamp), Scene: Activate (Evening TV)", "zone": "m0001", "source": None, "level": "info"},
                 {"id": "a3", "ms": T0 + 70_800_000, "kind": "missed", "text": "Bed: walked through, not counted",
                  "why": "Too fast to count: a zone needs someone who slows down.", "zone": "m0002", "source": "s2", "level": "info"}],
    "adjusted": [{"id": "d-m0001-3", "ms": T0, "text": "Sofa: leave delay 3 to 5 min", "why": "In 4 of the last 20 absences the person was "
                  "back within 4 min.", "zone": "m0001", "source": None, "undone": False, "can_undo": True}],
    "problems": [{"id": "source-s2", "text": "Bedroom radar has been silent for 3 min.", "why": "Its board is offline (node_two).",
                  "zone": None, "source": "s2", "level": "warning"}],
}

_SUGGEST = {
    "ok": True, "watched_days": 7, "stayed_s": 36000, "need_days": 3, "text": "", "cautions": [],
    "places": [
        {"id": "27_18", "poly_cm": [[200, 130], [340, 130], [340, 230], [200, 230]], "minutes": 400, "days": 7, "at": {"own": [1.05, 2.22]},
         "why": "Somebody was seen staying here for about 6.5 h in all, on 7 of 7 days watched, mostly in the evening."},
        {"id": "56_40", "poly_cm": [[500, 350], [620, 350], [620, 450], [500, 450]], "minutes": 150, "days": 5, "at": {"own": [-1.2, 5.12]},
         "why": "Somebody was seen staying here for about 2.5 h in all, on 5 of 7 days watched."},
        {"id": "59_69", "poly_cm": [[540, 640], [640, 640], [640, 740], [540, 740]], "minutes": 45, "days": 4, "at": {"own": [-4.1, 5.42]},
         "why": "Somebody was seen staying here for about 45 minutes in all, on 4 of 7 days watched, mostly in the morning."}],
    "left_out": ["1 place was left out: less than 20 minutes or fewer than 3 days so far."],
    "poses": [{"x_cm": 48, "y_cm": 280, "heading_deg": 90, "mirror": False}, {"x_cm": 1232, "y_cm": 240, "heading_deg": 270, "mirror": False}],
    "refused": [],
}

_CATALOG = {
    "ok": True, "made_ms": T0, "text": "",
    "services": [
        {"id": "light.turn_on", "name": "Turn on", "domain_name": "Light", "description": "Turns on one or more lights.",
         "target": {"entity": [{"domain": ["light"]}]},
         "fields": [{"key": "brightness_pct", "name": "Brightness", "description": "", "required": False, "advanced": False, "example": 47,
                     "default": None, "selector": {"number": {"min": 0, "max": 100, "unit_of_measurement": "%"}}},
                    {"key": "transition", "name": "Transition", "description": "", "required": False, "advanced": True, "example": None,
                     "default": None, "selector": {"number": {"min": 0, "max": 300, "unit_of_measurement": "seconds"}}}]},
        {"id": "light.turn_off", "name": "Turn off", "domain_name": "Light", "description": "", "target": {"entity": [{"domain": ["light"]}]},
         "fields": []},
        {"id": "scene.turn_on", "name": "Activate", "domain_name": "Scene", "description": "", "target": {"entity": [{"domain": ["scene"]}]},
         "fields": []},
        {"id": "media_player.turn_off", "name": "Turn off", "domain_name": "Media player", "description": "",
         "target": {"entity": [{"domain": ["media_player"]}]}, "fields": []},
        {"id": "notify.mobile_app_pixel", "name": "Send a notification via mobile_app_pixel", "domain_name": "Notifications",
         "description": "Sends a notification message using the mobile_app_pixel integration.", "target": None,
         "fields": [{"key": "message", "name": "Message", "description": "", "required": True, "advanced": False, "example": None,
                     "default": None, "selector": {"text": None}},
                    {"key": "data", "name": "Data", "description": "", "required": False, "advanced": False, "example": None,
                     "default": None, "selector": {"object": None}}]}],
    "entities": [{"id": "light.floor_lamp", "name": "Floor lamp", "area_id": "living_room", "device_id": "dev1", "state": "off",
                  "color_modes": ["brightness"]},
                 {"id": "scene.evening_tv", "name": "Evening TV", "area_id": None, "device_id": None, "state": "2026-01-04T20:00:00+00:00"},
                 {"id": "media_player.tv", "name": "TV", "area_id": "living_room", "device_id": "dev2", "state": "playing", "features": 256},
                 {"id": "sun.sun", "name": "Sun", "area_id": None, "device_id": None, "state": "below_horizon"}],
    "devices": [{"id": "dev1", "name": "Floor lamp", "area_id": "living_room"}, {"id": "dev2", "name": "TV", "area_id": "living_room"}],
    "areas": [{"id": "living_room", "name": "Living room"}],
}


def example_map() -> dict:
    return copy.deepcopy(_MAP)


def example_state() -> dict:
    out = copy.deepcopy(_STATE)
    out["map"] = example_map()
    return out


def example_live() -> dict:
    return copy.deepcopy(_LIVE)


def example_suggest() -> dict:
    return copy.deepcopy(_SUGGEST)


def example_catalog() -> dict:
    return copy.deepcopy(_CATALOG)


class FakeMapApi:
    """Part A's side with the made-up data, for the page (part C) and the router's tests. ``saved`` keeps what was sent."""

    def __init__(self) -> None:
        self.doc = example_map()
        self.png = example_png()
        self.saved = []
        self.suggested, self.refused, self.asked = example_suggest(), [], []
        self.switched = {"live": False, "control": False, "heat": False}

    def state(self) -> dict:
        s = example_state()
        for k in ("token", "version", "now_ms", "actions"):
            del s[k]
        s["map"], s["rev"] = self.doc, (self.doc or {}).get("rev", 0)
        return s

    def live(self) -> dict:
        s = example_live()
        for k in ("now_ms", "paused", "runs"):
            del s[k]
        s["adjusted"], s["switches"] = [], dict(self.switched)
        s["activity"] = [e for e in s["activity"] if e["id"].startswith("a")]
        return s

    def heat(self, source, kind):
        from radar_zone_learner.shell.editor_http import Reply
        return Reply(200, {"source": source, "kind": kind, "cell_cm": 20, "cells": [[10, 110, 40.0], [30, 150, 900.0], [-50, 210, 12.5]]})

    def heatmap(self, layer, days, part):
        from radar_zone_learner.shell.editor_http import Reply
        self.asked_heat = (layer, days, part)
        return Reply(200, {"layer": layer, "part": part, "cell_cm": 10, "days": ["2027-01-02"], "cells": [[305, 205, 900], [315, 205, 40], [305, 215, 3]]})

    def heatmap_file(self):
        from radar_zone_learner.shell.editor_http import Reply
        return Reply(200, {"schema": 1, "zones": [], "days": []}, headers={"Content-Disposition": 'attachment; filename="presence-map-heat.json"'})

    def heatmap_delete(self):
        from radar_zone_learner.shell.editor_http import Reply
        self.heat_gone = True
        return Reply(200, {"ok": True})

    def picture(self, sha):
        from radar_zone_learner.shell.editor_http import Reply
        return Reply(200, self.png, "image/png")

    def put_picture(self, data):
        from radar_zone_learner.shell.editor_http import Reply
        self.png = data
        return Reply(200, {"ok": True, "sha": "ba9876543210", "w": 640, "h": 440})

    def save(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        self.saved.append(body)
        rev = (self.doc or {}).get("rev", 0)
        if body.get("rev") != rev and not body.get("force"):
            return Reply(409, {"ok": False, "error": "conflict", "text": "Somebody else changed the zones a moment ago.", "rev": rev,
                               "map": self.doc})
        self.doc = dict(body["map"], rev=rev + 1)
        return Reply(200, {"ok": True, "rev": rev + 1, "map": self.doc, "issues": []})

    def delete(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        self.doc = None
        return Reply(200, {"ok": True})

    def remote_zone(self, payload):
        """Not a page's call: it comes over MQTT."""

    def switches(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        self.switched.update(body)
        return Reply(200, {"ok": True, **self.switched})

    def scan(self):
        from radar_zone_learner.shell.editor_http import Reply
        return Reply(202, {"ok": True, "until_ms": T0 + 10_000})

    def suggest(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        self.asked.append(copy.deepcopy(body))
        no = [r["at"] for r in self.refused]
        out = copy.deepcopy(self.suggested)
        out["poses"] = (out["poses"] + [{k: s["pose"][k] for k in ("x_cm", "y_cm", "heading_deg", "mirror")} for s in body["map"]["sources"]][2:])[
            :len(body["map"]["sources"])]
        return Reply(200, {**out, "places": [p for p in out["places"] if p["at"] not in no],
                           "refused": [{"id": r["id"], "ms": T0, "at_cm": [590, 690]} for r in self.refused]})

    def not_a_place(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        self.refused.append({"id": "n%d" % (len(self.refused) + 1), "at": body["at"]})
        return Reply(200, {"ok": True, "id": self.refused[-1]["id"]})

    def offer_again(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        self.refused = [r for r in self.refused if r["id"] != body["id"]]
        return Reply(200, {"ok": True})

    def undo_pose(self, adjustment_id):
        from radar_zone_learner.shell.editor_http import Reply
        return Reply(200, {"ok": True})


class FakeActionsApi:
    """Part B's side with the made-up data."""

    def __init__(self) -> None:
        self.paused = False
        self.tests = []

    def state(self) -> dict:
        return dict(example_state()["actions"], paused=self.paused)

    def live(self) -> dict:
        s = example_live()
        return {"runs": s["runs"], "activity": [e for e in s["activity"] if e["id"].startswith("b")], "adjusted": s["adjusted"],
                "problems": [], "paused": self.paused}

    def catalog(self, fresh):
        from radar_zone_learner.shell.editor_http import Reply
        return Reply(200, example_catalog())

    def check_zones(self, doc, old):
        return doc, []

    def check(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        return Reply(200, {"ok": True, "steps": body.get("steps", []), "conditions": body.get("conditions", []), "issues": [], "texts": []})

    def test(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        self.tests.append(body)
        return Reply(202, {"ok": True, "run": "r13"})

    def pause(self, body):
        from radar_zone_learner.shell.editor_http import Reply
        self.paused = bool(body.get("on"))
        return Reply(200, {"ok": True, "paused": self.paused})

    def undo(self, adjustment_id):
        from radar_zone_learner.shell.editor_http import Reply
        return Reply(200, {"ok": True})


def main() -> None:
    """A page with the made-up data, for work on part C: ``python -m tests.editor_fixtures 8123`` -> http://127.0.0.1:8123/"""
    import sys
    import time
    from radar_zone_learner.shell.editor_http import EditorHttp
    from radar_zone_learner.shell.webpage import PageServer

    class Layer:
        facts, viewed_at, language = None, None, "en"

        def hhmm(self, ms):
            return "00:00"

        day = hhmm

    srv = PageServer(Layer(), int(sys.argv[1]) if len(sys.argv) > 1 else 0, "127.0.0.1")
    srv.editor = EditorHttp(FakeMapApi(), FakeActionsApi(), "0.0.0")
    if srv.start():
        print("http://127.0.0.1:%d/" % srv.port, flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            srv.stop()


if __name__ == "__main__":
    main()

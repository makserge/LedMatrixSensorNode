"""A made-up Home Assistant with one device of every kind the simple view of a zone knows. No real home."""
from __future__ import annotations

from tests import editor_fixtures as F

AREAS = {"living_room": "Living room", "bedroom": "Bedroom", "hall": "Hall"}
# id, name, area, state, supported_features, colour modes
ENTITIES = (
    ("light.floor_lamp", "Floor lamp", "living_room", "off", 32, ["brightness"]), ("light.hall", "Hall light", "hall", "on", 0, ["onoff"]),
    ("switch.coffee", "Coffee corner", "living_room", "off", None, None), ("switch.garage_door", "Garage door", "hall", "off", None, None),
    ("switch.gate_ru", "\u0412\u043e\u0440\u043e\u0442\u0430", "hall", "off", None, None), ("switch.outdoor", "Outdoor block", "hall", "off", None, None),
    ("fan.bedroom", "Bedroom fan", "bedroom", "off", 57, None), ("media_player.tv", "TV", "living_room", "playing", 1 | 16384 | 256, None),
    ("media_player.radio", "Radio", "bedroom", "idle", 1 | 4096 | 16384, None), ("cover.blind", "Blind", "bedroom", "open", 15, None),
    ("climate.heating", "Heating", "living_room", "heat", 385, None), ("climate.old", "Old thermostat", "hall", "heat", 1, None),
    ("vacuum.robot", "Robot", None, "docked", 8192 | 16 | 4, None), ("lock.front", "Front door", "hall", "locked", 0, None),
    ("valve.water", "Water valve", None, "closed", 3, None), ("alarm_control_panel.home", "Alarm", None, "disarmed", 3, None),
    ("scene.evening_tv", "Evening TV", None, "2026-01-04T20:00:00+00:00", 0, None), ("script.goodnight", "Good night", None, "off", None, None),
    ("button.restart", "Restart the router", None, "unknown", None, None), ("switch.radar_zones_map_actions", "Zone actions", None, "on", None, None),
    ("sun.sun", "Sun", None, "below_horizon", None, None), ("sensor.power", "Power", "hall", "12", None, None))
SERVICES = {"light": "turn_on turn_off toggle", "switch": "turn_on turn_off toggle", "fan": "turn_on turn_off toggle", "scene": "turn_on", "script": "turn_on turn_off",
            "media_player": "media_play media_pause media_stop turn_on turn_off", "cover": "open_cover close_cover stop_cover", "climate": "turn_on turn_off",
            "vacuum": "start pause return_to_base", "lock": "lock unlock", "valve": "open_valve close_valve", "alarm_control_panel": "alarm_arm_home alarm_arm_away alarm_disarm",
            "button": "press"}


def catalog() -> dict:
    out = F.example_catalog()
    have = {s["id"] for s in out["services"]}
    for domain, names in SERVICES.items():
        for name in names.split():
            sid = domain + "." + name
            if sid not in have:
                out["services"].append({"id": sid, "name": name.replace("_", " ").capitalize(), "domain_name": domain.replace("_", " ").capitalize(), "description": "",
                                        "target": {"entity": [{"domain": [domain]}]}, "fields": []})
    out["areas"] = [{"id": i, "name": n} for i, n in AREAS.items()]
    out["entities"] = [{"id": i, "name": n, "area_id": a, "device_id": None, "state": s, **({} if f is None else {"features": f}), **({} if m is None else {"color_modes": m})}
                       for i, n, a, s, f, m in ENTITIES]
    return out

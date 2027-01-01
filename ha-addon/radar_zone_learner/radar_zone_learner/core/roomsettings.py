"""``room.json``: the settings of the room light, strict for the page and tolerant for the file (contract, section 4). Pure."""
from __future__ import annotations

import re
from typing import Collection, Optional

from . import maptypes as T
from .actionmodel import ENTITY_RE
from .maptypes import Issue
from .roomtypes import (CORNICE, LABEL_KINDS, MAX_LABEL_TEXT, MAX_LABELS, MAX_PLACE_ZONES, MAX_TOPIC, MODES, ROLES, ROOM_SCHEMA, SETTINGS_KEYS, Area,
                        Areas, Label, LampCfg, Levels, RoomSettings)

HHMM_RE = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])\Z")
LEVEL_KEYS = ("desk", "bed", "path", "standby")
OWN_TOPICS = "radar_zones"                       # everything this app publishes and listens to, apart from the topics of the nodes
NODE_TOPICS = ("radar", "sensors")               # below the prefix of a node
STANDBY_FIRST, STANDBY_LAST = 12 * 60 + 30, 23 * 60 + 59
EMPTY_MIN, EMPTY_MAX = 5, 60
LUX_MIN, LUX_MAX = 1, 500
NAMES = {"ceiling": "ceiling light", "sconce": "sconce", "cornice": "cornice"}


# ---------------------------------------------------------------- single values: the clean value, or None
def _int(value: object, lo: int, hi: int) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi or value != int(value):
        return None                                  # the range first: NaN is outside, and so is a number too large for a float
    return int(value)


def _minute(value: object) -> Optional[int]:
    m = HHMM_RE.match(value) if isinstance(value, str) else None
    return int(m[1]) * 60 + int(m[2]) if m else None


def _hhmm(minute: int) -> str:
    return "%02d:%02d" % divmod(minute, 60)


def _entity(value: object, domains: tuple) -> bool:
    return isinstance(value, str) and ENTITY_RE.match(value) is not None and value.partition(".")[0] in domains


def _lamp_domains(role: str) -> tuple:
    return ("light",) if role == CORNICE else ("light", "switch")


def _clean_text(value: str) -> bool:
    return not any(ord(c) < 32 or 127 <= ord(c) < 160 or 0xD800 <= ord(c) < 0xE000 for c in value)


def _topic_error(topic: object, nodes: tuple = ()) -> str:
    """"" for a topic a label may have."""
    if not isinstance(topic, str) or not 1 <= len(topic) <= MAX_TOPIC:
        return f"A topic has 1 to {MAX_TOPIC} characters."
    if not _clean_text(topic) or topic[0] in "+#$" or any(level in ("+", "#") or level[:1] == "$" for level in topic.split("/")):
        return "A topic is a plain path such as panel/light/command, without + # $ and control characters."
    if "+" in topic or "#" in topic:
        return "A topic must not contain + or #."
    if topic.split("/")[0] == OWN_TOPICS or any(topic.startswith(f"{n}/{t}/") for n in nodes for t in NODE_TOPICS):
        return "This is a topic of this app; it says nothing about who switched the lamp."
    return ""


def _nodes(doc: Optional[dict]) -> tuple:
    return tuple(s["node_prefix"] for s in (doc or {}).get("sources", ()) if s.get("node_prefix"))


# ---------------------------------------------------------------- strict: what the page sends
class _Strict:
    def __init__(self, raw: dict, doc: Optional[dict]) -> None:
        self.raw, self.doc = raw, doc or {}
        self.issues: list = []

    def err(self, path: str, code: str, text: str) -> None:
        self.issues.append(Issue(path, code, text))

    def keys(self, obj: dict, known: Collection, path: str = "") -> None:
        for k in obj:
            if k not in known:
                self.err(f"{path}/{str(k)[:40]}" if path else str(k)[:40], "unknown_key", f"'{str(k)[:40]}' is not a setting of the room light.")

    def lamp(self, lamps: dict, role: str, used: dict) -> LampCfg:
        path, raw = f"lamps/{role}", lamps.get(role)
        if not isinstance(raw, dict):
            self.err(path, "missing", f"The settings of the {NAMES[role]} are missing.")
            return LampCfg()
        self.keys(raw, ("entity_id", "labels"), path)
        eid = raw.get("entity_id")
        if eid is not None and not _entity(eid, _lamp_domains(role)):
            what = "a light (light. ...), because it must be dimmable" if role == CORNICE else "a light or a switch"
            self.err(path + "/entity_id", "bad_entity", f"Choose {what} for the {NAMES[role]}, or nothing.")
            eid = None
        elif eid is not None and eid in used:
            self.err(path + "/entity_id", "twice", f"{eid} is already chosen as the {NAMES[used[eid]]}.")
        elif eid is not None:
            used[eid] = role
        labels, rows = [], raw.get("labels", [])
        if not isinstance(rows, list) or len(rows) > MAX_LABELS:
            self.err(path + "/labels", "too_many", f"A lamp can have at most {MAX_LABELS} topics.")
            rows = []
        for i, row in enumerate(rows):
            p = f"{path}/labels/{i}"
            if not isinstance(row, dict):
                self.err(p, "bad_label", "A label needs a topic and what it stands for.")
                continue
            self.keys(row, ("topic", "kind", "text"), p)
            wrong = _topic_error(row.get("topic"), _nodes(self.doc))
            text = row.get("text", "")
            if wrong:
                self.err(p + "/topic", "bad_topic", wrong)
            if row.get("kind") not in LABEL_KINDS:
                self.err(p + "/kind", "bad_kind", "Choose wall switch, wave, voice, alarm or panel.")
            if not isinstance(text, str) or len(text) > MAX_LABEL_TEXT or not _clean_text(text):
                self.err(p + "/text", "bad_text", f"The text has at most {MAX_LABEL_TEXT} characters.")
            elif not wrong and row.get("kind") in LABEL_KINDS:
                labels.append(Label(row["topic"], row["kind"], text))
        return LampCfg(eid, tuple(labels))

    def zones(self, key: str, what: str) -> tuple:
        ids, known = self.raw.get(key), {z["id"] for z in self.doc.get("zones", ())}
        if not isinstance(ids, list) or len(ids) > MAX_PLACE_ZONES or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
            self.err(key, "bad_list", f"Choose at most {MAX_PLACE_ZONES} zones as the {what}.")
            return ()
        for i in ids:
            if i not in known:
                self.err(key, "unknown_zone", f"The zone {i[:16]} is not on the saved map. Save the map first, or choose another zone.")
        return tuple(ids)

    def time(self, key: str, lo: int = 0, hi: int = 1439) -> int:
        m = _minute(self.raw.get(key))
        if m is None or not lo <= m <= hi:
            self.err(key, "bad_time", "A time looks like 23:00." if (lo, hi) == (0, 1439) else
                     f"Give a time from {_hhmm(lo)} to {_hhmm(hi)}, for example 23:00.")
            return lo
        return m

    def run(self) -> RoomSettings:
        raw = self.raw
        self.keys(raw, SETTINGS_KEYS)
        for k in SETTINGS_KEYS:
            if k not in raw and k not in ("schema", "rev"):
                self.err(k, "missing", f"The setting '{k}' is missing.")
        if "schema" in raw and (type(raw["schema"]) is not int or raw["schema"] != ROOM_SCHEMA):
            self.err("schema", "bad_schema", "These settings are of another version of the app. Load the page again.")
        mode = raw.get("mode")
        if mode not in MODES:
            self.err("mode", "bad_mode", "Choose Off, Only show or Control.")
            mode = "off"
        lamps, used = raw.get("lamps"), {}
        if not isinstance(lamps, dict):
            self.err("lamps", "bad_lamps", "The lamps are missing.")
            cfg = {r: LampCfg() for r in ROLES}
        else:
            self.keys(lamps, ROLES, "lamps")
            cfg = {r: self.lamp(lamps, r, used) for r in ROLES}
        desk, bed = self.zones("desk_zones", "desk"), self.zones("bed_zones", "bed")
        if set(desk) & set(bed):
            self.err("bed_zones", "both", "A zone can be the desk or the bed, not both.")
        sources, known = raw.get("sources"), {s["id"] for s in self.doc.get("sources", ())}
        if sources == "auto":
            sources = None
        elif not isinstance(sources, list) or not 1 <= len(sources) <= T.MAX_SOURCES or not all(isinstance(s, str) for s in sources) \
                or len(set(sources)) != len(sources):
            self.err("sources", "bad_list", "Choose the sensors of this room, or all of them.")
            sources = None
        else:
            if not set(sources) <= known:
                self.err("sources", "unknown_source", "One of the sensors is not on the saved map.")
            sources = tuple(sources)
        light = raw.get("light_entity")
        if light is not None and not _entity(light, ("sensor",)):
            self.err("light_entity", "bad_entity", "Choose a light sensor (sensor. ...), or nothing.")
        lux = raw.get("dark_below_lx")
        if isinstance(lux, bool) or not isinstance(lux, (int, float)) or not LUX_MIN <= lux <= LUX_MAX:
            self.err("dark_below_lx", "bad_number", f"Give a number from {LUX_MIN} to {LUX_MAX} lx.")
            lux = 20
        levels = raw.get("levels")
        values = [_int(levels.get(k), 1, 100) for k in LEVEL_KEYS] if isinstance(levels, dict) else [None]
        if isinstance(levels, dict):
            self.keys(levels, LEVEL_KEYS, "levels")
        if None in values:
            self.err("levels", "bad_number", "The brightness values are whole numbers from 1 to 100 %.")
            values = [100, 30, 3, 2]
        elif values != sorted(values, reverse=True):
            self.err("levels", "bad_order", "The brightness must not grow from the desk to the bed, the path light and the standby light.")
        a, b = self.time("night_from"), self.time("night_to")
        if a == b and _minute(raw.get("night_from")) is not None and _minute(raw.get("night_to")) is not None:
            self.err("night_to", "same_time", "The night must not begin and end at the same time.")
        until = self.time("standby_until", STANDBY_FIRST, STANDBY_LAST)
        if not isinstance(raw.get("standby"), bool):
            self.err("standby", "bad_value", "The standby light is on or off.")
        empty = _int(raw.get("empty_min"), EMPTY_MIN, EMPTY_MAX)
        if empty is None:
            self.err("empty_min", "bad_number", f"Give whole minutes from {EMPTY_MIN} to {EMPTY_MAX}.")
        if mode == "control" and not any(cfg[r].entity_id for r in ROLES) and not any(i.path.startswith("lamps") for i in self.issues):
            self.err("mode", "no_lamps", "Choose at least one lamp before the app can control the light.")
        if mode == "control" and not bed:
            self.issues.append(Issue("bed_zones", "no_bed", "Without a bed the sconce also comes on when somebody sleeps.", "warning"))
        return RoomSettings(0, mode, cfg["ceiling"], cfg["sconce"], cfg["cornice"], desk, bed, sources, light, lux, Levels(*values), a, b,
                            raw.get("standby") is True, until, empty or 15)


def validate(raw: object, doc: Optional[dict]) -> tuple:
    """(RoomSettings, or None with an error among the issues; [Issue]). ``rev`` is the server's: always 0 here. Never raises for a JSON value."""
    if not isinstance(raw, dict):
        return None, [Issue("", "bad_settings", "The settings cannot be read.")]
    check = _Strict(raw, doc)
    out = check.run()
    return (None if any(i.level == "error" for i in check.issues) else out), check.issues


# ---------------------------------------------------------------- tolerant: what the file says
def load(raw: object) -> tuple:
    """(RoomSettings, [what was not taken]). A file of a newer version (``schema`` above 1): defaults, mode "off"."""
    base = RoomSettings()
    if not isinstance(raw, dict):
        return base, ["The settings of the room light cannot be read; the defaults are used."]
    schema = raw.get("schema", ROOM_SCHEMA)
    if type(schema) is int and schema > ROOM_SCHEMA:
        return base, ["The settings of the room light were written by a newer version of the app; the defaults are used and the mode is Off."]
    notes: list = []

    def bad(what: str) -> None:
        notes.append(f"Room light: {what} in the settings could not be used.")

    def pick(key: str, value, default):
        if value is None:
            if key in raw:
                bad(f"'{key}'")
            return default
        return value

    rev = raw.get("rev")
    rev = rev if type(rev) is int and rev >= 0 else 0
    mode = pick("mode", raw.get("mode") if raw.get("mode") in MODES else None, "off")
    lamps = raw.get("lamps")
    if not isinstance(lamps, dict):
        lamps = pick("lamps", None, {})
    cfg, used = {}, set()
    for role in ROLES:
        lamp = lamps.get(role)
        if lamp is not None and not isinstance(lamp, dict):
            bad(f"the {NAMES[role]}")
        lamp = lamp if isinstance(lamp, dict) else {}
        eid = lamp.get("entity_id")
        if eid is not None and (not _entity(eid, _lamp_domains(role)) or eid in used):
            bad(f"the {NAMES[role]}")
            eid = None
        used.add(eid)
        labels, rows = [], lamp.get("labels", [])
        for row in rows if isinstance(rows, list) else ():
            text = row.get("text", "") if isinstance(row, dict) else None
            if len(labels) < MAX_LABELS and isinstance(text, str) and len(text) <= MAX_LABEL_TEXT and _clean_text(text) \
                    and not _topic_error(row.get("topic")) and row.get("kind") in LABEL_KINDS:
                labels.append(Label(row["topic"], row["kind"], text))
            else:
                bad(f"a topic of the {NAMES[role]}")
        cfg[role] = LampCfg(eid, tuple(labels))

    def zones(key: str) -> tuple:
        ids = raw.get(key, [])
        good = [i for i in ids if isinstance(i, str) and T.ZONE_ID_RE.match(i)] if isinstance(ids, list) else []
        good = tuple(dict.fromkeys(good))[:MAX_PLACE_ZONES]
        if not isinstance(ids, list) or len(good) != len(ids):
            bad(f"'{key}'")
        return good
    bed = zones("bed_zones")
    desk = tuple(i for i in zones("desk_zones") if i not in bed)
    sources = raw.get("sources", "auto")
    if isinstance(sources, list) and 1 <= len(sources) <= T.MAX_SOURCES and all(isinstance(s, str) and T.SOURCE_ID_RE.match(s) for s in sources):
        sources = tuple(dict.fromkeys(sources))
    else:
        if sources != "auto":
            bad("'sources'")
        sources = None
    light = raw.get("light_entity")
    if light is not None and not _entity(light, ("sensor",)):
        bad("'light_entity'")
        light = None
    lux = raw.get("dark_below_lx")
    lux = pick("dark_below_lx", lux if isinstance(lux, (int, float)) and not isinstance(lux, bool) and LUX_MIN <= lux <= LUX_MAX else None,
               base.dark_below_lx)
    levels = raw.get("levels")
    values = [_int(levels.get(k), 1, 100) for k in LEVEL_KEYS] if isinstance(levels, dict) else [None]
    levels = pick("levels", Levels(*values) if None not in values and values == sorted(values, reverse=True) else None, base.levels)
    a, b = _minute(raw.get("night_from")), _minute(raw.get("night_to"))
    if a is None or b is None or a == b:
        if "night_from" in raw or "night_to" in raw:
            bad("the night")
        a, b = base.night_from, base.night_to
    until = _minute(raw.get("standby_until"))
    until = pick("standby_until", until if until is not None and STANDBY_FIRST <= until <= STANDBY_LAST else None, base.standby_until)
    standby = pick("standby", raw.get("standby") if isinstance(raw.get("standby"), bool) else None, True)
    empty = pick("empty_min", _int(raw.get("empty_min"), EMPTY_MIN, EMPTY_MAX), base.empty_min)
    return RoomSettings(rev, mode, cfg["ceiling"], cfg["sconce"], cfg["cornice"], desk, bed, sources, light, lux, levels, a, b, standby, until,
                        empty), notes


def to_json(s: RoomSettings) -> dict:
    lamps = {r: {"entity_id": s.lamp(r).entity_id, "labels": [{"topic": x.topic, "kind": x.kind, "text": x.text} for x in s.lamp(r).labels]}
             for r in ROLES}
    return {"schema": ROOM_SCHEMA, "rev": s.rev, "mode": s.mode, "lamps": lamps, "desk_zones": list(s.desk_zones), "bed_zones": list(s.bed_zones),
            "sources": "auto" if s.sources is None else list(s.sources), "light_entity": s.light_entity, "dark_below_lx": s.dark_below_lx,
            "levels": {k: getattr(s.levels, k) for k in LEVEL_KEYS}, "night_from": _hhmm(s.night_from), "night_to": _hhmm(s.night_to),
            "standby": s.standby, "standby_until": _hhmm(s.standby_until), "empty_min": s.empty_min}


def defaults() -> dict:
    return to_json(RoomSettings())


def areas(s: RoomSettings, doc: Optional[dict]) -> Areas:
    """The desk and the bed as they are on the map in force; a zone that no longer exists is left out."""
    zones = {z["id"]: z for z in (doc or {}).get("zones", ())}

    def pick(ids: tuple) -> tuple:
        return tuple(Area(i, tuple((x, y) for x, y in zones[i]["poly_cm"]), int(zones[i].get("margin_cm", 0))) for i in ids if i in zones)
    return Areas(pick(s.desk_zones), pick(s.bed_zones))


# ---------------------------------------------------------------- lamps in the lists of actions of the zones
def _named_in(value: object, eid: str) -> bool:
    """Does this value of an action's data name the entity? Also inside a template."""
    if isinstance(value, str):
        return re.search(r"(?<![a-z0-9_.])" + re.escape(eid) + r"(?![a-z0-9_])", value.lower()) is not None
    if isinstance(value, dict):
        return any(_named_in(k, eid) or _named_in(v, eid) for k, v in value.items())
    return isinstance(value, list) and any(_named_in(v, eid) for v in value)


class _Catalog:
    def __init__(self, catalog: Optional[dict]) -> None:
        catalog = catalog if isinstance(catalog, dict) else {}
        self.entities = {e["id"]: e for e in catalog.get("entities", ())}
        self.device_area = {d["id"]: d.get("area_id") for d in catalog.get("devices", ())}
        self.domains = {}                        # service -> the kinds of entities it is for; missing = any
        for s in catalog.get("services", ()):
            rows = (s.get("target") or {}).get("entity") or []
            got = [d for e in (rows if isinstance(rows, list) else [rows]) if isinstance(e, dict)
                   for d in ([e["domain"]] if isinstance(e.get("domain"), str) else e.get("domain") or [])]
            if got and all(isinstance(e, dict) and e.get("domain") for e in (rows if isinstance(rows, list) else [rows])):
                self.domains[s["id"]] = set(got)

    def reaches(self, action: str, eid: str) -> bool:
        """Would this action, aimed at a whole device or area, reach this entity?"""
        domain, own = eid.partition(".")[0], action.partition(".")[0]
        if action in self.domains:
            return domain in self.domains[action]
        return own not in ("light", "switch") or own == domain

    def via(self, step: dict, eid: str) -> str:
        target, action = step.get("target") or {}, step["action"]
        ids = target.get("entity_id") or []
        data = step.get("data") or {}
        if eid in ids or ("all" in ids and self.reaches(action, eid)) or any(_named_in(data.get(k), eid) for k in ("entity_id", "entities")):
            return "entity"
        e = self.entities.get(eid)
        if e is None or not self.reaches(action, eid):
            return ""
        device = e.get("device_id")
        if device and device in (target.get("device_id") or []):
            return "device"
        rooms = {a for a in (e.get("area_id"), self.device_area.get(device)) if a}
        return "area" if rooms & set(target.get("area_id") or []) else ""


def find_uses(doc: Optional[dict], entity_ids: Collection[str], catalog: Optional[dict]) -> list:
    """Where the lists of actions of the zones switch one of these lamps. ``path`` is a path in the map document."""
    cat, out = _Catalog(catalog), []
    for i, zone in enumerate((doc or {}).get("zones", ())):
        for event in T.EVENTS:
            for k, step in enumerate((zone.get(event) or {}).get("steps", ())):
                if "action" not in step:
                    continue
                for eid in sorted({e for e in entity_ids if e}):
                    via = cat.via(step, eid)
                    if via:
                        out.append({"entity_id": eid, "zone": zone["id"], "zone_name": zone.get("name", ""), "event": event, "step": k, "via": via,
                                    "path": f"zones/{i}/{event}/steps/{k}"})
        for k, lamp in enumerate((zone.get("night") or {}).get("lamps", ())):
            if lamp["entity_id"] in entity_ids:
                out.append({"entity_id": lamp["entity_id"], "zone": zone["id"], "zone_name": zone.get("name", ""), "event": "enter", "step": k,
                            "via": "entity", "path": f"zones/{i}/night/lamps/{k}"})
    return out

"""Lists of actions: structure, limits, conditions (part B). Pure: the catalogue is handed in.

What comes in is whatever a browser sent; what goes out has only the forms of the contract, section 4. The server knows what a list
does only from here: a step is a call of one service of Home Assistant or a wait, nothing else can be stored.
"""
from __future__ import annotations

import json
import math
import re
from fnmatch import fnmatchcase
from typing import Mapping, Optional

from . import maptypes as T
from .maptypes import Issue

BLOCKED = ("homeassistant.stop", "homeassistant.restart", "hassio.*", "backup.*", "recorder.purge*", "shell_command.*", "python_script.*")

SERVICE_RE = re.compile(r"^[a-z0-9_]{1,64}\.[a-z0-9_]{1,128}\Z")
ENTITY_RE = re.compile(r"^[a-z0-9_]{1,64}\.[a-z0-9_]{1,190}\Z")
REG_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?\Z")
HMS_RE = re.compile(r"^(\d{1,2}):([0-5]\d)(?::([0-5]\d))?\Z")
TARGET_KEYS = ("entity_id", "device_id", "area_id")
MAX_TARGETS = 50
MAX_DEPTH = 10
MAX_STATE = 255
_IGNORED = ("alias", "metadata", "id", "continue_on_error")            # what Home Assistant's editor adds and does not matter here
_SCRIPT_ONLY = ("if", "choose", "repeat", "wait_template", "wait_for_trigger", "parallel", "sequence", "stop", "event",
                "condition", "conditions", "variables", "set_conversation_response", "response_variable")
_UNKNOWN_STATES = ("unknown", "unavailable")
_DOMAIN_NAMES = {"notify": "Notifications", "homeassistant": "Home Assistant", "tts": "Text-to-speech", "mqtt": "MQTT"}
_CATALOG_CODES = ("unknown_service", "missing_field", "missing_target", "not_a_number", "not_an_option", "bad_value")


def is_template(value: object) -> bool:
    return isinstance(value, str) and ("{{" in value or "{%" in value)


def is_blocked(service: str) -> bool:
    return any(fnmatchcase(service, p) for p in BLOCKED)


def domain_name(domain: str) -> str:
    return _DOMAIN_NAMES.get(domain) or domain.replace("_", " ").capitalize()


def service_name(service: str) -> str:
    return service.partition(".")[2].replace("_", " ").capitalize()


class Index:
    """The catalogue by id."""

    def __init__(self, catalog: dict) -> None:
        self.services = {s["id"]: s for s in catalog.get("services", ())}
        self.entities = {e["id"]: e["name"] for e in catalog.get("entities", ())}
        self.devices = {d["id"]: d["name"] for d in catalog.get("devices", ())}
        self.areas = {a["id"]: a["name"] for a in catalog.get("areas", ())}

    def named(self, key: str) -> dict:
        return {"entity_id": self.entities, "device_id": self.devices, "area_id": self.areas}[key]


def index(catalog) -> Optional[Index]:
    """None stays None, an ``Index`` stays what it is."""
    return Index(catalog) if isinstance(catalog, dict) else catalog


# ---------------------------------------------------------------- values
def _join(path: str, *more) -> str:
    return "/".join([p for p in (path,) if p] + [str(m) for m in more])


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and -1e15 < value < 1e15       # never NaN, never infinity


def _plain(value: object, depth: int = 0) -> bool:
    """Can it be stored and sent as JSON? (``json.loads`` makes infinity of 1e999 and lets half a surrogate pair through.)"""
    if depth > MAX_DEPTH:
        return False
    if value is None or isinstance(value, (bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, str):
        return not any(0xD800 <= ord(c) < 0xE000 for c in value)
    if isinstance(value, list):
        return all(_plain(v, depth + 1) for v in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and _plain(k) and _plain(v, depth + 1) for k, v in value.items())
    return False


def _seconds(value: object) -> Optional[float]:
    """Seconds, "HH:MM", "HH:MM:SS" or {hours, minutes, seconds} as Home Assistant writes them."""
    if _number(value):
        return value
    if isinstance(value, str):
        m = HMS_RE.match(value.strip())
        if m:
            return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3] or 0)
        return int(value) if re.match(r"^\d{1,6}\Z", value.strip(), re.A) else None
    if isinstance(value, dict) and value:
        unit = {"days": 86400, "hours": 3600, "minutes": 60, "seconds": 1, "milliseconds": 0.001}
        total = 0.0
        for k, v in value.items():
            if isinstance(v, str) and re.match(r"^\d{1,9}\Z", v, re.A):
                v = int(v)
            if k not in unit or not _number(v) or v < 0:
                return None
            total += unit[k] * v
        return total if math.isfinite(total) else None
    return None


# ---------------------------------------------------------------- one step
def _target(raw: object, path: str, issues: list) -> dict:
    out = {}
    if raw is None:
        return out
    if not isinstance(raw, dict):
        issues.append(Issue(path, "bad_target", "The target must name entities, devices or areas."))
        return out
    for key, value in raw.items():
        if key not in TARGET_KEYS:
            issues.append(Issue(path, "bad_target", "Only entities, devices and areas can be a target here."))
            continue
        if value is None or value == [] or value == "":
            continue
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",")]
        regex = ENTITY_RE if key == "entity_id" else REG_ID_RE
        if isinstance(value, list) and len(value) > MAX_TARGETS:
            issues.append(Issue(_join(path, key), "too_many", f"At most {MAX_TARGETS} targets fit into one step."))
        elif not isinstance(value, list) or not all(isinstance(v, str) and (regex.match(v) or (key == "entity_id" and v == "all"))
                                                    for v in value):
            issues.append(Issue(_join(path, key), "bad_id", "This is not a valid id. Templates are possible in the data, not in the target."))
        else:
            out[key] = list(dict.fromkeys(value))
    return out


def _check_field(field: dict, value: object, path: str) -> tuple:
    """(the value, perhaps as a number instead of a text; Issue or None). Selectors that are not known here are not checked."""
    if is_template(value):
        return value, None
    selector = field.get("selector")
    kind, conf = next(iter(selector.items())) if isinstance(selector, dict) and len(selector) == 1 else ("", None)
    conf = conf if isinstance(conf, dict) else {}
    name = field.get("name") or field.get("key")
    values = value if conf.get("multiple") and isinstance(value, list) else [value]
    if any(is_template(v) for v in values):
        return value, None
    if kind == "number":
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (ValueError, RecursionError):
                pass
        if not _number(value):
            return value, Issue(path, "not_a_number", f"{name} must be a number.")
        lo, hi = conf.get("min"), conf.get("max")
        if (_number(lo) and value < lo) or (_number(hi) and value > hi):
            return value, Issue(path, "out_of_range", f"{name} is usually between {lo} and {hi}.", "warning")
    elif kind == "boolean":
        if isinstance(value, str) and value.lower() in ("true", "on", "yes", "false", "off", "no"):
            value = value.lower() in ("true", "on", "yes")
        if not isinstance(value, bool):
            return value, Issue(path, "bad_value", f"{name} must be on or off.")
    elif kind == "select" and not conf.get("custom_value"):
        options = conf.get("options")
        allowed = [str(o.get("value") if isinstance(o, dict) else o) for o in options] if isinstance(options, list) else []
        if allowed and not all(isinstance(v, (str, int, float)) and str(v) in allowed for v in values):
            return value, Issue(path, "not_an_option", f"{name} must be one of: {', '.join(allowed[:12])}{', ...' if len(allowed) > 12 else ''}.")
    elif kind == "text":
        if not all(isinstance(v, (str, int, float)) for v in values):
            return value, Issue(path, "bad_value", f"{name} must be a text.")
    elif kind == "entity":
        many = value if isinstance(value, list) else [value]
        if not all(isinstance(v, str) and all(ENTITY_RE.match(p.strip()) or p.strip() in ("all", "none") for p in v.split(",")) for v in many):
            return value, Issue(path, "bad_value", f"{name} must be an entity such as light.floor_lamp.")
    elif kind == "color_rgb":
        if not (isinstance(value, list) and len(value) == 3 and all(_number(v) and 0 <= v <= 255 for v in value)):
            return value, Issue(path, "bad_value", f"{name} must be three numbers from 0 to 255.")
    return value, None


def _with_catalog(step: dict, cat: Index, path: str, issues: list) -> None:
    service = cat.services.get(step["action"])
    if service is None:
        issues.append(Issue(_join(path, "action"), "unknown_service", f"Home Assistant has no action {step['action']}."))
        return
    fields = {f["key"]: f for f in service.get("fields", ())}
    target, data = step["target"], step["data"]
    for key, value in list(data.items()):
        if key in fields:
            data[key], issue = _check_field(fields[key], value, _join(path, "data", key))
            if issue:
                issues.append(issue)
        elif fields and key not in TARGET_KEYS and not step["action"].startswith("script."):
            issues.append(Issue(_join(path, "data", key), "unknown_field",
                                f"{step['action']} does not describe a field {key}; it is sent as it is.", "warning"))
    for key, f in fields.items():
        if f.get("required") and key not in data and key not in target:
            issues.append(Issue(_join(path, "data", key), "missing_field", f"{f.get('name') or key} is required."))
    if service.get("target") is None:
        if target and not any(k in fields for k in target):
            issues.append(Issue(_join(path, "target"), "no_target", f"{step['action']} does not describe a target; it may refuse one.", "warning"))
    elif not target and not any(k.endswith("_id") for k in data):
        issues.append(Issue(_join(path, "target"), "missing_target", "Choose what this action is for: an entity, a device or an area."))
    domains = set()
    entity = (service.get("target") or {}).get("entity") or []
    for e in entity if isinstance(entity, list) else []:
        d = e.get("domain") if isinstance(e, dict) else None
        if not d:
            domains = set()                                   # any entity
            break
        domains.update(d if isinstance(d, list) else [d])
    for key, ids in target.items():
        known = cat.named(key)
        for i in ids:
            if known and i not in known and i != "all":
                issues.append(Issue(_join(path, "target", key), "unknown_" + key[:-3], f"{i} is not in Home Assistant now.", "warning"))
            elif key == "entity_id" and domains and i != "all" and i.partition(".")[0] not in domains | {"group"}:
                issues.append(Issue(_join(path, "target", key), "wrong_kind", f"{step['action']} is not made for {i}.", "warning"))


def _step(raw: object, allow_system: bool, path: str, issues: list) -> Optional[dict]:
    """The clean form without the catalogue, or None after an error."""
    before = len(issues)

    def bad(code: str, text: str, *more) -> None:
        issues.append(Issue(_join(path, *more), code, text))
    if not isinstance(raw, dict):
        bad("bad_step", "A step must be an action or a wait.")
        return None
    if not _plain(raw):
        bad("bad_value", "This step contains something that cannot be stored.")
        return None
    refused = [k for k in raw if k in _SCRIPT_ONLY]
    if refused:
        bad("use_script", f"'{refused[0]}' is not possible here. Put it in a script in Home Assistant and call the script.")
        return None
    if raw.get("enabled", True) is not True:
        bad("disabled_step", "This step is switched off (enabled). Remove it or switch it on.")
        return None
    delay_key = next((k for k in ("delay_s", "delay") if k in raw), None)
    if delay_key:
        if any(k in raw for k in ("action", "service")):
            bad("bad_step", "A step is either an action or a wait, not both.")
            return None
        secs = _seconds(raw[delay_key])
        if secs is None or not T.WAIT_MIN_S <= round(secs) <= T.WAIT_MAX_S:
            bad("bad_wait", "A wait must be between 1 second and 6 hours.", delay_key)
            return None
        return {"delay_s": round(secs)}
    action = raw.get("action", raw.get("service"))
    if not isinstance(action, str) or not SERVICE_RE.match(action.strip().lower()):
        bad("bad_action", "Name an action such as light.turn_on.", "action")
        return None
    action = action.strip().lower()                            # Home Assistant ignores the case too: the list of refused ones must see it
    if is_blocked(action) and not allow_system:
        bad("blocked", f"{action} can stop or change the system itself. It is refused unless 'allow_system_actions' is set in the options.",
            "action")
        return None
    for k in raw:
        if k not in ("action", "service", "target", "data", "data_template", "enabled", "entity_id") + _IGNORED:
            bad("unknown_key", f"'{k}' is not possible here. Put it in a script in Home Assistant and call the script.")
    data = {}
    for k in ("data", "data_template"):
        if raw.get(k) is not None:
            if not isinstance(raw[k], dict) or not all(KEY_RE.match(d) for d in raw[k]):
                bad("bad_data", "The data must be a list of named fields.", k)
            else:
                data.update(raw[k])
    target = _target(raw.get("target"), _join(path, "target"), issues)
    moved = {k: data.pop(k) for k in TARGET_KEYS if k in data and not is_template(data[k])}         # as older YAML has it
    if "entity_id" in raw:
        moved["entity_id"] = raw["entity_id"]
    if moved:
        for k, ids in _target(moved, _join(path, "data"), issues).items():
            target[k] = list(dict.fromkeys(target.get(k, []) + ids))
    out = {"action": action, "target": {k: target[k] for k in TARGET_KEYS if k in target}, "data": data}
    if len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > T.MAX_STEP_BYTES:
        bad("too_big", f"A step can hold at most {T.MAX_STEP_BYTES // 1024} KB.")
    return out if len(issues) == before else None


# ---------------------------------------------------------------- conditions
def _conditions(conditions: list, cat: Optional[Index], path: str, issues: list) -> list:
    """The clean conditions. ``or`` (joined to the one before by "or" instead of "and") is kept only where it says something."""
    out = []
    for i, raw in enumerate(conditions):
        p = _join(path, i)
        c = _condition(raw, cat, p, issues)
        if c is None:
            continue
        joined = raw.get("or", False)
        if not isinstance(joined, bool):
            issues.append(Issue(_join(p, "or"), "bad_condition", "'or' must be true or false."))
        elif joined and i:
            c["or"] = True
        out.append(c)
    return out


def _condition(raw: object, cat: Optional[Index], path: str, issues: list) -> Optional[dict]:
    def bad(code: str, text: str, *more) -> None:
        issues.append(Issue(_join(path, *more), code, text))
    kind = raw.get("type") if isinstance(raw, dict) else None
    if kind == "time":
        out = {"type": "time"}
        for key in ("after", "before"):
            value = raw.get(key)
            m = HHMM_RE.match(value) if isinstance(value, str) and value.isascii() else None
            if value not in (None, "") and not m:
                bad("bad_time", "A time looks like 17:30.", key)
                return None
            out[key] = f"{int(m[1]):02d}:{m[2]}" if m else None
        if out["after"] == out["before"]:
            bad("bad_time", "Give a time from which or until which the list may run; the two must differ.")
            return None
        return out
    if kind == "state":
        entity, op, value = raw.get("entity_id"), raw.get("op", "is"), raw.get("value")
        if not isinstance(entity, str) or not ENTITY_RE.match(entity):
            bad("bad_id", "Choose an entity.", "entity_id")
        elif op not in ("is", "is_not", "above", "below"):
            bad("bad_condition", "The comparison must be 'is', 'is not', 'above' or 'below'.", "op")
        elif op in ("above", "below") and _threshold(value) is None:
            bad("bad_value", "Give the threshold as a number, for example 30.", "value")
        elif not isinstance(value, str) or not 1 <= len(value) <= MAX_STATE or not _plain(value):
            bad("bad_value", "Give the state as a text, for example on.", "value")
        else:
            if cat is not None and cat.entities and entity not in cat.entities:
                issues.append(Issue(_join(path, "entity_id"), "unknown_entity",
                                    f"{entity} is not in Home Assistant now; until it is, this condition is not true.", "warning"))
            if op in ("above", "below"):
                value = value.strip().replace(",", ".")
            return {"type": "state", "entity_id": entity, "op": op, "value": value}
        return None
    bad("bad_condition", "A condition is a time window or the state of an entity.")
    return None


def _threshold(text: object) -> Optional[float]:
    """The finite number a threshold or a state stands for (a decimal comma is allowed), or None."""
    if not isinstance(text, str) or len(text) > MAX_STATE or "_" in text:
        return None
    try:
        out = float(text.strip().replace(",", "."))
    except ValueError:
        return None
    return out if math.isfinite(out) else None


def _minutes(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


def _miss(c: dict, minute_of_day: int, states: Mapping[str, str]) -> Optional[tuple]:
    """None when the condition holds, else (what was found, what was wanted or "" when nothing could be compared)."""
    if c["type"] == "time":
        a = _minutes(c["after"]) if c["after"] else 0
        b = _minutes(c["before"]) if c["before"] else 1440
        if a <= minute_of_day < b if a < b else minute_of_day >= a or minute_of_day < b:
            return None
        span = " ".join(w for w in (f"from {c['after']}" if c["after"] else "", f"until {c['before']}" if c["before"] else "") if w)
        return f"It was {minute_of_day // 60:02d}:{minute_of_day % 60:02d}", span
    now = states.get(c["entity_id"])
    if c["op"] in ("above", "below"):
        got, limit = _threshold(now), _threshold(c["value"])
        if got is None or limit is None:
            return f"{c['entity_id']} gave no number{'' if now is None else f' (it was {now})'}", ""
        return None if (got > limit if c["op"] == "above" else got < limit) else (f"{c['entity_id']} was {now}", f"{c['op']} {c['value']}")
    if now is None or (now in _UNKNOWN_STATES and c["value"] not in _UNKNOWN_STATES):
        return f"The state of {c['entity_id']} could not be read", ""
    return None if (now == c["value"]) == (c["op"] == "is") else (f"{c['entity_id']} was {now}", f"{'' if c['op'] == 'is' else 'not '}{c['value']}")


def conditions_hold(conditions: list, minute_of_day: int, states: Mapping[str, str]) -> tuple:
    """(True | False, English reason). A state that is not in ``states`` is False.

    A condition with ``or`` belongs to the one before it: of such a group one is enough. All groups must hold."""
    groups: list = []
    for c in conditions:
        if c.get("or") and groups:
            groups[-1].append(c)
        else:
            groups.append([c])
    for group in groups:
        missed = []
        for c in group:
            miss = _miss(c, minute_of_day, states)
            if miss is None:
                break
            missed.append((c, *miss))
        else:
            if len(missed) > 1:
                return False, "None of these was true: " + "; ".join(found + (f" (wanted: {wanted})" if wanted else "") for _, found, wanted in missed) + "."
            c, found, wanted = missed[0]
            return False, found + (f"; the list runs only {'' if c['type'] == 'time' else 'when it is '}{wanted}." if wanted else ".")
    return True, ""


# ---------------------------------------------------------------- lists and zones
def validate_list(steps: object, conditions: object, catalog, allow_system: bool, path: str) -> tuple:
    """(clean steps, clean conditions, [Issue]). With an error among the issues the clean values are incomplete and only for show."""
    cat = index(catalog)
    issues: list = []
    clean, conds = [], []
    if steps is None:
        steps = []
    if conditions is None:
        conditions = []
    if not isinstance(steps, list):
        issues.append(Issue(_join(path, "steps"), "bad_list", "The actions must be a list."))
    elif len(steps) > T.MAX_STEPS:
        issues.append(Issue(_join(path, "steps"), "too_many", f"A list can hold at most {T.MAX_STEPS} steps. Put the rest in a script."))
    else:
        for i, raw in enumerate(steps):
            p = _join(path, "steps", i)
            step = _step(raw, allow_system, p, issues)
            if step is None:
                continue
            if cat is not None and "action" in step:
                _with_catalog(step, cat, p, issues)
            clean.append(step)
        if cat is None and any("action" in s for s in clean):
            issues.append(Issue(_join(path, "steps"), "no_catalog",
                                "Home Assistant cannot be reached, so changed actions cannot be checked and saved now."))
    if not isinstance(conditions, list):
        issues.append(Issue(_join(path, "conditions"), "bad_list", "The conditions must be a list."))
    elif len(conditions) > T.MAX_CONDITIONS:
        issues.append(Issue(_join(path, "conditions"), "too_many", f"A list can have at most {T.MAX_CONDITIONS} conditions."))
    else:
        conds = _conditions(conditions, cat, _join(path, "conditions"), issues)
    return clean, conds, issues


def _int(value: object, lo: int, hi: int) -> Optional[int]:
    return int(value) if _number(value) and value == int(value) and lo <= value <= hi else None


def validate_zone(zone: dict, old: Optional[dict], catalog, allow_system: bool, path: str) -> tuple:
    """(clean values of ``enter``, ``leave`` and ``on_sensor_loss`` as one dict, [Issue]). Never raises for any JSON value.

    ``catalog`` None = Home Assistant could not be asked: a list that is the same as in ``old`` passes, a changed one is an error
    (code "no_catalog"). ``allow_system`` False: a service of ``BLOCKED`` is an error. A list that is the same as in ``old`` is never
    refused because of the catalogue: an integration that is away for a moment must not keep the owner from moving a corner."""
    cat = index(catalog)
    zone = zone if isinstance(zone, dict) else {}
    issues: list = []
    out = {}
    for event in T.EVENTS:
        p = _join(path, event)
        raw = zone.get(event)
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            issues.append(Issue(p, "bad_list", "This part of the zone could not be read."))
            raw = {}
        steps, conds, found = validate_list(raw.get("steps"), raw.get("conditions"), cat, allow_system, p)
        was = old.get(event) if isinstance(old, dict) else None
        if isinstance(was, dict) and steps == was.get("steps"):
            found = [Issue(i.path, i.code, i.text, "warning") if i.code in _CATALOG_CODES else i for i in found if i.code != "no_catalog"]
        issues += found
        out[event] = {"conditions": conds, "steps": steps}
        if event == "leave":
            after = _int(raw.get("after_s", 60), T.LEAVE_MIN_S, T.LEAVE_MAX_S)
            if after is None:
                issues.append(Issue(_join(p, "after_s"), "out_of_range",
                                    f"The delay must be between {T.LEAVE_MIN_S} seconds and {T.LEAVE_MAX_S // 60} minutes."))
            mode = raw.get("after_mode", "auto")
            if mode not in ("auto", "fixed"):
                issues.append(Issue(_join(p, "after_mode"), "bad_value", "The delay is adjusted automatically or fixed."))
            out[event] = {"after_s": after, "after_mode": mode, **out[event]}
            if raw.get("stay_min") is not None:                  # left out when the rule is off
                out[event]["stay_min"] = _int(raw["stay_min"], T.STAY_MIN_MIN, T.STAY_MAX_MIN)
                if out[event]["stay_min"] is None:
                    issues.append(Issue(_join(p, "stay_min"), "out_of_range",
                                        f"The longest stay without being seen must be between {T.STAY_MIN_MIN} minutes and "
                                        f"{T.STAY_MAX_MIN // 60} hours."))
            if raw.get("stay_night_min") is not None:
                night = _int(raw["stay_night_min"], T.STAY_MIN_MIN, T.STAY_MAX_MIN)
                if night is None:
                    issues.append(Issue(_join(p, "stay_night_min"), "out_of_range",
                                        f"The longest stay at night must be between {T.STAY_MIN_MIN} minutes and {T.STAY_MAX_MIN // 60} hours."))
                elif raw.get("stay_min") is None or not isinstance(zone.get("night"), dict):
                    issues.append(Issue(_join(p, "stay_night_min"), "no_night",
                                        "A longest stay at night needs one for the day, and a night light: its hours are the night."))
                out[event]["stay_night_min"] = night
    loss = zone.get("on_sensor_loss")
    p = _join(path, "on_sensor_loss")
    mode = loss.get("mode") if isinstance(loss, dict) else ("nothing" if loss is None else None)
    out["on_sensor_loss"] = {"mode": "nothing"}
    if mode == "run_leave":
        minutes = _int(loss.get("after_min"), T.SENSOR_LOSS_MIN, T.SENSOR_LOSS_MAX)
        if minutes is None:
            issues.append(Issue(_join(p, "after_min"), "out_of_range", "Give the time between 1 minute and 24 hours."))
        out["on_sensor_loss"] = {"mode": "run_leave", "after_min": minutes}
    elif mode != "nothing":
        issues.append(Issue(p, "bad_value", "Without a sensor a zone does nothing or runs its 'left' list after a time."))
    if isinstance(zone.get("night"), dict):
        out["night"] = _night(zone["night"], old.get("night") if isinstance(old, dict) else None, cat, _join(path, "night"), issues)
    return out, issues


# ---------------------------------------------------------------- night light
NIGHT_DOMAINS = ("light", "switch", "fan")
NOON, NO_SUN = 720, 420              # minutes of the day; without ``sun.sun`` the sun rises at 7:00


def night_step(lamp: dict, on: bool = True, pct: Optional[int] = None) -> dict:
    """The step that switches one lamp of ``night.lamps``; ``pct``: another brightness than its own."""
    eid, pct = lamp["entity_id"], pct or lamp.get("brightness_pct")
    return {"action": "%s.turn_%s" % (eid.partition(".")[0], "on" if on else "off"), "target": {"entity_id": [eid]},
            "data": {"brightness_pct": pct} if on and pct else {}}


def asks_sun(night: dict, minute: int) -> bool:
    return night["until"] == "sunrise" and minute < NOON


def is_night(night: dict, minute: int, sun: Optional[str]) -> bool:
    """``sun``: the state of ``sun.sun``, only needed when ``asks_sun``."""
    start = _minutes(night["from"])
    if night["until"] == "sunrise":
        if minute >= NOON:
            return NOON <= start <= minute
        return (start >= NOON or minute >= start) and (sun == "below_horizon" if sun in ("below_horizon", "above_horizon") else minute < NO_SUN)
    end = _minutes(night["until"])
    return start <= minute < end if start < end else minute >= start or minute < end


def _night(raw: dict, old: object, cat: Optional[Index], path: str, issues: list) -> dict:
    """{"from": "22:00", "until": "sunrise" | "07:00", "lamps": [{"entity_id", "brightness_pct"?}]}"""
    out = {}
    for key, word in (("from", "begins"), ("until", "ends")):
        v = raw.get(key)
        m = HHMM_RE.match(v) if isinstance(v, str) else None
        if key == "until" and v == "sunrise":
            out[key] = v
        elif m:
            out[key] = "%02d:%s" % (int(m.group(1)), m.group(2))
        else:
            out[key] = None
            issues.append(Issue(_join(path, key), "bad_time", f"Give the time the night light {word}, such as 22:00."))
    if out["from"] is not None and out["from"] == out["until"]:
        issues.append(Issue(_join(path, "until"), "bad_time", "The night light begins and ends at the same time."))
    out["lamps"], seen = [], set()
    lamps = raw.get("lamps")
    if not isinstance(lamps, list) or not lamps:
        issues.append(Issue(_join(path, "lamps"), "empty", "Choose at least one lamp for the night."))
        lamps = []
    elif len(lamps) > T.MAX_NIGHT_LAMPS:
        issues.append(Issue(_join(path, "lamps"), "too_many", f"A night light can have at most {T.MAX_NIGHT_LAMPS} lamps."))
        lamps = []
    was = old.get("lamps") if isinstance(old, dict) else None
    for i, x in enumerate(lamps):
        p = _join(path, "lamps", i)
        eid = x.get("entity_id") if isinstance(x, dict) else None
        if not isinstance(eid, str) or not ENTITY_RE.match(eid) or eid.partition(".")[0] not in NIGHT_DOMAINS:
            issues.append(Issue(p, "bad_entity", "The night light can switch lights, switches and fans."))
            continue
        if eid in seen:
            issues.append(Issue(p, "twice", f"{eid} is in the night light twice."))
            continue
        seen.add(eid)
        lamp = {"entity_id": eid}
        if x.get("brightness_pct") is not None:
            pct = _int(x["brightness_pct"], 1, 100)
            if pct is None or not eid.startswith("light."):
                issues.append(Issue(p, "out_of_range", "The brightness is for lights only, from 1 to 100 %."))
                continue
            lamp["brightness_pct"] = pct
        out["lamps"].append(lamp)
        found: list = []
        if cat is not None:
            _with_catalog(night_step(lamp), cat, p, found)
        elif not (isinstance(was, list) and lamp in was):
            found.append(Issue(p, "no_catalog", "Home Assistant cannot be reached, so changed actions cannot be checked and saved now."))
        known = isinstance(was, list) and lamp in was
        issues += [Issue(p, f.code, f.text, "warning" if known else f.level) for f in found]
    return out


# ---------------------------------------------------------------- texts
def wait_text(secs: float) -> str:
    secs = int(round(secs))
    parts = []
    for n, unit in ((secs // 3600, "hour"), (secs % 3600 // 60, "minute"), (secs % 60, "second")):
        if n:
            parts.append(f"{n} {unit}{'' if n == 1 else 's'}")
    return " ".join(parts) or "0 seconds"


def target_names(step: dict, cat: Optional[Index]) -> str:
    names = []
    for key, ids in step["target"].items():
        known = cat.named(key) if cat is not None else {}
        names += ["everything" if i == "all" else known.get(i) or i for i in ids]
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def describe_step(step: dict, catalog) -> str:
    """'Light: Turn on (Floor lamp)' or 'Wait 10 minutes'."""
    if "delay_s" in step:
        return "Wait " + wait_text(step["delay_s"])
    cat = index(catalog)
    action = step["action"]
    service = cat.services.get(action, {}) if cat is not None else {}
    text = f"{service.get('domain_name') or domain_name(action.partition('.')[0])}: {service.get('name') or service_name(action)}"
    names = target_names(step, cat)
    return f"{text} ({names})" if names else text


def short_step(step: dict, catalog) -> str:
    """'Floor lamp on', 'scene Evening TV': for the sentence 'Ran at 19:42: ...'."""
    if "action" in step:
        names = target_names(step, index(catalog))
        domain, _, name = step["action"].partition(".")
        if names and domain == "scene" and name == "turn_on":
            return "scene " + names
        if names and name in ("turn_on", "turn_off"):
            return f"{names} {name[5:]}"
    return describe_step(step, catalog)

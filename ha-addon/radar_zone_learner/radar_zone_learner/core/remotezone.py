"""One zone changed by 'Map remote control': what a command may say. Pure; the result goes through the same checks as a map saved on the page.

A list may switch lamps, sockets and fans of Home Assistant by their entity ids and wait, nothing else: no locks, covers, scenes, scripts,
messages, areas, devices or templates. A list that holds something else was made by the owner on the page and is not replaced from here.
"""
from __future__ import annotations

from typing import Optional

from . import maptypes as T
from . import actionmodel as M
from .mapmodel import NEW_LEAVE

ZONE_KEYS = ("name", "poly_cm", "margin_cm", "count_passers")
LEAVE_KEYS = ("after_s", "after_mode", "stay_min", "stay_night_min")
LIST_KEYS = ("conditions", "steps")
DOMAINS = ("light", "switch", "fan")
ACTIONS = tuple("%s.%s" % (d, a) for d in DOMAINS for a in ("turn_on", "turn_off"))


class Refused(Exception):
    """Its text says why."""


def _template(value: object) -> bool:
    if isinstance(value, dict):
        return any(_template(v) for v in value.values())
    return any(_template(v) for v in value) if isinstance(value, list) else M.is_template(value)


def simple(step: object) -> bool:
    """A wait, or lamps, sockets and fans named one by one that are switched."""
    if not isinstance(step, dict):
        return False
    if set(step) == {"delay_s"}:
        return True
    target, data = step.get("target"), step.get("data", {})
    if not set(step) <= {"action", "target", "data"} or step.get("action") not in ACTIONS or not isinstance(target, dict) or not isinstance(data, dict):
        return False
    ids, domain = target.get("entity_id"), step["action"].partition(".")[0]
    return (set(target) == {"entity_id"} and isinstance(ids, list) and bool(ids)
            and all(isinstance(i, str) and M.ENTITY_RE.match(i) and i.partition(".")[0] == domain for i in ids)
            and not set(data) & set(M.TARGET_KEYS) and not _template(data))


def lists_of(zone: dict) -> dict:
    """What the lists of a zone do, for the live data; None for a list with something else in it."""
    return {e: {k: zone[e][k] for k in LIST_KEYS} if all(simple(s) for s in zone[e]["steps"]) else None for e in T.EVENTS}


def _whole(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def change(doc: Optional[dict], got: object) -> dict:
    """The map with that change, not yet checked any further. Raises ``Refused``."""
    if doc is None:
        raise Refused("There is no map yet.")
    if not isinstance(got, dict):
        raise Refused("The command could not be read.")
    if type(got.get("rev")) is not int or got["rev"] != doc["rev"]:
        raise Refused("The command was made for another version of the map.")
    unknown = sorted(set(got) - {"rev", "zone", *T.EVENTS, *ZONE_KEYS, *LEAVE_KEYS, "night"})
    if unknown:
        raise Refused("'%s' cannot be set from here." % unknown[0][:40])
    want, leave = ({k: got[k] for k in keys if k in got} for keys in (ZONE_KEYS, LEAVE_KEYS))
    events = {e: got[e] for e in T.EVENTS if e in got}
    if not (want or leave or events or "night" in got):
        raise Refused("The command changes nothing.")
    if not _whole(leave.get("after_s", T.LEAVE_MIN_S), T.LEAVE_MIN_S, T.LEAVE_MAX_S) or leave.get("after_mode", "auto") not in ("auto", "fixed"):
        raise Refused("The time after leaving is not valid.")
    if any(leave.get(k) is not None and not _whole(leave[k], T.STAY_MIN_MIN, T.STAY_MAX_MIN) for k in ("stay_min", "stay_night_min")):
        raise Refused("The longest stay without being seen is not valid.")
    zones = list(doc["zones"])
    if got.get("zone") == "new":
        if "name" not in want or "poly_cm" not in want:
            raise Refused("A new zone needs a name and an outline.")
        zones.append({"id": "new1", "enter": {"conditions": [], "steps": []}, "leave": NEW_LEAVE})
        at = len(zones) - 1
    else:
        at = next((i for i, z in enumerate(zones) if z["id"] == got.get("zone")), None)
        if at is None:
            raise Refused("There is no such zone.")
    zone = {**zones[at], **want}
    for e, new in events.items():
        if not isinstance(new, dict) or not new or not set(new) <= set(LIST_KEYS) or not all(isinstance(v, list) for v in new.values()):
            raise Refused("The list '%s' could not be read." % e)
        if not all(simple(s) for s in zone[e]["steps"]):
            raise Refused("The list '%s' does something that can only be changed on the page." % e)
        if not all(simple(s) for s in new.get("steps", ())):
            raise Refused("Only lamps, sockets and fans named by their entities can be switched from here.")
        zone[e] = {**zone[e], **new}
    zone["leave"] = {**zone["leave"], **leave}
    if zone["leave"].get("stay_min", 0) is None:                 # null switches the rule off
        zone["leave"] = {k: v for k, v in zone["leave"].items() if k not in ("stay_min", "stay_night_min")}
    if zone["leave"].get("stay_night_min", 0) is None:           # null: the same as by day
        del zone["leave"]["stay_night_min"]
    if "night" in got:                                           # null: no night light
        if got["night"] is not None and not isinstance(got["night"], dict):
            raise Refused("The night light could not be read.")
        zone.pop("night", None)
        if got["night"] is not None:
            zone["night"] = got["night"]
        elif "stay_night_min" not in got:                        # without a night light there is no night
            zone["leave"].pop("stay_night_min", None)
    zones[at] = zone
    return {**doc, "zones": zones}

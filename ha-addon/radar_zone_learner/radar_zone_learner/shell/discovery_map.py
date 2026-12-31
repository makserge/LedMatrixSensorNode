"""MQTT discovery of the map zones (part A): per zone a ``binary_sensor`` (occupancy) and a ``sensor`` (people); one ``switch``.

Every zone is a device of its own with the zone's name, so that it can be put into an area. Not retained, like every config of the app;
an empty config removes an entity."""
from __future__ import annotations

import re
import unicodedata

from ..core.types import APP_VERSION
from . import topics_map as M
from .discovery import _device_learner, _dumps, _origin

SWITCH_UID = "radar_zones_map_actions"
LIVE_UID = "radar_zones_map_live"
CONTROL_UID = "radar_zones_map_control"


def zone_uid(zid: str) -> str:
    return "radar_zones_map_" + zid               # the unique id; the name may change, this never does


def _slug(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text if re.search(r"[a-z]", text) else ""


def entity_ids(doc: dict, given=None) -> dict:
    """zone id -> the id Home Assistant is asked for at the first announcement: ``binary_sensor.radar_zone_<name as a slug>`` (or the
    zone id when the name has no latin letter or an older zone has the slug). ``given``: the ids of earlier announcements; Home Assistant keeps the id of an entity when its zone is renamed. The owner may have renamed it since: the page says
    'created as'."""
    given = given or {}
    out = {z["id"]: given[z["id"]] for z in doc["zones"] if z["id"] in given}
    taken = {v.removeprefix("binary_sensor.radar_zone_") for v in out.values()}
    for z in sorted(doc["zones"], key=lambda e: e["id"]):
        if z["id"] in out:
            continue
        slug = _slug(z["name"])
        slug = z["id"] if not slug or slug in taken else slug
        taken.add(slug)
        out[z["id"]] = "binary_sensor.radar_zone_" + slug
    return out


def _availability(topics, zid: str) -> dict:
    return {"availability": [{"topic": t, "payload_available": "online", "payload_not_available": "offline"}
                             for t in (topics.learner_status, M.availability(zid))], "availability_mode": "all"}


def map_messages(topics, doc: dict, ids=None) -> list:
    """(topic, payload bytes) of every config, not retained like the others."""
    out = []
    ids = ids or entity_ids(doc)
    for z in doc["zones"]:
        zid, uid = z["id"], zone_uid(z["id"])
        tail = {**_availability(topics, zid), "device": {"identifiers": [uid], "name": z["name"], "model": "radar_zone_learner map zone",
                                                         "sw_version": APP_VERSION, "via_device": "radar_zones_learner"}, "origin": _origin()}
        out.append((topics.discovery("binary_sensor", uid), _dumps({
            "name": "Occupancy", "unique_id": uid, "default_entity_id": ids[zid], "state_topic": M.occupancy(zid), "payload_on": "ON",
            "payload_off": "OFF", "device_class": "occupancy", "json_attributes_topic": M.attributes(zid), **tail})))
        out.append((topics.discovery("sensor", uid + "_people"), _dumps({
            "name": "People", "unique_id": uid + "_people", "default_entity_id": ids[zid].replace("binary_sensor.", "sensor.", 1) + "_people",
            "state_topic": M.people(zid), "state_class": "measurement", "icon": "mdi:account-multiple", **tail})))
    out.append((topics.discovery("switch", SWITCH_UID), _dumps({
        "name": "Zone actions", "unique_id": SWITCH_UID, "default_entity_id": "switch." + SWITCH_UID, "state_topic": M.ACTIONS_STATE,
        "command_topic": M.ACTIONS_SET, "payload_on": "ON", "payload_off": "OFF", "qos": 1, "retain": False, "icon": "mdi:play-pause",
        "availability_topic": topics.learner_status, "device": _device_learner(), "origin": _origin()})))
    tail = {"entity_category": "diagnostic", "availability_topic": topics.learner_status, "device": _device_learner(), "origin": _origin()}
    out.append((topics.discovery("switch", LIVE_UID), _dumps({
        "name": "Map live data", "unique_id": LIVE_UID, "default_entity_id": "switch." + LIVE_UID, "state_topic": M.LIVE_STATE,
        "command_topic": M.LIVE_SET, "payload_on": "ON", "payload_off": "OFF", "qos": 1, "retain": False, "icon": "mdi:map-marker-path",
        **{**tail, "entity_category": "config"}})))
    out.append((topics.discovery("switch", CONTROL_UID), _dumps({
        "name": "Map remote control", "unique_id": CONTROL_UID, "default_entity_id": "switch." + CONTROL_UID, "state_topic": M.CONTROL_STATE,
        "command_topic": M.CONTROL_SET, "payload_on": "ON", "payload_off": "OFF", "qos": 1, "retain": False, "icon": "mdi:remote",
        **{**tail, "entity_category": "config"}})))
    out.append((topics.discovery("sensor", LIVE_UID + "_data"), _dumps({
        "name": "Map live data", "unique_id": LIVE_UID + "_data", "default_entity_id": "sensor." + LIVE_UID + "_data", "state_topic": M.LIVE_STATE,
        "json_attributes_topic": M.LIVE_DATA, "icon": "mdi:map-marker-path", **tail})))
    return out


def removal_messages(topics, zids) -> list:
    """(topic, b"", retain) that remove the entities of zones and the states kept by the broker."""
    out = []
    for zid in zids:
        uid = zone_uid(zid)
        out += [(topics.discovery("binary_sensor", uid), b"", False), (topics.discovery("sensor", uid + "_people"), b"", False)]
        out += [(t(zid), b"", True) for t in (M.occupancy, M.people, M.attributes, M.availability)]
    return out


def switch_removal(topics) -> list:
    return [(topics.discovery("switch", SWITCH_UID), b"", False), (M.ACTIONS_STATE, b"", True), (topics.discovery("switch", LIVE_UID), b"", False),
            (topics.discovery("sensor", LIVE_UID + "_data"), b"", False), (M.LIVE_STATE, b"", True), (M.LIVE_DATA, b"", True),
            (topics.discovery("switch", CONTROL_UID), b"", False), (M.CONTROL_STATE, b"", True)]

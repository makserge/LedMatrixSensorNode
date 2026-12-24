"""MQTT discovery of the map zones (part A): per zone a ``binary_sensor`` (occupancy) and a ``sensor`` (people); one ``switch``."""
from __future__ import annotations


def zone_uid(zid: str) -> str:
    return "radar_zones_map_" + zid               # the unique id; the name may change, this never does


def entity_id(zone: dict) -> str:
    """The id Home Assistant is asked for at the first announcement: ``binary_sensor.radar_zone_<name as a slug>`` (or the zone id when
    the name has no latin letter or another zone has the slug). The owner may have renamed it since: the page says 'created as'."""
    raise NotImplementedError


def map_messages(topics, doc: dict) -> list:
    """(topic, payload bytes) of every config, not retained like the others."""
    raise NotImplementedError


def removal_messages(topics, zids) -> list:
    raise NotImplementedError

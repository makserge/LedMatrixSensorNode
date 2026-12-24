"""MQTT discovery payloads of the P7 entities (P7 spec 7.1): two configs, both on the learner device.

========================  ===========  ==================================  ============================================
entity                    component    ``unique_id``                       topic
========================  ===========  ==================================  ============================================
Export debug data         button       ``radar_zones_learner_export_debug``   command ``radar_zones/learner/export_debug`` (0.7.2, diagnostic)
Export tuning data        button       ``radar_zones_learner_export_tuning``  command ``radar_zones/learner/export_tuning``
Tuning data               sensor       ``radar_zones_learner_tuning``         state ``radar_zones/learner/tuning``
Daily export              switch       ``radar_zones_learner_daily_export``   command ``.../daily_export/set``, state ``.../daily_export`` (0.7.3, config, ON by default)
========================  ===========  ==================================  ============================================

The button is a configuration entity (``entity_category: config``) and the sensor a diagnostic one. The sensor says ``none`` or
``<n> nights``: how many nightly count lines the add-on keeps locally, never a date, a size or a value. A press makes the learner
publish one pooled counts record on a topic that is not retained (``radar_zones/learner/tuning/export``, spec 4.8); nothing
else of the tuning data leaves the add-on. Both configs use the single learner availability topic, like every other entity of
the learner device. Discovery is published not retained, in the key order below, like every config of the app.

P7 adds no per-zone entity and changes no entity of P3 to P6.
"""
from __future__ import annotations

from .discovery import _device_learner, _dumps, _origin
from .discovery_p5 import _switch

EXPORT_TUNING_ID = "radar_zones_learner_export_tuning"
TUNING_ID = "radar_zones_learner_tuning"
EXPORT_DEBUG_ID = "radar_zones_learner_export_debug"
DAILY_EXPORT_ID = "radar_zones_learner_daily_export"


def _tail(topics) -> dict:
    return {"availability_topic": topics.learner_status, "device": _device_learner(), "origin": _origin()}


def export_tuning_config(topics) -> dict:
    cfg = {"name": "Export tuning data", "unique_id": EXPORT_TUNING_ID,
           "default_entity_id": "button." + EXPORT_TUNING_ID, "command_topic": topics.learner_export_tuning,
           "payload_press": "PRESS", "qos": 1, "retain": False, "entity_category": "config",
           "icon": "mdi:database-export-outline"}
    cfg.update(_tail(topics))
    return cfg


def export_debug_config(topics) -> dict:
    """0.7.2: the diagnostic button 'Export debug data' (copies the capture and the state into the ``share`` folder)."""
    cfg = {"name": "Export debug data", "unique_id": EXPORT_DEBUG_ID,
           "default_entity_id": "button." + EXPORT_DEBUG_ID, "command_topic": topics.learner_export_debug,
           "payload_press": "PRESS", "qos": 1, "retain": False, "entity_category": "diagnostic",
           "icon": "mdi:folder-download-outline"}
    cfg.update(_tail(topics))
    return cfg


def daily_export_config(topics) -> dict:
    """0.7.3: the persistent switch 'Daily export' (config, ON by default): the rolling raw-frame capture and, once a day at 04:00, a
    copy of the day into the ``share`` folder."""
    return _switch(topics, DAILY_EXPORT_ID, "Daily export", topics.learner_daily_export_set, topics.learner_daily_export,
                   "mdi:calendar-export", _device_learner(), True)


def tuning_config(topics) -> dict:
    cfg = {"name": "Tuning data", "unique_id": TUNING_ID, "default_entity_id": "sensor." + TUNING_ID,
           "state_topic": topics.learner_tuning, "entity_category": "diagnostic", "icon": "mdi:chart-histogram"}
    cfg.update(_tail(topics))
    return cfg


def p7_discovery_messages(topics) -> list:
    """(topic, payload bytes) of the P7 configs: the tuning button, the sensor, then (0.7.2) the debug export button and (0.7.3) the
    'Daily export' switch."""
    return [(topics.discovery("button", EXPORT_TUNING_ID), _dumps(export_tuning_config(topics))),
            (topics.discovery("sensor", TUNING_ID), _dumps(tuning_config(topics))),
            (topics.discovery("button", EXPORT_DEBUG_ID), _dumps(export_debug_config(topics))),
            (topics.discovery("switch", DAILY_EXPORT_ID), _dumps(daily_export_config(topics)))]

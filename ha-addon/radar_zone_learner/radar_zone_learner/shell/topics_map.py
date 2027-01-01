"""MQTT topics of the map zones and of further nodes (part A). The learner's own topics are not touched."""
from __future__ import annotations

BASE = "radar_zones/map"
ACTIONS_STATE = f"{BASE}/actions"                 # retained: ON / OFF, the switch 'Zone actions'
ACTIONS_SET = f"{BASE}/actions/set"               # command, never retained

LIVE_STATE = f"{BASE}/live"                       # retained: ON / OFF, the switch 'Map live data'
LIVE_SET = f"{BASE}/live/set"                     # command, never retained
LIVE_DATA = f"{BASE}/live/data"                   # what the map shows, only while the switch is on; retained "{}" when it is off

CONTROL_STATE = f"{BASE}/control"                 # retained: ON / OFF, the switch 'Map remote control'
CONTROL_SET = f"{BASE}/control/set"               # command, never retained
POSE_SET = f"{BASE}/pose/set"                     # command, never retained: {"rev", "node", "heading_deg", ...}, heard only while it is on
ZONE_SET = f"{BASE}/zone/set"                     # the same for one zone: {"rev", "zone", "poly_cm", ...}, see core/remotezone.py


def occupancy(zid: str) -> str:
    return f"{BASE}/{zid}/occupancy"              # retained: ON / OFF


def people(zid: str) -> str:
    return f"{BASE}/{zid}/people"


def attributes(zid: str) -> str:
    return f"{BASE}/{zid}/attributes"


def availability(zid: str) -> str:
    return f"{BASE}/{zid}/availability"           # retained: online / offline


def node_frames(prefix: str) -> str:
    return f"{prefix}/radar/ld2454/frames"


def node_status(prefix: str) -> str:
    return f"{prefix}/sensors/status"


SCAN = "+/radar/ld2454/frames"                    # subscribed for 10 s by 'Search', never permanently

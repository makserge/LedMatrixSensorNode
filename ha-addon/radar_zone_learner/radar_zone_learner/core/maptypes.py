"""Types and limits shared by the three parts of the map editor. FROZEN: see ``docs/EDITOR_CONTRACT.md`` before changing a line.

Coordinates: *map* = centimetres from the picture's top-left corner, x right, y down. *radar* = metres in one radar's own frame
(x sideways, y away from it), as the tracker has them. Times: ``*_ms`` is wall time in epoch milliseconds, unless ``dev`` says device time.

The map document (``map.json``), the lists of actions in it and everything that goes over HTTP are plain JSON values (dict, list, str,
int, float, bool, None); their shapes are in the contract. A document that passed validation is never changed in place: make a new one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Mapping, Optional

MAP_SCHEMA = 1
MAX_SOURCES = 16
MAX_ZONES = 48
MAX_ROOMS = 48
MIN_CORNERS, MAX_CORNERS = 3, 24
MAX_STEPS = 20                       # per list
MAX_CONDITIONS = 5                   # per list
MAX_STEP_BYTES = 4096
MAX_NAME = 48
WAIT_MIN_S, WAIT_MAX_S = 1, 6 * 3600
LEAVE_MIN_S, LEAVE_MAX_S = 3, 900                    # ``leave.after_s``: the range ``Zone6.tune.cd`` accepts
STAY_MIN_MIN, STAY_MAX_MIN = 5, 720                   # ``leave.stay_min``: on while somebody has a seat there (``seats.py``); unseen at most this long;
                                                      # ``leave.stay_night_min``: the same in the hours of the night light
MAX_NIGHT_LAMPS = 10                                 # ``night.lamps``
SENSOR_LOSS_MIN, SENSOR_LOSS_MAX = 1, 24 * 60        # ``on_sensor_loss.after_min``
MARGIN_MIN_CM, MARGIN_MAX_CM = -50, 100
MAX_DOC_BYTES = 256 * 1024
MAX_PICTURE_BYTES = 3 * 1024 * 1024
MAX_PICTURE_SIDE = 4000
FLOOR_CELL_CM = 10
MAX_FLOOR_SIDE = 500                 # cells

ZONE_ID_RE = re.compile(r"^m[0-9]{4}\Z")             # map zones; the learner's own zones are z0001 / l0001
SOURCE_ID_RE = re.compile(r"^s[0-9]{1,3}\Z")
NEW_ID_RE = re.compile(r"^new[0-9]{1,6}\Z")          # what the page sends for a zone, room or source that has no id yet
NODE_PREFIX_RE = re.compile(r"^[A-Za-z0-9_/-]{1,64}\Z")

EVENTS = ("enter", "leave")
ZONE_STATES = ("occupied", "held", "free", "unavailable", "no_sensor", "starting")
SOURCE_STATES = ("live", "warming_up", "silent", "offline", "off", "disabled", "waiting")
LEVELS = ("error", "warning")


# ---------------------------------------------------------------- messages of the page
@dataclass(frozen=True, slots=True)
class Issue:
    """One finding of a validation. ``path`` is a JSON path with slashes, from the root of what was validated: ``zones/0/enter/steps/1``."""
    path: str
    code: str                            # stable, for the page: "unknown_service", "too_many", "not_a_number", ...
    text: str                            # English, complete sentence, shown as it is
    level: str = "error"                 # LEVELS; an error refuses the save, a warning does not

    def json(self) -> dict:
        return {"path": self.path, "code": self.code, "text": self.text, "level": self.level}


@dataclass(frozen=True, slots=True)
class LogEntry:
    """One line of 'What happened'. ``text`` and ``why`` are English and contain names typed by the owner: never HTML."""
    id: str                              # unique and stable; the part's own prefix: "a..." (part A), "b..." (part B)
    ms: int
    kind: str                            # "entered" | "left" | "held" | "missed" | "source" | "run" | "system"
    text: str
    why: str = ""
    zone: Optional[str] = None
    source: Optional[str] = None
    level: str = "info"                  # "info" | "warning"

    def json(self) -> dict:
        return {"id": self.id, "ms": self.ms, "kind": self.kind, "text": self.text, "why": self.why, "zone": self.zone,
                "source": self.source, "level": self.level}


@dataclass(frozen=True, slots=True)
class Adjustment:
    """One line of 'Adjusted by itself'. ``id``: "pose:..." belongs to part A, every other id to part B's learning."""
    id: str
    ms: int
    text: str
    why: str                             # the numbers behind it
    zone: Optional[str] = None
    source: Optional[str] = None
    undone: bool = False
    can_undo: bool = True

    def json(self) -> dict:
        return {"id": self.id, "ms": self.ms, "text": self.text, "why": self.why, "zone": self.zone, "source": self.source,
                "undone": self.undone, "can_undo": self.can_undo}


# ---------------------------------------------------------------- MQTT of further nodes
@dataclass(frozen=True, slots=True)
class ExtraTopic:
    """A topic outside the learner's own list, handed over with ``MqttIO.set_extra``. ``topic`` may hold ``+`` wildcards."""
    topic: str
    key: str                             # who wants it: a source id, or "scan" / "map"
    channel: str                         # what it is to the receiver: "frames", "status", ...
    qos: int = 1
    max_bytes: int = 256


@dataclass(frozen=True, slots=True)
class SourceMessage:
    """What arrived on an ``ExtraTopic``. ``retain`` True on a command must be ignored by the receiver."""
    key: str
    channel: str
    topic: str
    payload: bytes
    retain: bool
    recv_ms: int


# ---------------------------------------------------------------- sensor source -> fusion (inside part A, and the seam for new sensor types)
@dataclass(frozen=True, slots=True)
class SourceNow:
    id: str
    state: str                           # SOURCE_STATES
    last_ms: Optional[int]               # the last data
    why: str = ""                        # one English sentence, "" when live


@dataclass(frozen=True, slots=True)
class PersonNow:
    source: str
    track: int
    x_cm: float
    y_cm: float
    confirmed: bool = True


@dataclass(frozen=True, slots=True)
class ZoneVote:
    """What one source says about one zone. ``valid`` False = it says nothing (silent, warming up, does not cover it)."""
    valid: bool
    occ: bool = False
    held: bool = False                   # occupied, nobody seen now
    left_s: Optional[int] = None         # of a hold
    last_seen_ms: Optional[int] = None   # the last sighting inside
    people: tuple = ()                   # PersonNow inside; empty for a sensor without positions
    via: str = ""                        # of the last leave: "edge" | "hold_expired" | "door" | "other"


# ---------------------------------------------------------------- part A -> part B
@dataclass(frozen=True, slots=True)
class MapZoneEvent:
    """A real change of the fused state of one map zone; never made from unobserved time."""
    zone: str
    kind: str                            # EVENTS
    at_ms: int
    due_ms: int                          # when its list may start. enter: ``at_ms``. leave: ``at_ms`` when the leave delay was already
                                         # waited inside the hold, else ``at_ms`` plus the delay in force
    people: int = 0
    via: str = ""                        # "edge" | "hold_expired" | "door" | "moved" | "limit" | "other"; the 4th and 5th: ``leave.stay_min``.
                                         # enter: "back" when the zone was still held for somebody who was gone
    sources: tuple = ()                  # source ids that decided it


@dataclass(frozen=True, slots=True)
class ZoneNow:
    zone: str
    state: str                           # ZONE_STATES
    since_ms: Optional[int]
    people: int = 0
    left_s: Optional[int] = None         # of a hold
    sources: tuple = ()                  # source ids that say so now
    delay_s: int = 0                     # the leave delay in force
    why: str = ""                        # one or two English sentences
    stay_ms: Optional[int] = None        # kept by ``leave.stay_min`` although nobody is seen: the last sighting inside

    @property
    def valid(self) -> bool:
        return self.state in ("occupied", "held", "free")

    @property
    def occupied(self) -> bool:
        return self.state in ("occupied", "held")


@dataclass(frozen=True, slots=True)
class HiddenSpell:
    """A person vanished inside a zone and came back inside it after ``secs`` (``ZoneEval``'s ``gap_end`` note)."""
    zone: str
    source: str
    secs: float
    at_ms: int


@dataclass(frozen=True, slots=True)
class TrackSummary:
    """One confirmed track of a radar, for the ignore areas. A track that goes on is told every 10 minutes (``final`` False), each
    time for the span since the last summary only."""
    source: str
    track: int
    start_ms: int
    end_ms: int
    x_m: float                           # mean position, radar frame
    y_m: float
    span_m: float                        # the largest distance from the mean position
    walked_in: bool                      # it was born at the edge of the view, or walked (>= 0.5 m/s over 1 m) at any time so far
    walked_out: bool                     # the last 3 s before its end were walked; False while it goes on
    unseen_by_other_s: int = 0           # seconds in which another live source covered the spot and saw nobody within 0.8 m
    final: bool = True


# ---------------------------------------------------------------- part B -> part A
@dataclass(frozen=True, slots=True)
class IgnoreArea:
    id: str
    x_m: float                           # radar frame: it stays right when the owner corrects the position on the map
    y_m: float
    r_m: float


@dataclass(frozen=True, slots=True)
class Overrides:
    """What learning has changed. ``version`` grows with every change; part A compares it once per tick."""
    version: int = 0
    delays: Mapping[str, int] = field(default_factory=dict)          # zone id -> leave delay in force, only where it differs
    ignore: Mapping[str, tuple] = field(default_factory=dict)        # source id -> tuple of IgnoreArea


@dataclass(frozen=True, slots=True)
class PoseEstimate:
    """Result of ``poseest.estimate`` (part A only, shown by part C)."""
    status: str                          # "found" | "too_little" | "two_fit" | "mirror_unclear" | "no_fit" | "no_floor"
    heading_deg: Optional[int] = None
    mirror: Optional[bool] = None
    share: float = 0.0                   # of the walking that lands on the floor, 0..1
    next_share: float = 0.0              # the best other direction, more than 20 degrees away
    other_deg: Optional[int] = None      # of "two_fit"
    walk_s: int = 0
    need_s: int = 0
    at_ms: int = 0
    text: str = ""                       # English, for the page

    def json(self) -> dict:
        return {"status": self.status, "heading_deg": self.heading_deg, "mirror": self.mirror, "share": round(self.share, 3),
                "next_share": round(self.next_share, 3), "other_deg": self.other_deg, "walk_s": self.walk_s, "need_s": self.need_s,
                "at_ms": self.at_ms, "text": self.text}

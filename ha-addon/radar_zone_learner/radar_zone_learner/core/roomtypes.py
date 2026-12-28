"""Types, constants and ports shared by the three parts of the room light. FROZEN: see ``docs/ROOM_LIGHT_CONTRACT.md`` before changing a line.

Times: ``Now.mono`` is monotonic milliseconds and the only time durations are made from; ``Now.wall`` is epoch milliseconds, for the log, the
page and the state file; the clock of the house is ``Now.sec`` and ``Now.day``. Levels are percent, 1..100. Map positions are centimetres as in
``maptypes``. Pure: no clock, file, socket or thread in here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Optional, Protocol, Sequence, Union

ROOM_SCHEMA = 1                          # room.json
ROOM_STATE_SCHEMA = 1                    # room_state.json

CEILING, SCONCE, CORNICE = "ceiling", "sconce", "cornice"
ROLES = (CEILING, SCONCE, CORNICE)
MODES = ("off", "show", "control")       # what the owner chose
ACTIVE = ("off", "waiting", "paused", "show", "control")     # what is in force (contract 5.3)
LABEL_KINDS = ("wall", "wave", "voice", "alarm", "panel")    # "panel": the panel, not known which of the three
PLACES = ("desk", "bed", "other")
SENSOR_STATES = ("live", "off", "fault")

# ---------------------------------------------------------------- why a lamp is lit by the app: ``LampView.kind``
K_ARRIVAL, K_WORK, K_SOFT, K_PATH, K_STANDBY = "arrival", "work", "soft", "path", "standby"
KINDS = (K_ARRIVAL, K_WORK, K_SOFT, K_PATH, K_STANDBY)
FAINT = (K_PATH, K_STANDBY)              # do not keep an arrival by day from switching the sconce on

# ---------------------------------------------------------------- decision rules (contract 7.5): the ids used in log and tests
RULES = ("C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10", "C11", "S1", "S2", "S3", "S4", "K1")

# ---------------------------------------------------------------- origins of a change
O_APP = "app"                            # a command of the room light
O_ZONE_LIST = "zone_list"                # a list of actions of a zone of this same app
O_AUTOMATION = "automation"              # an automation or a script of Home Assistant; ``name`` when known
O_HA_USER = "ha_user"                    # somebody in Home Assistant
O_WALL, O_WAVE, O_VOICE, O_ALARM, O_PANEL = LABEL_KINDS
O_UNKNOWN = "unknown"
ORIGINS = (O_APP, O_ZONE_LIST, O_AUTOMATION, O_HA_USER, O_WALL, O_WAVE, O_VOICE, O_ALARM, O_PANEL, O_UNKNOWN)
FOREIGN = (O_ZONE_LIST, O_AUTOMATION)    # not "by hand": shown as a conflict

# ---------------------------------------------------------------- constants (ms unless the name says otherwise)
SIGHT_HITS = 3                           # detections of one track within SIGHT_WINDOW_MS before it counts as somebody
SIGHT_WINDOW_MS = 1000
FRESH_MS = 3000                          # "is seen now"
AWAY_MS = 15_000                         # unseen for this long, last sighting outside desk and bed: ``departed``
AWAY_AFTER_OFF_MS = 120_000              # ... after somebody switched the last lamp off, and as long as it is kept dark with nobody asleep
ARRIVAL_OPEN_MS = 30_000                 # an arrival waits this long for a judgement of the light or a place outside the bed
UNCERTAIN_MS = 900_000                   # nobody watched for this long: the next sighting may be somebody who was there all the time

DESK_SETTLE_MS = 20_000
BED_SETTLE_MS = 180_000
PLACE_GAP_MS = 10_000                    # a gap in the sightings of a place that does not start the settling again
PLACE_LEFT_MS = 5_000                    # the person of a settled place is seen elsewhere for this long: not settled any more
PLACE_LOST_MS = 300_000                  # nobody seen at a settled place for this long while somebody is seen elsewhere: the same
BED_EXIT_CM = 30.0                       # a person has left the bed when seen this far from it ...
BED_EXIT_MS = 1_000                      # ... for this long
BED_CLEAR_MS = 60_000                    # ``sleeper`` ends when the bed stays without a sighting this long after such an exit
BED_LIKELY_MS = 20_000                   # last seen in the bed after so long there, and then lost in the dark: he sleeps
SLEPT_MS = 600_000                       # a lamp that woke the ``sleeper`` is off again within this: he still sleeps
SLEEPER_MAX_MS = 4 * 3_600_000           # watched time without any sighting in the bed
QUIET_DESK_MS = 300_000                  # settled at the desk, after 05:00 has passed: ``quiet`` ends
MORNING_SEC = 5 * 3600
NOON_SEC = 12 * 3600                     # standby light: not before
BEDTIME_SEC = 18 * 3600                  # somebody went to bed after this: no standby light any more that evening
WISH_MS = 60_000                         # after the last lamp was switched off by hand: no automatic light, then ``quiet`` or left
WISH_SEEN_MS = 15_000                    # ... seen later than this after the switch: somebody stayed

PATH_OFF_MS = 60_000                     # nobody seen outside the bed
BLIND_OFF_MS = 3_600_000                 # radar switched off for this long: lamps lit by the app go off
HABIT_MS = 5_000                         # switched off by hand so soon after an automatic arrival light: only a habit
ALARM_FADE_MS = 70_000                   # brightness steps this long after a light alarm began are still the alarm
ALARM_KEEP_MS = 3_600_000                # an empty-looking room does not switch the alarm's lamp off for this long
REST_MS = 600_000                        # a lamp switched by an automation is left alone this long
HA_GRACE_MS = 120_000                    # after a start of Home Assistant or of the app: no change counts as by hand

FADE_PLACE_MS = 20_000
FADE_LIGHT_MS = 60_000                   # dusk, brightening, radar off
FADE_NOW_MS = 0

SETTLE_MS = 25_000                       # light is not judged during a fade and this long after a change of a lamp
BASELINE_MS = 30_000                     # the reading this long after the last change of a lamp is the baseline
DUSK_MS = 300_000                        # below the threshold this long
LIGHT_ENOUGH = 1.25                      # x threshold, for LIGHT_ENOUGH_MS with no lamp lit: no light needed
LIGHT_ENOUGH_MS = 60_000
BRIGHT = 2.5                             # x threshold ...
BRIGHT_MS = 900_000                      # ... and above the baseline plus one threshold, for this long
SENSOR_GONE_MS = 600_000                 # no value for this long: the sun is used
SENSOR_STUCK_MS = 24 * 3_600_000         # always 0 for this long, daylight included: the sun is used
SUN_DARK_DEG, SUN_LIGHT_DEG = 3.0, 6.0   # elevation; between the two the last judgement stays

CONFIRM_MS = 10_000                      # a state may follow a command this long after its fade
SUPERSEDED_MS = 3_000                    # ... of a command that a newer one replaced
LABEL_MS = 1_500                         # a label message belongs to a change this much before or after it
LEVEL_TOL = 2.0                          # percent points, around the way of a fade
STEP_BACK = 5.0                          # during a fade: so far against its direction ...
STEP_AHEAD = 20.0                        # ... or so far ahead of its time is no step of the app
LATE_STEP, LATE_STEP_MS = 6.0, 1_000     # after somebody else's change in a fade: one step this near and this soon is still the app's
STEP_LABEL = 8.0                         # ... and with a label message: so far from where the fade should be
ROUND_TOL = 10.0                         # a lamp that rounds its brightness: this near the target is obeyed
LEVEL_NOISE = 1.0                        # a change of brightness not above this is none
RETRY_MS = (60_000, 300_000, 900_000)    # a lamp that did not obey twice is left alone this long (the last value repeats)

LOG_VIEW = 60                            # lines in ``api/room/live``
LOG_ROUTE_MAX = 500
MAX_LABELS = 4                           # per lamp
MAX_TOPIC, MAX_LABEL_TEXT = 128, 64
MAX_PLACE_ZONES = 4
MAX_ROOM_BYTES = 16 * 1024


@dataclass(frozen=True, slots=True)
class Now:
    mono: int
    wall: int
    sec: int                             # second of the local day, 0..86399
    day: int                             # ordinal of the local date


# ---------------------------------------------------------------- settings (room.json)
@dataclass(frozen=True, slots=True)
class Label:
    """An optional MQTT topic that says who switched a lamp. ``text``: "" = any message, else it must occur in the message."""
    topic: str
    kind: str                            # LABEL_KINDS
    text: str = ""


@dataclass(frozen=True, slots=True)
class LampCfg:
    entity_id: Optional[str] = None      # None: this lamp does not exist here
    labels: tuple = ()                   # of Label


@dataclass(frozen=True, slots=True)
class Levels:
    desk: int = 100
    bed: int = 30
    path: int = 3
    standby: int = 2


@dataclass(frozen=True, slots=True)
class RoomSettings:
    rev: int = 0
    mode: str = "off"                    # MODES
    ceiling: LampCfg = LampCfg()
    sconce: LampCfg = LampCfg()
    cornice: LampCfg = LampCfg()
    desk_zones: tuple = ()               # map zone ids
    bed_zones: tuple = ()
    sources: Optional[tuple] = None      # source ids; None = every sensor with positions that is switched on
    light_entity: Optional[str] = None   # illuminance entity; None = by the sun
    dark_below_lx: float = 20.0
    levels: Levels = Levels()
    night_from: int = 23 * 60            # minutes of the day
    night_to: int = 7 * 60
    standby: bool = True
    standby_until: int = 23 * 60
    empty_min: int = 15

    def lamp(self, role: str) -> LampCfg:
        return {CEILING: self.ceiling, SCONCE: self.sconce, CORNICE: self.cornice}[role]


# ---------------------------------------------------------------- shell -> core
@dataclass(frozen=True, slots=True)
class Area:
    """A map zone that is a desk or a bed."""
    zone: str
    poly_cm: tuple                       # ((x, y), ...)
    margin_cm: int = 0


@dataclass(frozen=True, slots=True)
class Areas:
    desk: tuple = ()                     # of Area
    bed: tuple = ()


@dataclass(frozen=True, slots=True)
class Sight:
    """A person one sensor has just seen, after the sensor's filters (floor, ignore areas)."""
    source: str
    track: int                           # -1: the quick message of the node, which belongs to no track
    x_cm: float
    y_cm: float
    hits: int                            # detections within the last SIGHT_WINDOW_MS
    age_ms: int = 0                      # how old it is on arrival


@dataclass(frozen=True, slots=True)
class Ctx:
    """The context of a Home Assistant event."""
    id: str = ""
    parent: str = ""
    user: str = ""


@dataclass(frozen=True, slots=True)
class LampState:
    role: str
    available: bool                      # False: unavailable, unknown, no such entity
    on: bool = False
    level: Optional[float] = None        # percent; None for a lamp without brightness, or off
    ctx: Ctx = Ctx()
    resync: bool = False                 # read after a gap in the event stream, not told by an event


@dataclass(frozen=True, slots=True)
class LightReading:
    lux: Optional[float]                 # None: no number (unavailable, unknown, text, below 0)


@dataclass(frozen=True, slots=True)
class SunReading:
    elevation: Optional[float]


@dataclass(frozen=True, slots=True)
class HaMark:
    kind: str                            # "automation" | "script" | "zone_list" | "restarted" | "lost" | "back"
    name: str = ""
    ctx: Ctx = Ctx()
    roles: tuple = ()                    # "zone_list": the lamps it calls


@dataclass(frozen=True, slots=True)
class LabelSeen:
    role: str
    kind: str                            # LABEL_KINDS


@dataclass(frozen=True, slots=True)
class Result:
    """The end of a command. ``ok`` also when it is not known whether it was done: the state of the lamp decides."""
    command: int
    ok: bool
    text: str = ""                       # English, when not ok


# ---------------------------------------------------------------- core -> shell
@dataclass(frozen=True, slots=True)
class Command:
    """Only in mode "control". A newer command for a lamp replaces the older one, its fade included."""
    id: int
    role: str
    entity_id: str
    on: bool
    level: Optional[int]                 # percent; None: on or off only
    from_level: float                    # where a fade begins, 0 = off
    fade_ms: int
    rule: str                            # RULES


@dataclass(frozen=True, slots=True)
class Halt:
    """Stop the fade and the tries of this lamp where they are: somebody else took it, or the pause."""
    role: str


@dataclass(frozen=True, slots=True)
class LogLine:
    """``text`` and ``why`` are English and may hold names from Home Assistant: never HTML."""
    ms: int                              # wall
    kind: str                            # "switch" | "decision" | "change" | "memory" | "conflict" | "problem"
    text: str
    why: str = ""
    role: Optional[str] = None
    rule: str = ""                       # RULES, for "switch" and "decision"
    origin: str = ""                     # ORIGINS, for "change" and "conflict"
    name: str = ""
    on: Optional[bool] = None
    level: Optional[int] = None
    lux: Optional[float] = None
    fixes: Optional[int] = None          # ``ms`` of an earlier line whose origin this one corrects

    def json(self) -> dict:
        return {"ms": self.ms, "kind": self.kind, "text": self.text, "why": self.why, "role": self.role, "rule": self.rule,
                "origin": self.origin, "name": self.name, "on": self.on, "level": self.level, "lux": self.lux, "fixes": self.fixes}


@dataclass(frozen=True, slots=True)
class SaveState:
    """Something that must survive a restart has changed."""


Out = Union[Command, Halt, LogLine, SaveState]


@dataclass(frozen=True, slots=True)
class LampView:
    role: str
    available: bool = False
    on: bool = False
    level: Optional[int] = None
    kind: Optional[str] = None           # KINDS; None: not lit by the app
    held: bool = False
    held_why: str = ""
    would: bool = False                  # "show": this is what the app would have done, not what the lamp does
    text: str = ""                       # one sentence for the page
    resting: bool = False                # left alone for a while after an automation or a restart, or because it did not obey

    def json(self) -> dict:
        return {"role": self.role, "available": self.available, "on": self.on, "level": self.level, "kind": self.kind, "held": self.held,
                "held_why": self.held_why, "would": self.would, "text": self.text, "resting": self.resting}


@dataclass(frozen=True, slots=True)
class CoreView:
    now: str                             # "Now: ..." one sentence
    because: str                         # one sentence
    place: str                           # "nobody", "desk", "bed", "desk_bed", "room", "unknown"
    sleeper: bool
    quiet: bool
    empty: bool
    dark: Optional[bool]
    light_from: str                      # "sensor" | "sun" | "none"
    light_why: str                       # "" with a good sensor
    lux: Optional[float]
    lamps: tuple = ()                    # of LampView, in the order of ROLES, also for a lamp that is not configured
    problems: tuple = ()                 # of (id, text, why)


# ---------------------------------------------------------------- keys of the HTTP answers: both sides test against them
SETTINGS_KEYS = ("schema", "rev", "mode", "lamps", "desk_zones", "bed_zones", "sources", "light_entity", "dark_below_lx", "levels", "night_from",
                 "night_to", "standby", "standby_until", "empty_min")
ROOM_KEYS = ("ok", "settings", "defaults", "uses", "live")
LIVE_KEYS = ("ok", "now_ms", "rev", "mode", "active", "now", "because", "place", "sleeper", "quiet", "empty", "dark", "light_from", "light_why",
             "lux", "lamps", "problems", "log")


# ---------------------------------------------------------------- ports (checked by tests/test_room_contract.py)
class RoomCore(Protocol):
    """``core.roomlight.RoomLight``. Worker thread only, never waits. Every method that takes ``now`` returns the outputs in order."""

    def configure(self, settings: RoomSettings, areas: Areas, active: str, now: Now) -> Sequence[Out]: ...

    def on_sights(self, sights: Sequence[Sight], now: Now) -> Sequence[Out]: ...

    def on_lamp(self, state: LampState, now: Now) -> Sequence[Out]: ...

    def on_light(self, reading: Union[LightReading, SunReading], now: Now) -> Sequence[Out]: ...

    def on_mark(self, mark: HaMark, now: Now) -> Sequence[Out]: ...

    def on_label(self, label: LabelSeen, now: Now) -> Sequence[Out]: ...

    def on_result(self, result: Result, now: Now) -> Sequence[Out]: ...

    def tick(self, sensors: str, now: Now) -> Sequence[Out]:
        """Once a second. ``sensors``: SENSOR_STATES."""

    def release(self, role: Optional[str], now: Now) -> Sequence[Out]:
        """The button "Auto": of one lamp, or of all."""

    def export(self, now: Now) -> dict: ...

    def view(self, now: Now) -> CoreView: ...


class LampPort(Protocol):
    """``shell.lampdrive.LampDrive``. ``send`` and ``halt`` are called on the worker and return at once."""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def send(self, command: Command) -> None: ...

    def halt(self, role: str) -> None: ...


class RoomPort(Protocol):
    """``shell.roomlayer.RoomLayer`` as ``MapLayer`` sees it. Worker thread, never waits, never raises."""

    def start(self, now_ms: int) -> None: ...

    def stop(self) -> None: ...

    def set_map(self, doc: Optional[dict], now_ms: int) -> None:
        """The document in force: at the start, after every save, None after 'Delete map'. Not called when the app starts without a map."""

    def topics(self) -> tuple:
        """Its ``ExtraTopic``s (key "room"), for ``MapLayer._set_topics``."""

    def on_message(self, msg: object, now_ms: int) -> None:
        """A ``SourceMessage`` with the key "room"."""

    def on_batch(self, sights: Sequence[Sight], now_ms: int) -> None:
        """Right after a batch of frames of one sensor went through its tracker: what it sees, possibly nobody."""

    def tick(self, now_ms: int, states: Mapping[str, object], paused: bool) -> None:
        """Once a second: source id -> ``SourceNow``, and the switch 'Zone actions'."""


class NullRoom:
    def start(self, now_ms) -> None: pass
    def stop(self) -> None: pass
    def set_map(self, doc, now_ms) -> None: pass
    def topics(self) -> tuple: return ()
    def on_message(self, msg, now_ms) -> None: pass
    def on_batch(self, sights, now_ms) -> None: pass
    def tick(self, now_ms, states, paused) -> None: pass

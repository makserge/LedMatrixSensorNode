"""``MapLayer`` (part A): the production layer object, an ``ExplainLayer`` that also runs the map.

Without a saved map it does nothing: every topic, entity and file of 0.8.0 stays as it was. Everything here runs on the worker
thread; the page's threads read ``self.view`` (replaced as a whole) and change things only through ``workercall``.

The calls to part B (``self.actions``, ``self.learning``) and their order are part of the contract; what is between them is part A's. The room
light (``self.room``, ``docs/ROOM_LIGHT_CONTRACT.md``) comes last in every second.
"""
from __future__ import annotations

import hashlib
import json
import threading
import logging
import re
from collections import deque
from dataclasses import replace

from ..core import heatlog, mapgeom, mapmodel, poseest, remotezone
from ..core.fusion import COVER_MIN, MERGE_M, Fusion, clusters
from ..core.mapports import NullActions, NullLearning
from ..core.maptypes import ExtraTopic, LogEntry, SourceMessage, ZoneNow
from ..core.params import DEFAULT_PARAMS
from ..core.roomtypes import NullRoom
from ..core.source_ld2454 import stays_of, walk_heat
from ..core.sources import registry
from ..core.suggest import clean_no
from . import topics_map as M
from .explain_layer import ExplainLayer
from .mappub import MapPublisher
from .mapstore import MapStore

log = logging.getLogger("radar_zone_learner.map")

SCAN_MS = 10_000
NIGHT_S = 3 * 3600 + 40 * 60             # the nightly look at the directions: ten minutes after the learner's own nightly run
CHECK_AGAIN_MS = 3_600_000               # a sensor without enough walking is looked at again this often
PROBLEM_MS = 60_000                      # a sensor must be missing for this long to be called a problem
MISSED_MS = 60_000                       # 'walked through' is told once a minute for a zone
LOG_MAX = 60
HEAT_SAVE_MS = 600_000                   # the heat map of the day is written this often
LIVE_LINES = 15                      # lines of Activity in the live data
NO_MAX = 100                             # remembered places somebody said no to
POSE_KEYS = ("x_cm", "y_cm", "height_cm", "tilt_deg", "heading_deg")       # what 'Map remote control' may set, and ``mirror``
ENTITY_RE = re.compile(r"^binary_sensor\.radar_zone_[a-z0-9_]{1,200}\Z")
BAD = ("silent", "offline", "off")


def span(s: float) -> str:
    s = int(max(0, s))
    if s < 90:
        return "%d s" % s
    m = (s + 30) // 60
    return "%d min" % m if m < 90 else "%d h %d min" % (m // 60, m % 60) if m % 60 else "%d h" % (m // 60)


def names_of(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""


class MapLayer(ExplainLayer):
    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self.actions = NullActions()
        self.learning = NullLearning()
        self.room = NullRoom()                # the room light
        self._room_states: dict = {}          # source id -> SourceNow of this second
        self._left_out: set = set()           # topics of the room light that cannot be had, once in the log
        self.mqtt = None
        self.doc = None                       # the validated document in force, or None
        self.view = None                      # part A's immutable snapshot for ``api_map``
        self.store = MapStore(self.data_dir) if self.data_dir is not None else None
        self.sources: dict = {}               # source id -> ``Source``
        self.fusion = Fusion(self.time_model)
        self.poses = poseest.PoseTracker()
        self.mpub = MapPublisher(self.topics, self._publish)
        self.node_prefix = self.topics.frames.rsplit("/radar/", 1)[0]
        self._map_clear()
        self._found: dict = {}                # topic prefix -> source type, seen by the search
        self._scan_until = None
        self._log: deque = deque(maxlen=LOG_MAX)
        self._log_n = 0
        self._no: tuple = ()                  # [{"id", "ms", "at"}]: 'Not a place'; replaced as a whole
        self._no_n = 0
        self._live_on = False                 # the switch 'Map live data': off again after every start
        self._control_on = False              # the switch 'Map remote control': the same
        self.remote_zone = None               # fn(payload) for a zone, on a thread; set by the wiring
        self._remote_thread: Optional[threading.Thread] = None
        self._remote: Optional[dict] = None   # what became of the last one
        self._heat_on = False                 # the switch 'Collect heat maps': kept over a start
        self._heat: Optional[heatlog.HeatLog] = None
        self._heat_saved = 0

    def _map_clear(self) -> None:
        self._zones: dict = {}                # zone id -> ZoneNow of the last step
        self._floor = None
        self._spot = ""
        self._ov_version = None
        self._covering: dict = {}
        self._delays: dict = {}
        self._src_state: dict = {}            # source id -> (state, since ms)
        self._missed: dict = {}
        self._seen: dict = {}                 # at the start: what sensor has seen somebody in what zone
        self._state_part = None               # the slow half of the view; None = to be made again
        self._places_of = None
        self._night = None                    # the date of the last nightly look at the directions
        self._checked_ms = None
        self._step_ms = None
        self._entered = False                 # a batch has just shown somebody in a zone that was empty

    def attach_map(self, actions, learning, mqtt) -> None:
        """Before ``start``: part B's objects and the ``MqttIO`` (for ``set_extra``)."""
        self.actions = actions
        self.learning = learning
        self.mqtt = mqtt

    def attach_room(self, room) -> None:
        """Before ``start``."""
        self.room = room
        room.topics_changed = self._set_topics
        room.is_paused = lambda: self.actions.paused

    # ------------------------------------------------------------ containment
    def _map_safe(self, fn, *args):
        try:
            return fn(*args)
        except Exception:
            log.exception("error in the map code (%s)", getattr(fn, "__name__", "call"))
            return None

    # ------------------------------------------------------------ lifecycle
    def start(self, now_ms: int) -> None:
        super().start(now_ms)
        self._map_safe(self._load_map, now_ms)
        self._map_safe(self.room.start, now_ms)
        self._map_safe(self.actions.start)

    def bind(self, core_call, learner) -> None:
        super().bind(core_call, learner)
        self._map_safe(self._attach)

    def save(self, now_ms: int) -> None:
        super().save(now_ms)
        self._map_safe(self._save_sources)
        self._map_safe(self._save_heat)

    def shutdown(self, now_ms: int) -> None:
        self._map_safe(self.room.stop)
        self._map_safe(self.actions.stop)
        self._live_on = self._control_on = False
        self._map_safe(self.mpub.live, None)
        self._map_safe(self.mpub.control, False)
        self._map_safe(self._save_heat)
        self._map_safe(self.mpub.update, {}, self.actions.paused)          # nobody watches the zones any more
        super().shutdown(now_ms)

    def reset(self) -> None:
        """'Forget all learned data': the map stays, what was learned about it goes."""
        super().reset()
        self._map_safe(self.learning.reset)
        self._map_safe(self._forget_map)
        self._map_safe(self._keep_no, ())
        self._map_safe(self.heat_delete)

    def _more_facts(self) -> dict:
        """For the learner's page and its text sensors: they must not say 'no zones' when there are some on the map."""
        return {"map_zones": tuple({"name": z["name"], "occupied": self._zones[z["id"]].occupied if z["id"] in self._zones else False}
                                   for z in (self.doc["zones"] if self.doc is not None else ()))}

    # ------------------------------------------------------------ announcements
    def discovery(self) -> list:
        return super().discovery() + (self._map_safe(self.mpub.discovery) or [])

    def republish(self, now_ms: int) -> None:
        super().republish(now_ms)
        self._map_safe(self.mpub.update, self._zones, self.actions.paused, True)
        self._map_safe(self.mpub.live, self._live_data(), True)
        self._map_safe(self.mpub.control, self._control_on, True)

    # ------------------------------------------------------------ time and messages
    def on_event(self, ev, now_ms: int) -> list:
        if isinstance(ev, SourceMessage):
            self._map_safe(self._source_message, ev, now_ms)
            return []                                       # never for the learner
        return super().on_event(ev, now_ms)

    def tick(self, now_ms: int) -> None:
        super().tick(now_ms)
        self._map_safe(self._map_tick, now_ms)

    def take_core_events(self) -> list:
        """The service asks after every event: an enter does not wait for the next tick, a lamp would come on up to a second later."""
        if self._entered:
            self._map_safe(self._zones_tick, self._clock_ms())
            self._entered = False                            # also after an error
        return super().take_core_events()

    def _map_tick(self, now_ms: int) -> None:
        try:
            self._zones_tick(now_ms)
        finally:                                            # an error in the zones must not leave the lamps of the room alone
            self._map_safe(self.room.tick, now_ms, self._room_states, self.actions.paused)

    def _zones_tick(self, now_ms: int) -> None:
        events, zones, spells, tracks = self._map_step(now_ms)
        if spells:
            self._map_safe(self.learning.on_spells, spells)
        if tracks:
            self._map_safe(self.learning.on_tracks, tracks)
        if events:
            self._map_safe(self.actions.on_events, events, now_ms)
            self._map_safe(self.learning.on_events, [e for e in events if e.via != "back"], now_ms)       # no new visit
        self._map_safe(self.actions.tick, now_ms, zones)
        self._map_safe(self.learning.tick, now_ms)

    def _set_doc(self, doc, now_ms: int) -> None:
        """A document comes into force (start, save, delete)."""
        self.doc = doc
        self._map_safe(self.learning.set_map, doc, now_ms)     # first: the sources are configured with its overrides
        self._map_safe(self.actions.set_map, doc, now_ms)
        self._map_safe(self.room.set_map, doc, now_ms)

    # ------------------------------------------------------------ start
    def _load_map(self, now_ms: int) -> None:
        """``MapStore.load`` -> ``_set_doc``, sources, extra topics, entities."""
        doc = self.store.load(self._check_stored) if self.store is not None else None
        if self.store is not None:
            self._no = clean_no(self.store.load_places())
            self._no_n = max([0] + [int(d["id"][1:]) for d in self._no])
            self._heat_on = self.store.heat_on()
        if doc is not None:
            data = self.store.load_sources()
            self.poses = poseest.PoseTracker(data.get("poses"))
            ids = data.get("entities")
            self.mpub.ids = {k: v for k, v in ids.items() if isinstance(v, str) and ENTITY_RE.match(v)} if isinstance(ids, dict) else {}
            self._seen = self._clean_seen(data.get("seen"))
            self._bring(self._with_prefix(doc), now_ms, data.get("units"))
            self._seen = {}
        self._make_view(now_ms)

    @staticmethod
    def _clean_seen(data) -> dict:
        return {k: [s for s in v if isinstance(s, str)] for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}

    @staticmethod
    def _check_stored(doc: dict):
        """The stored map as it is valid today. The prefix of the app's own radar follows the options, so it is no reason to refuse a map."""
        own = next((s.get("node_prefix") for s in doc.get("sources") or () if isinstance(s, dict) and s.get("attached") is True), "")
        clean, issues = mapmodel.validate(doc, doc, own if isinstance(own, str) else "")
        if clean is None:
            log.warning("the stored map is not valid: %s", "; ".join("%s %s" % (i.path, i.code) for i in issues if i.level == "error")[:300])
        return clean

    def _with_prefix(self, doc: dict) -> dict:
        return {**doc, "sources": [{**s, "node_prefix": self.node_prefix} if s["attached"] else s for s in doc["sources"]]}

    # ------------------------------------------------------------ a document comes into force
    def _bring(self, doc, now_ms: int, units=None) -> None:
        self._set_doc(doc, now_ms)
        self._configure(now_ms, units)
        self.mpub.set_doc(doc)
        self._set_topics()

    def _configure(self, now_ms: int, units=None) -> None:
        """Gives the sources and the fusion what is in force: drawn poses with the estimates, learned delays, ignore areas."""
        doc = self.doc
        self._state_part = None
        if doc is None:
            self.sources = {}
            self._attach()
            self._map_clear()
            self.fusion.configure([], {}, {})
            return
        fl = doc["floor"]
        self._floor = mapgeom.Floor(fl) if fl is not None else None
        self._spot = hashlib.sha256(fl["bits_b64"].encode("ascii")).hexdigest()[:12] + "/%d" % fl["w"] if fl is not None else ""
        ov = self.learning.overrides()
        self._ov_version = ov.version
        self._delays = {z["id"]: int(ov.delays.get(z["id"], z["leave"].get("after_s", mapmodel.NEW_LEAVE["after_s"]))) for z in doc["zones"]}
        types, params = registry(), getattr(self.learner, "p", None) or DEFAULT_PARAMS
        old, self.sources, fresh = self.sources, {}, []
        for s in doc["sources"]:
            src = old.get(s["id"])
            if src is None or (src.TYPE, src.attached) != (s["type"], s["attached"]) or src.cfg["node_prefix"] != s["node_prefix"]:
                src = types[s["type"]](s["id"], s["attached"], params, self.p6params, self.time_model)
                src.on_batch = self._batch_done
                fresh.append(src)
            self.sources[s["id"]] = src
        self.poses.keep(self.sources)
        self._attach()
        given: dict = {}
        for s in doc["sources"]:
            cfg = {**s, "pose": self.poses.in_force(s["id"], s["pose"])}
            src = self.sources[s["id"]]
            area = src.coverage(cfg)
            zones = [z for z in doc["zones"] if s["enabled"] and (
                s["id"] in z["sources"] if z["sources"] != "auto" else mapgeom.cover_share(z["poly_cm"], area) >= COVER_MIN)]
            src.configure(cfg, zones, self._floor, self._delays, tuple(ov.ignore.get(s["id"], ())))
            if src in fresh and units:
                src.load(units.get(s["id"]))
            for zid in src.votes():
                given.setdefault(zid, []).append(s["id"])
        self._covering = {z["id"]: tuple(given.get(z["id"], ())) for z in doc["zones"]}
        self.fusion.configure(doc["zones"], self._covering, self._delays, self._seen)
        self._src_state = {k: v for k, v in self._src_state.items() if k in self.sources}
        self._zones = {zid: self._zones.get(zid) or ZoneNow(zid, "starting" if by else "no_sensor", None, delay_s=self._delays[zid],
                                                            why="The zone starts in a few seconds.") for zid, by in self._covering.items()}

    def _attach(self) -> None:
        """The learner's radar is read through a tap; 'Forget all' makes a new learner without taps."""
        if self.learner is None or not hasattr(self.learner, "taps"):
            return
        own = [s for s in self.sources.values() if s.attached]
        for s in own:
            if s.learner is not self.learner:
                s.attach(self.learner, self._own_radar)
        self.learner.taps = own

    def _own_radar(self) -> str:
        """``_source``, except that a node which does not say whether its radar is on is not called switched off because it went silent."""
        src = self._source()
        own = next((s for s in self.sources.values() if s.attached), None)
        return "" if src == "radar_off" and self.radar_state is None and own is not None and own.was_on() else src

    def _set_topics(self) -> None:
        if self.mqtt is None:
            return
        taken = {t for t, _ in self.topics.subscriptions()}
        extra = []
        for s in self.sources.values():
            topics = s.topics()
            if any(t.topic in taken for t in topics):           # the option 'node_prefix' was changed to this node
                log.warning("sensor %s uses the node of the app's own radar and gets no data", s.id)
                continue
            extra += topics
        if self.doc is not None:
            extra.append(ExtraTopic(M.ACTIONS_SET, "map", "actions", 1, 16))
            extra.append(ExtraTopic(M.LIVE_SET, "map", "live", 1, 16))
            extra.append(ExtraTopic(M.CONTROL_SET, "map", "control", 1, 16))
            extra.append(ExtraTopic(M.POSE_SET, "map", "pose", 1, 512))
            extra.append(ExtraTopic(M.ZONE_SET, "map", "zone", 1, 8192))
        for t in self.room.topics():
            if t.topic not in taken:
                extra.append(t)
            elif t.topic not in self._left_out:
                self._left_out.add(t.topic)
                log.warning("the topic %s belongs to the app itself and cannot say who switched a lamp", t.topic)
        if self._scan_until is not None:
            extra.append(ExtraTopic(M.SCAN, "scan", "frames", 0, 4096))
        self.mqtt.set_extra(extra)

    def _save_sources(self) -> None:
        if self.store is None or self.doc is None:
            return
        units = {sid: d for sid, s in self.sources.items() for d in (s.export(),) if d is not None}
        self.store.save_sources({"schema": 1, "poses": self.poses.export(), "units": units, "entities": self.mpub.ids,
                                 "seen": self.fusion.seen()})

    def _forget_map(self) -> None:
        self.poses = poseest.PoseTracker()
        for s in self.sources.values():
            s.forget()
        if self.doc is not None:
            self._configure(self._clock_ms())
            self._save_sources()

    def switches(self) -> dict:
        """Any thread. 'Map live data', 'Map remote control' and 'Collect heat maps'."""
        return {"live": self._live_on, "control": self._control_on, "heat": self._heat_on}

    def set_switches(self, live: Optional[bool] = None, control: Optional[bool] = None, heat: Optional[bool] = None) -> dict:
        if heat is not None and heat != self._heat_on:
            if self.store is None:
                raise OSError("no data folder")
            self.store.set_heat_on(heat)
            self._heat_on = heat
            if not heat:
                self._map_safe(self._save_heat)
                self._heat = None
        if live is not None:
            self._live_on = live
            self.mpub.live(self._live_data())
        if control is not None:
            self._control_on = control
            self.mpub.control(control)
        return self.switches()

    # ------------------------------------------------------------ messages
    def _source_message(self, msg: SourceMessage, now_ms: int) -> None:
        """To the source ``msg.key``; key "scan": a prefix was seen; key "map": the switches, the place of a radar, a zone."""
        if msg.key == "scan":
            prefix = msg.topic.rsplit("/radar/", 1)[0]
            if self._scan_until is not None and prefix not in self._found and len(self._found) < 50:
                self._found[prefix] = "ld2454"
                self._state_part = None
        elif msg.key == "map" and msg.channel in ("pose", "zone"):
            if not msg.retain and self._control_on:
                (self._pose_message if msg.channel == "pose" else self._zone_message)(msg.payload, now_ms)
        elif msg.key == "map":
            text = msg.payload.decode("utf-8", "replace").strip().upper()
            if not msg.retain and text in ("ON", "OFF") and msg.channel == "live":
                self.set_switches(live=text == "ON")
            elif not msg.retain and text in ("ON", "OFF") and msg.channel == "control":
                self.set_switches(control=text == "ON")
            elif not msg.retain and text in ("ON", "OFF"):
                self.actions.set_paused(text == "OFF")
                self.mpub.update(self._zones, self.actions.paused)
        elif msg.key == "room":
            self._room_message(msg, now_ms)
        elif msg.key in self.sources:
            self.sources[msg.key].on_message(msg, now_ms)

    def _room_message(self, msg: SourceMessage, now_ms: int) -> None:
        """The quick first sighting of a node, or somebody who says that they switched a lamp."""
        if not msg.channel.startswith("quick:"):
            self.room.on_message(msg, now_ms)
            return
        src = self.sources.get(msg.channel[6:])
        sight = src.quick(msg.payload, msg.recv_ms) if src is not None and not msg.retain else None
        if sight is not None:
            self.room.on_batch((sight,), now_ms)

    def _batch_done(self, src) -> None:
        """A batch of frames of this sensor went through its tracker."""
        self._entered = self._entered or any(self.fusion.is_free(zid) for zid in src.entered())
        if getattr(self.room, "wants_sights", False):
            now_ms = self._clock_ms()
            self._map_safe(self.room.on_batch, src.sights(now_ms), now_ms)

    # ------------------------------------------------------------ once a second, and when somebody enters a zone
    def _map_step(self, now_ms: int) -> tuple:
        """([MapZoneEvent], {zone id: ZoneNow}, [HiddenSpell], [TrackSummary]) of this second; publishes, makes ``self.view``."""
        self._entered = False
        if self._scan_until is not None and now_ms >= self._scan_until:
            self._scan_until = None
            self._state_part = None
            self._set_topics()
        if self.doc is None:
            self._room_states = {}
            self.mpub.update({}, False)                      # removals that could not be sent yet
            self._make_view(now_ms)
            return [], {}, [], []
        if self.learning.overrides().version != self._ov_version:
            self._configure(now_ms)
        self._look_at_directions(now_ms)
        states = {}
        guests = self.learner is not None and getattr(self.learner, "_paused_on", False)
        for sid, s in self.sources.items():
            s.set_paused(guests)
            s.tick(now_ms)
            states[sid] = s.now(now_ms)
            self._note_source(states[sid], now_ms)
        self._room_states = states
        self._note_unseen(states, now_ms)
        events, zones = self.fusion.step(now_ms, {sid: s.votes() for sid, s in self.sources.items()},
                                         [t for s in self.sources.values() for t in s.trails()], self._at_night())
        spells, tracks = [], []
        for s in self.sources.values():
            a, b = s.drain()
            spells += a
            tracks += b
        self._zones = {zid: replace(z, why=self._why(zid, z, states, now_ms)) for zid, z in zones.items()}
        for ev in events:
            self._note_event(ev)
        self._note_missed(now_ms)
        self.mpub.update(self._zones, self.actions.paused)
        self._make_view(now_ms, states)
        if self._heat_on:
            self._map_safe(self._heat_step, now_ms, states, events)
        self.mpub.live(self._live_data())
        self.mpub.control(self._control_on)
        return events, self._zones, spells, tracks

    def _at_night(self) -> list:
        """The zones with a limit of their own for the night whose night it is."""
        return [z["id"] for z in self.doc["zones"] if z["leave"].get("stay_night_min") and self.actions.at_night(z["id"])]

    # ------------------------------------------------------------ heat maps
    def _heat_step(self, now_ms: int, states: dict, events: list) -> None:
        t = self.time_model.local(now_ms)
        day = heatlog.day_name(t.date_ord)
        if self._heat is None:
            self._heat = heatlog.HeatLog(day, self.store.load_heat(day))
            self._heat_saved = now_ms
        elif self._heat.day != day:
            self._map_safe(self._save_heat)
            self._heat, self._heat_saved = self._heat.next_day(day), now_ms
        live = [sid for sid, n in states.items() if n.state == "live"]
        self._heat.step(now_ms, t.sec_of_day // 3600, [(p["x_cm"], p["y_cm"]) for p in self.view["live"]["people"]],
                        [q for sid in live for q in self.sources[sid].trails()], live, {sid: self.sources[sid].cfg["pose"] for sid in live})
        self._heat.note(events)
        if now_ms - self._heat_saved >= HEAT_SAVE_MS:
            self._heat_saved = now_ms
            self._save_heat()

    def _save_heat(self) -> None:
        if self._heat is not None and self._heat.dirty:
            self.store.save_heat(self._heat.export())
            self._heat.dirty = False

    def heat_today(self) -> Optional[dict]:
        """On the worker: a copy of the day that runs, None while nothing is collected."""
        return self._heat.export() if self._heat is not None else None

    def heat_delete(self) -> None:
        """On the worker. Collecting goes on."""
        self._heat = None
        if self.store is not None:
            self.store.delete_heat()

    def _note_unseen(self, states: dict, now_ms: int) -> None:
        """Somebody one sensor sees where another live one covers the place and sees nobody: evidence for part B's ignore areas."""
        secs, self._step_ms = 0 if self._step_ms is None else min(2, max(0, round((now_ms - self._step_ms) / 1000.0))), now_ms
        live = {sid: s.people() for sid, s in self.sources.items() if states[sid].state == "live"}
        if not secs or len(live) < 2:
            return
        for sid, people in live.items():
            alone = [p.track for p in people if any(
                mapgeom.point_in_poly(p.x_cm, p.y_cm, self.sources[o].sector())
                and all((p.x_cm - q.x_cm) ** 2 + (p.y_cm - q.y_cm) ** 2 > (100 * MERGE_M) ** 2 for q in others)
                for o, others in live.items() if o != sid)]
            if alone:
                self.sources[sid].note_unseen(alone, secs)

    # ------------------------------------------------------------ directions
    def _look_at_directions(self, now_ms: int) -> None:
        t = self.time_model.local(now_ms)
        due = t.sec_of_day >= NIGHT_S
        if self._night is None:
            self._night = t.date_ord if due else t.date_ord - 1
        if due and t.date_ord > self._night:
            self._night = t.date_ord
            for s in self.sources.values():
                s.nightly(now_ms)
            self._estimate(list(self.sources), now_ms, True)
            self._save_sources()
        elif self._checked_ms is None or now_ms - self._checked_ms >= CHECK_AGAIN_MS:
            self._checked_ms = now_ms
            open_ = [sid for sid in self.sources for e in (self.poses.estimate_of(sid),) if e is None or e.status == "too_little"]
            if open_:
                self._estimate(open_, now_ms, False)

    def _spot_of(self, s: dict) -> str:
        h = s["pose"].get("height_cm")
        return "%d,%d,%s" % (s["pose"]["x_cm"], s["pose"]["y_cm"], self._spot) + ("" if h is None else ",h%d" % h)

    def _estimate(self, sids: list, now_ms: int, nightly: bool) -> None:
        changed = False
        for s in self.doc["sources"]:
            src = self.sources.get(s["id"])
            if s["id"] not in sids or src is None or not src.HAS_POSITIONS or not s["enabled"]:
                continue
            pose = s["pose"]
            est = poseest.estimate(mapgeom.level(pose, src.heat("walk")), self._floor, pose["x_cm"], pose["y_cm"], now_ms,
                                   pose["mirror"] if pose["mirror_mode"] == "hand" else None)
            before = self.poses.in_force(s["id"], pose)
            adj = self.poses.update(s["id"], est, pose, now_ms, nightly, s["name"], self._spot_of(s))
            changed = changed or self.poses.in_force(s["id"], pose) != before
            if adj is not None:
                changed = True
                if self.poses.turned(adj.id):
                    self._map_safe(self.learning.on_source_moved, s["id"], now_ms)
                    if not src.attached:                     # where it saw people before it was turned is elsewhere now
                        self._map_safe(src.forget)
        self._state_part = None
        if changed:
            self._configure(now_ms)
            self._save_sources()

    # ------------------------------------------------------------ words
    def _name(self, sid: str) -> str:
        return next((s["name"] for s in self.doc["sources"] if s["id"] == sid), sid)

    def _zone_name(self, zid: str) -> str:
        return next((z["name"] for z in self.doc["zones"] if z["id"] == zid), zid)

    def _names(self, sids) -> str:
        return names_of([self._name(s) for s in sids])

    def _note(self, ms: int, kind: str, text: str, why: str = "", zone=None, source=None, level: str = "info") -> None:
        self._log_n += 1
        self._log.append(LogEntry("a%d" % self._log_n, ms, kind, text, why, zone, source, level))

    def _why(self, zid: str, z, states: dict, now_ms: int) -> str:
        cover = self._covering.get(zid, ())
        infos = {sid: self.sources[sid].explain(zid) for sid in cover}
        if z.state == "no_sensor":
            out = "No sensor covers this zone. Its actions do not run."
        elif not z.valid:
            bad = [sid for sid in cover if states[sid].state != "live"]
            if z.state == "starting" and not any(states[s].state in BAD for s in bad):
                out = "Waiting for the first data from %s." % self._names(cover)
            elif bad:
                words = {"silent": "is silent", "offline": "is offline", "off": "is switched off", "warming_up": "is warming up"}
                blind = [sid for sid in cover if sid not in bad]
                rest = "no other sensor covers this zone" if not blind else (
                    "%s has never seen anybody here, perhaps there is a wall between" % self._names(blind))
                out = "%s and %s. Nothing is switched because of it." % (names_of(
                    ["%s %s" % (self._name(s), words.get(states[s].state, "has sent no data yet")) for s in bad]), rest)
            else:
                out = "The zone starts in a few seconds."
        elif z.state == "occupied":
            what = "Someone has" if z.people < 2 else "%d people; someone has" % z.people
            out = "%s been inside for %s (seen by %s)." % (what, span((now_ms - z.since_ms) / 1000.0), self._names(z.sources))
        elif z.state == "held":
            gone = [s for s in z.sources if states[s].state != "live"]
            left = span(z.left_s or 0)
            if z.stay_ms is not None:
                ago = span((now_ms - z.stay_ms) / 1000.0)
                out = "Somebody sits here and was last seen %s ago. The zone stays on until they walk away, for %s more at most." % (ago, left)
            elif gone:
                out = "%s went silent while someone was inside; the zone stays on for %s more." % (self._names(gone), left)
            else:
                lost = [infos[s]["lost_s"] for s in z.sources if s in infos and infos[s].get("lost_s") is not None]
                out = "Nobody is visible now%s. People who sit still are often not seen, so the zone stays on for %s more." % (
                    "; last seen %s ago" % span(min(lost)) if lost else "", left)
        else:
            out = "Nobody inside since %s." % self.hhmm(z.since_ms)
        ran = self.actions.last_run_text(zid)
        return "%s %s" % (out, ran) if ran else out

    def _note_event(self, ev) -> None:
        name, who = self._zone_name(ev.zone), self._names(ev.sources)
        if ev.kind == "enter":
            self._note(ev.at_ms, "entered", "%s: someone came %s" % (name, "back" if ev.via == "back" else "in"), "Seen by %s." % who, ev.zone, ev.sources[0] if len(ev.sources) == 1 else None)
            return
        why = {"edge": "%s saw the last person walk out." % who, "door": "%s saw the last person leave through a door." % who,
               "moved": "%s saw the last one who sat here walk away." % who,
               "limit": "Whoever sat here was not seen until the longest stay was over (%s)." % who,
               "hold_expired": "Nobody was seen inside for %s (%s)." % (span(self._delays[ev.zone]), who)}.get(ev.via, "Nobody is inside any more.")
        self._note(ev.at_ms, "left", "%s: empty" % name, why, ev.zone, ev.sources[0] if len(ev.sources) == 1 else None)

    def _note_missed(self, now_ms: int) -> None:
        for zid, z in self._zones.items():
            for sid in self._covering[zid]:
                miss = self.sources[sid].explain(zid).get("missed")
                told = self._missed.get(zid)
                if miss is None or (told is not None and miss[0] <= told[0]):
                    continue
                self._missed[zid] = (miss[0], miss[0] if told is None or miss[0] - told[1] >= MISSED_MS else told[1])
                if z.state == "free" and self._missed[zid][1] == miss[0] and now_ms - miss[0] < MISSED_MS:
                    fast = miss[1] == "fast"
                    self._note(miss[0], "missed", "%s: %s, not counted" % (self._zone_name(zid), "walked through" if fast else "touched"),
                               "Too fast to count: a zone needs someone who slows down." if fast else
                               "Inside for a moment only: a zone needs 3 of 10 measurements in a row inside.", zid, sid)

    def _note_source(self, n, now_ms: int) -> None:
        old = self._src_state.get(n.id)
        if old is None:
            self._src_state[n.id] = (n.state, now_ms, False)
            return
        state, since, told = old
        if n.state == state:
            return
        name = self._name(n.id)
        if n.state in BAD:
            what = {"silent": "%s went silent", "offline": "%s went offline", "off": "%s was switched off"}[n.state] % name
            self._note(now_ms, "source", what, n.why, None, n.id, "info" if n.state == "off" else "warning")
            told = True
        elif n.state == "live" and told:
            self._note(now_ms, "source", "%s is back" % name, "", None, n.id)
            told = False
        self._src_state[n.id] = (n.state, now_ms, told)

    def _problems(self, states: dict, now_ms: int) -> list:
        out = []
        for sid, n in states.items():
            since = self._src_state.get(sid, (n.state, now_ms))[1]
            if n.state == "silent" and n.last_ms is not None:
                since = min(since, n.last_ms)
            if n.state not in ("silent", "offline", "waiting") or now_ms - since < PROBLEM_MS:
                continue
            what = {"silent": "%s has been silent for %s.", "offline": "The board of %s has been offline for %s.",
                    "waiting": "%s has sent nothing for %s."}[n.state]
            out.append({"id": "source-" + sid, "text": what % (self._name(sid), span((now_ms - since) / 1000.0)), "why": n.why, "zone": None,
                        "source": sid, "level": "warning"})
        for zid, z in self._zones.items():
            if z.state == "no_sensor":
                out.append({"id": "zone-" + zid, "text": "No sensor covers the zone %s." % self._zone_name(zid),
                            "why": "Move the zone or a sensor, or choose the sensor by hand in the zone's settings.", "zone": zid, "source": None,
                            "level": "warning"})
        for sid in states:
            e = self.poses.estimate_of(sid)
            if e is not None and e.status == "no_fit":
                out.append({"id": "pose-" + sid, "text": "The position or direction of %s does not fit the map." % self._name(sid), "why": e.text,
                            "zone": None, "source": sid, "level": "warning"})
        return out

    # ------------------------------------------------------------ what the page's threads read
    def _make_view(self, now_ms: int, states=None) -> None:
        doc = self.doc
        if self._state_part is None or self._places_of is not self._zviews:
            self._state_part = self._slow_part()
            self._places_of = self._zviews
        live = {"rev": doc["rev"] if doc is not None else 0, "sources": [], "people": [], "zones": [], "activity": [e.json() for e in self._log],
                "adjusted": [a.json() for a in self.poses.adjustments()], "problems": []}
        if doc is not None:
            states = states if states is not None else {sid: s.now(now_ms) for sid, s in self.sources.items()}
            live["sources"] = [{"id": n.id, "state": n.state, "last_ms": n.last_ms, "why": n.why} for n in states.values()]
            for s in live["sources"]:
                second = self.sources[s["id"]].second(now_ms)
                if second is not None:
                    s["beam2"] = second
            seen = [p for sid, s in self.sources.items() if states[sid].state == "live" for p in s.people()]
            live["people"] = [{"x_cm": int(round(sum(p.x_cm for p in g) / len(g))), "y_cm": int(round(sum(p.y_cm for p in g) / len(g))),
                               "sources": sorted({p.source for p in g})} for g in clusters(seen)]
            live["zones"] = [{"id": z.zone, "state": z.state, "people": z.people, "since_ms": z.since_ms, "left_s": z.left_s,
                              "sources": list(z.sources), "delay_s": z.delay_s, "why": z.why} for z in self._zones.values()]
            live["problems"] = self._problems(states, now_ms)
        self.view = {"doc": doc, "state": self._state_part, "live": live}

    def _pose_message(self, payload: bytes, now_ms: int) -> None:
        """'Map remote control': the place and direction of one radar, nothing else of the map. It must name the map it was made for."""
        try:
            got = json.loads(payload)
        except ValueError:
            got = None
        want = {k: got[k] for k in (*POSE_KEYS, "mirror") if k in got} if isinstance(got, dict) else {}
        s = next((s for s in self.doc["sources"] if s["node_prefix"] == got.get("node")), None) if want and self.doc is not None else None
        ok = s is not None and got.get("rev") == self.doc["rev"] and isinstance(want.get("mirror", False), bool)
        if ok:
            pose = {**s["pose"], **want, **({"heading_mode": "hand"} if "heading_deg" in want else {}), **({"mirror_mode": "hand"} if "mirror" in want else {})}
            doc, _ = mapmodel.validate({**self.doc, "sources": [{**o, "pose": pose} if o is s else o for o in self.doc["sources"]]}, self.doc, self.node_prefix)
            ok = doc is not None and self.apply_map(doc, self.doc["rev"], False, now_ms)[0]
        if ok:
            self._note(now_ms, "source", "%s was moved or turned by remote control" % s["name"], ", ".join("%s: %s" % kv for kv in want.items()), None, s["id"])
        else:
            log.warning("a remote command for the map was refused")

    def _zone_message(self, payload: bytes, now_ms: int) -> None:
        """'Map remote control': one zone. Home Assistant may have to be asked about the lamps, so it is done on a thread of its own."""
        if self.remote_zone is None or (self._remote_thread is not None and self._remote_thread.is_alive()):
            self.remote_done(False, "A remote command came while another one was worked on.", None)
            return
        self._remote_thread = threading.Thread(target=self.remote_zone, args=(payload,), name="rzl-remote-zone", daemon=True)
        self._remote_thread.start()

    def remote_apply(self, doc: dict, rev: int) -> tuple:
        """``apply_map`` for a remote command, if the switch is still on."""
        return self.apply_map(doc, rev, False, self._clock_ms()) if self._control_on else (False, self.doc)

    def remote_done(self, ok: bool, text: str, zone: Optional[str], why: str = "") -> None:
        """What became of a remote command: for *Activity* and for the script that sent it."""
        self._remote = {"n": self._remote["n"] + 1 if self._remote else 1, "ok": ok, "text": text, "why": why}
        self._note(self._clock_ms(), "source", text if ok else "A remote command was refused", why if ok else text, zone, None, "info" if ok else "warning")

    def _live_data(self) -> Optional[dict]:
        """For the sensor 'Map live data', None while its switch is off. No times and no countdown: it is sent when something changed."""
        if not self._live_on or self.doc is None or self.view is None:
            return None
        live, cfg = self.view["live"], {sid: s.cfg for sid, s in self.sources.items()}
        names = {z["id"]: z for z in self.doc["zones"]}
        return {"rev": self.doc["rev"], "map_cm": [int(round(100.0 * self.doc["picture"][k] / self.doc["picture"]["px_per_m"])) for k in ("w", "h")],
                "sensors": [{"name": cfg[s["id"]]["name"], "node": cfg[s["id"]]["node_prefix"], "state": s["state"], "pose": cfg[s["id"]]["pose"],
                             "range_cm": cfg[s["id"]]["range_cm"], "fov_deg": cfg[s["id"]]["fov_deg"],
                             **({"beam2": {**cfg[s["id"]]["beam2"], **s["beam2"]}} if s.get("beam2") else {})} for s in live["sources"] if s["id"] in cfg],
                "people": [[p["x_cm"], p["y_cm"]] for p in live["people"]],
                "zones": [self._live_zone(names[z["id"]], z) for z in live["zones"] if z["id"] in names], "remote": self._remote,
                "activity": self._live_activity()}

    def _live_activity(self) -> list:
        """The newest lines of *Activity*, the oldest first: what the zones saw and what their lists did, with the reason."""
        ran = self.actions.view()["activity"] if hasattr(self.actions, "view") else ()
        lines = sorted((*self._log, *ran), key=lambda e: e.ms)[-LIVE_LINES:]
        return [{"id": e.id, "ms": e.ms, "text": e.text, "why": e.why} for e in lines]

    @staticmethod
    def _live_zone(cfg: dict, now: dict) -> dict:
        return {"id": cfg["id"], "name": cfg["name"], "state": now["state"], "people": now["people"], "poly_cm": cfg["poly_cm"], "margin_cm": cfg["margin_cm"],
                "count_passers": cfg["count_passers"], **{k: cfg["leave"][k] for k in remotezone.LEAVE_KEYS if k in cfg["leave"]}, **remotezone.lists_of(cfg),
                **({"night": cfg["night"]} if "night" in cfg else {})}

    def _slow_part(self) -> dict:
        doc = self.doc
        used = {s["node_prefix"]: s["id"] for s in doc["sources"]} if doc is not None else {}
        found = {self.node_prefix: "ld2454", **self._found}
        out = {"rev": 0, "map": None, "picture": None, "sources": [], "scanning": self._scan_until is not None, "zones_info": {},
               "learned_places": [], "found": [{"node_prefix": p, "type": t, "attached": p == self.node_prefix, "used_by": used.get(p)}
                                               for p, t in found.items()]}
        if doc is None:
            return out
        sha = doc["picture"]["sha"]
        out.update({"rev": doc["rev"], "map": doc, "picture": {"sha": sha, "url": "./picture.png?v=" + sha}})
        ids = self.mpub.ids
        for sid, s in self.sources.items():
            est = self.poses.estimate_of(sid)
            pose = s.cfg["pose"]
            out["sources"].append({"id": sid, "pose": {k: pose[k] for k in ("x_cm", "y_cm", "heading_deg", "mirror")},
                                   "estimate": est.json() if est is not None else None, "sector_cm": s.sector(), "has_positions": s.HAS_POSITIONS,
                                   "ignore": [{"id": a.id, "x_m": a.x_m, "y_m": a.y_m, "r_m": a.r_m}
                                              for a in self.learning.overrides().ignore.get(sid, ())]})
        for z in doc["zones"]:
            out["zones_info"][z["id"]] = {"entity_id": ids[z["id"]], "area_m2": round(mapgeom.poly_area_m2(z["poly_cm"]), 1),
                                          "covered_by": list(self._covering.get(z["id"], ())), "delay_s": self._delays[z["id"]]}
        own = next((s for s in self.sources.values() if s.attached), None)
        if own is not None:
            for v in self._zviews:
                poly = [mapgeom.to_map(own.cfg["pose"], x / 100.0, y / 100.0) for x, y in v.poly_cm]
                out["learned_places"].append({"id": v.id, "name": v.name, "poly_cm": [[int(round(x)), int(round(y))] for x, y in poly]})
        return out

    def heat(self, sid: str, kind: str):
        """On the worker. None: no such sensor, or one without positions."""
        s = self.sources.get(sid)
        return {"cell_cm": s.HEAT_CELL_CM, "cells": s.heat(kind)} if s is not None and s.HAS_POSITIONS else None

    # ------------------------------------------------------------ changes, called through ``workercall``
    def apply_map(self, doc: dict, base_rev: int, force: bool, now_ms: int) -> tuple:
        """Checks ``rev``, stores, brings into force. (True, stored document) or (False, the document in force) at a conflict. OSError
        when it cannot be stored: nothing has changed then."""
        old = self.doc
        rev = old["rev"] if old is not None else 0
        if base_rev != rev and not force:
            return False, old
        new = {**doc, "rev": rev + 1}
        for k in ("next_zone", "next_source"):
            new[k] = max(doc[k], old[k] if old is not None else 1)
        if self.store is None:
            raise OSError("no data folder")
        self.store.save(new)
        spots = {s["id"]: self._spot_of(s) for s in old["sources"]} if old is not None else {}
        self._bring(self._with_prefix(new), now_ms)
        moved = [s["id"] for s in new["sources"] if spots.get(s["id"]) != self._spot_of(s) or self.poses.estimate_of(s["id"]) is None
                 or s != next((o for o in old["sources"] if o["id"] == s["id"]), None)]
        for sid, spot in spots.items():
            if spot != next((self._spot_of(s) for s in new["sources"] if s["id"] == sid), spot):
                self.fusion.forget(sid)
        if moved:
            self._map_safe(self._estimate, moved, now_ms, False)
        self._map_safe(self._save_sources)
        self._make_view(now_ms)
        return True, self.doc

    def delete_map(self, base_rev: int, now_ms: int) -> bool:
        """False: the map is another one by now."""
        if self.doc is None:
            return base_rev == 0
        if base_rev != self.doc["rev"]:
            return False
        self.store.delete()
        self._heat_on, self._heat = False, None
        self.poses = poseest.PoseTracker()
        self._no = ()
        self._bring(None, now_ms)
        self._make_view(now_ms)
        return True

    def undo_pose(self, adjustment_id: str, now_ms: int) -> bool:
        if self.doc is None or not self.poses.undo(adjustment_id):
            return False
        self._configure(now_ms)
        self._map_safe(self._save_sources)
        self._make_view(now_ms)
        return True

    # ------------------------------------------------------------ suggested places, called through ``workercall``
    def seen(self, sources: list, floor) -> tuple:
        """What ``MapApi.suggest`` works on, copied; ``sources`` and ``floor`` are those of the document on the page, which may not be saved.
        ([per source: None or {"key", "ignore", "walk", "status", "stays", "ghosts", "watched"}], the places somebody said no to).
        ``status``: of the estimate the pose in force comes from; None when it was made for another spot, or never."""
        out = []
        same_floor = self.doc is not None and (self.doc["floor"] or {}).get("bits_b64") == (floor or {}).get("bits_b64")
        for s in sources:
            src = self.sources.get(s["id"])
            if src is not None and (src.attached, src.cfg["node_prefix"]) != (s["attached"], s["node_prefix"]):
                src = None
            if src is None and not s["attached"] or not s["enabled"]:
                out.append(None)
                continue
            if src is not None:
                got = src.stays()
            else:                                                # the first map is not saved yet
                got = stays_of(self.learner.bh, self.learner.obs) if self.learner is not None else None
            if got is None:
                out.append(None)
                continue
            est = self.poses.estimate_of(s["id"]) if src is not None and same_floor else None
            pose = src.cfg["pose"] if src is not None else {}
            known = est is not None and all(pose.get(k) == s["pose"].get(k) for k in ("x_cm", "y_cm", "height_cm"))
            got.update(key="own" if s["attached"] else s["node_prefix"], status=est.status if known else None,
                       walk=src.heat("walk") if src is not None else walk_heat(self.learner),
                       ignore=[(a.x_m, a.y_m, a.r_m) for a in self.learning.overrides().ignore.get(s["id"], ())] if src is not None else [])
            out.append(got)
        return out, self._no

    def _keep_no(self, new: tuple) -> None:
        """OSError when it cannot be stored: nothing has changed then."""
        if self.store is None:
            raise OSError("no data folder")
        if new or self._no:
            self.store.save_places({"schema": 1, "no": list(new)})
        self._no = new

    def not_a_place(self, at: dict, now_ms: int) -> str:
        nid = "n%d" % (self._no_n + 1)
        self._keep_no((*self._no, {"id": nid, "ms": now_ms, "at": at})[-NO_MAX:])
        self._no_n += 1
        return nid

    def offer_again(self, nid: str) -> bool:
        if not any(d["id"] == nid for d in self._no):
            return False
        self._keep_no(tuple(d for d in self._no if d["id"] != nid))
        return True

    def scan(self, now_ms: int) -> int:
        """Looks for other nodes for 10 s; the time it ends."""
        self._scan_until = now_ms + SCAN_MS
        self._state_part = None
        self._set_topics()
        self._make_view(now_ms)
        return self._scan_until

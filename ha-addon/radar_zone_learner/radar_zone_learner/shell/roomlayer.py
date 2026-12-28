"""``RoomLayer``: connects the decisions of the room light (``core.roomlight``) with Home Assistant, MQTT, the files and the page.

Everything here runs on the worker thread unless a method says otherwise; the other threads hand their results over with ``_post``. In mode
"off" nothing exists: no thread, topic, request or file. Threads, order and files: ``docs/ROOM_LIGHT_CONTRACT.md``.
"""
from __future__ import annotations

import logging
import queue
import threading
from dataclasses import replace
from typing import Callable, Mapping, Optional, Sequence

from ..core import roomsettings
from ..core.maptypes import EVENTS, ExtraTopic
from ..core.roomlight import RoomLight
from ..core.roomtypes import (LOG_VIEW, ROLES, ROOM_STATE_SCHEMA, Areas, Command, HaMark, Halt, LabelSeen, LampState, LogLine, LampView, Now,
                              RoomSettings, SaveState)
from ..core.sources import registry
from .haapi import HaError
from .hastream import HaStream
from .lampdrive import LampDrive
from .roomstore import RoomStore
from .workercall import WorkerCall

log = logging.getLogger("radar_zone_learner.room")

SAVE_MS = 10_000
ASK_AGAIN_MS = 30_000                    # for what devices and areas contain
HA_DOWN_MS = 15_000                      # a short gap is no problem to show
LAMP_NAMES = {"ceiling": "ceiling light", "sconce": "sconce", "cornice": "cornice"}
SIGHTING = "/radar/ld2454/sighting"
NOT_KEPT = "It is in force now, but after a restart of the app the old mode is back. Is the disk full?"


class RoomLayer:
    def __init__(self, api, call, events, time_model, store: RoomStore, *, clock_ms: Callable[[], int], monotonic: Callable[[], float],
                 node_prefix: str) -> None:
        self.api = api
        self.call = call
        self.events = events
        self.time_model = time_model
        self.store = store
        self.clock_ms = clock_ms
        self.monotonic = monotonic
        self.node_prefix = node_prefix
        self.topics_changed: Callable[[], None] = lambda: None       # set by ``MapLayer.attach_room``
        self.is_paused: Callable[[], bool] = lambda: False           # the same
        self.resync_wanted = threading.Event()       # something was lost: the queue of the worker was full
        self.settings: RoomSettings = RoomSettings()
        self.doc: Optional[dict] = None
        self.active = "off"
        self.core: Optional[RoomLight] = None        # from ``start`` to ``stop``
        self.stream: Optional[HaStream] = None
        self.drive: Optional[LampDrive] = None
        self.view: dict = {}
        self._uses: list = []
        self._catalog = None                         # what ``_uses`` was made with
        self._unsure = False                         # control is wanted, but a list aims at a device or an area nobody has looked into yet
        self._asked_ms: Optional[int] = None         # monotonic, for that
        self._asking: Optional[threading.Thread] = None
        self._names: dict = {}                       # zone id -> name, also of zones that are gone
        self._sources: frozenset = frozenset()
        self._topics: tuple = ()
        self._ids: dict = {}                         # entity id -> role; replaced as a whole, read by other threads
        self._control: frozenset = frozenset()       # the same
        self._in_force: Optional[tuple] = None       # what the core was configured with
        self._save_wanted = False
        self._saved_ms: Optional[int] = None         # monotonic
        self._down_since: Optional[int] = None       # monotonic
        self.unsaved = False                         # the mode in force could not be written: a restart brings the old one back
        self._told: dict = {}                        # problem id -> text, of the problems found here
        self._errors: set = set()
        self._blank_view()

    # ------------------------------------------------------------ containment and threads
    def _safe(self, fn, *args):
        try:
            return fn(*args)
        except Exception as exc:
            name = "%s %s" % (getattr(fn, "__name__", "call"), exc.__class__.__name__)
            if name not in self._errors:             # once a second for days would fill the log
                self._errors.add(name)
                log.exception("error in the room light (%s); the same error is not logged again", name)
            return None

    def _post(self, fn, *args) -> None:
        """Any thread: ``fn(*args)`` on the worker. Never waits."""
        try:
            self.events.put_nowait(WorkerCall(self._safe, (fn, *args)))
        except queue.Full:
            self.resync_wanted.set()

    def _now(self) -> Now:
        wall = self.clock_ms()
        t = self.time_model.local(wall)
        return Now(int(self.monotonic() * 1000), wall, t.sec_of_day, t.date_ord)

    # ------------------------------------------------------------ RoomPort
    def start(self, now_ms: int) -> None:
        self._safe(self._start)

    def _start(self) -> None:
        raw = self.store.load_settings()
        if raw is not None:
            try:
                self.settings, notes = roomsettings.load(raw)
            except Exception:                        # it must not: without a core nothing could be repaired from the page
                log.exception("the settings of the room light cannot be used")
                self.store.unusable()
                raw, notes = None, ()
            for text in notes:
                log.warning("%s", text)
        saved = self.store.load_state() if raw is not None else None
        state = None
        if saved is not None and saved.get("schema") == ROOM_STATE_SCHEMA and isinstance(saved.get("core"), dict):
            state = saved["core"]                    # it holds the time it was made at: the ages in it grow
        self.core = RoomLight(state, self._now())
        self._look()
        self._refresh()

    def stop(self) -> None:
        self._safe(self._stop)

    def _stop(self) -> None:
        core, self.core = self.core, None
        state = self._state(core) if core is not None and self.active != "off" else None
        if self.stream is not None:
            self.stream.halt()                       # all at once, then wait for them
        if self.drive is not None:
            self.drive.halt_all()
        for part in (self.stream, self.drive):
            if part is not None:
                part.stop()
        self.stream = self.drive = None
        self.store.stop(state)

    def set_map(self, doc: Optional[dict], now_ms: int) -> None:
        self._safe(self._set_map, doc)

    def _set_map(self, doc: Optional[dict]) -> None:
        gone = self.doc is not None and doc is None
        self.doc = doc
        for z in doc["zones"] if doc is not None else ():
            self._names[z["id"]] = z["name"]
        if self.core is None:
            return                                   # ``start`` comes
        if gone and (self.settings.rev or self.active != "off"):
            self.settings = replace(self.settings, rev=self.settings.rev + 1, mode="off", desk_zones=(), bed_zones=(), sources=None)
            try:
                self.store.save_settings(roomsettings.to_json(self.settings))
            except OSError as exc:
                log.error("room.json cannot be written: %s", exc.__class__.__name__)
        self._look()
        self._refresh()

    def topics(self) -> tuple:
        return self._topics

    @property
    def wants_sights(self) -> bool:
        return self.active != "off"

    def on_message(self, msg, now_ms: int) -> None:
        """A message of a label topic; the quick message of a node goes through its source (``MapLayer``)."""
        self._safe(self._label, msg)

    def _label(self, msg) -> None:
        if msg.channel != "label" or msg.retain or self.core is None or self.active == "off":
            return
        text = msg.payload.decode("utf-8", "replace")
        self._look_at_pause()
        for role in ROLES:
            cfg = self.settings.lamp(role)
            if cfg.entity_id is None:
                continue
            for label in cfg.labels:
                if label.topic == msg.topic and label.text in text:
                    self._do(self.core.on_label(LabelSeen(role, label.kind), self._now()))
                    break                            # one message says one thing about a lamp

    def on_batch(self, sights: Sequence, now_ms: int) -> None:
        self._safe(self._batch, sights)

    def _batch(self, sights: Sequence) -> None:
        if self.core is None or self.active == "off":
            return
        self._look_at_pause()
        self._do(self.core.on_sights(tuple(s for s in sights if s.source in self._sources), self._now()))

    def tick(self, now_ms: int, states: Mapping[str, object], paused: bool) -> None:
        self._safe(self._tick, states, paused)

    def _tick(self, states: Mapping[str, object], paused: bool) -> None:
        if self.core is None:
            return
        if self.settings.mode == "off" and self.active == "off":
            return
        if self._known() is not self._catalog:
            self._look()                             # what a device or an area contains is known now
        self._refresh(paused)
        if self._unsure and self.active == "show":
            self._ask_catalog()
        if self.resync_wanted.is_set():
            self.resync_wanted.clear()
            if self.stream is not None:
                self.stream.resync()
        now = self._now()
        if self.stream is not None and self.stream.mode != "down":
            self._down_since = None
        elif self._down_since is None:
            self._down_since = now.mono
        self._do(self.core.tick(self._sensors(states), now))
        self._save_state()
        self._note_problems(now)
        self._make_view()

    def _sensors(self, states: Mapping[str, object]) -> str:
        have = [states[sid].state for sid in self._sources if sid in states]
        if "live" in have:
            return "live"
        return "off" if have and all(s == "off" for s in have) else "fault"

    # ------------------------------------------------------------ what is in force
    def _known(self):
        known = getattr(self.api, "known", None)
        return known() if known is not None else None

    def _entities(self) -> dict:
        """Role -> entity id of the lamps that are chosen."""
        return {role: eid for role in ROLES for eid in (self.settings.lamp(role).entity_id,) if eid is not None}

    def _look(self, found: Sequence = ()) -> None:
        """After every change of the settings, the map or the catalogue: sensors, uses in lists, what other threads read."""
        lamps = self._entities()
        self._catalog = self._known()
        self._uses = roomsettings.find_uses(self.doc, tuple(lamps.values()), self._catalog) or list(found)
        self._unsure = self.settings.mode == "control" and bool(lamps) and self._catalog is None and any(
            (step.get("target") or {}).get(k) for z in (self.doc or {}).get("zones", ()) for e in EVENTS
            for step in (z.get(e) or {}).get("steps", ()) for k in ("device_id", "area_id"))
        self._ids = {eid: role for role, eid in lamps.items()}
        self._control = frozenset(lamps.values()) if self.settings.mode == "control" else frozenset()
        types, wanted = registry(), self.settings.sources
        self._sources = frozenset(
            s["id"] for s in (self.doc["sources"] if self.doc is not None else ())
            if s["enabled"] and (s["id"] in wanted if wanted is not None else types[s["type"]].HAS_POSITIONS))

    def _ask_catalog(self) -> None:
        """Home Assistant is asked on a thread of its own; ``_tick`` sees the answer."""
        now = int(self.monotonic() * 1000)
        if (self._asked_ms is not None and now - self._asked_ms < ASK_AGAIN_MS) or (self._asking is not None and self._asking.is_alive()):
            return
        self._asked_ms = now

        def ask() -> None:
            try:
                self.api.catalog()
            except HaError as exc:
                log.warning("what devices and areas contain cannot be read yet: %s", exc.text)
        self._asking = threading.Thread(target=self._safe, args=(ask,), name="rzl-room-lists", daemon=True)
        self._asking.start()

    def _no_access(self) -> bool:
        return not self.api.available or (self.stream is not None and self.stream.trouble == "no_access")

    def _what_is_active(self, paused: bool) -> str:
        """Section 5.3 of the contract."""
        if self.settings.mode == "off":
            return "off"
        if self.doc is None or not self._ids or self._no_access():
            return "waiting"
        if paused:
            return "paused"
        return "show" if self.settings.mode == "control" and (self._uses or self._unsure) else self.settings.mode

    def _look_at_pause(self) -> None:
        """The pause is in force with the next thing that happens, not with the next second."""
        if (self.active == "paused") != bool(self.is_paused()):
            self._refresh()

    def _refresh(self, paused: Optional[bool] = None) -> None:
        """Brings settings, areas and ``active`` into force when one of them has changed."""
        active = self._what_is_active(self.is_paused() if paused is None else paused)
        areas = roomsettings.areas(self.settings, self.doc) if self.doc is not None else Areas()
        wanted = (self.settings, areas, active)
        if wanted != self._in_force:
            before = self.active
            self._in_force, self.active = wanted, active
            if active != "off":
                self._open()
            self._do(self.core.configure(self.settings, areas, active, self._now()))
            if active == "off":
                self._close()
            elif before == "control" != active and self.drive is not None:
                for role in ROLES:                   # a second try may still wait for a command that is done for the core
                    self.drive.halt(role)
        if self.stream is not None:
            self.stream.watch(self._entities(), self.settings.light_entity)
        topics = self._make_topics()
        if topics != self._topics:
            self._topics = topics
            self._safe(self.topics_changed)
        self._make_view()

    def _open(self) -> None:
        self.store.start()
        if self.drive is None and self.api.available:
            self._down_since = None
            self.drive = LampDrive(self.api, lambda r: self._post(self._result, r))
            self.drive.start()
            stream = HaStream(self.api, lambda items: self._post(self._items, stream, items))
            stream.on_attributes = self.drive.abilities
            stream.watch(self._entities(), self.settings.light_entity)
            self.stream = stream
            stream.start()

    def _close(self) -> None:
        """Mode "off": the threads end by themselves; the worker does not wait for them."""
        if self.stream is not None:
            self.stream.halt()
        if self.drive is not None:
            self.drive.halt_all()
        self.stream = self.drive = None
        self._save_wanted = False
        self._told = {}

    def _make_topics(self) -> tuple:
        if self.active == "off":
            return ()
        out = []
        for s in self.doc["sources"] if self.doc is not None else ():
            if s["id"] in self._sources and s["type"] == "ld2454":
                prefix = self.node_prefix if s["attached"] else s["node_prefix"]
                out.append(ExtraTopic(prefix + SIGHTING, "room", "quick:" + s["id"], 0, 256))
        labels = {label.topic for role in self._entities() for label in self.settings.lamp(role).labels}
        return (*out, *(ExtraTopic(t, "room", "label", 1, 1024) for t in sorted(labels)))

    # ------------------------------------------------------------ from the other threads
    def _items(self, stream: HaStream, items: list) -> None:
        if self.core is None or stream is not self.stream:
            return                                   # of a stream that was closed meanwhile
        self._look_at_pause()
        for item in items:
            fn = (self.core.on_lamp if isinstance(item, LampState) else self.core.on_mark if isinstance(item, HaMark) else self.core.on_light)
            self._do(self._safe(fn, item, self._now()))

    def _result(self, result) -> None:
        if self.core is not None and self.active != "off":
            self._do(self.core.on_result(result, self._now()))

    def zone_call(self, service: str, target: dict) -> None:
        """On a thread of the actions, just before a list of a zone calls something: does it name one of these lamps?"""
        ids = self._ids
        if not ids or self.active == "off" or not isinstance(target, dict):
            return
        many = {k: [v] if isinstance(v, str) else v if isinstance(v, (list, tuple)) else () for k, v in target.items()}
        roles = {ids[e] for e in many.get("entity_id", ()) if e in ids}
        if many.get("device_id") or many.get("area_id"):
            devices, areas = many.get("device_id", ()), many.get("area_id", ())
            for e in (self._known() or {}).get("entities", ()):
                if e["id"] in ids and (e["device_id"] in devices or e["area_id"] in areas):
                    roles.add(ids[e["id"]])
        if roles:
            self._post(self._mark, HaMark("zone_list", roles=tuple(r for r in ROLES if r in roles)))

    def _mark(self, mark: HaMark) -> None:
        if self.core is not None and self.active != "off":
            self._do(self.core.on_mark(mark, self._now()))

    # ------------------------------------------------------------ what the core wants
    def _do(self, outs) -> None:
        for out in outs or ():
            if isinstance(out, Command):
                if self.active == "control" and self.drive is not None and not self.is_paused():
                    self.drive.send(out)
                else:                                # the core does not do this; nothing may be switched if it ever does
                    log.error("a lamp was not switched: the room light is not in control (%s)", self.active)
            elif isinstance(out, Halt):
                if self.drive is not None:
                    self.drive.halt(out.role)
            elif isinstance(out, LogLine):
                self._log(out)
            elif isinstance(out, SaveState):
                self._save_wanted = True
        self._save_state()

    def _log(self, line: LogLine) -> None:
        self.store.append((line,))
        # when people are at home and go to bed is for the page, not for the app's log
        log.log(logging.INFO if line.kind in ("switch", "conflict", "problem") else logging.DEBUG, "%s%s", line.text, " (%s)" % line.why if line.why else "")

    def _state(self, core: RoomLight) -> dict:
        now = self._now()
        return {"schema": ROOM_STATE_SCHEMA, "saved_ms": now.wall, "core": core.export(now)}

    def _save_state(self) -> None:
        if not self._save_wanted or self.core is None or self.active == "off":
            return
        now = int(self.monotonic() * 1000)
        if self._saved_ms is None or now - self._saved_ms >= SAVE_MS:
            self._save_wanted, self._saved_ms = False, now
            self.store.put_state(lambda: self._state(self.core))

    # ------------------------------------------------------------ the page
    def _problems(self, mono: int) -> list:
        """[(id, text, why)] of what is found here; the core adds its own."""
        out = []
        if self.store.damaged:
            out.append(("file", "The settings of this page could not be read.", "The room light is off. Set it up again; the old file is kept beside it."))
        if self.unsaved:
            out.append(("unsaved", "The mode of the room light could not be written to the disk.", NOT_KEPT))
        if self.active == "off":
            return out
        if self.store.failed:
            out.append(("file", "The log or the state of the room light cannot be written.", "Is the disk full? The light itself goes on working."))
        if self.doc is None:
            out.append(("no_map", "There is no map yet.", "Draw your home first: the room light must know where the desk and the bed are."))
        if not self._ids:
            out.append(("no_lamps", "No lamp is chosen.", "Choose at least one lamp on this page."))
        if self._no_access():
            out.append(("no_access", "This app has no access to Home Assistant.", "It can neither see nor switch the lamps."))
        elif self._down_since is not None and mono - self._down_since >= HA_DOWN_MS:
            out.append(("ha_down", "Home Assistant does not answer.", "Nothing is switched until it does."))
        if self._uses and self.settings.mode == "control":
            zones = sorted({u["zone_name"] for u in self._uses})
            out.append(("lamp_in_lists", "A lamp of this page is also switched by the zone%s %s." % ("s" if len(zones) > 1 else "", ", ".join(zones)),
                        "Until it is removed there, this page only shows what it would do."))
        elif self._unsure:
            out.append(("lists_unknown", "It is not known yet whether a zone switches one of these lamps too.",
                        "A list of a zone is meant for a whole device or area, and Home Assistant has not said what belongs to it. Until it does, "
                        "this page only shows what it would do."))
        if self.doc is not None:
            have = {z["id"] for z in self.doc["zones"]}
            gone = [self._names.get(i, i) for i in (*self.settings.desk_zones, *self.settings.bed_zones) if i not in have]
            if self.settings.sources is not None and not set(self.settings.sources) <= {s["id"] for s in self.doc["sources"]}:
                out.append(("sensor_gone", "A sensor chosen for this room is no longer on the map.", "Choose the sensors of this room again."))
            if gone:
                out.append(("zone_gone", "The map has no zone %s any more." % ", ".join(gone), "Choose the places of the desk and the bed again."))
        return out

    def _note_problems(self, now: Now) -> None:
        have = {i: text for i, text, _ in self._problems(now.mono)}
        for pid, text in have.items():
            if pid not in self._told:
                self._log(LogLine(now.wall, "problem", text))
        for pid, text in self._told.items():
            if pid not in have:
                self._log(LogLine(now.wall, "problem", "No longer: " + text))
        self._told = have

    def _blank_view(self) -> None:
        """Before ``start``, and what is left when the core fails."""
        lamps = [LampView(r).json() for r in ROLES]
        self.view = {"ok": True, "rev": self.settings.rev, "mode": self.settings.mode, "active": self.active, "now": "The room light is off.",
                     "because": "", "place": "unknown", "sleeper": False, "quiet": False, "empty": False, "dark": None, "light_from": "none",
                     "light_why": "", "lux": None, "lamps": lamps, "problems": [], "log": []}

    def _make_view(self) -> None:
        now = self._now()
        v = self.core.view(now)
        words = {"off": ("The room light is off.", ""),
                 "waiting": ("The room light is waiting.", "Something is missing, see the list of problems."),
                 "paused": ("The room light is paused.", "The switch 'Zone actions' is off.")}.get(self.active, (v.now, v.because))
        own = self._problems(now.mono)
        have = {p[0] for p in own}
        problems = own + [p for p in v.problems if p[0] not in have] if self.active != "off" else own
        self.view = {"ok": True, "rev": self.settings.rev, "mode": self.settings.mode, "active": self.active, "now": words[0], "because": words[1],
                     "place": v.place, "sleeper": v.sleeper, "quiet": v.quiet, "empty": v.empty, "dark": v.dark, "light_from": v.light_from,
                     "light_why": v.light_why, "lux": v.lux, "lamps": [lamp.json() for lamp in v.lamps],
                     "problems": [{"id": i, "text": text, "why": why, "level": "warning"} for i, text, why in problems],
                     "log": self.store.tail(LOG_VIEW)}

    # ------------------------------------------------------------ changes, called through ``workercall``
    def settings_json(self) -> dict:
        return roomsettings.to_json(self.settings)

    def now_in_force(self) -> tuple:
        """(settings, uses of the lamps chosen now, the map)."""
        return self.settings_json(), list(self._uses), self.doc

    def apply(self, raw: dict, base_rev: int, uses: list) -> tuple:
        """(True, the new settings), or (False, those in force) when they, or the map, are others by now. OSError when they cannot be stored:
        nothing has changed then."""
        if self.core is None or base_rev != self.settings.rev:
            return False, self.settings_json()
        new, _ = roomsettings.validate(raw, self.doc)
        if new is None:
            return False, self.settings_json()
        return self._take(new, uses)

    def apply_mode(self, mode: str, base_rev: int, uses: list) -> tuple:
        """As ``apply``, but only the mode: also when a zone of the settings is gone from the map, so that "off" always works. "off", and "show" after
        "control", are in force also when they cannot be stored; ``unsaved`` says so."""
        if self.core is None or base_rev != self.settings.rev:
            return False, self.settings_json()
        return self._take(replace(self.settings, mode=mode), uses, mode == "off" or (mode == "show" and self.settings.mode == "control"))

    def _take(self, new: RoomSettings, uses: list, anyway: bool = False) -> tuple:
        new = replace(new, rev=self.settings.rev + 1)
        try:
            self.store.save_settings(roomsettings.to_json(new))
            self.unsaved = False
        except OSError as exc:
            if not anyway:
                raise
            log.error("room.json cannot be written: %s; the mode %s holds until the app restarts", exc.__class__.__name__, new.mode)
            self.unsaved = True
        self.settings = new
        self._look(uses)
        self._safe(self._refresh)
        return True, self.settings_json()

    def release(self, role: Optional[str]) -> None:
        if self.core is not None and self.active != "off":
            self._do(self.core.release(role, self._now()))
            self._make_view()

    def lamps_in_control(self) -> frozenset:
        """Any thread."""
        return self._control


__all__ = ["RoomLayer"]

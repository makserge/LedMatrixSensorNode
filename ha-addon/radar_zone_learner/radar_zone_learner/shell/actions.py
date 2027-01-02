"""Runs the saved lists of actions (part B). ``mapports.ActionsPort`` says how part A calls it (worker thread, returns at once); the
work is done on the threads ``rzl-actions-<n>``. Its only file is ``<data>/map/runtime.json``.

Only lists out of the document given to ``set_map`` are ever run. ``runtime.json`` holds no action, only which list of which zone was at
which step, with a fingerprint: a list that was changed meanwhile is not gone on with.

How it works. Every zone has at most one ``_Run`` for its events (and one started by hand). A run is waiting until ``at`` (monotonic
seconds): for its beginning (the leave delay), in a wait step or for another try. ``tick`` hands runs that are due to the pool, a pool
thread does steps until the next wait and puts the run back. Nothing of a zone overtakes a call of the same zone that is still going on.

``last`` of a zone is what its lists were last brought in line with. It becomes "enter" with the event and "leave" when the "left" list
begins, so a return within the leave delay finds "enter" there: the zone was never left as far as the actions go, and the "entered" list
runs again only if it did not run completely the first time. The same comparison is made with the first valid state after a restart, a
silence of the sensors or a brake of the flap guard.

A "left" list whose departure was seen goes on when the sensors fall silent afterwards: the light must not burn all night because the radar
was switched off a minute later. An "entered" list stands still meanwhile. A departure whose list has not begun is kept too, in ``left``
of the zone: over a restart of the app and over a brake of the flap guard. It begins when no sensor says anything for ``DARK_REST_S``; a
valid state is compared instead.

An "entered" list whose conditions do not hold stays (``held`` says why) and asks again every ``HOLD_S`` while somebody is there: it gets
dark, and the lamp comes on. It runs once; a lamp that is switched off by hand afterwards stays off until the next time somebody enters.

Somebody who comes back within the leave delay finds the lamps on, as a rule. They are asked all the same: the steps of the "entered" list
that switch on a lamp which is off now run again (``back``), under the conditions of the list; nothing is sent when all of them are on.

The pause (the switch 'Zone actions') stops every list; the rest of one that had begun is dropped for good, a leave delay goes on after it.
"""
from __future__ import annotations

import ast
import collections
import hashlib
import json
import logging
import queue
import re
import threading
from functools import partial
from pathlib import Path
from typing import Optional

from ..core import actionmodel as M
from ..core.mapports import NullActions
from ..core.maptypes import LogEntry
from .haapi import HaError
from .persistence import atomic_write

log = logging.getLogger("radar_zone_learner.actions")

RUNTIME_FILE = "runtime.json"
THREADS = 4
START_LIMIT_S = {"enter": 20, "leave": 12 * 3600}  # a list that cannot begin within this time after it was due is dropped
LEAVE_TELL_S, LEAVE_SLOW_S = 600, 300             # a "left" list without an answer: told after, then tried every
AGAIN_S = (60, 300)                               # what Home Assistant did not know (it is still starting) is tried again by a "left" list
BACK = "back within the leave delay, nothing to do"
HOLD_S = 10                                       # an "entered" list whose conditions did not hold asks again after this
STEP_RETRIES = 2
RETRY_S = 2
FLAP_RUNS, FLAP_WINDOW_S, FLAP_PAUSE_S = 60, 3600, 600    # 30 visits an hour: a kitchen has 20
RESUME_LATE_S = 600                               # the rest of an "entered" list that is overdue by more is dropped after a restart or a silence
SUN_EVERY_S, SUN_OLD_S = 300, 3600                     # how often the sun is asked for, and how long an answer counts
DARK_REST_S = 120                                 # after a restart or a brake: a "left" list does not wait longer for a sensor
LEFT_WAIT_MAX_S = 3600                            # a leave delay read from the file is no longer than this, whatever the clock did
KEEP_DONE_S = 120                                 # a finished run stays in ``view`` this long, for the page
ACTIVITY_MAX = 60
MAX_RENDERED = 16 * 1024
WORD = {"enter": "entered", "leave": "left"}
_NUMBER = re.compile(r"^[+-]?(?!0\d)\d+(?:\.\d+)?\Z", re.A)


class CannotTest(Exception):
    """``text`` is English and fit for the page. ``code``: "unknown_zone", "empty", "running"."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code
        self.text = text


def _native(text: str) -> object:
    """The result of a template as Home Assistant's own scripts take it: a number, list or word like True is that, the rest is text."""
    t = text.strip()
    if _NUMBER.match(t) or (t[:1] in "[{" and t) or t in ("True", "False", "None"):
        try:
            value = ast.literal_eval(t)
            json.dumps(value, allow_nan=False)
            return value
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            pass
    return text


def _fingerprint(steps: list) -> str:
    return hashlib.sha256(json.dumps(steps, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _lamps(steps: list) -> dict:
    """step number -> the lamps, sockets and fans it switches on."""
    out = {}
    for k, s in enumerate(steps):
        if s.get("action") in ("light.turn_on", "switch.turn_on", "fan.turn_on"):
            ids = (s.get("target") or {}).get("entity_id") or []
            ids = [ids] if isinstance(ids, str) else ids
            if ids:
                out[k] = list(ids)
    return out


def _indexes(v: object, n: int) -> bool:
    return isinstance(v, list) and all(type(k) is int and 0 <= k < n for k in v)


class _Run:
    def __init__(self, rid: str, zone: "_Zone", event: str, at: float, at_ms: int, people: int, test: bool = False) -> None:
        part = zone.doc[event]
        self.id = rid
        self.zone = zone
        self.event = event
        self.steps = part["steps"]
        self.conditions = part["conditions"]
        self.people = people
        self.test = test
        self.state = "waiting"                    # -> running -> ok | failed | cancelled | skipped
        self.begun = False                        # the conditions held and the list was begun
        self.busy = False                         # handed to the pool
        self.at = at                              # monotonic; when it goes on
        self.at_ms = at_ms
        self.limit = at + START_LIMIT_S[event]
        self.tries = 0
        self.i = 0
        self.was: Optional[str] = None            # ``last`` of the zone before this list began
        self.before: Optional[str] = None         # "entered": ``last`` before the event
        self.held = ""                            # "entered": why the conditions did not hold, the last time they were asked
        self.night = False                        # "entered": the night lamps instead of the list
        self.back = False                         # "entered": back within the leave delay, only for lamps that are off
        self.told = False                         # the page knows that Home Assistant does not answer
        self.unknown: set = set()                 # steps Home Assistant did not know
        self.only: Optional[set] = None           # another try: these steps and no others
        self.round = 0
        self.marks = [["waiting", ""] for _ in self.steps]
        self.texts = [""] * len(self.steps)
        self.started_ms = at_ms
        self.done_at: Optional[float] = None

    def take(self, steps: list) -> None:
        """Other steps, before it begins."""
        self.steps, self.marks, self.texts = steps, [["waiting", ""] for _ in steps], [""] * len(steps)

    @property
    def over(self) -> bool:
        return self.state not in ("waiting", "running")

    @property
    def in_wait(self) -> bool:
        """In a wait step (not before it)."""
        return self.begun and self.i < len(self.steps) and "delay_s" in self.steps[self.i] and self.marks[self.i][0] == "running"

    @property
    def in_call(self) -> bool:
        return (self.begun and self.busy and self.state == "running" and self.i < len(self.steps) and not self.in_wait
                and self.marks[self.i][0] == "running")

    def rest(self, now_ms: int) -> Optional[dict]:
        """For ``runtime.json``. A call that is going on counts as done: after a crash it is not made twice."""
        i = self.i + 1 if self.in_call else self.i
        only = None if self.only is None else sorted(k for k in self.only if k >= i)
        out = {"event": self.event, "fp": _fingerprint(self.steps)}
        if i >= len(self.steps) or only == []:                 # at its end; what Home Assistant did not know is still to be tried again
            if self.event != "leave" or not self.unknown or self.round >= len(AGAIN_S):
                return None
            return {**out, "i": min(self.unknown), "wait": False, "at_ms": now_ms + 1000 * AGAIN_S[self.round],
                    "only": sorted(self.unknown), "round": self.round + 1, "unknown": []}
        later = self.in_wait or (only is not None and self.state == "waiting")
        return {**out, "i": i, "wait": self.in_wait, "at_ms": self.at_ms if later else now_ms, "only": only, "round": self.round,
                "unknown": sorted(self.unknown)}

    def json(self) -> dict:
        held = self.held if not self.begun and not self.over else ""
        return {"id": self.id, "zone": self.zone.id, "event": self.event, "state": self.state, "test": self.test,
                "started_ms": self.started_ms, "resume_ms": self.at_ms if self.state == "waiting" and not held else None,
                "held": held,
                "steps": [{"text": t, "state": s, "error": e} for t, (s, e) in zip(self.texts, self.marks)]}


class _Zone:
    def __init__(self, doc: dict) -> None:
        self.doc = doc
        self.last: Optional[str] = None
        self.complete = False                     # the "entered" list of the present stay ran to its end without an error
        self.lit = False                          # the present stay has the night lamps
        self.run: Optional[_Run] = None
        self.busy: Optional[_Run] = None          # in the pool now; perhaps a cancelled one whose call is still going on
        self.hand: Optional[_Run] = None
        self.owed: object = False                 # somebody was there before, and the new "entered" list could not begin; a text: it was ``held``
        self.held_leave: Optional[tuple] = None   # (at, at_ms, people) of a leave delay that the pause interrupted
        self.left: Optional[dict] = None          # {"at_ms", "people"}: a departure whose list could not begin before a restart or a brake
        self.sync = True                          # compare the next valid state with ``last``
        self.valid = False
        self.dark: Optional[float] = None         # monotonic, since when nobody watches
        self.dark_done = False
        self.rest: Optional[dict] = None          # of the last start: ``_Run.rest``
        self.starts: collections.deque = collections.deque()
        self.brake: Optional[float] = None
        self.last_text = ""
        self.trouble: dict = {}                   # event -> problem

    @property
    def id(self) -> str:
        return self.doc["id"]

    @property
    def name(self) -> str:
        return self.doc["name"]

    @property
    def night(self) -> Optional[dict]:
        return self.doc.get("night")

    def enter_steps(self) -> list:
        """What the present stay switched on."""
        return [M.night_step(x) for x in self.night["lamps"]] if self.lit and self.night else self.doc["enter"]["steps"]

    def lists(self) -> tuple:
        return tuple((self.doc[e]["steps"], self.doc[e]["conditions"]) for e in ("enter", "leave"))


class ActionRunner(NullActions):
    def __init__(self, api, time_model, data_dir: Path, *, clock_ms, monotonic, threads: int = THREADS) -> None:
        self.api = api
        self.time_model = time_model
        self.data_dir = Path(data_dir)
        self.clock_ms = clock_ms
        self.monotonic = monotonic
        self.threads = threads                     # 0: ``run_jobs`` does the work (tests)
        self.allow_system = False                  # set by ``ActionsApi`` from the options; checked again before every call
        self._lock = threading.RLock()             # everything below; never held during a call or while a file is written
        self._io = threading.Lock()
        self._lamps_io = threading.Lock()          # one zone after the other gives its night lamps back
        self._jobs: queue.Queue = queue.Queue()
        self._zones: dict = {}
        self._doc_seen = False
        self._done: collections.deque = collections.deque(maxlen=20)
        self._activity: collections.deque = collections.deque(maxlen=ACTIVITY_MAX)
        self._stopping = False
        self._started = False
        self._save_queued = False
        self._write_failed = False
        self._written = b""
        old = self._load()
        self._paused = old.get("paused") is True
        self._seq = old["seq"] if isinstance(old.get("seq"), int) and not isinstance(old.get("seq"), bool) else 0
        self._sun: Optional[tuple] = None                      # (monotonic s, state of sun.sun)
        self._sun_next = float("-inf")
        self._old = old["zones"] if isinstance(old.get("zones"), dict) else {}

    # ------------------------------------------------------------ runtime.json
    def _load(self) -> dict:
        try:
            data = json.loads((self.data_dir / "map" / RUNTIME_FILE).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError):
            log.warning("%s cannot be read: the present state of every zone is taken as it is", RUNTIME_FILE)
            return {}
        return data if isinstance(data, dict) else {}

    def _snapshot(self) -> bytes:
        zones = {} if self._doc_seen else self._old          # no map came in force (the stored one was refused): what was read stays
        for z in self._zones.values():
            rec = {"last": z.last, "complete": z.complete}
            r = z.run
            if r is not None and r.begun and not r.over:
                rec["rest"] = None if r.night else r.rest(self.clock_ms())       # the night lamps have no waits
                if rec["rest"] is None and r.event == "enter":
                    rec["complete"] = all(m[0] != "failed" for m in r.marks)
            else:
                rec["rest"] = z.rest
            if r is not None and not r.over and not r.begun and r.event == "leave":
                rec["left"] = {"at_ms": r.at_ms, "people": r.people}
            elif z.held_leave is not None:
                rec["left"] = {"at_ms": z.held_leave[1], "people": z.held_leave[2]}
            elif z.left is not None:
                rec["left"] = z.left
            if z.owed or (r is not None and not r.over and not r.begun and r.event == "enter" and not r.back):
                rec["owed"] = True                              # an "entered" list that is still to begin
                if isinstance(z.owed, str) or (r is not None and not r.over and r.held):
                    rec["held"] = True
            if z.lit:
                rec["night"] = True
            zones[z.id] = rec
        return json.dumps({"schema": 1, "paused": self._paused, "seq": self._seq, "zones": zones}, separators=(",", ":")).encode("utf-8")

    def _save(self, last: bool = False) -> None:
        with self._io:
            with self._lock:
                self._save_queued = False
                if self._stopping and not last:
                    return
                data = self._snapshot()
            if data == self._written:
                return
            try:
                (self.data_dir / "map").mkdir(parents=True, exist_ok=True)
                atomic_write(self.data_dir / "map" / RUNTIME_FILE, data)
                self._write_failed, self._written = False, data
            except OSError as exc:
                if not self._write_failed:
                    log.warning("%s cannot be written: %s", RUNTIME_FILE, exc.__class__.__name__)
                self._write_failed = True

    def _changed(self) -> None:
        if not self._save_queued and not self._stopping:
            self._save_queued = True
            self._jobs.put(self._save)

    # ------------------------------------------------------------ threads
    def start(self) -> None:
        with self._lock:
            if self._started or self._stopping:
                return
            self._started = True
        self._jobs.put(self._warm)
        for n in range(self.threads):
            threading.Thread(target=self._loop, name=f"rzl-actions-{n + 1}", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
            seen = self._doc_seen
        for _ in range(self.threads):
            self._jobs.put(None)
        if seen or (self.data_dir / "map" / RUNTIME_FILE).exists():
            self._save(last=True)

    def _loop(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            try:
                job()
            except Exception:
                log.exception("error in the actions")

    def run_jobs(self) -> None:
        """Does everything that is queued on the calling thread (``threads=0``)."""
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            if job is not None:
                job()

    def _warm(self) -> None:
        """The names for the texts."""
        with self._lock:
            wanted = any(s for z in self._zones.values() for s, _ in z.lists())
        if wanted and self.api.available:
            try:
                self.api.catalog()
            except HaError as exc:
                log.warning("the list of actions cannot be read yet: %s", exc.text)

    # ------------------------------------------------------------ log
    def _next(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}{self._seq}"

    def _say(self, z: _Zone, text: str, why: str = "", level: str = "info") -> None:
        self._activity.append(LogEntry(self._next("b"), self.clock_ms(), "run", f"{z.name}: {text}", why, z.id, None, level))

    # ------------------------------------------------------------ worker: the document
    def set_map(self, doc: Optional[dict], now_ms: int) -> None:
        with self._lock:
            if doc is None and not self._doc_seen:
                return
            first, self._doc_seen = not self._doc_seen, True
            new = {}
            for zdoc in (doc or {}).get("zones", ()):
                z = self._zones.get(zdoc["id"])
                if z is None:
                    z = _Zone(zdoc)
                    if first:
                        self._restore(z, self._old.get(z.id))
                else:
                    before, night, z.doc = z.lists(), z.night, zdoc
                    if z.night != night:                      # the present stay ends with what it began with
                        self._night_changed(z, night)
                    changed = [e for e, was, now in zip(("enter", "leave"), before, z.lists()) if was != now]
                    if changed:
                        self._lists_changed(z, changed)
                        if "enter" in changed:
                            z.complete = False
                new[z.id] = z
            for zid, z in self._zones.items():
                if zid not in new:
                    self._cancel(z.run)
                    self._cancel(z.hand)
            self._zones = new
            self._old = {}
            self._changed()

    def _restore(self, z: _Zone, rec: object) -> None:
        if not isinstance(rec, dict) or rec.get("last") not in ("enter", "leave"):
            return
        z.last = rec["last"]
        z.complete = rec.get("complete") is True
        z.lit = z.last == "enter" and rec.get("night") is True and z.night is not None
        z.owed = z.last == "enter" and rec.get("owed") is True and ("The app was started again." if rec.get("held") is True else True)
        rest = rec.get("rest")
        if (isinstance(rest, dict) and rest.get("event") == z.last and type(rest.get("i")) is int and type(rest.get("at_ms")) is int and type(rest.get("wait")) is bool
                and 0 <= rest["i"] < len(z.doc[z.last]["steps"]) and rest.get("fp") == _fingerprint(z.doc[z.last]["steps"])):
            n = len(z.doc[z.last]["steps"])
            only, unknown, rnd = rest.get("only"), rest.get("unknown", []), rest.get("round", 0)
            if ((only is None or (_indexes(only, n) and only)) and _indexes(unknown, n) and type(rnd) is int and 0 <= rnd <= len(AGAIN_S)):
                z.rest = {**rest, "only": only, "unknown": unknown, "round": rnd}
        left = rec.get("left")
        if z.last == "enter" and isinstance(left, dict) and type(left.get("at_ms")) is int and type(left.get("people")) is int:
            z.left = {"at_ms": left["at_ms"], "people": left["people"]}

    def _lists_changed(self, z: _Zone, events: list) -> None:
        """What belongs to a changed list goes; the list of the other event goes on."""
        r = z.run
        if z.rest is not None and z.rest["event"] in events:
            z.rest = None
        for event in events:
            z.trouble.pop(event, None)
        if z.hand is not None and z.hand.event in events:
            self._cancel(z.hand)
        if r is None or r.over or r.event not in events:
            return
        self._cancel(r)
        if r.held and not r.begun:                        # somebody is there, and the new list has not been asked yet
            self._new_run(z, "enter", self.monotonic(), self.clock_ms(), r.people).before = r.before
            self._hold(z.run, r.held)
        if r.event == "leave" and not r.begun:            # still in the leave delay: the new list takes its place
            self._new_run(z, "leave", r.at, r.at_ms, r.people)

    # ------------------------------------------------------------ worker: events and time
    def on_events(self, events, now_ms: int) -> None:
        with self._lock:
            mono = self.monotonic()
            for ev in events:
                z = self._zones.get(ev.zone)
                if z is None:
                    continue
                z.valid, z.sync, z.dark, z.dark_done, z.rest, z.held_leave, z.left = True, False, None, False, None, None, None
                due = mono + max(0, ev.due_ms - now_ms) / 1000.0
                self._entered(z, due, ev.due_ms, ev.people) if ev.kind == "enter" else self._left(z, due, ev.due_ms, ev.people)
            self._pump(mono)
            self._changed()

    def _entered(self, z: _Zone, due: float, due_ms: int, people: int) -> None:
        r = z.run if z.run is not None and not z.run.over else None
        if r is not None and r.event == "enter":
            return
        if z.brake is not None:                               # ``last`` stays: compared after the brake
            return
        back = z.last == "enter" and z.complete and not self._paused
        if r is not None:
            self._cancel(r)
        z.owed = False
        if back:
            if _lamps(z.enter_steps()):
                r = self._new_run(z, "enter", due, due_ms, people)
                r.before, r.back = "enter", True
            elif any(z.doc[e]["steps"] for e in ("enter", "leave")):
                self._say(z, BACK)
            return
        before, z.last, z.complete = z.last, "enter", False
        if not self._paused:
            self._new_run(z, "enter", due, due_ms, people).before = before

    @staticmethod
    def _not_entered(r: _Run) -> None:
        """The "entered" list could not begin. If an earlier one ran and its "left" list did not, that one is still to come."""
        z = r.zone
        if r.back:                                            # its list did run; only a lamp was to be looked at
            return
        if r.held:                                            # the visit counted, only the list is still to come
            z.owed = r.held
            return
        z.owed = r.before == "enter"
        z.last = "enter" if z.owed else "leave"

    @staticmethod
    def _hold(r: _Run, why: str) -> None:
        """An "entered" list that waits as long as somebody is there."""
        r.held, r.limit, r.tries = why, float("inf"), 0

    def _left(self, z: _Zone, due: float, due_ms: int, people: int) -> None:
        r = z.run if z.run is not None and not z.run.over else None
        if r is not None and r.event == "leave":
            return
        if r is not None:
            self._cancel(r)
        if self._paused:
            z.last = "leave"
        elif z.brake is None:
            self._new_run(z, "leave", due, due_ms, people)
        else:
            z.left = {"at_ms": due_ms, "people": people}      # the sensor may be silent when the brake ends

    def _new_run(self, z: _Zone, event: str, at: float, at_ms: int, people: int) -> _Run:
        z.left = None
        z.run = _Run(self._next("r"), z, event, at, at_ms, people)
        z.run.started_ms = self.clock_ms()
        self._name(z.run)
        return z.run

    def _name(self, r: _Run) -> None:
        cat = M.index(self.api.known())
        r.texts = [M.describe_step(s, cat) for s in r.steps]

    def _cancel(self, r: Optional[_Run]) -> None:
        if r is None or r.over:
            return
        sent = r.in_call                                      # its end is still written into the mark
        r.state = "cancelled"
        if r.told:
            r.zone.trouble.pop(r.event, None)
        r.done_at = self.monotonic()
        left = [k for k in range(len(r.steps)) if r.marks[k][0] == "waiting" or (r.marks[k][0] == "running" and not (sent and k == r.i))]
        for k in left:
            r.marks[k][0] = "skipped"
        if r.steps and (r.begun or r.test):
            self._done.append(r)
            self._ran(r)
            if left and r.only is None:
                self._say(r.zone, f"{WORD[r.event]}, the list was stopped before its end", "Not run: " + ", ".join(r.texts[k] for k in left))

    def _ran(self, r: _Run) -> None:
        good = [s for s, m in zip(r.steps, r.marks) if "action" in s and m[0] == "ok"]
        if good:
            cat = M.index(self.api.known())
            r.zone.last_text = f"Ran at {self._hhmm()}: {', '.join(M.short_step(s, cat) for s in good)}."

    def tick(self, now_ms: int, zones) -> None:
        with self._lock:
            mono = self.monotonic()
            for z in self._zones.values():
                now = zones.get(z.id)
                if now is None:
                    continue
                if z.brake is not None and mono >= z.brake:
                    z.brake = None
                    z.starts.clear()
                    z.sync = True
                if not now.valid:
                    self._no_view(z, mono, now)
                    continue
                z.valid, z.dark, z.dark_done = True, None, False
                if z.brake is not None and z.last == "enter" and not self._paused:         # what is seen last counts if the sensor falls silent
                    left = None if now.occupied else z.left or {"at_ms": now_ms + 1000 * now.delay_s, "people": 0}
                    if left != z.left:
                        z.left = left
                        self._changed()
                if z.sync and z.brake is None:
                    z.sync = False
                    self._reconcile(z, "enter" if now.occupied else "leave", mono, now_ms, now)
                    self._changed()
            while self._done and mono - self._done[0].done_at > KEEP_DONE_S:
                self._done.popleft()
            self._pump(mono)

    def _no_view(self, z: _Zone, mono: float, now) -> None:
        if z.dark is None:
            z.dark = mono
            z.valid, z.sync = False, True
            if z.run is not None and z.run.event == "enter" and not z.run.begun and not z.run.over:
                self._cancel(z.run)                              # asked again when the sensor is back
                self._not_entered(z.run)
        leaving = z.run is not None and not z.run.over and z.run.event == "leave"
        if not leaving and z.rest is not None and z.rest["event"] == "leave" and not self._paused and mono - z.dark >= DARK_REST_S:
            self._resume(z, "leave", mono, self.clock_ms(), 0)
            leaving = True
        if not leaving and z.left is not None and z.last == "enter" and not self._paused and z.brake is None and mono - z.dark >= DARK_REST_S:
            left, z.left, now_ms = z.left, None, self.clock_ms()
            wait = (left["at_ms"] - now_ms) / 1000.0
            if -wait <= START_LIMIT_S["leave"]:                  # else only the next valid state decides
                wait = min(max(0.0, wait), LEFT_WAIT_MAX_S)
                self._new_run(z, "leave", mono + wait, now_ms + int(1000 * wait), left["people"])
                leaving = True
            self._changed()
        loss = z.doc["on_sensor_loss"]
        if (not leaving and loss["mode"] == "run_leave" and z.last == "enter" and not z.dark_done and not self._paused and z.brake is None
                and mono - z.dark >= 60 * loss["after_min"]):
            z.dark_done = True
            self._cancel(z.run)
            self._say(z, f"no sensor for {loss['after_min']} min, the 'left' list runs", now.why, "warning")
            self._new_run(z, "leave", mono, self.clock_ms(), 0)

    def _resume(self, z: _Zone, state: str, mono: float, now_ms: int, people: int) -> None:
        """The waits of the last start go on."""
        rest, z.rest = z.rest, None
        late = (now_ms - rest["at_ms"]) / 1000.0
        if state == "enter" and late > RESUME_LATE_S:
            self._say(z, "entered, the rest of the list is too old and was dropped")
            return
        r = self._new_run(z, state, mono + max(0.0, -late), max(now_ms, rest["at_ms"]), people)
        r.begun, r.i = True, rest["i"]
        r.was = "enter" if state == "leave" else None
        r.round, r.unknown = rest["round"], set(rest["unknown"])
        for k in range(r.i):
            r.marks[k][0] = "ok"
        for k in r.unknown:
            r.marks[k] = ["failed", "Home Assistant did not know it."]
        if rest["only"] is not None:
            r.only = set(rest["only"])
            for k, m in enumerate(r.marks):
                if k not in r.only and k not in r.unknown:
                    m[0] = "skipped"
        if rest["wait"] and "delay_s" in r.steps[r.i]:
            r.marks[r.i][0] = "running"

    def _reconcile(self, z: _Zone, state: str, mono: float, now_ms: int, now) -> None:
        """The first valid state after a start, a silence or a brake."""
        r = z.run if z.run is not None and not z.run.over else None
        rest, owed, z.owed = z.rest, z.owed, False
        left, z.left = z.left, None
        if left is not None and not z.complete and rest is None and z.doc["enter"]["conditions"]:
            owed = owed or "The app was started again."          # back within the leave delay, over a restart: it may have been waiting
        if self._paused and left is not None and z.held_leave is None:         # left before a restart in the pause: goes on after it
            z.held_leave = (mono + min(max(0.0, (left["at_ms"] - now_ms) / 1000.0), LEFT_WAIT_MAX_S), left["at_ms"], left["people"])
        if self._paused or z.last is None:
            z.rest = None
            if z.held_leave is None or state == "enter":
                z.last, z.held_leave = state, None
            return
        if z.last == state:
            if r is None and rest is not None:
                self._resume(z, state, mono, now_ms, now.people)
            elif r is not None and r.event != state:             # a leave delay went on in the silence, and somebody is there
                self._cancel(r)
                if not z.complete:
                    self._new_run(z, "enter", mono, now_ms, now.people).before = "enter"
            elif r is not None and state == "enter" and r.begun and mono - r.at > RESUME_LATE_S:
                self._cancel(r)
                self._say(z, "entered, the rest of the list is too old and was dropped")
            elif r is None and owed and state == "enter":
                self._new_run(z, "enter", mono, now_ms, now.people).before = "enter"
                if isinstance(owed, str):
                    self._hold(z.run, owed)
            return
        z.rest = None
        if r is not None and r.event == state:                   # the leave delay that went on in the silence
            return
        self._cancel(r)
        if state == "enter":
            z.last, z.complete = "enter", False
            self._new_run(z, "enter", mono, now_ms, now.people).before = "leave"
        else:
            self._new_run(z, "leave", mono + now.delay_s, now_ms + 1000 * now.delay_s, 0)

    def _pump(self, mono: float) -> None:
        """Everything that is due goes to the pool."""
        if self._stopping:
            return
        for z in self._zones.values():
            for r in (z.run, z.hand):
                if r is None or r.over or z.busy is not None or r.at > mono or not (z.valid or r.event == "leave" or r.test):
                    continue
                z.busy = r
                r.busy = True
                r.state = "running"
                self._jobs.put(partial(self._work, r))

    # ------------------------------------------------------------ pool: one run until its next wait
    def _work(self, r: _Run) -> None:
        z = r.zone
        try:
            if r.begun or self._begin(r):
                while self._step(r):
                    pass
        except Exception:
            log.exception("error in a list of actions")
            with self._lock:
                self._finish(r, "failed", "an error in this app")
        finally:
            with self._lock:
                r.busy = False
                z.busy = None
                self._pump(self.monotonic())                    # what waited for this call
                self._changed()

    def _again(self, r: _Run, secs: float) -> None:
        r.state = "waiting"
        r.at = self.monotonic() + secs
        r.at_ms = self.clock_ms() + int(secs * 1000)

    def _drop(self, r: _Run, why: str) -> None:
        if r.begun and r.i < len(r.steps):
            r.marks[r.i][:] = ["failed", why]
        if r.event == "leave" and not r.test:
            r.zone.last = "leave"
        self._finish(r, "failed", why)

    def _begin(self, r: _Run) -> bool:
        """The conditions and the flap guard. False: not now, or not at all."""
        z = r.zone
        with self._lock:
            if r.over or self._stopping:
                return False
        if not r.test and r.event == "enter" and not self._at_night(r):
            return False
        if not r.test and r.event == "leave" and z.lit and not self._night_off(r):
            return False
        with self._lock:
            if r.over or self._stopping:
                return False
            if not r.steps and not (r.night and r.conditions):   # a zone that is only a sensor, or its night lamps are on for another zone
                z.lit = r.night or (z.lit and r.back)
                r.begun = True
                if r.event == "leave":
                    z.last = "leave"
                else:
                    z.complete = True
                    if r.night and not r.back:
                        self._say(z, "entered, the night light is on already")
                r.state = "ok"
                return False
            if not r.test and self.monotonic() > r.limit:
                self._drop(r, "The list could not begin in time.")
                return False
        if r.back and not self._lamps_off(r):
            return False
        if not r.test and r.conditions:
            ids = [c["entity_id"] for c in r.conditions if c["type"] == "state"]
            try:
                states = self.api.states(ids) if ids else {}
            except HaError as exc:
                self._unanswered(r, exc)
                return False
            lt = self.time_model.local(self.clock_ms())
            ok, why = M.conditions_hold(r.conditions, lt.sec_of_day // 60, states)
        else:
            ok, why = True, ""
        with self._lock:
            if r.over or self._stopping:
                return False
            if not ok and r.event == "enter":
                if not r.held:
                    self._say(z, "entered, the actions wait for their conditions", why)
                z.trouble.pop(r.event, None)
                self._hold(r, why)
                self._again(r, HOLD_S)
                return False
            if not ok:
                z.last = "leave"
                r.state, r.done_at = "skipped", self.monotonic()
                for m in r.marks:
                    m[0] = "skipped"
                z.trouble.pop(r.event, None)
                self._done.append(r)
                self._say(z, f"{WORD[r.event]}, the actions did not run", why)
                return False
            if not r.test and not self._flap_ok(r):
                return False
            r.begun, r.was = True, z.last
            if r.event == "enter" and not r.test:
                z.lit = r.night
            r.started_ms = self.clock_ms()
            if r.event == "leave" and not r.test:
                z.last = "leave"
            self._name(r)
            self._changed()
        return True

    def at_night(self, zone: str) -> bool:
        """Worker: the hours of the night light of that zone. The sun is read on a thread; until it is known the night ends at 7:00."""
        with self._lock:
            z = self._zones.get(zone)
            if z is None or z.night is None:
                return False
            minute, mono = self.time_model.local(self.clock_ms()).sec_of_day // 60, self.monotonic()
            if M.asks_sun(z.night, minute) and mono >= self._sun_next:
                self._sun_next = mono + SUN_EVERY_S
                self._jobs.put(self._read_sun)
            return M.is_night(z.night, minute, self._sun[1] if self._sun is not None and mono - self._sun[0] < SUN_OLD_S else None)

    def _read_sun(self) -> None:
        try:
            self._sun = (self.monotonic(), self.api.states(["sun.sun"]).get("sun.sun"))
        except HaError:
            pass                                                  # asked again soon; the last answer holds for a while

    def _unanswered(self, r: _Run, exc: HaError) -> None:
        """Home Assistant did not answer a question before the list began."""
        with self._lock:
            if r.over:
                pass
            elif r.held:
                r.held = exc.text
                self._again(r, HOLD_S)
            else:
                self._no_answer(r, exc)

    # ------------------------------------------------------------ night light
    def _at_night(self, r: _Run) -> bool:
        """An "entered" list that is about to begin: the night lamps or the list? False: no answer."""
        z, night = r.zone, r.zone.night
        if night is None:
            if r.night:                                          # it was taken away while the list waited
                r.night = False
                r.take(z.doc["enter"]["steps"])
                self._name(r)
            return True
        minute, kept = self.time_model.local(self.clock_ms()).sec_of_day // 60, r.back
        try:
            dark = M.is_night(night, minute, self.api.states(["sun.sun"]).get("sun.sun") if M.asks_sun(night, minute) else None)
            if r.back and dark != z.lit:                         # a lamp they still have stays; when all are off it is as if they came in now
                ids = sorted({e for ids in _lamps(z.enter_steps()).values() for e in ids})
                kept = "on" in self.api.states(ids).values()
        except HaError as exc:
            self._unanswered(r, exc)
            return False
        with self._lock:
            if r.over:
                return False
            if kept:
                dark = z.lit
            elif r.back:
                r.back, r.before, z.complete = False, "enter", False
            if dark:                                             # a lamp that is on for another zone, as bright or brighter, stays as it is
                lamps = [x for x in night["lamps"] if self._level(x["entity_id"], z) < (x.get("brightness_pct") or 100)]
                r.take([M.night_step(x) for x in lamps])
            elif r.night:
                r.take(z.doc["enter"]["steps"])
            r.night = dark
            self._name(r)
        return True

    def _level(self, eid: str, but: _Zone) -> int:
        """How bright another zone with somebody in it wants this night lamp, 0: none does."""
        return max([x.get("brightness_pct") or 100 for z in self._zones.values() if z is not but and z.lit and z.night and z.last == "enter"
                    for x in z.night["lamps"] if x["entity_id"] == eid], default=0)

    def _night_off(self, r: _Run) -> bool:
        """Everyone has left: the night lamps go off, or as dark as another zone wants them. False: no answer, asked again."""
        z = r.zone
        with self._lamps_io:
            with self._lock:
                if r.over or z.night is None:
                    return not r.over
                steps = []
                for x in z.night["lamps"]:
                    level = self._level(x["entity_id"], z)
                    if not level:
                        steps.append(M.night_step(x, False))
                    elif level < (x.get("brightness_pct") or 100):
                        steps.append(M.night_step(x, True, level))
                cat = M.index(self.api.known())
            failed = []
            for s in steps:
                try:
                    self.api.call(s["action"], s["target"], s["data"])
                except HaError as exc:
                    if exc.kind == "unreachable":
                        self._unanswered(r, exc)
                        return False
                    failed.append(f"{M.describe_step(s, cat)}: {exc.text}")
            with self._lock:
                z.lit, r.tries = False, 0
                if r.told:
                    r.told = False
                    z.trouble.pop(r.event, None)
                what = ", ".join(M.short_step(s, cat) for s in steps)
                if failed:
                    self._say(z, "left, the night light could not be switched", "; ".join(failed), "warning")
                elif steps:
                    self._say(z, "left, the night light", what + ".")
                    z.last_text = f"Ran at {self._hhmm()}: {what}."
                else:
                    self._say(z, "left, the night light stays on for another zone")
                self._changed()
        return True

    def _night_changed(self, z: _Zone, old: Optional[dict]) -> None:
        """Lamps that were taken out of the night light while they are on go off now: nobody would do it later."""
        if not z.lit:
            return
        gone = [x for x in (old or {}).get("lamps", ()) if x["entity_id"] not in [y["entity_id"] for y in (z.night or {}).get("lamps", ())]]
        z.lit = z.night is not None
        for x in gone:
            if not self._level(x["entity_id"], z):
                self._jobs.put(partial(self._quiet_off, M.night_step(x, False)))

    def _quiet_off(self, step: dict) -> None:
        try:
            self.api.call(step["action"], step["target"], step["data"])
        except HaError as exc:
            log.warning("a lamp that left the night light could not be switched off: %s", exc.text)

    def _lamps_off(self, r: _Run) -> bool:
        """Back within the leave delay: is a lamp off that the list switches on? Only such steps run."""
        lamps = _lamps(r.steps)
        try:
            states = self.api.states(sorted({e for ids in lamps.values() for e in ids}))
        except HaError:
            states = {}                                          # no answer: as if they were on
        with self._lock:
            if r.over or self._stopping:
                return False
            r.only = {k for k, ids in lamps.items() if any(states.get(e) == "off" for e in ids)}
            if r.only:
                return True
            self._say(r.zone, BACK)
            r.state, r.done_at = "skipped", self.monotonic()
            return False

    def _no_answer(self, r: _Run, exc: HaError) -> None:
        """Home Assistant had no answer: to the first question of a list or, in a "left" list, to any step."""
        wait = min(30.0, RETRY_S * 2.0 ** min(r.tries, 10))
        if exc.kind == "unreachable" and not r.test and self.monotonic() + wait <= r.limit:
            r.tries += 1
            if r.event == "leave" and self.monotonic() + wait > r.limit - START_LIMIT_S["leave"] + LEAVE_TELL_S:
                wait = LEAVE_SLOW_S                              # the zone is still empty: a light must not stay on for good
                if not r.told:
                    r.told = True
                    text = f"left, the actions wait for Home Assistant, tried again every {LEAVE_SLOW_S // 60} min"
                    self._say(r.zone, text, exc.text, "warning")
                    self._trouble(r, text, exc.text)
            self._again(r, wait)
        else:
            self._drop(r, exc.text)

    @staticmethod
    def _trouble(r: _Run, text: str, why: str) -> None:
        z = r.zone
        z.trouble[r.event] = {"id": f"run-{z.id}-{r.event}", "text": f"{z.name}: {text}", "why": why, "zone": z.id, "source": None,
                              "level": "warning"}

    def _flap_ok(self, r: _Run) -> bool:
        z, mono = r.zone, self.monotonic()
        while z.starts and mono - z.starts[0] >= FLAP_WINDOW_S:
            z.starts.popleft()
        if len(z.starts) < FLAP_RUNS:
            z.starts.append(mono)
            return True
        z.brake = mono + FLAP_PAUSE_S
        self._cancel(r)
        if r.event == "enter":
            self._not_entered(r)                                 # compared again after the brake
        else:
            z.left = {"at_ms": r.at_ms, "people": r.people}      # or begun after it, if no sensor says anything then
        self._say(z, f"actions stopped for {FLAP_PAUSE_S // 60} min", f"Its lists ran {FLAP_RUNS} times within an hour. "
                  "Make the zone larger or the leave delay longer.", "warning")
        return False

    def _step(self, r: _Run) -> bool:
        """One step; True: go on at once."""
        z = r.zone
        with self._lock:
            if r.over or self._stopping:
                return False
            if r.i >= len(r.steps):
                self._finish(r)
                return False
            if r.only is not None and r.i not in r.only:
                r.i += 1
                return True
            step, mark = r.steps[r.i], r.marks[r.i]
            if "delay_s" in step:
                if r.test:
                    mark[0] = "skipped"
                elif mark[0] == "running":
                    mark[0] = "ok"
                else:
                    mark[0] = "running"
                    self._again(r, step["delay_s"])
                    self._changed()
                    return False
                r.i += 1
                r.tries = 0
                return True
            mark[0], r.state = "running", "running"
            names = {"zone": z.name, "event": WORD[r.event], "people": r.people}
        error, note = None, ""
        try:
            if M.is_blocked(step["action"]) and not self.allow_system:
                raise HaError("refused", "This action is not allowed by the options of this app.")
            note = self.api.call(step["action"], step["target"], self._render(step["data"], names)) or ""
        except HaError as exc:
            error = exc
        with self._lock:
            if r.over:                                           # cancelled meanwhile; what was sent stays sent
                mark[0], mark[1] = ("failed", error.text) if error else ("ok", note)
                return False
            if error is not None and error.kind == "unreachable" and not r.test:
                if r.i == 0 and r.only is None:                  # as if it had not begun: the whole list waits for Home Assistant
                    mark[0] = "waiting"
                    r.begun = False
                    if r.event == "leave":
                        z.last = r.was
                    if z.starts:
                        z.starts.pop()
                    if r.held:                                   # asked again with its conditions
                        self._hold(r, error.text)
                        self._again(r, HOLD_S)
                        return False
                    self._no_answer(r, error)
                    return False
                if r.event == "leave":                           # nothing was done and the zone is empty: it waits here, as long as a list
                    if r.tries == 0:                             # that has not begun
                        r.limit = self.monotonic() + START_LIMIT_S["leave"]
                    mark[0], mark[1] = "waiting", error.text
                    self._no_answer(r, error)
                    return False
                if r.tries < STEP_RETRIES:
                    r.tries += 1
                    self._again(r, RETRY_S)
                    return False
            mark[0], mark[1] = ("failed", error.text) if error else ("ok", note)
            if r.told:                                           # Home Assistant answers again
                r.told = False
                z.trouble.pop(r.event, None)
            if error is not None and error.not_done:
                r.unknown.add(r.i)
            r.i += 1
            r.tries = 0
            return True

    def _render(self, value: object, names: dict) -> object:
        if isinstance(value, dict):
            return {k: self._render(v, names) for k, v in value.items()}
        if isinstance(value, list):
            return [self._render(v, names) for v in value]
        if not M.is_template(value):
            return value
        out = self.api.render(value, names)
        if len(out) > MAX_RENDERED:
            raise HaError("refused", "The result of a template is too long.")
        return _native(out)

    # ------------------------------------------------------------ the end of a run
    def _finish(self, r: _Run, state: str = "", why: str = "") -> None:
        if r.over:
            return
        z = r.zone
        failed = [(t, m[1]) for t, m in zip(r.texts, r.marks) if m[0] == "failed"]
        r.state = state or ("failed" if failed else "ok")
        r.done_at = self.monotonic()
        ran = [k for k, s in enumerate(r.steps) if "action" in s and r.marks[k][0] in ("ok", "failed")]
        for m in r.marks:
            if m[0] in ("waiting", "running"):
                m[0] = "skipped"
        self._done.append(r)
        self._ran(r)
        if not r.test and r.event == "enter" and z.last == "enter" and not r.back:
            z.complete = r.state == "ok"
        head = "tested by hand" if r.test else "its conditions have become true" if r.held else "back, a lamp was off" if r.back else WORD[r.event]
        many = f"{len(ran)} action{'' if len(ran) == 1 else 's'}"
        if r.state == "ok":
            z.trouble.pop(r.event, None)
            self._say(z, f"{head}, the night light is on already" if r.night and not r.steps else f"{head}, {many} ran, all ok",
                      ", ".join(r.texts[k] for k in ran))
        else:
            text = f"{head}, {len(failed)} of {many} failed" if failed else f"{head}, the actions did not run"
            why = "; ".join(f"{t}: {e}" for t, e in failed) or why
            self._say(z, text, why, "warning")
            if r.test:
                return
            self._trouble(r, text, why)
            if r.event == "leave" and r.unknown and r.round < len(AGAIN_S) and z.run is r:
                wait = AGAIN_S[r.round]
                more = self._new_run(z, "leave", self.monotonic() + wait, self.clock_ms() + 1000 * wait, r.people)
                more.begun, more.only, more.round = True, set(r.unknown), r.round + 1
                for k, m in enumerate(more.marks):
                    if k not in more.only:
                        m[0] = "skipped"

    def _hhmm(self) -> str:
        sec = self.time_model.local(self.clock_ms()).sec_of_day
        return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}"

    # ------------------------------------------------------------ the switch, a test, what the page shows
    @property
    def paused(self) -> bool:
        return self._paused

    def set_paused(self, on: bool) -> None:
        with self._lock:
            if self._paused == bool(on):
                return
            self._paused = bool(on)
            if on:
                for z in self._zones.values():
                    z.rest, z.owed = None, False
                    r = z.run
                    if r is not None and not r.over:
                        self._cancel(r)
                        if r.event == "leave":
                            if r.begun:
                                z.last = "leave"
                            else:                                # still in the leave delay: it goes on after the pause
                                z.held_leave = (r.at, r.at_ms, r.people)
            else:
                for z in self._zones.values():
                    held, z.held_leave = z.held_leave, None
                    if held is not None and z.last == "enter":
                        self._new_run(z, "leave", max(held[0], self.monotonic()), max(held[1], self.clock_ms()), held[2])
            self._changed()

    def test(self, zone: str, event: str) -> str:
        """Any thread. Starts the saved list now (waits skipped, conditions ignored); the id of the run. ``CannotTest``."""
        with self._lock:
            z = self._zones.get(zone) if isinstance(zone, str) else None
            if z is None or event not in WORD:
                raise CannotTest("unknown_zone", "This zone is not saved.")
            if not z.doc[event]["steps"]:
                raise CannotTest("empty", "This list has no saved actions.")
            if z.hand is not None and not z.hand.over:
                raise CannotTest("running", "A test of this zone is still running.")
            r = z.hand = _Run(self._next("r"), z, event, self.monotonic(), self.clock_ms(), int(event == "enter"), True)
            self._name(r)
            self._pump(self.monotonic())
            return r.id

    def view(self) -> dict:
        """Any thread. {"runs": [...], "activity": [LogEntry], "problems": [...]}, part B's keys of ``GET api/live``."""
        with self._lock:
            open_runs = [r for z in self._zones.values() for r in (z.run, z.hand) if r is not None and not r.over and r.steps]
            problems = [p for z in self._zones.values() for p in z.trouble.values()]
            for z in self._zones.values():
                if z.brake is not None:
                    problems.append({"id": f"flap-{z.id}", "text": f"{z.name}: its actions are stopped for {FLAP_PAUSE_S // 60} min.",
                                     "why": f"Its lists ran {FLAP_RUNS} times within an hour.", "zone": z.id, "source": None,
                                     "level": "warning"})
            if not self.api.available and any(s for z in self._zones.values() for s, _ in z.lists()):
                problems.append({"id": "no-access", "text": "The saved actions cannot run.", "zone": None, "source": None,
                                 "why": "This app has no access to Home Assistant actions (homeassistant_api).", "level": "error"})
            return {"runs": [r.json() for r in open_runs + list(reversed(self._done))], "activity": list(self._activity), "problems": problems}

    def last_run_text(self, zone: str) -> str:
        with self._lock:
            z = self._zones.get(zone)
            return z.last_text if z is not None else ""


__all__ = ["ActionRunner", "CannotTest"]

"""What happens in Home Assistant, for the room light: its event stream on a thread of its own (contract, section 6.2).

Everything watched is read once after every connection, then the events follow in order. Where the stream cannot be had, the states are
asked for once a second. Nothing of the core is touched here: finished items go to ``deliver``, which must not wait.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import math
import threading
import time
from typing import Callable, Mapping, Optional

from ..core.roomtypes import Ctx, HaMark, LampState, LightReading, SunReading
from .haapi import HaError, _text

log = logging.getLogger("radar_zone_learner.room")

EVENTS = {"automation_triggered": "automation", "script_started": "script"}
STARTED = "homeassistant_started"
PATH = "/stream?restrict=state_changed,automation_triggered,script_started," + STARTED
MARKS = tuple(e.encode("ascii") for e in (*EVENTS, STARTED))
SUN = "sun.sun"
LINE_MAX = 1024 * 1024
READ_TIMEOUT_S = 75.0                    # Home Assistant sends a ping every 50 s
FIRST_S = 10.0                           # ... and one at once: a stream without a line for so long is not passed on
MUTE_TRIES = 3
WAITS_S = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)
STEADY_S = 60.0                          # a connection that lasted so long starts the waits again
POLL_S = 1.0
AGAIN_S = 600.0                          # while asking: the stream is tried again after this
MEANWHILE_S = 10.0                       # events older than the states just read are left out for this long only: clocks may be set back
MAX_LUX = 200_000.0


def number(value: object) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        v = float(value)
    except (ValueError, OverflowError):
        return None
    return v if math.isfinite(v) else None


def ctx_of(raw: object) -> Ctx:
    d = raw if isinstance(raw, dict) else {}
    return Ctx(*(v if isinstance(v, str) else "" for v in (d.get("id"), d.get("parent_id"), d.get("user_id"))))


def _attrs(s: Optional[dict]) -> dict:
    a = s.get("attributes") if s is not None else None
    return a if isinstance(a, dict) else {}


def lamp_state(role: str, s: Optional[dict], resync: bool = False) -> LampState:
    """``s``: a state object of Home Assistant, None when there is none."""
    ctx = ctx_of(s.get("context") if s is not None else None)
    word = s.get("state") if s is not None else None
    if word not in ("on", "off"):
        return LampState(role, False, ctx=ctx, resync=resync)
    b = number(_attrs(s).get("brightness")) if word == "on" else None
    return LampState(role, True, word == "on", min(100.0, b * 100.0 / 255.0) if b is not None and b >= 0 else None, ctx, resync)


def light_reading(s: Optional[dict]) -> LightReading:
    v = number(s.get("state")) if s is not None else None
    return LightReading(v if v is not None and 0 <= v <= MAX_LUX else None)


def sun_reading(s: Optional[dict]) -> SunReading:
    return SunReading(number(_attrs(s).get("elevation")))


def stamp(s: Optional[dict]) -> Optional[_dt.datetime]:
    try:
        t = _dt.datetime.fromisoformat(s["last_updated"])
    except (TypeError, KeyError, ValueError):
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=_dt.timezone.utc)


class HaStream:
    def __init__(self, api, deliver: Callable[[list], None], *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.api = api
        self.deliver = deliver
        self.monotonic = monotonic
        self.mode = "down"                           # "stream" | "poll" | "down"
        self.trouble = ""                            # kind of the last ``HaError``, "" when the last answer was good
        self.on_attributes: Optional[Callable[[str, dict], None]] = None     # (role, attributes) of a lamp that was read: what it can do
        self._lock = threading.Lock()
        self._roles: dict = {}
        self._light: Optional[str] = None
        self._reread = False
        self._kick = threading.Event()               # ends a wait
        self._stopped = False
        self._lines = None                           # the open stream
        self._thread: Optional[threading.Thread] = None
        # from here on: the thread's own
        self._up = False                             # "back" was the last word
        self._restarted = True                       # Home Assistant, or this app: said before the next states
        self._last: dict = {}                        # what was delivered: role, "light" or "sun" -> its value
        self._stamps: dict = {}                      # entity id -> ``last_updated`` of the state that was read
        self._stamps_until = 0.0
        self._mute = 0                               # streams in a row that said nothing
        self._fails = 0

    # ------------------------------------------------------------ any thread
    def watch(self, roles: Mapping[str, str], light: Optional[str]) -> None:
        with self._lock:
            if (dict(roles), light) == (self._roles, self._light):
                return
            self._roles, self._light, self._reread = dict(roles), light, True
        self._poke()

    def resync(self) -> None:
        with self._lock:
            self._reread = True
        self._poke()

    def _poke(self) -> None:
        self._kick.set()
        lines = self._lines
        if lines is not None:
            lines.wake()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="rzl-room-ha", daemon=True)
            self._thread.start()

    def halt(self) -> None:
        """Nothing is delivered from now on, the thread ends by itself; does not wait for it."""
        with self._lock:
            self._stopped = True
            lines = self._lines
        self._kick.set()
        if lines is not None:
            lines.close()

    def stop(self) -> None:
        self.halt()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2.0)                   # longer only while a question is not answered; it is a daemon

    # ------------------------------------------------------------ the thread
    def _run(self) -> None:
        polling, again = False, 0.0
        while not self._stopped:
            try:
                if polling and self.monotonic() < again:
                    self._poll()
                    continue
                if self._stream(trial=polling) == "refused":
                    if not polling:
                        log.warning("the event stream of Home Assistant cannot be had: the lamps are asked for once a second instead")
                    polling, again = True, self.monotonic() + AGAIN_S
                    continue
                polling = False
            except Exception:                        # a bug here must not end the thread
                log.exception("error in the event reader")
                self._down()
            self._back_off()

    def _back_off(self) -> None:
        end = time.monotonic() + WAITS_S[min(self._fails, len(WAITS_S) - 1)]
        self._fails += 1
        while not self._stopped and (left := end - time.monotonic()) > 0:
            self._kick.wait(left)                    # a change of what is watched does not hurry a server that is down
            self._kick.clear()

    def _give(self, items: list) -> None:
        if items and not self._stopped:
            self.deliver(items)

    def _down(self) -> None:
        self.mode = "down"
        if self._up:
            self._up = False
            self._give([HaMark("lost")])

    def _failed(self, exc: HaError) -> None:
        self.trouble = exc.kind
        if exc.status in (502, 503, 504):
            self._restarted = True

    # ------------------------------------------------------------ states
    def _watched(self) -> tuple:
        with self._lock:
            self._reread = False
            return dict(self._roles), self._light

    def _items(self, got: dict, roles: dict, light: Optional[str], resync: bool) -> list:
        """What is new in the states ``got``; everything with ``resync``."""
        out = [lamp_state(role, got.get(eid), resync) for role, eid in roles.items()]
        if light is not None:
            out.append(light_reading(got.get(light)))
        out.append(sun_reading(got.get(SUN)))
        return [i for i in out if self._note(i) or resync]

    def _note(self, item) -> bool:
        """Is it something new?"""
        if isinstance(item, LampState):
            key, value = item.role, (item.available, item.on, item.level)
        elif isinstance(item, LightReading):
            key, value = "light", item.lux
        else:
            key, value = "sun", item.elevation
        if key in self._last and self._last[key] == value:
            return False
        self._last[key] = value
        return True

    def _read(self, roles: dict, light: Optional[str]) -> dict:
        got = self.api.states_full([*roles.values(), *([light] if light is not None else []), SUN])
        self.trouble = ""
        if self.on_attributes is not None:
            for role, eid in roles.items():
                if eid in got:
                    self.on_attributes(role, got[eid]["attributes"])
        return got

    def _resync(self) -> None:
        """Reads and delivers everything; ``HaError`` when it cannot."""
        roles, light = self._watched()
        got = self._read(roles, light)
        self._stamps = {eid: t for eid, s in got.items() if (t := stamp(s)) is not None}
        self._stamps_until = time.monotonic() + MEANWHILE_S
        before = [HaMark("restarted")] if self._restarted else []
        after = [HaMark("back")] if self._restarted or not self._up else []
        self._give(before + self._items(got, roles, light, True) + after)
        self._up, self._restarted = True, False

    # ------------------------------------------------------------ asking once a second
    def _poll(self) -> None:
        try:
            if not self._up or self._reread or self._restarted:
                self._resync()
            else:
                roles, light = self._watched()
                self._give(self._items(self._read(roles, light), roles, light, False))
        except HaError as exc:
            self._failed(exc)
            self._down()
            self._back_off()
            return
        self.mode, self._fails = "poll", 0
        if not self._reread:
            self._kick.wait(POLL_S)
        self._kick.clear()

    # ------------------------------------------------------------ the stream
    def _stream(self, trial: bool) -> str:
        """Until it ends. "refused": it cannot be had. ``trial``: asking works, so one that says nothing is enough to go back to that."""
        try:
            lines = self.api.open_stream(PATH, FIRST_S)
        except HaError as exc:
            if exc.kind in ("no_access", "refused") or trial:
                return "refused"                     # asking finds out by itself whether anything answers, and whether it may
            self._failed(exc)
            self._down()
            return "down"
        began, said = time.monotonic(), False
        with lines:
            with self._lock:
                self._lines = lines
                if self._stopped:
                    return "down"
            try:
                self._resync()
                self.mode = "stream"
                said = self._follow(lines)
            except HaError as exc:
                self._failed(exc)
                said = True                          # not the stream's fault
            finally:
                self._lines = None
        if said and time.monotonic() - began >= STEADY_S:
            self._fails = 0
        self._mute = 0 if said else self._mute + 1
        if not said and (trial or self._mute >= MUTE_TRIES):
            self._mute = 0
            return "refused"
        self._down()
        return "down"

    def _follow(self, lines) -> bool:
        """Reads until it breaks. Was there a ``data:`` line?"""
        said = skipping = False
        while not self._stopped:
            try:
                line = lines.readline(LINE_MAX)
            except OSError:                          # also no line in time
                return said
            if line is None:
                if self._reread and not self._stopped:
                    self._resync()
                continue
            if not line.endswith(b"\n"):
                if len(line) < LINE_MAX:             # the end, perhaps in the middle of a line
                    self._restarted = self._restarted or said
                    return said
                skipping = True
                continue
            if skipping:                             # the rest of a line that is too long
                skipping = False
                continue
            if line.startswith(b"data:"):
                if not said:
                    said, lines.read_timeout_s = True, READ_TIMEOUT_S
                self._line(line[5:])
        return said

    def _line(self, data: bytes) -> None:
        with self._lock:
            roles, light = self._roles, self._light
        ids = {*roles.values(), SUN, *([light] if light is not None else [])}
        if not any(m in data for m in MARKS) and not any(i.encode("ascii") in data for i in ids):
            return
        try:
            ev = json.loads(data)
        except (ValueError, RecursionError):
            return
        kind, body = (ev.get("event_type"), ev.get("data")) if isinstance(ev, dict) else (None, None)
        body = body if isinstance(body, dict) else {}
        if kind == STARTED:
            self._restarted = True
            self._resync()
        elif isinstance(kind, str) and kind in EVENTS:
            self._give([HaMark(EVENTS[kind], _text(body.get("name")), ctx_of(ev.get("context")))])
        elif kind == "state_changed" and isinstance(body.get("entity_id"), str) and body["entity_id"] in ids:
            new = body.get("new_state")
            self._changed(body["entity_id"], new if isinstance(new, dict) else None, roles, light)

    def _changed(self, eid: str, new: Optional[dict], roles: dict, light: Optional[str]) -> None:
        if self._stamps and time.monotonic() >= self._stamps_until:
            self._stamps = {}
        read, now = self._stamps.get(eid), stamp(new)
        if read is not None and now is not None and now <= read:
            return                                   # the state that was read is this one or a newer one
        out = [lamp_state(role, new) for role, e in roles.items() if e == eid]
        if eid == light:
            out.append(light_reading(new))
        if eid == SUN:
            out.append(sun_reading(new))
        self._give([i for i in out if self._note(i)])


__all__ = ["HaStream", "lamp_state", "light_reading", "sun_reading"]

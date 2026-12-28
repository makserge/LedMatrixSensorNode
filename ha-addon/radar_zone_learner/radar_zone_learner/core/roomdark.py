"""Is it dark in the room, for the room light (contract 7.4, L1 to L8). Pure.

``dark`` is this moment (None = cannot be said now), ``need`` lasts (stored), ``bright`` means that the light of the app has become useless.
"""
from __future__ import annotations

from typing import Optional

from .roomtypes import (BASELINE_MS, BRIGHT, BRIGHT_MS, DUSK_MS, LIGHT_ENOUGH, LIGHT_ENOUGH_MS, SENSOR_GONE_MS, SENSOR_STUCK_MS, SETTLE_MS,
                        SUN_DARK_DEG, SUN_LIGHT_DEG)

SUN_HIGH_DEG = 10.0                      # it cannot be 0 lx in a room for hours with the sun above this
SUN_HIGH_MS = 2 * 3_600_000


class RoomDark:
    def __init__(self, mono: int) -> None:
        self.mono = mono
        self.entity: Optional[str] = None
        self.limit = 20.0
        self.lux: Optional[float] = None         # the last number, however old
        self.none_mono: Optional[int] = mono     # no number since; None while the last thing it said is a number
        self.zero_mono: Optional[int] = None     # it has said nothing but 0 since
        self.high_ms = 0                         # ... with the sun high for so long
        self.elevation: Optional[float] = None
        self.fallback = "No light sensor is chosen"      # why the sun is used, "" = the sensor is
        self.changed = mono - BASELINE_MS        # the end of the last change of a lamp, fade included
        self.surely_dark = False                 # the last change was the app's own, and light was needed before it
        self.baseline: Optional[float] = None
        self.standby_mono: Optional[int] = None  # the standby light is on since ...
        self.standby_lux: Optional[float] = None         # ... and this was the light before
        self.added: Optional[float] = None       # what it adds; None = not measured yet
        self.dark: Optional[bool] = None
        self.need = self.bright = False
        self.need_mono = mono                    # ``need`` became True
        self._low: Optional[int] = None
        self._high: Optional[int] = None
        self._bright: Optional[int] = None

    # ------------------------------------------------------------ input
    def configure(self, entity: Optional[str], limit: float) -> None:
        if entity != self.entity:
            self.entity, self.lux, self.none_mono, self.zero_mono, self.high_ms = entity, None, self.mono, None, 0
            self.fallback = "" if entity else "No light sensor is chosen"
            self.dark, self.baseline = None, None
            self._times()
        if limit != self.limit:
            self.limit = limit
            self._times()

    def reading(self, lux: Optional[float], mono: int) -> None:
        if self.entity is None:
            return
        if lux is None or not lux >= 0:                      # NaN too
            if self.none_mono is None:
                self.none_mono = mono
            return
        self.lux, self.none_mono = float(lux), None
        if lux > 0:
            self.zero_mono, self.high_ms = None, 0
            if self.fallback:
                self.fallback, self.dark = "", None
                self._times()
        elif self.zero_mono is None:
            self.zero_mono, self.high_ms = mono, 0

    def sun(self, elevation: Optional[float]) -> None:
        self.elevation = elevation if elevation is not None and -90.0 <= elevation <= 90.0 else None

    def lamp_changed(self, mono: int, fade_ms: int = 0, own: bool = False) -> None:
        """A lamp has changed, or begins a fade that takes so long. ``own``: the app does it. Then the light need not be judged anew: with an
        "unknown" for the time of the fade and SETTLE_MS somebody who comes back just when the light goes off would stand in the dark, for
        longer than an arrival waits."""
        self.surely_dark = own and (self.surely_dark or self.need or self.dark is True)
        self.changed = max(self.changed, mono + fade_ms)
        self.baseline = None
        self._bright = None
        self.bright = False

    def halted(self, mono: int) -> None:
        """A fade ended before its time."""
        self.changed = min(self.changed, mono)

    def standby(self, on: bool, mono: int) -> None:
        if on != (self.standby_mono is not None):
            self.standby_mono, self.standby_lux, self.added = (mono, self.lux, None) if on else (None, None, None)

    def arrived(self) -> None:
        """Somebody came into the dark."""
        self._need(True)

    # ------------------------------------------------------------ judgement
    def _times(self) -> None:
        self._low = self._high = self._bright = None
        self.bright = False

    def _need(self, on: bool) -> None:
        if on and not self.need:
            self.need_mono = self.mono
        self.need = on

    @property
    def value(self) -> Optional[float]:
        return None if self.lux is None else max(0.0, self.lux - (self.added or 0.0))

    def step(self, mono: int, lit: bool) -> None:
        """``lit``: is a lamp lit (the faint standby light is none)?"""
        past, self.mono = mono - self.mono, mono
        if self.entity is not None and not self.fallback:
            if self.elevation is not None and self.elevation > SUN_HIGH_DEG and self.zero_mono is not None:
                self.high_ms += max(0, past)
            if self.none_mono is not None and mono - self.none_mono >= SENSOR_GONE_MS:
                self.fallback = "The light sensor gives no number"
            elif self.zero_mono is not None and mono - self.zero_mono >= SENSOR_STUCK_MS and self.high_ms >= SUN_HIGH_MS:
                self.fallback = "The light sensor has said 0 lx for a day, also in daylight"
            if self.fallback:
                self.dark = None
                self._times()
        if self.standby_mono is not None and self.added is None and mono - max(self.standby_mono, self.changed - BASELINE_MS) >= BASELINE_MS:
            before = self.standby_lux
            self.added = 0.0 if before is None or self.lux is None else min(self.limit / 2.0, max(0.0, self.lux - before))
        if self.fallback:
            self._by_sun(lit)
        else:
            self._by_sensor(lit)
        if self.bright:
            self._need(False)

    def _run(self, name: str, on: bool, need_ms: int) -> bool:
        """Has this been so for ``need_ms``?"""
        if not on:
            setattr(self, name, None)
            return False
        if getattr(self, name) is None:
            setattr(self, name, self.mono)
        return self.mono - getattr(self, name) >= need_ms

    def _by_sensor(self, lit: bool) -> None:
        value, quiet = self.value, self.mono - self.changed
        if value is not None and self.baseline is None and quiet >= BASELINE_MS:
            self.baseline = value
        if value is None or quiet < SETTLE_MS:
            self.dark = True if value is not None and self.surely_dark else None
            self._times()
            return
        self.surely_dark = False
        self.dark = value < self.limit
        if self._run("_low", self.dark, DUSK_MS):
            self._need(True)
        if self._run("_high", value >= LIGHT_ENOUGH * self.limit and not lit, LIGHT_ENOUGH_MS):
            self._need(False)
        self.bright = self._run("_bright", self.baseline is not None and value > BRIGHT * self.limit and value > self.baseline + self.limit, BRIGHT_MS)

    def _by_sun(self, lit: bool) -> None:
        e = self.elevation
        if e is None:
            self.dark = None
            self._times()
            return
        if e < SUN_DARK_DEG:
            self.dark = True
        elif e > SUN_LIGHT_DEG:
            self.dark = False
        elif self.dark is None:
            self.dark = True
        if self._run("_low", e < SUN_DARK_DEG, DUSK_MS):
            self._need(True)
        if self._run("_high", e > SUN_LIGHT_DEG and not lit, LIGHT_ENOUGH_MS):
            self._need(False)
        self.bright = self._run("_bright", e > SUN_LIGHT_DEG, BRIGHT_MS)

    # ------------------------------------------------------------ words
    @property
    def source(self) -> str:
        return "sensor" if not self.fallback else "sun" if self.elevation is not None else "none"

    @property
    def why(self) -> str:
        if not self.fallback:
            return ""
        return self.fallback + ("; the sun decides whether it is dark." if self.elevation is not None else ", and the position of the sun is not known.")

    def words(self) -> str:
        """In brackets behind "it is dark"."""
        if self.fallback:
            return "by the sun"
        return "unknown" if self.lux is None else f"{self.value:.0f} lx"

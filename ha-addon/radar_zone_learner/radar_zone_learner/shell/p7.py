"""The P7 shell layer: the tuning data (P7 spec 4.8, 7.1, 12.1).

``P7Layer`` is a ``P6Layer`` and **the one layer object**: ``main`` passes it as the service's ``p4=`` argument, as in P5 and
P6, so there is still one ``NodeLink``, one ``RfStats`` and one event buffer and no event is handled twice. It overrides only
what P7 changes (discovery, republish, bind, the event and output paths, the attributes, the Forget all hook) and inherits the
rest unchanged; the service needs no new hook. Everything here runs on the worker thread.

The review items of P7 (a modify with its source, a merge, a retire, the radar-moved item) need nothing here: they are ordinary
``ReviewItem`` values, the P5 layer shows them (``review_p5`` writes their texts, ``select_model`` their labels) and the push
request carries the attention flag (``review_p5.push_state`` writes it). The layer decides nothing about learning.

What it does:

- takes each ``TuningLine`` the core makes at the end of a nightly run and keeps it **locally** (``tuningexport.TuningStore``:
  the newest 28 lines in ``/data/tuning/nights.jsonl``, excluded from Home Assistant backups, deleted by Forget all);
- answers the button 'Export tuning data' (``ExportTuningPress``) by publishing **one pooled record** (sums and histograms over
  the kept nights: no per-night series, no date) once on ``radar_zones/learner/tuning/export``, **not retained**; the record is
  scanned for privacy and size first, and a refusal is only counted. No file is written for the export (spec 4.8);
- answers the button 'Export debug data' (0.7.2, ``ExportDebugPress``) by copying the capture frames and ``state.json`` into
  ``<share>/radar_zone_learner/export-<UTC stamp>/`` (``debugexport``); counted as ``debug_exports`` / ``debug_export_refused``,
  a refusal also fires the review event ``export_refused``;
- 0.7.3, the switch 'Daily export' (the persistent core setting ``daily_export``, **ON by default**): while it is ON the Debug
  capture runs as a rolling capture (ON at every start, no 48 h limit, the oldest hourly file goes at the size cap) and 'Debug
  capture' shows ON and follows it; once per local day, from 04:00 on (after the nightly run at 03:30; a missed 04:00 is done at
  the first tick after, persisted in ``<data>/daily_export_last``), it copies the day before into
  ``<share>/radar_zone_learner/daily/<YYYY-MM-DD>/`` (``debugexport.export_daily``: the capture files of that local day, a copy of
  ``state.json``, ``quality.json``, ``README.txt``; the newest 7 folders are kept). Counted as ``daily_exports`` /
  ``daily_export_refused`` / ``daily_export_reason``; a refusal also fires the review event ``export_refused`` once a day. Neither
  the rolling capture's files nor the daily folders are sent anywhere; 'Forget all learned data' deletes the rolling capture's files
  and restarts it, and never touches ``daily/``;
- shows ``none`` or ``<n> nights`` on the diagnostic sensor 'Tuning data' (retained), and the counters ``tuning_exports``,
  ``tuning_export_refused``, ``tuning_write_errors`` and ``p7_shell_errors`` in the status attributes (counts only).

HA[U8] (assumed, not verified in Home Assistant): a non-retained MQTT message of up to 64 KiB is delivered to the 'Listen to a
topic' tool of Home Assistant's MQTT integration (and to ``mosquitto_sub``) and can be copied out; acceptance step A7.
HA[U9] (assumed): the push request state with ``kind`` ``attention`` fires the blueprint's state trigger like ``setup`` and
``daily``; step A6. HA[U10] (assumed): a modify that changes only the ``poly_cm`` attribute of a zone leaves the entity
registry, the entity ids, the names and the history untouched; step A1 (the add-on keeps the zone id, hence the ``unique_id``).

A Python error in this code is contained and counted (``p7_shell_errors``) and never reaches the P6 behaviour; the service's own
containment (``Service._p4_call``) stays behind it.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import time
from pathlib import Path
from typing import Callable, Optional

from ..core.params import DEFAULT_P6, DEFAULT_P7
from ..core.types import APP_VERSION, FixedOffsetTime, TuningLine
from .debugexport import SHARE_ROOT, export_daily, export_debug
from .persistence import atomic_write
from .discovery_p5 import EVENT_TYPES_P5
from .discovery_p7 import p7_discovery_messages
from .p6 import P6Layer
from .select_model import SELECT_MODE
from .topics_p7 import ExportDebugPress, ExportTuningPress, TopicsP7
from .tuningexport import REJECTED, STORED, TuningStore, state_text

log = logging.getLogger("radar_zone_learner.p7")


EVENT_TYPES_P7 = EVENT_TYPES_P5 + ("export_refused",)      # 0.7.2: a debug export that was refused or failed
DAILY_AT_S = 4 * 3600                  # local time of the daily export: after the nightly run (03:30)
DAILY_RETRY_S = 1800.0                 # a refused daily export is tried again this often until the next local day
ROLLING_RETRY_S = 600.0                # a rolling capture that stopped on a write error is started again this often
DAILY_LAST_NAME = "daily_export_last"  # in the data folder: the date (YYYY-MM-DD) of the last day that was exported


def _on_off(flag: bool) -> str:
    return "ON" if flag else "OFF"


class P7Layer(P6Layer):
    EVENT_TYPES = EVENT_TYPES_P7

    def __init__(self, topics, publish: Callable[..., bool], data_dir=None, *,
                 monotonic: Callable[[], float] = time.monotonic, select_mode: str = SELECT_MODE,
                 debug_map: bool = True,
                 clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
                 p6params=DEFAULT_P6, day_of: Optional[Callable[[int], int]] = None, p7params=DEFAULT_P7,
                 share_root=SHARE_ROOT, time_model=None) -> None:
        if not isinstance(topics, TopicsP7):
            raise TypeError("P7Layer needs the topics of build_topics_p7")
        super().__init__(topics, publish, data_dir, monotonic=monotonic, select_mode=select_mode, debug_map=debug_map,
                         clock_ms=clock_ms, p6params=p6params, day_of=day_of)
        self.p7params = p7params
        self.time_model = time_model if time_model is not None else FixedOffsetTime(0)
        self.data_dir = data_dir
        self.share_root = share_root           # the Home Assistant share folder (0.7.2); tests pass a temporary one
        self.debug_exports = 0                 # debug-data exports made since the app started (RAM only)
        self.debug_export_refused = 0          # presses that exported nothing (empty, too large, error)
        self.tuning: Optional[TuningStore] = (
            TuningStore(data_dir, keep=p7params.agg_keep_nights, line_max=p7params.agg_night_bytes_max,
                        export_max=p7params.agg_export_bytes_max) if data_dir is not None else None)
        self.tuning_exports = 0               # pooled records published
        self.tuning_export_refused = 0        # presses that published nothing (empty, unclean, too large, link down)
        self.tuning_write_errors = 0          # nightly lines the disk would not take
        self.p7_shell_errors = 0
        self.daily_exports = 0                 # daily exports made since the app started (RAM only)
        self.daily_export_refused = 0          # days whose daily export was refused or failed (counted once a day)
        self.daily_export_reason = ""          # the reason of the last refusal; "" after a good export
        self._daily_last: Optional[str] = None  # the last day exported (YYYY-MM-DD), kept in ``daily_export_last``
        self._daily_loaded = False
        self._daily_retry_at: Optional[float] = None
        self._daily_failed_day: Optional[str] = None
        self._roll_retry_at: Optional[float] = None
        self._tuning_state = state_text(0)

    # ------------------------------------------------------------ containment
    def _p7_safe(self, fn, *args):
        try:
            return fn(*args)
        except Exception:
            self.p7_shell_errors += 1
            log.exception("error in the P7 code (%s)", getattr(fn, "__name__", "call"))
            return None

    # ------------------------------------------------------------ lifecycle
    def bind(self, core_call: Callable, learner) -> None:
        """Called by ``Service.start()`` and again after a Forget all swap: the sensor state is read from the local file."""
        super().bind(core_call, learner)
        self._p7_safe(self._tuning_refresh)

    def start(self, now_ms: int) -> None:
        super().start(now_ms)
        self._p7_safe(self._rolling_sync)

    def reset(self) -> None:
        """Forget all: the P6 mirrors are cleared; the tuning folder was deleted by ``purge_capture`` just before."""
        super().reset()
        self._p7_safe(self._tuning_refresh)

    def purge_capture(self) -> int:
        """The service's step 3 of Forget all: the raw-frame capture is deleted (P5) and so is the tuning folder (P7 spec 7.1:
        the per-night counts are learned data). Uses the existing hook, so the service gets no new one."""
        n = super().purge_capture()
        self._p7_safe(self._purge_tuning)
        self._roll_retry_at = None
        self._p7_safe(self._rolling_sync)                  # 'Daily export' stays ON: the rolling capture starts again, empty
        return n

    def _purge_tuning(self) -> None:
        if self.tuning is not None:
            self.tuning.purge()
        self._tuning_refresh()

    # ------------------------------------------------------------ discovery and states
    def discovery(self) -> list:
        """P6's messages and the two P7 configs: the button 'Export tuning data' and the sensor 'Tuning data'."""
        return super().discovery() + p7_discovery_messages(self.topics)

    def republish(self, now_ms: int) -> None:
        super().republish(now_ms)
        self._p7_safe(self._tuning_refresh)
        self._pub(self.topics.learner_tuning, self._tuning_state)

    def attributes(self) -> dict:
        out = super().attributes()
        out["capture"] = dict(out.get("capture") or {}, rolling=bool(self.capture is not None and self.capture.rolling))
        out.update({"daily_exports": self.daily_exports, "daily_export_refused": self.daily_export_refused,
                    "daily_export_reason": self.daily_export_reason, "daily_export_last": self._daily_last,
                    "tuning_exports": self.tuning_exports, "tuning_export_refused": self.tuning_export_refused,
                    "tuning_write_errors": self.tuning_write_errors, "p7_shell_errors": self.p7_shell_errors,
                    "debug_exports": self.debug_exports, "debug_export_refused": self.debug_export_refused})
        return out

    # ------------------------------------------------------------ 'Daily export' and the rolling capture (0.7.3)
    def _publish_settings(self) -> None:
        super()._publish_settings()
        self._pub(self.topics.learner_daily_export, _on_off(self.setting["daily_export"]))

    def _status_changed(self, out, now_ms: int) -> None:
        super()._status_changed(out, now_ms)
        self._p7_safe(self._rolling_sync)

    def _rolling_sync(self) -> None:
        """The capture follows the switch: ON means rolling (started now when it is not running, the mode set when it is); OFF stops
        a rolling capture (a manual one is left as it is)."""
        cap = self.capture
        if cap is None:
            return
        if self.setting["daily_export"]:
            if cap.active:
                cap.set_rolling(True)
            else:
                now = self._mono()
                if self._roll_retry_at is None and cap.stop_reason == "error":
                    self._roll_retry_at = now + ROLLING_RETRY_S        # a write error: not started again every second
                if self._roll_retry_at is None or now >= self._roll_retry_at:
                    self._roll_retry_at = None if cap.start(rolling=True) else now + ROLLING_RETRY_S
        elif cap.active and cap.rolling:
            cap.stop("daily_off")
        self._publish_capture_state()

    def _capture_switch(self, on: bool) -> None:
        """'Debug capture' while 'Daily export' is ON: the capture is rolling, so the switch shows ON and an OFF is refused (the
        state goes out again); with 'Daily export' OFF it is the manual switch of 0.7.2."""
        if self.setting["daily_export"] and self.capture is not None:
            log.info("debug capture: it is rolling while 'Daily export' is ON; switch that off to stop it")
            self._rolling_sync()
            self._pub(self.topics.learner_debug_capture, _on_off(self.capture.active), force=True)
            return
        super()._capture_switch(on)

    def tick(self, now_ms: int) -> None:
        super().tick(now_ms)
        self._p7_safe(self._rolling_sync)
        self._p7_safe(self._daily_tick, now_ms)

    def _daily_path(self) -> Optional[Path]:
        return Path(self.data_dir) / DAILY_LAST_NAME if self.data_dir is not None else None

    def _daily_load(self) -> None:
        self._daily_loaded = True
        path = self._daily_path()
        try:
            text = path.read_text(encoding="ascii").strip() if path is not None else ""
            self._daily_last = _dt.date.fromisoformat(text).isoformat()
        except (OSError, ValueError):
            self._daily_last = None

    def _daily_done(self, day_iso: str) -> None:
        self._daily_last = day_iso
        self._daily_retry_at = None
        path = self._daily_path()
        try:
            if path is not None:
                atomic_write(path, day_iso.encode("ascii"))
        except OSError as exc:
            log.error("daily export: the last-day file cannot be written: %s", exc.__class__.__name__)

    def _daily_tick(self, now_ms: int) -> None:
        """Once per local day from 04:00 on: exports the day before. A day that was missed (the app was down at 04:00) is done at the
        first tick after; a refusal is tried again every 30 minutes, counted and announced once per day."""
        if self.data_dir is None or not self.setting["daily_export"]:
            return
        lt = self.time_model.local(now_ms)
        if lt.sec_of_day < DAILY_AT_S:
            return
        day_ord = lt.date_ord - 1
        day_iso = _dt.date.fromordinal(day_ord).isoformat()
        if not self._daily_loaded:
            self._daily_load()
        if self._daily_last == day_iso:
            return
        now = self._mono()
        if self._daily_retry_at is not None and now < self._daily_retry_at:
            return
        res = export_daily(self.data_dir, self.share_root, day_iso, day_ord, self.time_model.local,
                           self._quality_json(day_ord, day_iso))
        if res.ok:
            self.daily_exports += 1
            self.daily_export_reason = ""
            self._daily_failed_day = None
            self._daily_done(day_iso)
            log.info("daily export: %d files, %d bytes, %d older folders deleted", res.files, res.bytes, res.pruned)
            return
        if res.reason == "exists":                          # made already (the last-day file was lost): done
            self._daily_done(day_iso)
            return
        self._daily_retry_at = now + DAILY_RETRY_S
        self.daily_export_reason = res.reason
        if self._daily_failed_day != day_iso:
            self._daily_failed_day = day_iso
            self.daily_export_refused += 1
            log.warning("daily export: nothing exported (%s)", res.reason)
            self._event("export_refused", reason=res.reason, source="daily")

    def _quality_json(self, day_ord: int, day_iso: str) -> bytes:
        """``quality.json`` of a daily export: the zone counters of that day, pooled over zones, the pooled record of the kept nights
        and the app version. Counts only, but the zone ids are in it (as in ``state.json``)."""
        fn = getattr(self.learner, "quality_for", None)
        view = self._core(fn, day_ord) if fn is not None else None
        pooled_nights = None
        res = self.tuning.export() if self.tuning is not None else None
        if res is not None and res.payload is not None:
            try:
                pooled_nights = json.loads(res.payload)
            except ValueError:
                pooled_nights = None
        doc = {"version": APP_VERSION, "date": day_iso, "counted": view is not None,
               "zones": view["zones"] if view is not None else {},
               "pooled_day": view["pooled"] if view is not None else None,
               "pooled_nights": pooled_nights}
        return (json.dumps(doc, indent=1) + "\n").encode("ascii")

    # ------------------------------------------------------------ input events
    def on_event(self, ev, now_ms: int) -> list:
        if isinstance(ev, ExportTuningPress):
            self._p7_safe(self._export)
            return []
        if isinstance(ev, ExportDebugPress):
            self._p7_safe(self._export_debug, now_ms)
            return []
        return super().on_event(ev, now_ms)

    # ------------------------------------------------------------ core outputs
    def on_output(self, out, now_ms: int) -> bool:
        """True when the output was consumed here (the service must not handle it again)."""
        if isinstance(out, TuningLine):
            self._p7_safe(self._tuning_line, out)
            return True
        return super().on_output(out, now_ms)

    # ------------------------------------------------------------ the tuning data
    def _tuning_refresh(self) -> None:
        """The sensor state from the kept lines; published when it changed (``_pub`` skips an equal payload)."""
        n = self.tuning.count() if self.tuning is not None else 0
        self._tuning_state = state_text(n)
        self._pub(self.topics.learner_tuning, self._tuning_state)

    def _tuning_line(self, line: TuningLine) -> None:
        store = self.tuning
        if store is None:
            return
        try:
            res = store.add(line.night, line.text)
        except OSError as exc:
            self.tuning_write_errors += 1
            log.error("saving the nightly tuning line failed: %s", exc.__class__.__name__)
            return
        if res == STORED:
            self._tuning_refresh()
        elif res == REJECTED:
            log.warning("a nightly tuning line was refused: it is not a clean count line")

    def _export(self) -> None:
        """The button: one pooled record to a topic that is not retained. Nothing is written to a file, nothing is retried."""
        res = self.tuning.export() if self.tuning is not None else None
        if res is None or res.payload is None:
            self.tuning_export_refused += 1
            log.info("tuning export: nothing published (%s)", res.reason if res is not None else "empty")
            return
        if self._publish(self.topics.learner_tuning_export, res.payload, qos=1, retain=False):
            self.tuning_exports += 1
            log.info("tuning export: %d nights", res.n)
        else:
            self.tuning_export_refused += 1
            log.warning("tuning export: not sent, the broker link is down")

    def _export_debug(self, now_ms: int) -> None:
        """The button 'Export debug data' (0.7.2): copies the capture and the state into ``<share>/radar_zone_learner``.
        Only on a press; counts and a reason are all that is logged or published."""
        res = export_debug(self.data_dir, self.share_root, now_ms / 1000.0) if self.data_dir is not None else None
        if res is not None and res.ok:
            self.debug_exports += 1
            log.info("debug export: %d files, %d bytes, %d older folders deleted", res.files, res.bytes, res.pruned)
            return
        self.debug_export_refused += 1
        reason = res.reason if res is not None else "empty"
        log.warning("debug export: nothing exported (%s)", reason)
        self._event("export_refused", reason=reason)

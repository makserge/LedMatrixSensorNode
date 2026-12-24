"""The everyday quality report of the Radar Zone Learner: reads the app's daily exports, replays them, judges every day.

    python -I -B replay/daily_report.py <daily folder | folder of daily folders | the share path> [--out DIR] [--baseline FILE]
                                        [--make-baseline] [--utc-offset-min N] [--node-prefix P]

Input: the folders the app writes once a day (about 04:00) to the Home Assistant share, ``radar_zone_learner/daily/<YYYY-MM-DD>/``, each with
``capture-*.jsonl`` (frames only), ``state.json``, ``quality.json`` (the app's own per-zone counters) and ``README.txt``. The path may be one
such folder, the ``daily`` folder, or the share (``<share>/radar_zone_learner/daily`` is found by itself).

For every day the report (1) reads ``quality.json``, (2) replays the captured frames through the REAL learner offline (the feeding code of
``replay/capture_replay.py``; the day's ``state.json`` is the starting state, so the zones exist) and recomputes the quality counters
independently, which cross-checks the app's own numbers, and (3) prints the capture statistics of ``replay/analyze_capture.py``: frames per
hour, idle against moving frames, detection gaps longer than the tracker timeout (``ttl_ms`` = 2000), tracks and their lifetimes, boots and
sequence gaps.

Output in ``--out`` (default ``./daily_report_out``): ``daily_report_<newest date>.md`` and ``.json`` (all days, thresholds table first, flags,
the verdict line last) and ``trend.csv`` (one row per day). The thresholds are in ``autotest/thresholds.py``, shared with
``autotest/live_check.py --quality``; every flag is a WARN, nothing fails. ``--make-baseline`` writes ``--baseline FILE`` (default
``baseline.json`` in ``--out``) from the first 7 days; later runs with ``--baseline FILE`` also flag a metric that leaves median +- 3 median
absolute deviations.

Privacy: the report holds counts and statistics only: no positions, no zone names (zone ids only), no topics. Read-only on the input.
Exit code: 0 the report was written (whatever the verdict), 2 usage error or no day found.
"""
from __future__ import annotations

import sys
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADDON))                                  # radar_zone_learner and replay import
sys.path.insert(0, str(ADDON.parent / "autotest"))             # thresholds.py: ONE table shared with live_check.py

import argparse  # noqa: E402
import csv  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import statistics  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from typing import Optional  # noqa: E402

import thresholds as th  # noqa: E402
from radar_zone_learner.core.frames import parse_frames  # noqa: E402
from radar_zone_learner.core.learner import Learner  # noqa: E402
from radar_zone_learner.core.params import DEFAULT_PARAMS  # noqa: E402
from radar_zone_learner.core.tracker import Tracker  # noqa: E402
from radar_zone_learner.core.types import (ContextState, FixedOffsetTime, FramesMessage, NodeStatus,  # noqa: E402
                                           ScheduleState, ZoneEvent, ZoneStates)
from radar_zone_learner.shell.topics import TopicMapper, build_topics  # noqa: E402
from replay.capture_replay import INPUT_EVENTS, TICK_MS, read_messages  # noqa: E402

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,32}$")
SHORT_S = 10.0                    # an occupancy period shorter than this is a short period
FLIP_S = 30.0                     # an off followed by an on within this is a flip
BASELINE_METRICS = ("flips_per_occ_h", "short_share", "gap_max_s", "hold_share", "occ_h", "periods", "enters", "frames_per_h",
                    "idle_share", "tracks", "gaps_over_ttl", "frames_lost")
BASELINE_FLOOR = {"flips_per_occ_h": 0.5, "short_share": 0.02, "gap_max_s": 1.0, "hold_share": 0.05, "occ_h": 0.25, "periods": 2.0,
                  "enters": 2.0, "frames_per_h": 50.0, "idle_share": 0.02, "tracks": 5.0, "gaps_over_ttl": 5.0, "frames_lost": 1.0}
CROSS_KEYS = ("periods", "short_periods", "flips", "occ_s", "edge_leaves", "hold_leaves", "door_leaves", "gaps", "gap_max_s")
CSV_COLUMNS = ("date", "verdict", "version", "frames", "frames_per_h", "idle_share", "tracks", "gaps_over_ttl", "frames_lost", "boots",
               "zones", "periods", "short_periods", "flips", "occ_h", "flips_per_occ_h", "short_share", "hold_share", "gap_max_s",
               "flags")


# ------------------------------------------------------------------ finding the days
def _is_day(p: Path) -> bool:
    return p.is_dir() and ((p / "quality.json").is_file() or any(p.glob("capture-*")))


def find_days(root: Path) -> list:
    """The day folders under ``root``, oldest first: root itself, its date-named children, or ``radar_zone_learner/daily`` below it."""
    if _is_day(root):
        return [root]
    for cand in (root, root / "daily", root / "radar_zone_learner" / "daily"):
        kids = sorted(k for k in cand.glob("*") if k.is_dir() and (DATE_RE.match(k.name) or _is_day(k))) if cand.is_dir() else []
        kids = [k for k in kids if _is_day(k)]
        if kids:
            return kids
    return []


def sanitize(zones: Optional[dict]) -> Optional[dict]:
    """Only the contract's counters (numbers) of zones with a plain id: a name or a coordinate in a file never reaches the report."""
    if zones is None:
        return None
    out = {}
    for zid, c in zones.items():
        if isinstance(zid, str) and ID_RE.match(zid) and isinstance(c, dict):
            out[zid] = {k: c[k] for k in th.COUNTERS if isinstance(c.get(k), (int, float)) and not isinstance(c.get(k), bool)}
    return out


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ the replay of one day
class _NoStats(Exception):
    """Internal: the batch is not parsed when the capture statistics are switched off."""


def _new_counters() -> dict:
    return {k: 0 for k in th.COUNTERS} | {"gap_max_s": 0.0, "occ_s": 0.0, "early_leaves": 0}


def zone_counters(events: list, t_end: Optional[int]) -> dict:
    """Per zone counters from the ZoneEvents ``(zone id, kind, via, t_dev_ms)`` in order. Also the occupied intervals (device ms)."""
    zones: dict = {}
    intervals: dict = {}
    open_at: dict = {}
    last_leave: dict = {}
    for zid, kind, via, t in events:
        c = zones.setdefault(zid, _new_counters())
        if kind == "enter":
            if zid in open_at:                       # an enter on an occupied zone: close the old period at this time
                _close(zones, intervals, zid, open_at.pop(zid), t)
            c["enters"] += 1
            c["periods"] += 1
            if zid in last_leave and 0 <= t - last_leave[zid] <= FLIP_S * 1000:
                c["flips"] += 1
            open_at[zid] = t
        elif kind == "leave":
            if zid in open_at:
                _close(zones, intervals, zid, open_at.pop(zid), t)
            last_leave[zid] = t
            key = {"edge": "edge_leaves", "hold_expired": "hold_leaves", "door_death": "door_leaves"}.get(via, "early_leaves")
            c[key] += 1
    for zid, t0 in list(open_at.items()):             # still occupied at the end of the capture
        _close(zones, intervals, zid, t0, max(t0, t_end if t_end is not None else t0))
    for c in zones.values():
        c["occ_s"] = round(c["occ_s"], 1)
    return {"zones": zones, "intervals": intervals}


def _close(zones, intervals, zid, t0, t1) -> None:
    c = zones[zid]
    dur = max(0.0, (t1 - t0) / 1000.0)
    c["occ_s"] += dur
    if dur < SHORT_S:
        c["short_periods"] += 1
    intervals.setdefault(zid, []).append((t0, t1))


def add_gaps(zones: dict, intervals: dict, det_gaps: list, ttl_ms: int) -> None:
    """A gap: no detection for ``ttl_ms`` (device ms, per boot) while the zone was occupied (approximation of the app's 'a member track
    vanished'). Its length runs to the end of the gap or the leave, whichever is first."""
    for zid, ivs in intervals.items():
        c = zones[zid]
        for a, b in det_gaps:
            for t0, t1 in ivs:
                if t0 <= a + ttl_ms < t1:
                    c["gaps"] += 1
                    c["gap_max_s"] = max(c["gap_max_s"], round((min(b, t1) - a) / 1000.0, 1))
                    break


def replay_day(files: list, state: Optional[dict], utc_offset_min: int = 0, node_prefix: str = "led_matrix_node", *,
               p6params=None, learner=None, carry: Optional[dict] = None, record: Optional[dict] = None, with_capture: bool = True) -> dict:
    """Replay the capture files through the real learner. Returns ``{"quality": {zones}, "capture": {...}, "notes": [...]}``.

    The keyword arguments are for ``replay/real_day_sweep.py`` and change nothing for the report: ``p6params`` (a ``P6Params``) builds the
    learner with other P6 parameters; ``learner`` replays through an existing learner (a chain of days; ``state`` is then ignored) and
    ``carry`` (a dict kept by the caller) remembers that its first inputs were sent; ``record`` (a dict) receives ``events`` (the
    ZoneEvents as ``(zone id, kind, via, t_dev_ms)``) and ``delays`` (``(zone id, seconds)``: the clear delay in force at every vanish of a
    member); ``with_capture=False`` skips the capture statistics (and so the gap counters), which is most of the cost."""
    p = DEFAULT_PARAMS
    notes = []
    tm = FixedOffsetTime(utc_offset_min * 60)
    extra = {} if p6params is None else {"p6params": p6params}
    if carry is None:
        carry = {}
    if learner is not None:
        carry.setdefault("started", False)
    if learner is None and state is not None:
        try:
            learner = Learner(p, tm, state=state, **extra)
        except Exception as exc:                          # a state of another version: replay from the capture only
            notes.append("state.json could not be loaded (%s): replayed from the capture only, so the learner has no zones" %
                         type(exc).__name__)
    if learner is None:
        learner = Learner(p, tm, **extra)
        if state is None:
            notes.append("no state.json: replayed from the capture only, so the learner has no zones")
    mapper = TopicMapper(build_topics(SimpleNamespace(node_prefix=node_prefix, discovery_prefix="homeassistant")))
    events: list = []
    last_t = [None]
    n_msgs = n_frames_msgs = 0
    batches = []                                          # (boot, t_ms, s, n, recv_ms, [(dev_ms, [(x_m, y_m)])])
    next_tick = None
    started = bool(carry.get("started"))
    bad_batches = 0
    if record is not None:
        ze = learner.zone_eval
        vanish = ze._vanish

        def _logged_vanish(z, tid, last_det, _v=vanish, _ze=ze):
            record.setdefault("delays", []).append((z.zid, _ze.delay_in_force(z.zid, z.kind)[0]))
            return _v(z, tid, last_det)
        ze._vanish = _logged_vanish

    def process(outs):
        for o in outs or ():
            if isinstance(o, ZoneEvent):
                events.append((o.id, o.kind, o.via, o.t_dev_ms))
            elif isinstance(o, ZoneStates):
                last_t[0] = o.t_dev_ms
    last_recv = None
    for f in files:
        for recv_ms, topic, payload in read_messages(f):
            n_msgs += 1
            if not started:                               # the capture holds frames only: the add-on's inputs are made up for it
                started = carry["started"] = True
                for ev in (NodeStatus(True, recv_ms), ScheduleState(None, None, None, recv_ms),
                           ContextState("home_empty", False, recv_ms)):
                    process(learner.handle(ev))
            if next_tick is None:
                next_tick = recv_ms
            while next_tick <= recv_ms:
                process(learner.tick(next_tick))
                next_tick += TICK_MS
            for ev in (e for e in mapper.map(topic, payload, False, recv_ms) if isinstance(e, INPUT_EVENTS)):
                if isinstance(ev, FramesMessage):
                    n_frames_msgs += 1
                    try:
                        if not with_capture:
                            raise _NoStats
                        b = parse_frames(ev.payload)
                    except _NoStats:
                        pass
                    except Exception:
                        bad_batches += 1
                    else:
                        batches.append((b.boot, b.t_ms, b.s, b.n, recv_ms,
                                        [(b.t_ms - fr.age_ms, [(t.x_mm / 1000.0, t.y_mm / 1000.0) for t in fr.targets])
                                         for fr in b.frames]))
                process(learner.handle(ev))
            last_recv = recv_ms
    if last_recv is not None:
        process(learner.tick(last_recv + 1))
    cap = capture_stats(batches, p, utc_offset_min) if with_capture else {"_det_gaps": []}
    cap["messages"] = n_msgs
    cap["frames_messages"] = n_frames_msgs
    cap["bad_lines"] = read_messages.bad
    cap["bad_batches"] = bad_batches
    zc = zone_counters(events, last_t[0])
    add_gaps(zc["zones"], zc["intervals"], cap.pop("_det_gaps"), p.ttl_ms)
    if record is not None:
        record["events"] = events
        if "_vanish" in vars(learner.zone_eval):                  # the logging hook goes away with the call
            del learner.zone_eval._vanish
    return {"quality": zc["zones"], "capture": cap, "notes": notes}


# ------------------------------------------------------------------ capture statistics (what analyze_capture.py prints)
def capture_stats(batches: list, p, utc_offset_min: int) -> dict:
    total = with_t = 0
    per_hour: dict = {}
    boots: list = []
    lost = jumps = seq_back = 0
    prev = None
    for boot, t_ms, s, n, recv_ms, frames in batches:
        total += n
        with_t += sum(1 for _, d in frames if d)
        hour = int(((recv_ms // 1000) + utc_offset_min * 60) // 3600)
        per_hour[hour] = per_hour.get(hour, 0) + n
        if prev is None or prev[0] != boot:
            if prev is not None or not boots:
                boots.append(boot)
        else:
            d = (s - prev[1]) & 0xFFFFFFFF
            if 0 < d < 0x80000000:
                lost += d
                jumps += 1
            elif d >= 0x80000000:
                seq_back += 1
        prev = (boot, (s + n) & 0xFFFFFFFF)
    by_boot: dict = {}
    for boot, t_ms, s, n, recv_ms, frames in batches:
        by_boot.setdefault(boot, []).extend(frames)
    det_gaps = []
    lifetimes = []
    gap_lens = []
    for boot, frames in by_boot.items():
        frames.sort(key=lambda a: a[0])
        with_det = [a[0] for a in frames if a[1]]
        for a, b in zip(with_det, with_det[1:]):
            if b - a > p.ttl_ms:
                det_gaps.append((a, b))
                gap_lens.append((b - a) / 1000.0)
        tracker = Tracker(p)
        samples: list = []
        per_track: dict = {}
        for dev, dets in frames:
            tracker.step(dev, dets, 0, None, samples)
            for tr, t, x, y in samples:
                lo_hi = per_track.setdefault(tr.id, [t, t])
                lo_hi[1] = t
            samples.clear()
        lifetimes += [(hi - lo) for lo, hi in per_track.values()]
    hours = sorted(per_hour)
    span_h = (hours[-1] - hours[0] + 1) if hours else 0
    fph = [per_hour.get(h, 0) for h in range(hours[0], hours[-1] + 1)] if hours else []
    life = sorted(lifetimes)
    return {
        "frames": total, "frames_with_target": with_t,
        "idle_share": round(1.0 - with_t / total, 4) if total else None,
        "moving_share": round(with_t / total, 4) if total else None,
        "hours_spanned": span_h, "hours_with_frames": len(hours),
        "frames_per_h": round(total / span_h, 1) if span_h else 0.0,
        "frames_per_hour_min": min(fph) if fph else 0, "frames_per_hour_max": max(fph) if fph else 0,
        "frames_per_local_hour": {str(h % 24): per_hour[h] for h in hours},
        "batches": len(batches), "boots": len(boots), "boot_changes": max(0, len(boots) - 1),
        "frames_lost": lost, "seq_gaps": jumps, "seq_back": seq_back,
        "gaps_over_ttl": len(gap_lens), "gap_longest_s": round(max(gap_lens), 1) if gap_lens else 0.0,
        "ttl_ms": p.ttl_ms,
        "tracks": len(life),
        "track_life_median_s": round(statistics.median(life), 1) if life else 0.0,
        "track_life_max_s": round(life[-1], 1) if life else 0.0,
        "tracks_under_3s": sum(1 for v in life if v < 3.0),
        "_det_gaps": det_gaps,
    }


# ------------------------------------------------------------------ judging
def pooled(zones: dict) -> dict:
    out = {k: 0 for k in th.COUNTERS}
    out["gap_max_s"] = 0.0
    for c in zones.values():
        for k in th.COUNTERS:
            v = c.get(k, 0)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                continue
            out[k] = max(out[k], v) if k == "gap_max_s" else out[k] + v
    out["occ_s"] = round(out["occ_s"], 1)
    return out


def day_metrics(primary: dict, cap: Optional[dict]) -> dict:
    pl = pooled(primary)
    m = th.zone_metrics(pl)
    out = {"flips_per_occ_h": round(m["flips_per_occ_h"], 3), "short_share": round(m["short_share"], 4),
           "gap_max_s": pl["gap_max_s"], "hold_share": round(m["hold_share"], 4), "occ_h": round(m["occ_h"], 3),
           "periods": pl["periods"], "enters": pl["enters"]}
    if cap:
        out.update(frames_per_h=cap["frames_per_h"], idle_share=cap["idle_share"], tracks=cap["tracks"],
                   gaps_over_ttl=cap["gaps_over_ttl"], frames_lost=cap["frames_lost"])
    return out


def crosscheck(app: dict, rep: dict) -> list:
    """Rows ``{key, app, replay, ok}`` of the pooled counters; a difference larger than the tolerance is not ok."""
    a, r = pooled(app), pooled(rep)
    rows = []
    for k in CROSS_KEYS:
        x, y = float(a[k]), float(r[k])
        tol = max(60.0 if k == "occ_s" else 3.0, 0.25 * max(x, y))
        rows.append({"key": k, "app": a[k], "replay": r[k], "ok": abs(x - y) <= tol})
    return rows


def make_baseline(day_metric_list: list) -> dict:
    metrics = {}
    for name in BASELINE_METRICS:
        vals = [d[name] for d in day_metric_list if isinstance(d.get(name), (int, float))]
        if not vals:
            continue
        med = statistics.median(vals)
        metrics[name] = {"median": round(med, 4), "mad": round(statistics.median([abs(v - med) for v in vals]), 4)}
    return {"days": len(day_metric_list), "complete": len(day_metric_list) >= th.BASELINE_MIN_DAYS, "k": th.BASELINE_MAD_K,
            "metrics": metrics}


def week_mix(dates: list) -> dict:
    """How many of the dates (``YYYY-MM-DD``) are weekend days (Saturday, Sunday) and how many weekdays; unreadable dates are not counted."""
    from datetime import date
    we = wd = 0
    for d in dates:
        try:
            if date.fromisoformat(d).weekday() >= 5:
                we += 1
            else:
                wd += 1
        except (TypeError, ValueError):
            pass
    return {"weekday_days": wd, "weekend_days": we}


MIX_WARNING = ("this baseline mixes %d weekday(s) and %d weekend day(s): the volume metrics (occ_h, periods, enters, tracks, frames_per_h) of a "
               "weekend day and of a weekday are judged against the same week, so one such flag on a Saturday or a Sunday means little; judge "
               "a baseline flag only when it comes on several days, or make the baseline from two full weeks (copy the daily folders before "
               "the app removes them)")


def baseline_flags(metrics: dict, baseline: dict) -> list:
    out = []
    for name, ref in (baseline.get("metrics") or {}).items():
        v = metrics.get(name)
        if not isinstance(v, (int, float)) or not isinstance(ref, dict):
            continue
        med, mad = float(ref.get("median", 0)), float(ref.get("mad", 0))
        scale = max(mad, 0.05 * abs(med), BASELINE_FLOOR.get(name, 0.0))
        if abs(v - med) > th.BASELINE_MAD_K * scale:
            out.append(th.Flag("baseline", "", name, v, "%g +- %g" % (med, round(th.BASELINE_MAD_K * scale, 3)),
                               "%s = %g is outside your first week (median %g, tolerance +- %g)" % (
                                   name, v, med, round(th.BASELINE_MAD_K * scale, 3))))
    return out


def verdict_of(flags: list) -> str:
    if any(f["code"] in th.CHECK_CODES for f in flags):
        return "CHECK"
    if sum(1 for f in flags if f["code"] == "baseline") >= 3:
        return "CHECK"
    return "WATCH" if flags else "OK"


VERDICT_TEXT = {
    "OK": "nothing unusual in the newest day; nothing to do",
    "WATCH": "something is slightly off; nothing to do unless it comes back for several days",
    "CHECK": "please look at the flags below; if they repeat, send me the daily folder",
}


def process_day(folder: Path, prev: Optional[dict], baseline: Optional[dict], utc_offset_min: int, node_prefix: str,
                steady: bool = True) -> dict:
    qj = _read_json(folder / "quality.json")
    state = _read_json(folder / "state.json")
    files = sorted(f for f in folder.glob("capture-*") if f.is_file())
    date = qj.get("date") if isinstance(qj, dict) else None
    date = date if isinstance(date, str) and DATE_RE.match(date) else re.sub(r"[^0-9A-Za-z_.-]", "_", folder.name)[:40]
    version = qj.get("version") if isinstance(qj, dict) else None
    version = version if isinstance(version, str) and re.match(r"^[0-9A-Za-z._+-]{1,20}$", version) else None
    day = {"date": date, "version": version, "files": len(files), "notes": []}
    app = sanitize(th.zones_of(qj))
    rep = None
    if files:
        rep = replay_day(files, state if isinstance(state, dict) else None, utc_offset_min, node_prefix)
        day["capture"] = rep["capture"]
        day["notes"] += rep["notes"]
        day["replay_quality"] = rep["quality"]
    else:
        day["notes"].append("no capture file in the folder: capture statistics and replay skipped")
    if app is None:
        day["notes"].append("no usable quality.json: the counters below are the replay's own")
    day["app_quality"] = app
    primary = app if app is not None else (rep["quality"] if rep else {})
    day["source"] = "app" if app is not None else ("replay" if rep else "none")
    if app is not None and rep is not None:
        day["crosscheck"] = crosscheck(app, rep["quality"])
        bad = [r["key"] for r in day["crosscheck"] if not r["ok"]]
        if bad and (state is not None):
            day["notes"].append("the app's counters and the replay differ in: %s (the replay starts from the end-of-day state and has "
                                "no knowledge of the app's own timing; small differences are normal)" % ", ".join(bad))
    day["metrics"] = day_metrics(primary, day.get("capture"))
    flags = th.evaluate_zones(primary, prev.get("primary") if prev else None, judge_unused=prev is not None)
    if day.get("capture"):
        flags += th.lost_flag(day["capture"]["frames_lost"], steady)
    if "crosscheck" in day and sum(1 for r in day["crosscheck"] if not r["ok"]) >= 3:
        flags.append(th.Flag("crosscheck", "", "crosscheck", "differs", "agrees", "the app's counters and the offline replay disagree"))
    if baseline:
        flags += baseline_flags(day["metrics"], baseline)
    day["flags"] = [dict(f) for f in flags]
    day["verdict"] = verdict_of(day["flags"])
    day["primary"] = primary
    return day


# ------------------------------------------------------------------ output
def _f(v, nd=2):
    if isinstance(v, float):
        return ("%." + str(nd) + "f") % v
    return "-" if v is None else str(v)


def render_md(days: list, verdict: str, args_note: str) -> str:
    L = ["# Radar Zone Learner: daily quality report", "",
         "Days: %d (%s to %s). %s" % (len(days), days[0]["date"], days[-1]["date"], args_note),
         "Counts and statistics only: no positions, no zone names (zone ids only).", "",
         "## Thresholds (every flag is a WARN)", "", "| Code | Rule |", "|---|---|"]
    L += ["| %s | %s |" % (c, t) for c, t in th.TABLE]
    L += ["", "## Overview", "", "| Date | Verdict | Frames/h | Idle share | Tracks | Gaps > ttl | Frames lost | Boots | Zones | Periods | Flips |"
          " Occ h | Flags |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for d in days:
        c, m = d.get("capture") or {}, d["metrics"]
        pl = pooled(d["primary"])
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %d | %s | %s | %s | %d |" % (
            d["date"], d["verdict"], _f(c.get("frames_per_h")), _f(c.get("idle_share")), _f(c.get("tracks")),
            _f(c.get("gaps_over_ttl")), _f(c.get("frames_lost")), _f(c.get("boots")), len(d["primary"]), pl["periods"], pl["flips"],
            _f(m["occ_h"]), len(d["flags"])))
    for d in days:
        L += ["", "## %s: %s" % (d["date"], d["verdict"]), "", "App version: %s. Counters from the %s." % (
            d.get("version") or "unknown", {"app": "app (quality.json)", "replay": "offline replay", "none": "nothing"}[d["source"]])]
        for n in d["notes"]:
            L.append("- note: " + n)
        c = d.get("capture")
        if c:
            L += ["", "Capture: %d frames in %d batches (%.1f per hour over %d h, %d h with frames; min %d, max %d per hour); %.1f %% idle, "
                  "%.1f %% with a target. Detection gaps longer than ttl (%d ms): %d (longest %.1f s). Tracks: %d (median life %.1f s, "
                  "longest %.1f s, %d under 3 s). Boots: %d, boot changes %d, frames lost %d in %d sequence gaps." % (
                      c["frames"], c["batches"], c["frames_per_h"], c["hours_spanned"], c["hours_with_frames"],
                      c["frames_per_hour_min"], c["frames_per_hour_max"], 100 * (c["idle_share"] or 0), 100 * (c["moving_share"] or 0),
                      c["ttl_ms"], c["gaps_over_ttl"], c["gap_longest_s"], c["tracks"], c["track_life_median_s"], c["track_life_max_s"],
                      c["tracks_under_3s"], c["boots"], c["boot_changes"], c["frames_lost"], c["seq_gaps"])]
        zs = d["primary"]
        if zs:
            L += ["", "| Zone | Periods | Short | Flips | Edge | Hold | Door | Gaps | Gap max s | Occ h | Flips/occ h |", "|---|---|---|---|---|---|---|---|---|---|---|"]
            for zid in sorted(zs):
                z = zs[zid]
                m = th.zone_metrics(z)
                L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %.2f | %.2f |" % (
                    zid, z.get("periods", 0), z.get("short_periods", 0), z.get("flips", 0), z.get("edge_leaves", 0),
                    z.get("hold_leaves", 0), z.get("door_leaves", 0), z.get("gaps", 0), _f(z.get("gap_max_s", 0)), m["occ_h"],
                    m["flips_per_occ_h"]))
        else:
            L += ["", "No zones in this day's counters."]
        if d.get("crosscheck"):
            L += ["", "Cross-check, app against replay (pooled over zones): " + "; ".join(
                "%s %s/%s%s" % (r["key"], _f(r["app"], 1), _f(r["replay"], 1), "" if r["ok"] else " (differs)") for r in d["crosscheck"])]
    L += ["", "## Flags", ""]
    flags = [(d["date"], f) for d in days for f in d["flags"]]
    if flags:
        for date, f in flags:
            L.append("- %s [%s] %s. %s" % (date, f["code"], f["text"], th.ADVICE.get(f["code"], "")))
    else:
        L.append("None.")
    L += ["", "VERDICT: %s - %s (newest day %s; %d of %d days flagged)" % (
        verdict, VERDICT_TEXT[verdict], days[-1]["date"], sum(1 for d in days if d["flags"]), len(days)), ""]
    return "\n".join(L)


def csv_rows(days: list) -> list:
    rows = []
    for d in days:
        c, m = d.get("capture") or {}, d["metrics"]
        pl = pooled(d["primary"])
        rows.append({"date": d["date"], "verdict": d["verdict"], "version": d.get("version") or "", "frames": c.get("frames", ""),
                     "frames_per_h": c.get("frames_per_h", ""), "idle_share": c.get("idle_share", ""), "tracks": c.get("tracks", ""),
                     "gaps_over_ttl": c.get("gaps_over_ttl", ""), "frames_lost": c.get("frames_lost", ""), "boots": c.get("boots", ""),
                     "zones": len(d["primary"]), "periods": pl["periods"], "short_periods": pl["short_periods"], "flips": pl["flips"],
                     "occ_h": m["occ_h"], "flips_per_occ_h": m["flips_per_occ_h"], "short_share": m["short_share"],
                     "hold_share": m["hold_share"], "gap_max_s": pl["gap_max_s"], "flags": " ".join(sorted({f["code"] for f in d["flags"]}))})
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="daily_report.py", allow_abbrev=False, description="Daily quality report of the Radar Zone Learner.")
    ap.add_argument("path", help="a daily folder, a folder of daily folders, or the share path")
    ap.add_argument("--out", default="daily_report_out", help="output folder (default ./daily_report_out)")
    ap.add_argument("--baseline", default=None, help="baseline JSON to compare with (or to write with --make-baseline)")
    ap.add_argument("--make-baseline", action="store_true", help="write the baseline from the first %d days instead of comparing" %
                    th.BASELINE_MIN_DAYS)
    ap.add_argument("--utc-offset-min", type=int, default=0, help="local time = UTC + this many minutes (hour labels, the learner's clock)")
    ap.add_argument("--node-prefix", default="led_matrix_node")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    root = Path(args.path)
    folders = find_days(root) if root.is_dir() else []
    if not folders:
        print("usage error: no daily folder (quality.json or capture-*) found under %s" % root, file=sys.stderr)
        return 2
    out = Path(args.out)
    baseline = None
    if args.baseline and not args.make_baseline:
        baseline = _read_json(Path(args.baseline))
        if not isinstance(baseline, dict):
            print("usage error: cannot read the baseline %s (make it with --make-baseline)" % args.baseline, file=sys.stderr)
            return 2
    days: list = []
    prev = None
    for fo in folders:
        d = process_day(fo, prev if prev and _consecutive(prev["date"], fo.name) else None, baseline, args.utc_offset_min, args.node_prefix)
        days.append(d)
        prev = d
        print("%s: %s (%d flags)" % (d["date"], d["verdict"], len(d["flags"])))
    out.mkdir(parents=True, exist_ok=True)
    if args.make_baseline:
        first = days[: th.BASELINE_MIN_DAYS]
        bl = make_baseline([d["metrics"] for d in first])
        bl["from"], bl["to"] = first[0]["date"], first[-1]["date"]
        bl.update(week_mix([d["date"] for d in first]))
        bl["mixed_week"] = bool(bl["weekday_days"] and bl["weekend_days"])
        target = Path(args.baseline) if args.baseline else out / "baseline.json"
        target.write_text(json.dumps(bl, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print("baseline of %d day(s)%s written to %s" % (bl["days"], "" if bl["complete"] else " (fewer than %d: not complete)" % th.BASELINE_MIN_DAYS,
                                                           target))
        if bl["mixed_week"]:
            print("WARNING: " + MIX_WARNING % (bl["weekday_days"], bl["weekend_days"]))
    verdict = days[-1]["verdict"]
    note = "Baseline: %s." % (args.baseline if baseline else "none")
    if baseline and baseline.get("mixed_week"):
        note += " Warning: " + MIX_WARNING % (baseline.get("weekday_days", 0), baseline.get("weekend_days", 0)) + "."
    stamp = days[-1]["date"]
    md = render_md(days, verdict, note)
    (out / ("daily_report_%s.md" % stamp)).write_text(md, encoding="utf-8", newline="\n")
    public = [{k: v for k, v in d.items() if k != "primary"} for d in days]
    (out / ("daily_report_%s.json" % stamp)).write_text(json.dumps({
        "thresholds": {c: t for c, t in th.TABLE}, "verdict": verdict, "days": public}, indent=1, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    with open(out / "trend.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(csv_rows(days))
    print("VERDICT: %s - %s" % (verdict, VERDICT_TEXT[verdict]))
    for d in days:
        for f in d["flags"]:
            print("  %s [%s] %s" % (d["date"], f["code"], f["text"]))
    print("report: %s" % (out / ("daily_report_%s.md" % stamp)))
    return 0


def _consecutive(a: str, b: str) -> bool:
    from datetime import date, timedelta
    try:
        return date.fromisoformat(b) - date.fromisoformat(a) == timedelta(days=1)
    except ValueError:
        return False


if __name__ == "__main__":
    sys.exit(main())

"""READ-ONLY checks of the running Radar Zone Learner app over MQTT. Nothing is published, no entity or state is changed.

    set RZL_MQTT_HOST, RZL_MQTT_PORT, RZL_MQTT_USER, RZL_MQTT_PASSWORD in your shell, then
    python live_check.py [--prefix led_matrix_node] [--window 60] [--expect-version 0.7.3] [--quality | --quality-only]

Reads the retained topics of the app (status, state, attributes) and watches the node's frames topic for ``--window`` seconds.
Every attribute name below exists in the add-on's code (core/learner.py ``_attributes``, shell/service.py ``attributes``,
shell/p4.py, p6.py, p7.py); a name that is missing from the attributes is a SKIP with a note, never a FAIL.

``frames_lost`` and ``seq_gaps`` are judged as DELTAS: the app publishes its attributes when its state changes and at least every
5 minutes (``status_period_ms``), so a short window usually holds no second publish. The window therefore also measures the
node's stream independently: the frames topic is read here and every batch's ``s`` is compared with the end of the previous one
(same boot id), which gives the gaps of the link as this client sees them. A long-lived absolute value only warns.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))      # python -I drops the script folder from sys.path
import common
import thresholds as th
from common import REAL_PREFIX, Bus, Report

LIMITS = {"rss_mb": 60.0, "cpu_pct_1h": 5.0}
ZERO_TOP = ("core_errors", "nightly_errors", "p7_shell_errors", "zone_shell_errors", "tuning_write_errors", "queue_dropped")
ZERO_INGEST = ("parse_errors", "bad_seq", "bad_time")
DELTA_INGEST = ("frames_lost", "seq_gaps")


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def stream_gaps(bus: Bus, frames_topic: str, since: float) -> dict:
    """Continuity of the frames topic as received since ``since``: batches, lost frames (sum of the seq jumps ahead inside one
    boot id), the number of jumps, boot id changes and the longest silence between two batches."""
    batches = lost = jumps = boots = 0
    longest = 0.0
    prev = None                      # (boot, end seq, time)
    first_boot = None
    for m in bus.messages(frames_topic, since):
        try:
            o = json.loads(m.text)
            b, s, n = o["b"], int(o["s"]), int(o["n"])
        except (ValueError, KeyError, TypeError):
            continue
        batches += 1
        if prev is not None:
            longest = max(longest, m.t - prev[2])
            if b != prev[0]:
                boots += 1
            else:
                d = (s - prev[1]) & 0xFFFFFFFF
                if 0 < d < 0x80000000:
                    lost += d
                    jumps += 1
        elif first_boot is None:
            first_boot = b
        prev = (b, (s + n) & 0xFFFFFFFF, m.t)
    return {"batches": batches, "lost_frames": lost, "jumps": jumps, "boot_changes": boots, "longest_silence_s": round(longest, 1)}


def _int(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def quality_checks(attr: dict, report: Report, state_path: Optional[Path] = None, now: Optional[datetime] = None,
                   now_ts: Optional[float] = None) -> None:
    """The everyday quality section (``--quality``), WARN-only: nothing here can fail. The thresholds are ``autotest/thresholds.py``, the
    same table ``replay/daily_report.py`` uses. An attribute that does not exist is a SKIP. ``state_path`` (JSON, default
    ``autotest/out/quality_state.json``) remembers the ``daily_exports`` count between runs so that 'increases day by day' can be judged."""
    now = now or datetime.now()
    now_ts = time.time() if now_ts is None else now_ts
    yday = attr.get("zone_quality_yesterday")
    today = attr.get("zone_quality_today")
    yz = th.zones_of(yday)
    tz = th.zones_of(today)
    # yesterday: a full day
    if yday is None:
        report.skipped("quality yesterday", "no attribute zone_quality_yesterday (the app is older than 0.7.3?)")
    elif yz is None:
        report.skipped("quality yesterday", "zone_quality_yesterday has not the expected shape")
    else:
        want = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        got = yday.get("date")
        if got != want:
            report.warned("quality yesterday is for %s" % want, "the attribute holds the day %r" % got, value=got, threshold=want)
        _report_flags(report, "quality yesterday", th.evaluate_zones(yz), "%d zone(s)" % len(yz))
        for zid in sorted(yz):
            if isinstance(yz[zid], dict):
                report.info("yesterday zone %s" % zid, json.dumps({k: yz[zid].get(k) for k in th.COUNTERS}, sort_keys=True))
    # today: a partial day, so 'nobody came' is judged only late in the evening
    if today is None:
        report.skipped("quality today", "no attribute zone_quality_today")
    elif tz is None:
        report.skipped("quality today", "zone_quality_today has not the expected shape")
    else:
        late = now.hour >= th.UNUSED_TODAY_AFTER_HOUR
        flags = th.evaluate_zones(tz, yz, judge_unused=late and yz is not None)
        _report_flags(report, "quality today", flags, "%d zone(s)%s" % (len(tz), "" if late else ", day not over"))
    # the exports
    n = attr.get("daily_exports")
    if n is None:
        report.skipped("daily_exports increases day by day", "no attribute daily_exports")
    elif _int(n) is None:
        report.skipped("daily_exports increases day by day", "daily_exports is not a number")
    else:
        _export_age(report, int(n), state_path, now_ts)
    ref = attr.get("daily_export_refused")
    if ref is None:
        report.skipped("daily_export_refused is 0", "no attribute daily_export_refused")
    elif _int(ref) is None:
        report.skipped("daily_export_refused is 0", "daily_export_refused is not a number")
    elif ref == 0:
        report.passed("daily_export_refused is 0", value=0)
    else:
        report.warned("daily_export_refused is 0", "the app refused %d export(s): %s" % (ref, th.ADVICE["export"]), value=ref, threshold="0")


def _report_flags(report: Report, label: str, flags: list, what: str) -> None:
    if not flags:
        report.passed("%s within the thresholds" % label, what)
    for f in flags:
        report.warned("%s: %s" % (label, f["code"]), "%s. %s" % (f["text"], th.ADVICE.get(f["code"], "")), value=f["value"],
                      threshold=str(f["limit"]))


def _export_age(report: Report, n: int, state_path: Optional[Path], now_ts: float) -> None:
    path = Path(state_path) if state_path else common.HERE / "out" / "quality_state.json"
    try:
        prev = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prev = None
    name = "daily_exports increases day by day"
    if not isinstance(prev, dict) or _int(prev.get("daily_exports")) is None or not isinstance(prev.get("changed_ts"), (int, float)):
        rec = {"daily_exports": n, "changed_ts": now_ts, "seen_ts": now_ts}
        report.info(name, "first run: count %d recorded in %s; judged from the next run" % (n, path.name), value=n)
    else:
        rec = {"daily_exports": n, "changed_ts": prev["changed_ts"], "seen_ts": now_ts}
        if n > prev["daily_exports"]:
            rec["changed_ts"] = now_ts
            report.passed(name, "%d -> %d since the last run" % (prev["daily_exports"], n), value=n)
        elif n < prev["daily_exports"]:
            rec["changed_ts"] = now_ts                      # the counter restarted (app restart): measure from now
            report.info(name, "the counter went down (%d -> %d): the app restarted; measuring from now" % (prev["daily_exports"], n),
                        value=n)
        else:
            age_h = (now_ts - rec["changed_ts"]) / 3600.0
            if age_h > th.EXPORT_MAX_AGE_H:
                report.warned(name, "no new export for %.0f h (limit %g h): %s" % (age_h, th.EXPORT_MAX_AGE_H, th.ADVICE["export"]),
                              value="%.0f h" % age_h, threshold="<= %g h" % th.EXPORT_MAX_AGE_H)
            else:
                report.passed(name, "unchanged at %d for %.0f h (limit %g h)" % (n, age_h, th.EXPORT_MAX_AGE_H), value=n)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rec), encoding="utf-8", newline="\n")
    except OSError:
        pass


def run_quality_only(bus: Bus, report: Report, prefix: str = REAL_PREFIX, state_path: Optional[Path] = None,
                     now: Optional[datetime] = None) -> None:
    T = common.build_topics(prefix)
    got = bus.read_retained([T.learner_attr], wait_s=4.0)
    try:
        attr = json.loads(got.get(T.learner_attr) or "")
    except ValueError:
        attr = None
    if not isinstance(attr, dict):
        report.failed("status attributes readable", "no JSON object on %s" % T.learner_attr)
        return
    quality_checks(attr, report, state_path, now)


def run_checks(bus: Bus, report: Report, prefix: str = REAL_PREFIX, expect_version: Optional[str] = None,
               window_s: float = 60.0, quality: bool = False, state_path: Optional[Path] = None) -> None:
    T = common.build_topics(prefix)
    # 1. the retained topics
    got = bus.read_retained([T.learner_status, T.learner_state, T.learner_attr, T.node_status, T.zone_availability,
                             T.radar_observing], wait_s=4.0)
    status = got.get(T.learner_status, "").strip()
    report.check("app status topic online", status == "online", "%s = %r" % (T.learner_status, status or None), status or None)
    node = got.get(T.node_status, "").strip()
    state = got.get(T.learner_state, "").strip()
    if node == "online":
        report.check("learner state is 'learning' while the node is online", state == "learning", value=state or None,
                     threshold="learning")
    else:
        report.skipped("learner state is 'learning' while the node is online",
                       "node status is %r on %s (state %r)" % (node or None, T.node_status, state or None))
    raw = got.get(T.learner_attr)
    try:
        attr0 = json.loads(raw) if raw else None
    except ValueError:
        attr0 = None
    if not isinstance(attr0, dict):
        report.failed("status attributes readable", "no JSON object on %s" % T.learner_attr)
        return
    report.passed("status attributes readable", "%d keys" % len(attr0))

    if quality:
        quality_checks(attr0, report, state_path)

    # 2. version
    want = expect_version or common.app_version()
    ver = attr0.get("version")
    report.check("version matches %s" % ("--expect-version" if expect_version else "the repo's APP_VERSION"), ver == want,
                 value=ver, threshold=want)

    # 3. observing and node_online
    for key in ("observing", "node_online"):
        if key not in attr0:
            report.skipped("attribute %s is true" % key, "no such attribute")
        elif node == "online":
            report.check("attribute %s is true" % key, attr0[key] is True, value=attr0[key])
        else:
            report.skipped("attribute %s is true" % key, "node status %r" % (node or None))

    # 4. counts
    for key, label in (("zones_total", "zones"), ("zones_live", "zones live"), ("zones_occupied", "zones occupied"),
                       ("review_items", "review items")):
        if key in attr0:
            report.info("%s (%s)" % (label, key), value=attr0[key])
        else:
            report.skipped("%s (%s)" % (label, key), "no such attribute")

    # 5. resources
    for key, lim in LIMITS.items():
        v = _num(attr0.get(key))
        if v is None:
            report.skipped("%s < %g" % (key, lim), "attribute missing or null")
        else:
            report.check("%s < %g" % (key, lim), v < lim, value=v, threshold="< %g" % lim)

    # 6. error counters
    for key in ZERO_TOP:
        if key not in attr0:
            report.skipped("%s is 0" % key, "no such attribute")
        else:
            report.check("%s is 0" % key, attr0[key] == 0, value=attr0[key])
    ing = attr0.get("ingest") if isinstance(attr0.get("ingest"), dict) else {}
    for key in ZERO_INGEST:
        if key not in ing:
            report.skipped("ingest.%s is 0" % key, "no such counter")
        else:
            report.check("ingest.%s is 0" % key, ing[key] == 0, value=ing[key])
    for key in ("mqtt_reconnects", "payload_oversize", "boots", "censor_events"):
        v = attr0.get(key, ing.get(key))
        if v is not None:
            report.info(key, value=v)
    lm = attr0.get("last_mark")
    report.info("last_mark", json.dumps(lm, sort_keys=True) if lm else "none")

    # 7. deltas over the window
    t_start = bus.now()
    bus.subscribe(T.learner_attr, T.frames)
    bus.sleep(window_s)
    attrs = []
    for m in bus.messages(T.learner_attr, t_start):
        try:
            o = json.loads(m.text)
        except ValueError:
            continue
        if isinstance(o, dict) and isinstance(o.get("ingest"), dict):
            attrs.append(o)
    sg = stream_gaps(bus, T.frames, t_start)
    report.info("frames stream seen by this client in %.0f s" % window_s, json.dumps(sg, sort_keys=True))
    if sg["batches"] == 0:
        report.skipped("node stream is continuous", "no batch on %s in %.0f s (node off, night window, or wrong --prefix)" % (
            T.frames, window_s))
    else:
        report.check("node stream is continuous (no seq gap, no reboot in the window)",
                     sg["jumps"] == 0 and sg["boot_changes"] == 0, value="%d gaps (%d frames), %d boot changes" % (
                         sg["jumps"], sg["lost_frames"], sg["boot_changes"]), threshold="0")
        report.check("no silence longer than 15 s between batches", sg["longest_silence_s"] <= 15.0,
                     value="%.1f s" % sg["longest_silence_s"], threshold="<= 15 s")
    for key in DELTA_INGEST:
        v0 = ing.get(key)
        if not isinstance(v0, int):
            report.skipped("ingest.%s does not rise" % key, "no such counter")
            continue
        if attrs:
            d = attrs[-1]["ingest"].get(key, v0) - v0
            report.check("ingest.%s does not rise in %.0f s" % (key, window_s), d == 0, value="+%d (now %d)" % (
                d, attrs[-1]["ingest"].get(key, v0)), threshold="+0")
        else:
            note = "the app published no new attributes in the window (it does so on a state change and every 5 min)"
            if v0 > 0:
                report.warned("ingest.%s is %d (long-lived absolute value)" % (key, v0),
                              note + "; the stream check above is the delta. Run again with --window 330 for the app's own delta")
            else:
                report.passed("ingest.%s is 0" % key, note)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="live_check.py", allow_abbrev=False, description=__doc__.split("\n\n")[0])
    ap.add_argument("--prefix", default=REAL_PREFIX, help="the node prefix the app listens to (default %(default)s)")
    ap.add_argument("--window", type=float, default=60.0, help="seconds to watch for deltas (default 60)")
    ap.add_argument("--expect-version", default=None, help="the version the app must report (default: the repo's APP_VERSION)")
    ap.add_argument("--quality", action="store_true", help="also judge the everyday quality counters (zone_quality_*, daily_exports); WARN only")
    ap.add_argument("--quality-only", action="store_true", help="only the quality section, no window (a few seconds)")
    ap.add_argument("--out", default=None, help="folder for live_check_<stamp>.txt/.json (default autotest/out)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return common.EXIT_USAGE if exc.code else 0
    try:
        bus = common.connect_bus_from_env()
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return common.EXIT_USAGE
    report = Report("live_check", {"prefix": args.prefix, "window_s": args.window})
    try:
        if args.quality_only:
            run_quality_only(bus, report, args.prefix)
        else:
            run_checks(bus, report, args.prefix, args.expect_version, args.window, quality=args.quality)
    finally:
        bus.close()
    out = Path(args.out) if args.out else common.HERE / "out"
    txt, _ = report.write(out, "live_check_" + common.utc_stamp())
    print(report.render())
    print("report: %s" % txt)
    return report.exit_code()


if __name__ == "__main__":
    sys.exit(main())

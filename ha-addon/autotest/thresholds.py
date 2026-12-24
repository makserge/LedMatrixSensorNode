"""The quality thresholds of the everyday test, in ONE place (stdlib only).

Imported by ``autotest/live_check.py --quality`` and by ``radar_zone_learner/replay/daily_report.py`` so that both judge a day with the
same numbers. Everything here is WARN-only: a flag never fails a run, it only asks the owner to look (verdict WATCH or CHECK).

The input is the per-zone counter dict of the app (``zone_quality_today``/``zone_quality_yesterday`` ``["zones"]``, ``quality.json``)::

    {"<zone id>": {"periods", "short_periods", "flips", "edge_leaves", "hold_leaves", "door_leaves", "gaps", "gap_max_s",
                   "occ_s", "enters"}}

No positions, no zone names: only zone ids and counts.
"""
from __future__ import annotations

from typing import Optional

# ------------------------------------------------------------------ the thresholds (the table at the top of every report)
FLIPS_PER_OCC_HOUR_MAX = 24.0      # an off followed by an on within 30 s, per occupied hour (0.7.4: was 6, a guess that flagged every real day;
                                   # a real zone does 5 to 18 with the 0.7.4 rules, 7 real days, see TEST_EVERYDAY.md section 4)
FLIPS_MIN_OCC_H = 0.5              # the rate is taken over at least this many occupied hours (a short day cannot make a huge rate)
SHORT_SHARE_MAX = 0.70             # occupancy periods under 10 s, as a share of all periods (0.7.4: was 0.20; a real zone: 0.19 to 0.60)
SHORT_SHARE_MIN_PERIODS = 5        # the share is judged from this many periods on
GAP_MAX_S_MAX = 120.0              # longest time a member track was missing while the zone was occupied (0.7.4: was 15; real still people are lost
                                   # for 30 to 99 s, the zone's own clear delay is 40 to 100 s: only a loss beyond that is news)
FRAMES_LOST_MAX = 0                # frames lost in steady state (capture sequence gaps within one boot)
HOLD_SHARE_MAX = 0.50              # share of leaves that came only from the hold timer (not seen leaving)
HOLD_MIN_LEAVES = 4                # the share is judged from this many leaves on
OCC_H_MAX = 20.0                   # occupied hours per zone and day
GHOST_MIN_PERIODS = 60             # 0.7.4: a ghost zone has at least this many periods a day ...
GHOST_SHORT_SHARE = 0.70           # ... of which at least this share is shorter than 10 s (the real false zone: 72 to 91 %; the brief said 75) ...
GHOST_MAX_OCC_H = 1.0              # ... while it is occupied less than this many hours a day
EXPORT_MAX_AGE_H = 36.0            # the last daily export must not be older than this
UNUSED_TODAY_AFTER_HOUR = 20       # live: "nothing occupied today" is judged only after this local hour
BASELINE_MAD_K = 3.0               # baseline mode: outside median +- this many median absolute deviations
BASELINE_MIN_DAYS = 7              # the baseline is made from this many days

COUNTERS = ("periods", "short_periods", "flips", "edge_leaves", "hold_leaves", "door_leaves", "gaps", "gap_max_s", "occ_s", "enters")

# (code, plain-language rule) in the order of the report's threshold table
TABLE = (
    ("flips", "flips per occupied hour > %g (an off followed by an on within 30 s: the zone flickers)" % FLIPS_PER_OCC_HOUR_MAX),
    ("short", "short periods (< 10 s) > %d %% of the periods (from %d periods on)" % (round(100 * SHORT_SHARE_MAX), SHORT_SHARE_MIN_PERIODS)),
    ("gap", "gap_max_s > %g (the radar lost a person inside the zone for longer than that)" % GAP_MAX_S_MAX),
    ("lost", "frames lost > %d in steady state (the stream from the node has holes)" % FRAMES_LOST_MAX),
    ("hold", "hold-leave share > %d %% of the leaves (from %d leaves on): the zone mostly turns off by timer, not by seeing the person go"
     % (round(100 * HOLD_SHARE_MAX), HOLD_MIN_LEAVES)),
    ("ghost", "ghost zone: at least %d periods a day, at least %d %% of them under 10 s, and occupied under %g h a day (the zone flickers on "
              "something that is not a person; its flips and short flags are then not repeated)" % (
                  GHOST_MIN_PERIODS, round(100 * GHOST_SHORT_SHARE), GHOST_MAX_OCC_H)),
    ("occ", "a zone occupied > %g h per day (a ghost or a stuck zone)" % OCC_H_MAX),
    ("unused", "no occupancy at all for a zone that was used the day before"),
    ("export", "the last daily export is older than %g h, or the app refused an export (live check only)" % EXPORT_MAX_AGE_H),
    ("crosscheck", "report only: three or more of the app's counters differ from the offline replay of the same capture"),
    ("baseline", "a metric outside the median +- %g median absolute deviations of the first %d days (only with a baseline file)"
     % (BASELINE_MAD_K, BASELINE_MIN_DAYS)),
)

# what to do, by flag code (used by the reports and TEST_EVERYDAY.md)
ADVICE = {
    "flips": "the zone turns off and on again within seconds: lights would flicker. Send the daily folder.",
    "short": "many very short occupancies: passers-by or noise are turning the zone on. Send the daily folder.",
    "gap": "the radar lost a person inside the zone for a long time. Send the daily folder if it repeats.",
    "lost": "frames were lost between the node and Home Assistant (Wi-Fi or broker). Nothing to do unless it repeats every day.",
    "hold": "the zone mostly clears by its timer, not by seeing the person leave. Nothing to do unless it repeats.",
    "ghost": "ghost zone: probably a reflection or a mark made on a ghost; remove it in the review device (Advanced list > Remove zone).",
    "occ": "a zone was occupied almost all day: a ghost target or a stuck zone. Send the daily folder.",
    "unused": "a zone that was used yesterday saw nobody today: away, or the zone broke. Nothing to do if you were away.",
    "export": "the daily export is late or refused. Check that the switch 'Daily export' is on and the share has space.",
    "crosscheck": "the app's own counters and the offline replay disagree. Send the daily folder once.",
    "baseline": "this day differs from your first week. Nothing to do if it was an unusual day; send the daily folder if it repeats.",
}

# severity: CHECK when any of these is flagged on the newest day, WATCH for the others
CHECK_CODES = frozenset(("flips", "short", "gap", "occ", "export", "ghost"))


class Flag(dict):
    """A flag as a plain dict (JSON-ready): code, zone ("" for the whole day), metric, value, limit, text."""

    def __init__(self, code: str, zone: str, metric: str, value, limit, text: str) -> None:
        super().__init__(code=code, zone=zone, metric=metric, value=value, limit=limit, text=text)


def _n(v, default=0.0):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def zone_metrics(c: dict) -> dict:
    """The derived numbers of one zone's counters."""
    periods = _n(c.get("periods"))
    occ_s = _n(c.get("occ_s"))
    leaves = _n(c.get("edge_leaves")) + _n(c.get("hold_leaves")) + _n(c.get("door_leaves"))
    return {
        "periods": periods,
        "occ_h": occ_s / 3600.0,
        "flips_per_occ_h": _n(c.get("flips")) / max(occ_s / 3600.0, FLIPS_MIN_OCC_H),
        "short_share": (_n(c.get("short_periods")) / periods) if periods else 0.0,
        "hold_share": (_n(c.get("hold_leaves")) / leaves) if leaves else 0.0,
        "leaves": leaves,
        "gap_max_s": _n(c.get("gap_max_s")),
    }


def is_ghost(m: dict) -> bool:
    """A flickering zone that is hardly ever really occupied (``m`` = ``zone_metrics``)."""
    return (m["periods"] >= GHOST_MIN_PERIODS and m["short_share"] >= GHOST_SHORT_SHARE and m["occ_h"] < GHOST_MAX_OCC_H)


def evaluate_zones(zones: dict, previous: Optional[dict] = None, judge_unused: bool = True) -> list:
    """Threshold flags of one day's per-zone counters. ``previous`` is the day before (for the 'unused' rule)."""
    out = []
    for zid in sorted(zones):
        c = zones[zid]
        if not isinstance(c, dict):
            continue
        m = zone_metrics(c)
        ghost = is_ghost(m)
        if ghost:
            out.append(Flag("ghost", zid, "periods", int(m["periods"]), ">=%d, %d %% short" % (GHOST_MIN_PERIODS, round(100 * GHOST_SHORT_SHARE)),
                            "zone %s: ghost zone, %d periods in a day, %.0f %% of them under 10 s, occupied only %.2f h" % (
                                zid, m["periods"], 100 * m["short_share"], m["occ_h"])))
        if m["flips_per_occ_h"] > FLIPS_PER_OCC_HOUR_MAX and not ghost:
            out.append(Flag("flips", zid, "flips_per_occ_h", round(m["flips_per_occ_h"], 2), FLIPS_PER_OCC_HOUR_MAX,
                            "zone %s: %.1f flips per occupied hour (limit %g)" % (zid, m["flips_per_occ_h"], FLIPS_PER_OCC_HOUR_MAX)))
        if m["periods"] >= SHORT_SHARE_MIN_PERIODS and m["short_share"] > SHORT_SHARE_MAX and not ghost:
            out.append(Flag("short", zid, "short_share", round(m["short_share"], 3), SHORT_SHARE_MAX,
                            "zone %s: %.0f %% of the periods are under 10 s (limit %.0f %%)" % (
                                zid, 100 * m["short_share"], 100 * SHORT_SHARE_MAX)))
        if m["gap_max_s"] > GAP_MAX_S_MAX:
            out.append(Flag("gap", zid, "gap_max_s", round(m["gap_max_s"], 1), GAP_MAX_S_MAX,
                            "zone %s: a person was missing for %.0f s inside the zone (limit %g s)" % (zid, m["gap_max_s"], GAP_MAX_S_MAX)))
        if m["leaves"] >= HOLD_MIN_LEAVES and m["hold_share"] > HOLD_SHARE_MAX:
            out.append(Flag("hold", zid, "hold_share", round(m["hold_share"], 3), HOLD_SHARE_MAX,
                            "zone %s: %.0f %% of the leaves came from the hold timer (limit %.0f %%)" % (
                                zid, 100 * m["hold_share"], 100 * HOLD_SHARE_MAX)))
        if m["occ_h"] > OCC_H_MAX:
            out.append(Flag("occ", zid, "occ_h", round(m["occ_h"], 2), OCC_H_MAX,
                            "zone %s: occupied %.1f h in one day (limit %g h)" % (zid, m["occ_h"], OCC_H_MAX)))
    if judge_unused and previous:
        for zid in sorted(previous):
            p = previous[zid]
            if not isinstance(p, dict) or _n(p.get("periods")) <= 0:
                continue
            c = zones.get(zid)
            if isinstance(c, dict) and _n(c.get("periods")) <= 0 and _n(c.get("occ_s")) <= 0:
                out.append(Flag("unused", zid, "periods", 0, ">0 the day before",
                                "zone %s was used the day before and saw nobody this day" % zid))
    return out


def lost_flag(frames_lost, steady: bool = True) -> list:
    if steady and isinstance(frames_lost, (int, float)) and frames_lost > FRAMES_LOST_MAX:
        return [Flag("lost", "", "frames_lost", int(frames_lost), FRAMES_LOST_MAX,
                     "%d frames lost in steady state (limit %d)" % (frames_lost, FRAMES_LOST_MAX))]
    return []


def zones_of(block) -> Optional[dict]:
    """The ``zones`` dict of a ``zone_quality_*`` attribute or quality.json, or None when it has not the contract's shape."""
    if isinstance(block, dict) and isinstance(block.get("zones"), dict):
        return block["zones"]
    return None

"""Replay real exported days through the REAL learner for named VARIANTS and compare them (counts only).

    python -I -B replay/real_day_sweep.py <daily folders path> --utc-offset-min 60 [--variants V [V ...]] [--chain]
                                          [--from DATE] [--to DATE] [--zones ID,ID] [--jobs N] [--no-relearn] [--gaps] [--out DIR]

Input: the folders the app writes once a day (``replay/daily_report.py`` documents them): ``capture-*.jsonl`` (frames), ``state.json`` (copied at
about 04:00 of the NEXT day, after the nightly run), ``quality.json``. The path is one folder, the ``daily`` folder or the share.

A VARIANT is a set of P6 parameters, written as ``part+part+...``; the FIRST variant is the baseline of the 'extra on-time' column
(the default is ``base``, the parameters of this version). A part is one of:

* ``base``            nothing changed;
* ``old-delay``       the 0.7.3 learned-delay rule (p95, no factor, no extra, no cap); ``old-leave`` the 0.7.2 leave rule (1 of 1);
* ``leave:KofN``      the leave rule, e.g. ``leave:5of5`` (``leave_k`` and ``leave_n``);
* ``fixed:SECONDS``   a fixed clear delay in every zone (``zone6.tune[zid].cd``, as the owner's 'Clear delay' number does); ``fixed:90@l0001``
                      only in the listed zones;
* ``p6:key=v,key=v``  any ``P6Params`` fields, e.g. ``p6:learn_quantile=0.99,delay_mult=1.5,delay_extra_s=20``.

Per variant one table: per zone the periods, short periods (< 10 s), flips (back on within 30 s), bounces (an edge leave followed by an
enter into the same zone within 5 s), hold leaves, edge leaves, occupied seconds, the extra on-time against the baseline variant, and the
mean and the 95th percentile of the clear delay the learner had in force at every vanish of a member (the delay it used).

Two modes. The default replays every day on its own, starting from the state of the day BEFORE (``state.json`` of the previous folder: the
state at the start of the day; the first folder uses its own). ``--chain`` replays all days in order in ONE learner, starting from the state
of the first day's predecessor and carrying the learner across the nightly runs (03:30 local, driven by the replayed time exactly as in the
app), so the learned delay is learned by the variant's own rule day after day. Unless ``--no-relearn`` is given, the learned delay stored in
the starting state is first recomputed from the stored hidden spells by the variant's rule, so the rule acts from the first minute.

Gap counters (``gaps``, ``gap_max_s``: a member vanished and came back) are computed only with ``--gaps`` (the capture statistics are most of
the cost); they are the offline replay's approximation, as in ``daily_report.py``.
Privacy: only counts and zone ids are printed or written; the raw positions stay where they are. Read-only on the input.
Exit code: 0 done, 2 usage error or no day found.
"""
from __future__ import annotations

import sys
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADDON))                                  # radar_zone_learner and replay import
sys.path.insert(0, str(ADDON.parent / "autotest"))             # daily_report imports thresholds

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
from concurrent.futures import ProcessPoolExecutor  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from typing import Optional  # noqa: E402

from radar_zone_learner.core import zoneinfo  # noqa: E402
from radar_zone_learner.core.learner import Learner  # noqa: E402
from radar_zone_learner.core.params import DEFAULT_P6, DEFAULT_PARAMS, P6Params  # noqa: E402
from radar_zone_learner.core.types import FixedOffsetTime  # noqa: E402
from replay import daily_report as DR  # noqa: E402

BOUNCE_MS = 5000                  # an edge leave and an enter into the same zone within this: a bounce
COLUMNS = ("periods", "short", "flips", "bounces", "hold", "edge", "occ_s")
MAX_JOBS = 4
PRESETS = {
    "base": {},
    "old-delay": {"learn_quantile": 0.95, "delay_mult": 1.0, "delay_extra_s": 0, "delay_cap_s": 0},
    "old-leave": {"leave_k": 1, "leave_n": 1},
}
_ZID = re.compile(r"^[zl][0-9]{4,}$")


class VariantError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class Variant:
    name: str
    p6: dict                      # P6Params field overrides
    fixed: Optional[int] = None   # a fixed clear delay (seconds)
    fixed_zones: tuple = ()       # () = every zone

    def params(self) -> P6Params:
        return dataclasses.replace(DEFAULT_P6, **self.p6) if self.p6 else DEFAULT_P6


def _num(text: str):
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            raise VariantError("not a number: %r" % text) from None


def parse_variant(spec: str) -> Variant:
    """``part+part+...`` (see the module docstring). Raises ``VariantError`` for anything unknown."""
    fields = {f.name: f for f in dataclasses.fields(P6Params)}
    p6: dict = {}
    fixed = None
    zones: tuple = ()
    for part in spec.split("+"):
        part = part.strip()
        m = re.match(r"^leave:(\d+)of(\d+)$", part)
        if part in PRESETS:
            p6.update(PRESETS[part])
        elif m:
            k, n = int(m.group(1)), int(m.group(2))
            if not 1 <= k <= n <= 16:
                raise VariantError("leave:KofN needs 1 <= K <= N <= 16, got %r" % part)
            p6.update(leave_k=k, leave_n=n)
        elif part.startswith("fixed:"):
            body, _, zl = part[6:].partition("@")
            fixed = int(_num(body))
            if not DEFAULT_P6.tune_delay_min_s <= fixed <= DEFAULT_P6.tune_delay_max_s:
                raise VariantError("fixed delay %d s is outside %d..%d s" % (fixed, DEFAULT_P6.tune_delay_min_s, DEFAULT_P6.tune_delay_max_s))
            zones = tuple(z for z in zl.split(",") if z)
            if any(not _ZID.match(z) for z in zones):
                raise VariantError("bad zone id in %r" % part)
        elif part.startswith("p6:"):
            for kv in part[3:].split(","):
                key, eq, val = kv.partition("=")
                if not eq or key not in fields or fields[key].name == "delay_default_s":
                    raise VariantError("unknown P6 parameter in %r" % part)
                p6[key] = _num(val)
                if isinstance(fields[key].default, float):
                    p6[key] = float(p6[key])
        else:
            raise VariantError("unknown variant part %r" % part)
    try:
        dataclasses.replace(DEFAULT_P6, **p6)
    except TypeError as exc:
        raise VariantError(str(exc)) from None
    return Variant(spec, p6, fixed, zones)


# ------------------------------------------------------------------ helpers
def find_z6(o):
    """The ``zone6`` dict inside a state (wherever the state keeps it)."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "zone6" and isinstance(v, dict):
                return v
            r = find_z6(v)
            if r is not None:
                return r
    return None


def prepare_state(state: dict, var: Variant, relearn: bool) -> dict:
    """The variant's start: its fixed delays, and the learned delays recomputed from the stored spells by its rule."""
    z6 = find_z6(state)
    if z6 is None:
        return state
    p6 = var.params()
    if relearn:
        for zid, e in (z6.get("delay") or {}).items():
            if not isinstance(e, dict):
                continue
            cd = zoneinfo.learned_delay(e.get("sp") or [], p6)
            if cd is None:
                e.pop("cd", None)
            else:
                e["cd"] = cd
    if var.fixed is not None:
        ids = var.fixed_zones or sorted(set(z6.get("delay", {})) | set(z6.get("tune", {})) | set(state_zone_ids(state)))
        for zid in ids:
            z6.setdefault("tune", {}).setdefault(zid, {})["cd"] = var.fixed
    return state


def state_zone_ids(state: dict) -> list:
    """Ids of the zones a state knows (labels ``l....`` and confirmed zones ``z....``), found by their record keys."""
    out = []

    def walk(o):
        if isinstance(o, dict):
            zid = o.get("zid") if isinstance(o.get("zid"), str) else (o.get("id") if isinstance(o.get("id"), str) else None)
            if zid and _ZID.match(zid) and "cells" in o:
                out.append(zid)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(state)
    return sorted(set(out))


def bounces(events: list, gap_ms: int = BOUNCE_MS) -> dict:
    """Per zone: an edge leave followed by an enter into the same zone within ``gap_ms``."""
    last, out = {}, {}
    for zid, kind, via, t in events:
        if kind == "leave" and via == "edge":
            last[zid] = t
        elif kind == "enter":
            t0 = last.pop(zid, None)
            if t0 is not None and 0 <= t - t0 <= gap_ms:
                out[zid] = out.get(zid, 0) + 1
    return out


def nearest_rank(values: list, q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return float(s[min(max(int(math.ceil(round(q * len(s), 9))), 1), len(s)) - 1])


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _day_after(a: str, b: str) -> bool:
    try:
        return date.fromisoformat(b) - date.fromisoformat(a) == timedelta(days=1)
    except ValueError:
        return False


def _before(name: str) -> str:
    try:
        return (date.fromisoformat(name) - timedelta(days=1)).isoformat()
    except ValueError:
        return ""


# ------------------------------------------------------------------ one variant
def run_variant(spec: str, folders: list, start_folders: list, utc_offset_min: int, chain: bool, relearn: bool, node_prefix: str,
                gaps: bool = False) -> dict:
    """Replay ``folders`` (Path list) for the variant; ``start_folders`` = the folder whose state starts each day (independent mode) or the
    one that starts the chain (``[folder]``). Returns ``{"variant", "days": [{date, zones: {zid: {...}}}], "delays": {zid: [seconds]}}``."""
    var = parse_variant(spec)
    p6 = var.params()
    out_days = []
    delays: dict = {}
    learner = None
    carry: dict = {}
    for i, fo in enumerate(folders):
        files = sorted(f for f in fo.glob("capture-*") if f.is_file())
        rec: dict = {}
        if chain:
            if learner is None:
                state = _read(start_folders[0] / "state.json")
                if not isinstance(state, dict):
                    raise VariantError("no readable state.json in %s" % start_folders[0])
                learner = Learner(DEFAULT_PARAMS, FixedOffsetTime(utc_offset_min * 60), state=prepare_state(state, var, relearn), p6params=p6)
            res = DR.replay_day(files, None, utc_offset_min, node_prefix, learner=learner, carry=carry, record=rec, with_capture=gaps)
        else:
            state = _read(start_folders[i] / "state.json")
            if not isinstance(state, dict):
                raise VariantError("no readable state.json in %s" % start_folders[i])
            res = DR.replay_day(files, prepare_state(state, var, relearn), utc_offset_min, node_prefix, p6params=p6, record=rec,
                                with_capture=gaps)
        b = bounces(rec.get("events", []))
        zones = {}
        for zid, c in res["quality"].items():
            zones[zid] = {"periods": c["periods"], "short": c["short_periods"], "flips": c["flips"], "bounces": b.get(zid, 0),
                          "hold": c["hold_leaves"], "edge": c["edge_leaves"], "occ_s": c["occ_s"]}
            if gaps:
                zones[zid].update(gaps=c["gaps"], gap_max_s=c["gap_max_s"])
        for zid, d in rec.get("delays", []):
            delays.setdefault(zid, []).append(d)
        cds = {}
        if learner is not None:
            z6 = learner.zone6.delay
            cds = {zid: e.get("cd") for zid, e in z6.items() if isinstance(e, dict) and e.get("cd") is not None}
        out_days.append({"date": fo.name, "zones": zones, "notes": res["notes"], "learned_cd_end_of_day": cds})
    return {"variant": spec, "chain": chain, "days": out_days, "delays": delays}


def _run_variant_args(a: tuple) -> dict:
    return run_variant(*a)


# ------------------------------------------------------------------ totals and tables
def totals(run: dict) -> dict:
    """Per zone: the sums of the counters over the days, the vanish count and the mean and p95 of the delay in force."""
    out: dict = {}
    for d in run["days"]:
        for zid, c in d["zones"].items():
            t = out.setdefault(zid, {k: 0 for k in COLUMNS})
            for k in COLUMNS:
                t[k] += c[k]
            if "gaps" in c:
                t["gaps"] = t.get("gaps", 0) + c["gaps"]
                t["gap_max_s"] = max(t.get("gap_max_s", 0.0), c["gap_max_s"])
    for zid, t in out.items():
        t["occ_s"] = round(t["occ_s"], 1)
        dl = run["delays"].get(zid, [])
        t["vanishes"] = len(dl)
        t["delay_mean_s"] = round(sum(dl) / len(dl), 1) if dl else None
        t["delay_p95_s"] = nearest_rank(dl, 0.95) if dl else None
    return out


def render_table(run: dict, base: Optional[dict], zones: Optional[set]) -> list:
    tot = totals(run)
    btot = totals(base) if base is not None else None
    gaps = any("gaps" in t for t in tot.values())
    L = ["", "### %s%s" % (run["variant"], "  (baseline)" if base is run else ""), "",
         "| Zone | Periods | Short | Flips | Bounces | Hold leaves | Edge leaves | Occupied s | Extra on-time s | Delay mean s | Delay p95 s |"
         + (" Gaps | Gap max s |" if gaps else ""),
         "|---|---|---|---|---|---|---|---|---|---|---|" + ("---|---|" if gaps else "")]
    for zid in sorted(tot):
        if zones and zid not in zones:
            continue
        t = tot[zid]
        extra = "-" if btot is None or zid not in btot else "%+.0f" % (t["occ_s"] - btot[zid]["occ_s"])
        L.append("| %s | %d | %d | %d | %d | %d | %d | %.0f | %s | %s | %s |" % (
            zid, t["periods"], t["short"], t["flips"], t["bounces"], t["hold"], t["edge"], t["occ_s"], extra,
            "-" if t["delay_mean_s"] is None else "%.1f" % t["delay_mean_s"],
            "-" if t["delay_p95_s"] is None else "%.0f" % t["delay_p95_s"]) + (" %d | %.0f |" % (t["gaps"], t["gap_max_s"]) if gaps else ""))
    return L


def render_all(runs: list, header: str, zones: Optional[set]) -> str:
    L = ["# Real-day sweep", "", header, "", "Counts only (no positions). The first variant is the baseline of 'Extra on-time'."]
    for r in runs:
        L += render_table(r, runs[0], zones)
    L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------ main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="real_day_sweep.py", allow_abbrev=False,
                                 description="Replay real exported days through the learner for named variants.")
    ap.add_argument("path", help="a daily folder, a folder of daily folders, or the share path")
    ap.add_argument("--utc-offset-min", type=int, default=0, help="local time = UTC + this many minutes (the learner's clock; 60 = CET)")
    ap.add_argument("--variants", nargs="+", default=["base"], help="variants (default: base); the first is the baseline")
    ap.add_argument("--chain", action="store_true", help="one learner for all days in order (the nightly runs carry the learned state)")
    ap.add_argument("--from", dest="date_from", default=None, help="first date to replay (YYYY-MM-DD)")
    ap.add_argument("--to", dest="date_to", default=None, help="last date to replay (YYYY-MM-DD)")
    ap.add_argument("--zones", default=None, help="print only these zone ids (comma separated)")
    ap.add_argument("--jobs", type=int, default=1, help="worker processes, one variant each (default 1, at most %d)" % MAX_JOBS)
    ap.add_argument("--gaps", action="store_true", help="also count the gaps (a member vanished and came back): slower")
    ap.add_argument("--no-relearn", action="store_true", help="keep the learned delay stored in the starting state")
    ap.add_argument("--node-prefix", default="led_matrix_node")
    ap.add_argument("--out", default=None, help="write sweep.md and sweep.json here")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    root = Path(args.path)
    every = DR.find_days(root) if root.is_dir() else []
    if not every:
        print("usage error: no daily folder (quality.json or capture-*) found under %s" % root, file=sys.stderr)
        return 2
    folders = [f for f in every if (not args.date_from or f.name >= args.date_from) and (not args.date_to or f.name <= args.date_to)]
    folders = [f for f in folders if any(f.glob("capture-*"))]
    if not folders:
        print("usage error: no day with capture files in the chosen range", file=sys.stderr)
        return 2
    try:
        for spec in args.variants:
            parse_variant(spec)
    except VariantError as exc:
        print("usage error: %s" % exc, file=sys.stderr)
        return 2
    by_name = {f.name: f for f in every}
    notes = []
    if args.chain:
        first = folders[0]
        pred = by_name.get(_before(first.name))
        start = [pred if pred is not None else first]
        if pred is None:
            notes.append("no predecessor folder for %s: the chain starts from its own state.json" % first.name)
        for a, b in zip(folders, folders[1:]):
            if not _day_after(a.name, b.name):
                notes.append("days %s and %s are not consecutive: the chain carries the learner over the hole" % (a.name, b.name))
    else:
        start = []
        for f in folders:
            pred = by_name.get(_before(f.name))
            start.append(pred if pred is not None else f)
            if pred is None:
                notes.append("%s has no predecessor folder: it starts from its own state.json" % f.name)
    jobs = [(spec, folders, start, args.utc_offset_min, args.chain, not args.no_relearn, args.node_prefix, args.gaps) for spec in args.variants]
    try:
        if args.jobs > 1 and len(jobs) > 1:
            with ProcessPoolExecutor(max_workers=min(args.jobs, MAX_JOBS, len(jobs))) as ex:
                runs = list(ex.map(_run_variant_args, jobs))
        else:
            runs = [_run_variant_args(j) for j in jobs]
    except VariantError as exc:
        print("usage error: %s" % exc, file=sys.stderr)
        return 2
    header = "Days: %d (%s to %s), mode: %s, relearn: %s." % (
        len(folders), folders[0].name, folders[-1].name, "chain (one learner)" if args.chain else "each day on its own",
        "no" if args.no_relearn else "yes")
    if notes:
        header += " Notes: " + " ".join(notes)
    zones = {z for z in (args.zones or "").split(",") if z} or None
    text = render_all(runs, header, zones)
    print(text)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "sweep.md").write_text(text, encoding="utf-8", newline="\n")
        (out / "sweep.json").write_text(json.dumps({"header": header, "runs": [
            {"variant": r["variant"], "chain": r["chain"], "days": r["days"], "totals": totals(r)} for r in runs]},
            indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print("written: %s" % (out / "sweep.md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

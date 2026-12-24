"""Automatic learning about map zones (part B): leave delays and ignore areas. ``mapports.LearningPort`` says how it is called.

It has no path to ``map.json``; its only file is ``<data>/map/learn.json``, written through the ``save`` callable it is given. It changes
two things and nothing else, both only through ``overrides``: the leave delay of a zone with "Auto-adjust" and spots of a radar that are
ignored. What the owner typed or undid wins.

**Leave delay.** An *absence* is the time between the last sighting in a zone and the next one. While the delay D runs it shows as a
``HiddenSpell``; a longer one is the time between a "left" and the next "entered" event. The delay is raised when 3 of the last 20
absences longer than D / 2 (the short ones, when the radar lost
somebody who sat still, say nothing about D and are many) ended between D and 2 D (the light went off shortly before somebody was back), and lowered by a fifth after 40 absences
without one between 0.8 D and 2 D (0.8 D, because a return there would be missed by the shorter delay and it would be raised again), but never
below what the owner typed: most short absences are somebody who sits still, and the light would go off on him. A delay that had to be raised
again after it was lowered stays.

**Ignore areas.** A spot where a track appears without walking in, stays within 0.5 m, for 2 h in all on 3 days, and near which nobody
ever walked in or out. "Near" is generous on purpose: ignoring a real person is worse than keeping a ghost.
"""
from __future__ import annotations

import logging
import math
from typing import Callable, Optional

from .mapports import NullLearning
from .maptypes import SOURCE_ID_RE, ZONE_ID_RE, Adjustment, IgnoreArea, Overrides

log = logging.getLogger("radar_zone_learner.maplearn")

SCHEMA = 1
DELAY_LO_S, DELAY_HI_S = 10, 900
ABSENCE_MIN_S = 10                    # shorter: the radar lost a detection, nobody was away
RAISE_K, RAISE_N = 3, 20
LOWER_N, LOWER_BY = 40, 0.8
ABSENCES_KEPT = 200
STILL_SPAN_M = 0.5
SPOT_R_M = 0.4
SPOT_NEED_S, SPOT_NEED_DAYS = 2 * 3600, 3
SPOT_KEEP_DAYS = 14
SPOTS_MAX = 40                        # per source
AREAS_MAX = 12                        # per source
WALK_CELL_M = 0.4
WALK_NEAR_M, WALK_SPAN_MAX_M = 0.8, 1.5
NIGHTLY_S = 4 * 3600                  # local time of day
SAVE_EVERY_MS = 600_000
ADJUSTMENTS_MAX = 60


def nice(secs: float) -> int:
    """Up to a number a person would type."""
    step = 5 if secs <= 60 else 15 if secs <= 300 else 30
    return int(math.ceil(secs / step - 1e-9) * step)


def span_text(secs: float) -> str:
    secs = int(round(secs))
    if secs < 120 and secs != 60:
        return f"{secs} s"
    if secs % 60 == 0 or secs >= 600:
        return f"{round(secs / 60)} min"
    return f"{secs // 60} min {secs % 60} s"


def _finite(*values) -> bool:
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def _empty() -> dict:
    return {"schema": SCHEMA, "version": 0, "seq": 0, "night": None, "zones": {}, "sources": {}, "adjustments": []}


def _checked(data: object) -> dict:
    """A stored state, or an empty one. All or nothing: half a state would be worse than none."""
    try:
        if data["schema"] != SCHEMA:
            raise ValueError
        out = _empty()
        for k in ("version", "seq"):
            if type(data[k]) is not int or data[k] < 0:
                raise ValueError
            out[k] = data[k]
        if data["night"] is not None and type(data["night"]) is not int:
            raise ValueError
        out["night"] = data["night"]
        for zid, z in data["zones"].items():
            lo, hi, delay = z["min"], z["max"], z["delay"]
            if (not ZONE_ID_RE.match(zid) or type(z["typed"]) is not int or z["mode"] not in ("auto", "fixed")
                    or not (delay is None or (type(delay) is int and DELAY_LO_S <= delay <= DELAY_HI_S))
                    or not all(v is None or type(v) is int for v in (lo, hi)) or not _finite(*z["absences"])):
                raise ValueError
            if delay is not None and delay < z["typed"]:                      # made by an earlier rule
                delay = None
            out["zones"][zid] = {"typed": z["typed"], "mode": z["mode"], "delay": delay, "min": lo, "max": hi,
                                 "absences": list(z["absences"])[-ABSENCES_KEPT:]}
        for sid, s in data["sources"].items():
            if not SOURCE_ID_RE.match(sid):
                raise ValueError
            areas = [{"id": str(a["id"]), "x": a["x"], "y": a["y"]} for a in s["areas"]]
            spots = [{k: p[k] for k in ("x", "y", "secs", "days", "unseen")} for p in s["spots"]]
            walks = [list(w) for w in s["walks"]]
            never = [list(p) for p in s["never"]]
            if (not all(_finite(a["x"], a["y"]) for a in areas) or not all(_finite(p["x"], p["y"], p["secs"], p["unseen"], *p["days"])
                                                                          for p in spots)
                    or not all(len(w) == 4 and _finite(*w) for w in walks) or not all(len(p) == 2 and _finite(*p) for p in never)):
                raise ValueError
            out["sources"][sid] = {"areas": areas[:AREAS_MAX], "spots": spots[:SPOTS_MAX], "walks": walks, "never": never}
        for a in data["adjustments"]:
            rec = {"id": a["id"], "ms": a["ms"], "text": a["text"], "why": a["why"], "zone": a["zone"], "source": a["source"],
                   "undone": a["undone"] is True, "can_undo": a["can_undo"] is True, "before": a["before"], "after": a["after"]}
            if (type(rec["ms"]) is not int or not all(isinstance(rec[k], str) for k in ("id", "text", "why"))
                    or not all(rec[k] is None or type(rec[k]) is int for k in ("before", "after"))
                    or not all(rec[k] is None or isinstance(rec[k], str) for k in ("zone", "source"))):
                raise ValueError
            out["adjustments"].append(rec)
        return out
    except (KeyError, TypeError, ValueError, AttributeError):
        if data is not None:
            log.warning("learn.json is not as expected: learning about the map starts again")
        return _empty()


class MapLearning(NullLearning):
    def __init__(self, time_model, load: Callable[[], Optional[dict]], save: Callable[[dict], None]) -> None:
        self.time_model = time_model
        self._save = save
        self._d = _checked(load())
        self._names: dict = {}                      # zone or source id -> name
        self._doc_seen = False
        self._left: dict = {}                       # zone id -> (ms of the last sighting, D then)
        self._dirty = False                         # something to write some time
        self._urgent = False                        # something to write now
        self._saved_ms: Optional[int] = None
        self._overrides = Overrides()
        self._adjustments: tuple = ()
        self._publish()

    # ------------------------------------------------------------ what others read
    def overrides(self) -> Overrides:
        return self._overrides

    def adjustments(self) -> tuple:
        return self._adjustments

    def _publish(self, changed: bool = False) -> None:
        if changed:
            self._d["version"] += 1
            self._dirty = self._urgent = True
        self._overrides = Overrides(
            self._d["version"],
            {zid: z["delay"] for zid, z in self._d["zones"].items() if z["delay"] is not None and z["delay"] != z["typed"]},
            {sid: tuple(IgnoreArea(a["id"], a["x"], a["y"], SPOT_R_M) for a in s["areas"]) for sid, s in self._d["sources"].items()
             if s["areas"]})
        self._adjustments = tuple(Adjustment(a["id"], a["ms"], a["text"], a["why"], a["zone"], a["source"], a["undone"],
                                             a["can_undo"] and not a["undone"]) for a in reversed(self._d["adjustments"]))

    # ------------------------------------------------------------ the document
    def set_map(self, doc: Optional[dict], now_ms: int) -> None:
        if doc is None and not self._doc_seen:
            return
        self._doc_seen = True
        doc = doc or {}
        zones, sources = doc.get("zones", ()), doc.get("sources", ())
        self._names = {x["id"]: x["name"] for x in (*zones, *sources)}
        old, new = self._d["zones"], {}
        changed = False
        for z in zones:
            typed, mode = z["leave"]["after_s"], z["leave"]["after_mode"]
            rec = old.get(z["id"])
            if rec is None or rec["typed"] != typed or rec["mode"] != mode:          # the number the owner typed counts from now on
                if rec is not None:
                    changed = changed or rec["delay"] is not None
                    self._void(zone=z["id"])
                rec = {"typed": typed, "mode": mode, "delay": None, "min": None, "max": None, "absences": []}
                self._dirty = True
            new[z["id"]] = rec
        ids = {s["id"] for s in sources}
        gone = [zid for zid in old if zid not in new], [sid for sid in self._d["sources"] if sid not in ids]
        for zid in gone[0]:
            changed = True
            self._left.pop(zid, None)
            self._forget(zone=zid)
        for sid in gone[1]:
            changed = True
            del self._d["sources"][sid]
            self._forget(source=sid)
        self._d["zones"] = new
        self._publish(changed)

    def _void(self, **what) -> None:
        """Lines that stay to be read but cannot be undone any more."""
        (key, value), = what.items()
        for a in self._d["adjustments"]:
            if a[key] == value:
                a["can_undo"] = False

    def _forget(self, **what) -> None:
        (key, value), = what.items()
        self._d["adjustments"] = [a for a in self._d["adjustments"] if a[key] != value]

    def _note(self, prefix: str, now_ms: int, text: str, why: str, **more) -> str:
        self._d["seq"] += 1
        rec = {"id": f"{prefix}-{self._d['seq']}", "ms": now_ms, "text": text, "why": why, "zone": None, "source": None, "undone": False,
               "can_undo": True, "before": None, "after": None, **more}
        self._d["adjustments"] = (self._d["adjustments"] + [rec])[-ADJUSTMENTS_MAX:]
        return rec["id"]

    # ------------------------------------------------------------ leave delay
    def on_events(self, events, now_ms: int) -> None:
        for ev in events:
            z = self._d["zones"].get(ev.zone)
            if z is None:
                continue
            if ev.kind == "leave":
                d = z["delay"] or z["typed"]
                waited = d * 1000 if ev.due_ms <= ev.at_ms else 0            # the hold is over: the last sighting was D earlier
                self._left[ev.zone] = (ev.at_ms - waited, d)
                continue
            left = self._left.pop(ev.zone, None)
            if left is not None and left[1] == (z["delay"] or z["typed"]):
                self._absence(ev.zone, z, (ev.at_ms - left[0]) / 1000.0, now_ms)

    def on_spells(self, spells) -> None:
        for s in spells:
            z = self._d["zones"].get(s.zone)
            # A longer one is counted with the events, if the zone was really left (another sensor may have held it).
            if z is not None and s.secs <= (z["delay"] or z["typed"]):
                self._absence(s.zone, z, s.secs, s.at_ms)

    def _absence(self, zid: str, z: dict, secs: float, now_ms: int) -> None:
        if z["mode"] != "auto" or not secs >= ABSENCE_MIN_S:
            return
        z["absences"] = (z["absences"] + [round(min(secs, 86400.0), 1)])[-ABSENCES_KEPT:]
        self._dirty = True
        d, typed, got = z["delay"] or z["typed"], z["typed"], z["absences"]
        lo, hi = max(DELAY_LO_S, typed), min(DELAY_HI_S, 3 * typed)
        if z["min"] is not None:
            lo = max(lo, z["min"])
        if z["max"] is not None:
            hi = min(hi, z["max"])
        recent = [s for s in got if s > d / 2][-RAISE_N:]
        soon = [s for s in recent if d < s <= 2 * d]
        if len(soon) >= RAISE_K:
            new = min(hi, nice(1.1 * max(soon)))
            why = f"In {len(soon)} of the last {len(recent)} longer absences the person was back within {span_text(max(soon))}."
            if new > d:
                if any(a["zone"] == zid and not a["undone"] and a["can_undo"] and a["before"] > a["after"] for a in self._d["adjustments"]):
                    z["min"] = new
                self._set_delay(zid, z, d, new, why, now_ms)
        elif len(got) >= LOWER_N and not any(LOWER_BY * d < s <= 2 * d for s in got[-LOWER_N:]):
            new = max(lo, nice(LOWER_BY * d))
            if new < d:
                self._set_delay(zid, z, d, new, f"In the last {LOWER_N} absences nobody was back between {span_text(LOWER_BY * d)} and "
                                f"{span_text(2 * d)}.", now_ms)

    def _set_delay(self, zid: str, z: dict, old: int, new: int, why: str, now_ms: int) -> None:
        z["delay"], z["absences"] = new, []
        self._note("d-" + zid, now_ms, f"{self._names.get(zid, zid)}: leave delay {span_text(old)} to {span_text(new)}", why, zone=zid,
                   before=old, after=new)
        self._publish(True)

    # ------------------------------------------------------------ ignore areas
    def _source(self, sid: str) -> dict:
        return self._d["sources"].setdefault(sid, {"areas": [], "spots": [], "walks": [], "never": []})

    def on_tracks(self, tracks) -> None:
        for t in tracks:
            if t.source not in self._names or not _finite(t.x_m, t.y_m, t.span_m):
                continue
            day = self.time_model.local(t.end_ms).date_ord
            s = self._source(t.source)
            self._dirty = True
            if t.walked_in or t.walked_out:
                cx, cy = round(t.x_m / WALK_CELL_M), round(t.y_m / WALK_CELL_M)
                for w in s["walks"]:
                    if w[0] == cx and w[1] == cy:
                        w[2], w[3] = max(w[2], round(t.span_m, 2)), max(w[3], day)
                        break
                else:
                    s["walks"].append([cx, cy, round(t.span_m, 2), day])
                continue
            secs = (t.end_ms - t.start_ms) / 1000.0
            if t.span_m > STILL_SPAN_M or secs <= 0:
                continue
            near = min(s["spots"], key=lambda p: math.dist((p["x"], p["y"]), (t.x_m, t.y_m)), default=None)
            if near is None or math.dist((near["x"], near["y"]), (t.x_m, t.y_m)) > SPOT_R_M:
                near = {"x": t.x_m, "y": t.y_m, "secs": 0.0, "days": [], "unseen": 0.0}
                s["spots"].append(near)
            f = secs / (near["secs"] + secs)
            near["x"], near["y"] = near["x"] + f * (t.x_m - near["x"]), near["y"] + f * (t.y_m - near["y"])
            near["secs"] += secs
            near["unseen"] += min(secs, max(0, t.unseen_by_other_s))
            if day not in near["days"]:
                near["days"] = (near["days"] + [day])[-SPOT_KEEP_DAYS:]
            if len(s["spots"]) > SPOTS_MAX:
                s["spots"].remove(min((p for p in s["spots"] if p is not near), key=lambda p: p["secs"]))

    @staticmethod
    def _walked(s: dict, p: dict) -> bool:
        """Did anybody walk in or out near the spot? A summary has only the mean of a track: its end can be a span away. Where another
        sensor saw nobody for most of the time, only what is really close counts."""
        alone = p["unseen"] >= 0.5 * p["secs"]
        for cx, cy, span, _ in s["walks"]:
            reach = WALK_NEAR_M + (0.0 if alone else min(span, WALK_SPAN_MAX_M))
            if math.dist((cx * WALK_CELL_M, cy * WALK_CELL_M), (p["x"], p["y"])) <= reach:
                return True
        return False

    def _night(self, day: int, now_ms: int) -> None:
        changed = False
        for sid, s in self._d["sources"].items():
            s["spots"] = [p for p in s["spots"] if p["days"] and day - p["days"][-1] <= SPOT_KEEP_DAYS]
            s["walks"] = [w for w in s["walks"] if day - w[3] <= SPOT_KEEP_DAYS]
            for p in list(s["spots"]):
                at = (p["x"], p["y"])
                if (p["secs"] < SPOT_NEED_S or len(p["days"]) < SPOT_NEED_DAYS or len(s["areas"]) >= AREAS_MAX or self._walked(s, p)
                        or any(math.dist(at, n) <= 2 * SPOT_R_M for n in s["never"])
                        or any(math.dist(at, (a["x"], a["y"])) <= SPOT_R_M / 2 for a in s["areas"])):
                    continue
                why = (f"Something stood still there for {p['secs'] / 3600:.1f} h on {len(p['days'])} days, and nobody ever walked to it or "
                       "away from it.")
                if p["unseen"] >= 60:
                    why += f" Another sensor saw nobody there for {p['unseen'] / 3600:.1f} h of it."
                aid = self._note("ig-" + sid, now_ms, f"{self._names.get(sid, sid)}: a still spot {math.hypot(*at):.1f} m from the sensor is "
                                 f"ignored now, {SPOT_R_M * 100:.0f} cm around it", why, source=sid)
                s["areas"].append({"id": aid, "x": round(p["x"], 2), "y": round(p["y"], 2)})
                s["spots"].remove(p)
                changed = True
        if changed:
            self._publish(True)

    def on_source_moved(self, source: str, now_ms: int) -> None:
        if self._d["sources"].pop(source, None) is not None:
            self._void(source=source)
            self._publish(True)

    # ------------------------------------------------------------ time, undo, reset
    def tick(self, now_ms: int) -> None:
        lt = self.time_model.local(now_ms)
        night = lt.date_ord if lt.sec_of_day >= NIGHTLY_S else lt.date_ord - 1
        if self._d["night"] is None or self._d["night"] > night + 1:              # the first start, or the clock was set back
            self._d["night"] = night
        elif night > self._d["night"]:
            self._d["night"] = night
            self._dirty = self._dirty or self._doc_seen
            self._night(lt.date_ord, now_ms)
        if self._dirty and (self._urgent or self._saved_ms is None or not 0 <= now_ms - self._saved_ms < SAVE_EVERY_MS):
            self._saved_ms, self._dirty, self._urgent = now_ms, False, False
            try:
                self._save(self._d)
            except OSError as exc:
                self._dirty = True                                                # again in ten minutes
                log.warning("learn.json cannot be written: %s", exc.__class__.__name__)

    def undo(self, adjustment_id: str, now_ms: int) -> bool:
        adj = self._d["adjustments"]
        k = next((k for k, a in enumerate(adj) if a["id"] == adjustment_id), None)
        if k is None or adj[k]["undone"] or not adj[k]["can_undo"]:
            return False
        a = adj[k]
        if a["zone"] is not None:
            z = self._d["zones"].get(a["zone"])
            if z is None:
                return False
            for later in adj[k:]:                                                  # the ones after it were made on top of it
                if later["zone"] == a["zone"]:
                    later["undone"] = True
            z["delay"], z["absences"] = (a["before"] if a["before"] != z["typed"] else None), []
            z["max" if a["after"] > a["before"] else "min"] = a["before"]          # not again until another number is typed
        else:
            s = self._d["sources"].get(a["source"])
            area = next((x for x in s["areas"] if x["id"] == a["id"]), None) if s else None
            if area is None:
                return False
            s["areas"].remove(area)
            s["never"].append([area["x"], area["y"]])
            a["undone"] = True
        self._publish(True)
        return True

    def reset(self) -> None:
        zones = {zid: {"typed": z["typed"], "mode": z["mode"], "delay": None, "min": None, "max": None, "absences": []}
                 for zid, z in self._d["zones"].items()}
        self._d = {**_empty(), "version": self._d["version"], "seq": self._d["seq"], "night": self._d["night"], "zones": zones}
        self._left = {}
        self._publish(True)
        if not self._doc_seen:
            self._dirty = self._urgent = False


__all__ = ["MapLearning"]

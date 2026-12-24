"""What the learner knows about its own decisions, as plain data (0.8.0). Read-only; the shell turns it into words.

``explain_view`` answers four questions the outputs never answered in one place: what is it doing, what has it learned and
from what, what does it still miss for a place it is watching, and why is a zone on, held or off. Nothing here decides or
changes anything, and nothing here is saved: numbers come from the state that exists anyway.
"""
from __future__ import annotations

from . import zones as zones_mod
from .extraction import PLACE_TYPES, cid_key
from .where import _near

MAX_WATCHED = 8


def _missing(c: dict, p) -> list:
    """[(what, have, need)] of the gates a candidate did not pass in the last nightly run, the ones time can solve first."""
    g = c.get("gates") or {}
    out = []
    days, streak = int(c.get("core_days", 0)), int(c.get("streak", 0))
    if g.get("g2_core_days") is False:
        out.append(("days", days, p.min_core_days))
    if g.get("g5_stable") is False:
        out.append(("nights", streak, p.stable_nights))
    if g.get("g1_class") is False:
        short = c.get("cls") == "short"
        n, need = int(c.get("n", 0)), p.short_min_stays if short else p.dwell_min_stays
        if n < need:
            out.append(("stays", n, need))
        elif short:
            out.append(("spread", 0, 0))
        else:
            out.append(("minutes", int(c.get("minutes", 0.0)), int(p.dwell_min_minutes)))
    if g.get("g3_ld_ghost") is False:
        out.append(("ghost", 0, 0))
    if g.get("g4_covis") is False:
        out.append(("mirror", 0, 0))
    if g.get("g7_suppression") is False:
        out.append(("rejected", 0, 0))
    if not out and g.get("conf") is False:
        out.append(("confidence", int(round(100 * float(c.get("conf", 0.0)))), int(round(100 * p.conf_min))))
    return out


def _watched(L) -> list:
    """The places seen but not suggested, best first, without those a zone, a mark or an open suggestion covers already."""
    geom = L.geom
    masks = [z["cells"] for z in L.review.zones] + [lb["cells"] for lb in L.label_list]
    masks += [s["cells"] for s in L.ns.suggestions if s["type"] in PLACE_TYPES and s["state"] == "shadow"]
    out = []
    for c in sorted(L.ns.candidates, key=lambda d: (-float(d.get("conf", 0.0)), -int(d.get("n", 0)), cid_key(d["cid"]))):
        if c.get("outcome") == "suggested":
            continue
        cell = geom.cell_of(c["cx"], c["cy"])
        if cell >= 0 and any(_near(geom, m, cell) for m in masks):
            continue
        out.append({"id": c["cid"], "x_cm": int(round(c["cx"] * 100)), "y_cm": int(round(c["cy"] * 100)),
                    "n": int(c.get("n", 0)), "days": int(c.get("core_days", 0)), "missing": _missing(c, L.p)})
    return out[:MAX_WATCHED]


def _zone(L, v) -> dict:
    s = zones_mod.suggestion_of(L, v.ref)
    ev = (s.get("evidence") or {}) if s is not None else {}
    learned = None
    if ev.get("n"):
        learned = {"n": int(ev["n"]), "days": int(ev.get("core_days", 0)),
                   "median_s": int(float(ev.get("median_s", 0.0)))}
    out = {"id": v.id, "name": v.name, "kind": v.kind, "src": v.src, "created_s": v.created_s, "night": v.night,
           "x_cm": int(round(v.cx_m * 100)), "y_cm": int(round(v.cy_m * 100)), "poly_cm": [list(q) for q in v.poly_cm],
           "learned": learned, "state": L.zone_eval.explain(v.id)}
    d_s, src = L.zone_eval.delay_in_force(v.id, v.kind)
    out["delay_s"], out["delay_src"] = d_s, src
    return out


def explain_view(L) -> dict:
    p, p6 = L.p, L.p6params
    L._zone_sync_check()
    learning = L._state_now() == "learning"
    live = [t for t in L.tracker.live if t.confirmed] if learning else []
    return {
        "now_ms": L.now, "state": L._state_now(), "state_since_ms": L.state_since_ms, "paused": bool(L._paused_on),
        "node_online": L.obs.node_online, "observing": L.obs.observing, "last_frames_ms": L.obs.last_frames_ms,
        "nights": L.night, "review_nights": p.review_min_nights, "nightly_at_min": p.nightly_at_min,
        "last_run_ord": L.last_run_ord, "created_ms": L.created_ms, "nightly_errors": L.nightly_errors,
        "min_days": p.min_core_days, "stable_nights": p.stable_nights,
        "enter_k": p6.enter_k, "leave_k": p6.leave_k, "pass_speed_ms": p6.pass_speed_ms,
        "mark_stay_s": p.mark_min_stay_s, "mark_grace_s": p.mark_grace_s,
        "compressed": int(L.obs.counters.get("compressed", 0)),
        "live": [[int(round(t.x * 100)), int(round(t.y * 100))] for t in live],
        "zones": [_zone(L, v) for v in L.zones()], "watched": _watched(L),
        "quality": (L.quality_for(L.tm.local(L.now).date_ord) or {}).get("zones", {}) if L.now is not None and L.p7on else {},
    }

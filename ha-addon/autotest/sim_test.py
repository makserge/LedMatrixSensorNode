"""The ACTIVE test: a simulated node drives the add-on over MQTT and the zone entity is measured.

    python sim_test.py                       # live; the add-on's node_prefix must be led_matrix_node_sim (README.md)
    python sim_test.py --dry-run             # offline: the add-on's real service in this process, virtual time

Precondition (one-time, reversible, see README.md): in Settings > Apps > Radar Zone Learner > Configuration set ``node_prefix`` to
``led_matrix_node_sim`` so that the app listens to the SIMULATED node and not to the real one; set it back afterwards. The test
proves it before it presses anything (``confirm_prefix``): it drops the simulated node's status to ``offline`` and expects the
app's state to leave ``learning`` (the real node's frames keep coming on the other prefix), then brings the node back and expects
the app to report the simulated boot id. If it cannot prove that, it stops without touching anything but the sim prefix.

The test creates ONE zone with 'Mark spot here' (the person sits at the spot), sets that zone's clear delay to a short time so
the leave can be measured, runs the scenarios, then removes the zone through the add-on's own command (Advanced entry
``adv:remove:<zid>``) and empties every retained topic it set. It never publishes under the real prefix.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))      # python -I drops the script folder from sys.path
import common
from common import FAIL, INFO, PASS, REAL_PREFIX, SIM_PREFIX, SKIP, WARN, Bus, Report
import scenarios as sc
from sim_node import STEP_S, SimNode, idle, play

# ---------------------------------------------------------------- thresholds (the numbers every PASS/FAIL below uses)
THRESHOLDS = {
    "enter_latency_s": 4.0,          # the zone turns ON this soon after the person reaches the spot
    "perfect_flicker_max": 0,        # OFF edges while seated, perfect detection
    "field_flicker_max": 0,          # OFF edges while seated, intermittent detection (the field defect: expected FAIL today)
    "seated_perfect_s": 45.0,
    "seated_field_s": 90.0,
    "vanish_extra_s": 6.0,           # OFF no later than the clear delay plus this after the last detection (and not 2 s early)
    "leave_extra_s": 8.0,            # OFF within the clear delay plus this after the person starts to walk away
    "test_clear_delay_s": 15,        # the clear delay set on the test zone (3..900) so that the leave is measurable
    "reboot_back_s": 40.0,           # the zone is available again this soon after the node's return
    "reboot_unavailable_s": 15.0,    # the zone is unavailable this soon after the node's will
    "mark_wait_s": 8.0,              # a press is answered (last_mark.n grows) within this
    "after_leaving_wait_s": 20.0,    # V: a press this long after leaving must be accepted
    "refused_wait_s": 90.0,          # V: a press this long after leaving must be refused (and > mark_grace_s)
    "seated_mark_s": 26.0,           # the person sits this long before a press (mark_min_stay_s is 20)
    "walk_past_lateral_m": 1.3,
    "settle_extra_s": 20.0,
    "prefix_confirm_s": 90.0,
}

NOT_LISTENING = "the app does not listen to the simulated node"


# ---------------------------------------------------------------- observation of one zone (pure, testable)
@dataclass
class Obs:
    """What the zone entity did during one scenario, times in seconds from the start of the scenario."""
    initial: str                    # effective state at t = 0: ON, OFF, unavailable or unknown
    changes: list                   # [(t, state)] each change of the effective state
    events: list                    # [(t, payload dict)] on the zone's event topic
    cd: float                       # the clear delay in force (s)
    end: float                      # the end of the observed window
    marks: dict                     # tag -> {"result", "reason", "label", "detail", "event"} or None (no answer)

    def state_at(self, t: float) -> str:
        s = self.initial
        for ct, st in self.changes:
            if ct <= t:
                s = st
            else:
                break
        return s

    def segments(self, t_from: float, t_to: float) -> list:
        """[(a, b, state)] covering [t_from, t_to]."""
        pts = [(t_from, self.state_at(t_from))] + [(ct, st) for ct, st in self.changes if t_from < ct < t_to]
        out = []
        for i, (a, st) in enumerate(pts):
            b = pts[i + 1][0] if i + 1 < len(pts) else t_to
            out.append((a, b, st))
        return out

    def first(self, state: str, t_from: float, t_to: float = float("inf")) -> Optional[float]:
        if self.state_at(t_from) == state:
            return t_from
        for ct, st in self.changes:
            if t_from < ct <= t_to and st == state:
                return ct
        return None


def zone_obs(bus: Bus, T, zid: str, t0: float, t1: float, cd: float, marks: Optional[dict] = None) -> Obs:
    """Builds the effective state timeline of a zone entity from the bus log: ``unavailable`` while any of the three
    availability topics (learner, node, zone) is not ``online``, else the last ``ON``/``OFF`` payload (HA keeps the payload that
    arrived while the entity was unavailable)."""
    topics = {T.learner_status: "learner", T.node_status: "node", T.zone_availability: "zone"}
    occ_t = T.zone_occupancy(zid)
    feed = []
    for m in bus.log:
        if m.t > t1:
            continue
        if m.topic in topics or m.topic == occ_t:
            feed.append(m)
    avail = {"learner": False, "node": False, "zone": False}
    occ = None
    prev = None
    initial = "unknown"
    changes = []
    for m in feed:
        if m.topic == occ_t:
            occ = m.text.strip().upper()
        else:
            avail[topics[m.topic]] = m.text.strip().lower() == "online"
        eff = "unavailable" if not all(avail.values()) else (occ if occ in ("ON", "OFF") else "unknown")
        if m.t <= t0:
            initial = eff
            prev = eff
        elif eff != prev:
            changes.append((m.t - t0, eff))
            prev = eff
    events = []
    for m in bus.messages(T.zone_event(zid)):
        if t0 <= m.t <= t1:
            try:
                events.append((m.t - t0, json.loads(m.text)))
            except ValueError:
                events.append((m.t - t0, {"raw": m.text}))
    return Obs(initial, changes, events, cd, t1 - t0, marks or {})


def evaluate(scenario: sc.Scenario, obs: Obs) -> list:
    """The expectations of ``scenario`` against ``obs``: a list of dicts {id, status, value, threshold, detail}. Pure."""
    res = []
    for e in scenario.expect:
        kind = e["kind"]
        r = {"id": e["id"], "status": PASS, "value": None, "threshold": "", "detail": ""}
        if kind == "zone_on":
            t = obs.first("ON", e["t0"])
            lat = None if t is None else round(max(0.0, t - e["t0"]), 1)
            r.update(value="never" if lat is None else "%.1f s" % lat, threshold="<= %.1f s" % e["max_s"])
            r["status"] = PASS if lat is not None and lat <= e["max_s"] else FAIL
        elif kind == "zone_stays_on":
            segs = [s for s in obs.segments(e["t_from"], e["t_to"])]
            off_edges = sum(1 for a, b, st in segs if st == "OFF")
            off_s = sum(b - a for a, b, st in segs if st == "OFF")
            unav_s = sum(b - a for a, b, st in segs if st == "unavailable")
            longest = max([b - a for a, b, st in segs if st == "OFF"] or [0.0])
            span = max(1e-9, e["t_to"] - e["t_from"])
            r.update(value="%d OFF periods, %.1f s OFF (longest %.1f s), %.0f %% ON" % (
                off_edges, off_s, longest, 100.0 * sum(b - a for a, b, st in segs if st == "ON") / span),
                threshold="<= %d OFF periods" % e["max_flicker"], flicker=off_edges, off_s=round(off_s, 1),
                longest_off_s=round(longest, 1), unavailable_s=round(unav_s, 1))
            r["status"] = PASS if off_edges <= e["max_flicker"] else (WARN if e.get("warn_only") else FAIL)
            if r["status"] == WARN:
                r["detail"] = ("the intermittent detection model of this test is not calibrated to the real radar: the real "
                               "flicker rate is judged by the daily quality counters (TEST_EVERYDAY.md)")
        elif kind == "zone_off":
            lim = obs.cd + e["extra_s"]
            lo = obs.cd - e["min_before_cd_s"] if "min_before_cd_s" in e else None
            t = obs.first("OFF", e["t0"])
            lat = None if t is None else round(t - e["t0"], 1)
            r.update(value="never" if lat is None else "%.1f s" % lat,
                     threshold=("%.1f s .. " % lo if lo is not None else "<= ") + "%.1f s (clear delay %.0f s + %.1f s)" % (
                         lim, obs.cd, e["extra_s"]))
            r["status"] = PASS if lat is not None and lat <= lim and (lo is None or lat >= lo) else FAIL
        elif kind == "zone_stays_off":
            segs = obs.segments(e["t_from"], e["t_to"])
            on_s = sum(b - a for a, b, st in segs if st == "ON")
            r.update(value="%.1f s ON" % on_s, threshold="0 s ON")
            r["status"] = PASS if on_s == 0 else FAIL
        elif kind == "measure_on_time":
            segs = obs.segments(e["t_from"], e["t_to"])
            on_s = sum(b - a for a, b, st in segs if st == "ON")
            r.update(value="%.1f s ON" % on_s, status=INFO)
        elif kind == "zone_unavailable_and_back":
            td, tu = e["t_down"], e["t_up"]
            lim_d = THRESHOLDS["reboot_unavailable_s"]
            t_un = obs.first("unavailable", td)
            t_back = None
            if t_un is not None:
                for ct, st in obs.changes:
                    if ct > t_un and st in ("ON", "OFF"):
                        t_back = ct
                        break
            ok_down = t_un is not None and t_un - td <= lim_d
            ok_back = t_back is not None and t_back - tu <= e["back_max_s"]
            r.update(value="unavailable after %s, back after %s" % (
                "never" if t_un is None else "%.1f s" % (t_un - td),
                "never" if t_back is None else "%.1f s" % (t_back - tu)),
                threshold="down <= %.0f s, back <= %.0f s after the node's return" % (lim_d, e["back_max_s"]),
                state_after_return=None if t_back is None else obs.state_at(t_back))
            r["status"] = PASS if ok_down and ok_back else FAIL
        elif kind == "no_zone_event":
            evs = [(t, p) for t, p in obs.events if e["t_from"] <= t <= e["t_to"]]
            r.update(value="%d events" % len(evs), threshold="0 events")
            if evs:
                r["detail"] = ", ".join("%s at %.1f s" % (p.get("event_type", "?"), t) for t, p in evs[:4])
            r["status"] = PASS if not evs else FAIL
        elif kind == "mark":
            m = obs.marks.get(e["tag"])
            if m is None:
                r.update(value="no answer", threshold="result %s %s" % (e["result"], e.get("reason") or ""), status=FAIL)
            else:
                ok = m["result"] == e["result"] and (e.get("reason") is None or m["reason"] == e["reason"])
                r.update(value="%s %s" % (m["result"], m["reason"] or m.get("label") or "") + ("" if m.get("event") is None
                                                                             else " (event %s)" % m["event"]),
                         threshold="%s %s" % (e["result"], e.get("reason") or ""), status=PASS if ok else FAIL)
                if m.get("detail"):
                    r["detail"] = json.dumps(m["detail"], sort_keys=True)
        elif kind == "mark_info":
            m = obs.marks.get(e["tag"])
            r.update(value="no answer" if m is None else "%s %s" % (m["result"], m["reason"] or m.get("label") or ""), status=INFO)
        else:                                                   # pragma: no cover
            r.update(status=SKIP, detail="unknown expectation kind %s" % kind)
        res.append(r)
    return res


# ---------------------------------------------------------------- reading the app
class App:
    """The add-on as seen over MQTT: its topics and the values read from them."""

    def __init__(self, bus: Bus, prefix: str) -> None:
        self.bus = bus
        self.prefix = prefix
        self.T = common.build_topics(prefix)
        self.label_ids: set = set()         # every zone/label id an accepted press answered with, during this run

    def subscribe(self) -> None:
        T = self.T
        self.bus.subscribe(T.learner_status, T.learner_state, T.learner_attr, T.review_event, T.zone_availability,
                           T.node_status, "radar_zones/zone/#", T.radar_valid)

    def state(self) -> Optional[str]:
        m = self.bus.latest(self.T.learner_state)
        return m.text.strip() if m else None

    def attr(self) -> dict:
        return self.bus.latest_json(self.T.learner_attr) or {}

    def last_mark_n(self, before: Optional[float] = None) -> int:
        n = 0
        for m in self.bus.messages(self.T.learner_attr):
            if before is not None and m.t > before:
                break
            try:
                lm = json.loads(m.text).get("last_mark")
            except ValueError:
                continue
            if isinstance(lm, dict):
                n = lm.get("n", n)
        return n

    def zone_ids(self) -> set:
        out = set()
        for m in self.bus.messages("radar_zones/zone/+/clear_delay"):
            out.add(m.topic.split("/")[2])
        for m in self.bus.messages("radar_zones/zone/+/clear_delay"):
            if not m.payload:
                out.discard(m.topic.split("/")[2])
        return out

    def clear_delay(self, zid: str) -> Optional[float]:
        m = self.bus.latest(self.T.zone_clear_delay(zid))
        try:
            return float(m.text) if m is not None and m.payload else None
        except ValueError:
            return None

    def mark_answer(self, t_press: float, n_before: int, wait_s: float) -> Optional[dict]:
        """The answer to a press made at bus time ``t_press``: the first attribute message whose ``last_mark.n`` is above
        ``n_before``; the review event ``mark_failed`` of the same moment is attached."""
        found = {}

        def look() -> bool:
            for m in self.bus.messages(self.T.learner_attr, t_press):
                try:
                    lm = json.loads(m.text).get("last_mark")
                except ValueError:
                    continue
                if isinstance(lm, dict) and lm.get("n", 0) > n_before:
                    found.update(lm)
                    return True
            return False

        if not self.bus.wait_for(look, wait_s, poll=0.2):
            return None
        ev = None
        for m in self.bus.messages(self.T.review_event, t_press):
            try:
                o = json.loads(m.text)
            except ValueError:
                continue
            if o.get("event_type") == "mark_failed":
                ev = o.get("reason")
                break
        return {"result": found.get("result"), "reason": found.get("reason"), "label": found.get("label"),
                "detail": found.get("detail"), "event": ev, "n": found.get("n")}


# ---------------------------------------------------------------- the node side helpers
def run_idle_until(bus: Bus, node: SimNode, pred, timeout: float) -> bool:
    """Runs the node idle (frames flow) until ``pred()`` or ``timeout`` seconds of bus time."""
    end = bus.now() + timeout
    nxt = bus.now()
    while bus.now() < end:
        if pred():
            return True
        node.step()
        nxt += STEP_S
        bus.sleep(max(0.0, nxt - bus.now()) if nxt > bus.now() else 0.0)
        if nxt < bus.now() - 1.0:
            nxt = bus.now()
    return pred()


def confirm_prefix(bus: Bus, node: SimNode, app: App, acknowledged: bool, dry: bool) -> tuple:
    """(ok, message). Proves that the app listens to the simulated node and not to the real one, using only the sim prefix."""
    T = app.T
    real_frames = common.build_topics(REAL_PREFIX).frames
    bus.subscribe(real_frames)
    real_boots = set()
    if not dry:
        bus.sleep(12.0)                                           # the real node sends a batch at least every 5 s (30 s when off)
        for m in bus.messages(real_frames):
            try:
                real_boots.add(json.loads(m.text).get("b"))
            except ValueError:
                pass
    attr_boot = app.attr().get("boot_id")
    if attr_boot is not None and attr_boot in real_boots:
        return False, "the app reports the boot id of the REAL node: its node_prefix is still the real one"
    if not real_boots and not acknowledged and not dry:
        return False, ("no frames of the real node were seen in 12 s, so a mix-up cannot be ruled out that way: "
                       "start again with --i-switched-the-prefix once node_prefix is %s" % SIM_PREFIX)
    # the positive proof: the sim node's will moves the app's state, its return moves it back with the sim boot id
    if not run_idle_until(bus, node, lambda: app.state() == "learning", THRESHOLDS["prefix_confirm_s"]):
        return False, "the app's state is %r, not 'learning', %.0f s after the simulated node started" % (
            app.state(), THRESHOLDS["prefix_confirm_s"])
    node.offline()
    t_off = bus.now()
    left = bus.wait_for(lambda: app.state() not in (None, "learning") and bus.latest(T.learner_state).t >= t_off, 20.0)
    if not left:
        return False, "%s: its state stayed %r after the simulated node went offline" % (NOT_LISTENING, app.state())
    node.reboot(warmup=False)
    ok = run_idle_until(bus, node, lambda: app.state() == "learning" and app.attr().get("boot_id") == node.boot_id,
                        THRESHOLDS["prefix_confirm_s"])
    if not ok:
        return False, "the app did not come back to 'learning' with the simulated boot id within %.0f s" % \
            THRESHOLDS["prefix_confirm_s"]
    return True, "confirmed: the app followed the simulated node's offline and return (boot id %s)" % node.boot_id


def settle(bus: Bus, node: SimNode, app: App, zid: str, cd: float) -> bool:
    """Idle until the zone is OFF and available (a scenario starts from an empty, quiet zone)."""
    def quiet() -> bool:
        t = bus.now()
        o = zone_obs(bus, app.T, zid, t, t, cd)
        return o.initial == "OFF"
    return run_idle_until(bus, node, quiet, cd + THRESHOLDS["settle_extra_s"])


def run_scenario(bus: Bus, node: SimNode, app: App, scenario: sc.Scenario, zid: Optional[str], cd: float,
                 report: Report, label: str) -> list:
    """Plays one scenario, waits for the clear if an expectation needs it, answers presses, evaluates and reports."""
    n_before = app.last_mark_n()
    run = play(bus, node, scenario)
    tail = 0.0
    for e in scenario.expect:
        if e["kind"] == "zone_off":
            tail = max(tail, e["t0"] + cd + e["extra_s"] + 3.0 - scenario.duration_s)
        if e["kind"] == "zone_unavailable_and_back":
            tail = max(tail, e["t_up"] + e["back_max_s"] + 3.0 - scenario.duration_s)
        if e["kind"] == "no_zone_event":
            tail = max(tail, e["t_to"] - scenario.duration_s)
    if tail > 0:
        idle(bus, node, tail)
    marks = {}
    for tag, t_press in run["presses"].items():
        marks[tag] = app.mark_answer(t_press, n_before, THRESHOLDS["mark_wait_s"])
        if marks[tag] is not None:
            n_before = marks[tag]["n"] or n_before
            if marks[tag].get("result") == "ok" and marks[tag].get("label"):
                app.label_ids.add(marks[tag]["label"])
    t1 = bus.now()
    obs = zone_obs(bus, app.T, zid, run["t0"], t1, cd, marks) if zid else Obs("unknown", [], [], cd, t1 - run["t0"], marks)
    results = evaluate(scenario, obs)
    for r in results:
        extra = {k: v for k, v in r.items() if k not in ("id", "status", "value", "threshold", "detail")}
        det = r["detail"]
        if extra:
            det = (det + " " if det else "") + json.dumps(extra, sort_keys=True)
        report.add("%s: %s" % (label, r["id"]), r["status"], det, r["value"], r["threshold"])
    return results


# ---------------------------------------------------------------- the test
def run_active(bus: Bus, report: Report, prefix: str = SIM_PREFIX, seed: int = 1, acknowledged: bool = False,
               dry: bool = False) -> int:
    """The whole active test. Returns 0, 1 (a check failed) or 2 (could not run)."""
    TH = THRESHOLDS
    app = App(bus, prefix)
    T = app.T
    app.subscribe()
    node = None
    zid = None
    created = False

    if not bus.wait_for(lambda: (bus.latest(T.learner_status) or common.Msg(0, "", b"", False)).text.strip() == "online", 15.0):
        report.failed("precondition: the app is online", "no 'online' on %s: is the add-on running?" % T.learner_status)
        return common.EXIT_USAGE
    bus.sleep(1.0)
    pre_zones = app.zone_ids()
    report.passed("precondition: the app is online", "%d zone(s) exist before the test: they are not touched" % len(pre_zones))
    try:
        node = SimNode(bus, prefix, seed=seed)
    except ValueError as exc:
        report.failed("precondition: sim prefix", str(exc))
        return common.EXIT_USAGE
    bus.subscribe(*node.command_topics())
    node.announce()
    try:
        ok, msg = confirm_prefix(bus, node, app, acknowledged, dry)
        if not ok:
            report.failed("precondition: node_prefix is the sim prefix", msg)
            return common.EXIT_USAGE
        report.passed("precondition: node_prefix is the sim prefix", msg)
        from radar_zone_learner.core.params import DEFAULT_PARAMS
        grace = DEFAULT_PARAMS.mark_grace_s

        # ---- V series: 'Mark spot here'
        run_idle_until(bus, node, lambda: False, grace + 10.0)         # nothing in the room for longer than the grace window
        run_scenario(bus, node, app, sc.mark_series_idle(15.0), None, 0, report, "V2 press with nobody")
        sit_mark = sc.mark_after_sitting(seated_s=TH["seated_mark_s"])
        run_scenario(bus, node, app, sit_mark, None, 0, report, "V1 press while sitting")
        label = app.attr().get("last_mark") or {}
        if label.get("result") == "ok" and label.get("label"):
            zid = label["label"]
            created = zid not in pre_zones
            report.info("zone for the zone tests", "%s (%s)" % (zid, "created by this test" if created else
                                                                  "already existed: it is NOT removed and its settings are "
                                                                  "left as they are"))
        else:
            report.failed("zone for the zone tests", "the press while sitting did not create a zone (%s); the zone scenarios "
                          "are skipped" % json.dumps(label, sort_keys=True))
        run_idle_until(bus, node, lambda: False, grace + 10.0)         # the stay of V1 must be older than the grace window
        run_scenario(bus, node, app, sc.mark_after_leaving(seated_s=TH["seated_mark_s"], wait_s=TH["after_leaving_wait_s"],
                                                           tag="after_leaving_%ds" % TH["after_leaving_wait_s"]),
                     None, 0, report, "V3 press %d s after the radar lost the person" % TH["after_leaving_wait_s"])
        run_idle_until(bus, node, lambda: False, grace + 10.0)
        run_scenario(bus, node, app, sc.mark_after_leaving(seated_s=TH["seated_mark_s"], wait_s=TH["after_leaving_wait_s"],
                                                           tag="after_walking_out", mode="walk"),
                     None, 0, report, "V3b press %d s after walking out (measured)" % TH["after_leaving_wait_s"])
        run_idle_until(bus, node, lambda: False, grace + 10.0)
        run_scenario(bus, node, app, sc.mark_after_leaving(seated_s=TH["seated_mark_s"],
                                                           wait_s=max(TH["refused_wait_s"], grace + 30.0),
                                                           expect_ok=False, tag="after_leaving_late"),
                     None, 0, report, "V4 press %d s after the radar lost the person" % max(TH["refused_wait_s"], grace + 30.0))
        run_idle_until(bus, node, lambda: False, grace + 10.0)
        run_scenario(bus, node, app, sc.mark_double(seated_s=TH["seated_mark_s"], gap_s=4.0), None, 0, report,
                     "V5 two presses 4 s apart")

        if zid is None:
            for name in ("enter latency", "occupancy while seated", "leave latency", "walk_past", "node_reboot"):
                report.skipped("zone test: " + name, "no zone")
            return report.exit_code()

        # ---- the zone entity
        if not bus.wait_for(lambda: bus.latest(T.zone_occupancy(zid)) is not None, 1.0):
            run_idle_until(bus, node, lambda: bus.latest(T.zone_occupancy(zid)) is not None, 40.0)
        if bus.latest(T.zone_occupancy(zid)) is None:
            report.failed("zone entity exists", "no state on %s within 40 s of the zone's creation" % T.zone_occupancy(zid))
            return report.exit_code()
        report.passed("zone entity exists", T.zone_occupancy(zid))
        if created:
            bus.publish(T.zone_clear_delay_set(zid), str(TH["test_clear_delay_s"]), retain=False)
            run_idle_until(bus, node, lambda: app.clear_delay(zid) == TH["test_clear_delay_s"], 10.0)
        cd = app.clear_delay(zid) or 300.0
        report.info("clear delay of the test zone", "%.0f s%s" % (cd, "" if created else " (existing zone: not changed)"), cd)
        if cd > 120:
            report.warned("clear delay", "%.0f s: the leave scenarios wait that long" % cd)

        def zone_scenario(label: str, scenario: sc.Scenario) -> None:
            if not settle(bus, node, app, zid, cd):
                report.warned(label + ": start state", "the zone was not OFF when the scenario started")
            run_scenario(bus, node, app, scenario, zid, cd, report, label)

        zone_scenario("Z1 enter + seated, perfect detection",
                      sc.sit(seconds=TH["seated_perfect_s"], model=sc.PERFECT, max_flicker=TH["perfect_flicker_max"],
                             enter_max_s=TH["enter_latency_s"]))
        zone_scenario("Z2 seated, intermittent detection (field defect)",
                      sc.sit(seconds=TH["seated_field_s"], model=sc.FIELD, max_flicker=TH["field_flicker_max"],
                             enter_max_s=TH["enter_latency_s"] * 2))
        zone_scenario("Z3 leave", sc.leave(seated_s=25.0, extra_s=TH["leave_extra_s"]))
        zone_scenario("Z3b vanish in the zone", sc.vanish(seated_s=25.0, extra_s=TH["vanish_extra_s"]))
        zone_scenario("Z3c radar loses a still person (measured)", sc.lost_still(seated_s=25.0, lost_s=40.0))
        zone_scenario("Z4 walk through", sc.walk_through())
        zone_scenario("Z5 walk past at %.1f m" % TH["walk_past_lateral_m"], sc.walk_past(lateral_m=TH["walk_past_lateral_m"]))
        zone_scenario("Z6 walk past at 0.6 m", sc.walk_past(lateral_m=0.6))
        zone_scenario("Z7 static ghost", sc.static_ghost())
        zone_scenario("Z8 node reboot", sc.node_reboot())
        settle(bus, node, app, zid, cd)
        errs = app.attr()
        for k in ("core_errors", "nightly_errors", "p7_shell_errors", "zone_shell_errors", "queue_dropped"):
            if k in errs:
                report.check("after the run: %s is 0" % k, errs[k] == 0, value=errs[k])
        return report.exit_code()
    finally:
        cleanup(bus, node, app, sorted(app.label_ids - pre_zones), report, dry)


def cleanup(bus: Bus, node: Optional[SimNode], app: App, zids_to_remove: list, report: Report, dry: bool) -> None:
    """Removes the zones this run created (never one that existed before), then empties the sim node's retained topics."""
    T = app.T
    try:
        for zid in zids_to_remove:
            before = app.attr().get("zones_total")
            bus.publish(T.review_answer, json.dumps({"op": "advanced", "item": "adv:remove:" + zid},
                                                    separators=(",", ":")), retain=False)
            gone = False
            if node is not None:
                gone = run_idle_until(bus, node, lambda: app.clear_delay(zid) is None and (
                    before is None or app.attr().get("zones_total") is None or app.attr().get("zones_total") < before), 30.0)
            if gone:
                report.passed("cleanup: the test zone %s is removed" % zid, "through adv:remove on " + T.review_answer)
            else:
                refused = [m.text for m in bus.messages(T.review_event) if "adv:remove:" + zid in m.text]
                report.warned("cleanup: the test zone %s is removed" % zid,
                              "not confirmed%s: remove it by hand (Advanced select: 'remove' entry of that zone)" % (
                                  " (the app refused: %s)" % refused[-1][:120] if refused else ""))
        if node is not None:
            topics = node.shutdown(clear=True)
            report.info("cleanup: retained topics of the sim node emptied", "%d topics under %s" % (len(topics), app.prefix))
    except Exception as exc:                                      # never hide the result of the test behind a cleanup error
        report.warned("cleanup", "failed with %s: remove the test zone(s) %s and the retained topics under %s by hand" % (
            exc.__class__.__name__, ", ".join(zids_to_remove) or "-", app.prefix))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="sim_test.py", allow_abbrev=False, description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="offline: the add-on's real service in this process, virtual time")
    ap.add_argument("--prefix", default=SIM_PREFIX, help="the sim node prefix (default %(default)s)")
    ap.add_argument("--i-switched-the-prefix", action="store_true",
                    help="required when the real node's frames cannot be seen, so the check cannot rule out a mix-up")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=None, help="folder for sim_test_<stamp>.txt/.json (default autotest/out)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return common.EXIT_USAGE if exc.code else 0
    if args.prefix == REAL_PREFIX:
        print("usage error: the sim prefix must not be the real node's prefix", file=sys.stderr)
        return common.EXIT_USAGE
    report = Report("sim_test" + (" (dry run)" if args.dry_run else ""),
                    {"prefix": args.prefix, "app_version": common.app_version(), "thresholds": json.dumps(THRESHOLDS)})
    if args.dry_run:
        from inproc import InProcBus
        bus = InProcBus(args.prefix)
    else:
        try:
            bus = common.connect_bus_from_env(will=(common.build_topics(args.prefix).node_status, "offline", True))
        except SystemExit as exc:
            print(exc, file=sys.stderr)
            return common.EXIT_USAGE
    try:
        rc = run_active(bus, report, args.prefix, args.seed, args.i_switched_the_prefix, args.dry_run)
    finally:
        bus.close()
    out = Path(args.out) if args.out else common.HERE / "out"
    txt, _ = report.write(out, "sim_test_" + common.utc_stamp())
    print(report.render())
    print("report: %s" % txt)
    return rc if rc == common.EXIT_USAGE else report.exit_code()


if __name__ == "__main__":
    sys.exit(main())

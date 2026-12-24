"""``ExplainLayer`` (0.8.0): the production layer object, a ``P7Layer`` that also says in plain words what is going on.

It decides nothing and changes nothing of the layers below; every hook calls them first. It adds:

- the *facts* (``self.facts``): a plain dict made on the worker thread every ``FACTS_S`` seconds (every ``VIEWED_S`` while the
  status page is open) and replaced as a whole, so the page's thread can read it without a lock;
- a journal of the last ``JOURNAL_MAX`` things that happened to zones (RAM only, gone after a restart) and the result of the last
  press or answer, accepted ones too: until 0.7.4 only a refused one said anything;
- four text sensors: 'What it is doing' and 'Next step' and 'Last zone change' on the learner device, 'Last action' on the review
  device. They can carry a zone's name and a time, so they are **not retained** (sent again on a republish).

An error here is contained and counted in the log; it never reaches the zones.
"""
from __future__ import annotations

import datetime as _dt
import logging
from collections import deque

from ..core.types import AnswerIgnored, MarkResult, ZoneEvent
from . import explain as X
from .discovery import _device_learner, _device_review, _dumps, _origin
from .p4_types import ReviewAnswer
from .p7 import P7Layer
from .topics_p7 import LEARNER_BASE, ExportDebugPress

log = logging.getLogger("radar_zone_learner.explain")

FACTS_S = 5.0
VIEWED_S = 1.0
VIEWED_FOR_S = 15.0
JOURNAL_MAX = 30
MISS_FRESH_MS = 60_000               # an approach older than this is no news for the journal (a restart of the bookkeeping)
FAULT_PHASES = ("node_offline", "radar_off", "no_frames")

SENSORS = (
    # key, unique id, topic, English name, Russian name, icon, on the review device
    ("now", "radar_zones_learner_doing", f"{LEARNER_BASE}/doing", "What it is doing", "Что сейчас делает",
     "mdi:information-outline", False),
    ("next", "radar_zones_learner_next_step", f"{LEARNER_BASE}/next_step", "Next step", "Что сделать", "mdi:arrow-right-circle-outline",
     False),
    ("change", "radar_zones_learner_last_change", f"{LEARNER_BASE}/last_change", "Last zone change", "Последнее изменение зоны",
     "mdi:history", False),
    ("action", "radar_zones_review_last_action", "radar_zones/review/last_action", "Last action", "Последнее действие",
     "mdi:gesture-tap-button", True),
)


class ExplainLayer(P7Layer):
    def __init__(self, *args, language: str = "en", **kw) -> None:
        super().__init__(*args, **kw)
        self.language = X.lang_of(language)
        self.facts = None                       # the last facts (a new dict every time; the page's thread reads it)
        self.viewed_at = None                   # monotonic time of the last page request (written by the page's thread)
        self.journal: deque = deque(maxlen=JOURNAL_MAX)
        self.last_action = None
        self._last_leave: dict = {}             # zone id -> {"ms", "via", "delay_s"}
        self._last_change = None
        self._miss_seen: dict = {}
        self._reset_seen: dict = {}             # zone id -> ms of the last reset by a pause that was told
        self._phase = None
        self._facts_at = None
        self._pending = None                    # an answer given to the core whose result is not known yet

    # ------------------------------------------------------------ containment and time
    def _x_safe(self, fn, *args):
        try:
            return fn(*args)
        except Exception:
            log.exception("error in the explanations (%s)", getattr(fn, "__name__", "call"))
            return None

    def hhmm(self, ms: int) -> str:
        s = self.time_model.local(int(ms)).sec_of_day
        return "%02d:%02d" % (s // 3600, s % 3600 // 60)

    def day(self, ms: int) -> str:
        return _dt.date.fromordinal(self.time_model.local(int(ms)).date_ord).strftime("%d.%m.%Y")

    # ------------------------------------------------------------ lifecycle
    def bind(self, core_call, learner) -> None:
        super().bind(core_call, learner)
        self._x_safe(self._refresh_facts, self._clock_ms())

    def reset(self) -> None:
        super().reset()
        self.facts = None
        self.journal.clear()
        self.last_action = self._last_change = self._pending = None
        self._last_leave = {}
        self._miss_seen = {}
        self._reset_seen = {}

    # ------------------------------------------------------------ discovery and states
    def discovery(self) -> list:
        return super().discovery() + self.explain_configs()

    def explain_configs(self) -> list:
        out = []
        for _, uid, topic, en, ru, icon, review in SENSORS:
            cfg = {"name": ru if self.language == "ru" else en, "unique_id": uid, "default_entity_id": "sensor." + uid,
                   "state_topic": topic, "icon": icon, "availability_topic": self.topics.learner_status,
                   "device": _device_review() if review else _device_learner(), "origin": _origin()}
            out.append((self.topics.discovery("sensor", uid), _dumps(cfg)))
        return out

    def republish(self, now_ms: int) -> None:
        super().republish(now_ms)
        self._x_safe(self._publish_texts, True)

    def second_pass(self, now_ms: int) -> None:
        super().second_pass(now_ms)
        self._x_safe(self._publish_texts, True)

    def texts(self) -> dict:
        f, lang = self.facts, self.language
        if f is None:
            return {}
        change = ("%s %s" % (self.hhmm(self._last_change["ms"]), X.entry_text(self._last_change, lang))) if self._last_change \
            else "-"
        return {"now": X.now_text(f, lang), "next": X.next_steps(f, lang)[0], "change": change,
                "action": X.action_text(self.last_action, lang)}

    def _publish_texts(self, force: bool = False) -> None:
        texts = self.texts()
        for key, _, topic, *_ in SENSORS:
            if key in texts:
                self._pub(topic, X.cut(texts[key]), retain=False, force=force)

    # ------------------------------------------------------------ the facts
    def _refresh_facts(self, now_ms: int) -> None:
        self._facts_at = self._mono()
        view_of = getattr(self.learner, "explain_view", None)
        core = self._core(view_of) if view_of is not None else None
        if core is None:
            return
        window = self._window()
        review_date = None
        if core["created_ms"] is not None:
            review_date = self.day(core["created_ms"] + core["review_nights"] * 86_400_000)
        self._note_misses(core)
        self._note_resets(core)
        facts = {"made_ms": now_ms, "core": core, "source": self._source(), "more": self.more,
                 "items": [X.question_of(self.items[i], window) for i in self.item_order],
                 "last_leave": dict(self._last_leave), "review_date": review_date, "daily_export": bool(self.setting["daily_export"]),
                 "journal": None, "last_action": self.last_action, **self._more_facts()}
        self._note_phase(X.phase(facts), now_ms)
        facts["journal"] = list(self.journal)
        self.facts = facts

    def _more_facts(self) -> dict:
        """What a layer above adds."""
        return {}

    def _note_misses(self, core: dict) -> None:
        for z in core["zones"]:
            miss = z["state"]["missed"] if z["state"] is not None else None
            if miss is None or self._miss_seen.get(z["id"]) == miss:
                continue
            self._miss_seen[z["id"]] = miss
            if core["now_ms"] is not None and core["now_ms"] - miss[0] <= MISS_FRESH_MS:
                self.journal.append({"ms": miss[0], "what": "miss_" + miss[1], "name": z["name"]})

    def _note_resets(self, core: dict) -> None:
        """A radar pause or a loss of frames ends an occupancy without an event of the core, so it is told from here."""
        for z in core["zones"]:
            ms = z["state"]["dropped"] if z["state"] is not None else None
            if ms is None or self._reset_seen.get(z["id"]) == ms:
                continue
            self._reset_seen[z["id"]] = ms
            e = {"ms": ms, "what": "reset", "name": z["name"]}
            later = []                             # it is noticed a little late: keep the journal in the order of time
            while self.journal and self.journal[-1]["ms"] > ms:
                later.append(self.journal.pop())
            self.journal.append(e)
            self.journal.extend(reversed(later))
            if self._last_change is None or self._last_change["ms"] <= ms:
                self._last_change = e

    def _note_phase(self, phase: str, now_ms: int) -> None:
        """The radar or the node going away and coming back; the short states in between are no news."""
        if phase in ("starting", "warmup"):
            return
        before, self._phase = self._phase, phase
        if before is not None and before != phase and (phase in FAULT_PHASES or before in FAULT_PHASES):
            self.journal.append({"ms": now_ms, "what": "phase", "phase": phase})

    # ------------------------------------------------------------ what happens
    def on_event(self, ev, now_ms: int) -> list:
        before = self.debug_exports
        out = super().on_event(ev, now_ms)
        if isinstance(ev, ReviewAnswer):
            self._x_safe(self._note_answer, out)
        elif isinstance(ev, ExportDebugPress):
            self._x_safe(self._note_export, before, now_ms)
        return out

    def _note_answer(self, given: list) -> None:
        for ev in given:
            if isinstance(ev, ReviewAnswer):
                label = ev.item or ""
                if ev.item in self.items:
                    label = self.sel.label_of(ev.item) or ev.item
                elif ev.op == "advanced":
                    label = self.adv.state()
                self._pending = {"act": "answer_ok", "op": ev.op, "item_id": ev.item or "", "item": label}

    def _note_export(self, before: int, now_ms: int) -> None:
        self._action({"act": "export_ok"} if self.debug_exports > before else {"act": "export_no", "reason": "see the log"}, now_ms)

    def _action(self, a: dict, now_ms: int) -> None:
        """The last press or answer and what came of it: the sensor changes at once, the journal keeps it."""
        self.last_action = dict(a, ms=now_ms, what="action")
        self.journal.append(self.last_action)
        self._facts_at = None                         # what to do next may have changed: read again at the next tick
        self._publish_texts()

    def _refuse(self, item_id, op: str, reason: str) -> list:
        out = super()._refuse(item_id, op, reason)
        self._x_safe(self._action, {"act": "answer_ignored", "op": op, "item_id": item_id or "", "reason": reason}, self._clock_ms())
        return out

    def _capture_switch(self, on: bool) -> None:
        super()._capture_switch(on)
        if not on and self.setting["daily_export"] and self.capture is not None:
            self._x_safe(self._action, {"act": "capture_kept"}, self._clock_ms())

    def on_output(self, out, now_ms: int) -> bool:
        known = {v.id for v in self._zviews} if isinstance(out, MarkResult) else ()
        consumed = super().on_output(out, now_ms)
        if isinstance(out, ZoneEvent):
            self._x_safe(self._note_zone_event, out, now_ms)
        elif isinstance(out, MarkResult):
            self._x_safe(self._note_mark, out, out.label_id in known, now_ms)
        elif isinstance(out, AnswerIgnored):
            self._pending = None
            self._x_safe(self._action, {"act": "answer_ignored", "op": out.op, "item_id": out.item or "", "reason": out.reason}, now_ms)
        return consumed

    def _zone_row(self, zid: str) -> tuple:
        name = next((v.name for v in self._zviews if v.id == zid), "")
        row = next((z for z in self._zstates.zones if z.id == zid), None) if self._zstates is not None else None
        return name, row.delay_s if row is not None else 0

    def _note_zone_event(self, ev: ZoneEvent, now_ms: int) -> None:
        name, delay_s = self._zone_row(ev.id)
        e = {"ms": now_ms, "what": "on" if ev.kind == "enter" else "off", "name": name, "via": ev.via, "delay_s": delay_s}
        if ev.kind != "enter":
            self._last_leave[ev.id] = {"ms": now_ms, "via": ev.via, "delay_s": delay_s}
        self.journal.append(e)
        self._last_change = e
        self._publish_texts()

    def _note_mark(self, out: MarkResult, same: bool, now_ms: int) -> None:
        d = out.detail or {}
        if out.ok:
            self._pull_views()
            name = self._zone_row(out.label_id)[0]
            twice = not same and out.kind != "bed" and bool(name.strip()) and any(
                v.src == "mark" and v.id != out.label_id and v.name == name for v in self._zviews)
            a = {"act": "mark_ok", "name": name, "kind": out.kind, "same": same, "twice": twice,
                 "lost_s": d.get("age_s") if d.get("source") == "recent" else None}
        else:
            stay = self.facts["core"]["mark_stay_s"] if self.facts else 20
            a = {"act": "mark_failed", "reason": out.reason, "best_run_s": d.get("best_run_s"), "stay_s": stay}
        self._action(a, now_ms)

    # ------------------------------------------------------------ time
    def tick(self, now_ms: int) -> None:
        super().tick(now_ms)
        self._x_safe(self._explain_tick, now_ms)

    def _explain_tick(self, now_ms: int) -> None:
        if self._pending is not None:                 # the core has handled it by now and did not refuse
            a, self._pending = self._pending, None
            self._action(a, now_ms)
        now = self._mono()
        viewed = self.viewed_at is not None and 0 <= now - self.viewed_at < VIEWED_FOR_S
        if self._facts_at is None or now - self._facts_at >= (VIEWED_S if viewed else FACTS_S):
            self._refresh_facts(now_ms)
            self._publish_texts()

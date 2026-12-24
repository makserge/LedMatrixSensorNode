"""0.8.0: the explaining layer, the texts and the status page (``explain_layer``, ``explain``, ``webpage``)."""
import importlib.util
import json
import re
import socket
import string
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path

from radar_zone_learner.core import Learner
from radar_zone_learner.core.params import DEFAULT_P7, DEFAULT_PARAMS
from radar_zone_learner.core.types import FixedOffsetTime, MarkPress, NodeStatus, SpotName
from radar_zone_learner.shell import explain as X
from radar_zone_learner.shell import webpage as W
from radar_zone_learner.shell.explain_layer import JOURNAL_MAX, SENSORS, ExplainLayer
from radar_zone_learner.shell.p4_types import RadarStateMsg, ReviewAnswer
from radar_zone_learner.shell.p5_types import CaptureSwitch
from radar_zone_learner.shell.topics_p7 import ExportDebugPress

from .explain_harness import ExplainRig
from .fakes import quiet_logs
from .p7s_harness import P7Harness
from .test_explain_view import cand
from .test_learner import BASE_MS, walk_fn
from .test_p5_items import evidence
from .test_review import add_place

DESK = (1.5, 2.0)
DOING, NEXT, CHANGE, ACTION = (s[2] for s in SENSORS)


class Base(unittest.TestCase):
    lang = "en"

    def setUp(self):
        quiet_logs(self)
        self.r = ExplainRig(self, self.lang)

    def mark(self, name="Desk", pos=DESK, start=10000):
        r = self.r
        r.empty(start)
        r.send(SpotName(name, BASE_MS + start))
        r.sit(start + 30000, pos)
        r.send(MarkPress(BASE_MS + start + 30050))
        r.sit(start + 40000, pos, 2)

    def page(self, lang="en", target="/"):
        srv = W.PageServer(self.r.layer, clock_ms=lambda: self.r.ms, monotonic=lambda: self.r.ms / 1000.0)
        status, body = srv.respond("172.30.32.2", target + "?lang=" + lang, None)
        self.assertEqual(status, 200)
        return body


class SensorTest(Base):
    def test_the_first_day(self):
        self.r.empty(20000)
        self.assertEqual(self.r.last(DOING), "Collecting where people stay: night 0 of 7. There are no zones yet, so it controls nothing.")
        self.assertIn("Mark spot here", self.r.last(NEXT))
        self.assertEqual(self.r.last(ACTION), "Nothing pressed since the app started.")

    def test_a_mark_is_confirmed_and_the_zone_reacts_with_a_reason(self):
        self.mark()
        self.assertEqual(self.r.last(ACTION), "Marked 'Desk'. The zone works from now on.")
        self.assertRegex(self.r.last(CHANGE), r"^00:00 'Desk' switched on: somebody came in\.$")
        self.assertIn("Zones working: 1, occupied now: 1.", self.r.last(DOING))
        self.r.empty(50000 + 330000)
        self.assertEqual(self.r.last(CHANGE), "00:05 'Desk' switched off: nobody was seen in it for 5 min.")

    def test_a_second_mark_of_the_same_spot_says_that_nothing_changed(self):
        r = self.r
        r.empty(10000)
        r.send(SpotName("Desk", BASE_MS + 10000))
        r.sit(40000, DESK)
        r.send(MarkPress(BASE_MS + 40050))
        r.send(MarkPress(BASE_MS + 42000))
        self.assertIn("Ignored: this is the second press", r.last(ACTION))
        r.sit(80000, DESK, 3)
        r.send(MarkPress(BASE_MS + 80050))
        self.assertIn("marked already ('Desk')", r.last(ACTION))

    def test_a_second_mark_with_the_same_name_says_what_to_do_with_the_old_one(self):
        self.mark()
        self.assertNotIn("Another mark", self.r.last(ACTION))
        self.r.learner.night = 7                                    # the bed question is on screen by itself
        self.mark(pos=(-2.0, 4.0), start=400000)
        self.assertRegex(self.r.last(ACTION), r"^Marked 'Desk'\. .* Another mark has this name too: .* remove the old one")

    def test_a_mark_after_the_radar_lost_the_person_warns_about_the_place(self):
        r = self.r
        r.empty(10000)
        r.sit(40000, DESK)
        r.empty(70000)
        r.send(MarkPress(BASE_MS + 70050))
        self.assertRegex(r.last(ACTION), r"^Marked 'Marked spot'\..* lost you \d+ s before the press")

    def test_a_refused_mark_says_what_to_do(self):
        r = self.r
        r.empty(100000)
        r.send(MarkPress(BASE_MS + 100050))
        self.assertIn("Stay at the place for 20 s", r.last(ACTION))

    def test_the_sensors_are_not_retained_have_configs_and_fit_a_state(self):
        self.mark("Desk with a rather long name 123")
        r = self.r
        got = [(t, ret, p) for t, p, ret in r.sent if t in (DOING, NEXT, CHANGE, ACTION)]
        self.assertTrue(got)
        self.assertTrue(all(not ret and len(p) <= 255 for _, ret, p in got))
        cfgs = [json.loads(p) for _, p in r.layer.discovery()[-4:]]
        self.assertEqual([c["state_topic"] for c in cfgs], [DOING, NEXT, CHANGE, ACTION])
        self.assertEqual(len({c["unique_id"] for c in cfgs}), 4)
        self.assertEqual([c["device"]["name"] for c in cfgs], ["Radar zone learner"] * 3 + ["Radar zone review"])
        r.sent.clear()
        r.layer.republish(r.ms)
        self.assertEqual([t for t, _, _ in r.sent if t in (DOING, NEXT, CHANGE, ACTION)], [DOING, NEXT, CHANGE, ACTION])

    def test_every_layer_message_of_p7_is_still_there_in_the_same_order(self):
        n = len(self.r.layer.explain_configs())
        self.assertEqual(n, 4)
        super_msgs = super(type(self.r.layer), self.r.layer).discovery()
        self.assertEqual(self.r.layer.discovery()[:-n], super_msgs)


class AnswerTest(Base):
    def ready(self):
        L = self.r.learner
        self.r.empty(20000)
        L.night = 7
        add_place(L, (2.0, 4.0), sid="s0005-1", conf=0.8, evidence=evidence())
        L.review.touch()
        L.rv_dirty = True
        for k in range(8):
            self.r.empty(21000 + 1000 * k)

    def answer(self, op, item=None):
        self.r.send(ReviewAnswer(item, op, None, False, self.r.ms))
        self.r.tick(1.0)
        return self.r.last(ACTION)

    def test_questions_answers_and_refusals(self):
        self.ready()
        self.assertIn("Questions waiting: 2.", self.r.last(NEXT))
        self.assertIn("lie in it and press 'Mark spot here'", self.answer("approve", "bed_needs_data"))
        self.assertIn("Rename: nothing changed, type the name in 'Spot name' first", self.answer("rename", "s0005-1"))
        self.assertIn("Approve: accepted", self.answer("approve", "s0005-1"))
        self.assertIn("does not exist any more", self.answer("approve", "s0005-1"))
        self.assertIn("Later: it will ask again", self.answer("later", "bed_needs_data"))
        z = self.r.layer.facts["core"]["zones"][0]
        self.assertIn("Found by itself (stays: 18", X.zone_origin(z, "en", self.r.layer.day))

    def test_the_kept_capture_and_the_debug_export_answer_too(self):
        r = self.r
        r.empty(20000)
        r.send(CaptureSwitch(False, r.ms))
        self.assertIn("'Debug capture' stays ON while 'Daily export' is ON", r.last(ACTION))
        r.send(ExportDebugPress(r.ms))
        self.assertRegex(r.last(ACTION), r"^Debug data (exported to|were not exported)")

    def test_removing_the_only_zone_on_the_first_day(self):
        self.mark()
        self.assertIn("done", self.answer("advanced", "adv:remove:l0001"))
        self.r.empty(60000)
        self.assertEqual(self.r.layer.facts["core"]["zones"], [])


class ReasonTest(Base):
    def reason(self, lang="en"):
        f = self.r.layer.facts
        return X.zone_reason(f["core"]["zones"][0], f, lang, self.r.layer.hhmm)

    def test_on_held_off_and_walked_past(self):
        r = self.r
        self.mark()
        self.assertRegex(self.reason(), r"^On: somebody is seen inside, for \d+ s already\.$")
        r.empty(110000)
        self.assertRegex(self.reason(), r"^On, although nobody is visible: the radar lost the person 1 min ago .* Switches off in 4 min")
        r.empty(400000)
        self.assertEqual(self.reason(), "Off since 00:05: nobody was seen in it for 5 min.")
        r.feeder.targets_until(404000, walk_fn((1.5, 0.5), (1.5, 6.0), 400000, 404000))
        r.empty(412000)
        self.assertIn("At 00:06 somebody passed it but was too fast to count", self.reason())
        self.assertIn("слишком быстро", self.reason("ru"))
        self.assertEqual([e["what"] for e in r.layer.journal], ["action", "on", "off", "miss_fast"])

    def test_no_reason_is_invented_while_the_radar_is_off(self):
        r = self.r
        self.mark()
        r.layer.on_event(RadarStateMsg("night_off", r.ms), r.ms)
        r.tick(6)
        self.assertIn("Not evaluated now", self.reason())
        self.assertIn("switched off", r.last(DOING))
        self.assertIn("Nothing to do if this is the night schedule", r.last(NEXT))
        self.assertEqual(r.layer.journal[-1]["phase"], "radar_off")
        r.send(NodeStatus(False, r.ms))
        r.tick(6)
        self.assertIn("offline", r.last(DOING))
        self.assertIn("power and Wi-Fi", r.last(NEXT))

    def pause(self, hours=6.0):
        """No frames for ``hours`` (the radar pause of the night), then an empty room; the app ticks all the time."""
        r = self.r
        end = r.feeder.next_ms + int(hours * 3_600_000)
        r.tick(20)
        r.tick(6)
        during = self.reason()
        r.tick(hours * 3600 - 30)
        r.feeder.next_ms = end
        r.empty(end + 12000)
        r.tick(6)
        return during

    def test_a_pause_that_ends_an_occupancy_is_the_reason_afterwards(self):
        r = self.r
        self.mark()
        self.assertIn("Not evaluated now", self.pause())
        self.assertEqual(r.last("radar_zones/zone/l0001/occupancy"), "OFF")
        self.assertRegex(self.reason(), r"^Off\. At 00:00 the data from the radar stopped while the zone was occupied, so it was reset;")
        self.assertIn("may still be on", self.reason())
        self.assertRegex(self.reason("ru"), "^Свободна\\. В 00:00 .*сброшена")
        self.assertEqual(r.last(CHANGE), "00:00 'Desk' was reset: the data from the radar stopped while it was occupied. "
                                         "Its light may have stayed on.")
        j = list(r.layer.journal)
        self.assertEqual([e["what"] for e in j if e["what"] != "phase"], ["action", "on", "reset"])
        self.assertEqual([e["ms"] for e in j], sorted(e["ms"] for e in j))
        self.assertIn("was reset", self.page())
        t = r.feeder.next_ms
        r.sit(t + 10000, DESK, 5)                                  # the next visit and its end are the news then
        r.empty(t + 340000)
        self.assertRegex(self.reason(), r"^Off since 06:0\d: nobody was seen in it for 5 min\.$")
        self.assertIn("switched off", r.last(CHANGE))

    def test_a_pause_wins_over_an_earlier_normal_leave(self):
        r = self.r
        self.mark()
        r.empty(400000)
        self.assertEqual(self.reason(), "Off since 00:05: nobody was seen in it for 5 min.")
        r.sit(430000, DESK, 5)
        self.pause(1.0)
        self.assertRegex(self.reason(), r"^Off\. At 00:07 the data from the radar stopped")

    def test_a_pause_of_an_empty_zone_keeps_the_real_reason(self):
        r = self.r
        self.mark()
        r.empty(400000)
        self.pause(1.0)
        self.assertEqual(self.reason(), "Off since 00:05: nobody was seen in it for 5 min.")
        self.assertNotIn("reset", [e["what"] for e in r.layer.journal])

    def test_the_journal_is_bounded_and_forget_all_clears_it(self):
        r = self.r
        self.mark()
        for k in range(JOURNAL_MAX + 5):
            r.layer._note_phase("radar_off" if k % 2 else "learn_on", r.ms)
        self.assertEqual(len(r.layer.journal), JOURNAL_MAX)
        r.layer.reset()
        self.assertEqual((len(r.layer.journal), r.layer.facts, r.layer.last_action), (0, None, None))
        self.assertIn("no data yet", self.page())

    def test_an_error_in_the_explanations_does_not_reach_the_zones(self):
        r = self.r
        r.learner.explain_view = lambda: {}["broken"]
        r.layer._last_change = {"what": "?"}
        self.mark()
        self.assertEqual(r.last("radar_zones/zone/l0001/occupancy"), "ON")
        self.assertEqual(r.layer.zone_shell_errors, 0)


class TextTest(Base):
    def test_every_text_has_both_languages_with_the_same_fields(self):
        fields = lambda t: sorted({f for _, f, _, _ in string.Formatter().parse(t) if f})
        for table in (X._T, W._W):
            for key, pair in table.items():
                self.assertEqual(len(pair), 2, key)
                self.assertTrue(all(pair), key)
                self.assertEqual(fields(pair[0]), fields(pair[1]), key)
                self.assertNotRegex(pair[0], "[а-яА-Я]", key)
        self.assertEqual(len(X.HOW["en"]), len(X.HOW["ru"]))

    def test_every_code_of_the_core_has_a_text(self):
        from radar_zone_learner.core.types import ANSWER_IGNORED_REASONS, MARK_FAIL_REASONS
        for r in ANSWER_IGNORED_REASONS:
            self.assertIn("a_no_" + r, X._T)
        for r in MARK_FAIL_REASONS:
            self.assertIn("a_" + r, X._T)

    def test_durations(self):
        self.assertEqual([X.dur(s, "en") for s in (0, 59, 60, 200, 600, 3599, 3600, 7500)],
                         ["0 s", "59 s", "1 min", "3 min 20 s", "10 min", "59 min", "1 h", "2 h 5 min"])
        self.assertEqual(X.dur(200, "ru"), "3 мин 20 с")

    def test_the_warning_uses_the_thresholds_of_the_daily_report(self):
        path = Path(__file__).resolve().parents[2] / "autotest" / "thresholds.py"
        if not path.exists():
            self.skipTest("the autotest folder is not here")
        spec = importlib.util.spec_from_file_location("at_thresholds", path)
        th = importlib.util.module_from_spec(spec)
        import sys
        sys.modules["at_thresholds"] = th
        self.addCleanup(sys.modules.pop, "at_thresholds", None)
        spec.loader.exec_module(th)
        for name in ("GHOST_MIN_PERIODS", "GHOST_SHORT_SHARE", "GHOST_MAX_OCC_H", "FLIPS_PER_OCC_HOUR_MAX", "FLIPS_MIN_OCC_H"):
            self.assertEqual(getattr(X, name), getattr(th, name), name)

    def test_a_probable_reflection_is_a_next_step(self):
        self.mark()
        f = self.r.layer.facts
        f["core"]["quality"] = {"l0001": {"periods": 80, "short_periods": 70, "occ_s": 900, "flips": 3}}
        self.assertIn("typical of a reflection", X.next_steps(f, "en")[0])
        f["core"]["quality"] = {"l0001": {"periods": 80, "short_periods": 10, "occ_s": 3600, "flips": 30}}
        self.assertIn("flickers", X.next_steps(f, "en")[0])
        f["core"]["quality"] = {}
        self.assertEqual(X.next_steps(f, "en"), ["Nothing for now. The first questions about places it found come from 12.01.2026 on."])

    def test_what_holds_a_watched_place_back_is_worded_as_the_answer_it_was(self):
        c = {"x_cm": 100, "y_cm": 300, "n": 9, "days": 4, "missing": [("moved", 4, 6)]}
        self.assertIn("Still missing: new stays since you approved moving the zone away from here (at least 6, on 4 or more days).",
                      X.watched_text(c, "en"))
        self.assertNotIn("отклонили", X.watched_text(c, "ru"))
        c["missing"] = [("retired", 4, 6)]
        self.assertIn("approved removing the unused zone here", X.watched_text(c, "en"))
        c["missing"] = [("rejected", 0, 0)]
        self.assertIn("you rejected this place", X.watched_text(c, "en"))

    def test_every_question_type_has_a_text_in_both_languages(self):
        for typ in ("night_window", "bed_needs_data", "dwell_zone", "short_task_zone", "merge_into", "modify_zone", "retire_zone",
                    "radar_moved"):
            item = {"id": "x", "type": typ, "text": "", "data": {"start_min": 0, "end_min": 360, "tag": "A", "zname": "Desk",
                                                                 "shift_cm": 80, "x_cm": 100, "y_cm": 200}}
            for lang in X.LANGS:
                self.assertIn("Reject", X.question_text(item, {}, lang), typ)


class ServiceTest(P7Harness, unittest.TestCase):
    """The real service, MQTT code, learner and explaining layer together."""
    layer_class = ExplainLayer

    def make_learner(self):
        return Learner(DEFAULT_PARAMS, FixedOffsetTime(0), None, p7params=replace(DEFAULT_P7, enabled=True))

    def test_start_connect_tick_and_forget_all(self):
        self.svc.start()
        self.client.fire_connect(0)
        self.run_for(12)
        got = {t: p for t, p, *_ in ((c[0], c[1]) for c in self.client.published)}
        for _, uid, topic, *_ in SENSORS:
            self.assertIn("homeassistant/sensor/%s/config" % uid, got)
            self.assertIn(topic, got)
        self.assertEqual((self.svc.shell_errors, self.svc.core_errors, self.layer.p7_shell_errors), (0, 0, 0))


class MainTest(unittest.TestCase):
    def test_main_builds_the_explaining_layer_and_opens_and_closes_the_page(self):
        from unittest import mock
        from radar_zone_learner.shell import service as S
        from ._tmp import tmpdir
        quiet_logs(self)
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        opts = Path(tmp.name) / "options.json"
        opts.write_text('{"language": "ru"}', encoding="utf-8")
        seen = {}

        def run(svc, stop_event):
            seen["layer"] = svc.p4
            seen["page"] = pages[0]
            seen["open"] = pages[0]._server is not None
            return 0

        pages = []
        real = S.PageServer

        def page(layer, port):
            pages.append(real(layer, 0, "127.0.0.1"))
            seen["port"] = port
            return pages[0]

        with mock.patch.object(S, "MqttIO"), mock.patch.object(S.Service, "run", run), mock.patch.object(S, "PageServer", page), \
                mock.patch.object(S.signal, "signal"), mock.patch.object(S, "configure_logging"):
            self.assertEqual(S.main(["--options", str(opts)]), 0)
        self.assertEqual((type(seen["layer"]).__name__, seen["layer"].language, seen["port"], seen["open"]), ("ExplainLayer", "ru", 8098, True))
        self.assertIsNone(pages[0]._server)


class PageTest(Base):
    def test_both_languages_show_everything_and_escape_names(self):
        self.mark("<b>Desk")
        self.r.learner.ns.candidates = [cand(cx=-1.0, cy=5.0)]
        self.r.tick(6)
        for lang in X.LANGS:
            body = self.page(lang)
            self.assertIn("<html lang='%s'>" % lang, body)
            self.assertNotIn("<b>Desk", body)
            self.assertIn("&lt;b&gt;Desk", body)
            self.assertIn("<svg", body)
            for key in ("now", "next", "zones", "map", "watched", "journal", "how"):
                self.assertIn(W.escape(W.w(lang, key)), body)
        self.assertIn("Still missing: seen on 2 of 4 days; confirmed on 1 of 3 nights in a row.", self.page())
        self.assertNotIn("http", re.sub(r"http-equiv", "", self.page()))            # no other host

    def test_an_old_snapshot_is_said_to_be_old(self):
        self.r.empty(20000)
        self.assertNotIn("Attention", self.page())
        self.r.ms += 60_000
        self.assertIn("the app has not updated them for 1 min", self.page())

    def test_the_page_makes_the_facts_fresher_while_it_is_open(self):
        r = self.r
        r.empty(20000)
        a = r.layer.facts
        r.tick(1.0)
        self.assertIs(r.layer.facts, a)
        self.page()
        r.tick(1.0)
        self.assertIsNot(r.layer.facts, a)

    def test_who_may_ask_and_for_what(self):
        srv = W.PageServer(self.r.layer)
        self.assertEqual(srv.respond("192.168.1.20", "/", None)[0], 403)
        self.assertIsNone(self.r.layer.viewed_at)
        self.assertEqual(srv.respond("172.30.32.2", "/state.json", None)[0], 404)
        self.assertEqual(srv.respond("127.0.0.1", "/", "de, ru;q=0.8")[0], 200)
        self.assertEqual([W.pick_lang(*a) for a in ((None, "de, ru;q=0.8, en", "en"), ("en", "ru", "ru"), (None, None, "ru"),
                                                    ("xx", "fr", "en"))], ["ru", "en", "ru", "en"])

    def test_over_http(self):
        self.mark()
        srv = W.PageServer(self.r.layer, 0, "127.0.0.1", clock_ms=lambda: self.r.ms)
        self.assertTrue(srv.start())
        self.addCleanup(srv.stop)
        base = "http://127.0.0.1:%d/" % srv.port
        with urllib.request.urlopen(base + "?part=1&lang=ru", timeout=5) as resp:
            text = resp.read().decode("utf-8")
            self.assertEqual(resp.headers["Cache-Control"], "no-store")
            self.assertIn("default-src 'none'", resp.headers["Content-Security-Policy"])
        self.assertIn("«Mark spot here»", text)
        self.assertNotIn("<html", text)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(urllib.request.Request(base, data=b"x"), timeout=5)
        self.assertEqual(cm.exception.code, 501)                                   # no POST: the page is read-only
        cm.exception.close()

    def test_a_port_that_is_taken_costs_only_the_page(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            srv = W.PageServer(self.r.layer, s.getsockname()[1], "127.0.0.1")
            self.assertFalse(srv.start())
            srv.stop()


if __name__ == "__main__":
    unittest.main()

"""The simulated node and the scenarios: every payload through the add-on's parse_frames, and through the real add-on service
(the real Learner, the real shell, a fake broker) in this process."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402
import scenarios as sc  # noqa: E402
import sim_node  # noqa: E402
import sim_test as st  # noqa: E402
from inproc import InProcBus  # noqa: E402
from radar_zone_learner.core.frames import parse_frames  # noqa: E402
from sim_node import SimNode, play  # noqa: E402


class Rig:
    """An InProcBus with a SimNode whose payloads are collected and parsed."""

    def __init__(self, test, prefix=common.SIM_PREFIX, seed=1):
        self.bus = InProcBus(prefix)
        test.addCleanup(self.bus.close)
        self.payloads = []
        self.node = SimNode(self.bus, prefix, seed=seed, on_payload=lambda t, p: self.payloads.append((t, p)))
        self.bus.subscribe(self.bus.topics.learner_attr, self.bus.topics.learner_state)
        self.node.announce()
        self.app = st.App(self.bus, prefix)
        self.app.subscribe()

    def parsed(self):
        return [(t, parse_frames(p.encode("utf-8"))) for t, p in self.payloads]


class ScenarioDataTest(unittest.TestCase):
    def test_every_scenario_builds_and_its_expectations_are_known(self):
        kinds = {"zone_on", "zone_stays_on", "zone_off", "zone_stays_off", "measure_on_time", "zone_unavailable_and_back",
                 "no_zone_event", "mark", "mark_info"}
        for name, fn in sc.SCENARIOS.items():
            s = fn()
            self.assertGreater(s.duration_s, 0, name)
            self.assertTrue(s.expect, name)
            for e in s.expect:
                self.assertIn(e["kind"], kinds, name)
                self.assertIn("id", e)
            for t, tag in s.presses:
                self.assertLess(t, s.duration_s, name)

    def test_models_are_reproducible_and_differ(self):
        def run(model, seed):
            import random
            d = sc.Detector(model, random.Random(seed))
            return [d.sample(i * 0.1, (0.4, 2.6), 0.0) for i in range(600)]
        a, b = run(sc.PERFECT, 1), run(sc.PERFECT, 1)
        self.assertEqual(a, b)
        self.assertTrue(all(x is not None for x in a))                      # perfect: a target in every frame
        f = run(sc.FIELD, 1)
        gaps = sum(1 for x in f if x is None)
        self.assertGreater(gaps, 60)                                       # intermittent: runs of nothing
        self.assertLess(gaps, 540)
        self.assertNotEqual(f, run(sc.FIELD, 2))

    def test_walking_person_is_detected_almost_every_frame(self):
        import random
        d = sc.Detector(sc.FIELD, random.Random(3))
        hits = [d.sample(i * 0.1, (0.0, 2.0), 0.9) for i in range(300)]
        self.assertGreater(sum(1 for h in hits if h is not None), 270)


class SimNodeTest(unittest.TestCase):
    def test_refuses_the_real_prefix_and_a_prefix_without_sim(self):
        bus = InProcBus(common.SIM_PREFIX)
        self.addCleanup(bus.close)
        with self.assertRaises(ValueError):
            SimNode(bus, common.REAL_PREFIX)
        with self.assertRaises(ValueError):
            SimNode(bus, common.REAL_PREFIX + "/x")
        with self.assertRaises(ValueError):
            SimNode(bus, "kitchen")
        SimNode(bus, "kitchen_sim")

    def test_idle_payloads_parse_and_follow_the_real_cadence(self):
        r = Rig(self)
        play(r.bus, r.node, sc.empty_room(60.0))
        batches = [b for _t, b in r.parsed()]
        self.assertTrue(10 <= len(batches) <= 14, len(batches))              # one batch every 5 s
        for _t, b in r.parsed():
            self.assertEqual((b.pw, b.sm, b.mt), (3, "A", 1))
            self.assertEqual(b.frames, ())
        # seq continuity and 10 Hz
        for prev, cur in zip(batches, batches[1:]):
            self.assertEqual(cur.s, prev.s + prev.n)
        self.assertAlmostEqual(sum(b.n for b in batches) / 60.0, 10.0, delta=1.5)

    def test_moving_payloads_have_targets_in_the_real_format(self):
        r = Rig(self)
        play(r.bus, r.node, sc.empty_room(10.0))
        play(r.bus, r.node, sc.walk_through())
        got = r.parsed()
        listed = [b for _t, b in got if b.frames]
        self.assertTrue(listed)
        for _t, b in got:
            self.assertLessEqual(len(b.frames), 20)
        for _t, p in r.payloads:
            self.assertLessEqual(len(p) + 1, 2048)                           # the node's buffer
            obj = json.loads(p)
            self.assertLessEqual(set(obj), set("v b t s n a0 a1 mt p2 pw sm f".split()))
        times = [t for t, b in got if b.frames]
        gaps = [b - a for a, b in zip(times, times[1:]) if b - a < 3]
        self.assertTrue(gaps)
        self.assertLessEqual(max(gaps), 1.1)                                 # moving: a batch about every 0.5-1 s
        t_first = listed[0].frames[0].targets[0]
        self.assertTrue(-3000 < t_first.x_mm < 3000 and 0 < t_first.y_mm < 6000)

    def test_reboot_gives_a_new_boot_id_and_restarts_seq_and_time(self):
        r = Rig(self)
        play(r.bus, r.node, sc.empty_room(12.0))
        before = r.node.boot_id
        last = r.parsed()[-1][1]
        r.node.offline()
        r.node.reboot()
        play(r.bus, r.node, sc.empty_room(30.0))
        after = [b for _t, b in r.parsed() if b.boot != before]
        self.assertTrue(after)
        self.assertNotEqual(r.node.boot_id, before)
        self.assertEqual(after[0].s, 0)
        self.assertLess(after[0].t_ms, last.t_ms)
        self.assertEqual(after[0].pw, 0)                                     # the warm-up: radar not observing yet
        self.assertEqual(after[-1].pw, 3)
        a = r.app.attr()
        self.assertGreaterEqual(a["ingest"]["boots"], 1)

    def test_shutdown_clears_every_retained_topic_it_set(self):
        r = Rig(self)
        play(r.bus, r.node, sc.empty_room(8.0))
        self.assertTrue(r.bus.retained)
        sim_topics = [t for t in r.bus.retained if t.startswith(common.SIM_PREFIX + "/")]
        self.assertGreaterEqual(len(sim_topics), 8)
        r.node.shutdown(clear=True)
        self.assertEqual([t for t in r.bus.retained if t.startswith(common.SIM_PREFIX + "/")], [])

    def test_commands_are_echoed_like_the_firmware(self):
        r = Rig(self)
        r.bus.subscribe(*r.node.command_topics())
        r.bus.publish(r.node.topics.radar_schedule_cmd, "1")
        r.node.service_commands(0.0)
        self.assertEqual(r.bus.retained[r.node.topics.schedule_state], b"1")

    def test_all_payloads_of_every_scenario_parse(self):
        for name in ("sit", "leave", "vanish", "walk_past", "static_ghost", "mark_sitting"):
            r = Rig(self)
            kw = {"model": sc.FIELD} if name == "sit" else {}
            play(r.bus, r.node, sc.SCENARIOS[name](**kw))
            self.assertTrue(r.payloads, name)
            self.assertEqual(len(r.parsed()), len(r.payloads), name)
            a = r.app.attr()
            self.assertEqual(a["ingest"]["parse_errors"], 0, name)
            self.assertEqual(a["ingest"]["bad_seq"], 0, name)
            self.assertEqual(a["ingest"]["bad_time"], 0, name)


class LearnerCoreTest(unittest.TestCase):
    def test_app_goes_learning_and_counts_the_sim_stream(self):
        r = Rig(self)
        play(r.bus, r.node, sc.empty_room(30.0))
        self.assertEqual(r.app.state(), "learning")
        a = r.app.attr()
        self.assertTrue(a["observing"] and a["node_online"])
        self.assertEqual(a["ingest"]["frames_lost"], 0)
        self.assertEqual(a["ingest"]["seq_gaps"], 0)

    def test_mark_results(self):
        r = Rig(self)
        play(r.bus, r.node, sc.empty_room(20.0))
        for scen in (sc.mark_series_idle(15.0), sc.mark_after_sitting(), ):
            run = play(r.bus, r.node, scen)
            for tag, t in run["presses"].items():
                n0 = r.app.last_mark_n(before=t - 0.5)
                m = r.app.mark_answer(t, n0, 8.0)
                self.assertIsNotNone(m, tag)
                exp = [e for e in scen.expect if e.get("tag") == tag][0]
                self.assertEqual(m["result"], exp["result"], tag)
                self.assertEqual(m["reason"], exp["reason"], tag)

    def test_zone_state_follows_a_seated_person(self):
        r = Rig(self)
        play(r.bus, r.node, sc.empty_room(20.0))
        run = play(r.bus, r.node, sc.mark_after_sitting())
        zid = r.app.attr()["last_mark"]["label"]
        self.assertIsNotNone(zid)
        st.run_idle_until(r.bus, r.node, lambda: r.bus.latest(r.app.T.zone_occupancy(zid)) is not None, 40)
        r.bus.publish(r.app.T.zone_clear_delay_set(zid), "15")
        st.run_idle_until(r.bus, r.node, lambda: r.app.clear_delay(zid) == 15, 10)
        self.assertEqual(r.app.clear_delay(zid), 15.0)
        st.settle(r.bus, r.node, r.app, zid, 15.0)
        t0 = r.bus.now()
        scen = sc.sit(seconds=30.0)
        play(r.bus, r.node, scen)
        obs = st.zone_obs(r.bus, r.app.T, zid, t0, r.bus.now(), 15.0)
        res = {x["id"]: x for x in st.evaluate(scen, obs)}
        self.assertEqual(res["enter_latency"]["status"], common.PASS, res["enter_latency"])
        self.assertEqual(res["occupancy_while_seated"]["status"], common.PASS, res["occupancy_while_seated"])


class EvaluateTest(unittest.TestCase):
    """The pass/fail logic on hand-made observations (no add-on involved)."""

    def obs(self, changes, initial="OFF", cd=15.0, end=100.0, events=(), marks=None):
        return st.Obs(initial, list(changes), list(events), cd, end, marks or {})

    def one(self, expect, obs):
        s = sc.Scenario("x", 100.0, expect=[dict(expect, id="e")])
        return st.evaluate(s, obs)[0]

    def test_zone_on_latency(self):
        e = {"kind": "zone_on", "t0": 5.0, "max_s": 4.0}
        self.assertEqual(self.one(e, self.obs([(7.0, "ON")]))["status"], common.PASS)
        self.assertEqual(self.one(e, self.obs([(10.0, "ON")]))["status"], common.FAIL)
        self.assertEqual(self.one(e, self.obs([]))["status"], common.FAIL)
        self.assertEqual(self.one(e, self.obs([], initial="ON"))["status"], common.PASS)

    def test_flicker_is_counted(self):
        e = {"kind": "zone_stays_on", "t_from": 10.0, "t_to": 60.0, "max_flicker": 0}
        ok = self.obs([(6.0, "ON")])
        self.assertEqual(self.one(e, ok)["status"], common.PASS)
        flick = self.obs([(6.0, "ON"), (20.0, "OFF"), (26.0, "ON"), (40.0, "OFF"), (41.0, "ON")])
        r = self.one(e, flick)
        self.assertEqual((r["status"], r["flicker"]), (common.FAIL, 2))
        self.assertEqual(r["longest_off_s"], 6.0)
        self.assertEqual(self.one(dict(e, max_flicker=2), flick)["status"], common.PASS)

    def test_zone_off_window_and_minimum(self):
        e = {"kind": "zone_off", "t0": 10.0, "extra_s": 5.0}
        self.assertEqual(self.one(e, self.obs([(6.0, "ON"), (30.0, "OFF")]))["status"], common.PASS)     # 20 s <= 15 + 5
        self.assertEqual(self.one(e, self.obs([(6.0, "ON"), (40.0, "OFF")]))["status"], common.FAIL)
        e2 = dict(e, min_before_cd_s=2.0)
        self.assertEqual(self.one(e2, self.obs([(6.0, "ON"), (12.0, "OFF")]))["status"], common.FAIL)     # cleared early
        self.assertEqual(self.one(e2, self.obs([(6.0, "ON"), (26.0, "OFF")]))["status"], common.PASS)

    def test_stays_off_and_measure(self):
        e = {"kind": "zone_stays_off", "t_from": 0.0, "t_to": 50.0}
        self.assertEqual(self.one(e, self.obs([]))["status"], common.PASS)
        self.assertEqual(self.one(e, self.obs([(10.0, "ON"), (14.0, "OFF")]))["status"], common.FAIL)
        m = self.one({"kind": "measure_on_time", "t_from": 0.0, "t_to": 50.0}, self.obs([(10.0, "ON"), (14.0, "OFF")]))
        self.assertEqual((m["status"], m["value"]), (common.INFO, "4.0 s ON"))

    def test_reboot_and_events(self):
        e = {"kind": "zone_unavailable_and_back", "t_down": 28.0, "t_up": 40.0, "back_max_s": 40.0}
        ok = self.obs([(28.5, "unavailable"), (55.0, "ON")], initial="ON")
        self.assertEqual(self.one(e, ok)["status"], common.PASS)
        self.assertEqual(self.one(e, self.obs([(28.5, "unavailable")], initial="ON"))["status"], common.FAIL)
        self.assertEqual(self.one(e, self.obs([], initial="ON"))["status"], common.FAIL)
        ev = {"kind": "no_zone_event", "t_from": 27.0, "t_to": 80.0}
        self.assertEqual(self.one(ev, self.obs([]))["status"], common.PASS)
        self.assertEqual(self.one(ev, self.obs([], events=[(50.0, {"event_type": "leave"})]))["status"], common.FAIL)

    def test_marks(self):
        e = {"kind": "mark", "tag": "t", "result": "failed", "reason": "no_stay"}
        good = {"t": {"result": "failed", "reason": "no_stay", "label": None, "detail": None, "event": "no_stay"}}
        self.assertEqual(self.one(e, self.obs([], marks=good))["status"], common.PASS)
        bad = {"t": {"result": "ok", "reason": None, "label": "l0002", "detail": {"source": "live"}, "event": None}}
        self.assertEqual(self.one(e, self.obs([], marks=bad))["status"], common.FAIL)
        self.assertEqual(self.one(e, self.obs([], marks={"t": None}))["status"], common.FAIL)
        self.assertEqual(self.one({"kind": "mark_info", "tag": "t"}, self.obs([], marks=bad))["status"], common.INFO)


class SimTestDryRunTest(unittest.TestCase):
    """The whole active test against the add-on in this process (virtual time). It asserts the structure and the parts that do
    not depend on tuning; the measured values (flicker count of the intermittent model, the static ghost press) may move when the
    core is changed, so their PASS or FAIL is not pinned here."""

    @classmethod
    def setUpClass(cls):
        cls.report = common.Report("dry")
        cls.bus = InProcBus(common.SIM_PREFIX)
        cls.rc = st.run_active(cls.bus, cls.report, common.SIM_PREFIX, 1, False, True)
        cls.items = {it["name"]: it for it in cls.report.items}

    @classmethod
    def tearDownClass(cls):
        cls.bus.close()

    def status(self, prefix):
        hits = [it for n, it in self.items.items() if n.startswith(prefix)]
        self.assertTrue(hits, "no report line starting with %r in %s" % (prefix, list(self.items)))
        return hits

    def test_preconditions_and_prefix_proof(self):
        self.assertEqual(self.status("precondition: the app is online")[0]["status"], common.PASS)
        self.assertEqual(self.status("precondition: node_prefix")[0]["status"], common.PASS)

    def test_mark_series(self):
        for prefix in ("V2 press with nobody", "V1 press while sitting", "V4", "V5 two presses 4 s apart: mark_second_too_soon"):
            for it in self.status(prefix):
                self.assertEqual(it["status"], common.PASS, it)
        self.assertEqual(self.status("V3 press")[0]["status"], common.PASS)
        self.assertEqual(self.status("V3b")[0]["status"], common.INFO)

    def test_zone_scenarios_ran_and_baseline_passes(self):
        self.assertEqual(self.status("zone entity exists")[0]["status"], common.PASS)
        self.assertEqual(self.status("Z1 enter + seated, perfect detection: enter_latency")[0]["status"], common.PASS)
        self.assertEqual(self.status("Z1 enter + seated, perfect detection: occupancy")[0]["status"], common.PASS)
        for p in ("Z2 ", "Z3 leave", "Z3b", "Z3c", "Z4", "Z5", "Z6", "Z7", "Z8"):
            self.status(p)
        z2 = self.status("Z2 seated, intermittent detection (field defect): occupancy")[0]
        self.assertIn("OFF periods", z2["value"])                     # the flicker count is measured and reported
        self.assertIn("flicker", z2["detail"])

    def test_node_reboot_scenario(self):
        self.assertEqual(self.status("Z8 node reboot: unavailable_and_back")[0]["status"], common.PASS)
        self.assertEqual(self.status("Z8 node reboot: no_event")[0]["status"], common.PASS)

    def test_cleanup_removed_every_zone_it_created_and_cleared_the_retained_topics(self):
        removed = self.status("cleanup: the test zone")
        self.assertTrue(removed)
        for it in removed:
            self.assertEqual(it["status"], common.PASS, it)
        self.assertEqual([t for t in self.bus.retained if t.startswith(common.SIM_PREFIX + "/")], [])
        self.assertEqual(self.bus.learner.label_list, [])
        self.assertEqual([t for t in self.bus.retained if t.startswith("radar_zones/zone/l")], [])

    def test_exit_code_reflects_failures(self):
        self.assertIn(self.rc, (0, 1))
        self.assertEqual(self.rc, self.report.exit_code())

    def test_the_run_published_nothing_under_the_real_prefix(self):
        for topic, _p, _q, _r in self.bus.rig.client.published:
            self.assertFalse(topic.startswith(common.REAL_PREFIX + "/"), topic)
        for m in self.bus.log:
            self.assertFalse(m.topic.startswith(common.REAL_PREFIX + "/"), m.topic)


class PrefixProofTest(unittest.TestCase):
    def test_refuses_when_the_app_does_not_follow_the_sim_node(self):
        """An app that listens to another prefix never reacts to the sim node's offline: the proof must fail, and the test
        must stop before pressing anything."""
        bus = InProcBus("some_other_node")                    # the app subscribes to some_other_node/..., not to the sim prefix
        self.addCleanup(bus.close)
        report = common.Report("x")
        saved = st.THRESHOLDS["prefix_confirm_s"]
        st.THRESHOLDS["prefix_confirm_s"] = 20.0
        try:
            rc = st.run_active(bus, report, common.SIM_PREFIX, 1, False, True)
        finally:
            st.THRESHOLDS["prefix_confirm_s"] = saved
        self.assertEqual(rc, common.EXIT_USAGE)
        failed = [it for it in report.items if it["status"] == common.FAIL]
        self.assertEqual(len(failed), 1)
        self.assertIn("node_prefix", failed[0]["name"])
        self.assertFalse([m for m in bus.rig.client.published if m[0] == "radar_zones/review/mark"])
        self.assertFalse([m for m in bus.log if m.topic == "radar_zones/review/mark"])

    def test_the_real_node_boot_id_is_refused(self):
        bus = InProcBus(common.SIM_PREFIX)
        self.addCleanup(bus.close)
        app = st.App(bus, common.SIM_PREFIX)
        app.subscribe()
        node = SimNode(bus, common.SIM_PREFIX)
        node.announce()
        play(bus, node, sc.empty_room(20.0))
        boot = app.attr().get("boot_id")
        self.assertEqual(boot, node.boot_id)
        real = common.build_topics(common.REAL_PREFIX).frames
        sent = []

        def real_node():                       # the REAL node's frames carry the boot id the app reports
            if not sent:
                sent.append(1)
                bus.publish(real, json.dumps({"b": boot, "s": 0, "n": 0}))
        bus.tickers.append(real_node)
        ok, msg = st.confirm_prefix(bus, node, app, acknowledged=True, dry=False)
        self.assertFalse(ok)
        self.assertIn("REAL", msg)
        self.assertFalse([m for m in bus.log if m.topic == "radar_zones/review/mark"])

    def test_flag_is_required_when_no_real_frames_are_seen(self):
        bus = InProcBus(common.SIM_PREFIX)
        self.addCleanup(bus.close)
        app = st.App(bus, common.SIM_PREFIX)
        app.subscribe()
        node = SimNode(bus, common.SIM_PREFIX)
        node.announce()
        ok, msg = st.confirm_prefix(bus, node, app, acknowledged=False, dry=False)
        self.assertFalse(ok)
        self.assertIn("--i-switched-the-prefix", msg)
        ok, msg = st.confirm_prefix(bus, node, app, acknowledged=True, dry=False)
        self.assertTrue(ok, msg)


if __name__ == "__main__":
    unittest.main()

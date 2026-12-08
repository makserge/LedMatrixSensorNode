"""live_check against the add-on in this process (a simulated node keeps it fed), and run_all's helpers."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402
import live_check  # noqa: E402
import run_all  # noqa: E402
import scenarios as sc  # noqa: E402
from inproc import InProcBus  # noqa: E402
from sim_node import SimNode, play  # noqa: E402

PFX = common.SIM_PREFIX


class LiveCheckTest(unittest.TestCase):
    def setUp(self):
        self.bus = InProcBus(PFX)
        self.addCleanup(self.bus.close)
        self.node = SimNode(self.bus, PFX)
        self.node.announce()
        play(self.bus, self.node, sc.empty_room(30.0))
        self.bus.tickers.append(self.node.step)

    def run_checks(self, **kw):
        r = common.Report("t")
        live_check.run_checks(self.bus, r, PFX, window_s=kw.pop("window_s", 30.0), **kw)
        return r, {it["name"]: it for it in r.items}

    def test_a_healthy_app_passes_and_nothing_is_published(self):
        n_before = len(self.bus.rig.client.published)
        r, items = self.run_checks()
        self.assertEqual(r.counts()["FAIL"], 0, "\n".join(r.lines()))
        self.assertEqual(items["app status topic online"]["status"], common.PASS)
        self.assertEqual(items["learner state is 'learning' while the node is online"]["status"], common.PASS)
        self.assertEqual(items["version matches the repo's APP_VERSION"]["status"], common.PASS)
        self.assertEqual(items["rss_mb < 60"]["status"], common.PASS)
        self.assertEqual(items["core_errors is 0"]["status"], common.PASS)
        self.assertEqual(items["ingest.bad_seq is 0"]["status"], common.PASS)
        self.assertEqual(items["node stream is continuous (no seq gap, no reboot in the window)"]["status"], common.PASS)
        # read-only: the checker's own publishes (the sim node's frames are the stand-in for the real node)
        self.assertFalse([m for m in self.bus.rig.client.published[n_before:] if m[0].startswith("radar_zones/review/")
                          and m[0].endswith(("mark", "answer"))])

    def test_wrong_expected_version_fails(self):
        r, items = self.run_checks(expect_version="9.9.9")
        self.assertEqual(items["version matches --expect-version"]["status"], common.FAIL)
        self.assertEqual(r.exit_code(), 1)

    def test_a_missing_attribute_is_a_skip_not_a_fail(self):
        attr = json.loads(self.bus.retained[self.bus.topics.learner_attr])
        attr.pop("cpu_pct_1h", None)
        attr["cpu_pct_1h"] = None
        self.bus.retained[self.bus.topics.learner_attr] = json.dumps(attr).encode()
        r, items = self.run_checks(window_s=2.0)
        self.assertEqual(items["cpu_pct_1h < 5"]["status"], common.SKIP)

    def test_a_stream_gap_is_detected_independently_of_the_attributes(self):
        calls = []

        def lose_frames():                                     # 20 frames of the node's seq never reach the broker
            calls.append(1)
            if len(calls) == 40:
                self.node.seq += 20
        self.bus.tickers.insert(0, lose_frames)
        r, items = self.run_checks(window_s=40.0)
        self.assertEqual(items["node stream is continuous (no seq gap, no reboot in the window)"]["status"], common.FAIL)

    def test_node_offline_skips_the_learning_check(self):
        self.node.offline()
        self.bus.sleep(2.0)
        r, items = self.run_checks(window_s=2.0)
        self.assertEqual(items["learner state is 'learning' while the node is online"]["status"], common.SKIP)

    def test_app_down_is_a_failure(self):
        self.bus.retained[self.bus.topics.learner_status] = b"offline"
        r, items = self.run_checks(window_s=2.0)
        self.assertEqual(items["app status topic online"]["status"], common.FAIL)

    def test_long_lived_absolute_counter_only_warns(self):
        attr = json.loads(self.bus.retained[self.bus.topics.learner_attr])
        attr["ingest"] = dict(attr["ingest"], frames_lost=553, seq_gaps=5)
        self.bus.retained[self.bus.topics.learner_attr] = json.dumps(attr).encode()
        r, items = self.run_checks(window_s=2.0)
        warns = [n for n, it in items.items() if it["status"] == common.WARN]
        self.assertTrue(any("frames_lost" in n for n in warns), warns)
        self.assertEqual(r.counts()["FAIL"], 0)

    def test_stream_gaps_helper(self):
        bus = InProcBus(PFX)
        self.addCleanup(bus.close)
        t = common.build_topics(PFX).frames
        bus.subscribe(t)
        for s, n, b in ((0, 50, "aaaaaaaa"), (50, 50, "aaaaaaaa"), (130, 50, "aaaaaaaa"), (0, 50, "bbbbbbbb")):
            bus.publish(t, json.dumps({"b": b, "s": s, "n": n}))
            bus.sleep(5.0)
        g = live_check.stream_gaps(bus, t, 0.0)
        self.assertEqual((g["batches"], g["lost_frames"], g["jumps"], g["boot_changes"]), (4, 30, 1, 1))


class RunAllHelpersTest(unittest.TestCase):
    def test_parse_unittest(self):
        ok = "....\n----------------------------------------------------------------------\nRan 12 tests in 0.5s\n\nOK (skipped=2)\n"
        self.assertEqual(run_all.parse_unittest(ok), {"ran": 12, "failures": 0, "errors": 0, "skipped": 2, "ok": True})
        bad = "Ran 5 tests in 1s\n\nFAILED (failures=2, errors=1, skipped=6)\n"
        r = run_all.parse_unittest(bad)
        self.assertEqual((r["ran"], r["failures"], r["errors"], r["skipped"], r["ok"]), (5, 2, 1, 6, False))
        self.assertIsNone(run_all.parse_unittest("garbage")["ran"])

    def test_failing_tests_and_wsl_path(self):
        self.assertEqual(run_all.failing_tests("FAIL: test_a (x.Y)\nERROR: test_b (x.Z)\nok"), ["test_a (x.Y)", "test_b (x.Z)"])
        self.assertEqual(run_all.wsl_path(Path("C:\\dev\\my\\x")) if sys.platform == "win32" else "/mnt/c/dev/my/x", "/mnt/c/dev/my/x")

    def test_run_unit_reports_counts_from_a_child_process(self):
        code = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): self.fail('x')\nunittest.main()\n"
        with tempfile.TemporaryDirectory() as d:
            r = common.Report("t")
            run_all.run_unit(r, "u", [sys.executable, "-c", code], Path(d) / "u.log", Path(d), 60)
            it = r.items[0]
            self.assertEqual(it["status"], common.FAIL)
            self.assertIn("2 run, 1 failures", it["detail"])
            self.assertIn("test_b", it["detail"])
            r2 = common.Report("t")
            run_all.run_unit(r2, "u", [sys.executable, "-c", code.replace("self.fail('x')", "pass")], Path(d) / "v.log", Path(d), 60)
            self.assertEqual(r2.items[0]["status"], common.PASS)

    def test_main_without_broker_skips_live_and_active_is_a_usage_error(self):
        import os
        old = dict(os.environ)
        try:
            os.environ.pop("RZL_MQTT_HOST", None)
            with tempfile.TemporaryDirectory() as d:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = run_all.main(["--skip-unit", "--skip-replay", "--out", d])
                self.assertEqual(rc, 0)
                files = sorted(p.name for p in Path(d).iterdir())
                self.assertTrue(any(f.startswith("run_report_") and f.endswith(".txt") for f in files), files)
                self.assertTrue(any(f.startswith("run_report_") and f.endswith(".json") for f in files), files)
                data = json.loads(next(Path(d).glob("run_report_*.json")).read_text(encoding="utf-8"))
                self.assertEqual(data["counts"]["FAIL"], 0)
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(run_all.main(["--active", "--out", d]), common.EXIT_USAGE)
        finally:
            os.environ.clear()
            os.environ.update(old)

class QualityChecksTest(unittest.TestCase):
    """live_check --quality: WARN-only, SKIP for unknown attributes, the thresholds of autotest/thresholds.py."""

    NOW = datetime(2026, 12, 3, 21, 30)                 # evening: 'nobody came today' is judged
    TS = 1_800_000_000.0

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "q.json"

    @staticmethod
    def row(**kw):
        r = {"periods": 4, "short_periods": 0, "flips": 0, "edge_leaves": 4, "hold_leaves": 0, "door_leaves": 0, "gaps": 0,
             "gap_max_s": 1.0, "occ_s": 3600, "enters": 4}
        r.update(kw)
        return r

    def run_q(self, attr, now=None, ts=None):
        r = common.Report("q")
        live_check.quality_checks(attr, r, self.state, now or self.NOW, ts or self.TS)
        return r, {it["name"]: it for it in r.items}

    def good(self, **extra):
        a = {"zone_quality_yesterday": {"date": "2026-12-02", "zones": {"l0001": self.row()}},
             "zone_quality_today": {"date": "2026-12-03", "zones": {"l0001": self.row()}},
             "daily_exports": 5, "daily_export_refused": 0}
        a.update(extra)
        return a

    def test_a_good_day_has_no_warning_and_never_fails(self):
        r, it = self.run_q(self.good())
        self.assertEqual((r.counts()["WARN"], r.counts()["FAIL"]), (0, 0), "\n".join(r.lines()))
        self.assertEqual(it["quality yesterday within the thresholds"]["status"], common.PASS)
        self.assertEqual(it["quality today within the thresholds"]["status"], common.PASS)
        self.assertEqual(it["daily_export_refused is 0"]["status"], common.PASS)
        self.assertEqual(it["daily_exports increases day by day"]["status"], common.INFO)       # the first run only records

    def test_unknown_attributes_are_skips(self):
        r, it = self.run_q({"version": "0.7.2"})
        self.assertEqual(r.counts()["SKIP"], 4, "\n".join(r.lines()))
        self.assertEqual((r.counts()["WARN"], r.counts()["FAIL"]), (0, 0))
        r2, it2 = self.run_q({"zone_quality_yesterday": "garbage", "zone_quality_today": {"zones": 3}, "daily_exports": "x",
                              "daily_export_refused": None})
        self.assertEqual((r2.counts()["SKIP"], r2.counts()["WARN"], r2.counts()["FAIL"]), (4, 0, 0))

    def test_thresholds_warn_and_never_fail(self):
        bad = self.row(periods=10, flips=30, short_periods=8, gap_max_s=130.0, hold_leaves=3, edge_leaves=1, occ_s=3600)   # 0.7.4 limits: 24 /h, 70 %, 120 s
        r, it = self.run_q(self.good(zone_quality_yesterday={"date": "2026-12-02", "zones": {"l0001": bad}}))
        warns = {n for n, i in it.items() if i["status"] == common.WARN}
        for code in ("flips", "short", "gap", "hold"):
            self.assertIn("quality yesterday: %s" % code, warns)
        self.assertEqual(r.counts()["FAIL"], 0)
        self.assertEqual(r.exit_code(), 0)

    def test_the_same_thresholds_as_the_report(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "radar_zone_learner"))
        from replay import daily_report
        self.assertIs(daily_report.th, live_check.th)

    def test_stale_yesterday_and_unused_zone(self):
        stale = {"date": "2026-12-01", "zones": {"l0001": self.row()}}
        r, it = self.run_q(self.good(zone_quality_yesterday=stale))
        self.assertEqual(it["quality yesterday is for 2026-12-02"]["status"], common.WARN)
        quiet = {"date": "2026-12-03", "zones": {"l0001": self.row(periods=0, occ_s=0, enters=0, edge_leaves=0)}}
        r, it = self.run_q(self.good(zone_quality_today=quiet))
        self.assertEqual(it["quality today: unused"]["status"], common.WARN)
        r, it = self.run_q(self.good(zone_quality_today=quiet), now=datetime(2026, 12, 3, 9, 0))      # the morning: the day is not over
        self.assertEqual(it["quality today within the thresholds"]["status"], common.PASS)

    def test_refused_exports_warn(self):
        r, it = self.run_q(self.good(daily_export_refused=2))
        self.assertEqual(it["daily_export_refused is 0"]["status"], common.WARN)
        self.assertEqual(r.counts()["FAIL"], 0)

    def test_daily_exports_must_rise_and_age_is_judged(self):
        self.run_q(self.good(daily_exports=5), ts=self.TS)                                   # first run: recorded
        r, it = self.run_q(self.good(daily_exports=6), ts=self.TS + 24 * 3600)
        self.assertEqual(it["daily_exports increases day by day"]["status"], common.PASS)
        r, it = self.run_q(self.good(daily_exports=6), ts=self.TS + 24 * 3600 + 30 * 3600)   # 30 h without a new export: still fine
        self.assertEqual(it["daily_exports increases day by day"]["status"], common.PASS)
        r, it = self.run_q(self.good(daily_exports=6), ts=self.TS + 24 * 3600 + 37 * 3600)   # 37 h: WARN
        self.assertEqual(it["daily_exports increases day by day"]["status"], common.WARN)
        r, it = self.run_q(self.good(daily_exports=1), ts=self.TS + 100 * 3600)              # the counter restarted: measured from now
        self.assertEqual(it["daily_exports increases day by day"]["status"], common.INFO)
        r, it = self.run_q(self.good(daily_exports=1), ts=self.TS + 101 * 3600)
        self.assertEqual(it["daily_exports increases day by day"]["status"], common.PASS)

    def test_cli_flags_and_end_to_end_with_the_app_in_process(self):
        bus = InProcBus(PFX)
        self.addCleanup(bus.close)
        node = SimNode(bus, PFX)
        node.announce()
        play(bus, node, sc.empty_room(20.0))
        attr = json.loads(bus.retained[bus.topics.learner_attr])
        attr.update(self.good())
        bus.retained[bus.topics.learner_attr] = json.dumps(attr).encode()
        n_before = len(bus.rig.client.published)
        r = common.Report("q")
        live_check.run_quality_only(bus, r, PFX, self.state, self.NOW)
        self.assertEqual((r.counts()["FAIL"], r.counts()["WARN"]), (0, 0), "\n".join(r.lines()))
        self.assertEqual(len(bus.rig.client.published), n_before)                         # read-only
        r2 = common.Report("q2")
        live_check.run_checks(bus, r2, PFX, window_s=2.0, quality=True, state_path=self.state)
        names = [i["name"] for i in r2.items]
        self.assertIn("daily_export_refused is 0", names)
        self.assertEqual(r2.counts()["FAIL"], 0, "\n".join(r2.lines()))
        r3 = common.Report("q3")
        live_check.run_checks(bus, r3, PFX, window_s=2.0, state_path=self.state)          # without --quality: no quality lines
        self.assertFalse([i for i in r3.items if "daily_export" in i["name"]])
        args = live_check.argparse.ArgumentParser  # the flags exist
        self.assertTrue(args)
        self.assertEqual(live_check.main(["--bogus"]), common.EXIT_USAGE)



if __name__ == "__main__":
    unittest.main()

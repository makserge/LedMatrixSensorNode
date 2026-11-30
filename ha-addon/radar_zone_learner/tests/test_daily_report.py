"""replay/daily_report.py on small synthetic daily folders (stdlib unittest, no broker).

The folders are built here the way the app writes them: ``capture-*.jsonl`` (frames only, ``{"recv_ms","topic","payload"}`` lines), the
learner's ``state.json`` and a ``quality.json``. The frames are those of the tests' feeder (a person who walks in, sits and walks out of a
manual zone), so the real learner, replayed by the report, turns the zone on and off. Checks: the report's own numbers, the flags (a clean
day OK, a flickering day CHECK), the baseline mode, the cross-check, the folder discovery and that nothing private reaches the files.
"""
import contextlib
import csv
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADDON))
sys.path.insert(0, str(ADDON.parent / "autotest"))

import thresholds as th  # noqa: E402
from replay import daily_report as dr  # noqa: E402
from tests.test_learner import Feeder, walk_fn  # noqa: E402
from tests.test_p6_learner import OUT, POS, sit, zone_learner  # noqa: E402

TOPIC = "led_matrix_node/radar/ld2454/frames"


class Recorder:
    """Stands in for the learner behind the tests' Feeder: keeps the frames payloads as capture lines. ``drop`` batches are lost."""

    def __init__(self):
        self.lines = []
        self.drop = 0

    def handle(self, ev):
        if self.drop > 0:
            self.drop -= 1
            return []
        self.lines.append({"recv_ms": ev.recv_ms, "topic": TOPIC, "payload": ev.payload.decode("ascii")})
        return []

    def tick(self, now_ms):
        return []


def zone_row(**kw):
    row = {"periods": 0, "short_periods": 0, "flips": 0, "edge_leaves": 0, "hold_leaves": 0, "door_leaves": 0, "gaps": 0,
           "gap_max_s": 0, "occ_s": 0, "enters": 0}
    row.update(kw)
    return row


def build_day(root: Path, date: str, sessions=(), quality=None, with_state=True, drop_at_batch=None, name=None):
    """A daily folder. ``sessions`` = [(start_s, seated_s)]: walk in (6 s), sit, walk out (6 s), all in simulated seconds."""
    folder = root / (name or date)
    folder.mkdir(parents=True, exist_ok=True)
    rec = Recorder()
    f = Feeder(rec)
    f.idle_until(20_000)
    for start, seated in sessions:
        a = start * 1000
        f.idle_until(a)
        f.targets_until(a + 6000, walk_fn(OUT, POS, a, a + 6000))
        f.targets_until(a + 6000 + seated * 1000, sit(POS))
        b = a + 6000 + seated * 1000
        f.targets_until(b + 6000, walk_fn(POS, OUT, b, b + 6000))
    f.idle_until(f.next_ms + 120_000)
    lines = rec.lines
    if drop_at_batch is not None:
        del lines[drop_at_batch:drop_at_batch + 1]
    (folder / "capture-2026-01-05T00.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8", newline="\n")
    if with_state:
        (folder / "state.json").write_text(json.dumps(zone_learner().export_state()), encoding="utf-8", newline="\n")
    if quality is not None:
        (folder / "quality.json").write_text(json.dumps({"date": date, "version": "0.7.3", "zones": quality, "pooled": {}}),
                                             encoding="utf-8", newline="\n")
    (folder / "README.txt").write_text("synthetic day\n", encoding="utf-8", newline="\n")
    return folder


CLEAN = [(40 + 150 * k, 50) for k in range(3)]                 # three 50 s sittings, well apart
FLICKER = [(40 + 24 * k, 3) for k in range(14)]                # 14 sittings of 3 s, 24 s apart: short periods, quick offs and ons


def run_cli(*args):
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        code = dr.main([str(a) for a in args])
    return code, buf.getvalue(), err.getvalue()


class ReplayNumbersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.clean = build_day(cls.root / "clean", "2026-01-05", CLEAN)
        cls.flick = build_day(cls.root / "flick", "2026-01-05", FLICKER)
        cls.day_clean = dr.process_day(cls.clean, None, None, 0, "led_matrix_node")
        cls.day_flick = dr.process_day(cls.flick, None, None, 0, "led_matrix_node")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_clean_day_counters_from_the_replay(self):
        d = self.day_clean
        self.assertEqual(d["source"], "replay")                      # no quality.json in this folder
        z = d["replay_quality"]["l0001"]
        self.assertEqual((z["periods"], z["enters"], z["short_periods"], z["flips"]), (3, 3, 0, 0))
        self.assertEqual(z["edge_leaves"] + z["hold_leaves"] + z["door_leaves"] + z["early_leaves"], 3)
        self.assertTrue(120 < z["occ_s"] < 240, z["occ_s"])           # three sittings of 50 s plus the walks
        self.assertEqual((d["flags"], d["verdict"]), ([], "OK"))

    def test_capture_statistics(self):
        c = self.day_clean["capture"]
        self.assertEqual((c["boots"], c["boot_changes"], c["frames_lost"], c["seq_gaps"]), (1, 0, 0, 0))
        self.assertEqual(c["tracks"], 3)
        self.assertTrue(55 < c["track_life_median_s"] < 80, c["track_life_median_s"])
        self.assertEqual(c["gaps_over_ttl"], 2)                       # the idle spells between the sittings (the tail after the last has none)
        self.assertGreater(c["idle_share"], 0.4)
        self.assertAlmostEqual(c["idle_share"] + c["moving_share"], 1.0, places=3)
        self.assertEqual(c["ttl_ms"], 2000)
        self.assertEqual(c["frames"], sum(c["frames_per_local_hour"].values()))

    def test_flickering_day_is_check(self):
        d = self.day_flick
        z = d["replay_quality"]["l0001"]
        self.assertGreaterEqual(z["periods"], 10)
        self.assertGreaterEqual(z["short_periods"], 1)
        codes = {f["code"] for f in d["flags"]}
        self.assertTrue(codes & {"flips", "short"}, (codes, z))
        self.assertEqual(d["verdict"], "CHECK")

    def test_app_counters_and_the_cross_check(self):
        rep = self.day_clean["replay_quality"]
        app = {"l0001": zone_row(periods=3, enters=3, edge_leaves=3, occ_s=rep["l0001"]["occ_s"])}
        folder = build_day(self.root / "xc", "2026-01-05", CLEAN, quality=app)
        d = dr.process_day(folder, None, None, 0, "led_matrix_node")
        self.assertEqual(d["source"], "app")
        self.assertTrue(all(r["ok"] for r in d["crosscheck"]), d["crosscheck"])
        # an app that counts wildly differently from its own capture is flagged (report only, WATCH)
        bad = {"l0001": zone_row(periods=40, short_periods=2, flips=9, enters=40, occ_s=9000, hold_leaves=30, gaps=12, gap_max_s=3)}
        d2 = dr.process_day(build_day(self.root / "xc2", "2026-01-05", CLEAN, quality=bad), None, None, 0, "led_matrix_node")
        self.assertIn("crosscheck", {f["code"] for f in d2["flags"]})

    def test_app_counters_are_judged_with_the_shared_thresholds(self):
        app = {"l0001": zone_row(periods=20, short_periods=8, flips=30, enters=20, occ_s=3600, edge_leaves=20, gap_max_s=40)}
        d = dr.process_day(build_day(self.root / "app_bad", "2026-01-05", CLEAN, quality=app), None, None, 0, "led_matrix_node")
        self.assertEqual({f["code"] for f in d["flags"]} & {"flips", "short", "gap"}, {"flips", "short", "gap"})
        self.assertEqual(d["verdict"], "CHECK")
        self.assertIs(dr.th, th)                                       # one module, one table

    def test_lost_frames_are_counted_and_flagged_watch(self):
        folder = build_day(self.root / "lost", "2026-01-05", CLEAN, drop_at_batch=60)
        d = dr.process_day(folder, None, None, 0, "led_matrix_node")
        self.assertGreater(d["capture"]["frames_lost"], 0)
        self.assertIn("lost", {f["code"] for f in d["flags"]})
        self.assertEqual(d["verdict"], "WATCH")

    def test_missing_state_and_capture_are_handled(self):
        d = dr.process_day(build_day(self.root / "nostate", "2026-01-05", CLEAN, with_state=False), None, None, 0, "led_matrix_node")
        self.assertEqual(d["replay_quality"], {})
        self.assertTrue(any("no state.json" in n for n in d["notes"]))
        only_q = self.root / "onlyq"
        only_q.mkdir()
        (only_q / "quality.json").write_text(json.dumps({"date": "2026-01-06", "version": "0.7.3",
                                                         "zones": {"l0001": zone_row(periods=2, occ_s=100, enters=2, edge_leaves=2)}}))
        d2 = dr.process_day(only_q, None, None, 0, "led_matrix_node")
        self.assertEqual((d2["source"], d2["verdict"], d2["date"]), ("app", "OK", "2026-01-06"))
        self.assertNotIn("capture", d2)

    def test_unused_zone_after_a_used_day(self):
        used = dr.process_day(build_day(self.root / "u1", "2026-01-05", CLEAN, quality={"l0001": zone_row(periods=3, occ_s=100)}),
                              None, None, 0, "led_matrix_node")
        quiet_folder = build_day(self.root / "u2", "2026-01-06", [], quality={"l0001": zone_row()})
        d = dr.process_day(quiet_folder, used, None, 0, "led_matrix_node")
        self.assertIn("unused", {f["code"] for f in d["flags"]})
        d_no_prev = dr.process_day(quiet_folder, None, None, 0, "led_matrix_node")
        self.assertNotIn("unused", {f["code"] for f in d_no_prev["flags"]})


class CliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.share = cls.root / "share"
        daily = cls.share / "radar_zone_learner" / "daily"
        for i in range(8):
            build_day(daily, "2026-02-%02d" % (i + 1), [(40, 40 + 5 * (i % 3))], quality={"l0001": zone_row(
                periods=1, enters=1, edge_leaves=1, occ_s=50 + 5 * (i % 3))})
        cls.daily = daily

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_path_forms_find_the_same_days(self):
        a = dr.find_days(self.daily)
        self.assertEqual(len(a), 8)
        self.assertEqual(dr.find_days(self.share), a)
        self.assertEqual(dr.find_days(self.share / "radar_zone_learner"), a)
        self.assertEqual(dr.find_days(a[3]), [a[3]])
        self.assertEqual(dr.find_days(self.root / "nothing"), [])

    def test_report_files_trend_and_exit_codes(self):
        out = self.root / "out1"
        code, text, _ = run_cli(self.share, "--out", out)
        self.assertEqual(code, 0, text)
        self.assertTrue((out / "daily_report_2026-02-08.md").is_file())
        data = json.loads((out / "daily_report_2026-02-08.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["days"]), 8)
        self.assertEqual(data["verdict"], "OK")
        with open(out / "trend.csv", newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual([r["date"] for r in rows], ["2026-02-%02d" % i for i in range(1, 9)])
        self.assertEqual(tuple(rows[0]), dr.CSV_COLUMNS)
        md = (out / "daily_report_2026-02-08.md").read_text(encoding="utf-8")
        self.assertIn("## Thresholds", md.split("## Overview")[0])        # the threshold table is at the top
        self.assertTrue(md.rstrip().splitlines()[-1].startswith("VERDICT: OK"))
        self.assertNotIn("\r", md)
        self.assertEqual(run_cli(self.root / "empty", "--out", out)[0], 2)
        self.assertEqual(run_cli(self.share, "--bogus")[0], 2)

    def test_baseline_mode(self):
        out = self.root / "out2"
        bl = self.root / "baseline.json"
        code, text, _ = run_cli(self.share, "--out", out, "--make-baseline", "--baseline", bl)
        self.assertEqual(code, 0, text)
        base = json.loads(bl.read_text(encoding="utf-8"))
        self.assertEqual((base["days"], base["complete"], base["from"], base["to"]), (7, True, "2026-02-01", "2026-02-07"))
        self.assertEqual(base["metrics"]["periods"]["median"], 1.0)
        # a flickering day 9 against that baseline
        build_day(self.daily, "2026-02-09", FLICKER, quality={"l0001": zone_row(
            periods=14, short_periods=9, flips=11, enters=14, edge_leaves=14, occ_s=200)})
        try:
            code, text, _ = run_cli(self.share, "--out", out, "--baseline", bl)
            self.assertEqual(code, 0)
            data = json.loads((out / "daily_report_2026-02-09.json").read_text(encoding="utf-8"))
            last = data["days"][-1]
            base_flags = [f for f in last["flags"] if f["code"] == "baseline"]
            self.assertTrue({f["metric"] for f in base_flags} & {"periods", "enters", "short_share", "flips_per_occ_h"}, last["flags"])
            self.assertEqual(last["verdict"], "CHECK")
            self.assertEqual(data["days"][0]["verdict"], "OK")        # the days of the baseline itself stay inside it
            self.assertEqual(run_cli(self.share, "--out", out, "--baseline", self.root / "missing.json")[0], 2)
        finally:
            import shutil
            shutil.rmtree(self.daily / "2026-02-09")

    def test_baseline_math(self):
        base = dr.make_baseline([{"periods": v, "occ_h": 1.0} for v in (4, 5, 5, 6, 40)])
        self.assertEqual(base["metrics"]["periods"], {"median": 5.0, "mad": 1.0})
        self.assertFalse(base["complete"])
        self.assertEqual(dr.baseline_flags({"periods": 7}, base), [])                 # within 3 MAD
        self.assertEqual(len(dr.baseline_flags({"periods": 12}, base)), 1)            # outside 5 +- 6 (the floor of 2)
        flat = dr.make_baseline([{"periods": 5}] * 7)                                  # MAD 0: the floor keeps it from flagging 6
        self.assertEqual(dr.baseline_flags({"periods": 6}, flat), [])

    def test_nothing_private_reaches_the_files(self):
        out = self.root / "out3"
        # a day with a zone NAME in its state and the quality.json carrying an unexpected key: neither may appear
        folder = self.daily / "2026-02-10"
        build_day(self.daily, "2026-02-10", FLICKER, quality={"l0001": zone_row(periods=2, occ_s=30)})
        q = json.loads((folder / "quality.json").read_text())
        q["zones"]["l0001"]["name"] = "Secret desk"
        q["zones"]["l0001"]["x"] = 1234
        (folder / "quality.json").write_text(json.dumps(q))
        try:
            self.assertEqual(run_cli(self.share, "--out", out)[0], 0)
            blob = "".join(p.read_text(encoding="utf-8") for p in out.iterdir())
        finally:
            import shutil
            shutil.rmtree(folder)
        self.assertIn("l0001", blob)                                   # zone ids are allowed
        for banned in ("Desk", "Secret", "1234", "led_matrix_node", TOPIC, '"payload"', "recv_ms", "x_mm", "y_mm"):
            self.assertNotIn(banned, blob)
        self.assertIsNone(re.search(r"\(-?\d+\.\d+, ?-?\d+\.\d+\)", blob))        # no (x, y) pair
        self.assertIsNone(re.search(r'"(x|y|x_m|y_m|cx_m|cy_m|name)":', blob))


class ThresholdsTest(unittest.TestCase):
    def test_every_rule_at_its_boundary(self):
        def codes(**kw):
            return {f["code"] for f in th.evaluate_zones({"z": zone_row(**kw)})}
        self.assertEqual(codes(periods=10, enters=10, occ_s=7200, flips=12, edge_leaves=10), set())            # exactly 6 per hour
        self.assertEqual(codes(periods=10, enters=10, occ_s=7200, flips=13, edge_leaves=10), {"flips"})
        self.assertEqual(codes(periods=10, short_periods=2, occ_s=3600, edge_leaves=10), set())                # exactly 20 %
        self.assertEqual(codes(periods=10, short_periods=3, occ_s=3600, edge_leaves=10), {"short"})
        self.assertEqual(codes(periods=4, short_periods=4, occ_s=100, edge_leaves=4), set())                   # too few periods to judge
        self.assertEqual(codes(periods=1, gap_max_s=15, occ_s=100, edge_leaves=1), set())
        self.assertEqual(codes(periods=1, gap_max_s=15.1, occ_s=100, edge_leaves=1), {"gap"})
        self.assertEqual(codes(periods=4, hold_leaves=2, edge_leaves=2, occ_s=100), set())                     # exactly 50 %
        self.assertEqual(codes(periods=4, hold_leaves=3, edge_leaves=1, occ_s=100), {"hold"})
        self.assertEqual(codes(periods=1, occ_s=20 * 3600, edge_leaves=1), set())
        self.assertEqual(codes(periods=1, occ_s=20 * 3600 + 1, edge_leaves=1), {"occ"})
        self.assertEqual({f["code"] for f in th.lost_flag(0)}, set())
        self.assertEqual({f["code"] for f in th.lost_flag(1)}, {"lost"})
        self.assertEqual(th.lost_flag(5, steady=False), [])

    def test_short_day_cannot_make_a_huge_flip_rate(self):
        # 3 flips in 60 occupied seconds: over the 0.5 h floor that is 6 per hour, not 180
        self.assertEqual(th.evaluate_zones({"z": zone_row(periods=4, flips=3, occ_s=60, edge_leaves=4)}), [])

    def test_unused_rule_and_contract_shape(self):
        prev = {"z": zone_row(periods=2, occ_s=50)}
        self.assertEqual([f["code"] for f in th.evaluate_zones({"z": zone_row()}, prev)], ["unused"])
        self.assertEqual(th.evaluate_zones({"z": zone_row()}, prev, judge_unused=False), [])
        self.assertEqual(th.evaluate_zones({"z": zone_row()}, {"z": zone_row()}), [])
        self.assertIsNone(th.zones_of({"date": "x"}))
        self.assertIsNone(th.zones_of(None))
        self.assertEqual(th.zones_of({"zones": {}}), {})
        self.assertEqual(th.evaluate_zones({"z": "garbage"}), [])


if __name__ == "__main__":
    unittest.main()

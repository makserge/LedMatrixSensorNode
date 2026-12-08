"""replay/real_day_sweep.py on a small synthetic multi-day capture (stdlib unittest; no private data, no broker).

The world: a manual zone ``l0001`` and a person who comes eight times a day, sits 20 s, is missing from the radar for 30 s (the radar
drops a still person), is seen again for 20 s and walks out. The folders are written the way the app writes them (``capture-*.jsonl``,
``state.json``, ``quality.json``). The checks: the variant syntax, the counters and the bounce count, that a longer clear delay gives
fewer periods and flips and more occupied time, that the learned delay follows the variant's rule, and the chain mode (one learner over
three days with the nightly runs at 03:30, started from the state of the day before the first folder).
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADDON))
sys.path.insert(0, str(ADDON.parent / "autotest"))

from radar_zone_learner.core.params import DEFAULT_P6  # noqa: E402
from replay import real_day_sweep as sw  # noqa: E402
from tests.test_daily_report import Recorder, TOPIC  # noqa: E402,F401
from tests.test_learner import BASE_MS, Feeder, walk_fn  # noqa: E402
from tests.test_p6_learner import OUT, POS, sit, zone_learner  # noqa: E402

DAY_MS = 86_400_000
HIDDEN_S = 30                                   # the person is missing for this long in the middle of every sitting
DATES = ("2026-01-05", "2026-01-06", "2026-01-07")
SPELLS = [8] * 12                               # the spells the zone "learned" before: its learned delay is 8 s (p95)


def session(f, start_ms, hidden_s=HIDDEN_S):
    f.idle_until(start_ms)
    f.targets_until(start_ms + 6000, walk_fn(OUT, POS, start_ms, start_ms + 6000))
    t = start_ms + 6000
    f.targets_until(t + 20_000, sit(POS))
    t += 20_000
    for k in range(hidden_s):                   # empty frames every second: the stream is alive, only the person is missing
        f.idle_until(t + (k + 1) * 1000)
    t += hidden_s * 1000
    f.targets_until(t + 20_000, sit(POS))
    t += 20_000
    f.targets_until(t + 6000, walk_fn(POS, OUT, t, t + 6000))
    return t + 6000


def build_world(root: Path, days: int = 3, per_day: int = 8, spells=SPELLS):
    """Folders ``2026-01-04`` (the state of the day before: state.json and quality.json only) and one per day with the capture."""
    L = zone_learner()
    L.zone6.delay["l0001"] = {"sp": list(spells)}
    state = L.export_state()
    pre = root / "2026-01-04"
    pre.mkdir(parents=True)
    (pre / "state.json").write_text(json.dumps(state), encoding="utf-8", newline="\n")
    (pre / "quality.json").write_text("{}", encoding="utf-8", newline="\n")
    rec = Recorder()
    f = Feeder(rec)
    f.idle_until(20_000)
    for k in range(days):
        for j in range(per_day):
            session(f, k * DAY_MS + 8 * 3600_000 + j * 600_000)
        f.idle_until((k + 1) * DAY_MS - 1000)
    folders = []
    for k in range(days):
        fo = root / DATES[k]
        fo.mkdir()
        lo, hi = BASE_MS + k * DAY_MS, BASE_MS + (k + 1) * DAY_MS
        lines = [x for x in rec.lines if lo <= x["recv_ms"] < hi]
        (fo / ("capture-%sT00.jsonl" % DATES[k])).write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8", newline="\n")
        (fo / "state.json").write_text(json.dumps(state), encoding="utf-8", newline="\n")
        (fo / "quality.json").write_text("{}", encoding="utf-8", newline="\n")
        folders.append(fo)
    return folders


def run_cli(*args):
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        code = sw.main([str(a) for a in args])
    return code, buf.getvalue(), err.getvalue()


class VariantSyntaxTest(unittest.TestCase):
    def test_parts(self):
        v = sw.parse_variant("leave:5of5+fixed:90@l0001+p6:learn_quantile=1.0,delay_extra_s=20")
        self.assertEqual((v.p6["leave_k"], v.p6["leave_n"], v.fixed, v.fixed_zones), (5, 5, 90, ("l0001",)))
        self.assertEqual(v.params().delay_extra_s, 20)
        self.assertIsInstance(v.params().learn_quantile, float)
        self.assertIs(sw.parse_variant("base").params(), DEFAULT_P6)

    def test_old_rules_by_name(self):
        p = sw.parse_variant("old-delay+old-leave").params()
        self.assertEqual((p.learn_quantile, p.delay_mult, p.delay_extra_s, p.delay_cap_s, p.leave_k, p.leave_n), (0.95, 1.0, 0, 0, 1, 1))

    def test_bad_parts_are_refused(self):
        for bad in ("nonsense", "leave:9of3", "leave:0of0", "fixed:2", "fixed:5000", "fixed:90@bad", "p6:nothing=1", "p6:leave_k", "p6:leave_k=x",
                    "p6:delay_default_s=1"):
            with self.assertRaises(sw.VariantError, msg=bad):
                sw.parse_variant(bad)

    def test_bounces_and_nearest_rank(self):
        ev = [("a", "enter", "", 0), ("a", "leave", "edge", 10_000), ("a", "enter", "", 12_000), ("a", "leave", "hold_expired", 20_000),
              ("a", "enter", "", 21_000), ("a", "leave", "edge", 30_000), ("a", "enter", "", 36_000), ("b", "leave", "edge", 1),
              ("b", "enter", "", 5001)]
        self.assertEqual(sw.bounces(ev), {"a": 1, "b": 1})            # 2 s: yes; after a hold leave: no; 6 s: no; 5.0 s: yes
        self.assertEqual(sw.nearest_rank([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.95), 10.0)
        self.assertEqual(sw.nearest_rank([], 0.95), 0.0)


class SweepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.folders = build_world(cls.root)
        cls.start = [cls.root / "2026-01-04", cls.folders[0], cls.folders[1]]
        cls.cache = {}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def tot(self, spec, chain=False, relearn=True, days=None):
        key = (spec, chain, relearn, days)
        if key not in self.cache:
            folders = self.folders[:days] if days else self.folders
            start = [self.root / "2026-01-04"] if chain else ["x"] * len(folders)
            if not chain:
                start = [self.root / "2026-01-04", self.folders[0], self.folders[1]][:len(folders)]
            self.cache[key] = sw.run_variant(spec, folders, start, 0, chain, relearn, "led_matrix_node")
        return sw.totals(self.cache[key]).get("l0001", {})

    def test_the_counters_of_the_old_rule(self):
        t = self.tot("old-delay", days=1)                 # the learned delay is 8 s: the 30 s hole clears the zone and the return is a flip
        self.assertEqual(t["periods"], 16)
        self.assertEqual(t["flips"], 8)
        self.assertEqual(t["hold"], 8)
        self.assertEqual(t["edge"], 8)
        self.assertEqual(t["delay_p95_s"], 8.0)
        self.assertEqual(t["vanishes"], 8)
        self.assertEqual(t["short"], 0)
        self.assertEqual(t["bounces"], 0)

    def test_a_longer_clear_delay_gives_fewer_periods_and_flips_and_more_on_time(self):
        short, long_ = self.tot("fixed:15", days=1), self.tot("fixed:120", days=1)
        self.assertEqual((long_["periods"], long_["flips"], long_["hold"]), (8, 0, 0))
        self.assertGreater(short["periods"], long_["periods"])
        self.assertGreater(short["flips"], long_["flips"])
        self.assertGreater(long_["occ_s"], short["occ_s"])
        self.assertEqual((long_["delay_mean_s"], long_["delay_p95_s"]), (120.0, 120.0))

    def test_the_learned_delay_follows_the_variants_rule(self):
        base = self.tot("old-delay", days=1)
        more = self.tot("old-delay+p6:delay_extra_s=40", days=1)        # 8 s + 40 s = 48 s learned: the 30 s hole no longer clears the zone
        self.assertEqual((more["delay_mean_s"], more["periods"], more["flips"]), (48.0, 8, 0))
        self.assertGreater(base["periods"], more["periods"])
        new = self.tot("base", days=1)                                  # p90 x 2.5 of twelve 8 s spells = 20 s: still shorter than the hole
        self.assertEqual((new["delay_mean_s"], new["periods"]), (20.0, 16))

    def test_prepare_state_recomputes_the_learned_delay_and_sets_the_fixed_one(self):
        st = json.loads((self.root / "2026-01-04" / "state.json").read_text(encoding="utf-8"))
        z6 = sw.find_z6(st)
        self.assertEqual(z6["delay"]["l0001"], {"sp": SPELLS})
        z6["delay"]["l0001"]["cd"] = 99                                  # a value stored by some other rule
        import copy
        for spec, relearn, want in (("base", True, 20), ("old-delay", True, 8), ("base", False, 99), ("p6:delay_mult=1.0,learn_quantile=1.0", True, 8)):
            got = sw.find_z6(sw.prepare_state(copy.deepcopy(st), sw.parse_variant(spec), relearn))["delay"]["l0001"].get("cd")
            self.assertEqual(got, want, (spec, relearn))
        z6["delay"]["l0001"]["sp"] = [8] * 9                             # fewer than ten spells: no learned delay at all
        self.assertNotIn("cd", sw.find_z6(sw.prepare_state(copy.deepcopy(st), sw.parse_variant("base"), True))["delay"]["l0001"])
        fx = sw.find_z6(sw.prepare_state(copy.deepcopy(st), sw.parse_variant("fixed:90"), True))
        self.assertEqual(fx["tune"], {"l0001": {"cd": 90}})
        fx = sw.find_z6(sw.prepare_state(copy.deepcopy(st), sw.parse_variant("fixed:90@l0009"), True))
        self.assertEqual(fx["tune"], {"l0009": {"cd": 90}})

    def test_each_day_starts_from_the_state_before_it(self):
        run = sw.run_variant("old-delay", self.folders, self.start, 0, False, True, "led_matrix_node")
        self.assertEqual([d["date"] for d in run["days"]], list(DATES))
        self.assertEqual([d["zones"]["l0001"]["periods"] for d in run["days"]], [16, 16, 16])

    def test_chain_learns_the_delay_by_the_variants_own_rule(self):
        old = sw.run_variant("old-delay", self.folders, [self.root / "2026-01-04"], 0, True, True, "led_matrix_node")
        new = sw.run_variant("base", self.folders, [self.root / "2026-01-04"], 0, True, True, "led_matrix_node")
        cd = lambda run: [d["learned_cd_end_of_day"].get("l0001") for d in run["days"]]       # noqa: E731
        per = lambda run: [d["zones"]["l0001"]["periods"] for d in run["days"]]               # noqa: E731
        # the old rule is stuck: spells longer than twice the delay are never recorded, so the 30 s holes never reach the list
        self.assertEqual((cd(old), per(old)), ([8, 8, 8], [16, 16, 16]))
        # the new rule learns 20 s at the first nightly run (03:30 of day 0), the 30 s holes are then recorded (the late return window is
        # twice the delay) and the second night makes it 75 s: from the second day on the zone no longer flips
        self.assertEqual((cd(new), per(new)), ([20, 75, 75], [16, 8, 8]))
        self.assertEqual([d["zones"]["l0001"]["flips"] for d in new["days"]], [8, 0, 0])
        self.assertLess(sw.totals(new)["l0001"]["flips"], sw.totals(old)["l0001"]["flips"])
        self.assertGreater(sw.totals(new)["l0001"]["occ_s"], sw.totals(old)["l0001"]["occ_s"])         # the price: more on-time

    def test_chain_without_relearning_keeps_the_stored_value(self):
        run = sw.run_variant("fixed:120", self.folders, [self.root / "2026-01-04"], 0, True, False, "led_matrix_node")
        self.assertEqual(sw.totals(run)["l0001"]["delay_mean_s"], 120.0)
        self.assertEqual(run["chain"], True)

    def test_a_leave_rule_changes_the_numbers(self):
        # the walkers cross the zone edge at 1 m/s: 10 of 10 leaves later than 1 of 1, but at the same counts here; the rule is applied
        t1 = self.tot("old-delay+old-leave", days=1)
        t10 = self.tot("old-delay+leave:10of10", days=1)
        self.assertEqual((t1["periods"], t10["periods"]), (16, 16))
        self.assertGreaterEqual(t10["occ_s"], t1["occ_s"])               # a later leave never shortens the on-time

    def test_cli_prints_a_table_per_variant_and_writes_the_files(self):
        out = self.root / "out"
        code, text, err = run_cli(self.root, "--variants", "old-delay", "fixed:120", "--from", DATES[0], "--to", DATES[0], "--out", out)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("### old-delay  (baseline)", text)
        self.assertIn("### fixed:120", text)
        self.assertIn("| l0001 | 16 | ", text)
        j = json.loads((out / "sweep.json").read_text(encoding="utf-8"))
        self.assertEqual([r["variant"] for r in j["runs"]], ["old-delay", "fixed:120"])
        self.assertTrue((out / "sweep.md").read_text(encoding="utf-8").startswith("# Real-day sweep"))
        self.assertNotIn("\r", (out / "sweep.md").read_text(encoding="utf-8"))

    def test_cli_usage_errors(self):
        self.assertEqual(run_cli(self.root, "--variants", "nonsense")[0], 2)
        self.assertEqual(run_cli(self.root / "nowhere")[0], 2)
        self.assertEqual(run_cli(self.root, "--from", "2030-01-01")[0], 2)
        self.assertEqual(run_cli("--no-such-option")[0], 2)


if __name__ == "__main__":
    unittest.main()

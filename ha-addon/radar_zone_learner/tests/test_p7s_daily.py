"""0.7.3: the switch 'Daily export' (ON by default), the rolling capture and the daily export into ``/share``.

Every test works in temporary folders and injects the share root: nothing here can touch the real /share."""
import json
import os
import shutil
import unittest
from datetime import date
from pathlib import Path

from radar_zone_learner.core.p5state import P5State, default_settings
from radar_zone_learner.core.types import FixedOffsetTime, SETTING_DEFAULTS, SETTING_NAMES, SettingSwitch, StatusChanged
from radar_zone_learner.shell import debugexport as DX
from radar_zone_learner.shell.capture import DebugCapture
from radar_zone_learner.shell.debugexport import DAILY_RE, SHARE_SUBDIR, capture_overlaps_day, export_daily
from radar_zone_learner.shell.p7 import DAILY_AT_S, DAILY_LAST_NAME, P7Layer
from radar_zone_learner.shell.topics_p7 import build_topics_p7
from tests._tmp import tmpdir
from tests.fakes import FakeClock, quiet_logs
from tests.p5_harness import make_settings
from tests.p6_harness import zone_view
from tests.p7s_harness import LayerRig7
from tests.test_p7s_debugexport import CAN_LINK

FRAMES = "led_matrix_node/radar/ld2454/frames"
CAP_STATE = "radar_zones/learner/debug_capture"
CAP_SET = "radar_zones/learner/debug_capture/set"
DAILY_STATE = "radar_zones/learner/daily_export"
DAILY_SET = "radar_zones/learner/daily_export/set"
EVENT = "radar_zones/review/event"
T0 = 1_767_571_200_000                      # 2026-01-05 00:00:00 UTC
HOUR_MS = 3600 * 1000
DAY_MS = 86400 * 1000
D5 = date(2026, 1, 5).toordinal()


def payload(n, size=40):
    return json.dumps({"boot": "0a1b2c3d", "t": n, "frames": [{"x": n, "y": "p" * size}]}).encode()


# ---------------------------------------------------------------- the rolling capture
class RollingCaptureTest(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self._tmp = tmpdir()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.clock = FakeClock(mono=1000.0, wall_ms=T0)
        self.folder = self.dir / "capture"

    def make(self, **kw):
        cap = DebugCapture(self.dir, self.clock.clock_ms, self.clock.monotonic, topic=FRAMES, **kw)
        self.addCleanup(cap.stop)
        return cap

    def files(self):
        return sorted(p.name for p in self.folder.glob("*")) if self.folder.exists() else []

    def hour(self, cap, h, n=20):
        self.clock.wall_ms = T0 + h * HOUR_MS
        for k in range(n):
            cap.on_frames(self.clock.wall_ms + k, payload(k))

    def test_a_rolling_capture_has_no_48_hour_limit(self):
        cap = self.make()
        cap.start(rolling=True)
        self.clock.advance(3 * 86400)
        cap.tick()
        self.assertTrue(cap.active)
        self.assertTrue(cap.rolling)

    def test_a_manual_capture_still_stops_after_48_hours_and_at_the_size_cap(self):
        cap = self.make()
        cap.start()
        self.clock.mono += 172800 + 1
        cap.tick()
        self.assertEqual((cap.active, cap.stop_reason), (False, "limit_time"))
        cap = self.make(max_bytes=500)
        cap.start()
        self.hour(cap, 0)
        cap.tick()
        self.assertEqual((cap.active, cap.stop_reason), (False, "limit_size"))

    def test_over_the_cap_the_oldest_hourly_files_are_deleted_and_it_stays_on(self):
        cap = self.make(max_bytes=3000)
        cap.start(rolling=True)
        for h in range(6):
            self.hour(cap, h)
            cap.tick()
        self.assertTrue(cap.active)
        self.assertEqual(cap.stop_reason, None)
        names = self.files()
        self.assertIn("capture-20260105-05.jsonl", names)                  # the file being written is never deleted
        self.assertNotIn("capture-20260105-00.jsonl", names)               # the oldest went first
        self.assertEqual(names, sorted(names))
        self.assertGreater(cap.trimmed, 0)
        self.assertLessEqual(cap.stats()["bytes"], 3000 + 1500)            # about the cap: one file of the hour may exceed it
        self.assertEqual(cap.stats()["files"], len(names))

    def test_the_oldest_are_deleted_by_name_not_by_modification_time(self):
        cap = self.make(max_bytes=2500)
        cap.start(rolling=True)
        self.hour(cap, 0)
        self.hour(cap, 1)
        self.hour(cap, 2)
        os.utime(self.folder / "capture-20260105-00.jsonl", (T0 / 1000 + 10 ** 6, T0 / 1000 + 10 ** 6))   # looks newest
        cap.tick()
        self.assertNotIn("capture-20260105-00.jsonl", self.files())

    def test_a_single_file_over_the_cap_drops_frames_of_that_hour_and_never_switches_off(self):
        cap = self.make(max_bytes=1000)
        cap.start(rolling=True)
        self.hour(cap, 0, n=40)
        cap.tick()
        self.assertTrue(cap.active)
        size = cap.stats()["bytes"]
        self.assertGreater(size, 1000)
        for k in range(10):
            cap.on_frames(self.clock.wall_ms + 100 + k, payload(k))
        self.assertEqual(cap.dropped_full, 10)
        self.assertEqual(cap.stats()["bytes"], size)
        self.hour(cap, 1, n=5)                                             # the next hour: a new file, written again
        cap.tick()
        self.assertTrue(cap.active)
        self.assertIn("capture-20260105-01.jsonl", self.files())
        self.assertNotIn("capture-20260105-00.jsonl", self.files())        # and the full one is now the oldest: deleted

    def test_files_older_than_72_hours_are_still_deleted_while_rolling(self):
        self.folder.mkdir()
        old = self.folder / "capture-20260101-10.jsonl"
        old.write_text("x\n")
        os.utime(old, (T0 / 1000 - 4 * 86400, T0 / 1000 - 4 * 86400))
        cap = self.make()
        cap.start(rolling=True)
        self.assertNotIn(old.name, self.files())

    def test_the_mode_changes_in_place(self):
        cap = self.make()
        cap.start()
        self.assertFalse(cap.rolling)
        self.assertTrue(cap.start(rolling=True))
        self.assertTrue(cap.rolling)
        self.clock.advance(3 * 86400)
        cap.tick()
        self.assertTrue(cap.active)
        cap.set_rolling(False)                                             # back to manual: a fresh 48 hours
        cap.tick()
        self.assertTrue(cap.active)
        self.clock.advance(172800 + 1)
        cap.tick()
        self.assertFalse(cap.active)

    def test_a_write_error_still_switches_it_off_and_stop_clears_the_mode(self):
        cap = self.make()
        cap.start(rolling=True)
        cap._file_for = lambda ms: (_ for _ in ()).throw(OSError("disk"))
        cap.on_frames(T0, payload(1))
        self.assertEqual((cap.active, cap.stop_reason, cap.rolling), (False, "error", False))


# ---------------------------------------------------------------- the daily export itself
class DailyBase(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.tmp = tmpdir()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.data = root / "data"
        self.share = root / "share"
        (self.data / "capture").mkdir(parents=True)
        self.share.mkdir()
        self.daily = self.share / SHARE_SUBDIR / "daily"
        self.tm = FixedOffsetTime(0)

    def cap(self, name, text="{}\n"):
        p = self.data / "capture" / name
        p.write_bytes(text if isinstance(text, bytes) else text.encode())
        return p

    def state(self, text='{"schema":4}'):
        (self.data / "state.json").write_text(text)

    def run_daily(self, day="2026-01-04", **kw):
        d = date.fromisoformat(day)
        return export_daily(self.data, self.share, day, d.toordinal(), self.tm.local, b'{"q":1}\n', **kw)

    def folders(self):
        return sorted(p.name for p in self.daily.iterdir() if DAILY_RE.match(p.name) and p.is_dir()) if self.daily.exists() else []


class DailyExportTest(DailyBase):
    def test_writes_the_files_that_overlap_the_local_day_the_state_quality_and_a_readme(self):
        self.cap("capture-20260103-23.jsonl")                              # the day before: not in
        self.cap("capture-20260104-00.jsonl", '{"recv_ms":1}\n')
        self.cap("capture-20260104-23.jsonl", '{"recv_ms":2}\n')
        self.cap("capture-20260105-00.jsonl")                              # the day after: not in
        self.state('{"zones":[]}')
        r = self.run_daily()
        self.assertTrue(r.ok, r)
        self.assertEqual(r.folder, "2026-01-04")
        out = self.daily / "2026-01-04"
        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         ["README.txt", "capture-20260104-00.jsonl", "capture-20260104-23.jsonl", "quality.json", "state.json"])
        self.assertEqual((out / "state.json").read_text(), '{"zones":[]}')
        self.assertEqual((out / "quality.json").read_bytes(), b'{"q":1}\n')
        self.assertEqual((out / "capture-20260104-00.jsonl").read_text(), '{"recv_ms":1}\n')
        text = (out / "README.txt").read_text()
        self.assertIn("2026-01-04", text)
        self.assertIn("2 file(s)", text)
        self.assertIn("delete them yourself", text)
        text.encode("ascii")

    def test_the_local_day_decides_not_the_utc_day(self):
        self.tm = FixedOffsetTime(3600)                                    # UTC+1: local 2026-01-04 is 23:00Z Jan 3 to 22:59Z Jan 4
        for name in ("capture-20260103-22.jsonl", "capture-20260103-23.jsonl", "capture-20260104-22.jsonl",
                     "capture-20260104-23.jsonl"):
            self.cap(name)
        self.state()
        r = self.run_daily()
        names = sorted(p.name for p in (self.daily / "2026-01-04").iterdir() if p.name.startswith("capture"))
        self.assertEqual(names, ["capture-20260103-23.jsonl", "capture-20260104-22.jsonl"])
        self.assertTrue(r.ok)

    def test_a_half_hour_offset_includes_both_files_that_straddle_midnight(self):
        local = FixedOffsetTime(1800).local
        d = date(2026, 1, 4).toordinal()
        self.assertTrue(capture_overlaps_day("capture-20260103-23.jsonl", d, local))     # 23:30 to 00:30 local
        self.assertFalse(capture_overlaps_day("capture-20260103-22.jsonl", d, local))
        self.assertTrue(capture_overlaps_day("capture-20260104-23.jsonl", d, local))
        self.assertFalse(capture_overlaps_day("capture-20260104-23.jsonl", d + 1, FixedOffsetTime(0).local))
        self.assertFalse(capture_overlaps_day("notes.txt", d, local))
        self.assertFalse(capture_overlaps_day("capture-20269999-99.jsonl", d, local))

    def test_a_capture_file_is_cut_after_its_last_complete_line(self):
        self.cap("capture-20260104-10.jsonl", '{"recv_ms":1}\n{"recv_ms":2}\n{"recv_ms":3')
        self.state()
        self.run_daily()
        self.assertEqual((self.daily / "2026-01-04" / "capture-20260104-10.jsonl").read_text(),
                         '{"recv_ms":1}\n{"recv_ms":2}\n')

    def test_a_day_without_a_capture_file_still_exports_the_state_and_the_quality(self):
        self.state()
        r = self.run_daily()
        self.assertTrue(r.ok)
        self.assertEqual(sorted(p.name for p in (self.daily / r.folder).iterdir()), ["README.txt", "quality.json", "state.json"])
        self.assertIn("0 file(s)", (self.daily / r.folder / "README.txt").read_text())

    def test_nothing_to_export_is_a_refusal_and_creates_nothing(self):
        r = self.run_daily()
        self.assertEqual((r.ok, r.reason), (False, "empty"))
        self.assertFalse((self.share / SHARE_SUBDIR).exists())

    def test_a_missing_share_is_an_error_and_the_share_itself_is_never_created(self):
        self.state()
        shutil.rmtree(self.share)
        r = self.run_daily()
        self.assertEqual((r.ok, r.reason), (False, "error"))
        self.assertFalse(self.share.exists())

    def test_the_same_day_twice_is_exists_and_keeps_the_first(self):
        self.state('{"a":1}')
        self.assertTrue(self.run_daily().ok)
        self.state('{"a":2}')
        r = self.run_daily()
        self.assertEqual((r.ok, r.reason), (False, "exists"))
        self.assertEqual((self.daily / "2026-01-04" / "state.json").read_text(), '{"a":1}')

    def test_the_newest_seven_daily_folders_are_kept_and_manual_exports_are_a_separate_set(self):
        self.state()
        manual = self.share / SHARE_SUBDIR
        manual.mkdir()
        for k in range(5):
            (manual / ("export-2026010%d-080000" % (k + 1))).mkdir()
        for k in range(1, 10):
            self.assertTrue(self.run_daily("2026-01-%02d" % k).ok)
        self.assertEqual(self.folders(), ["2026-01-%02d" % k for k in range(3, 10)])
        self.assertEqual(len([p for p in manual.iterdir() if p.name.startswith("export-")]), 5)      # not pruned by the daily set
        self.assertTrue(DX.export_debug(self.data, self.share, 1_800_000_000).ok)                    # the manual set prunes to 3
        self.assertEqual(len([p for p in manual.iterdir() if p.name.startswith("export-")]), 3)
        self.assertEqual(self.folders(), ["2026-01-%02d" % k for k in range(3, 10)])                 # and leaves the daily set alone

    def test_pruning_deletes_only_date_named_folders_inside_daily(self):
        self.state()
        self.daily.mkdir(parents=True)
        for name in ("notes", "2026-01-01x", "keep-me"):
            (self.daily / name).mkdir()
        (self.daily / "2026-01-01").write_text("a file, not a folder")
        for k in range(2, 12):
            self.run_daily("2026-01-%02d" % k)
        self.assertTrue({"notes", "2026-01-01x", "keep-me"} <= {p.name for p in self.daily.iterdir()})
        self.assertTrue((self.daily / "2026-01-01").is_file())
        self.assertEqual(self.folders(), ["2026-01-%02d" % k for k in range(5, 12)])

    def test_a_bad_day_name_never_leaves_the_base(self):
        self.state()
        for bad in ("../../evil", "2026-01-04/../x", "", "2026-1-4", "x" * 300, "2026-01-04\n"):
            r = export_daily(self.data, self.share, bad, D5, self.tm.local, b"{}")
            self.assertEqual((r.ok, r.reason), (False, "error"), bad)
        self.assertFalse((self.share / SHARE_SUBDIR).exists())
        self.assertEqual([p for p in self.share.iterdir()], [])

    def test_the_budget_is_100_mib_the_state_first_then_the_newest_capture_files(self):
        self.cap("capture-20260104-07.jsonl", "a" * 40 + "\n")
        self.cap("capture-20260104-08.jsonl", "b" * 40 + "\n")
        self.state("{}")
        r = self.run_daily(max_bytes=2 + 8 + 41)                           # the state, the quality line, one capture file
        self.assertTrue(r.ok)
        self.assertEqual(r.left_out, 1)
        names = sorted(p.name for p in (self.daily / r.folder).iterdir())
        self.assertEqual(names, ["README.txt", "capture-20260104-08.jsonl", "quality.json", "state.json"])
        self.assertIn("left out", (self.daily / r.folder / "README.txt").read_text())

    def test_a_state_over_the_limit_is_too_large(self):
        self.state("x" * 100)
        r = self.run_daily(max_bytes=50)
        self.assertEqual((r.ok, r.reason), (False, "too_large"))

    def test_a_failed_export_leaves_no_temporary_folder(self):
        self.state()
        real = DX._copy

        def boom(*a, **k):
            raise OSError("disk full")
        DX._copy = boom
        try:
            r = self.run_daily()
        finally:
            DX._copy = real
        self.assertEqual((r.ok, r.reason), (False, "error"))
        self.assertEqual([p.name for p in self.daily.iterdir()], [])

    def test_a_stale_temporary_folder_is_removed(self):
        self.state()
        (self.daily).mkdir(parents=True)
        (self.daily / (DX.TMP_DAILY_PREFIX + "2026-01-01")).mkdir()
        self.assertTrue(self.run_daily().ok)
        self.assertEqual([p.name for p in self.daily.iterdir()], ["2026-01-04"])

    @unittest.skipUnless(CAN_LINK, "no symbolic links here")
    def test_a_link_is_never_followed(self):
        self.state()
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (self.share / SHARE_SUBDIR).mkdir()
        os.symlink(outside, self.daily)                                    # daily itself is a link
        r = self.run_daily()
        self.assertEqual((r.ok, r.reason), (False, "error"))
        self.assertEqual(list(outside.iterdir()), [])
        os.unlink(self.daily)
        os.symlink(outside, self.share / "x")
        self.cap("capture-20260104-10.jsonl")
        (self.data / "capture" / "capture-20260104-11.jsonl").symlink_to(outside / "secret")
        (outside / "secret").write_text("secret\n")
        r = self.run_daily()
        self.assertTrue(r.ok)
        self.assertFalse((self.daily / "2026-01-04" / "capture-20260104-11.jsonl").exists())


# ---------------------------------------------------------------- the layer
def feed_settings(rig, **values):
    rig.feed(StatusChanged("learning", {"settings": values}))


class LayerBase(unittest.TestCase):
    def setUp(self):
        self.rig = LayerRig7(self)
        self.rig.ready(zone_view("z0001", "Desk"))
        self.layer = self.rig.layer
        self.data = self.rig.data_dir
        self.daily = self.rig.share_root / SHARE_SUBDIR / "daily"
        self.addCleanup(self.layer.capture.stop)

    def at(self, day_offset=0, hour=0, minute=0, tick=True):
        """Sets the clocks to ``hour:minute`` of the day ``day_offset`` after 2026-01-05 and ticks the layer once."""
        wall = T0 + day_offset * DAY_MS + hour * HOUR_MS + minute * 60000
        self.rig.clock.mono += max(1.0, (wall - self.rig.clock.wall_ms) / 1000.0)
        self.rig.clock.wall_ms = wall
        if tick:
            self.rig.layer.tick(wall)
            self.rig.ha.process()

    def put(self, *names):
        (self.data / "capture").mkdir(exist_ok=True)
        for name in names:
            (self.data / "capture" / name).write_text('{"recv_ms":1}\n')
        (self.data / "state.json").write_text('{"schema":4}')

    def events(self):
        return [json.loads(p[1]) for p in self.rig.client.published_to(EVENT)]

    def folders(self):
        return sorted(p.name for p in self.daily.iterdir() if DAILY_RE.match(p.name)) if self.daily.exists() else []


class DefaultOnTest(LayerBase):
    def test_the_default_is_on_for_the_core_setting_and_for_the_layer(self):
        self.assertIn("daily_export", SETTING_NAMES)
        self.assertEqual(SETTING_DEFAULTS, {"daily_export": True})
        self.assertTrue(default_settings()["daily_export"])
        self.assertEqual({k: v for k, v in default_settings().items() if k != "daily_export"},
                         {k: False for k in SETTING_NAMES if k != "daily_export"})
        self.assertTrue(self.layer.setting["daily_export"])

    def test_the_switch_state_is_published_on_after_a_connect(self):
        self.assertEqual(self.rig.published(DAILY_STATE)[-1][1], b"ON")

    def test_the_rolling_capture_is_on_at_the_start_and_debug_capture_shows_on(self):
        cap = self.layer.capture
        self.assertTrue(cap.active and cap.rolling)
        self.assertEqual(self.rig.published(CAP_STATE)[-1][1], b"ON")
        attrs = self.layer.attributes()
        self.assertEqual(attrs["capture"]["on"], True)
        self.assertEqual(attrs["capture"]["rolling"], True)
        self.assertEqual((attrs["daily_exports"], attrs["daily_export_refused"], attrs["daily_export_reason"]), (0, 0, ""))

    def test_the_discovery_config_is_a_config_switch_with_its_own_topics(self):
        cfg = [json.loads(p) for t, p in self.layer.discovery() if t == "homeassistant/switch/radar_zones_learner_daily_export/config"]
        self.assertEqual(len(cfg), 1)
        cfg = cfg[0]
        self.assertEqual((cfg["name"], cfg["entity_category"], cfg["command_topic"], cfg["state_topic"]),
                         ("Daily export", "config", DAILY_SET, DAILY_STATE))
        self.assertEqual((cfg["unique_id"], cfg["qos"], cfg["retain"]), ("radar_zones_learner_daily_export", 1, False))

    def test_the_command_maps_to_the_core_setting_and_is_a_command_topic(self):
        topics = self.layer.topics
        self.assertIn(DAILY_SET, topics.command_topics())
        self.assertIn((DAILY_SET, 1), topics.subscriptions())
        self.assertEqual(len(topics.subscriptions()), 37)
        mapper = topics.make_mapper()
        self.assertEqual(mapper.map(DAILY_SET, b"OFF", False, 5), [SettingSwitch("daily_export", False, 5)])
        self.assertEqual(mapper.map(DAILY_SET, b"ON", False, 5), [SettingSwitch("daily_export", True, 5)])
        self.assertEqual(mapper.map(DAILY_SET, b"maybe", False, 5), [])
        self.assertTrue(mapper.map(DAILY_SET, b"OFF", True, 5))            # a retained command is cleared, not obeyed
        self.assertNotIsInstance(mapper.map(DAILY_SET, b"OFF", True, 5)[0], SettingSwitch)


class TwoSwitchesTest(LayerBase):
    def test_debug_capture_off_is_refused_while_daily_export_is_on(self):
        self.rig.mapper_event = self.rig.mapper.map(CAP_SET, b"OFF", False, self.rig.ms)
        for ev in self.rig.mapper_event:
            self.rig.send_event(ev)
        self.assertTrue(self.layer.capture.active)
        self.assertEqual(self.rig.published(CAP_STATE)[-1][1], b"ON")

    def test_daily_export_off_stops_the_rolling_capture_and_debug_capture_shows_off(self):
        feed_settings(self.rig, daily_export=False)
        self.rig.run(2)
        self.assertFalse(self.layer.capture.active)
        self.assertEqual(self.rig.published(CAP_STATE)[-1][1], b"OFF")
        self.assertEqual(self.rig.published(DAILY_STATE)[-1][1], b"OFF")
        self.assertEqual(self.layer.capture.stop_reason, "daily_off")
        self.assertFalse(self.layer.attributes()["capture"]["rolling"])

    def test_with_daily_export_off_debug_capture_is_the_manual_switch_of_0_7_2(self):
        feed_settings(self.rig, daily_export=False)
        self.rig.run(2)
        for ev in self.rig.mapper.map(CAP_SET, b"ON", False, self.rig.ms):
            self.rig.send_event(ev)
        cap = self.layer.capture
        self.assertTrue(cap.active)
        self.assertFalse(cap.rolling)                                      # manual: 48 h limit, stops at the size cap
        self.rig.run(2)
        self.assertTrue(cap.active)                                        # and a manual capture is not stopped by the sync
        for ev in self.rig.mapper.map(CAP_SET, b"OFF", False, self.rig.ms):
            self.rig.send_event(ev)
        self.assertFalse(cap.active)
        self.assertEqual(self.rig.published(CAP_STATE)[-1][1], b"OFF")

    def test_daily_export_on_again_turns_a_manual_capture_into_the_rolling_one(self):
        feed_settings(self.rig, daily_export=False)
        self.rig.run(2)
        for ev in self.rig.mapper.map(CAP_SET, b"ON", False, self.rig.ms):
            self.rig.send_event(ev)
        feed_settings(self.rig, daily_export=True)
        self.rig.run(2)
        self.assertTrue(self.layer.capture.active and self.layer.capture.rolling)

    def test_daily_export_on_starts_the_capture_again(self):
        feed_settings(self.rig, daily_export=False)
        self.rig.run(2)
        feed_settings(self.rig, daily_export=True)
        self.rig.run(2)
        self.assertTrue(self.layer.capture.active and self.layer.capture.rolling)
        self.assertEqual(self.rig.published(CAP_STATE)[-1][1], b"ON")

    def test_a_rolling_capture_that_stopped_on_a_write_error_is_started_again_after_10_minutes(self):
        cap = self.layer.capture
        cap.stop("error")
        self.rig.run(5)
        self.assertFalse(cap.active)                                       # not every second
        self.rig.run(601)
        self.assertTrue(cap.active and cap.rolling)

    def test_forget_all_restarts_the_rolling_capture_empty_and_keeps_the_daily_folders(self):
        self.put("capture-20260104-10.jsonl")
        self.at(0, 5)
        self.assertEqual(self.folders(), ["2026-01-04"])
        self.layer.capture.on_frames(self.rig.ms, payload(1))
        self.layer.capture.stop("manual")
        self.layer.capture._close()
        before = sorted(p.name for p in (self.daily / "2026-01-04").iterdir())
        n = self.layer.purge_capture()
        self.assertGreaterEqual(n, 1)
        self.assertEqual([p.name for p in (self.data / "capture").glob("capture-*.jsonl")], [])
        self.assertTrue(self.layer.capture.active and self.layer.capture.rolling)
        self.assertEqual(sorted(p.name for p in (self.daily / "2026-01-04").iterdir()), before)
        self.assertEqual(self.rig.published(CAP_STATE)[-1][1], b"ON")


class ScheduleTest(LayerBase):
    def test_nothing_before_04_00_and_one_export_of_yesterday_at_04_00(self):
        self.put("capture-20260104-10.jsonl")
        self.at(0, 3, 59)
        self.assertEqual(self.folders(), [])
        self.at(0, 4, 0)
        self.assertEqual(self.folders(), ["2026-01-04"])
        self.assertEqual(self.layer.daily_exports, 1)
        self.assertEqual(self.layer.attributes()["daily_export_last"], "2026-01-04")
        self.assertEqual(DAILY_AT_S, 4 * 3600)

    def test_once_per_day_however_often_it_ticks(self):
        self.put("capture-20260104-10.jsonl")
        self.at(0, 4, 0)
        for minute in range(1, 30):
            self.at(0, 4, minute)
        self.at(0, 23, 59)
        self.assertEqual(self.layer.daily_exports, 1)
        self.assertEqual(self.folders(), ["2026-01-04"])

    def test_a_day_that_was_missed_is_done_at_the_first_tick_after_04_00(self):
        self.put("capture-20260104-10.jsonl")
        self.at(0, 2, 0)                                                   # the app was down at 04:00 and is up again at 09:17
        self.assertEqual(self.folders(), [])
        self.at(0, 9, 17)
        self.assertEqual(self.folders(), ["2026-01-04"])
        self.at(0, 9, 18)
        self.assertEqual(self.layer.daily_exports, 1)

    def test_the_next_day_exports_the_next_date(self):
        self.put("capture-20260104-10.jsonl", "capture-20260105-10.jsonl")
        self.at(0, 4, 0)
        self.at(1, 3, 59)
        self.assertEqual(self.folders(), ["2026-01-04"])
        self.at(1, 4, 0)
        self.assertEqual(self.folders(), ["2026-01-04", "2026-01-05"])
        self.assertIn("capture-20260105-10.jsonl", [p.name for p in (self.daily / "2026-01-05").iterdir()])

    def test_the_last_exported_day_is_persisted_and_a_restart_does_not_export_again(self):
        self.put("capture-20260104-10.jsonl")
        self.at(0, 4, 0)
        self.assertEqual((self.data / DAILY_LAST_NAME).read_text(), "2026-01-04")
        shutil.rmtree(self.daily / "2026-01-04")                           # the owner deleted it: it is not made again
        other = P7Layer(self.layer.topics, lambda *a, **k: True, self.data, monotonic=self.rig.clock.monotonic,
                        clock_ms=self.rig.clock.clock_ms, share_root=self.rig.share_root)
        other.capture.stop()
        other.tick(self.rig.ms)
        other.tick(self.rig.ms + 1000)
        self.assertEqual((other.daily_exports, other._daily_last), (0, "2026-01-04"))
        self.assertEqual(self.folders(), [])

    def test_a_lost_last_day_file_finds_the_folder_and_does_not_count_a_second_export(self):
        self.put("capture-20260104-10.jsonl")
        self.at(0, 4, 0)
        (self.data / DAILY_LAST_NAME).unlink()
        other = P7Layer(self.layer.topics, lambda *a, **k: True, self.data, monotonic=self.rig.clock.monotonic,
                        clock_ms=self.rig.clock.clock_ms, share_root=self.rig.share_root)
        other.capture.stop()
        other.tick(self.rig.ms)
        self.assertEqual((other.daily_exports, other.daily_export_refused, other._daily_last), (0, 0, "2026-01-04"))

    def test_a_damaged_last_day_file_is_ignored(self):
        (self.data / DAILY_LAST_NAME).write_text("garbage\x00")
        self.put("capture-20260104-10.jsonl")
        self.at(0, 5, 0)
        self.assertEqual(self.folders(), ["2026-01-04"])

    def test_the_local_time_decides(self):
        self.layer.time_model = FixedOffsetTime(2 * 3600)                  # local = UTC + 2: 04:00 local is 02:00 UTC
        self.put("capture-20260105-00.jsonl")
        self.at(0, 1, 59)
        self.assertEqual(self.folders(), [])
        self.at(0, 2, 0)
        self.assertEqual(self.folders(), ["2026-01-04"])                   # local date is Jan 5, so Jan 4 is the day before

    def test_nothing_when_the_switch_is_off(self):
        feed_settings(self.rig, daily_export=False)
        self.put("capture-20260104-10.jsonl")
        self.at(0, 12, 0)
        self.assertEqual(self.folders(), [])
        self.assertFalse(self.daily.exists())
        feed_settings(self.rig, daily_export=True)
        self.at(0, 12, 1)
        self.assertEqual(self.folders(), ["2026-01-04"])                   # switched on: yesterday is made at once

    def test_seven_daily_folders_are_kept(self):
        for k in range(10):
            self.put("capture-202601%02d-10.jsonl" % (4 + k))
            self.at(k, 4, 0)
        self.assertEqual(self.folders(), ["2026-01-%02d" % d for d in range(7, 14)])
        self.assertEqual(self.layer.daily_exports, 10)

    def test_the_quality_file_holds_the_counters_of_that_day_and_the_version(self):
        d = date(2026, 1, 4).toordinal()
        self.rig.learner.quality[d] = {"date": "2026-01-04", "zones": {"z0001": {"periods": 3}}, "pooled": {"periods": 3}}
        self.put("capture-20260104-10.jsonl")
        self.at(0, 4, 0)
        q = json.loads((self.daily / "2026-01-04" / "quality.json").read_text())
        self.assertEqual((q["date"], q["counted"], q["zones"], q["pooled_day"]),
                         ("2026-01-04", True, {"z0001": {"periods": 3}}, {"periods": 3}))
        self.assertEqual(q["version"], __import__("radar_zone_learner.core.types", fromlist=["x"]).APP_VERSION)
        self.assertIsNone(q["pooled_nights"])

    def test_a_day_the_learner_did_not_count_says_so(self):
        self.put("capture-20260104-10.jsonl")
        self.at(0, 4, 0)
        q = json.loads((self.daily / "2026-01-04" / "quality.json").read_text())
        self.assertEqual((q["counted"], q["zones"], q["pooled_day"]), (False, {}, None))

    def test_the_pooled_record_of_the_nights_is_in_the_quality_file(self):
        from tests.p7s_harness import tuning_line
        self.layer.on_output(tuning_line(1, sn=2), self.rig.ms)
        self.put("capture-20260104-10.jsonl")
        self.at(0, 4, 0)
        q = json.loads((self.daily / "2026-01-04" / "quality.json").read_text())
        self.assertEqual((q["pooled_nights"]["n"], q["pooled_nights"]["sum"]["sn"]), (1, 2))


class RefusalTest(LayerBase):
    def test_a_missing_share_is_counted_once_a_day_fires_the_event_and_is_retried(self):
        shutil.rmtree(self.rig.share_root)
        self.put("capture-20260104-10.jsonl")
        self.at(0, 4, 0)
        self.assertEqual((self.layer.daily_exports, self.layer.daily_export_refused, self.layer.daily_export_reason),
                         (0, 1, "error"))
        self.assertEqual(self.events(), [{"reason": "error", "source": "daily", "event_type": "export_refused"}])
        self.assertFalse(self.rig.share_root.exists())                     # /share itself is never created
        self.at(0, 4, 10)                                                  # inside the retry gap: no attempt
        self.at(0, 4, 31)                                                  # a retry: refused again, not counted again
        self.at(0, 5, 5)
        self.assertEqual(self.layer.daily_export_refused, 1)
        self.assertEqual(len(self.events()), 1)
        self.rig.share_root.mkdir()                                        # the share is back
        self.at(0, 5, 40)
        self.assertEqual(self.folders(), ["2026-01-04"])
        self.assertEqual((self.layer.daily_exports, self.layer.daily_export_refused, self.layer.daily_export_reason),
                         (1, 1, ""))
        self.assertEqual(len(self.events()), 1)

    def test_nothing_to_export_is_refused_with_the_reason_empty(self):
        self.at(0, 4, 0)
        self.assertEqual((self.layer.daily_export_refused, self.layer.daily_export_reason), (1, "empty"))
        self.assertEqual(self.events()[0]["reason"], "empty")

    def test_a_new_day_counts_a_new_refusal(self):
        self.at(0, 4, 0)
        self.at(1, 4, 0)
        self.assertEqual(self.layer.daily_export_refused, 2)
        self.assertEqual(len(self.events()), 2)

    def test_the_log_has_counts_and_reasons_only(self):
        self.put("capture-20260104-10.jsonl")
        with self.assertLogs("radar_zone_learner.p7", level="INFO") as cm:
            self.at(0, 4, 0)
        text = " ".join(r.getMessage() for r in cm.records)
        self.assertRegex(text, r"daily export: \d+ files, \d+ bytes")
        self.assertNotIn(str(self.rig.share_root), text)
        self.assertNotIn("Desk", text)

    def test_a_layer_without_a_data_folder_does_nothing(self):
        layer = P7Layer(self.layer.topics, lambda *a, **k: True, None, share_root=self.rig.share_root)
        layer.tick(T0 + 5 * HOUR_MS)
        self.assertEqual((layer.daily_exports, layer.daily_export_refused), (0, 0))
        self.assertFalse(self.daily.exists())


class DefaultForExistingInstallsTest(unittest.TestCase):
    """The persistence of the default ON: a state written before 0.7.3 has no ``daily_export`` and loads as ON."""

    def test_a_p5_section_without_the_key_loads_on_and_a_stored_off_stays_off(self):
        old = {"settings": {"approve_sched": True, "guests_pause": False, "pets": True, "detail_text": False}}
        s = P5State()
        s.load(old, 2800)
        self.assertTrue(s.setting("daily_export"))
        self.assertTrue(s.setting("pets"))
        self.assertFalse(s.setting("detail_text"))
        off = {"settings": dict(old["settings"], daily_export=False)}
        s2 = P5State()
        s2.load(off, 2800)
        self.assertFalse(s2.setting("daily_export"))
        self.assertFalse(s2.export()["settings"]["daily_export"])
        self.assertNotIn("daily_export", s.export()["settings"])           # ON is the default: not written, so the section is 0.7.2's

    def test_a_fresh_section_is_still_the_default_and_an_off_is_not(self):
        s = P5State()
        self.assertTrue(s.is_default())
        self.assertEqual(sorted(s.export()["settings"]), ["approve_sched", "detail_text", "guests_pause", "pets"])
        self.assertTrue(s.set_setting("daily_export", False))
        self.assertFalse(s.is_default())
        self.assertFalse(s.set_setting("daily_export", False))
        self.assertTrue(s.set_setting("daily_export", True))
        self.assertTrue(s.is_default())

    def test_a_non_bool_value_is_a_state_error_like_the_other_switches(self):
        from radar_zone_learner.core.types import StateError
        with self.assertRaises(StateError):
            P5State().load({"settings": {"daily_export": "yes"}}, 2800)

    def test_the_real_learner_loads_an_old_state_with_the_switch_on_and_keeps_an_off(self):
        import json as _json
        from radar_zone_learner.core.learner import Learner
        from tests.p7_harness import make, p7on
        L = make()
        state = _json.loads(_json.dumps(L.export_state()))
        self.assertNotIn("daily_export", state.get("p5", {}).get("settings", {}))   # a fresh install writes no p5 section at all
        L2 = Learner(L.p, L.tm, state, p7params=p7on())
        self.assertTrue(L2._attributes()["settings"]["daily_export"])
        L.handle(SettingSwitch("daily_export", False, L.now + 1000))
        state = _json.loads(_json.dumps(L.export_state()))
        self.assertFalse(state["p5"]["settings"]["daily_export"])
        L3 = Learner(L.p, L.tm, state, p7params=p7on())
        self.assertFalse(L3._attributes()["settings"]["daily_export"])

    def test_forget_all_keeps_the_switch(self):
        from tests.p7_harness import make
        L = make()
        L.handle(SettingSwitch("daily_export", False, L.now + 1000))
        self.assertFalse(L.reset()._attributes()["settings"]["daily_export"])
        L = make()
        self.assertTrue(L.reset()._attributes()["settings"]["daily_export"])


class RealPathTest(unittest.TestCase):
    """No test may write to the real /share: the layer's default share root is only used by ``main``."""

    def test_the_layer_default_is_the_constant_and_tests_inject_their_own(self):
        topics = build_topics_p7(make_settings(Path(".")))
        layer = P7Layer(topics, lambda *a, **k: True, None)
        self.assertEqual(layer.share_root, DX.SHARE_ROOT)
        rig_layer = LayerRig7(self).layer
        self.assertNotEqual(str(rig_layer.share_root), DX.SHARE_ROOT)


if __name__ == "__main__":
    unittest.main()

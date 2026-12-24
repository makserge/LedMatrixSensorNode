"""0.11.2: one test a defect of the review (the page's are in ``test_edpage_fixes.py``)."""
import json
import types
import unittest
from unittest import mock

from radar_zone_learner.core.source_ld2454 import STAY_KEYS
from radar_zone_learner.core.types import FramesMessage
from radar_zone_learner.shell.mapstore import MapStore
from tests._tmp import tmpdir
from tests.editor_fixtures import example_map
from tests.test_edact_runner import D, Rig, zone
from tests.test_edmap_flat import FlatRig
from tests.test_learner import BASE_MS, Feeder
from tests.test_p6_learner import POS, sit, states, zone_learner


class ActionsTest(Rig):
    def waiting(self, event):
        self.use(zone(enter=("a", 600, "b"), leave=("c", 600, "d")))
        self.event("enter")
        if event == "leave":
            self.event("leave", delay=0)
        self.took()

    def test_a_change_of_the_entered_list_keeps_a_waiting_left_list(self):
        self.waiting("leave")
        self.runner.set_map({"zones": [zone(enter=("new",), leave=("c", 600, "d"))]}, 0)
        self.run_for(600)
        self.assertEqual(self.took(), ["d"])

    def test_a_change_of_the_entered_conditions_keeps_a_waiting_left_list(self):
        self.waiting("leave")
        cond = [{"type": "time", "after": "05:00", "before": None}]
        self.runner.set_map({"zones": [zone(enter=("a", 600, "b"), leave=("c", 600, "d"), enter_if=cond)]}, 0)
        self.run_for(600)
        self.assertEqual(self.took(), ["d"])

    def test_a_change_of_the_left_list_keeps_a_waiting_entered_list(self):
        self.waiting("enter")
        self.runner.set_map({"zones": [zone(enter=("a", 600, "b"), leave=("new",))]}, 0)
        self.run_for(600)
        self.assertEqual(self.took(), ["b"])

    def not_begun(self, **kw):
        self.use(zone(**kw))
        self.api.down = True
        self.event("enter")
        self.run_for(3)

    def test_a_restart_keeps_an_entered_list_that_had_not_begun(self):
        self.not_begun()
        self.runner.stop()
        self.api.down = False
        self.restart()
        self.run_for(30)
        self.assertEqual(self.took(), ["on"])

    def test_the_same_with_a_condition(self):
        self.api.now = {"sun.sun": "below_horizon"}
        self.not_begun(enter_if=[{"type": "state", "entity_id": "sun.sun", "op": "is", "value": "below_horizon"}])
        self.runner.stop()
        self.api.down = False
        self.restart()
        self.run_for(30)
        self.assertEqual(self.took(), ["on"])

    def test_a_refused_map_does_not_empty_the_file(self):
        self.use(zone(leave=("a", 600, "b")))
        self.event("enter")
        self.event("leave", delay=0)
        self.runner.stop()
        path = self.dir / "map" / "runtime.json"
        before = json.loads(path.read_text())["zones"]
        self.boot()
        self.runner.set_map(None, 0)
        self.runner.start()
        self.runner.stop()
        self.assertTrue(before)
        self.assertEqual(json.loads(path.read_text())["zones"], before)


class StoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        st = MapStore(self.root)
        for rev in (1, 2, 3):
            st.save(dict(example_map(), rev=rev))
        self.map = st.dir / "map.json"

    def load(self):
        with self.assertLogs("radar_zone_learner.map"):
            return MapStore(self.root).load()

    def test_a_recovered_map_is_there_at_the_next_start(self):
        self.map.write_text("{")
        self.assertEqual(self.load()["rev"], 2)
        self.assertEqual(MapStore(self.root).load()["rev"], 2)

    def test_a_map_lost_that_way_before_is_recovered(self):
        self.map.replace(self.map.with_name("map.json.corrupt-1"))      # as 0.11.1 left it
        self.assertEqual(self.load()["rev"], 2)
        self.assertTrue(self.map.exists())


class TurnedNodeTest(FlatRig, unittest.TestCase):
    def test_a_turned_further_radar_forgets_where_it_saw_people(self):
        self.start_flat()
        layer = self.layer
        unit = layer.sources["s2"].unit
        unit.bh.stays = [{k: 0 for k in STAY_KEYS}]
        unit.walk[0] = 5.0
        own = mock.patch.object(layer.sources["s1"], "forget").start()
        mock.patch.object(layer.poses, "update", return_value=types.SimpleNamespace(id="pose:1")).start()
        mock.patch.object(layer.poses, "turned", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        layer._estimate(["s1", "s2"], self.clock.wall_ms, True)
        self.assertEqual((unit.bh.stays, unit.walk[0]), ([], 0.0))
        own.assert_not_called()                                          # the learner looks after its own radar


class RebootTest(unittest.TestCase):
    def test_a_reboot_after_a_compressed_batch_ends_the_occupancy(self):
        L = zone_learner()
        f = Feeder(L)
        f.idle_until(3_540_000)
        f.targets_until(3_600_000, sit(POS))
        self.assertTrue(states(f)[-1].zones[0].occ)
        wall = BASE_MS + f.next_ms + 460
        late = {"v": 1, "b": f.boot, "t": f.next_ms + 440 + f.dev_off, "s": f.seq, "n": 5, "a0": 50, "a1": 40, "mt": 1, "p2": 0,
                "pw": 3, "sm": "A"}
        f.outs += L.handle(FramesMessage(json.dumps(late).encode(), wall))
        now, wall, dev, seq = wall, wall + 7000, 4000, 0
        for _ in range(60):
            while now + 1000 < wall:
                now += 1000
                f.outs += L.tick(now)
            boot = {"v": 1, "b": "feedbeef", "t": dev, "s": seq, "n": 5, "a0": 440, "a1": 40, "mt": 1, "p2": 0, "pw": 3, "sm": "A"}
            f.outs += L.handle(FramesMessage(json.dumps(boot).encode(), wall))
            seq, dev, wall = seq + 5, dev + 500, wall + 500
        st = states(f)[-1]
        self.assertEqual((st.valid, st.zones[0].occ), (True, False))


if __name__ == "__main__":
    unittest.main()

"""Two simulated radars on one map through the real service: overlap, silence, reboot, the measured detector model."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scenarios as sc  # noqa: E402
from map_scenarios import NODE_TWO, TwoNodeFlat, way  # noqa: E402


class MapTest(unittest.TestCase):
    def setUp(self):
        self.flat = TwoNodeFlat()
        self.addCleanup(self.flat.close)
        self.flat.bus.sleep(3)
        self.assertEqual(self.flat.save(), 200)
        self.flat.play(10)
        self.assertEqual(self.flat.states("occupancy"), ["OFF"])

    def test_one_person_in_the_overlap_comes_sits_and_goes(self):
        self.flat.play(20, way((90, 215), (300, 215), stay=40))
        z = self.flat.zone()
        self.assertEqual((z["state"], z["people"], z["sources"]), ("occupied", 1, ["s1", "s2"]))
        self.flat.play(45, way((300, 215), (300, 420), (300, 540), stay=60, start=0))
        self.assertEqual(self.flat.states("occupancy"), ["OFF", "ON", "OFF"])
        self.assertEqual(set(self.flat.states("people")), {"0", "1"})                 # never two

    def test_one_node_goes_offline_while_somebody_sits(self):
        self.flat.play(20, way((90, 215), (300, 215), stay=40))
        self.flat.nodes[1].offline()
        self.flat.play(60, way((300, 215), (300, 215.1), stay=100, start=0))
        self.assertEqual(self.flat.states("occupancy"), ["OFF", "ON"])
        self.assertEqual([s["state"] for s in self.flat.api.live()["sources"]], ["live", "offline"])
        self.flat.play(45)
        self.assertEqual(self.flat.states("occupancy"), ["OFF", "ON", "OFF"])

    def test_the_second_node_reboots(self):
        self.flat.play(20, way((90, 215), (300, 215), stay=40))
        self.flat.nodes[1].offline()
        self.flat.play(5, way((300, 215), (300, 215.1), stay=100, start=0))
        self.flat.nodes[1].reboot(warmup=True)
        self.flat.play(40, way((300, 215), (300, 215.1), stay=100, start=0))
        self.assertEqual((self.flat.states("occupancy"), self.flat.zone()["sources"]), (["OFF", "ON"], ["s1", "s2"]))

    def test_with_the_gaps_of_a_real_radar(self):
        self.flat.play(180, way((90, 215), (300, 215), stay=300), model=sc.FIELD)
        self.assertEqual(self.flat.states("occupancy"), ["OFF", "ON"])

    def test_the_learner_knows_only_its_own_node(self):
        self.flat.nodes[0].offline()
        self.flat.play(30, way((90, 215), (300, 215), stay=40))
        self.assertEqual((self.flat.zone()["state"], self.flat.zone()["sources"]), ("occupied", ["s2"]))
        self.assertIn((NODE_TWO + "/radar/ld2454/frames", 0), self.flat.bus.rig.client.subscriptions)
        self.assertEqual(self.flat.bus.rig.learner.tracker.live, [])


if __name__ == "__main__":
    unittest.main()

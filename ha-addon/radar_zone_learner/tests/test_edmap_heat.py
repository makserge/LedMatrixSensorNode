"""Heat maps collected for an analysis: what is counted, the change of the day, files that are not ours."""
import unittest

from radar_zone_learner.core import heatlog as H
from radar_zone_learner.core.maptypes import MapZoneEvent
from radar_zone_learner.shell.mapstore import MapStore
from tests._tmp import tmpdir

A, B = ("s1", 1), ("s1", 2)


def at(key, x, y, x0=None, y0=None):
    return (key, x, y, x if x0 is None else x0, y if y0 is None else y0, 0)


class HeatTest(unittest.TestCase):
    def setUp(self):
        self.h, self.now = H.HeatLog("2027-01-02"), 1_000_000

    def step(self, *trails, hour=12, secs=1, live=("s1",), h=None):
        self.now += 1000 * secs
        (h or self.h).step(self.now, hour, [(t[1], t[2]) for t in trails], trails, live, {"s1": {"x_cm": 300}})

    def test_seen_begin_and_end(self):
        self.step()
        self.step(at(A, 103, 207, 20, 30))
        self.step(at(A, 103, 207, 20, 30), secs=60)                       # a gap is not counted
        self.step(at(A, -3, 7, 20, 30), at(B, 50, 50))
        self.step(at(B, 50, 50), hour=13)
        d = self.h.export()
        self.assertEqual(d["seen"], [[12, -5, 5, 1], [12, 55, 55, 1], [12, 105, 205, 2], [13, 55, 55, 1]])
        self.assertEqual((d["begin"], d["end"]), ([[12, 25, 35, 1], [12, 55, 55, 1]], [[13, -5, 5, 1]]))
        self.assertEqual(len(d["sensors"]), 1)

    def test_steps_that_come_more_often(self):
        for ms in (400, 600, 700, 1000, 1400):
            h, t = H.HeatLog("2027-01-02"), 0
            while t <= 100_000:
                h.step(t, 12, [(5, 5)], [at(A, 5, 5)], ["s1"], {})
                t += ms
            self.assertAlmostEqual(h.export()["seen"][0][3], 101, delta=2, msg=ms)

    def test_a_silent_sensor_lost_nobody(self):
        self.step(at(A, 50, 50))
        self.step(live=())
        self.assertEqual(self.h.export()["end"], [])

    def test_midnight(self):
        self.step(at(A, 50, 50), hour=23)
        new = self.h.next_day("2027-01-03")
        self.step(at(A, 50, 50), hour=0, h=new)
        self.step(hour=0, h=new)
        d = new.export()
        self.assertEqual((d["begin"], d["end"], d["day"]), ([], [[0, 55, 55, 1]], "2027-01-03"))

    def test_the_picture_of_several_days(self):
        days = [{"seen": [[23, 5, 5, 2], [12, 5, 5, 3]]}, {"seen": [[6, 5, 5, 1], [7, 15, 5, 4]]}]
        self.assertEqual(H.picture(days, "seen"), [[5, 5, 6], [15, 5, 4]])
        self.assertEqual((H.picture(days, "seen", "night"), H.picture(days, "seen", "day")), ([[5, 5, 3]], [[5, 5, 3], [15, 5, 4]]))

    def test_files(self):
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        store = MapStore(tmp.name)
        self.step(at(A, 50, 50))
        self.h.note([MapZoneEvent("m0001", "enter", self.now, self.now, 1, ("s1",))])
        for n in range(1, 17):
            store.save_heat({**self.h.export(), "day": "2027-01-%02d" % n})
        self.assertEqual((len(store.heat_days()), store.heat_days()[-1]), (H.KEEP_DAYS, "2027-01-03"))
        got = store.load_heat("2027-01-16")
        self.assertEqual(H.HeatLog("2027-01-16", got).export(), got)
        self.assertEqual(H.HeatLog("2027-01-17", got).export()["seen"], [])
        for bad in ("", "[]", "{}", '{"schema":1}'):
            (store.dir / "heat" / "2027-01-16.json").write_text(bad)
            self.assertIsNone(store.load_heat("2027-01-16"))
        for key, rows in (("seen", [[25, 1, 1, 1]]), ("seen", [[1, 1, 1]]), ("visits", [["x"]]), ("sensors", [[1, "s1", 2]])):
            self.assertIsNone(H.clean({**got, key: rows}))
        store.delete_heat()
        self.assertEqual(store.heat_days(), [])


if __name__ == "__main__":
    unittest.main()

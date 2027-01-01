"""Who sits where: ``core.seats`` by itself, one row a second."""
import unittest

from radar_zone_learner.core.seats import Seats

ZONES = {"desk": (200, 0, 400, 150), "sofa": (0, 0, 100, 200)}


def inside(x, y, zone):
    a, b, c, d = ZONES[zone]
    return a <= x <= c and b <= y <= d


def where(x, y):
    return next((z for z in ZONES if inside(x, y, z)), None)


class Rig:
    def __init__(self):
        self.s, self.now, self.born, self.freed = Seats(), 1_000_000, {}, []

    def row(self, **points):
        """a1=(x, y): track 1 of radar a."""
        self.now += 1000
        keys = {(k[0], int(k[1:])): p for k, p in points.items()}
        self.born = {k: self.born.get(k, p) for k, p in keys.items()}
        self.freed += sorted(self.s.step([(k, *p, *self.born[k], self.now) for k, p in keys.items()], where, inside))

    def rows(self, n, **points):
        for _ in range(n):
            self.row(**points)

    def nobody(self, n=5):
        self.rows(n)

    @property
    def n(self):
        return len(self.s.of("desk")), len(self.s.of("sofa"))


def sat():
    r = Rig()
    r.rows(6, a1=(300, 80))
    r.nobody()
    return r


class SeatsTest(unittest.TestCase):
    def test_five_seconds_in_one_place(self):
        r = Rig()
        r.rows(5, a1=(300, 80))
        self.assertEqual(r.n, (0, 0))
        r.row(a1=(310, 90))
        self.assertEqual(r.n, (1, 0))
        r = Rig()
        r.rows(20, a1=(300, 300))                                    # in no zone
        for k in range(12):
            r.row(a2=(210 + 60 * (k % 3), 80))                       # goes to and fro
        self.assertEqual(r.n, (0, 0))

    def test_others_free_nothing(self):
        r = sat()
        for x in (600, 450, 330, 300, 450, 600):                     # right through the seat
            r.row(a2=(x, 90))
        r.nobody()
        for x in (400, 480, 600):                                    # first seen a metre from it
            r.row(a3=(x, 80))
        self.assertEqual((r.n, r.freed), ((1, 0), []))

    def test_a_visitor_has_a_seat_of_their_own(self):
        r = sat()
        r.row(a2=(500, 120))
        r.rows(8, a2=(375, 120))
        self.assertEqual(r.n, (2, 0))
        r.row(a2=(520, 120))
        self.assertEqual((r.n, r.freed), ((1, 0), []))
        r.nobody(20)
        for x in (320, 400, 480):
            r.row(a3=(x, 80))
        self.assertEqual((r.n, r.freed), ((0, 0), ["desk"]))

    def test_sitting_down_elsewhere_frees_it(self):
        r = Rig()
        r.rows(6, a1=(210, 80))
        r.rows(8, a1=(95, 80))                                       # out of the zone, but only 115 cm away
        self.assertEqual((r.n, r.freed), ((0, 1), ["desk"]))

    def test_a_walk_that_is_cut_goes_on(self):
        r = sat()
        for x in (310, 360, 410):
            r.row(a2=(x, 100))
        r.nobody(3)
        r.row(a3=(560, 120))
        self.assertEqual((r.n, r.freed), ((0, 0), ["desk"]))

    def test_a_point_that_stood_still_does_not_jump_to_a_passer(self):
        r = Rig()
        r.rows(8, a1=(300, 80))
        r.row()
        r.row(a2=(420, 100))
        r.row(a2=(560, 100))
        self.assertEqual((r.n, r.freed), ((1, 0), []))

    def test_one_body_as_two_points(self):
        for still, n in ((False, 0), (True, 2)):                  # one who stood there has lost nothing to the other point
            r = sat()
            if still:
                r.rows(7, a2=(380, 100), a3=(430, 100))
            else:
                for x in (310, 350, 400):
                    r.row(a2=(x, 100), a3=(x + 60, 110))
            r.row(a3=(440, 110))
            r.row(a3=(560, 110))
            self.assertEqual(r.n[0], n, still)

    def test_two_radars_one_person(self):
        r = Rig()
        r.rows(8, a1=(300, 80), b1=(330, 80))
        self.assertEqual(r.n, (1, 0))
        r.row(a1=(460, 80), b1=(330, 80))                            # one of them loses the way
        self.assertEqual((r.n, r.freed), ((1, 0), []))
        r.row(a1=(460, 80), b1=(470, 80))
        self.assertEqual((r.n, r.freed), ((0, 0), ["desk"]))


if __name__ == "__main__":
    unittest.main()

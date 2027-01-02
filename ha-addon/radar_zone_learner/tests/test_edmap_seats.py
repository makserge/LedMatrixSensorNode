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
        self.freed += sorted(self.s.step(self.now, [(k, *p, *self.born[k], self.now) for k, p in keys.items()], where, inside))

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

    def test_lost_in_the_zone_before_five_seconds(self):
        """2027-01-02: on the sofa for 8 s, never 5 s in one place, then not seen any more."""
        r = Rig()
        for p in ((60, 150), (85, 123), (100, 103), (100, 104), (84, 20)):
            r.row(a1=p)
        r.rows(9)
        self.assertEqual((r.n, r.s.waits("sofa")), ((0, 0), True))
        r.row()
        self.assertEqual((r.n, r.s.waits("sofa")), ((0, 1), False))
        for x in (110, 190, 260):                                    # seen again at the seat, and away
            r.row(a2=(x, 20))
        self.assertEqual((r.n, r.freed), ((0, 0), ["sofa"]))

    def test_lost_on_the_way_through(self):
        def lost(**then):
            r = Rig()
            for y in (190, 120, 60):
                r.row(a1=(50, y))
            r.rows(3)
            r.rows(1, **then)
            r.rows(20)
            return r.n
        self.assertEqual(lost(), (0, 1))
        self.assertEqual(lost(a2=(150, 60)), (0, 0))                 # goes on beside it
        self.assertEqual(lost(a2=(390, 290)), (0, 1))                # somebody else, too far for 4 s
        r = Rig()                                                    # inside for a moment only
        r.row(a1=(150, 100))
        r.rows(2, a1=(95, 100))
        r.rows(20)
        self.assertEqual(r.n, (0, 0))
        r = Rig()                                                    # one body as two points, one of them ends
        r.rows(3, a1=(50, 100), a2=(80, 120))
        r.row(a2=(130, 120))
        r.row(a2=(190, 250))
        r.rows(20)
        self.assertEqual(r.n, (0, 0))
        r = Rig()
        r.rows(3, a1=(50, 100))
        r.row()
        r.s.drop("sofa")                                             # the zone was changed
        r.rows(20)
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

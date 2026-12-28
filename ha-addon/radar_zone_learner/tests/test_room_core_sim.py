"""Whole days against the room light: one written by hand, and made-up ones with a seed (T-SIM of the contract).

``ROOM_SIM_DAYS`` = how many made-up days (default 20, about half a minute; 300 were run when this was written).
"""
import os
import random
import unittest

from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.core.roomlight import RoomLight
from tests.room_sim import AREAS, House, daylight, hhmm

DAYS = int(os.environ.get("ROOM_SIM_DAYS", "20"))


class OneDayTest(unittest.TestCase):
    """From one afternoon to the next in winter. After every scene: what was switched, and what is lit."""

    def scene(self, h, name, rules, level, sconce=False, ceiling=False):
        with self.subTest(scene=name, clock=h.clock):
            self.assertEqual(h.rules(), rules)
            self.assertEqual((h.level(), h.lamps["sconce"][0], h.lamps["ceiling"][0]), (level, sconce, ceiling))
        h.clear()

    def day(self, restarts):
        h = House(at="15:00", outside=daylight("08:30", "16:45", 300))

        def again():
            """The app starts again in this very state; what it knows stays, and it switches nothing by itself."""
            if restarts:
                n, v = len(h.commands), h.view()
                h.restart(3)
                h.run(130, 2000)                              # the time in which nobody counts as having switched something
                self.assertEqual(len(h.commands), n, h.clock)
                self.assertEqual([v.sleeper, v.quiet, [x.kind for x in v.lamps]],
                                 [h.view().sleeper, h.view().quiet, [x.kind for x in h.view().lamps]], h.clock)
        a = h.come("floor")
        h.move(a, "desk")
        h.run(1800, 2000)
        self.scene(h, "by day at the desk", [], 0)
        again()
        h.until("17:15", 2000)
        self.scene(h, "dusk at the desk", ["C6"], 100)
        again()
        for _ in range(3):
            h.move(a, "bed")
            h.run(100)
            h.move(a, "desk")
            h.run(100)
        self.scene(h, "short rests on the bed", [], 100)
        h.move(a, "bed")
        h.run(300)
        self.scene(h, "reading in bed", ["C8"], 30)
        again()
        h.move(a, "desk")
        h.run(120)
        self.scene(h, "back at the desk", ["C6"], 100)
        h.lose(a)
        h.run(12 * 60, 2000)
        self.scene(h, "the radar loses a still person", [], 100)
        h.find(a)
        b = h.come("floor")
        h.run(600, 2000)
        h.go(b)
        h.run(1800, 2000)
        self.scene(h, "a visitor comes and goes", [], 100)
        h.press("ceiling", True, label="wall")
        h.run(600, 2000)
        h.press("cornice", False, label="wave")
        h.run(600, 2000)
        h.press("ceiling", False, label="wall")
        h.run(600, 2000)
        self.assertTrue(h.view().quiet)
        self.scene(h, "a film in the dark, by hand", [], 0)
        again()
        h.move(a, "floor")
        h.go(a)
        h.run(1200, 2000)
        self.scene(h, "out: the standby light", ["C11"], 2)
        again()
        a = h.come("floor")
        h.run(2)
        self.scene(h, "home again", ["S4"], 2, sconce=True)
        h.move(a, "desk")
        h.run(60)
        self.scene(h, "at the desk in the evening", ["C6"], 100, sconce=True)
        h.press("sconce", False)
        h.until("23:20", 5000)
        self.scene(h, "past eleven at the desk", [], 100)
        h.move(a, "bed")
        h.run(400)
        h.press("cornice", False)
        h.until("02:30", 5000)
        self.scene(h, "asleep", ["C8"], 0)
        self.assertTrue(h.view().sleeper and h.view().quiet)
        again()
        a.at = "floor"
        h.run(6)
        self.scene(h, "up at night", ["C7"], 3)
        h.go(a)
        h.run(200)
        self.scene(h, "out of the room", ["C9"], 0)
        h.people.append(a)
        h.run(4)
        self.scene(h, "back from the toilet", ["C4"], 3)
        a.at = "bed"
        h.run(300)
        self.scene(h, "in bed again", ["C9"], 0)
        h.lose(a)
        h.run(3000, 5000)
        h.find(a)
        h.until("07:10", 5000)
        self.scene(h, "lost and seen again in bed", [], 0)
        h.wake_up_light()
        h.run(200)
        self.scene(h, "the light alarm", [], 100)
        h.press("cornice", False, label="alarm")
        h.run(60)
        a.at = "floor"
        h.run(5)
        self.scene(h, "dismissed and up in the dark", ["C7"], 3)
        h.go(a)
        h.run(100)
        self.scene(h, "out in the morning", ["C9"], 0)
        a = h.come("floor")
        h.run(2)
        self.scene(h, "back, still dark", ["S4"], 0, sconce=True)
        h.move(a, "desk")
        h.run(100)
        self.scene(h, "at the desk in the morning", ["C6"], 100, sconce=True)
        h.until("12:00", 2000)
        self.scene(h, "it has become light", ["C3", "S3"], 0)
        h.move(a, "floor")
        h.go(a)
        h.until("16:00", 5000)
        self.scene(h, "nobody at home", [], 0)

    def test_the_day(self):
        self.day(False)

    def test_the_day_with_a_restart_in_every_state(self):
        self.day(True)


class MadeUp:
    """People who do things at random, and an eye on every command."""

    def __init__(self, seed, case):
        self.rnd, self.case, self.seed = random.Random(seed), case, seed
        top = self.rnd.choice([40.0, 120.0, 500.0])
        clouds = [self.rnd.uniform(0.3, 1.0) for _ in range(49)]
        sun = daylight("08:%02d" % self.rnd.randrange(60), "16:%02d" % self.rnd.randrange(60), top)

        def outside(sec):
            k, f = divmod(sec, 1800)
            return sun(sec) * (clouds[k] + (clouds[k + 1] - clouds[k]) * f / 1800)
        self.h = House(at="%02d:%02d" % (self.rnd.randrange(24), self.rnd.randrange(60)), outside=outside,
                       standby=self.rnd.random() < 0.8, sensor=self.rnd.random() < 0.9)
        self.h.watchers.append(self.command)
        self.turns, self.up, self.hand = 0, None, {}
        self.auto = 0
        self.n = 0

    def fail(self, text):
        h = self.h
        self.case.fail("seed %d at %s: %s; last commands %s" % (self.seed, h.clock, text, [(c.rule, c.on, c.level) for c in h.commands[-4:]]))

    def command(self, h, c):
        lamp, night = h.core.lamps[c.role], h.now.sec >= hhmm("23:00") or h.now.sec < hhmm("07:00")
        empty_rule = c.rule in ("C2", "S2", "K1")
        self.n += 1
        if lamp.hold is not None and not (empty_rule and h.core.pres.empty):
            self.fail("a held lamp is switched")
        if empty_rule and h.people and not all(p.lost for p in h.people) and h.sensors == "live":
            self.fail("switched off over somebody who is seen")
        if c.role == "sconce" and c.on and (night or h.core.pres.sleeper or c.rule != "S4"):
            self.fail("the sconce at night or with a sleeper")
        if c.role == "ceiling" and c.on:
            self.fail("the ceiling light is switched on")
        if c.on and h.lamps["ceiling"][0] and h.avail["ceiling"] and c.rule not in ("C2", "C8") and not h.core.lamps["ceiling"].busy(h.now.mono):
            self.fail("light under the ceiling light")
        if c.role in self.hand and h.ms - self.hand[c.role] < 5000:
            self.fail("against a hand of a moment ago")
        if c.rule == "C6" and not any(p.at == "desk" for p in h.people):
            if h.core.pres.w - h.core.pres.desk.last_w > 10_000:
                self.fail("work light without somebody at the desk")
        if c.role == "cornice":
            now = float(c.level or 0) if c.on else 0.0
            up = now > c.from_level
            if self.up is not None and up != self.up:
                self.turns += 1
            self.up = up
            if self.turns > 2:
                self.fail("the cornice goes up and down by itself")

    def event(self):
        self.turns, self.up = 0, None

    def fork(self):
        """A second app from the stored state, told the same: it switches nothing that the first one does not switch."""
        h = self.h
        if h.core.active != "control" or h.core.origins.lost:
            return
        import json
        state = json.loads(json.dumps(h.core.export(h.now)))
        two = RoomLight(state, h.now)
        outs = list(two.configure(h.settings, AREAS, "control", h.now)) + list(two.on_mark(R.HaMark("restarted"), h.now))
        for r in R.ROLES:
            on, level = h.lamps[r]
            outs += two.on_lamp(R.LampState(r, h.avail[r], on, level, R.Ctx(), True), h.now)
        if h.told_lux is not None:
            outs += two.on_light(R.LightReading(float(h.told_lux)), h.now)
        outs += two.on_mark(R.HaMark("back"), h.now)
        outs += two.tick(h.sensors, h.now)
        if any(lamp.busy(h.now.mono) for lamp in h.core.lamps.values()):
            return                                             # a fade was cut off: it is taken up again or left, both are right
        got = [(o.rule, o.on) for o in outs if isinstance(o, R.Command)]
        if got and h.core.pres.w - h.core.lamps["cornice"].changed_w > 60_000:
            self.fail("a restart switches: %s" % got)
        a, b = h.core, two
        same = [(a.pres.sleeper, b.pres.sleeper), (a.quiet, b.quiet), (a.pres.empty, b.pres.empty), (a.light.need, b.light.need),
                (a.bed_day, b.bed_day), (a.declined_day, b.declined_day)]
        same += [(a.lamps[r].hold is None, b.lamps[r].hold is None) for r in R.ROLES]
        same += [(a.lamps[r].kind, b.lamps[r].kind) for r in R.ROLES if h.avail[r]]
        if any(x != y for x, y in same):
            self.fail("a restart forgets: %s" % same)

    def press(self, role, *args, **more):
        self.h.press(role, *args, **more)
        self.hand[role] = self.h.ms

    def act(self):
        h, rnd = self.h, self.rnd
        night = h.now.sec >= hhmm("23:00") or h.now.sec < hhmm("07:30")
        what = rnd.random()
        role = rnd.choice(R.ROLES)
        self.event()
        if not h.people or (what < 0.12 and len(h.people) < 2):
            h.come("floor")
        elif what < 0.55:
            p = rnd.choice(h.people)
            to = rnd.choice(["bed"] * 5 + ["floor"]) if night else rnd.choice(["desk", "desk", "bed", "floor"])
            h.move(p, to, walk=rnd.random() < 0.8)
        elif what < 0.68:
            p = rnd.choice(h.people)
            h.move(p, "floor")
            h.go(p)
        elif what < 0.76:
            p = rnd.choice(h.people)
            h.lose(p) if not p.lost else h.find(p)
        elif what < 0.90:
            level = rnd.choice([None, 20, 60]) if role == "cornice" else None
            self.press(role, None, level, label=rnd.choice([None, None, "wall", "wave", "voice"]), label_ms=rnd.choice([0, 400, 1400]))
            if rnd.random() < 0.3:                             # the switch at the door, on the way out
                p = rnd.choice(h.people)
                h.move(p, "floor")
                h.go(p)
        elif what < 0.92:
            h.wake_up_light()
            h.run(90)
            self.hand["cornice"] = h.ms
        elif what < 0.94:
            self.auto += 1
            h.mark("automation", "Lights", R.Ctx("auto%d" % self.auto))
            h.press(role, ctx=R.Ctx("x%d" % self.auto, "auto%d" % self.auto))
        elif what < 0.96:
            h.restart(rnd.choice([3, 60, 2000]))
        elif what < 0.97:
            h.ha_restart()
        elif what < 0.98:
            h.avail[role] = not h.avail[role]
            h.tell(role)
        else:
            h.sensors = rnd.choice(["off", "fault"]) if h.sensors == "live" else "live"

    def run(self, hours=24):
        h, rnd = self.h, self.rnd
        end = h.ms + hours * 3_600_000
        while h.ms < end:
            self.act()
            wait = rnd.choice([5, 20, 40, 90, 300, 900, 2400, 5400])
            h.run(min(wait, 60))
            if wait > 60:
                for _ in range((wait - 60) // 600):
                    h.run(600, 10_000)
                    self.event_if_light_moves()
                h.run((wait - 60) % 600, 5000)
            self.fork()
            del h.log[:-20], h.commands[:-20]
        return self.n

    def event_if_light_moves(self):
        """Daylight, the evening and the end of the night are events too, and so are the 15 min of an empty room."""
        self.turns = max(0, self.turns - 1)


class MadeUpDaysTest(unittest.TestCase):
    def test_made_up_days(self):
        first = int(os.environ.get("ROOM_SIM_FIRST", "1"))
        n = 0
        for seed in range(first, first + DAYS):
            n += MadeUp(seed, self).run()
        self.assertGreater(n, 5 * DAYS)


if __name__ == "__main__":
    unittest.main()

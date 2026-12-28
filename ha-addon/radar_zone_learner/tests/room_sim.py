"""A made-up room that plays people, lamps and light against ``RoomLight``. No clock, no thread: the test makes the time.

The room is 4 x 4 m: the desk in one corner, the bed in another, the door in the middle of a side the radar does not see well. Nothing here
was measured; the numbers only have to be plausible.
"""
import heapq
import itertools
import math

from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.core.roomlight import RoomLight

DESK, BED, FLOOR = (60.0, 60.0), (320.0, 320.0), (200.0, 200.0)
AREAS = R.Areas(desk=(R.Area("m0001", ((0, 0), (120, 0), (120, 120), (0, 120)), 10),),
                bed=(R.Area("m0002", ((240, 240), (400, 240), (400, 400), (240, 400)), 10),))
SPOT = {"desk": DESK, "bed": BED, "floor": FLOOR}
IDS = {"ceiling": "switch.ceiling", "sconce": "switch.sconce", "cornice": "light.cornice"}
GIVES = {"ceiling": 150.0, "sconce": 45.0, "cornice": 0.6}       # lux at the sensor; the cornice per percent
DAY0 = 739_000
READY_S = 400
APP_USER = "supervisor"


def settings(**more):
    base = dict(mode="control", ceiling=R.LampCfg(IDS["ceiling"]), sconce=R.LampCfg(IDS["sconce"]), cornice=R.LampCfg(IDS["cornice"]),
                desk_zones=("m0001",), bed_zones=("m0002",), light_entity="sensor.lux")
    return R.RoomSettings(**{**base, **more})


def hhmm(text):
    h, m = text.split(":")
    return int(h) * 3600 + int(m) * 60


class Person:
    _ids = itertools.count(1)

    def __init__(self, at):
        self.at, self.lost = at, False           # lost: the radar does not see him
        self.track = next(Person._ids)

    def place(self):
        return self.at if isinstance(self.at, tuple) else SPOT[self.at]


class House:
    """``run`` is the time; ``come``, ``go``, ``move``, ``press``, ``label``, ``restart`` are what happens in it. ``dark``: lux from outside."""

    def __init__(self, at="19:00", outside=2.0, active="control", state=None, sensor=True, ready=True, obey=True, **more):
        self.ms = 0                              # since the start of the house
        self.start_s = (hhmm(at) - (READY_S if ready else 0)) % 86400
        self.outside = outside                   # a number, or a function of the second of the day
        self.settings, self.active = settings(**{"mode": active if active in R.MODES else "control", **more}), active
        self.areas = AREAS
        self.lamps = {r: [False, None] for r in R.ROLES}
        self.avail = {r: True for r in R.ROLES}
        self.obey = {r: obey for r in R.ROLES}
        self.people, self.sensors, self.sensor = [], "live", sensor
        self.queue, self._n = [], itertools.count()
        self.gen = {r: 0 for r in R.ROLES}       # a newer command or a Halt: older steps are dropped
        self.commands, self.halts, self.log, self.saves = [], [], [], 0
        self.watchers = []                       # called with (house, command)
        self.told_lux, self.told_at = None, -10 ** 9
        self.mono0 = 5_000_000
        self.core = RoomLight(state, self.now)
        self.open()
        if ready:                                # at ``at`` the time after a start is over, and everybody left some minutes ago
            self.set_active("paused")
            self.core.pres.last_place = "other"
            self.run(READY_S)
            self.set_active(active)
            self.run(1)
            self.clear()

    # ------------------------------------------------------------ time
    @property
    def now(self):
        s = self.start_s + self.ms // 1000
        return R.Now(self.mono0 + self.ms, 1_800_000_000_000 + self.ms, s % 86400, DAY0 + s // 86400)

    @property
    def clock(self):
        s = self.now.sec
        return "%02d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60)

    def do(self, outs):
        for o in outs:
            if isinstance(o, R.Command):
                self.commands.append(o)
                for w in self.watchers:
                    w(self, o)
                self._obey(o)
            elif isinstance(o, R.Halt):
                self.halts.append(o)
                self.gen[o.role] += 1
            elif isinstance(o, R.LogLine):
                self.log.append(o)
            else:
                self.saves += 1
        return outs

    def clear(self):
        self.commands, self.halts, self.log = [], [], []

    def at(self, delay_ms, fn, *args):
        heapq.heappush(self.queue, (self.ms + delay_ms, next(self._n), fn, args))

    def run(self, secs, step=1000):
        """In steps of ``step`` ms; what is due in between happens at its own time."""
        end = self.ms + int(secs * 1000)
        while self.ms < end:
            to = min(end, self.ms + step)
            while self.queue and self.queue[0][0] <= to:
                due, _, fn, args = heapq.heappop(self.queue)
                self.ms = max(self.ms, due)
                fn(*args)
            self.ms = to
            self.look()
            self.do(self.core.tick(self.sensors, self.now))
            self.measure()

    def until(self, clock, step=1000):
        self.run((hhmm(clock) - self.now.sec) % 86400, step)

    # ------------------------------------------------------------ people
    def look(self, hits=5):
        if self.sensors != "live":
            return
        seen = tuple(R.Sight("s1", p.track, *p.place(), hits) for p in self.people if not p.lost)
        self.do(self.core.on_sights(seen, self.now))

    def come(self, at="floor"):
        p = Person(at)
        self.people.append(p)
        self.look()
        return p

    def go(self, p):
        self.people.remove(p)

    def move(self, p, at, walk=True):
        if walk:
            p.at = "floor"
            self.run(3)
        p.at = at

    def lose(self, p):
        p.lost = True

    def find(self, p, at=None):
        p.lost, p.track = False, next(Person._ids)
        p.at = at or p.at
        self.look()

    # ------------------------------------------------------------ light
    def lux(self):
        out = self.outside(self.now.sec) if callable(self.outside) else self.outside
        for r, (on, level) in self.lamps.items():
            if on:
                out += GIVES[r] * (level if r == "cornice" else 1)
        return out

    def measure(self, force=False):
        """As the owner's panel: whole lux, only on a change, at most every 5 s."""
        if self.sensor and (force or self.ms - self.told_at >= 5000):
            lux = int(self.lux())
            if force or lux != self.told_lux:
                self.told_lux, self.told_at = lux, self.ms
                self.do(self.core.on_light(R.LightReading(float(lux)), self.now))

    # ------------------------------------------------------------ lamps
    def tell(self, role, ctx=R.Ctx(), resync=False):
        on, level = self.lamps[role]
        self.do(self.core.on_lamp(R.LampState(role, self.avail[role], on, level if on else None, ctx, resync), self.now))

    def _set(self, role, on, level, ctx=R.Ctx()):
        if role == "cornice" and on:
            level = max(1, round((level if level is not None else 100) * 2.55)) / 2.55
        else:
            level = None
        self.lamps[role] = [on, level]
        self.tell(role, ctx)

    def _own_step(self, role, gen, on, level):
        if gen == self.gen[role] and self.obey[role] and self.avail[role]:
            self._set(role, on, level, R.Ctx("c%d" % self.ms, "", APP_USER))

    def _obey(self, c):
        """Steps as ``LampDrive`` makes them for a lamp without transitions."""
        self.gen[c.role] += 1
        gen, start = self.gen[c.role], c.from_level
        n = min(40, c.fade_ms // 500) if c.role == "cornice" else 0
        for k in range(1, n):
            to = float(c.level) if c.on else 0.0
            self.at(200 + c.fade_ms * k // n, self._own_step, c.role, gen, True, max(1.0, start + (to - start) * k / n))
        self.at(200 + c.fade_ms, self._own_step, c.role, gen, c.on, c.level)

    def press(self, role, on=None, level=None, label=None, label_ms=0, ctx=R.Ctx()):
        """Somebody or something switches a lamp. ``label``: also told on a topic, ``label_ms`` after the lamp."""
        on = not self.lamps[role][0] if on is None else on
        self.gen[role] += 1
        if label and label_ms <= 0:
            self.label(role, label)
        self._set(role, on, level, ctx)
        if label and label_ms > 0:
            self.at(label_ms, self.label, role, label)

    def label(self, role, kind):
        self.do(self.core.on_label(R.LabelSeen(role, kind), self.now))

    def mark(self, kind, name="", ctx=R.Ctx(), roles=()):
        self.do(self.core.on_mark(R.HaMark(kind, name, ctx, roles), self.now))

    def wake_up_light(self, role="cornice", secs=60, steps=10):
        """The light alarm of the panel."""
        self.label(role, "alarm")
        for k in range(1, steps + 1):
            self.at(int(1000 * secs * (k - 1) / steps), self._set, role, True, 100.0 * k / steps)

    # ------------------------------------------------------------ starts
    def states(self):
        for r in R.ROLES:
            if self.settings.lamp(r).entity_id:
                self.tell(r, resync=True)

    def open(self):
        """What the shell does at a start."""
        self.do(self.core.configure(self.settings, self.areas, self.active, self.now))
        self.mark("restarted")
        self.states()
        self.do(self.core.on_light(R.SunReading(-10.0), self.now))
        self.measure(True)
        self.mark("back")

    def ha_restart(self, secs=30):
        self.mark("lost")
        self.run(secs)
        self.mark("restarted")
        self.states()
        self.mark("back")

    def restart(self, down_s=5):
        """The app stops, the house goes on, the app starts: another monotonic clock."""
        state = self.core.export(self.now)
        self.queue = []
        for r in R.ROLES:
            self.gen[r] += 1
        self.ms += int(down_s * 1000)
        self.mono0 += 77_000_000
        self.core = RoomLight(state, self.now)
        self.open()

    def set_active(self, active):
        self.active = active
        self.do(self.core.configure(self.settings, self.areas, active, self.now))

    # ------------------------------------------------------------ what tests ask
    def view(self):
        return self.core.view(self.now)

    def rules(self):
        return [c.rule for c in self.commands]

    def lines(self, kind):
        return [x for x in self.log if x.kind == kind]

    def level(self):
        on, level = self.lamps["cornice"]
        return round(level) if on else 0


def daylight(sunrise="08:00", sunset="17:00", top=400.0):
    a, b = hhmm(sunrise), hhmm(sunset)

    def lux(sec):
        return 0.0 if not a < sec < b else top * math.sin(math.pi * (sec - a) / (b - a))
    return lux

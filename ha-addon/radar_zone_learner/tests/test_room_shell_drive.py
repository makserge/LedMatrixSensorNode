"""The lamps' calls and the files of the room light. The Supervisor is made up and on 127.0.0.1."""
import json
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from radar_zone_learner.core.roomtypes import Command, LogLine
from radar_zone_learner.shell import lampdrive, roomstore
from radar_zone_learner.shell.haapi import HaApi, HaError
from radar_zone_learner.shell.lampdrive import LampDrive, steps
from radar_zone_learner.shell.roomstore import RoomStore
from tests._tmp import tmpdir
from tests.fake_supervisor import TOKEN, FakeSupervisor
from tests.fakes import quiet_logs


def cmd(n=1, role="cornice", on=True, level=100, start=0.0, fade=0, entity=None):
    return Command(n, role, entity or {"cornice": "light.cornice"}.get(role, "switch." + role), on, level, start, fade, "C6")


class Api:
    """Keeps the calls with the time of the made-up clock."""

    def __init__(self):
        self.now, self.calls, self.errors, self.hook, self.took = 0.0, [], [], None, 0.0

    def clock(self):
        return self.now

    def sleep(self, s):
        self.now += s

    def call(self, service, target, data, *, watched=True):
        assert watched is False
        self.calls.append((round(self.now, 3), service, data))
        self.now += self.took
        if self.hook is not None:
            self.hook(self)
        if self.errors:
            exc = self.errors.pop(0)
            if exc is not None:
                raise exc
        return ""


class FadeTest(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.api, self.results, self.done = Api(), [], threading.Event()
        self.drive = LampDrive(self.api, self._done, monotonic=self.api.clock, sleep=self.api.sleep)
        self.drive.start()
        self.addCleanup(self.drive.stop)

    def _done(self, r):
        self.results.append(r)
        self.done.set()

    def run_it(self, c):
        self.done.clear()
        self.drive.send(c)
        self.assertTrue(self.done.wait(5))
        return self.api.calls

    def test_a_lamp_with_transition_gets_one_call(self):
        self.drive.abilities("cornice", {"supported_features": 40})
        self.drive.abilities("cornice", {})                          # unavailable: it is still known
        self.assertEqual(self.run_it(cmd(fade=20000)), [(0, "light.turn_on", {"brightness_pct": 100, "transition": 20.0})])
        self.run_it(cmd(2, on=False, level=None, start=100, fade=60000))
        self.assertEqual(self.api.calls[1][1:], ("light.turn_off", {"transition": 60.0}))
        self.run_it(cmd(3, level=3))
        self.assertEqual(self.api.calls[2][1:], ("light.turn_on", {"brightness_pct": 3}))

    def test_any_other_lamp_gets_steps(self):
        for start, level, fade in ((0, 100, 20000), (0, 2, 20000), (100, 30, 20000), (2, 100, 60000), (100, 0, 60000), (3, 0, 20000), (30, 31, 5000),
                                   (50, 50, 20000), (100, 0, 600), (0, 100, 100), (99.6, 100, 20000)):
            with self.subTest(start=start, level=level, fade=fade):
                self.api.calls.clear()
                zero = self.api.now
                calls = self.run_it(cmd(on=level > 0, level=level or None, start=start, fade=fade))
                self.assertLessEqual(len(calls), 40)
                at = [c[0] - zero for c in calls]
                self.assertTrue(all(b - a >= 0.499 for a, b in zip(at, at[1:])), at)
                self.assertLessEqual(at[-1], fade / 1000 + 0.001)
                levels = [c[2].get("brightness_pct", 0) for c in calls]
                self.assertEqual(levels[-1], level)
                self.assertEqual(calls[-1][1], "light.turn_on" if level else "light.turn_off")
                self.assertTrue(all(v >= 1 for v in levels[:-1]))
                self.assertEqual(levels, sorted(levels, reverse=level < start))
                if start == 0 and len(calls) > 1:
                    self.assertEqual(levels[0], 1)

    def test_slow_calls_shorten_the_list_and_not_the_pace(self):
        self.api.took = 3.0
        self.run_it(cmd(fade=20000))
        self.assertLessEqual(len(self.api.calls), 9)
        self.assertEqual(self.api.calls[-1][2], {"brightness_pct": 100})
        self.assertLess(self.api.calls[-1][0], 25)

    def test_a_new_command_and_a_halt_in_the_middle(self):
        def newer(api):
            if len(api.calls) == 5:
                self.drive.send(cmd(2, level=3))
        self.api.hook = newer
        self.run_it(cmd(1, fade=20000))
        self.assertEqual(len(self.api.calls), 6)
        self.assertEqual(self.api.calls[5][2], {"brightness_pct": 3})
        self.assertEqual([r.command for r in self.results], [2])     # the replaced one ends without a word
        self.api.calls.clear()

        def halt(api):
            if len(api.calls) == 5:
                self.drive.halt("cornice")
        self.api.hook = halt
        self.drive.send(cmd(3, fade=20000))
        time.sleep(0.1)
        self.assertEqual(len(self.api.calls), 5)
        self.assertEqual(len(self.results), 1)

    def test_errors(self):
        down, no, unsure = HaError("unreachable", "gone"), HaError("refused", "no"), HaError("unsure", "?")
        self.api.errors = [down]
        self.run_it(cmd(1, "sconce", level=None))
        self.assertEqual([c[:2] for c in self.api.calls], [(0, "switch.turn_on"), (2, "switch.turn_on")])
        self.api.errors = [down, down]
        self.run_it(cmd(2, "sconce", level=None))
        self.api.errors = [no]
        self.run_it(cmd(3, "sconce", level=None))
        self.api.errors = [unsure]
        self.run_it(cmd(4, "sconce", on=False, level=None))
        self.assertEqual([(r.command, r.ok, r.text) for r in self.results], [(1, True, ""), (2, False, "gone"), (3, False, "no"), (4, True, "")])
        self.assertEqual(len(self.api.calls), 6)

    def test_nothing_is_sent_before_the_start_and_after_the_stop(self):
        self.drive.stop()
        self.drive.send(cmd())
        self.drive.halt("cornice")
        time.sleep(0.02)
        self.assertEqual(self.api.calls, [])

    def test_the_plan(self):
        self.assertEqual(steps(cmd(level=2, fade=20000)), [(0.0, 1), (20.0, 2)])
        self.assertEqual(steps(cmd(level=1, fade=20000)), [(0.0, 1)])


class RealCallsTest(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.sup = FakeSupervisor()
        self.addCleanup(self.sup.close)
        self.results = []
        self.api = HaApi(TOKEN, self.sup.url)
        self.watched = []
        self.api.on_call = lambda service, target: self.watched.append(service)
        self.drive = LampDrive(self.api, self.results.append)
        self.drive.start()
        self.addCleanup(self.drive.stop)

    def wait(self, what):
        end = time.monotonic() + 5
        while not what():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.002)

    def test_a_slow_lamp_does_not_delay_another(self):
        self.sup.slow["light.turn_on"] = 0.8
        self.drive.send(cmd(1))
        self.wait(lambda: self.sup.calls)
        t = time.monotonic()
        self.drive.send(cmd(2, "sconce", level=None))
        self.wait(lambda: self.results)
        self.assertLess(time.monotonic() - t, 0.4)
        self.assertEqual(self.results[0].command, 2)
        self.assertEqual(self.sup.calls[1], ("switch.turn_on", {"entity_id": "switch.sconce"}))
        self.assertEqual(self.watched, [])
        self.api.call("light.turn_off", {"entity_id": ["light.lamp"]}, {})
        self.assertEqual(self.watched, ["light.turn_off"])

    def test_a_wait_ends_with_a_newer_command(self):
        self.drive.send(cmd(1, fade=60000))
        self.wait(lambda: self.sup.calls)
        t = time.monotonic()
        self.drive.send(cmd(2, on=False, level=None))
        self.wait(lambda: self.results)
        self.assertLess(time.monotonic() - t, 0.4)
        self.assertEqual(self.sup.names(), ["light.turn_on", "light.turn_off"])

    def test_stop_ends_the_threads(self):
        self.drive.send(cmd(1, fade=60000))
        self.wait(lambda: self.sup.calls)
        self.drive.stop()
        self.assertFalse([t for t in threading.enumerate() if t.name == "rzl-room-cornice"])

    def test_lamps_that_answer_with_an_error(self):
        self.sup.refuse["light.turn_on"] = (400, "bad " + TOKEN)
        self.drive.send(cmd(1))
        self.wait(lambda: self.results)
        self.assertFalse(self.results[0].ok)
        self.assertNotIn(TOKEN, self.results[0].text)


class StoreTest(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        tmp = tmpdir()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.dir = self.data / "map"

    def store(self, start=True):
        s = RoomStore(self.data)
        if start:
            s.start()
            self.addCleanup(s.stop, None)
        return s

    def line(self, n, **more):
        return LogLine(n, "change", "Sconce on \u2013 %d." % n, **more)

    def test_nothing_is_made_before_there_is_something(self):
        s = self.store()
        self.assertEqual((s.load_settings(), s.load_state(), s.tail(5)), (None, None, []))
        s.stop(None)
        self.assertFalse(self.dir.exists())

    def test_settings(self):
        s = self.store(False)
        s.save_settings({"schema": 1, "rev": 3})
        self.assertEqual(self.store(False).load_settings(), {"schema": 1, "rev": 3})
        with mock.patch.object(roomstore, "atomic_write", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            s.save_settings({"rev": 4})
        self.assertEqual(self.store(False).load_settings()["rev"], 3)
        (self.dir / "room.json").write_text('{"schema": 2, "rev": 9}')
        self.assertEqual(self.store(False).load_settings()["schema"], 2)
        self.assertEqual(json.loads((self.dir / "room.json.newer").read_text())["rev"], 9)
        for bad in (b"{", b"[1]", b"\xff\xfe", b"[" * 100000):
            (self.dir / "room.json").write_bytes(bad)
            s = self.store(False)
            self.assertIsNone(s.load_settings())
            self.assertTrue(s.damaged)
            self.assertEqual((self.dir / "room.json.corrupt").read_bytes(), bad)
            self.assertFalse((self.dir / "room.json").exists())
        s.save_settings({"rev": 1})
        self.assertFalse(s.damaged)

    def test_state(self):
        s = self.store()
        s.put_state(lambda: {"a": 1})
        s.stop({"a": 2})
        self.assertEqual(self.store(False).load_state(), {"a": 2})
        for bad in ("{", "[]"):
            (self.dir / "room_state.json").write_text(bad)
            self.assertIsNone(self.store(False).load_state())

    def test_the_log_turns_over_and_survives_damage(self):
        with mock.patch.object(roomstore, "LOG_BYTES", 3000):
            s = self.store()
            for n in range(40):
                s.append([self.line(n, role="sconce", on=True)])
                if n % 10 == 9:
                    s.stop(None)
                    s.start()
            s.stop(None)
        self.assertEqual([x["ms"] for x in s.tail(3)], [39, 38, 37])
        self.assertTrue((self.dir / "room_log.1.jsonl").exists())
        self.assertLessEqual((self.dir / "room_log.jsonl").stat().st_size, 3000)
        with open(self.dir / "room_log.jsonl", "ab") as f:
            f.write(b'{"ms": 5}\n\xff\xff\n{"ms": 41, "kind": "change", "text": "cut o')
        s = self.store()
        self.assertEqual(s.tail(1)[0], self.line(39, role="sconce", on=True).json())
        s.append([self.line(50)])
        s.stop(None)
        self.assertEqual([x["ms"] for x in self.store(False).tail(2)], [50, 39])

    def test_a_full_disk(self):
        s = self.store()
        with mock.patch.object(RoomStore, "_write_lines", side_effect=OSError(28, "full")):
            with self.assertLogs("radar_zone_learner.room", "WARNING") as logs:
                for n in range(3):
                    s.append([self.line(n)])
                    time.sleep(0.03)
            self.assertEqual(len(logs.output), 1)
            self.assertTrue(s.failed)
        self.assertEqual(len(s.tail(9)), 3)
        s.append([self.line(4)])
        s.stop(None)
        self.assertFalse(s.failed)


if __name__ == "__main__":
    unittest.main()

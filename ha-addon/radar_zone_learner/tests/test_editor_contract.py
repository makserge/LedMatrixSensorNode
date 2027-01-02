"""The borders between the three parts of the map editor (``docs/EDITOR_CONTRACT.md``): FROZEN, must pass on every branch of the work."""
import inspect
import json
import queue
import re
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from radar_zone_learner.core import Learner, mapgeom, mapports
from radar_zone_learner.core.maplearn import MapLearning
from radar_zone_learner.core.maptypes import MAX_DOC_BYTES, ExtraTopic, MapZoneEvent, SourceMessage, ZoneNow
from radar_zone_learner.core.params import DEFAULT_PARAMS
from radar_zone_learner.core.types import FixedOffsetTime, NodeStatus
from radar_zone_learner.shell import maplayer
from radar_zone_learner.shell.actions import ActionRunner
from radar_zone_learner.shell.api_actions import ActionsApi
from radar_zone_learner.shell.api_map import MapApi
from radar_zone_learner.shell.editor_http import EditorHttp
from radar_zone_learner.shell.editor_wiring import take_token, wire_editor
from radar_zone_learner.shell.maplayer import MapLayer
from radar_zone_learner.shell.workercall import WorkerBusy, WorkerCaller
from tests import editor_fixtures as F
from tests.p7s_harness import P7Harness

ADDON = Path(__file__).resolve().parents[1]


def public(cls) -> dict:
    return {n: m for n, m in vars(cls).items() if not n.startswith("_") and inspect.isfunction(m)}


class OwnershipTest(unittest.TestCase):
    def test_every_file_has_one_owner_and_exists(self):
        text = (ADDON / "docs" / "EDITOR_CONTRACT.md").read_text(encoding="utf-8")
        table = text.split("<!-- ownership -->")[1].split("<!-- /ownership -->")[0]
        rows = re.findall(r"^\| `([^`]+)` \| (A|B|C|frozen) \|$", table, re.M)
        files = [f for f, _ in rows]
        self.assertEqual(len(files), len(set(files)))
        self.assertEqual({p for _, p in rows}, {"A", "B", "C", "frozen"})
        for f in files:
            self.assertTrue((ADDON / f.replace("app/", "radar_zone_learner/", 1)).is_file(), f)


class PortsTest(unittest.TestCase):
    def test_part_b_has_every_method_part_a_calls_with_the_same_arguments(self):
        for port, null, real in ((mapports.ActionsPort, mapports.NullActions, ActionRunner),
                                 (mapports.LearningPort, mapports.NullLearning, MapLearning)):
            for name, m in public(port).items():
                want = list(inspect.signature(m).parameters)
                for cls in (null, real):
                    self.assertEqual(list(inspect.signature(getattr(cls, name)).parameters), want, (cls.__name__, name))

    def test_the_made_up_apis_have_the_methods_of_the_real_ones(self):
        for real, fake in ((MapApi, F.FakeMapApi), (ActionsApi, F.FakeActionsApi)):
            self.assertEqual(set(public(real)), set(public(fake)))


class PoseTest(unittest.TestCase):
    def test_vectors_and_the_way_back(self):
        for pose, radar, cm in F.POSE_VECTORS:
            for got, want in zip(mapgeom.to_map(pose, *radar), cm):
                self.assertAlmostEqual(got, want, places=6)
            for got, want in zip(mapgeom.to_radar(pose, *cm), radar):
                self.assertAlmostEqual(got, want, places=6)

    def test_the_prototype_draws_the_same(self):
        import math
        for angle in (0, 35, -120):
            for mir in (False, True):
                a, x, y = math.radians(angle), 1.3, 2.4
                u, v = (-x if mir else x) * 100, y * 100
                want = (50 + u * math.cos(a) - v * math.sin(a), 60 + u * math.sin(a) + v * math.cos(a))
                got = mapgeom.to_map({"x_cm": 50, "y_cm": 60, "heading_deg": angle + 180, "mirror": mir}, x, y)
                self.assertAlmostEqual(got[0], want[0])
                self.assertAlmostEqual(got[1], want[1])


class HttpTest(unittest.TestCase):
    def setUp(self):
        from radar_zone_learner.shell.webpage import PageServer

        class Layer:
            facts, viewed_at, language = None, None, "en"
            hhmm = day = staticmethod(lambda ms: "00:00")

        self.map, self.act = F.FakeMapApi(), F.FakeActionsApi()
        self.srv = PageServer(Layer(), 0, "127.0.0.1")
        self.srv.editor = EditorHttp(self.map, self.act, "1.2.3")
        self.assertTrue(self.srv.start())
        self.addCleanup(self.srv.stop)
        self.base = "http://127.0.0.1:%d/" % self.srv.port

    def ask(self, path, data=None, **headers):
        req = urllib.request.Request(self.base + path, data=data, headers={k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.headers, exc.read()

    def post(self, path, body, **headers):
        headers.setdefault("X_RZL_Token", self.srv.editor.token)
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        status, _, out = self.ask(path, data, **headers)
        return status, json.loads(out)

    def test_pages_and_files(self):
        status, h, body = self.ask("")
        self.assertEqual((status, h["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertNotIn("unsafe-inline", h["Content-Security-Policy"])
        for name in re.findall(rb"\./static/([a-z0-9_.]+)", body):
            self.assertEqual(self.ask("static/" + name.decode())[0], 200, name)
        self.assertIn(b"<html lang='ru'", self.ask("status?lang=ru")[2])
        for bad in ("static/../webpage.py", "static/%2e%2e/webpage.py", "static/editor_http.py", "static/", "api/none", "state.json"):
            self.assertEqual(self.ask(bad)[0], 404, bad)

    def test_the_assets_have_nothing_inline_and_no_other_host(self):
        for p in (ADDON / "radar_zone_learner" / "shell" / "editor_assets").iterdir():
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("innerHTML", text, p.name)
            if p.suffix == ".html":
                self.assertIsNone(re.search(r"<style|\sstyle=|\son[a-z]+=|<script(?![^>]*\ssrc=)", text), p.name)
            self.assertEqual([u for u in re.findall(r"https?://[^\s\"'`]+", text) if not u.startswith("http://www.w3.org/")], [], p.name)

    def test_state_and_live_are_merged_from_both_parts(self):
        s = json.loads(self.ask("api/state")[2])
        self.assertEqual(set(s), set(F.example_state()))
        self.assertEqual((s["token"], s["version"]), (self.srv.editor.token, "1.2.3"))
        live = json.loads(self.ask("api/live")[2])
        self.assertEqual(set(live), set(F.example_live()))
        self.assertEqual([e["id"] for e in live["activity"]], ["b7", "a3"])                  # the newest first

    def test_the_other_reads(self):
        self.assertEqual(json.loads(self.ask("api/catalog")[2]), F.example_catalog())
        self.assertEqual(json.loads(self.ask("api/heat?source=s1&kind=walk")[2])["kind"], "walk")
        self.assertEqual(self.ask("api/heat?source=../x")[0], 400)
        self.assertEqual(self.ask("picture.png?v=1")[1]["Content-Type"], "image/png")

    def test_a_write_needs_the_token_and_the_same_site(self):
        self.assertEqual(self.post("api/actions/pause", {"on": True}, X_RZL_Token="no")[0], 403)
        self.assertEqual(self.post("api/actions/pause", {"on": True}, Sec_Fetch_Site="cross-site")[0], 403)
        self.assertFalse(self.act.paused)
        self.assertEqual(self.post("api/actions/pause", {"on": True}, Sec_Fetch_Site="same-origin"), (200, {"ok": True, "paused": True}))

    def test_bad_bodies(self):
        self.assertEqual(self.post("api/map", b"{")[1]["error"], "not_json")
        self.assertEqual(self.post("api/map", b"[1]")[0], 400)
        self.assertEqual(self.post("api/map", b'{"rev": NaN}')[0], 400)
        self.assertEqual(self.post("api/none", {})[0], 404)
        self.assertEqual(self.post("api/learn/undo", {"id": 5})[0], 400)
        try:                                       # the body is not read: the answer or a closed connection
            self.assertEqual(self.post("api/test", b" " * (MAX_DOC_BYTES * 4))[0], 413)
        except (urllib.error.URLError, ConnectionError):
            pass
        self.assertEqual(self.act.tests, [])

    def test_the_writes_reach_their_part(self):
        self.assertEqual(self.post("api/picture", F.example_png())[1]["w"], 640)
        self.assertEqual(self.post("api/map", {"rev": 17, "force": False, "map": F.example_map()})[1]["rev"], 18)
        self.assertEqual(self.post("api/map", {"rev": 17, "force": False, "map": F.example_map()})[0], 409)
        self.assertEqual(self.post("api/test", {"zone": "m0001", "event": "enter"})[0], 202)
        self.assertEqual(self.post("api/check", {"steps": [], "conditions": []})[0], 200)
        self.assertEqual(self.post("api/scan", {})[0], 202)
        self.assertEqual(self.post("api/switches", {"live": True}), (200, {"ok": True, "live": True, "control": False, "heat": False}))
        with mock.patch.object(self.map, "undo_pose", side_effect=NotImplementedError):
            self.assertEqual(self.post("api/learn/undo", {"id": "pose:s1:1"})[0], 501)
            self.assertEqual(self.post("api/learn/undo", {"id": "d-m0001-3"})[0], 200)
        self.assertEqual(self.post("api/map/delete", {"rev": 18})[0], 200)

    def test_an_error_in_a_part_is_an_answer_without_its_text(self):
        with mock.patch.object(self.act, "check", side_effect=RuntimeError("secret words")), self.assertLogs("radar_zone_learner.page"):
            status, body = self.post("api/check", {})
        self.assertEqual((status, body["error"]), (500, "internal"))
        self.assertNotIn("secret", json.dumps(body))
        with mock.patch.object(self.act, "check", side_effect=WorkerBusy("the app is busy")):
            self.assertEqual(self.post("api/check", {})[0], 503)

    def test_without_the_editor_it_is_the_old_read_only_page(self):
        self.srv.editor = None
        self.assertIn(b"<html lang='en'", self.ask("")[2])
        self.assertEqual(self.ask("api/map", b"{}")[0], 501)


class WorkerCallTest(unittest.TestCase):
    def test_result_error_and_giving_up(self):
        q = queue.Queue()
        call = WorkerCaller(q, 2.0)
        t = threading.Thread(target=lambda: [q.get().run() for _ in range(2)])
        t.start()
        self.assertEqual(call(lambda a, b: a + b, 1, 2), 3)
        with self.assertRaises(ZeroDivisionError):
            call(lambda: 1 // 0)
        t.join()
        done = []
        late = WorkerCaller(q, 0.01)
        with self.assertRaises(WorkerBusy):
            late(done.append, 1)
        q.get().run()
        self.assertEqual(done, [])                     # nobody waits for it any more: it is not done behind their back

    def test_token(self):
        env = {"SUPERVISOR_TOKEN": "t", "HASSIO_TOKEN": "t", "TZ": "UTC"}
        self.assertEqual((take_token(env), env), ("t", {"TZ": "UTC"}))
        self.assertIsNone(take_token(env))


class LayerTest(P7Harness, unittest.TestCase):
    """The real service with the map layer and the real wiring."""
    layer_class = MapLayer

    def make_learner(self):
        return Learner(DEFAULT_PARAMS, FixedOffsetTime(0))

    def setUp(self):
        super().setUp()
        self.http = wire_editor(self.layer, self.mqtt, self.events, self.settings, FixedOffsetTime(0),
                                clock_ms=self.clock.clock_ms, monotonic=self.clock.monotonic)

    def test_without_a_map_nothing_is_published_or_stored_for_it(self):
        self.connect()
        self.run_for(5)
        self.assertEqual([p[0] for p in self.client.published if "radar_zones/map" in p[0] or "zones_map" in p[0]], [])
        self.assertFalse((self.dir / "map" / "map.json").exists())
        self.assertEqual(self.http.get("api/state", {}).status, 200)
        self.assertEqual(self.http.get("api/live", {}).status, 200)
        self.assertEqual(self.svc.shell_errors + self.svc.core_errors, 0)

    def test_the_calls_to_part_b_and_their_order(self):
        rec = mock.Mock(wraps=None)
        rec.actions.paused = False
        self.layer.attach_map(rec.actions, rec.learning, self.mqtt)
        ev, now = MapZoneEvent("m0001", "enter", 5, 5), {"m0001": ZoneNow("m0001", "occupied", 5)}
        with mock.patch.object(maplayer.MapLayer, "_map_step", return_value=([ev], now, ["spell"], ["track"])):
            self.layer._map_tick(7)
        self.assertEqual(rec.mock_calls, [mock.call.learning.on_spells(["spell"]), mock.call.learning.on_tracks(["track"]),
                                          mock.call.actions.on_events([ev], 7), mock.call.learning.on_events([ev], 7),
                                          mock.call.actions.tick(7, now), mock.call.learning.tick(7)])

    def test_topics_of_further_nodes(self):
        self.mqtt.set_extra([ExtraTopic("node_two/radar/ld2454/frames", "s2", "frames", 0, 4096)])
        self.connect()
        self.assertIn(("node_two/radar/ld2454/frames", 0), self.client.subscriptions)
        got = []
        with mock.patch.object(maplayer.MapLayer, "_source_message", lambda s, m, now: got.append(m)):
            self.client.fire_message("node_two/radar/ld2454/frames", b"x")
            self.pump()
            self.assertEqual([(m.key, m.channel, m.payload) for m in got], [("s2", "frames", b"x")])
            before = self.mqtt.mapper.ignored
            self.mqtt.set_extra([ExtraTopic("+/radar/ld2454/frames", "scan", "frames", 0, 4096)])
            self.assertNotIn(("node_two/radar/ld2454/frames", 0), self.client.subscriptions)
            self.client.fire_message("led_matrix_node/radar/ld2454/frames", b"y")
            types = [type(self.events.get_nowait()).__name__ for _ in range(2)]
            self.assertEqual(types, ["SourceMessage", "FramesMessage"])                # the learner still gets its own
            self.client.fire_message("other/radar/ld2454/frames", b"z" * 5000)
            self.assertTrue(self.events.empty())
            self.assertEqual(self.mqtt.mapper.ignored, before)
        with self.assertRaises(ValueError):
            self.mqtt.set_extra([ExtraTopic(self.topics.frames, "s3", "frames")])

    def test_the_learner_never_sees_a_message_of_another_node(self):
        self.connect()
        with mock.patch.object(self.learner, "handle") as handle:
            self.events.put(SourceMessage("s2", "frames", "t", b"", False, 1))
            self.svc.step(0)
        handle.assert_not_called()

    def test_a_call_from_a_page_thread_is_done_by_the_service(self):
        self.svc.start()
        out = []
        t = threading.Thread(target=lambda: out.append(self.http.map_api.call(threading.get_ident)))
        t.start()
        while t.is_alive():
            self.svc.step(0.05)
        self.assertEqual(out, [threading.get_ident()])


class TapTest(unittest.TestCase):
    def test_a_tap_sees_what_the_evaluator_sees_and_cannot_hurt_the_learner(self):
        from tests.explain_harness import ExplainRig
        seen = []

        class Tap:
            def __getattr__(self, name):
                return lambda *a: seen.append(name)

        class Broken:
            def __getattr__(self, name):
                raise RuntimeError("broken tap")

        rig, plain = ExplainRig(self), ExplainRig(self)
        rig.learner.taps = [Broken(), Tap()]
        for r in (rig, plain):
            r.empty(20000)
            r.sit(40000, (0.5, 2.0))
            r.send(NodeStatus(False, r.ms + 100))
            r.tick(2)
        self.assertEqual({"begin_batch", "on_frame", "on_time", "on_censor", "on_tick"}, set(seen))
        self.assertEqual(rig.learner.tap_errors, len(seen))
        self.assertIn("RuntimeError", rig.learner.tap_last_error)
        self.assertEqual(rig.learner.export_state(), plain.learner.export_state())
        self.assertEqual(rig.learner.zone_eval.states(), plain.learner.zone_eval.states())
        self.assertEqual(rig.learner.reset().taps, [])


if __name__ == "__main__":
    unittest.main()

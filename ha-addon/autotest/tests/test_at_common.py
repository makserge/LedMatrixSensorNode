import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402
from common import Bus, Report, topic_matches  # noqa: E402


class TopicsTest(unittest.TestCase):
    def test_names_come_from_the_addon_and_match_the_documented_ones(self):
        t = common.build_topics("pfx", "disc")
        self.assertEqual(t.frames, "pfx/radar/ld2454/frames")
        self.assertEqual(t.node_status, "pfx/sensors/status")
        self.assertEqual(t.review_mark, "radar_zones/review/mark")
        self.assertEqual(t.learner_attr, "radar_zones/learner/attr")
        self.assertEqual(t.zone_occupancy("l0001"), "radar_zones/zone/l0001/occupancy")
        self.assertEqual(t.zone_clear_delay_set("l0001"), "radar_zones/zone/l0001/clear_delay/set")
        self.assertEqual(t.discovery("sensor", "x"), "disc/sensor/x/config")

    def test_topics_of_the_firmware_header_have_not_drifted(self):
        hdr = Path(__file__).resolve().parents[3] / "include" / "radar_constants.h"
        if not hdr.is_file():
            self.skipTest("firmware header not in this checkout")
        text = hdr.read_text(encoding="utf-8")
        t = common.build_topics("led_matrix_node")
        for topic in (t.schedule_state, t.night_start_state, t.night_end_state, t.radar_observing, t.radar_state):
            self.assertIn('"%s"' % topic, text)
        consts = (hdr.parent / "constants.h").read_text(encoding="utf-8")
        self.assertIn('"%s"' % t.node_status, consts)


class MatchTest(unittest.TestCase):
    def test_wildcards(self):
        self.assertTrue(topic_matches("a/+/c", "a/b/c"))
        self.assertFalse(topic_matches("a/+/c", "a/b/c/d"))
        self.assertTrue(topic_matches("a/#", "a/b/c/d"))
        self.assertTrue(topic_matches("a/b", "a/b"))
        self.assertFalse(topic_matches("a/b", "a"))
        self.assertTrue(topic_matches("radar_zones/zone/+/clear_delay", "radar_zones/zone/l0001/clear_delay"))


class ConfTest(unittest.TestCase):
    def test_env(self):
        self.assertIsNone(common.conf_from_env({}))
        c = common.conf_from_env({"RZL_MQTT_HOST": "h", "RZL_MQTT_PASSWORD": "secret-pw", "RZL_MQTT_USER": "u"})
        self.assertEqual((c.host, c.port, c.user, c.password), ("h", 1883, "u", "secret-pw"))
        self.assertNotIn("secret-pw", repr(c))
        self.assertNotIn("secret-pw", str(c))
        self.assertEqual(common.conf_from_env({"RZL_MQTT_HOST": "h", "RZL_MQTT_PORT": "1884"}).port, 1884)
        with self.assertRaises(SystemExit):
            common.conf_from_env({"RZL_MQTT_HOST": "h", "RZL_MQTT_PORT": "x"})


class ReportTest(unittest.TestCase):
    def test_exit_codes_and_outputs(self):
        r = Report("t", {"k": "v"})
        r.passed("a", value=1)
        r.skipped("b", "why")
        r.warned("c")
        r.info("d")
        self.assertEqual(r.exit_code(), 0)
        r.failed("e", "bad", value=2, threshold="<= 1")
        self.assertEqual(r.exit_code(), 1)
        self.assertEqual(r.counts(), {"PASS": 1, "FAIL": 1, "SKIP": 1, "WARN": 1, "INFO": 1})
        text = r.render()
        self.assertIn("FAIL  e  = 2 (limit <= 1)  - bad", text)
        self.assertIn("SKIP  b  - why", text)
        with tempfile.TemporaryDirectory() as d:
            txt, js = r.write(Path(d), "x")
            data = json.loads(js.read_text(encoding="utf-8"))
            self.assertEqual(data["exit_code"], 1)
            self.assertEqual(len(data["items"]), 5)
            self.assertNotIn(b"\r\n", txt.read_bytes())

    def test_extend_prefixes(self):
        a, b = Report("a"), Report("b")
        b.failed("x")
        a.extend(b, "b: ")
        self.assertEqual(a.items[0]["name"], "b: x")
        self.assertEqual(a.exit_code(), 1)


class LoopbackBus(Bus):
    def __init__(self):
        super().__init__()
        self.t = 0.0

    def _subscribe(self, pattern):
        pass

    def publish(self, topic, payload, retain=False, qos=1):
        self._record(topic, payload if isinstance(payload, bytes) else payload.encode(), retain)

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


class BusTest(unittest.TestCase):
    def test_latest_wait_and_retained(self):
        b = LoopbackBus()
        b.subscribe("x/#")
        b.publish("x/a", "1")
        b.publish("x/a", json.dumps({"k": 2}))
        self.assertEqual(b.latest("x/a").text, '{"k": 2}')
        self.assertEqual(b.latest_json("x/a"), {"k": 2})
        self.assertIsNone(b.latest_json("x/none"))
        self.assertTrue(b.wait_for(lambda: True, 1))
        self.assertFalse(b.wait_for(lambda: False, 0.5))
        self.assertEqual(b.read_retained(["x/a"], wait_s=2.0), {"x/a": '{"k": 2}'})
        self.assertEqual(len(b.messages("x/+")), 2)


if __name__ == "__main__":
    unittest.main()

"""MqttBus against a tiny in-process fake of paho-mqtt and its broker (no network; paho need not be installed)."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402
from common import MqttBus, MqttConf, topic_matches  # noqa: E402


class FakeBroker:
    def __init__(self):
        self.retained = {}
        self.clients = []
        self.rc = 0
        self.published = []


class Reason:
    def __init__(self, v):
        self.value = v


class Info:
    def wait_for_publish(self, t=None):
        pass


def install(broker):
    mod = types.ModuleType("paho.mqtt.client")

    class Client:
        def __init__(self, *a, client_id=None, **kw):
            self.on_message = self.on_connect = None
            self.subs = []
            self.creds = None
            broker.clients.append(self)

        def username_pw_set(self, u, p=None):
            self.creds = (u, p)

        def will_set(self, topic, payload=None, qos=0, retain=False):
            self.will = (topic, payload, qos, retain)

        def connect(self, host, port, keepalive=60):
            self.addr = (host, port)

        def loop_start(self):
            self.on_connect(self, None, {}, Reason(broker.rc), None)

        def loop_stop(self):
            pass

        def disconnect(self):
            pass

        def _deliver(self, topic, payload, retain):
            if any(topic_matches(p, topic) for p in self.subs):
                msg = types.SimpleNamespace(topic=topic, payload=payload, retain=retain)
                self.on_message(self, None, msg)

        def subscribe(self, pattern, qos=0):
            self.subs.append(pattern)
            for t, p in list(broker.retained.items()):
                if topic_matches(pattern, t):
                    self._deliver(t, p, True)

        def publish(self, topic, payload=None, qos=0, retain=False):
            payload = payload or b""
            broker.published.append((topic, payload, retain))
            if retain:
                if payload:
                    broker.retained[topic] = payload
                else:
                    broker.retained.pop(topic, None)
            for c in broker.clients:
                c._deliver(topic, payload, False)
            return Info()

    mod.Client = Client
    mod.CallbackAPIVersion = types.SimpleNamespace(VERSION2=2)
    paho = types.ModuleType("paho")
    pm = types.ModuleType("paho.mqtt")
    paho.mqtt = pm
    pm.client = mod
    saved = {k: sys.modules.get(k) for k in ("paho", "paho.mqtt", "paho.mqtt.client")}
    sys.modules.update({"paho": paho, "paho.mqtt": pm, "paho.mqtt.client": mod})

    def restore():
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    return restore


class MqttBusTest(unittest.TestCase):
    def setUp(self):
        self.broker = FakeBroker()
        self.addCleanup(install(self.broker))

    def bus(self, user=None, pw=None):
        b = MqttBus(MqttConf("h", 1883, user, pw))
        self.assertTrue(b.connect(1.0), b.error)
        self.addCleanup(b.close)
        return b

    def test_credentials_and_connect_refusal(self):
        b = self.bus(user="u", pw="pw")
        self.assertEqual(b.client.creds, ("u", "pw"))
        self.broker.rc = 5
        b2 = MqttBus(MqttConf("h", 1883, "u", "pw"))
        self.assertFalse(b2.connect(1.0))
        self.assertIn("refused", b2.error)
        self.assertNotIn("pw", b2.error)

    def test_publish_retained_subscribe_and_read_retained(self):
        pub = self.bus()
        pub.publish("n/status", "online", retain=True)
        pub.publish("n/frames", "{}", retain=False)
        sub = self.bus()
        got = sub.read_retained(["n/status", "n/frames"], wait_s=1.0, quiet_s=0.2)
        self.assertEqual(got, {"n/status": "online"})
        self.assertTrue(sub.messages("n/status")[0].retain)
        pub.publish("n/frames", "x")
        self.assertEqual(sub.messages("n/frames")[0].text, "x")
        self.assertFalse(sub.messages("n/frames")[0].retain)
        pub.publish("n/status", b"", retain=True)                    # clearing a retained topic
        self.assertNotIn("n/status", self.broker.retained)

    def test_connect_from_env_uses_the_environment_only(self):
        old = dict(common.os.environ)
        try:
            common.os.environ.update({"RZL_MQTT_HOST": "broker.test", "RZL_MQTT_USER": "u", "RZL_MQTT_PASSWORD": "pw"})
            bus = common.connect_bus_from_env()
            self.addCleanup(bus.close)
            self.assertEqual(bus.client.addr, ("broker.test", 1883))
            self.assertEqual(bus.client.creds, ("u", "pw"))
        finally:
            common.os.environ.clear()
            common.os.environ.update(old)

    def test_will_is_set_before_connecting(self):
        b = MqttBus(MqttConf("h"), will=("p/sensors/status", "offline", True))
        self.assertEqual(b.client.will, ("p/sensors/status", "offline", 1, True))

    def test_connect_from_env_without_host_exits_with_a_usage_message(self):
        old = dict(common.os.environ)
        try:
            common.os.environ.pop("RZL_MQTT_HOST", None)
            with self.assertRaises(SystemExit) as cm:
                common.connect_bus_from_env()
            self.assertIn("RZL_MQTT_HOST", str(cm.exception))
        finally:
            common.os.environ.clear()
            common.os.environ.update(old)


if __name__ == "__main__":
    unittest.main()

"""Shared helpers of the HA-side autotest: MQTT bus, topic names from the add-on's own code, report class.

Credentials come only from the environment (RZL_MQTT_HOST, RZL_MQTT_PORT, RZL_MQTT_USER, RZL_MQTT_PASSWORD); the password is
never printed, logged or written. ``Bus`` is the small interface the checks and the simulated node talk to; ``MqttBus`` is the
real one (paho), ``inproc.InProcBus`` runs the real add-on service in this process with a fake broker (used by --dry-run and
by the unit tests), so the same test code runs against both.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Iterable, NamedTuple, Optional

HERE = Path(__file__).resolve().parent
ADDON_DIR = HERE.parent / "radar_zone_learner"          # holds the package radar_zone_learner, replay/ and tests/
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

REAL_PREFIX = "led_matrix_node"                          # the real node's MQTT prefix: the autotest never publishes under it
SIM_PREFIX = "led_matrix_node_sim"                       # the prefix the simulated node uses
DISCOVERY_PREFIX = "homeassistant"

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2


def app_version() -> str:
    from radar_zone_learner.core.types import APP_VERSION
    return APP_VERSION


def build_topics(node_prefix: str = REAL_PREFIX, discovery_prefix: str = DISCOVERY_PREFIX):
    """Every topic of the add-on (P3..P7) from the add-on's own ``build_topics_p7``: the names cannot drift."""
    from radar_zone_learner.shell.topics_p7 import build_topics_p7
    return build_topics_p7(SimpleNamespace(node_prefix=node_prefix, discovery_prefix=discovery_prefix))


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ---------------------------------------------------------------- environment
@dataclass(frozen=True)
class MqttConf:
    host: str
    port: int = 1883
    user: Optional[str] = None
    password: Optional[str] = field(default=None, repr=False)     # never shown

    def __repr__(self) -> str:
        return "MqttConf(host=%r, port=%d, user=%r, password=%s)" % (
            self.host, self.port, self.user, "***" if self.password else None)


def conf_from_env(env=None) -> Optional[MqttConf]:
    """None when RZL_MQTT_HOST is not set."""
    env = os.environ if env is None else env
    host = (env.get("RZL_MQTT_HOST") or "").strip()
    if not host:
        return None
    try:
        port = int(env.get("RZL_MQTT_PORT") or 1883)
    except ValueError:
        raise SystemExit("usage error: RZL_MQTT_PORT is not a number")
    return MqttConf(host, port, env.get("RZL_MQTT_USER") or None, env.get("RZL_MQTT_PASSWORD") or None)


# ---------------------------------------------------------------- topic matching (MQTT wildcards)
def topic_matches(pattern: str, topic: str) -> bool:
    p = pattern.split("/")
    t = topic.split("/")
    for i, seg in enumerate(p):
        if seg == "#":
            return True
        if i >= len(t):
            return False
        if seg != "+" and seg != t[i]:
            return False
    return len(p) == len(t)


# ---------------------------------------------------------------- the bus
class Msg(NamedTuple):
    t: float            # bus time, seconds (real: time.monotonic(); in-process: the virtual clock)
    topic: str
    payload: bytes
    retain: bool        # the retain flag as delivered: True for a message the broker replays from its store

    @property
    def text(self) -> str:
        return self.payload.decode("utf-8", "replace")


class Bus:
    """Publish, subscribe (everything received is logged with its time), wait. Subclasses supply the transport."""

    def __init__(self) -> None:
        self.log: list = []
        self._lock = threading.Lock()
        self.patterns: list = []

    # transport
    def _subscribe(self, pattern: str) -> None:
        raise NotImplementedError

    def publish(self, topic: str, payload, retain: bool = False, qos: int = 1) -> None:
        raise NotImplementedError

    def now(self) -> float:
        raise NotImplementedError

    def sleep(self, seconds: float) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass

    # shared
    def subscribe(self, *patterns: str) -> None:
        for pat in patterns:
            if pat not in self.patterns:
                self.patterns.append(pat)
                self._subscribe(pat)

    def _record(self, topic: str, payload: bytes, retain: bool) -> None:
        with self._lock:
            self.log.append(Msg(self.now(), topic, bytes(payload), bool(retain)))

    def messages(self, pattern: str, since: float = float("-inf")) -> list:
        with self._lock:
            return [m for m in self.log if m.t >= since and topic_matches(pattern, m.topic)]

    def latest(self, topic: str) -> Optional[Msg]:
        with self._lock:
            for m in reversed(self.log):
                if m.topic == topic:
                    return m
        return None

    def latest_json(self, topic: str) -> Optional[dict]:
        m = self.latest(topic)
        if m is None:
            return None
        try:
            obj = json.loads(m.payload.decode("utf-8"))
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None

    def wait_for(self, pred: Callable[[], bool], timeout: float, poll: float = 0.1) -> bool:
        end = self.now() + timeout
        while True:
            if pred():
                return True
            if self.now() >= end:
                return False
            self.sleep(poll)

    def read_retained(self, topics: Iterable[str], wait_s: float = 3.0, quiet_s: float = 0.8) -> dict:
        """Subscribes to ``topics``, waits until nothing new arrived for ``quiet_s`` (at most ``wait_s``) and returns the latest
        payload text per topic that had a message."""
        topics = list(topics)
        t0 = self.now()
        self.subscribe(*topics)
        last_n = -1
        quiet_from = self.now()
        while self.now() - t0 < wait_s:
            n = len(self.log)
            if n != last_n:
                last_n = n
                quiet_from = self.now()
            elif self.now() - quiet_from >= quiet_s:
                break
            self.sleep(0.1)
        out = {}
        for t in topics:
            for m in self.messages(t):
                out[m.topic] = m.text
        return out


class MqttBus(Bus):
    """paho-mqtt (2.x, 1.x tolerated) on the real broker. TLS is not used."""

    error = ""

    def __init__(self, conf: MqttConf, client_id: Optional[str] = None, will: Optional[tuple] = None) -> None:
        """``will``: (topic, payload, retain) the broker publishes when this client's connection drops."""
        super().__init__()
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            raise SystemExit("usage error: paho-mqtt is not installed: python -m pip install paho-mqtt")
        cid = client_id or "rzl-autotest-%d" % os.getpid()
        try:
            self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
        except AttributeError:                                       # paho 1.x
            self.client = mqtt.Client(client_id=cid)
        if conf.user:
            self.client.username_pw_set(conf.user, conf.password)
        if will is not None:
            self.client.will_set(will[0], will[1], qos=1, retain=bool(will[2]))
        self.client.on_message = self._on_message
        self.client.on_connect = self._on_connect
        self._connected = threading.Event()
        self.conf = conf
        self.connect_rc = None

    def connect(self, timeout: float = 8.0) -> bool:
        try:
            self.client.connect(self.conf.host, self.conf.port, keepalive=30)
        except OSError as exc:
            self.error = "cannot connect to %s:%d (%s)" % (self.conf.host, self.conf.port, exc.__class__.__name__)
            return False
        self.client.loop_start()
        if not self._connected.wait(timeout):
            self.error = "no CONNACK from %s:%d within %.0f s" % (self.conf.host, self.conf.port, timeout)
            return False
        if self.connect_rc not in (0, None):
            self.error = "the broker refused the connection (code %s): check RZL_MQTT_USER and RZL_MQTT_PASSWORD" % (
                self.connect_rc,)
            return False
        return True

    def _on_connect(self, client, userdata, flags, rc, properties=None):
        try:
            self.connect_rc = int(getattr(rc, "value", rc))
        except (TypeError, ValueError):
            self.connect_rc = 0 if str(rc) == "Success" else 1
        if self.connect_rc == 0:
            for pat in self.patterns:                                # a reconnect re-subscribes
                client.subscribe(pat, 1)
        self._connected.set()

    def _on_message(self, client, userdata, msg):
        self._record(msg.topic, msg.payload, msg.retain)

    def _subscribe(self, pattern: str) -> None:
        self.client.subscribe(pattern, 1)

    def publish(self, topic: str, payload, retain: bool = False, qos: int = 1) -> None:
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        info = self.client.publish(topic, payload, qos=qos, retain=retain)
        try:
            info.wait_for_publish(3.0)
        except (RuntimeError, ValueError):
            pass

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def close(self) -> None:
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass


def connect_bus_from_env(will: Optional[tuple] = None) -> MqttBus:
    """A connected ``MqttBus`` from the environment, or SystemExit with a message that never contains the password."""
    conf = conf_from_env()
    if conf is None:
        raise SystemExit("usage error: set RZL_MQTT_HOST (and RZL_MQTT_PORT, RZL_MQTT_USER, RZL_MQTT_PASSWORD) in your shell")
    bus = MqttBus(conf, will=will)
    if not bus.connect():
        raise SystemExit("usage error: " + bus.error)
    return bus


# ---------------------------------------------------------------- report
PASS, FAIL, SKIP, WARN, INFO = "PASS", "FAIL", "SKIP", "WARN", "INFO"


class Report:
    """PASS/FAIL/SKIP lines with the measured value next to each, a text rendering and a JSON summary.

    Exit code: 0 when nothing failed, 1 when a check failed. 2 is returned by the scripts themselves for a usage or
    connection error."""

    def __init__(self, title: str, meta: Optional[dict] = None) -> None:
        self.title = title
        self.meta = dict(meta or {})
        self.items: list = []
        self.started = datetime.now(timezone.utc)

    def add(self, name: str, status: str, detail: str = "", value=None, threshold: str = "") -> str:
        self.items.append({"name": name, "status": status, "detail": detail, "value": value, "threshold": threshold})
        return status

    def passed(self, name, detail="", value=None, threshold=""):
        return self.add(name, PASS, detail, value, threshold)

    def failed(self, name, detail="", value=None, threshold=""):
        return self.add(name, FAIL, detail, value, threshold)

    def skipped(self, name, detail=""):
        return self.add(name, SKIP, detail)

    def warned(self, name, detail="", value=None, threshold=""):
        return self.add(name, WARN, detail, value, threshold)

    def info(self, name, detail="", value=None):
        return self.add(name, INFO, detail, value)

    def check(self, name: str, ok: bool, detail: str = "", value=None, threshold: str = "") -> bool:
        self.add(name, PASS if ok else FAIL, detail, value, threshold)
        return ok

    def extend(self, other: "Report", prefix: str = "") -> None:
        for it in other.items:
            self.items.append(dict(it, name=prefix + it["name"]))

    def counts(self) -> dict:
        out = {PASS: 0, FAIL: 0, SKIP: 0, WARN: 0, INFO: 0}
        for it in self.items:
            out[it["status"]] += 1
        return out

    def exit_code(self) -> int:
        return EXIT_FAIL if self.counts()[FAIL] else EXIT_OK

    def lines(self) -> list:
        out = []
        for it in self.items:
            line = "%-4s  %s" % (it["status"], it["name"])
            extra = []
            if it["value"] is not None:
                extra.append("= %s" % (it["value"],))
            if it["threshold"]:
                extra.append("(limit %s)" % it["threshold"])
            if extra:
                line += "  " + " ".join(extra)
            if it["detail"]:
                line += "  - " + it["detail"]
            out.append(line)
        return out

    def summary_line(self) -> str:
        c = self.counts()
        return "%s: %d PASS, %d FAIL, %d WARN, %d SKIP" % (self.title, c[PASS], c[FAIL], c[WARN], c[SKIP])

    def render(self) -> str:
        head = ["# " + self.title, "# started " + self.started.strftime("%Y-%m-%d %H:%M:%SZ")]
        head += ["# %s: %s" % (k, v) for k, v in self.meta.items()]
        return "\n".join(head + self.lines() + ["", self.summary_line()]) + "\n"

    def to_json(self) -> dict:
        return {"title": self.title, "started": self.started.isoformat(), "meta": self.meta, "counts": self.counts(),
                "exit_code": self.exit_code(), "items": self.items}

    def write(self, directory: Path, stem: str) -> tuple:
        directory.mkdir(parents=True, exist_ok=True)
        txt = directory / (stem + ".txt")
        js = directory / (stem + ".json")
        txt.write_text(self.render(), encoding="utf-8", newline="\n")
        js.write_text(json.dumps(self.to_json(), indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
        return txt, js

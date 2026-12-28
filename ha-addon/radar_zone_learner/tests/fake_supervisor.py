"""A made-up Supervisor with Home Assistant's REST API on 127.0.0.1, for the tests of the actions.

ASSUMPTION, not checked against a real one: the shapes of ``/services``, ``/states`` and ``/template`` (``shell/haapi.py`` says which).
``calls`` keeps (service, body) of everything that was called. ``down`` answers 502 as the Supervisor does while Home Assistant starts.

For the room light it also has the event stream (``/stream``): ``say`` sends an event, ``put`` changes a state and tells it, ``obey`` makes the
switching services change states, ``stream_status`` refuses the stream, ``mute`` opens it without a word, ``end_streams`` ends it.
"""
import datetime
import json
import queue
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "tok-very-secret"

SERVICES = [
    {"domain": "light", "services": {
        "turn_on": {"name": "Turn on", "description": "Turns on one or more lights.", "target": {"entity": [{"domain": ["light"]}]},
                    "fields": {"brightness_pct": {"name": "Brightness", "selector": {"number": {"min": 0, "max": 100}}},
                               "advanced_fields": {"collapsed": True, "fields": {
                                   "flash": {"selector": {"select": {"options": ["short", {"value": "long", "label": "Long"}]}}}}}}},
        "turn_off": {"name": "", "description": "", "target": {"entity": {"domain": "light"}}, "fields": {}}}},
    {"domain": "scene", "services": {"turn_on": {"name": "Activate", "target": {"entity": [{"domain": ["scene"]}]}, "fields": {}}}},
    {"domain": "media_player", "services": {"turn_off": {"name": "Turn off", "target": {"entity": [{"domain": ["media_player"]}]}, "fields": {}}}},
    {"domain": "notify", "services": {"phone": {"name": "Send to phone", "fields": {
        "message": {"required": True, "selector": {"text": None}}, "data": {"selector": {"object": None}}}}}},
    {"domain": "homeassistant", "services": {"restart": {"name": "Restart", "fields": {}}}},
    {"domain": "weather", "services": {"get": {"name": "Get", "fields": {}, "response": {"optional": False}}}},
    {"domain": "BAD domain", "services": {"x": {}}}, "nonsense",
]
STATES = {"light.lamp": ("on", "Floor lamp"), "light.two": ("off", "Second\nlamp"), "scene.tv": ("scening", "Evening TV"),
          "media_player.tv": ("on", "TV"), "sun.sun": ("below_horizon", "Sun"), "switch.x": ("on", "X")}


class FakeSupervisor:
    def __init__(self) -> None:
        self.services = json.loads(json.dumps(SERVICES))
        self.states = dict(STATES)
        self.attributes = {}                                                 # entity id -> more of its attributes
        self.calls, self.paths = [], []
        self.down = False
        self.registries = True
        self.refuse = {}                             # service -> (status, message)
        self.slow = {}                               # service -> seconds before the answer
        self.cut = set()                             # services whose connection is closed without an answer
        self.gate = None                             # an Event a call waits for
        self.entered = threading.Event()
        self.context, self.stamps = {}, {}           # entity id -> of its state
        self.obey = False
        self.user = "supervisor"                     # the user the calls of the app carry
        self.stream_status, self.mute, self.hold_states = 200, False, None
        self.streams, self.opened = [], 0            # a queue per open stream; None ends it
        self.tick = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _send(self, status, body) -> None:
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

            def do_GET(self) -> None:
                self._answer(None)

            def do_POST(self) -> None:
                self._answer(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

            def _stream(self) -> None:
                if fake.stream_status != 200:
                    return self._send(fake.stream_status, b"no")
                q = queue.Queue()
                self.protocol_version = "HTTP/1.1"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                if not fake.mute:
                    q.put(b"data: ping\n\n")
                fake.opened += 1
                fake.streams.append(q)
                try:
                    while True:
                        data = q.get()
                        if data is None:
                            break
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                    self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    pass
                finally:
                    if q in fake.streams:
                        fake.streams.remove(q)
                    self.close_connection = True

            def _answer(self, body) -> None:
                fake.paths.append(self.path)
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    return self._send(401, b"401: Unauthorized")
                if fake.down:
                    return self._send(502, b"502: Bad Gateway")
                path = self.path.removeprefix("/core/api")
                if path.startswith("/stream"):
                    return self._stream()
                if path == "/services":
                    return self._send(200, fake.services)
                if path == "/states":
                    return self._send(200, [{"entity_id": e, "state": s, "attributes": {"friendly_name": n, **fake.attributes.get(e, {})}} for e, (s, n) in fake.states.items()])
                if path.startswith("/states/"):
                    if fake.hold_states is not None:
                        fake.hold_states.wait(10)
                    got = fake.states.get(path[8:])
                    return self._send(200, fake.state_of(path[8:])) if got else self._send(404, {"message": "Entity not found."})
                if path == "/template":
                    return self._template(body)
                service = path.removeprefix("/services/").partition("?")[0].replace("/", ".")
                fake.calls.append((service, body))
                fake.entered.set()
                if fake.gate is not None:
                    fake.gate.wait(10)
                time.sleep(fake.slow.get(service, 0))
                if service in fake.cut:
                    self.close_connection = True
                    return None
                if service in fake.refuse:
                    status, text = fake.refuse[service]
                    return self._send(status, {"message": text})
                if fake.obey:
                    fake.do(service, body)
                return self._send(200, [])

            def _template(self, body) -> None:
                text = body["template"]
                part = re.search(r"\(states \| list\)\[(\d+):(\d+)\]", text)
                if part or "areas()" in text or "device_attr" in text:
                    if not fake.registries:
                        return self._send(400, {"message": "Error rendering template: 'device_id' is undefined"})
                    if part:
                        rows = [[e, "dev1" if e == "light.lamp" else None, "living" if e == "light.lamp" else None]
                                for e in list(fake.states)[int(part[1]):int(part[2])]]
                    elif "areas()" in text:
                        rows = [["living", "Living room"]]
                    else:
                        rows = [[d, "Lamp device", "living"] for d in json.loads(re.search(r"for d in (\[.*?\]) %", text)[1])]
                    return self._send(200, "\n".join(json.dumps(r) for r in rows).encode())
                if "boom" in text:
                    return self._send(400, {"message": "Error rendering template: boom " + TOKEN})
                return self._send(200, re.sub(r"\{\{ *(\w+) *\}\}", lambda m: str(body["variables"][m[1]]), text).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d/core/api" % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    # ------------------------------------------------------------ states and events
    def state_of(self, eid: str) -> dict:
        s, name = self.states[eid]
        return {"entity_id": eid, "state": s, "attributes": {"friendly_name": name, **self.attributes.get(eid, {})},
                "last_updated": self.stamps.get(eid, "2026-01-01T00:00:00+00:00"),
                "context": self.context.get(eid, {"id": "c0", "parent_id": None, "user_id": None})}

    def set(self, eid: str, state: str, *, ctx=("c1", None, None), **attributes) -> None:
        """Changes a state without telling anybody."""
        self.tick += 1
        self.states[eid] = (state, self.states.get(eid, ("", eid))[1])
        self.attributes[eid] = {**self.attributes.get(eid, {}), **attributes}
        self.context[eid] = dict(zip(("id", "parent_id", "user_id"), ctx))
        self.stamps[eid] = (datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(seconds=self.tick)).isoformat()

    def put(self, eid: str, state: str, **kw) -> None:
        self.set(eid, state, **kw)
        self.say("state_changed", {"entity_id": eid, "old_state": None, "new_state": self.state_of(eid)}, self.context[eid])

    def say(self, kind: str, data: dict, context=None) -> None:
        self.raw(b"data: " + json.dumps({"event_type": kind, "data": data, "origin": "LOCAL", "context": context or {}}).encode() + b"\n\n")

    def raw(self, data: bytes) -> None:
        for q in tuple(self.streams):
            q.put(data)

    def end_streams(self) -> None:
        for q in tuple(self.streams):
            q.put(None)

    def do(self, service: str, body: dict) -> None:
        """What ``light`` and ``switch`` do with the state."""
        eid, on = body["entity_id"], service.endswith("turn_on")
        ids = eid if isinstance(eid, list) else [eid]
        for e in ids:
            more = {}
            if e.startswith("light."):
                more["brightness"] = round(body.get("brightness_pct", 100) * 2.55) if on else None
            self.put(e, "on" if on else "off", ctx=("call%d" % len(self.calls), None, self.user), **more)

    def close(self) -> None:
        self.end_streams()
        if self.hold_states is not None:
            self.hold_states.set()
        if self.gate is not None:
            self.gate.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def names(self) -> list:
        return [c[0] for c in self.calls]

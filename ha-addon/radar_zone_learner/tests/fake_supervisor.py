"""A made-up Supervisor with Home Assistant's REST API on 127.0.0.1, for the tests of the actions.

ASSUMPTION, not checked against a real one: the shapes of ``/services``, ``/states`` and ``/template`` (``shell/haapi.py`` says which).
``calls`` keeps (service, body) of everything that was called. ``down`` answers 502 as the Supervisor does while Home Assistant starts.
"""
import json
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

            def _answer(self, body) -> None:
                fake.paths.append(self.path)
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    return self._send(401, b"401: Unauthorized")
                if fake.down:
                    return self._send(502, b"502: Bad Gateway")
                path = self.path.removeprefix("/core/api")
                if path == "/services":
                    return self._send(200, fake.services)
                if path == "/states":
                    return self._send(200, [{"entity_id": e, "state": s, "attributes": {"friendly_name": n, **fake.attributes.get(e, {})}} for e, (s, n) in fake.states.items()])
                if path.startswith("/states/"):
                    got = fake.states.get(path[8:])
                    return self._send(200, {"entity_id": path[8:], "state": got[0]}) if got else self._send(404, {"message": "Entity not found."})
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

    def close(self) -> None:
        if self.gate is not None:
            self.gate.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def names(self) -> list:
        return [c[0] for c in self.calls]

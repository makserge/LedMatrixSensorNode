"""Client of Home Assistant's REST API through the Supervisor (part B). Never on the worker thread; stdlib ``urllib`` only.

The token is given once by the wiring and is never logged, never in an exception text and never in an answer to the browser.
It is sent to ``base_url`` only: no proxy of the environment is used and no redirect is followed.

NOT VERIFIED against a real Home Assistant (no contact was allowed): the shape of ``/services`` (read defensively: whatever is not as
expected is left out), the functions ``device_id``, ``area_id``, ``device_attr`` and ``areas`` and the ``variables`` of ``/template``
(without them the catalogue has entities only, and a step with a template fails with Home Assistant's own words). Nor was it checked that
the Supervisor hands the event stream (``open_stream``) on line by line.
"""
from __future__ import annotations

import http.client
import json
import logging
import re
import select
import socket
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Optional
from urllib.parse import urlsplit

from ..core.actionmodel import ENTITY_RE, REG_ID_RE, SERVICE_RE, domain_name, service_name

log = logging.getLogger("radar_zone_learner.haapi")

BASE_URL = "http://supervisor/core/api"
CACHE_S = 60.0
BUDGET_S = 9.0                       # for a whole catalogue: a page thread may wait 10 s
READ_TIMEOUT_S = 5.0
CALL_TIMEOUT_S = 10.0
MAX_BYTES = 32 * 1024 * 1024
ENTITY_CHUNK, DEVICE_CHUNK = 1000, 500       # Home Assistant cuts a template's output off at 256 KB
MAX_SELECTOR = 64 * 1024

_REG_TEMPLATE = ("{%% for s in (states | list)[%d:%d] %%}"
                 "{{ [s.entity_id, device_id(s.entity_id), area_id(s.entity_id)] | to_json }}\n{%% endfor %%}")
_DEVICE_TEMPLATE = ("{%% for d in %s %%}{{ [d, device_attr(d, 'name_by_user') or device_attr(d, 'name'), area_id(d)] | to_json }}\n"
                    "{%% endfor %%}")
_AREA_TEMPLATE = "{% for a in areas() %}{{ [a, area_name(a)] | to_json }}\n{% endfor %}"


class HaError(Exception):
    """``text`` is English and fit for the page. ``kind``: "no_access" (no token, 401, 403), "unreachable" (nothing was done, worth
    another try), "refused" (Home Assistant answered with an error), "unsure" (the call was sent and the connection broke: it may have
    been done, so it is not repeated). ``not_done``: refused before anything was done, for example an action whose integration is still
    starting. ``status``: of the HTTP answer, None when there was none."""

    def __init__(self, kind: str, text: str, *, not_done: bool = False, status: Optional[int] = None) -> None:
        super().__init__(text)
        self.kind = kind
        self.text = text
        self.not_done = not_done
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        return None


def _text(value: object, limit: int = 200) -> str:
    """Text of a third party for the page: one line, no control characters, not longer than ``limit``."""
    if not isinstance(value, (str, int, float)):
        return ""
    return "".join(c if c.isprintable() else " " for c in str(value)[:limit * 2]).strip()[:limit]


def _abilities(attrs: dict) -> dict:
    """What an entity says it can do, for the choices the page offers; a key is left out when Home Assistant does not say it."""
    out = {}
    features, modes = attrs.get("supported_features"), attrs.get("supported_color_modes")
    if isinstance(features, int) and not isinstance(features, bool) and 0 <= features < 1 << 31:
        out["features"] = features
    if isinstance(modes, list):
        out["color_modes"] = [_text(m, 32) for m in modes[:16] if isinstance(m, str)]
    if isinstance(attrs.get("device_class"), str) and (kind := _text(attrs["device_class"], 32)):
        out["device_class"] = kind
    return out


class _Lines:
    """The body of an answer that does not end, line by line. One thread reads; ``wake`` and ``close`` may be called from any other."""

    def __init__(self, sock, first: bytes, chunked: bool, read_timeout_s: float) -> None:
        self.read_timeout_s = read_timeout_s
        self._sock = sock
        self._raw = bytearray(first)
        self._buf = bytearray()                      # without the frames of the chunks
        self._seen = 0                               # so much of ``_buf`` has no end of line
        self._left: Optional[int] = 0 if chunked else None       # bytes left of this chunk
        self._ended = False
        self._out, self._in = socket.socketpair()
        self._out.setblocking(False)
        self._in.setblocking(False)
        self._lock = threading.Lock()
        self._closed = False

    def __enter__(self) -> "_Lines":
        return self

    def __exit__(self, *exc) -> None:
        with self._lock:
            self._closed = True
            for s in (self._sock, self._out, self._in):
                s.close()

    def wake(self) -> None:
        """``readline`` returns None once."""
        with self._lock:
            if not self._closed:
                try:
                    self._out.send(b"x")
                except OSError:                      # full: it is awake
                    pass

    def close(self) -> None:
        """Ends ``readline`` at once, as if the other side had ended it."""
        with self._lock:
            if not self._closed:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def _unwrap(self) -> None:
        """Moves what is complete from ``_raw`` to ``_buf``."""
        raw = self._raw
        if self._left is None:
            self._buf += raw
            raw.clear()
            return
        while raw and not self._ended:
            if self._left > 0:
                part = raw[:self._left]
                self._buf += part
                del raw[:len(part)]
                self._left -= len(part)
                continue
            end = raw.find(b"\r\n", 0, 1024)
            if end < 0:
                if len(raw) >= 1024:
                    raise OSError("not a chunk")
                return
            size = bytes(raw[:end]).partition(b";")[0].strip()
            del raw[:end + 2]
            if size:                                 # empty: the end of the chunk before
                try:
                    self._left = int(size, 16)
                except ValueError:
                    raise OSError("not a chunk") from None
                self._ended = self._left == 0

    def readline(self, limit: int) -> Optional[bytes]:
        """A line with its end; without it when it is longer than ``limit`` (the rest follows) or cut off by the end; b"" = the end; None =
        ``wake`` was called. ``TimeoutError`` when no line came for ``read_timeout_s``; other ``OSError``s when the connection broke."""
        end = time.monotonic() + self.read_timeout_s
        while True:
            self._unwrap()
            at = self._buf.find(b"\n", self._seen, limit)
            n = at + 1 if at >= 0 else limit if len(self._buf) >= limit else len(self._buf) if self._ended else None
            if n is not None:
                line = bytes(self._buf[:n])
                del self._buf[:n]
                self._seen = 0
                return line
            self._seen = len(self._buf)
            left = end - time.monotonic()
            ready = select.select([self._sock, self._in], [], [], left)[0] if left > 0 else ()
            if not ready:
                raise TimeoutError
            if self._in in ready:
                try:
                    self._in.recv(4096)
                except OSError:
                    pass
                return None
            got = self._sock.recv(65536)
            if got:
                self._raw += got
            else:
                self._ended = True


class HaApi:
    on_call: Optional[Callable[[str, dict], None]] = None    # (service, target) just before every ``call`` with ``watched``; must be quick

    def __init__(self, token: Optional[str], base_url: str = BASE_URL) -> None:
        self._token = token
        self.base_url = base_url
        self.call_timeout_s = CALL_TIMEOUT_S
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
        self._lock = threading.Lock()                # one catalogue at a time
        self._catalog: Optional[dict] = None
        self._made = 0.0

    @property
    def available(self) -> bool:
        return bool(self._token)

    # ------------------------------------------------------------ transport
    def _request(self, path: str, body: Optional[dict] = None, timeout: float = READ_TIMEOUT_S, *, acts: bool = False) -> bytes:
        if not self._token:
            raise HaError("no_access", "This app has no access to Home Assistant actions (homeassistant_api).")
        data = None if body is None else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, method="GET" if data is None else "POST",
                                     headers={"Authorization": "Bearer " + self._token, "Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=max(0.1, timeout)) as r:
                out = r.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            with exc:
                raise self._http_error(exc.code, exc.read) from None
        except urllib.error.URLError:                # the connection was not made
            raise HaError("unreachable", "Home Assistant cannot be reached.") from None
        except TimeoutError:                         # sent, no answer yet
            if acts:
                raise
            raise HaError("unreachable", "Home Assistant did not answer in time.") from None
        except (OSError, http.client.HTTPException):
            if acts:
                raise HaError("unsure", "The connection broke before Home Assistant answered; it may have been done.") from None
            raise HaError("unreachable", "The connection to Home Assistant broke.") from None
        if len(out) > MAX_BYTES:
            raise HaError("refused", "The answer of Home Assistant is too long.")
        return out

    def _http_error(self, code: int, read: Callable[[int], bytes]) -> HaError:
        if code in (401, 403):
            return HaError("no_access", "Home Assistant does not allow this app to use its actions.", status=code)
        if code in (502, 503, 504):
            return HaError("unreachable", "Home Assistant is not ready; it may be starting.", status=code)
        try:
            raw = read(8192)
        except (OSError, http.client.HTTPException):
            raw = b""
        try:
            said = json.loads(raw)
            said = said.get("message") if isinstance(said, dict) else ""
        except (ValueError, RecursionError):
            said = raw.decode("utf-8", "replace")
        said = _text(said).replace(self._token, "***")
        return HaError("refused", f"Home Assistant refused it: {said}" if said else f"Home Assistant refused it (error {code}).",
                       not_done=code in (400, 404), status=code)

    def open_stream(self, path: str, read_timeout_s: float) -> _Lines:
        """``GET path`` whose answer goes on for ever: a context manager with ``readline``. ``HaError`` when it was not opened. By hand on a
        socket: ``http.client`` cannot be woken while it waits for a line."""
        if not self._token:
            raise HaError("no_access", "This app has no access to Home Assistant actions (homeassistant_api).")
        url = urlsplit(self.base_url)
        if url.scheme != "http" or not url.hostname:
            raise HaError("refused", "Events can be read over plain http only.")
        ask = "GET %s%s HTTP/1.1\r\nHost: %s\r\nAuthorization: Bearer %s\r\nAccept: text/event-stream\r\nContent-Type: application/json\r\n\r\n" % (
            url.path, path, url.netloc, self._token.replace("\r", "").replace("\n", ""))
        sock = None
        try:
            sock = socket.create_connection((url.hostname, url.port or 80), READ_TIMEOUT_S)
            sock.sendall(ask.encode("utf-8"))
            got, end = b"", time.monotonic() + READ_TIMEOUT_S
            while b"\r\n\r\n" not in got:
                part = sock.recv(65536) if time.monotonic() < end else b""
                if not part or len(got) > 65536:
                    raise OSError("no answer")
                got += part
            head, _, rest = got.partition(b"\r\n\r\n")
            first, *headers = head.lower().split(b"\r\n")
            code = int(first.split()[1])
            if code != 200:
                raise self._http_error(code, lambda n: b"")
            chunked = any(h.partition(b":")[0].strip() == b"transfer-encoding" and b"chunked" in h for h in headers)
            out, sock = _Lines(sock, rest, chunked, read_timeout_s), None
            return out
        except (OSError, ValueError, IndexError):
            raise HaError("unreachable", "Home Assistant cannot be reached.") from None
        finally:
            if sock is not None:
                sock.close()

    def _json(self, path: str, timeout: float) -> object:
        try:
            return json.loads(self._request(path, timeout=timeout))
        except (ValueError, RecursionError):
            raise HaError("refused", "The answer of Home Assistant could not be read.") from None

    # ------------------------------------------------------------ catalogue
    def known(self) -> Optional[dict]:
        """The last catalogue, however old, without asking: for texts."""
        return self._catalog

    def catalog(self, fresh: bool = False) -> dict:
        """The body of ``GET api/catalog``; cached for 60 s."""
        with self._lock:
            if self._catalog is None or fresh or time.monotonic() - self._made >= CACHE_S:
                self._catalog = self._read_catalog()
                self._made = time.monotonic()
            return self._catalog

    def _read_catalog(self) -> dict:
        end = time.monotonic() + BUDGET_S

        def left() -> float:
            return min(READ_TIMEOUT_S, end - time.monotonic())
        services = parse_services(self._json("/services", left()))
        entities = []
        states = self._json("/states", left())
        for s in states if isinstance(states, list) else ():
            eid = s.get("entity_id") if isinstance(s, dict) else None
            if isinstance(eid, str) and ENTITY_RE.match(eid):
                attrs = s.get("attributes")
                attrs = attrs if isinstance(attrs, dict) else {}
                entities.append({"id": eid, "name": _text(attrs.get("friendly_name")) or eid, "area_id": None, "device_id": None,
                                 "state": _text(s.get("state"), 64), **_abilities(attrs)})
        entities.sort(key=lambda e: (e["name"].casefold(), e["id"]))
        out = {"ok": True, "made_ms": time.time_ns() // 1_000_000, "text": "", "services": services, "entities": entities,
               "devices": [], "areas": []}
        try:
            out["devices"], out["areas"] = self._registries(entities, left)
        except HaError as exc:
            log.warning("devices and areas cannot be read: %s", exc.text)
            for e in entities:
                e["area_id"] = e["device_id"] = None
            out["text"] = "Devices and areas could not be read from Home Assistant; choose entities instead."
        return out

    def _rows(self, template: str, timeout: float, width: int) -> list:
        if timeout <= 0:
            raise HaError("unreachable", "Home Assistant is too slow.")
        rows = []
        for line in self._template({"template": template}, timeout).splitlines():
            if line.strip():
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    raise HaError("refused", "The answer of Home Assistant could not be read.") from None
                if not isinstance(row, list) or len(row) != width:
                    raise HaError("refused", "The answer of Home Assistant could not be read.")
                rows.append([v if isinstance(v, str) else None for v in row])
        return rows

    def _registries(self, entities: list, left) -> tuple:
        def ident(v: Optional[str]) -> Optional[str]:
            return v if v is not None and REG_ID_RE.match(v) else None
        by_id = {e["id"]: e for e in entities}
        for start in range(0, len(entities), ENTITY_CHUNK):
            for eid, device, area in self._rows(_REG_TEMPLATE % (start, start + ENTITY_CHUNK), left(), 3):
                if eid in by_id:
                    by_id[eid]["device_id"], by_id[eid]["area_id"] = ident(device), ident(area)
        areas = [{"id": a, "name": _text(n) or a} for a, n in self._rows(_AREA_TEMPLATE, left(), 2) if ident(a)]
        ids = sorted({e["device_id"] for e in entities if e["device_id"]})
        devices = []
        for start in range(0, len(ids), DEVICE_CHUNK):
            chunk = json.dumps(ids[start:start + DEVICE_CHUNK])                 # letters, digits, "_" and "-" only
            devices += [{"id": d, "name": _text(n) or d, "area_id": ident(a)} for d, n, a in self._rows(_DEVICE_TEMPLATE % chunk, left(), 3)
                        if ident(d)]
        return sorted(devices, key=lambda d: d["name"].casefold()), sorted(areas, key=lambda a: a["name"].casefold())

    # ------------------------------------------------------------ what a run needs
    def states(self, entity_ids) -> dict:
        """entity id -> state text, for the conditions; a missing one is left out."""
        out = {}
        for eid in entity_ids:
            if not ENTITY_RE.match(eid):
                continue
            try:
                got = self._json("/states/" + eid, READ_TIMEOUT_S)
            except HaError as exc:
                if exc.kind == "refused":
                    continue
                raise
            if isinstance(got, dict) and isinstance(got.get("state"), str):
                out[eid] = got["state"]
        return out

    def states_full(self, entity_ids) -> dict:
        """entity id -> {"state", "attributes", "context", "last_updated"}; a missing entity is left out."""
        out = {}
        for eid in entity_ids:
            if not ENTITY_RE.match(eid):
                continue
            try:
                got = self._json("/states/" + eid, READ_TIMEOUT_S)
            except HaError as exc:
                if exc.kind == "refused":
                    continue
                raise
            if isinstance(got, dict) and isinstance(got.get("state"), str):
                out[eid] = {"state": got["state"], "last_updated": got.get("last_updated"),
                            **{k: got[k] if isinstance(got.get(k), dict) else {} for k in ("attributes", "context")}}
        return out

    def _template(self, body: dict, timeout: float) -> str:
        return self._request("/template", body, timeout).decode("utf-8", "replace")

    def render(self, template: str, variables: dict) -> str:
        return self._template({"template": template, "variables": variables}, READ_TIMEOUT_S)

    def call(self, service: str, target: dict, data: dict, *, watched: bool = True) -> str:
        """Calls it and waits for the end; "" or a remark. What takes longer than ``call_timeout_s`` (a script with waits) goes on in Home
        Assistant by itself."""
        if not SERVICE_RE.match(service):
            raise HaError("refused", "This is not an action.")
        if watched and self.on_call is not None:
            try:
                self.on_call(service, target)
            except Exception:
                log.exception("error in the watcher of the actions")
        known = self._catalog or {}
        only_data = any(s["id"] == service and s.get("response_only") for s in known.get("services", ()))
        path = "/services/" + service.replace(".", "/") + ("?return_response" if only_data else "")
        try:
            self._request(path, {**data, **target}, self.call_timeout_s, acts=True)
        except TimeoutError:
            return f"Still running in Home Assistant after {self.call_timeout_s:g} s; the list went on."
        return ""


# ---------------------------------------------------------------- the answer of /services
def _fields(raw: object, advanced: bool = False) -> list:
    out = []
    for key, f in raw.items() if isinstance(raw, dict) else ():
        if not isinstance(f, dict):
            f = {}
        if isinstance(f.get("fields"), dict):                         # a section of the form
            out += _fields(f["fields"], True)
            continue
        selector = f.get("selector")
        if not isinstance(selector, dict) or len(selector) != 1 or len(json.dumps(selector)) > MAX_SELECTOR:
            selector = None
        out.append({"key": str(key)[:64], "name": _text(f.get("name")) or str(key)[:64].replace("_", " ").capitalize(),
                    "description": _text(f.get("description"), 500), "required": f.get("required") is True,
                    "advanced": advanced or f.get("advanced") is True, "example": f.get("example"), "default": f.get("default"),
                    "selector": selector})
    return out


def _target(service: dict) -> Optional[dict]:
    if "target" not in service:
        return None
    raw = service["target"] if isinstance(service["target"], dict) else {}
    entity = raw.get("entity")
    out = []
    for e in entity if isinstance(entity, list) else [entity]:
        d = e.get("domain") if isinstance(e, dict) else None
        d = [d] if isinstance(d, str) else d
        out.append({"domain": [x for x in d if isinstance(x, str)]} if isinstance(d, list) and d else {})
    return {"entity": out}


def parse_services(raw: object) -> list:
    out = []
    for block in raw if isinstance(raw, list) else ():
        domain, services = (block.get("domain"), block.get("services")) if isinstance(block, dict) else (None, None)
        if not isinstance(domain, str) or not isinstance(services, dict):
            continue
        for name, s in services.items():
            sid = f"{domain}.{name}"
            if not SERVICE_RE.match(sid):
                continue
            s = s if isinstance(s, dict) else {}
            response = s.get("response")
            out.append({"id": sid, "name": _text(s.get("name")) or service_name(sid), "domain_name": domain_name(domain),
                        "description": _text(s.get("description"), 500), "target": _target(s), "fields": _fields(s.get("fields"))})
            if isinstance(response, dict) and response.get("optional") is False:
                out[-1]["response_only"] = True
    return sorted(out, key=lambda s: (s["domain_name"].casefold(), s["name"].casefold(), s["id"]))


__all__ = ["HaApi", "HaError", "BASE_URL", "parse_services"]

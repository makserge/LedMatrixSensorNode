"""Routes of the map editor: which request goes to which part (FROZEN). ``webpage.PageServer`` is the transport (address list, body
limits, headers); what an answer contains is made by ``api_map.MapApi`` (part A) and ``api_actions.ActionsApi`` (part B); the files are
``editor_assets/`` (part C). The table and the bodies are in ``docs/EDITOR_CONTRACT.md``; ``api/room...`` (``api_room.RoomApi``) in
``docs/ROOM_LIGHT_CONTRACT.md``.

The token of ``X-RZL-Token`` is what keeps other sites out: only a page of the same origin can read it from ``api/state``.
"""
from __future__ import annotations

import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ..core import maptypes as T
from ..core.heatlog import LAYERS, PARTS
from ..core.roomtypes import MAX_ROOM_BYTES

log = logging.getLogger("radar_zone_learner.editor")

ASSETS = Path(__file__).with_name("editor_assets")
ASSET_RE = re.compile(r"^[a-z0-9_]{1,40}\.(html|css|js|svg|png)\Z")
MIME = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8",
        "svg": "image/svg+xml", "png": "image/png"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; connect-src 'self'; base-uri 'none'; "
       "form-action 'none'")
ACTIVITY_MAX = 60
GET_ROUTES = ("api/state", "api/live", "api/catalog", "api/heat", "api/heatmap", "api/heatmap/file", "picture.png", "api/room", "api/room/live", "api/room/log")
POST_ROUTES = {"api/picture": T.MAX_PICTURE_BYTES, "api/map": T.MAX_DOC_BYTES + 1024, "api/map/delete": 4096, "api/scan": 4096, "api/switches": 4096,
               "api/heatmap/delete": 4096,
               "api/check": T.MAX_DOC_BYTES, "api/test": 4096, "api/learn/undo": 4096, "api/suggest": T.MAX_DOC_BYTES + 1024,
               "api/suggest/no": 4096, "api/suggest/again": 4096, "api/actions/pause": 4096,
               "api/room": MAX_ROOM_BYTES, "api/room/mode": 4096, "api/room/auto": 4096}


@dataclass(frozen=True)
class Reply:
    """``body``: a JSON value, or bytes together with ``ctype``."""
    status: int
    body: object
    ctype: str = "application/json; charset=utf-8"
    headers: dict = field(default_factory=dict)

    def data(self) -> bytes:
        if isinstance(self.body, bytes):
            return self.body
        return json.dumps(self.body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def error(status: int, code: str, text: str) -> Reply:
    return Reply(status, {"ok": False, "error": code, "text": text})


def _no_nan(_):
    raise ValueError("not JSON")


class EditorHttp:
    def __init__(self, map_api, actions_api, version: str, *, assets: Path = ASSETS, room_api=None,
                 clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000) -> None:
        self.map_api = map_api
        self.actions_api = actions_api
        self.room_api = room_api
        self.version = version
        self.clock_ms = clock_ms
        self.token = secrets.token_urlsafe(24)
        self.assets = {p.name: p.read_bytes() for p in sorted(assets.iterdir()) if ASSET_RE.match(p.name)}

    # ------------------------------------------------------------ what the transport asks before it reads a body
    def refuse(self, headers) -> Optional[Reply]:
        """Is a write allowed? None = yes."""
        site = headers.get("Sec-Fetch-Site")                     # absent on plain http in most browsers: the token decides then
        if site is not None and site != "same-origin":
            return error(403, "cross_site", "This request did not come from the page of the app.")
        if not hmac.compare_digest((headers.get("X-RZL-Token") or "").encode("utf-8"), self.token.encode("ascii")):
            return error(403, "token", "The page is older than the running app. Reload it.")
        return None

    @staticmethod
    def body_limit(path: str) -> Optional[int]:
        return POST_ROUTES.get(path)

    # ------------------------------------------------------------ dispatch (page threads)
    def get(self, path: str, query: dict) -> Optional[Reply]:
        """None: not a path of the editor."""
        def q(name: str) -> Optional[str]:
            return (query.get(name) or [None])[0]
        if path in ("", "index.html"):
            return self._asset("editor.html")
        if path.startswith("static/"):
            return self._asset(path[7:])
        if path not in GET_ROUTES:
            return None
        return self._run(lambda: self._get(path, q))

    def _get(self, path: str, q) -> Reply:
        if path == "api/state":
            out = dict(self.map_api.state())
            out.update({"token": self.token, "version": self.version, "now_ms": self.clock_ms(), "actions": self.actions_api.state()})
            return Reply(200, out)
        if path == "api/live":
            a, b = self.map_api.live(), self.actions_api.live()
            out = {**b, **a, "now_ms": self.clock_ms()}
            out["activity"] = sorted(a["activity"] + b["activity"], key=lambda e: e["ms"], reverse=True)[:ACTIVITY_MAX]
            out["adjusted"] = sorted(a["adjusted"] + b["adjusted"], key=lambda e: e["ms"], reverse=True)[:ACTIVITY_MAX]
            out["problems"] = a["problems"] + b["problems"]
            return Reply(200, out)
        if path.startswith("api/room"):
            room = self._room()
            return room.get() if path == "api/room" else room.live() if path == "api/room/live" else room.log(q("n"))
        if path == "api/catalog":
            return self.actions_api.catalog(q("fresh") == "1")
        if path == "api/heat":
            kind = q("kind") or "presence"
            if not T.SOURCE_ID_RE.match(q("source") or "") or kind not in ("walk", "presence"):
                return error(400, "bad_query", "Unknown sensor.")
            return self.map_api.heat(q("source"), kind)
        if path == "api/heatmap":
            layer, days, part = q("layer") or "seen", q("days") or "7", q("part") or "all"
            if layer not in LAYERS or part not in PARTS or days not in ("1", "7", "14"):
                return error(400, "bad_query", "Unknown heat map.")
            return self.map_api.heatmap(layer, int(days), part)
        if path == "api/heatmap/file":
            return self.map_api.heatmap_file()
        return self.map_api.picture(q("v"))

    def _room(self):
        if self.room_api is None:
            raise NotImplementedError                            # 501
        return self.room_api

    def post(self, path: str, data: bytes) -> Reply:
        """The transport has checked ``refuse`` and the size."""
        if path == "api/picture":
            return self._run(lambda: self.map_api.put_picture(data))
        try:
            body = json.loads(data.decode("utf-8"), parse_constant=_no_nan) if data else {}
        except (ValueError, RecursionError):
            return error(400, "not_json", "The request could not be read.")
        if not isinstance(body, dict):
            return error(400, "not_json", "The request could not be read.")
        return self._run(lambda: self._post(path, body))

    def _post(self, path: str, body: dict) -> Reply:
        if path == "api/map":
            return self.map_api.save(body)
        if path == "api/map/delete":
            return self.map_api.delete(body)
        if path == "api/scan":
            return self.map_api.scan()
        if path == "api/switches":
            return self.map_api.switches(body)
        if path == "api/heatmap/delete":
            return self.map_api.heatmap_delete()
        if path == "api/suggest":
            return self.map_api.suggest(body)
        if path == "api/suggest/no":
            return self.map_api.not_a_place(body)
        if path == "api/suggest/again":
            return self.map_api.offer_again(body)
        if path == "api/check":
            return self.actions_api.check(body)
        if path == "api/test":
            return self.actions_api.test(body)
        if path == "api/actions/pause":
            return self.actions_api.pause(body)
        if path.startswith("api/room"):
            room = self._room()
            return room.save(body) if path == "api/room" else room.mode(body) if path == "api/room/mode" else room.auto(body)
        aid = body.get("id")
        if not isinstance(aid, str) or not 1 <= len(aid) <= 80:
            return error(400, "bad_id", "Unknown adjustment.")
        return self.map_api.undo_pose(aid) if aid.startswith("pose:") else self.actions_api.undo(aid)

    @staticmethod
    def _run(fn) -> Reply:
        from .workercall import WorkerBusy
        try:
            return fn()
        except NotImplementedError:
            return error(501, "not_built", "This part is not built yet.")
        except WorkerBusy as exc:
            return error(503, "busy", str(exc))

    def _asset(self, name: str) -> Reply:
        data = self.assets.get(name)
        if data is None:
            return error(404, "not_found", "Not found")
        return Reply(200, data, MIME[name.rsplit(".", 1)[1]])

"""The made-up server of ``tests/editor_fixtures.py`` for the tests of the page, with the few answers the page has to survive."""
from __future__ import annotations

import copy

from radar_zone_learner.shell.editor_http import EditorHttp, Reply
from radar_zone_learner.shell.webpage import PageServer
from tests import editor_fixtures as F
from tests.room_fixtures import FakeRoomApi


class Layer:
    facts, viewed_at, language = None, None, "en"

    def hhmm(self, ms):
        return "00:00"

    day = hhmm


class Map(F.FakeMapApi):
    """As the fixture, but it gives real ids like the real one and can start without a map."""

    def __init__(self, empty: bool = False) -> None:
        super().__init__()
        self.empty = empty
        self.issues, self.refuse_picture, self.pictures = None, None, 0
        self.next = {"zones": 4, "sources": 3}
        self.scanned = 0
        self.live_patch = {}
        if empty:
            self.doc = None
            self.next = {"zones": 1, "sources": 1}

    def state(self) -> dict:
        s = super().state()
        ids = {x["id"] for x in (self.doc or {}).get("sources", [])}
        s["sources"] = [x for x in s["sources"] if x["id"] in ids] if not self.empty else []
        if self.empty:
            s.update(zones_info={}, learned_places=[], found=s["found"][:1])
        if self.doc is None:
            s["picture"] = None
        return s

    def live(self) -> dict:
        s = super().live()
        s["rev"] = (self.doc or {}).get("rev", 0)
        if self.empty:
            s.update(sources=[], people=[], zones=[], activity=[], problems=[])
        return {**s, **copy.deepcopy(self.live_patch)}

    def put_picture(self, data):
        self.pictures += 1
        if self.refuse_picture:
            return Reply(422, {"ok": False, "error": "bad_picture", "text": self.refuse_picture})
        return super().put_picture(data)

    def save(self, body):
        body = copy.deepcopy(body)                   # ``saved`` is what the page sent, ``doc`` gets the ids
        if self.issues:
            self.saved.append(body)
            return Reply(422, {"ok": False, "error": "invalid", "text": "The map has mistakes.", "issues": self.issues})
        reply = super().save(body)
        if reply.status == 200:
            self.doc = copy.deepcopy(self.doc)
            for key, letter, width in (("zones", "m", 4), ("sources", "s", 1)):
                for x in self.doc[key]:
                    if x["id"].startswith("new"):
                        x["id"] = letter + str(self.next[key]).zfill(width)
                        self.next[key] += 1
            reply = Reply(200, {**reply.body, "map": self.doc})
        return reply

    def scan(self):
        self.scanned += 1
        return super().scan()


class Actions(F.FakeActionsApi):
    def __init__(self) -> None:
        super().__init__()
        self.cat = F.example_catalog()
        self.issues, self.checked, self.undone, self.live_patch, self.state_patch = [], [], [], {}, {}

    def state(self) -> dict:
        return {**super().state(), **self.state_patch}

    def live(self) -> dict:
        return {**super().live(), **copy.deepcopy(self.live_patch)}

    def catalog(self, fresh):
        return Reply(200, copy.deepcopy(self.cat))

    def check(self, body):
        self.checked.append(body)
        if self.issues:
            return Reply(200, {"ok": False, "steps": [], "conditions": [], "issues": self.issues, "texts": []})
        return super().check(body)

    def undo(self, adjustment_id):
        self.undone.append(adjustment_id)
        return super().undo(adjustment_id)


class Server:
    def __init__(self, empty: bool = False, port: int = 0) -> None:
        self.map, self.actions, self.room = Map(empty), Actions(), FakeRoomApi()
        self.http = self._http()
        self.page = None
        self.start(port)

    def _http(self) -> EditorHttp:
        return EditorHttp(self.map, self.actions, "0.0.0", room_api=self.room)

    def start(self, port: int = 0) -> None:
        self.page = PageServer(Layer(), port, "127.0.0.1")
        self.page.editor = self.http
        if not self.page.start():
            raise OSError("the port of the test is taken")
        self.url = "http://127.0.0.1:%d/" % self.page.port

    def stop(self) -> None:
        self.page.stop()

    def restart(self) -> None:
        """A new process: a new token, the same data."""
        port = self.page.port
        self.http = self._http()
        self.start(port)

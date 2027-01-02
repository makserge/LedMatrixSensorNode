"""The map's side of the HTTP API (part A). Methods run on page threads: read ``layer.view``, write through ``call``.

Bodies are described in the contract, section 5. A method returns a ``Reply``; ``NotImplementedError`` becomes 501.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Optional

from ..core import heatlog, mapgeom, mapmodel, poseest, remotezone, suggest
from ..core.maptypes import Issue
from .editor_http import Reply, error
from .mapstore import PictureError

log = logging.getLogger("radar_zone_learner.map")

TRIES = 3                                        # a save forced over a change made at the same moment


def _rev(body: dict) -> Optional[int]:
    v = body.get("rev")
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


class MapApi:
    def __init__(self, layer, settings, actions_api, call) -> None:
        self.layer = layer
        self.settings = settings
        self.actions_api = actions_api          # part B: ``check_zones``
        self._one = threading.Lock()            # suggestions are computed one after another
        self._est: dict = {}                    # the last estimates for a map that is not saved: (question, answer) per sensor
        self.call = call                        # ``WorkerCaller``: call(fn, *args) runs fn on the worker and returns its result

    def state(self) -> dict:
        """Part A's keys of ``GET api/state``."""
        v = self.layer.view
        if v is not None:
            return dict(v["state"])
        return {"rev": 0, "map": None, "picture": None, "sources": [], "found": [], "scanning": False, "zones_info": {}, "learned_places": []}

    def live(self) -> dict:
        """Part A's keys of ``GET api/live``."""
        v = self.layer.view
        if v is not None:
            return {**v["live"], "switches": self.layer.switches()}
        return {"rev": 0, "sources": [], "people": [], "zones": [], "activity": [], "adjusted": [], "problems": [], "switches": self.layer.switches()}

    def heat(self, source: str, kind: str) -> Reply:
        heat = self.call(self.layer.heat, source, kind)
        if heat is None:
            return error(404, "unknown_sensor", "There is no such sensor on the map.")
        return Reply(200, {"source": source, "kind": kind, **heat})

    def _heat_days(self) -> list:
        """The days that were collected, the newest first: the files, and the one that runs from the worker."""
        store, now = self.layer.store, self.call(self.layer.heat_today)
        days = [d for d in (store.load_heat(n) for n in (store.heat_days() if store is not None else ()) if now is None or n != now["day"]) if d is not None]
        return sorted(days + ([now] if now is not None else []), key=lambda d: d["day"], reverse=True)

    def heatmap(self, layer: str, days: int, part: str) -> Reply:
        """Map centimetres, unlike ``heat``."""
        have = self._heat_days()
        return Reply(200, {"layer": layer, "part": part, "cell_cm": heatlog.CELL_CM, "days": [d["day"] for d in have], "cells": heatlog.picture(have[:days], layer, part)})

    def heatmap_file(self) -> Reply:
        """Everything that was collected, with the zones as they are now."""
        doc = self._now_doc()
        zones = [{k: z[k] for k in ("id", "name", "poly_cm", "margin_cm")} for z in doc["zones"]] if doc is not None else []
        return Reply(200, {"schema": heatlog.SCHEMA, "zones": zones, "days": self._heat_days()},
                     headers={"Content-Disposition": 'attachment; filename="presence-map-heat.json"'})

    def heatmap_delete(self) -> Reply:
        self.call(self.layer.heat_delete)
        return Reply(200, {"ok": True})

    def picture(self, sha: Optional[str]) -> Reply:
        data = self.layer.store.picture(sha) if self.layer.store is not None else None
        if data is None:
            return error(404, "no_picture", "There is no picture yet.")
        return Reply(200, data, "image/png")

    def put_picture(self, data: bytes) -> Reply:
        try:
            return Reply(200, {"ok": True, **self.layer.store.stage_picture(data)})
        except PictureError as exc:
            return error(422, "bad_picture", str(exc))
        except OSError as exc:
            log.error("the picture could not be stored: %s", exc.__class__.__name__)
            return self._disk()

    @staticmethod
    def _disk() -> Reply:
        return error(500, "not_stored", "This could not be written to the disk; nothing was changed. Is the disk full?")

    @staticmethod
    def _invalid(issues: list) -> Reply:
        bad = [i for i in issues if i.level == "error"]
        text = bad[0].text if len(bad) == 1 else "%s (and %d more)" % (bad[0].text, len(bad) - 1)
        return Reply(422, {"ok": False, "error": "invalid", "text": text, "issues": [i.json() for i in issues]})

    @staticmethod
    def _conflict(doc: Optional[dict]) -> Reply:
        text = "The map was deleted meanwhile." if doc is None else "Somebody else changed the map meanwhile. Load theirs, or save yours over it."
        return Reply(409, {"ok": False, "error": "conflict", "text": text, "rev": doc["rev"] if doc is not None else 0, "map": doc})

    def _now_doc(self) -> Optional[dict]:
        return self.call(lambda: self.layer.doc)

    def save(self, body: dict, apply=None) -> Reply:
        """``mapmodel.validate`` -> ``actions_api.check_zones`` -> ``layer.apply_map`` on the worker. The worker is asked to store the
        document over exactly the one it was validated against: its ids were given on that basis."""
        rev, force = _rev(body), body.get("force") is True
        if rev is None:
            return error(400, "bad_rev", "The request could not be read.")
        for _ in range(TRIES):
            old = self._now_doc()
            if not force and rev != (old["rev"] if old is not None else 0):
                return self._conflict(old)
            doc, issues = mapmodel.validate(body.get("map"), old, self.settings.node_prefix)
            if doc is not None:
                issues += self._check_picture(doc["picture"])
            if any(i.level == "error" for i in issues):
                return self._invalid(issues)
            doc, more = self.actions_api.check_zones(doc, old)
            issues = issues + list(more)
            if doc is None or any(i.level == "error" for i in issues):
                return self._invalid(issues or [Issue("", "invalid", "The actions could not be checked.")])
            try:
                ok, now = self.call(apply, doc, old["rev"]) if apply else self.call(
                    self.layer.apply_map, doc, old["rev"] if old is not None else 0, False, self.layer._clock_ms())
            except OSError as exc:
                log.error("the map could not be stored: %s", exc.__class__.__name__)
                return self._disk()
            if ok:
                return Reply(200, {"ok": True, "rev": now["rev"], "map": now, "issues": [i.json() for i in issues]})
            if not force:
                return self._conflict(now)
        return self._conflict(now)

    def remote_zone(self, payload: bytes) -> None:
        """'Map remote control', on a thread of its own: one zone, checked and stored like a map that is saved on the page."""
        try:
            try:
                got = json.loads(payload)
            except (ValueError, RecursionError):
                got = None
            old = self._now_doc()
            doc = remotezone.change(old, got)
            reply = self.save({"rev": got["rev"], "map": doc}, self.layer.remote_apply)
            if reply.status != 200:
                raise remotezone.Refused(reply.body["text"])
            new = got["zone"] == "new"
            zones = reply.body["map"]["zones"]
            at = len(zones) - 1 if new else next(i for i, z in enumerate(zones) if z["id"] == got["zone"])
            zone = zones[at]
            doubts = [i["text"] for i in reply.body["issues"] if i["path"].startswith("zones/%d/" % at)]       # such as a lamp that is not known
            what = ", ".join(k for k in (*remotezone.ZONE_KEYS, *remotezone.LEAVE_KEYS, "enter", "leave", "night") if k in got)
            self.call(self.layer.remote_done, True, "%s was %s by remote control" % (zone["name"], "added" if new else "changed"), zone["id"],
                      " ".join(["Set: %s." % what, *doubts[:3]]))
        except remotezone.Refused as exc:
            self.call(self.layer.remote_done, False, str(exc), None)
        except Exception:                                    # a thread of its own: nobody else would say it
            log.exception("a remote command for a zone failed")

    def _check_picture(self, pic: dict) -> list:
        size = self.layer.store.picture_size(pic["sha"])
        if size is None:
            return [Issue("picture/sha", "no_picture", "The picture is not stored any more. Choose it again.")]
        if size != (pic["w"], pic["h"]):
            return [Issue("picture/w", "bad_picture", "The size of the picture is not the one that was uploaded. Choose it again.")]
        return []

    def delete(self, body: dict) -> Reply:
        rev = _rev(body)
        if rev is None:
            return error(400, "bad_rev", "The request could not be read.")
        if self.call(self.layer.delete_map, rev, self.layer._clock_ms()):
            return Reply(200, {"ok": True})
        return self._conflict(self._now_doc())

    def scan(self) -> Reply:
        return Reply(202, {"ok": True, "until_ms": self.call(self.layer.scan, self.layer._clock_ms())})

    def switches(self, body: dict) -> Reply:
        """'Map live data' and 'Map remote control', the same as the switches in Home Assistant, and 'Collect heat maps'; any of them."""
        want = {k: body[k] for k in ("live", "control", "heat") if k in body}
        if not want or not all(isinstance(v, bool) for v in want.values()):
            return error(400, "bad_request", "Say on or off.")
        try:
            return Reply(200, {"ok": True, **self.call(lambda: self.layer.set_switches(**want))})
        except OSError as exc:
            log.error("a switch could not be stored: %s", exc.__class__.__name__)
            return self._disk()

    # ------------------------------------------------------------ suggested places
    def suggest(self, body: dict) -> Reply:
        """Places where people stayed, for the map as it is on the page (saved or not; its zones do not matter: the page leaves out what they
        cover). The worker only copies its lists; the work is done here."""
        sent = body.get("map")
        if not isinstance(sent, dict):
            return error(400, "bad_map", "The request could not be read.")
        old = self._now_doc()
        doc, issues = mapmodel.validate({**sent, "zones": []}, old, self.settings.node_prefix)
        if doc is None:
            return self._invalid(issues)
        if not self._one.acquire(timeout=20):
            return error(503, "busy", "The app is busy.")
        try:
            return Reply(200, self._suggest(doc))
        finally:
            self._one.release()

    def _suggest(self, doc: dict) -> dict:
        seen, no = self.call(self.layer.seen, doc["sources"], doc["floor"])
        floor = mapgeom.Floor(doc["floor"]) if doc["floor"] is not None else None
        c = 100.0 / doc["picture"]["px_per_m"]
        evidence, cautions, poses, by_key = [], [], [], {}
        for s, got in zip(doc["sources"], seen):
            pose, status = s["pose"], None
            if got is not None:
                pose, status = self._pose(s, got, floor, doc["floor"])
                by_key[got["key"]] = pose
                evidence.append(suggest.Evidence(got["key"], s["name"], pose, [(d["t0"], d["dur"], d["x"] / 100.0, d["y"] / 100.0) for d in got["stays"]],
                                                 [(d["t"], d["dur"], d["x"] / 100.0, d["y"] / 100.0, d["why"]) for d in got["ghosts"]],
                                                 got["watched"], got["ignore"]))
                if got["stays"]:
                    cautions += self._cautions(s, status)
            poses.append({k: pose[k] for k in ("x_cm", "y_cm", "heading_deg", "mirror")})
        out = suggest.suggest(evidence, floor, (doc["picture"]["w"] * c, doc["picture"]["h"] * c), [[v * c for v in r["box_px"]] for r in doc["rooms"]],
                              no, self.layer.time_model.local)
        gone = []
        for d in reversed(no):
            at = next((mapgeom.to_map(by_key[k], *xy) for k, xy in d["at"].items() if k in by_key), None)
            gone.append({"id": d["id"], "ms": d["ms"], "at_cm": [int(round(v)) for v in at] if at is not None else None})
        return {"ok": True, **out, "cautions": cautions if out["places"] else [], "poses": poses, "refused": gone}

    def _pose(self, s: dict, got: dict, floor, bits) -> tuple:
        """(pose, status of its estimate). For a sensor that is not saved there the direction is looked for as the save will do it."""
        pose = s["pose"]
        if got["status"] is not None or (pose["heading_mode"], pose["mirror_mode"]) == ("hand", "hand"):
            return pose, got["status"]
        hand = pose["mirror"] if pose["mirror_mode"] == "hand" else None
        ask = (pose["x_cm"], pose["y_cm"], pose.get("height_cm"), hand, len(got["walk"]), int(sum(w[2] for w in got["walk"]) // 600), bits and bits["bits_b64"])
        have = self._est.get(got["key"])
        if have is None or have[0] != ask:
            have = self._est[got["key"]] = (ask, poseest.estimate(mapgeom.level(pose, got["walk"]), floor, pose["x_cm"], pose["y_cm"], self.layer._clock_ms(), hand))
        t = poseest.PoseTracker()
        t.update(s["id"], have[1], pose, 0, False)
        return t.in_force(s["id"], pose), have[1].status

    @staticmethod
    def _cautions(s: dict, status: Optional[str]) -> list:
        if s["pose"]["heading_mode"] == "auto" and status not in ("found", "mirror_unclear"):
            return ["The direction of %s is only a guess so far, so these places may really lie somewhere else. Check it under Sensors first." % s["name"]]
        if s["pose"]["mirror_mode"] == "auto" and status != "found":
            return ["Left and right of %s cannot be told apart for sure yet: a place may really lie on its other side." % s["name"]]
        return []

    def not_a_place(self, body: dict) -> Reply:
        at = suggest.clean_at(body.get("at"))
        if at is None:
            return error(400, "bad_place", "The request could not be read.")
        try:
            return Reply(200, {"ok": True, "id": self.call(self.layer.not_a_place, at, self.layer._clock_ms())})
        except OSError as exc:
            log.error("the refused place could not be stored: %s", exc.__class__.__name__)
            return self._disk()

    def offer_again(self, body: dict) -> Reply:
        try:
            if self.call(self.layer.offer_again, body.get("id")):
                return Reply(200, {"ok": True})
        except OSError as exc:
            log.error("the refused place could not be stored: %s", exc.__class__.__name__)
            return self._disk()
        return error(404, "not_found", "This place is not refused any more.")

    def undo_pose(self, adjustment_id: str) -> Reply:
        if self.call(self.layer.undo_pose, adjustment_id, self.layer._clock_ms()):
            return Reply(200, {"ok": True})
        return error(404, "not_found", "This adjustment does not exist any more.")

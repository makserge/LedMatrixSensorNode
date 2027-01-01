"""The map document: structure, limits, ids (part A). Pure. The lists of actions inside a zone are part B's (``actionmodel``)."""
from __future__ import annotations

import copy
import math
import re
import unicodedata
from typing import Optional

from . import maptypes as T
from .mapgeom import Floor, poly_area_m2, poly_is_simple, scale_from_rooms
from .poseest import first_heading

ROOM_ID_RE = re.compile(r"^r[0-9]{1,4}\Z")
SHA_RE = re.compile(r"^[0-9a-f]{8,64}\Z")
PX_PER_M_MIN, PX_PER_M_MAX = 2.0, 2000.0
ROOM_MIN_M, ROOM_MAX_M = 0.3, 100.0
MIN_ZONE_M2 = 0.05
OUTSIDE_CM = 200                     # how far a sensor or a corner may lie outside the picture
RANGE_MIN_CM, RANGE_MAX_CM = 100, 1000
FOV_MIN, FOV_MAX = 10, 360
HEIGHT_MAX_CM = 500
NEW_LEAVE = {"after_s": 120, "after_mode": "auto", "conditions": [], "steps": []}


def empty_doc() -> dict:
    """What the page starts from when there is no map yet (``rev`` 0)."""
    return {"schema": T.MAP_SCHEMA, "rev": 0, "next_zone": 1, "next_source": 1, "picture": None, "rooms": [], "floor": None, "sources": [],
            "zones": []}


def clean_name(v: object) -> str:
    """Without control, format and unpaired characters, stripped and cut."""
    if not isinstance(v, str):
        return ""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in v if unicodedata.category(c) not in ("Cs", "Cf", "Co")
                   or c == "\u200d")
    return " ".join(text.split())[:T.MAX_NAME].strip()


def _num(v: object) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _round(v: float) -> int:
    return int(math.floor(v + 0.5))


class _Check:
    def __init__(self) -> None:
        self.issues: list = []

    def err(self, path: str, code: str, text: str) -> None:
        self.issues.append(T.Issue(path, code, text))

    def warn(self, path: str, code: str, text: str) -> None:
        self.issues.append(T.Issue(path, code, text, "warning"))

    def number(self, d: dict, key: str, path: str, lo: float, hi: float, what: str) -> Optional[float]:
        v = _num(d.get(key))
        if v is None:
            self.err(path + "/" + key, "not_a_number", "%s is missing or not a number." % what)
        elif not lo <= v <= hi:
            self.err(path + "/" + key, "out_of_range", "%s must be between %g and %g." % (what, lo, hi))
        else:
            return v
        return None

    def items(self, doc: dict, key: str, limit: int, what: str) -> list:
        v = doc.get(key, [])
        if not isinstance(v, list):
            self.err(key, "not_a_list", "The list of %s cannot be read." % what)
            return []
        if len(v) > limit:
            self.err(key, "too_many", "There are %d %s; at most %d are possible." % (len(v), what, limit))
            return []
        for i, e in enumerate(v):
            if not isinstance(e, dict):
                self.err("%s/%d" % (key, i), "not_an_object", "An entry in the list of %s cannot be read." % what)
                return []
        return v

    def flag(self, d: dict, key: str, path: str, default: bool) -> bool:
        v = d.get(key, default)
        if not isinstance(v, bool):
            self.err(path + "/" + key, "not_a_flag", "A yes/no value cannot be read.")
            return default
        return v


def _ids(c: _Check, items: list, key: str, regex, make, first: int, limit: int) -> tuple:
    """(final ids, {sent id: final id}, next number). An id that is not known keeps its number: it was given once."""
    nums = [first - 1]
    seen = set()
    for i, e in enumerate(items):
        sid = e.get("id")
        if not isinstance(sid, str) or not (regex.match(sid) or T.NEW_ID_RE.match(sid)):
            c.err("%s/%d/id" % (key, i), "bad_id", "An entry has no valid id.")
        elif sid in seen:
            c.err("%s/%d/id" % (key, i), "same_id", "Two entries have the same id.")
        elif regex.match(sid):
            nums.append(int(sid[1:]))
        seen.add(sid if isinstance(sid, str) else None)
    n = max(nums) + 1
    out, names = [], {}
    for i, e in enumerate(items):
        sid = e.get("id")
        if isinstance(sid, str) and T.NEW_ID_RE.match(sid):
            if n > limit:
                c.err("%s/%d/id" % (key, i), "no_ids_left", "No more entries can be added.")
            names[sid] = make(n)
            n += 1
            out.append(names[sid])
        else:
            sid = sid if isinstance(sid, str) else ""             # an error by now
            names[sid] = sid
            out.append(sid)
    return out, names, n


def _picture(c: _Check, v: object) -> Optional[dict]:
    if v is None:
        c.err("picture", "no_picture", "Choose a picture of the map first.")
        return None
    if not isinstance(v, dict):
        c.err("picture", "not_an_object", "The picture's data cannot be read.")
        return None
    if not isinstance(v.get("sha"), str) or not SHA_RE.match(v["sha"]):
        c.err("picture/sha", "no_picture", "The picture was not uploaded. Choose it again.")
        return None
    w = c.number(v, "w", "picture", 1, T.MAX_PICTURE_SIDE, "The width of the picture")
    h = c.number(v, "h", "picture", 1, T.MAX_PICTURE_SIDE, "The height of the picture")
    ppm = c.number(v, "px_per_m", "picture", PX_PER_M_MIN, PX_PER_M_MAX, "The scale of the map")
    if v.get("scale_from") not in ("rooms", "points", "guess"):
        c.err("picture/scale_from", "bad_value", "The scale of the map cannot be read.")
        return None
    if None in (w, h, ppm):
        return None
    return {"sha": v["sha"], "w": int(w), "h": int(h), "px_per_m": round(ppm, 3), "scale_from": v["scale_from"]}


def _rooms(c: _Check, items: list, old: dict, pic: Optional[dict]) -> list:
    first = 1 + max([0] + [int(r["id"][1:]) for r in old.get("rooms", ())])
    ids, _, _ = _ids(c, items, "rooms", ROOM_ID_RE, lambda n: "r%d" % n, first, 9999)
    out = []
    for i, r in enumerate(items):
        path = "rooms/%d" % i
        box = r.get("box_px")
        nums = [_num(v) for v in box] if isinstance(box, list) and len(box) == 4 else [None]
        if None in nums:
            c.err(path + "/box_px", "bad_box", "The outline of a room cannot be read.")
            continue
        if pic is not None:
            nums = [min(max(v, 0), pic["w"] if k % 2 == 0 else pic["h"]) for k, v in enumerate(nums)]
        x0, y0, x1, y1 = (_round(v) for v in nums)
        if x1 <= x0 or y1 <= y0:
            c.err(path + "/box_px", "bad_box", "The outline of a room is empty.")
            continue
        size = {}
        for key, what in (("w_m", "The width of a room in metres"), ("h_m", "The length of a room in metres")):
            v = None if r.get(key) is None else c.number(r, key, path, ROOM_MIN_M, ROOM_MAX_M, what)
            size[key] = None if v is None else round(v, 2)
        out.append({"id": ids[i], "name": clean_name(r.get("name")) or "Room %d" % (i + 1), "box_px": [x0, y0, x1, y1], **size})
    return out


def _scale(c: _Check, pic: dict, rooms: list, zones: bool) -> None:
    """The scale in force: from the typed sizes when it is said to come from them."""
    got = scale_from_rooms(rooms)
    index = {r["id"]: i for i, r in enumerate(rooms)}
    if pic["scale_from"] == "rooms":
        if got is None:
            c.err("picture/scale_from", "no_scale", "Type the width or the length of at least one room, or measure a distance between two points.")
            return
        if not PX_PER_M_MIN <= got[0] <= PX_PER_M_MAX:
            c.err("picture/px_per_m", "out_of_range", "The sizes of the rooms do not fit the picture. Metres are meant.")
            return
        pic["px_per_m"] = round(got[0], 3)
    elif pic["scale_from"] == "guess" and zones:
        c.err("picture/scale_from", "no_scale", "The scale of the map is only a guess. Type the size of a room or measure a distance before "
                                                "drawing zones.")
    if got is not None:
        for r in rooms:
            for key, side, what in (("w_m", r["box_px"][2] - r["box_px"][0], "width"), ("h_m", r["box_px"][3] - r["box_px"][1], "length")):
                if r[key] and abs(side / r[key] / pic["px_per_m"] - 1.0) > 0.15:
                    c.warn("rooms/%d/%s" % (index[r["id"]], key), "size_disagrees",
                           "%s: %g m does not fit the other sizes; by them this %s is about %.1f m." % (r["name"], r[key], what, side / pic["px_per_m"]))


def _floor(c: _Check, v: object, pic: Optional[dict]) -> Optional[dict]:
    if v is None:
        return None
    ok = isinstance(v, dict) and v.get("cell_cm") == T.FLOOR_CELL_CM and all(
        isinstance(v.get(k), int) and not isinstance(v.get(k), bool) and 1 <= v[k] <= T.MAX_FLOOR_SIDE for k in ("w", "h")) \
        and isinstance(v.get("bits_b64"), str)
    if ok:
        out = {"cell_cm": T.FLOOR_CELL_CM, "w": v["w"], "h": v["h"], "bits_b64": v["bits_b64"]}
        try:
            floor = Floor(out)
        except ValueError:
            ok = False
    if not ok:
        c.err("floor", "bad_floor", "The floor area of the map cannot be read. Choose the picture again.")
        return None
    if not floor.count():
        return None                                       # nothing would ever count as inside
    if pic is not None:
        for k, px in (("w", pic["w"]), ("h", pic["h"])):
            want = px / pic["px_per_m"] * 100.0 / T.FLOOR_CELL_CM
            if abs(out[k] - want) > 3 + 0.03 * want:
                c.warn("floor", "floor_dropped", "The floor area does not fit the size of the map and is not used. Choose the picture again to "
                                                 "check directions by walking.")
                return None
    return out


def _sources(c: _Check, items: list, old: dict, node_prefix: str, size: tuple, floor: Optional[dict]) -> tuple:
    from .sources import registry
    types = registry()
    ids, names, nxt = _ids(c, items, "sources", T.SOURCE_ID_RE, lambda n: "s%d" % n, old.get("next_source", 1), 999)
    out, prefixes, attached = [], {}, None
    for i, s in enumerate(items):
        path = "sources/%d" % i
        n0 = len(c.issues)
        name = clean_name(s.get("name"))
        if not name:
            c.err(path + "/name", "no_name", "Give the sensor a name.")
        if not isinstance(s.get("type"), str) or s["type"] not in types:
            c.err(path + "/type", "unknown_type", "This type of sensor is not known.")
        att = c.flag(s, "attached", path, False)
        if att and attached is not None:
            c.err(path + "/attached", "two_attached", "Only one sensor can be the app's own radar.")
        attached = i if att else attached
        prefix = node_prefix if att else s.get("node_prefix")
        if not isinstance(prefix, str) or not T.NODE_PREFIX_RE.match(prefix.strip("/")):
            c.err(path + "/node_prefix", "bad_prefix", "The topic prefix of the node must be 1 to 64 letters, digits, _ , - or /.")
        else:
            prefix = prefix if att else prefix.strip("/")
            if not att and prefix == node_prefix:
                c.err(path + "/node_prefix", "prefix_used", "The node '%s' is the app's own radar and cannot be added a second time." % prefix)
            elif prefix in prefixes:
                c.err(path + "/node_prefix", "prefix_used", "Two sensors use the node '%s'. Every node needs its own topic prefix." % prefix)
            prefixes[prefix] = i
        rng = c.number({"range_cm": s.get("range_cm", 600)}, "range_cm", path, RANGE_MIN_CM, RANGE_MAX_CM, "The range of the sensor")
        fov = c.number({"fov_deg": s.get("fov_deg", 120)}, "fov_deg", path, FOV_MIN, FOV_MAX, "The viewing angle of the sensor")
        enabled = c.flag(s, "enabled", path, True)
        pose = s.get("pose")
        if not isinstance(pose, dict):
            c.err(path + "/pose", "no_pose", "Place the sensor on the map.")
            continue
        pp = path + "/pose"
        x = c.number(pose, "x_cm", pp, -OUTSIDE_CM, size[0] + OUTSIDE_CM, "The sensor's position on the map")
        y = c.number(pose, "y_cm", pp, -OUTSIDE_CM, size[1] + OUTSIDE_CM, "The sensor's position on the map")
        mirror = c.flag(pose, "mirror", pp, False)
        modes = {}
        for key in ("heading_mode", "mirror_mode"):
            modes[key] = pose.get(key, "auto")
            if modes[key] not in ("auto", "hand"):
                c.err(pp + "/" + key, "bad_value", "The sensor's direction cannot be read.")
        if pose.get("heading_deg") is None and modes["heading_mode"] == "auto" and x is not None and y is not None:
            heading = float(first_heading(x, y, Floor(floor) if floor is not None else None))     # not drawn: towards the open floor
        else:
            heading = c.number(pose, "heading_deg", pp, -3600, 3600, "The sensor's direction")
        more = {}                                        # only what was given: a map without them stays as it was
        if pose.get("height_cm") is not None:
            more["height_cm"] = c.number(pose, "height_cm", pp, 0, HEIGHT_MAX_CM, "The height of the sensor")
        if pose.get("tilt_deg") is not None:
            more["tilt_deg"] = c.number(pose, "tilt_deg", pp, -90, 90, "The tilt of the sensor")
        beam = s.get("beam2")
        if beam is not None and not isinstance(beam, dict):
            c.err(path + "/beam2", "bad_value", "The beam of the second radar cannot be read.")
        elif beam is not None:
            bp = path + "/beam2"
            beam = {"turn_deg": c.number(beam, "turn_deg", bp, -180, 180, "The turn of the second radar"),
                    "range_cm": c.number(beam, "range_cm", bp, RANGE_MIN_CM, RANGE_MAX_CM, "The range of the second radar"),
                    "fov_deg": c.number(beam, "fov_deg", bp, FOV_MIN, FOV_MAX, "The viewing angle of the second radar")}
        if any(e.level == "error" for e in c.issues[n0:]):
            continue
        out.append({"id": ids[i], "type": s["type"], "name": name, "node_prefix": prefix, "attached": att, "enabled": enabled,
                    "pose": {"x_cm": _round(x), "y_cm": _round(y), "heading_deg": _round(heading) % 360, "heading_mode": modes["heading_mode"],
                             "mirror": mirror, "mirror_mode": modes["mirror_mode"], **{k: _round(v) for k, v in more.items()}},
                    "range_cm": _round(rng), "fov_deg": _round(fov), **({"beam2": {k: _round(v) for k, v in beam.items()}} if beam else {})})
    return out, names, nxt


def _poly(c: _Check, v: object, path: str, name: str, size: tuple) -> Optional[list]:
    if not isinstance(v, list) or not all(isinstance(p, list) and len(p) == 2 and _num(p[0]) is not None and _num(p[1]) is not None for p in v):
        c.err(path, "bad_shape", "The outline of '%s' cannot be read." % name)
        return None
    pts = []
    for x, y in v:
        p = [_round(_num(x)), _round(_num(y))]
        if not pts or pts[-1] != p:
            pts.append(p)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) < T.MIN_CORNERS:
        c.err(path, "too_few_corners", "'%s' needs at least %d corners." % (name, T.MIN_CORNERS))
    elif len(pts) > T.MAX_CORNERS:
        c.err(path, "too_many", "'%s' has %d corners; at most %d are possible." % (name, len(pts), T.MAX_CORNERS))
    elif any(not (-OUTSIDE_CM <= x <= size[0] + OUTSIDE_CM and -OUTSIDE_CM <= y <= size[1] + OUTSIDE_CM) for x, y in pts):
        c.err(path, "outside", "'%s' lies outside the map." % name)
    elif not poly_is_simple(pts):
        c.err(path, "crossing", "The outline of '%s' crosses itself. Move a corner." % name)
    elif poly_area_m2(pts) < MIN_ZONE_M2:
        c.err(path, "too_small", "'%s' is too small for a radar." % name)
    else:
        return pts
    return None


def _zones(c: _Check, items: list, old: dict, sids: dict, known: set, size: tuple) -> tuple:
    ids, _, nxt = _ids(c, items, "zones", T.ZONE_ID_RE, lambda n: "m%04d" % n, old.get("next_zone", 1), 9999)
    out, names = [], {}
    for i, z in enumerate(items):
        path = "zones/%d" % i
        name = clean_name(z.get("name"))
        if not name:
            c.err(path + "/name", "no_name", "Give the zone a name.")
        elif name.casefold() in names:
            c.warn(path + "/name", "same_name", "Two zones are called '%s'." % name)
        names[name.casefold()] = i
        poly = _poly(c, z.get("poly_cm"), path + "/poly_cm", name or "The zone", size)
        margin = c.number({"margin_cm": z.get("margin_cm", 25)}, "margin_cm", path, T.MARGIN_MIN_CM, T.MARGIN_MAX_CM, "The margin of the zone")
        src = z.get("sources", "auto")
        if src != "auto":
            if not isinstance(src, list) or not all(isinstance(s, str) for s in src):
                c.err(path + "/sources", "bad_value", "The list of the zone's sensors cannot be read.")
                src = "auto"
            else:
                keep = list(dict.fromkeys(sids.get(s, s) for s in src))
                gone = [s for s in keep if s not in known]
                keep = [s for s in keep if s in known]
                if gone:
                    c.warn(path + "/sources", "unknown_sensor", "'%s' named a sensor that is not on the map any more." % name)
                src = keep or "auto"
        lists = {}
        for key, default in (("enter", {"conditions": [], "steps": []}), ("leave", NEW_LEAVE), ("on_sensor_loss", {"mode": "nothing"})):
            v = z.get(key, default)
            if not isinstance(v, dict):
                c.err(path + "/" + key, "not_an_object", "The actions of '%s' cannot be read." % name)
                v = default
            lists[key] = copy.deepcopy(v)
        if z.get("night") is not None:                       # left out when the zone has no night light
            if not isinstance(z["night"], dict):
                c.err(path + "/night", "not_an_object", "The night light of '%s' cannot be read." % name)
            else:
                lists["night"] = copy.deepcopy(z["night"])
        out.append({"id": ids[i], "name": name, "poly_cm": poly, "count_passers": c.flag(z, "count_passers", path, False),
                    "margin_cm": None if margin is None else _round(margin), "sources": src, **{k: lists[k] for k in
                                                                                           ("on_sensor_loss", "enter", "leave", "night") if k in lists}})
    return out, nxt


def validate(doc: object, old: Optional[dict], node_prefix: str) -> tuple:
    """(clean document or None, [Issue]). Never raises for any JSON value.

    - ``None`` when there is an error; unknown keys are dropped; numbers are rounded to what the contract says;
    - names: control characters removed, stripped, cut to ``MAX_NAME``, not empty (a room without a name gets one);
    - ``new<n>`` ids get the next free id (``next_zone`` / ``next_source`` of the document in force: an id is never used again);
    - the attached source gets ``node_prefix`` from the options; no other source may have that prefix, and no two the same;
    - ``enter``, ``leave.conditions``, ``leave.steps``, ``leave.after_s`` and ``on_sensor_loss`` are copied **as they came** when
      they are JSON of the right outer type; their inside is judged by ``actionmodel.validate_zone``.

    ``rev`` stays the one of ``old``; ``pose.heading_deg`` null (allowed with ``heading_mode`` "auto") becomes ``first_heading``."""
    c = _Check()
    base = old if old is not None else empty_doc()
    if not isinstance(doc, dict):
        c.err("", "not_an_object", "The map cannot be read.")
        return None, c.issues
    if doc.get("schema", T.MAP_SCHEMA) != T.MAP_SCHEMA or isinstance(doc.get("schema"), bool):
        c.err("schema", "schema", "This map was made by another version of the app.")
        return None, c.issues
    try:
        pic = _picture(c, doc.get("picture"))
        rooms = _rooms(c, c.items(doc, "rooms", T.MAX_ROOMS, "rooms"), base, pic)
        zones_in = c.items(doc, "zones", T.MAX_ZONES, "zones")
        if pic is not None:
            _scale(c, pic, rooms, bool(zones_in))
        size = (pic["w"] * 100.0 / pic["px_per_m"], pic["h"] * 100.0 / pic["px_per_m"]) if pic is not None else (1e6, 1e6)
        floor = _floor(c, doc.get("floor"), pic)
        sources, sids, next_source = _sources(c, c.items(doc, "sources", T.MAX_SOURCES, "sensors"), base, node_prefix, size, floor)
        zones, next_zone = _zones(c, zones_in, base, sids, {s["id"] for s in sources}, size)
    except RecursionError:
        c.err("", "too_deep", "The map cannot be read.")
    if any(e.level == "error" for e in c.issues):
        return None, c.issues
    return {"schema": T.MAP_SCHEMA, "rev": base["rev"], "next_zone": next_zone, "next_source": next_source, "picture": pic, "rooms": rooms,
            "floor": floor, "sources": sources, "zones": zones}, c.issues


def shape_only(doc: dict) -> dict:
    """The document without any list of actions, to see whether a save changes more than shapes."""
    return {**doc, "zones": [{k: v for k, v in z.items() if k not in ("enter", "leave", "on_sensor_loss", "night")} for z in doc["zones"]]}

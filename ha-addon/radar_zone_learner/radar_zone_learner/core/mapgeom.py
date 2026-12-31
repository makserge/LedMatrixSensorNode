"""Map geometry (part A). Pure.

The page (part C) has the same two pose transforms in ``editor_assets/geom.js``.

Pose: ``{"x_cm", "y_cm", "heading_deg", "mirror"}``. ``heading_deg`` 0 = the radar looks up on the picture, 90 = to the right, 180 =
down, 270 = to the left. Not mirrored: the radar's +x is at the *left* hand of somebody who stands at the radar and looks where it
looks (that is how the prototype the owner tried draws it; its ``angle`` is ``heading - 180``).

Optional: ``height_cm`` (over the floor) and ``tilt_deg`` (0 = level, 90 = straight down). A radar measures the slanted way to a body, so with a
height the distance *along the floor* is worked out from it. The tilt changes no position, only what the radar can see: the page tells that.
"""
from __future__ import annotations

import base64
import binascii
import math
import statistics
from typing import Optional

from .grids import GridGeom


BODY_CM = 100                        # what a radar sees of a person is mostly the trunk, about this high over the floor


def drop_m(pose: dict) -> float:
    """How far the radar hangs above (or below) the trunk of a person; 0 when the height is not known."""
    h = pose.get("height_cm")
    return 0.0 if h is None else abs(h - BODY_CM) / 100.0


def along_floor(drop: float, y_m: float) -> float:
    """The slanted distance ahead -> the one along the floor. Nearer than the drop is right below the radar."""
    return y_m if not drop or y_m < 0 else math.sqrt(max(0.0, y_m * y_m - drop * drop))


def level(pose: dict, cells: list) -> list:
    """[[x_cm, y_cm, value], ...] of the radar, along the floor."""
    d = drop_m(pose)
    return [[x, 100.0 * along_floor(d, y / 100.0), v] for x, y, v in cells] if d else cells


def to_map(pose: dict, x_m: float, y_m: float) -> tuple:
    """Radar metres -> map centimetres."""
    y_m = along_floor(drop_m(pose), y_m)
    h = math.radians(pose["heading_deg"])
    s, c = math.sin(h), math.cos(h)
    u = -x_m if pose["mirror"] else x_m
    return pose["x_cm"] + 100.0 * (-u * c + y_m * s), pose["y_cm"] + 100.0 * (-u * s - y_m * c)


def to_radar(pose: dict, x_cm: float, y_cm: float) -> tuple:
    """Map centimetres -> radar metres; the inverse of ``to_map``."""
    h = math.radians(pose["heading_deg"])
    s, c = math.sin(h), math.cos(h)
    dx, dy = (x_cm - pose["x_cm"]) / 100.0, (y_cm - pose["y_cm"]) / 100.0
    u = -dx * c - dy * s
    d, y = drop_m(pose), dx * s - dy * c
    return (-u if pose["mirror"] else u), math.hypot(y, d) if d and y >= 0 else y


SCALE_TOLERANCE = 0.15
COVER_SAMPLES = 1500                 # points of a zone tested against a sector
FAR_CM = 60.0                        # ``Floor.distance_cm`` says inf beyond this


def scale_from_rooms(rooms: list) -> Optional[tuple]:
    """(px per metre, [room id + "/w" or "/h" that disagree by more than 15 %]) from the typed sizes: the median of
    ``box side in px / typed metres``; None when nothing is typed."""
    got = []
    for r in rooms:
        x0, y0, x1, y1 = r["box_px"]
        for what, side, size in (("/w", x1 - x0, r.get("w_m")), ("/h", y1 - y0, r.get("h_m"))):
            if size and side > 0:
                got.append((r["id"] + what, side / size))
    if not got:
        return None
    mid = statistics.median(v for _, v in got)
    return mid, [name for name, v in got if abs(v / mid - 1.0) > SCALE_TOLERANCE]


def poly_area_m2(poly_cm: list) -> float:
    s = 0.0
    for (x0, y0), (x1, y1) in zip(poly_cm, poly_cm[1:] + poly_cm[:1]):
        s += x0 * y1 - x1 * y0
    return abs(s) / 2.0 / 10000.0


def _side(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _between(a, b, c) -> bool:
    """``c`` lies on the line a-b: is it within the segment?"""
    return min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= c[1] <= max(a[1], b[1])


def _touch(a, b, c, d) -> bool:
    s1, s2, s3, s4 = _side(a, b, c), _side(a, b, d), _side(c, d, a), _side(c, d, b)
    if ((s1 > 0) != (s2 > 0)) and ((s3 > 0) != (s4 > 0)) and s1 and s2 and s3 and s4:
        return True
    return bool((s1 == 0 and _between(a, b, c)) or (s2 == 0 and _between(a, b, d)) or (s3 == 0 and _between(c, d, a))
                or (s4 == 0 and _between(c, d, b)))


def poly_is_simple(poly_cm: list) -> bool:
    """No edge crosses or touches another, apart from the corner two neighbours share."""
    n = len(poly_cm)
    if n < 3:
        return False
    for i in range(n):
        a, b = poly_cm[i], poly_cm[(i + 1) % n]
        if tuple(a) == tuple(b):
            return False
        c = poly_cm[(i + 2) % n]                         # the next edge must not run back over this one
        if _side(a, b, c) == 0 and (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) < 0:
            return False
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _touch(a, b, poly_cm[j], poly_cm[(j + 1) % n]):
                return False
    return True


def point_in_poly(x: float, y: float, poly: list) -> bool:
    inside = False
    x0, y0 = poly[-1]
    for x1, y1 in poly:
        if (y1 > y) != (y0 > y) and x < (x0 - x1) * (y - y1) / (y0 - y1) + x1:
            inside = not inside
        x0, y0 = x1, y1
    return inside


def outside_by(x: float, y: float, poly: list, margin: float) -> bool:
    """Outside the outline and at least ``margin`` centimetres away from it."""
    if point_in_poly(x, y, poly):
        return False
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        dx, dy = bx - ax, by - ay
        n = dx * dx + dy * dy
        k = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / n)) if n else 0.0
        if math.hypot(x - ax - k * dx, y - ay - k * dy) < margin:
            return False
    return True


def in_sector(pose: dict, range_cm: float, fov_deg: float, x_cm: float, y_cm: float) -> bool:
    x, y = to_radar(pose, x_cm, y_cm)
    return math.hypot(x, y) * 100.0 <= range_cm and abs(math.degrees(math.atan2(x, y))) <= fov_deg / 2.0


def sector_poly(pose: dict, range_cm: float, fov_deg: float) -> list:
    """The covered sector as a map polygon."""
    n = max(4, int(math.ceil(fov_deg / 10.0)))
    r = range_cm / 100.0
    out = [] if fov_deg >= 360 else [to_map(pose, 0.0, 0.0)]
    for k in range(n + (0 if fov_deg >= 360 else 1)):
        a = math.radians(-fov_deg / 2.0 + fov_deg * k / n)
        out.append(to_map(pose, r * math.sin(a), r * math.cos(a)))
    return [[round(x, 1), round(y, 1)] for x, y in out]


def _samples(poly: list, step: float) -> list:
    """The points of a grid inside a polygon, its middle offset from the corner of the bounding box."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    x0, y0 = min(xs), min(ys)
    nx, ny = max(1, int(math.ceil((max(xs) - x0) / step))), max(1, int(math.ceil((max(ys) - y0) / step)))
    dx, dy = (max(xs) - x0) / nx, (max(ys) - y0) / ny
    return [(x, y) for j in range(ny) for i in range(nx)
            for x, y in ((x0 + (i + 0.5) * dx, y0 + (j + 0.5) * dy),) if point_in_poly(x, y, poly)]


def cover_share(poly_cm: list, sector: list) -> float:
    """The share of the zone inside the sector, 0..1."""
    xs, ys = [p[0] for p in poly_cm], [p[1] for p in poly_cm]
    if not sector:
        return 0.0
    box = (max(xs) - min(xs)) * (max(ys) - min(ys))
    pts = _samples(poly_cm, max(2.0, math.sqrt(box / COVER_SAMPLES)))
    if not pts:
        return 0.0
    return sum(1 for x, y in pts if point_in_poly(x, y, sector)) / len(pts)


def zone_cells(poly_cm: list, pose: dict, geom: GridGeom) -> frozenset:
    """The radar grid cells of a map zone: transformed to the radar's frame and rasterised. A cell belongs to the zone when its
    middle does; a zone too small or too narrow for that gets the cells its points fall into."""
    if drop_m(pose):                                     # straight edges on the map are curved for the radar: ask the map for every cell
        out = [j * geom.nx + i for j in range(geom.ny) for i in range(geom.nx)
               if point_in_poly(*to_map(pose, geom.x0 + (i + 0.5) * geom.cell, geom.y0 + (j + 0.5) * geom.cell), poly_cm)]
        if not out:
            pts = (to_radar(pose, x, y) for x, y in _samples(poly_cm, 25.0 * geom.cell))
            out = [c for c in (geom.cell_of(x, y) for x, y in pts) if c >= 0]
        return frozenset(out)
    poly = [to_radar(pose, x, y) for x, y in poly_cm]
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    i0 = max(0, int(math.floor((min(xs) - geom.x0) / geom.cell)))
    i1 = min(geom.nx - 1, int(math.floor((max(xs) - geom.x0) / geom.cell)))
    j0 = max(0, int(math.floor((min(ys) - geom.y0) / geom.cell)))
    j1 = min(geom.ny - 1, int(math.floor((max(ys) - geom.y0) / geom.cell)))
    out = [j * geom.nx + i for j in range(j0, j1 + 1) for i in range(i0, i1 + 1)
           if point_in_poly(geom.x0 + (i + 0.5) * geom.cell, geom.y0 + (j + 0.5) * geom.cell, poly)]
    if not out:
        out = [c for c in (geom.cell_of(x, y) for x, y in _samples(poly, geom.cell / 4.0)) if c >= 0]
    return frozenset(out)


class Floor:
    """The floor mask of the document (``floor``). ValueError when its bits do not fit its size."""

    def __init__(self, floor: dict) -> None:
        self.cell = float(floor["cell_cm"])
        self.w, self.h = floor["w"], floor["h"]
        try:
            self.bits = base64.b64decode(floor["bits_b64"].encode("ascii"), validate=True)
        except (binascii.Error, UnicodeEncodeError) as exc:
            raise ValueError("bad floor bits") from exc
        if len(self.bits) != (self.w * self.h + 7) // 8:
            raise ValueError("wrong number of floor bits")

    def _cell(self, i: int, j: int) -> bool:
        if not (0 <= i < self.w and 0 <= j < self.h):
            return False
        k = j * self.w + i
        return bool(self.bits[k >> 3] >> (k & 7) & 1)

    def count(self) -> int:
        n = sum(bin(b).count("1") for b in self.bits)
        extra = len(self.bits) * 8 - self.w * self.h                 # the bits behind the last cell mean nothing
        return n - (bin(self.bits[-1] >> (8 - extra)).count("1") if extra else 0)

    def at(self, x_cm: float, y_cm: float) -> bool:
        return self._cell(math.floor(x_cm / self.cell), math.floor(y_cm / self.cell))

    def distance_cm(self, x_cm: float, y_cm: float) -> float:
        """To the nearest floor cell; 0 on the floor, inf when it is farther than ``FAR_CM``."""
        if self.at(x_cm, y_cm):
            return 0.0
        c = self.cell
        i0, j0 = math.floor(x_cm / c), math.floor(y_cm / c)
        k = int(math.ceil(FAR_CM / c))
        best = math.inf
        for j in range(j0 - k, j0 + k + 1):
            dy = max(j * c - y_cm, y_cm - (j + 1) * c, 0.0)
            for i in range(i0 - k, i0 + k + 1):
                if self._cell(i, j):
                    best = min(best, math.hypot(max(i * c - x_cm, x_cm - (i + 1) * c, 0.0), dy))
        return best if best <= FAR_CM else math.inf

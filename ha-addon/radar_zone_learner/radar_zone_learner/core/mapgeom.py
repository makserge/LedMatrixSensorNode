"""Map geometry (part A). Pure.

The two pose transforms are complete, because the page (part C) must do exactly the same; the rest are stubs.

Pose: ``{"x_cm", "y_cm", "heading_deg", "mirror"}``. ``heading_deg`` 0 = the radar looks up on the picture, 90 = to the right, 180 =
down, 270 = to the left. Not mirrored: the radar's +x is at the *left* hand of somebody who stands at the radar and looks where it
looks (that is how the prototype the owner tried draws it; its ``angle`` is ``heading - 180``).
"""
from __future__ import annotations

import math
from typing import Optional

from .grids import GridGeom


def to_map(pose: dict, x_m: float, y_m: float) -> tuple:
    """Radar metres -> map centimetres."""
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
    return (-u if pose["mirror"] else u), dx * s - dy * c


def scale_from_rooms(rooms: list) -> Optional[tuple]:
    """(px per metre, [room id + "/w" or "/h" that disagree by more than 15 %]) from the typed sizes: the median of
    ``box side in px / typed metres``; None when nothing is typed."""
    raise NotImplementedError


def poly_area_m2(poly_cm: list) -> float:
    raise NotImplementedError


def poly_is_simple(poly_cm: list) -> bool:
    """No edge crosses another."""
    raise NotImplementedError


def point_in_poly(x: float, y: float, poly: list) -> bool:
    raise NotImplementedError


def sector_poly(pose: dict, range_cm: float, fov_deg: float) -> list:
    """The covered sector as a map polygon."""
    raise NotImplementedError


def cover_share(poly_cm: list, sector: list) -> float:
    """The share of the zone inside the sector, 0..1."""
    raise NotImplementedError


def zone_cells(poly_cm: list, pose: dict, geom: GridGeom) -> frozenset:
    """The radar grid cells of a map zone: transformed to the radar's frame and rasterised."""
    raise NotImplementedError


class Floor:
    """The floor mask of the document (``floor``)."""

    def __init__(self, floor: dict) -> None:
        raise NotImplementedError

    def at(self, x_cm: float, y_cm: float) -> bool:
        raise NotImplementedError

    def distance_cm(self, x_cm: float, y_cm: float) -> float:
        """To the nearest floor cell; 0 on the floor. Used up to 40 cm only."""
        raise NotImplementedError

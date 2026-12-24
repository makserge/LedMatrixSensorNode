"""The heading estimate of the map editor (``core/poseest.py``) on a real learner state. Local use: it reads files and prints numbers,
nothing is written and nothing leaves the PC. Neither the state nor the map belongs in the repository.

    python -I -B replay/pose_check.py --state state.json --map map.json [--source s1] [--x CM --y CM] [--mirror no|yes]
    python -I -B replay/pose_check.py --state state.json --map map.json --scan 50

``--map``: a stored map document, or any JSON object with a ``floor`` as in ``docs/EDITOR_CONTRACT.md``. ``--scan``: the position is not
known: every place within 30 cm of the edge of the floor is tried in steps of that many centimetres and the answers are counted.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # ADDON, so "radar_zone_learner" imports

import argparse  # noqa: E402
import collections  # noqa: E402
import json  # noqa: E402

from radar_zone_learner.core.grids import GridGeom, decode_array  # noqa: E402
from radar_zone_learner.core.mapgeom import Floor  # noqa: E402
from radar_zone_learner.core.params import DEFAULT_PARAMS  # noqa: E402
from radar_zone_learner.core.poseest import estimate  # noqa: E402


def walk_of_state(state: dict) -> list:
    """[[x_cm, y_cm, seconds]] of the learner's walking grid (one sample a second)."""
    geom = GridGeom(DEFAULT_PARAMS)
    grid = decode_array("f", state["grids"]["walk"], geom.nc)
    return [[round(geom.cell_xy(c)[0] * 100), round(geom.cell_xy(c)[1] * 100), float(v)] for c, v in enumerate(grid) if v > 0.05]


def edge_places(floor: Floor, step_cm: int) -> list:
    w, h = int(floor.w * floor.cell), int(floor.h * floor.cell)
    return [(x, y) for y in range(0, h, step_cm) for x in range(0, w, step_cm)
            if floor.distance_cm(x, y) <= 30.0 and any(not floor.at(x + dx, y + dy) for dx, dy in ((30, 0), (-30, 0), (0, 30), (0, -30)))]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state", type=Path, required=True)
    ap.add_argument("--map", type=Path, required=True)
    ap.add_argument("--source", default="s1")
    ap.add_argument("--x", type=float)
    ap.add_argument("--y", type=float)
    ap.add_argument("--mirror", choices=("no", "yes"))
    ap.add_argument("--scan", type=int, metavar="CM")
    a = ap.parse_args(argv)
    walk = walk_of_state(json.loads(a.state.read_text(encoding="utf-8")))
    doc = json.loads(a.map.read_text(encoding="utf-8"))
    floor = Floor(doc["floor"])
    mirror = None if a.mirror is None else a.mirror == "yes"
    print("walking: %d s in %d cells; floor: %.1f m2" % (sum(c[2] for c in walk), len(walk), floor.count() * floor.cell ** 2 / 1e4))
    if a.scan:
        res = [(x, y, estimate(walk, floor, x, y, 0, mirror)) for x, y in edge_places(floor, a.scan)]
        print("%d places: %s" % (len(res), dict(collections.Counter(e.status for _, _, e in res))))
        for x, y, e in sorted(res, key=lambda r: -r[2].share)[:15]:
            print("  at %4d,%4d  %-14s share %.2f next %.2f heading %s mirror %s" % (x, y, e.status, e.share, e.next_share, e.heading_deg, e.mirror))
        return 0
    pose = next((s["pose"] for s in doc.get("sources", []) if s["id"] == a.source), None)
    if pose is None and (a.x is None or a.y is None):
        ap.error("the map has no such sensor: give --x and --y")
    e = estimate(walk, floor, a.x if a.x is not None else pose["x_cm"], a.y if a.y is not None else pose["y_cm"], 0, mirror)
    print(json.dumps(e.json(), indent=1))
    if pose is not None:
        print("drawn: %s" % json.dumps(pose))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

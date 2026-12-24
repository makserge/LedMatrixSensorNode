"""Two simulated nodes on one made-up map (part A of the map editor): the same people, seen by both, each in its own coordinates.

``TwoNodeFlat`` puts an ``InProcBus`` (the real service) between the nodes; ``person`` gives a path in map centimetres to every node as a
``scenarios.Person`` in that node's metres. Used by ``tests/test_at_map.py``; nothing here talks to a real broker."""
from __future__ import annotations

import copy
import math

import common
import scenarios as sc
from inproc import InProcBus
from sim_node import SimNode

NODE_TWO = common.SIM_PREFIX + "_two"
LEFT = {"x_cm": 60, "y_cm": 280, "heading_deg": 90, "heading_mode": "hand", "mirror": False, "mirror_mode": "hand"}
RIGHT = {"x_cm": 640, "y_cm": 280, "heading_deg": 270, "heading_mode": "hand", "mirror": True, "mirror_mode": "hand"}
SOFA = [[200, 150], [400, 150], [400, 280], [200, 280]]


class NoActions:
    """Part B's side of a save."""
    def check_zones(self, doc, old):
        return doc, []


class TwoNodeFlat:
    def __init__(self, seed: int = 1) -> None:
        self.bus = InProcBus(common.SIM_PREFIX)
        self.poses = (LEFT, RIGHT)
        self.nodes = [SimNode(self.bus, p, seed=seed + i) for i, p in enumerate((common.SIM_PREFIX, NODE_TWO))]
        self.api = self.bus.rig.editor.map_api
        self.api.call = lambda fn, *a: fn(*a)                # this thread is the worker
        self.api.actions_api = NoActions()
        self.bus.tickers += [n.step for n in self.nodes]
        for n in self.nodes:
            n.announce()

    def close(self) -> None:
        self.bus.close()

    def save(self, after_s: int = 20) -> int:
        """Uploads the picture and saves a map with both sensors and the zone 'Sofa'; the HTTP status."""
        from tests import editor_fixtures as F
        doc = F.example_map()
        doc["picture"]["sha"] = self.api.put_picture(F.example_png()).body["sha"]
        for s, n, pose in zip(doc["sources"], self.nodes, self.poses):
            s.update(node_prefix=n.prefix, pose=copy.deepcopy(pose))
        zone = dict(doc["zones"][0], id="new1", name="Sofa", poly_cm=SOFA)
        zone["leave"] = dict(zone["leave"], after_s=after_s)
        doc["zones"] = [zone]
        rev = self.bus.rig.layer.doc["rev"] if self.bus.rig.layer.doc else 0
        return self.api.save({"rev": rev, "map": doc}).status

    def play(self, seconds: float, *paths, model: sc.Model = sc.PERFECT) -> None:
        """``paths``: lists of (t s, x cm, y cm)."""
        from radar_zone_learner.core import mapgeom
        for n, pose in zip(self.nodes, self.poses):
            people = [sc.Person([(t, *mapgeom.to_radar(pose, x, y)) for t, x, y in p], model) for p in paths]
            n.set_scenario(sc.Scenario("map", seconds + 1, people))
        self.bus.sleep(seconds)

    def zone(self) -> dict:
        return self.api.live()["zones"][0]

    def states(self, topic: str) -> list:
        """Every ON / OFF ... the app published on a topic of the zone."""
        want = "radar_zones/map/m0001/" + topic
        return [v.decode() if isinstance(v, bytes) else v for t, v, *_ in self.bus.rig.client.published if t == want]


def way(*points, speed: float = 90.0, stay: float = 0.0, start: float = 1.0) -> list:
    out, t = [(start, *points[0])], start
    for a, b in zip(points, points[1:]):
        t += math.dist(a, b) / speed
        out.append((t, *b))
    if stay:
        out.append((t + stay, *points[-1]))
    return out

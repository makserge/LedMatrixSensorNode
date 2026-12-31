"""The map document: what is accepted, what is refused and how ids are given."""
import copy
import json
import random
import unittest

from radar_zone_learner.core.mapmodel import clean_name, empty_doc, shape_only, validate
from tests.editor_fixtures import example_map

NODE = "led_matrix_node"


def codes(issues, level="error"):
    return [(i.path, i.code) for i in issues if i.level == level]


class ModelTest(unittest.TestCase):
    def refused(self, change, path, code, old=None):
        doc = example_map()
        change(doc)
        out, issues = validate(doc, old, NODE)
        self.assertIsNone(out)
        self.assertIn((path, code), codes(issues))
        for i in issues:
            self.assertRegex(i.text, r"^[A-Z'].*\.$")

    def accepted(self, change, old=None):
        doc = example_map()
        change(doc)
        out, issues = validate(doc, old, NODE)
        self.assertEqual(codes(issues), [])
        return out, codes(issues, "warning")

    def test_the_example_comes_back_as_it_is(self):
        doc = example_map()
        self.assertEqual(validate(doc, doc, NODE), (doc, []))

    def test_height_tilt_and_the_second_beam_are_optional_and_kept(self):
        def change(d):
            d["sources"][0]["pose"].update(height_cm=70.4, tilt_deg=45)
            d["sources"][0]["beam2"] = {"turn_deg": 45, "range_cm": 300, "fov_deg": 150}
        out, _ = self.accepted(change)
        self.assertEqual((out["sources"][0]["pose"]["height_cm"], out["sources"][0]["pose"]["tilt_deg"]), (70, 45))
        self.assertEqual(out["sources"][0]["beam2"], {"turn_deg": 45, "range_cm": 300, "fov_deg": 150})
        self.assertNotIn("height_cm", out["sources"][1]["pose"])
        for key, bad in (("height_cm", 900), ("tilt_deg", 120), ("height_cm", "x")):
            doc = example_map()
            doc["sources"][0]["pose"][key] = bad
            got, issues = validate(doc, None, NODE)
            self.assertIsNone(got)
            self.assertTrue(any(i.path == "sources/0/pose/" + key for i in issues), issues)
        doc = example_map()
        doc["sources"][0]["beam2"] = "x"
        self.assertIsNone(validate(doc, None, NODE)[0])

    def test_an_empty_map_is_no_map(self):
        self.assertEqual(codes(validate(empty_doc(), None, NODE)[1]), [("picture", "no_picture")])

    def test_unknown_keys_and_the_servers_numbers_are_not_taken_from_the_page(self):
        def change(d):
            d.update(extra=1, rev=99, next_zone=1)
            d["zones"][0]["evil"] = "x"
        out, _ = self.accepted(change, example_map())
        self.assertEqual(out, example_map())

    def test_new_things_get_ids_that_were_never_used(self):
        old = example_map()
        old["zones"].pop()                               # m0003 was deleted earlier, next_zone stays 4

        def change(d):
            d["zones"].pop()
            d["zones"].append(dict(copy.deepcopy(d["zones"][0]), id="new1", name="Desk", sources=["new7"]))
            d["sources"].append(dict(copy.deepcopy(d["sources"][1]), id="new7", node_prefix="node_three"))
            d["rooms"].append(dict(d["rooms"][1], id="new1"))
        out, _ = self.accepted(change, old)
        self.assertEqual([z["id"] for z in out["zones"]], ["m0001", "m0002", "m0004"])
        self.assertEqual((out["zones"][2]["sources"], out["sources"][2]["id"]), (["s3"], "s3"))
        self.assertEqual((out["next_zone"], out["next_source"], out["rooms"][3]["id"]), (5, 4, "r4"))

    def test_an_id_the_page_kept_from_an_older_map_raises_the_counter(self):
        out, _ = self.accepted(lambda d: d["zones"][0].update(id="m0070"))
        self.assertEqual(out["next_zone"], 71)

    def test_ids(self):
        self.refused(lambda d: d["zones"][1].update(id="m0001"), "zones/1/id", "same_id")
        self.refused(lambda d: d["zones"][1].update(id="z0001"), "zones/1/id", "bad_id")
        self.refused(lambda d: d["zones"][1].update(id=["m0001"]), "zones/1/id", "bad_id")

    def test_names(self):
        self.refused(lambda d: d["zones"][0].update(name=" \u200e\n"), "zones/0/name", "no_name")
        self.assertEqual(clean_name(" So\u202efa\x00  bed \ud800"), "Sofa bed")
        self.assertEqual(clean_name("\u0414\u0438\u0432\u0430\u043d"), "\u0414\u0438\u0432\u0430\u043d")
        self.assertEqual(len(clean_name("x" * 90)), 48)
        self.assertEqual(self.accepted(lambda d: d["zones"][1].update(name="sofa"))[1], [("zones/1/name", "same_name")])

    def test_scale(self):
        out, _ = self.accepted(lambda d: d["picture"].update(px_per_m=77))                 # made again from the rooms
        self.assertEqual(out["picture"]["px_per_m"], 50.0)
        out, warn = self.accepted(lambda d: d["rooms"][2].update(w_m=9.0))
        self.assertEqual(warn, [("rooms/2/w_m", "size_disagrees")])

        def nothing_typed(d):
            for r in d["rooms"]:
                r["w_m"] = r["h_m"] = None
        self.refused(nothing_typed, "picture/scale_from", "no_scale")
        self.refused(lambda d: d["picture"].update(scale_from="guess"), "picture/scale_from", "no_scale")
        out, _ = self.accepted(lambda d: (nothing_typed(d), d["picture"].update(scale_from="points", px_per_m=49.5)))
        self.assertEqual(out["picture"]["px_per_m"], 49.5)

    def test_floor(self):
        self.refused(lambda d: d["floor"].update(bits_b64="AAAA"), "floor", "bad_floor")
        self.assertIsNone(self.accepted(lambda d: d.update(floor=None))[0]["floor"])
        out, warn = self.accepted(lambda d: d["rooms"][0].update(w_m=12.8, h_m=9.6) or d["rooms"][2].update(w_m=None))
        self.assertEqual((out["floor"], warn), (None, [("floor", "floor_dropped")]))        # of another scale: it would hide people

    def test_shapes(self):
        for poly, code in (([[0, 0], [100, 100], [100, 0], [0, 100]], "crossing"), ([[0, 0], [100, 0]], "too_few_corners"),
                           ([[0, 0], [10, 0], [10, 10]], "too_small"), ([[0, 0], [9000, 0], [0, 100]], "outside"),
                           ([[0, 0], [None, 0], [0, 100]], "bad_shape"), ("x", "bad_shape"), ([[i * 10, i * i] for i in range(25)], "too_many")):
            self.refused(lambda d: d["zones"][0].update(poly_cm=poly), "zones/0/poly_cm", code)
        out, _ = self.accepted(lambda d: d["zones"][0].update(poly_cm=[[0, 0], [0.2, 0.3], [200.4, 0], [200, 99.6], [0, 0]]))
        self.assertEqual(out["zones"][0]["poly_cm"], [[0, 0], [200, 0], [200, 100]])

    def test_sources(self):
        self.refused(lambda d: d["sources"][1].update(node_prefix=NODE), "sources/1/node_prefix", "prefix_used")
        self.refused(lambda d: d["sources"].append(dict(d["sources"][1], id="new1")), "sources/2/node_prefix", "prefix_used")
        self.refused(lambda d: d["sources"][1].update(attached=True), "sources/1/attached", "two_attached")
        self.refused(lambda d: d["sources"][1].update(node_prefix="a/+/b"), "sources/1/node_prefix", "bad_prefix")
        self.refused(lambda d: d["sources"][1].update(type="pir"), "sources/1/type", "unknown_type")
        self.refused(lambda d: d["sources"][1].update(pose=None), "sources/1/pose", "no_pose")
        self.refused(lambda d: d["sources"][1]["pose"].update(x_cm=99999), "sources/1/pose/x_cm", "out_of_range")
        self.refused(lambda d: d.update(sources=[d["sources"][1]] * 17), "sources", "too_many")
        out, _ = self.accepted(lambda d: d["sources"][0].update(node_prefix="old_name"))
        self.assertEqual(out["sources"][0]["node_prefix"], NODE)                            # the option decides
        out, _ = self.accepted(lambda d: d["sources"][0]["pose"].update(heading_deg=-90.4))
        self.assertEqual(out["sources"][0]["pose"]["heading_deg"], 270)
        out, _ = self.accepted(lambda d: d["sources"][0]["pose"].update(heading_deg=None))
        self.assertTrue(60 <= out["sources"][0]["pose"]["heading_deg"] <= 130)              # into the room

    def test_a_sensor_deleted_in_the_page_leaves_its_zones(self):
        out, warn = self.accepted(lambda d: d["sources"].pop())
        self.assertEqual((out["zones"][1]["sources"], warn), ("auto", [("zones/1/sources", "unknown_sensor")]))

    def test_the_lists_go_through_untouched_and_are_no_shape(self):
        odd = {"steps": [{"service": "light.turn_on"}], "conditions": "?"}
        out, _ = self.accepted(lambda d: d["zones"][0].update(enter=odd), example_map())
        self.assertEqual(out["zones"][0]["enter"], odd)
        self.assertEqual(shape_only(out), shape_only(example_map()))
        self.refused(lambda d: d["zones"][0].update(leave=[]), "zones/0/leave", "not_an_object")

    def test_no_json_value_raises(self):
        rng = random.Random(5)
        junk = [None, True, -1, 0, 1e308, 10 ** 400, 1.5, "", "x", "new1", "m0001", [], [1], {}, {"id": 1}, [[]], [{}], "\ud800"]

        def spoil(v):
            if rng.random() < 0.004:
                return copy.deepcopy(rng.choice(junk))
            if isinstance(v, dict):
                return {k: spoil(x) for k, x in v.items() if rng.random() > 0.002}
            return [spoil(x) for x in v] if isinstance(v, list) else v
        good = 0
        for _ in range(1500):
            doc = spoil(example_map())
            out, issues = validate(doc, rng.choice([None, example_map()]), NODE)
            self.assertEqual(out is None, bool(codes(issues)))
            if out is not None:
                good += 1
                json.dumps(out, allow_nan=False)
                self.assertEqual(validate(out, out, NODE)[0], out)                          # a stored map is always valid
        self.assertGreater(good, 20)
        for doc in junk:
            self.assertIsNone(validate(doc, None, NODE)[0])


if __name__ == "__main__":
    unittest.main()

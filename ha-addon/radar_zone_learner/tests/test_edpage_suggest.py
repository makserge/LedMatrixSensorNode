"""Suggested zones on the page, in headless Chrome against the made-up server. Skipped without Chrome. ``RZL_SHOTS=<folder>`` keeps pictures."""
import copy
import os
import time
import unittest

from tests import editor_fixtures as F
from tests.test_edpage_browser import DESK, PHONE, PageCase as _PageCase


class SuggestTest(_PageCase):
    def keep(self, name):
        if os.environ.get("RZL_SHOTS"):
            time.sleep(0.3)
            self.p.shot(os.path.join(os.environ["RZL_SHOTS"], name + ".png"))

    def titles(self):
        return self.p.js("[...document.querySelectorAll('[data-sug] h4')].map(e => e.innerText)")

    def outlines(self):
        return self.p.js("document.querySelectorAll('#mapscene .sug').length")

    def add(self, size, name):
        p = self.open(size)
        self.tab("Zones")
        p.see("SUGGESTED ZONES")
        p.until("document.querySelectorAll('[data-sug]').length === 2")                       # the third one is the sofa, which is a zone
        self.assertEqual((self.titles(), self.outlines()), (["Place 1 \u00b7 Living room", "Place 2 \u00b7 Kitchen"], 2))
        p.see("Somebody was seen staying here for about 2.5 h in all, on 5 of 7 days watched.")
        p.see("It is where the learned place \u201cDesk\u201d is.")
        self.fits()
        self.keep("list-" + name)
        self.assertNotIn("Unsaved changes", p.text())
        self.assertEqual(self.srv.map.asked[0]["map"]["zones"], [])
        p.tap(*p.on_map(280, 180))                                                            # its outline on the map
        p.until("document.querySelector('.card.sel')?.dataset.sug === '56_40'")
        self.keep("selected-" + name)
        p.click("Add zone", "[data-sug='56_40']")
        p.until("document.activeElement.className.includes('title')")
        self.assertEqual(p.js("document.querySelector('.inp.title').value"), "Zone 4")
        self.assertEqual((self.outlines(), len(self.srv.map.saved)), (0, 0))                  # while a zone is open there are no others to choose
        self.keep("added-" + name)
        p.type(".inp.title", "Desk corner")
        p.click("\u2039 All zones")
        p.until("document.querySelectorAll('[data-sug]').length === 1")
        self.assertEqual(self.titles(), ["Place 1 \u00b7 Kitchen"])
        p.click("Save")
        z = self.sent()["zones"][-1]
        self.assertEqual((z["name"], z["poly_cm"], z["enter"], z["leave"]["steps"]),
                         ("Desk corner", F.example_suggest()["places"][1]["poly_cm"], {"conditions": [], "steps": []}, []))

    def test_from_a_suggestion_to_the_saved_zone(self):
        self.add(DESK, "desk")

    def test_from_a_suggestion_to_the_saved_zone_phone(self):
        self.add(PHONE, "phone")

    def resize(self, size, name):
        p = self.open(size)
        self.tab("Zones")
        p.until("document.querySelectorAll('[data-sug]').length === 2")
        was = F.example_suggest()["places"][1]["poly_cm"]
        xs, ys = [q[0] for q in was], [q[1] for q in was]
        p.tap(*p.on_map(280, 180))
        p.until("document.querySelectorAll('[data-hit^=\"sugsize:\"]').length === 4")
        p.drag([p.on_map(max(xs) / 2, max(ys) / 2), p.on_map(max(xs) / 2 + 30, max(ys) / 2 + 20)])      # its lower right corner; 1 px = 2 cm
        p.until("[...document.querySelectorAll('[data-sug=\"56_40\"] button')].some(b => b.innerText === 'Reset size')")
        self.keep("resized-" + name)
        self.assertNotIn("Unsaved changes", p.text())
        p.click("Add zone", "[data-sug='56_40']")
        p.until("document.activeElement.className.includes('title')")
        p.click("Save")
        got = self.sent()["zones"][-1]["poly_cm"]
        gx, gy = [q[0] for q in got], [q[1] for q in got]
        self.assertAlmostEqual(min(gx), min(xs), delta=6)                                    # the opposite corner stayed
        self.assertAlmostEqual(min(gy), min(ys), delta=6)
        self.assertAlmostEqual(max(gx), max(xs) + 60, delta=6)
        self.assertAlmostEqual(max(gy), max(ys) + 40, delta=6)

    def test_resized_before_it_is_added(self):
        self.resize(DESK, "desk")

    def test_resized_before_it_is_added_phone(self):
        self.resize(PHONE, "phone")

    def test_a_deleted_zone_is_a_suggestion_again_without_asking(self):
        p = self.open()
        self.sofa()
        p.click("Delete")
        p.until("document.querySelectorAll('[data-sug]').length === 3")
        n = len(self.srv.map.asked)
        p.click("Undo")
        p.until("document.querySelectorAll('[data-sug]').length === 2")
        self.assertEqual(len(self.srv.map.asked), n)

    def test_not_a_place_and_back(self):
        p = self.open()
        self.tab("Zones")
        p.click("Not a place", "[data-sug='59_69']")
        p.until("document.querySelectorAll('[data-sug]').length === 1")
        self.assertEqual(self.srv.map.refused[0]["at"], F.example_suggest()["places"][2]["at"])
        p.click("Undo")
        p.until("document.querySelectorAll('[data-sug]').length === 2")
        self.assertEqual(self.srv.map.refused, [])
        p.click("Not a place", "[data-sug='59_69']")
        p.click("Not a place (1)")
        p.see("Kitchen, refused ")
        self.keep("refused")
        p.click("Suggest again")
        p.until("document.querySelectorAll('[data-sug]').length === 2")
        self.assertNotIn("Unsaved changes", p.text())                                          # it is not part of the map

    def test_too_little_a_guess_and_an_error(self):
        def little(srv):
            srv.map.suggested.update(places=[], left_out=[], text="Not enough data yet: 1 day watched, nobody seen staying. Suggestions need at least 3 days.")
        p = self.open(prepare=little)
        self.tab("Zones")
        p.see("Not enough data yet: 1 day watched")
        self.keep("too-little")
        self.assertEqual(self.outlines(), 0)
        p.close = lambda: None
        p = self.open(prepare=lambda srv: srv.map.suggested.update(cautions=["The direction of <b>X</b> is only a guess so far."]))
        self.tab("Zones")
        p.see("The direction of <b>X</b> is only a guess so far.")                             # a name is text

    def test_it_asks_again_when_a_sensor_moves_and_not_all_the_time(self):
        p = self.open()
        self.tab("Zones")
        p.until("document.querySelectorAll('[data-sug]').length === 2")
        time.sleep(2.5)                                                                        # two readings of the live data
        self.assertEqual(len(self.srv.map.asked), 1)
        self.tab("Sensors")
        p.tap(*p.on_map(24, 140))
        p.until("!!document.querySelector('[data-hit=\"ring:s1\"]')")
        p.drag([p.on_map(24, 140), p.on_map(60, 200)])
        self.tab("Zones")
        p.until("document.querySelectorAll('[data-sug]').length === 2")
        end = time.monotonic() + 5
        while len(self.srv.map.asked) < 2 and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(len(self.srv.map.asked), 2)
        self.assertAlmostEqual(self.srv.map.asked[1]["map"]["sources"][0]["pose"]["x_cm"], 120, delta=6)

    def test_none_while_drawing(self):
        p = self.open()
        self.tab("Zones")
        p.until("document.querySelectorAll('[data-sug]').length === 2")
        p.click("Draw zone")
        p.see("New zone")
        self.assertEqual((self.titles(), self.outlines()), ([], 0))

    def test_the_first_run_shows_them_and_the_direction_that_was_found(self):
        def found(srv):
            srv.map.suggested["poses"][0].update(heading_deg=120)
            real = srv.map.suggest

            def suggest(body):                                                                  # the estimate is made for the spot that was tapped
                r = real(body)
                for s, q in zip(body["map"]["sources"], r.body["poses"]):
                    q.update(x_cm=s["pose"]["x_cm"], y_cm=s["pose"]["y_cm"])
                return r
            srv.map.suggest = suggest
        p = self.open(empty=True, prepare=found)
        p.files("#file", self.shot)
        p.click("Use this area")
        p.type(".side .card:nth-of-type(1) .f:nth-of-type(1) .inp.num", "6,4")
        p.see("Scale: 56 pixels per metre")
        p.click("Next: sensors")
        p.see("Tap the spot on the map where the sensor hangs.")
        p.tap(*p.on_map(50, 185))
        p.click("Next: zones")
        p.until("document.querySelectorAll('[data-sug]').length === 3")
        ray = "(() => { const l = document.querySelector('#mapscene .sensor line'), v = (n) => +l.getAttribute(n); return Math.round(Math.atan2(v('x2') - v('x1'), v('y1') - v('y2')) * 180 / Math.PI); })()"
        self.assertEqual(p.js(ray), 120)
        n = len(self.srv.map.asked)
        time.sleep(1.5)
        self.assertEqual(len(self.srv.map.asked), n)                                             # its own answer is no new question
        self.keep("wizard")
        p.click("Add zone", "[data-sug='59_69']")
        p.click("Save and finish")
        m = copy.deepcopy(self.sent())
        self.assertEqual(([z["poly_cm"] for z in m["zones"]], m["sources"][0]["pose"]["heading_mode"]), ([F.example_suggest()["places"][2]["poly_cm"]], "auto"))


if __name__ == "__main__":
    unittest.main()

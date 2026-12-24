"""The page in headless Chrome against the made-up server, at 1120 px with a mouse and at 390 px with a finger. Skipped without Chrome."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from tests import editor_fixtures as F
from tests.editor_browser import pictures
from tests.editor_browser.chrome import Browser, NoAnswer, find_chrome
from tests.editor_browser.server import Server

CHROME = find_chrome()
DESK, PHONE = (1120, 720, False), (390, 800, True)
SOFA = [[60, 50], [210, 50], [210, 125], [60, 125]]          # picture pixels of the zone in the fixture


@unittest.skipIf(CHROME is None, "Chrome is not installed")
class PageCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.browser = Browser(CHROME)
        cls.addClassCleanup(cls.browser.close)
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.shot, cls.plan, cls.text = (str(Path(tmp.name, n)) for n in ("shot.png", "plan.png", "text.png"))
        Path(cls.shot).write_bytes(pictures.png(*pictures.screenshot()))
        Path(cls.plan).write_bytes(pictures.png(*pictures.grey_plan()))
        Path(cls.text).write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>")

    def open(self, size=DESK, empty=False, prepare=None):
        self.srv = Server(empty)
        self.addCleanup(lambda: self.srv.stop())
        if prepare:
            prepare(self.srv)
        self.p = p = self.browser.page(self.srv.url, *size)
        self.addCleanup(p.close)
        self.size = size
        p.see("Start with a picture" if empty else "Someone has been inside for 12 min")
        return p

    def tearDown(self):
        if getattr(self, "p", None):
            self.assertEqual(self.p.errors(), [])

    def tab(self, name):
        self.p.click(name, ".tabs" if self.size is DESK else ".bottabs")

    def sent(self, n=1):
        for _ in range(100):
            if len(self.srv.map.saved) >= n:
                return self.srv.map.saved[n - 1]["map"]
            time.sleep(0.03)
        self.fail("nothing was saved")

    def fits(self):
        """Nothing is wider than the screen."""
        self.assertLessEqual(self.p.js("document.documentElement.scrollWidth"), self.size[0])
        self.assertLessEqual(self.p.js("(() => { const s = document.querySelector('.side'); return s ? s.scrollWidth - s.clientWidth : 0; })()"), 0)

    def tap_map(self, *points):
        for x, y in points:
            self.p.tap(*self.p.on_map(x, y))

    def sofa(self):
        self.tab("Zones")
        self.p.click_css(".card.pick")
        self.p.until("document.querySelector('.inp.title')?.value === 'Sofa'")


class HandsTest(PageCase):
    def test_a_tab_that_never_answers_is_opened_again(self):
        call, dead = self.browser.call, []

        def once(method, *args, **kw):
            if method == "Runtime.enable" and not dead:
                dead.append(1)
                raise NoAnswer("the browser does not answer")
            return call(method, *args, **kw)
        self.browser.call = once
        self.addCleanup(self.browser.__dict__.pop, "call", None)
        self.open()
        self.assertEqual(dead, [1])

    def test_type_waits_for_a_field_that_is_drawn_anew(self):
        p = self.open()
        p.js("""(() => { const e = document.createElement('input'); e.id = 'late'; e.style.cssText = 'position:fixed;left:0;top:0;z-index:99'; document.body.append(e);
             e.onmousedown = () => { e.onmousedown = null; e.remove(); setTimeout(() => document.body.append(e), 300); }; })()""")
        p.type("#late", "here")
        self.assertEqual(p.js("document.querySelector('#late').value"), "here")


class FirstRunTest(PageCase):
    def run_through(self, size):
        p = self.open(size, empty=True)
        self.fits()
        p.files("#file", self.shot)
        p.see("Found 4 rooms. The cleaning path was painted over.")
        self.fits()
        p.click("Use this area")
        p.see("How big is it?")
        self.assertTrue(p.js("[...document.querySelectorAll('button')].find(b => b.innerText === 'Next: sensors').disabled"))
        p.type(".side .card:nth-of-type(1) .f:nth-of-type(1) .inp.num", "6,4")
        p.type(".side .card:nth-of-type(2) .f:nth-of-type(1) .inp.num", "6.4")
        p.see("from 2 numbers that agree within 1 %")
        p.type(".side .card:nth-of-type(3) .f:nth-of-type(1) .inp.num", "9")
        p.see("the other numbers give 56. Check it, or leave it empty.")
        p.type(".side .card:nth-of-type(3) .f:nth-of-type(1) .inp.num", "")
        self.fits()
        p.click("Next: sensors")
        p.see("Tap the spot on the map where the sensor hangs.")
        self.tap_map((50, 185))
        p.see("This is a first guess")
        self.fits()
        p.click("Next: zones")
        p.click("Draw zone")
        self.tap_map((120, 80), (250, 80), (250, 170), (121, 171))
        p.see("4 corners so far.")
        self.tap_map((120, 80))                                        # the first corner again closes the zone
        p.until("document.activeElement.className.includes('title')")
        p.type(".inp.title", "<b>Couch</b>")
        self.fits()
        self.assertEqual(self.srv.map.saved, [])                       # nothing is saved before the last button
        p.click("Save and finish")
        doc = self.sent()
        self.assertEqual((doc["picture"]["scale_from"], doc["picture"]["px_per_m"], doc["picture"]["sha"]), ("rooms", 56.25, "ba9876543210"))
        self.assertEqual([r["box_px"] for r in doc["rooms"]][:2], [[45, 45, 405, 325], [45, 337, 405, 525]])
        self.assertEqual([(r["w_m"], r["h_m"]) for r in doc["rooms"]], [(6.4, None), (6.4, None), (None, None), (None, None)])
        self.assertEqual((doc["floor"]["w"], doc["floor"]["h"]), (130, 102))
        s, z = doc["sources"][0], doc["zones"][0]
        self.assertEqual((s["attached"], s["node_prefix"], s["pose"]["heading_mode"]), (True, "led_matrix_node", "auto"))
        self.assertAlmostEqual(s["pose"]["x_cm"], 50 / 0.5625, delta=2)
        self.assertIn(s["pose"]["heading_deg"], (75, 90, 105))
        self.assertEqual((z["name"], len(z["poly_cm"]), z["enter"]["steps"], z["leave"]["steps"]), ("<b>Couch</b>", 4, [], []))
        self.assertEqual(z["poly_cm"][3], [z["poly_cm"][0][0], z["poly_cm"][2][1]])       # a corner nearly on the line is on it
        self.assertEqual(self.srv.map.png[:8], b"\x89PNG\r\n\x1a\n")
        p.see("<b>Couch</b>")
        self.assertEqual(p.js("document.querySelectorAll('.side b, svg b').length && [...document.querySelectorAll('b')].some(b => b.innerText === 'Couch')"), False)
        p.until("!document.querySelector('.steps')")
        self.assertEqual(p.js("document.body.innerText.includes('Unsaved')"), False)

    def test_desktop(self):
        self.run_through(DESK)

    def test_phone(self):
        self.run_through(PHONE)

    def test_pictures_that_are_none(self):
        p = self.open(empty=True)
        p.files("#file", self.text)
        p.see("This file is not a PNG, JPEG or WebP picture.")

    def test_a_plan_without_colours_goes_by_two_points(self):
        p = self.open(empty=True)
        p.files("#file", self.plan)
        p.see("No coloured rooms were found")
        p.drag([p.on_map(24, 16), p.on_map(40, 40)])                   # the corner of the frame
        p.click("Use this area")
        p.see("No rooms were found in this picture.")
        p.click("Two points")
        self.tap_map((14, 100), (504, 100))
        p.type(".side .inp.num", "10")
        p.click("Set the scale")
        p.see("from two points")
        p.click("Next: sensors")
        p.click("Cancel")
        p.click("Skip: no sensor now")
        p.click("Save and finish")
        doc = self.sent()
        self.assertIsNone(doc["floor"])
        self.assertEqual((doc["picture"]["scale_from"], doc["rooms"], doc["sources"]), ("points", [], []))
        self.assertAlmostEqual(doc["picture"]["px_per_m"], 49, delta=0.6)

    def test_rooms_drawn_without_a_picture(self):
        p = self.open(PHONE, empty=True)
        p.click("No picture: draw the rooms as rectangles")
        p.drag([p.on_map(100, 100), p.on_map(400, 300)])
        p.drag([p.on_map(400, 100), p.on_map(600, 300)])
        p.click("Use this plan")
        p.see("Scale: 50 pixels per metre")
        p.click("Next: sensors")
        self.tap_map((30, 125))
        p.click("Next: zones")
        p.click("Save and finish")
        doc = self.sent()
        self.assertEqual([(r["w_m"], r["h_m"]) for r in doc["rooms"]], [(6, 4), (4, 4)])
        self.assertEqual(doc["sources"][0]["pose"]["heading_deg"], 90)

    def test_going_back_keeps_what_was_typed_and_placed(self):
        p = self.open(empty=True)
        p.files("#file", self.shot)
        p.click("Use this area")
        p.type(".side .card:nth-of-type(1) .f:nth-of-type(1) .inp.num", "6.4")
        p.click("Next: sensors")
        self.tap_map((50, 185))
        p.see("This is a first guess")
        p.click("Back")
        p.click("Back")
        p.see("Select the area")
        a, b = p.on_map(95, 700), p.on_map(45, 700)
        p.drag([a, b])                                                 # the left edge of the frame 50 px further out
        p.click("Use this area")
        p.see("from 1 number")
        p.click("Next: sensors")
        p.click("Next: zones")
        p.click("Save and finish")
        doc = self.sent()
        self.assertAlmostEqual(doc["rooms"][0]["box_px"][0], 95, delta=2)
        self.assertAlmostEqual(doc["sources"][0]["pose"]["x_cm"], 100 / 0.5625, delta=5)

    SIZE = ".side .card:nth-of-type(%d) .f:nth-of-type(%d) .inp.num"

    def placed(self, size=DESK):
        """Up to step 4: one size, one sensor."""
        p = self.open(size, empty=True)
        p.files("#file", self.shot)
        p.click("Use this area")
        p.type(self.SIZE % (1, 1), "6.4")
        p.click("Next: sensors")
        self.tap_map((50, 185))
        p.see("This is a first guess")
        return p

    def finish(self):
        self.p.click("Next: sensors")
        self.p.click("Next: zones")
        self.p.click("Save and finish")
        return self.sent()

    def test_find_again_and_rotate_drop_nothing(self):
        p = self.placed()
        p.click("Next: zones")
        p.click("Rectangle")
        p.drag([p.on_map(120, 80), p.on_map(250, 170)])
        p.until("document.activeElement.className.includes('title')")
        for _ in range(3):
            p.click("Back")
        p.click("Find again")
        p.see("Found 4 rooms.")
        p.until("![...document.querySelectorAll('button')].some(b => b.innerText === 'Finding the rooms\u2026')")
        p.click("Rotate 90\u00b0")
        p.until("(() => { const v = document.querySelector('.scene').viewBox.baseVal; return v.width > v.height; })()")
        p.click("Use this area")
        p.see("from 1 number")
        doc = self.finish()
        first = next(r for r in doc["rooms"] if r["h_m"] == 6.4)            # the width became the length
        self.assertEqual(sum(v is not None for r in doc["rooms"] for v in (r["w_m"], r["h_m"])), 1)
        self.assertAlmostEqual(first["box_px"][3] - first["box_px"][1], 360, delta=3)
        s, z = doc["sources"][0]["pose"], doc["zones"][0]["poly_cm"]
        self.assertAlmostEqual(s["y_cm"], 50 / 0.5625, delta=4)
        self.assertIn(s["heading_deg"], (165, 180, 195))
        self.assertAlmostEqual(max(y for _, y in z) - min(y for _, y in z), 130 / 0.5625, delta=5)

    def test_a_frame_through_a_room_takes_its_size_along(self):
        p = self.placed()
        p.click("Back")
        p.click("Back")
        p.drag([p.on_map(95, 700), p.on_map(240, 700)])                     # the left edge 100 px into the rooms on the left
        p.click("Use this area")
        p.see("Part of your map is outside the frame")
        p.see("The frame leaves this out: 1 sensor.")
        p.click("Cancel")
        p.see("Select the area")
        p.click("Use this area")
        p.click("Leave it out")
        p.see("Scale: 56 pixels per metre")
        p.click("Next: sensors")
        self.tap_map((10, 185))
        p.click("Next: zones")
        p.click("Save and finish")
        doc = self.sent()
        self.assertAlmostEqual(doc["picture"]["px_per_m"], 56.25, delta=0.4)
        self.assertLess(doc["rooms"][0]["w_m"] or doc["rooms"][1]["w_m"], 5)

    def test_a_reload_in_the_set_up_and_back(self):
        p = self.placed()
        time.sleep(0.6)
        p.go(self.srv.url)
        p.see("Next: zones")
        p.click("Back")
        p.click("Back")
        p.click("Go on with the map you began")
        p.see("from 1 number")
        p.click("Back")
        p.files("#file", self.shot)
        p.click("Use this area")
        p.see("It drops what you placed on the old one: 1 sensor and the sizes you typed.")
        p.click("Cancel")
        p.click("Back")
        p.click("Go on with the map you began")
        doc = self.finish()
        self.assertEqual((len(doc["sources"]), doc["rooms"][0]["w_m"]), (1, 6.4))

    def test_two_sizes_that_contradict_each_other(self):
        p = self.open(empty=True)
        p.files("#file", self.shot)
        p.click("Use this area")
        p.type(self.SIZE % (1, 1), "6.4")
        p.see("Scale: 56 pixels per metre")
        p.type(self.SIZE % (1, 2), "3.5")
        p.see("This gives 56 pixels per metre, another number gives 80.")
        p.see("These numbers do not fit each other")
        self.assertTrue(p.js("[...document.querySelectorAll('button')].find(b => b.innerText === 'Next: sensors').disabled"))
        p.type(self.SIZE % (1, 2), "5")
        p.see("Scale: 56 pixels per metre")
        self.assertIn("\u2248", p.js("[...document.querySelectorAll('svg .dimtext')].map(e => e.textContent).join()"))        # the others follow

    def test_exact_sizes_in_a_drawn_plan(self):
        p = self.open(empty=True)
        p.click("No picture: draw the rooms as rectangles")
        p.drag([p.on_map(100, 100), p.on_map(400, 300)])
        self.tap_map((250, 200))
        p.type(".side .f:nth-of-type(1) .inp.num", "5.43")
        p.click("Use this plan")
        p.see("The sizes come from your drawing.")
        self.assertTrue(p.js("document.querySelector(%r).disabled" % (self.SIZE % (1, 1))))
        p.click("Next: sensors")
        self.tap_map((30, 125))
        p.click("Next: zones")
        p.click("Save and finish")
        doc = self.sent()
        self.assertEqual([(r["w_m"], r["h_m"], r["box_px"]) for r in doc["rooms"]], [(5.43, 4, [25, 25, 297, 225])])

    def boxes(self):
        return self.p.js("[...document.querySelectorAll('rect.room')].map(r => [+r.getAttribute('x'), +r.getAttribute('x') + +r.getAttribute('width')])")

    def off(self, button):
        return self.p.js("[...document.querySelectorAll('button')].find(b => b.innerText === %r).disabled" % button)

    def test_an_exact_size_does_not_grow_under_the_neighbour(self):
        width = ".side .f:nth-of-type(1) .inp.num"
        for size in (DESK, PHONE):
            p = self.open(size, empty=True)
            p.click("No picture: draw the rooms as rectangles")
            p.drag([p.on_map(100, 100), p.on_map(300, 250)])
            p.drag([p.on_map(300, 100), p.on_map(500, 250)])
            self.tap_map((200, 200))
            for typed in ("5", "12", "5.13"):                                  # each from the plan as it was
                p.type(width, typed)
            p.until("document.querySelector('rect.room').getAttribute('width') === '257'")
            self.assertEqual(self.boxes(), [[100, 357], [357, 557]])
            p.type(width, "15")
            p.see("15 m does not fit: it would push Room 2 off the drawing surface of 20 \u00d7 14 m.")
            self.assertEqual(self.boxes(), [[100, 357], [357, 557]])
            self.assertTrue(self.off("Use this plan"))
            p.type(width, "5.13")
            p.until("!document.body.innerText.includes('does not fit')")
            p.click("Use this plan")
            p.see("How big is it?")
            self.assertFalse(self.off("Next: sensors"))

    def test_a_typed_size_past_the_surface_is_told(self):
        width = ".side .f:nth-of-type(1) .inp.num"
        p = self.open(empty=True)
        p.click("No picture: draw the rooms as rectangles")
        p.drag([p.on_map(600, 100), p.on_map(800, 250)])
        self.tap_map((700, 200))
        p.type(width, "9")
        p.see("9 m does not fit: the drawing surface is 20 \u00d7 14 m, and from this room's left edge 8 m are left.")
        p.js("document.activeElement.blur()")
        time.sleep(0.2)
        self.assertEqual(p.js("document.querySelector(%r).value" % width), "9")        # it does not look as if it had been taken
        self.assertTrue(self.off("Use this plan"))
        p.type(width, "0.2")
        p.see("at least 0.5 m")
        p.type(width, "8")
        p.until("!document.querySelector('.side .bad')")
        self.assertEqual(self.boxes(), [[600, 1000]])
        p.type(width, "9")
        p.see("does not fit")
        self.tap_map((300, 500))                                               # another place: what was typed is dropped
        p.until("!document.querySelector('.side .bad')")
        self.assertFalse(self.off("Use this plan"))

    def test_a_refused_picture(self):
        p = self.open(empty=True)
        self.srv.map.refuse_picture = "The cut-out is larger than 4000 x 4000 pixels."
        p.files("#file", self.shot)
        p.click("Use this area")
        p.see("Picture not accepted: The cut-out is larger")
        self.srv.map.refuse_picture = None
        p.click("Use this area")
        p.see("How big is it?")


class ActionsTest(PageCase):
    def form(self, size):
        p = self.open(size)
        self.sofa()
        self.fits()
        p.click("Add action", "[data-list=enter]")
        p.type("[data-field=' service']", "notif pixel")
        p.click_css(".found button")
        p.click("Add", ".sheet")
        p.see("\u201cMessage\u201d is required.")
        self.assertEqual(self.srv.actions.checked, [])
        p.type("[data-field=message]", "Somebody is in {{ zone }}")
        p.type("[data-field=data]", "ttl: 0\ntag: sofa")
        p.click("Add", ".sheet")
        p.until("!document.querySelector('.sheet')")
        p.click("Add action", "[data-list=leave]")
        p.type("[data-field=' service']", "light.turn_on")
        p.click_css(".found button")
        p.type("[data-pick=target] input", "floor")
        p.see("device: everything of it")                                # entities, devices and areas are offered
        p.click_css("[data-pick=target] .found button")
        p.type("[data-field=brightness_pct]", "150")
        p.click("Add", ".sheet")
        p.see("must be a number from 0 to 100")
        p.type("[data-field=brightness_pct]", "15")
        p.click("Show 1 more field")
        p.type("[data-field=transition]", "2,5")
        p.click("Add", ".sheet")
        p.until("!document.querySelector('.sheet')")
        p.click("Add wait", "[data-list=leave]")
        p.type(".sheet input[aria-label=Minutes]", "2")
        p.click("Add", ".sheet")
        p.see("Nothing runs until you save.")
        self.fits()
        p.click("Save")
        z = self.sent()["zones"][0]
        self.assertEqual(z["enter"]["steps"][2], {"action": "notify.mobile_app_pixel", "target": {}, "data": {"message": "Somebody is in {{ zone }}", "data": {"ttl": 0, "tag": "sofa"}}})
        self.assertEqual(z["leave"]["steps"][3:], [{"action": "light.turn_on", "target": {"entity_id": ["light.floor_lamp"]}, "data": {"brightness_pct": 15, "transition": 2.5}}, {"delay_s": 120}])
        self.assertEqual(z["enter"]["steps"][:2], F.example_map()["zones"][0]["enter"]["steps"])
        self.assertEqual(self.srv.map.saved[0]["rev"], 17)
        p.see("Saved.")

    def test_form_desktop(self):
        self.form(DESK)

    def test_form_phone(self):
        self.form(PHONE)

    def yaml(self, size):
        p = self.open(size)
        self.sofa()
        p.click("Add action", "[data-list=enter]")
        p.click("YAML")
        area = "[data-field=' yaml']"
        for text, answer in (("action: light.turn_onn", "Did you mean light.turn_on?"), ("choose:\n  - x", "put it in a script"), ("action: light.turn_on\ndata: {{ x }}", "quotes")):
            p.type(area, text)
            p.click("Add", ".sheet")
            p.see(answer)
        self.assertEqual(self.srv.actions.checked, [])
        p.type(area, "- service: light.turn_on\n  target:\n    entity_id: light.floor_lamp\n  data:\n    brightness_pct: 5\n- delay: \"00:01:30\"\n- action: scene.turn_on\n  target: {entity_id: scene.evening_tv}")
        p.click("Add", ".sheet")
        p.until("!document.querySelector('.sheet')")
        p.see("Wait 1 minute 30 seconds")
        p.click("Save")
        steps = self.sent()["zones"][0]["enter"]["steps"][2:]
        self.assertEqual(steps, [{"action": "light.turn_on", "target": {"entity_id": ["light.floor_lamp"]}, "data": {"brightness_pct": 5}}, {"delay_s": 90},
                                 {"action": "scene.turn_on", "target": {"entity_id": ["scene.evening_tv"]}, "data": {}}])

    def test_yaml_desktop(self):
        self.yaml(DESK)

    def test_yaml_phone(self):
        self.yaml(PHONE)

    def test_form_and_yaml_show_the_same_action(self):
        p = self.open()
        self.sofa()
        p.click_css("[data-step=enter0] .plain")
        p.click("YAML")
        self.assertIn("brightness_pct: 60", p.js("document.querySelector(\"[data-field=' yaml']\").value"))
        p.type("[data-field=' yaml']", "action: light.turn_on\ntarget:\n  area_id: living_room\ndata:\n  brightness_pct: 7\n  effect: rainbow")
        p.click("Form")
        self.assertEqual(p.js("document.querySelector('[data-field=brightness_pct]').value"), "7")
        p.see("area: Living room")
        p.see("Other data (YAML or JSON)")                                  # a field the form does not know is kept
        p.click("Done")
        p.click("Save")
        self.assertEqual(self.sent()["zones"][0]["enter"]["steps"][0], {"action": "light.turn_on", "target": {"area_id": ["living_room"]}, "data": {"brightness_pct": 7, "effect": "rainbow"}})

    def test_the_servers_finding_is_shown_at_the_field(self):
        p = self.open()
        self.sofa()
        self.srv.actions.issues = [{"path": "steps/0/data/brightness_pct", "code": "x", "text": "The server says no.", "level": "error"}]
        p.click_css("[data-step=enter0] .plain")
        p.click("Done")
        p.until("document.querySelector('[data-field=brightness_pct]').closest('.f').innerText.includes('The server says no.')")

    def test_order_remove_and_undo(self):
        p = self.open(PHONE)
        self.sofa()
        p.click("More for Light: Turn on", "[data-list=enter]")
        p.click("Move down", "[data-list=enter]")
        p.until("document.querySelector('[data-step=enter0]').innerText.includes('Scene')")
        p.click("More for Scene: Activate", "[data-list=enter]")
        p.click("Remove", "[data-list=enter]")
        p.until("!document.querySelector('[data-step=enter1]')")
        p.click("Undo", ".toast")
        p.click("Save")
        self.assertEqual([s["action"] for s in self.sent()["zones"][0]["enter"]["steps"]], ["scene.turn_on", "light.turn_on"])

    def test_conditions(self):
        p = self.open(PHONE)
        self.sofa()
        p.click("Change", "[data-list=enter]")
        p.click("Add a state")
        p.click("Done")
        p.see("Choose an entity")
        p.type("[data-pick=cond1] input", "sun")
        p.click_css("[data-pick=cond1] .found button")
        p.choose(".sheet select", "is_not")
        p.type(".sheet input[aria-label=Value]", "above_horizon")
        p.choose(".sheet input[type=time]", "18:30")
        p.click("Done")
        p.see("Only if: between 18:30 and 01:00, and Sun is not above_horizon.")
        p.click("Save")
        self.assertEqual(self.sent()["zones"][0]["enter"]["conditions"], [{"type": "time", "after": "18:30", "before": "01:00"},
                         {"type": "state", "entity_id": "sun.sun", "op": "is_not", "value": "above_horizon"}])

    def test_a_late_focus_does_not_open_the_list_again(self):
        """A busy computer: the timer that puts the cursor into the first field comes after the action was chosen."""
        p = self.open()
        self.sofa()
        p.js("(() => { const s = window.setTimeout; window.setTimeout = (f, ms, ...a) => s(f, ms ? ms : 1500, ...a); })()")
        p.click("Add action", "[data-list=enter]")
        p.type("[data-field=' service']", "light.turn_on")
        p.click_css(".found button")
        p.until("!document.querySelector('.found')")
        time.sleep(1.8)
        self.assertFalse(p.js("!!document.querySelector('.found') || document.activeElement.getAttribute('data-field') === ' service'"))

    def test_escape_does_not_throw_an_action_away(self):
        p = self.open()
        self.sofa()
        p.click("Add action", "[data-list=enter]")
        p.type("[data-field=' service']", "notif pixel")
        p.click_css(".found button")
        p.type("[data-field=message]", "Hello")
        p.key("Escape")
        p.see("Drop what you entered?")
        p.click("Keep editing")
        self.assertEqual(p.js("document.querySelector('[data-field=message]').value"), "Hello")
        p.key("Escape")
        p.click("Drop it")
        p.until("!document.querySelector('.sheet')")
        p.click("Add action", "[data-list=enter]")                          # nothing entered: the list closes first, then the form
        p.until("!!document.querySelector('.found')")
        p.key("Escape")
        p.until("!document.querySelector('.found') && !!document.querySelector('.sheet')")
        p.key("Escape")
        p.until("!document.querySelector('.sheet')")

    def test_test_now_asks_and_saves_first(self):
        p = self.open()
        self.sofa()
        p.click("Test now", "[data-list=leave]")
        p.see("They really run in your home. Waits are skipped.")
        p.click("Cancel")
        self.assertEqual(self.srv.actions.tests, [])
        p.click("Fixed")
        p.click("Save and test", "[data-list=leave]")
        p.click("Save and run")
        p.see("The actions are running.")
        self.assertEqual(self.srv.actions.tests, [{"zone": "m0001", "event": "leave"}])
        self.assertEqual(self.sent()["zones"][0]["leave"]["after_mode"], "fixed")

    def test_without_the_catalogue(self):
        def none(srv):
            srv.actions.cat = {"ok": False, "error": "no_access", "text": "This app has no access."}
            srv.actions.state_patch = {"available": False, "reason": "No access yet. Zones still work as sensors."}
        p = self.open(prepare=none)
        p.see("Actions are off. No access yet.")
        self.sofa()
        p.see("light.turn_on")
        p.click("Add action", "[data-list=enter]")
        p.see("The actions of Home Assistant cannot be read. This app has no access.")
        self.srv.actions.cat = F.example_catalog()
        p.click("Try again")
        p.see("What to do (any action")

    def test_texts_of_home_assistant_are_text(self):
        def evil(srv):
            srv.actions.cat["services"][0]["name"] = "<img src=x onerror=alert(1)>"
            srv.actions.cat["services"][0]["description"] = "<script>window.bad = 1</script>"
            srv.actions.cat["entities"][0]["name"] = "<svg onload=alert(2)>"
        p = self.open(prepare=evil)
        self.sofa()
        p.click_css("[data-step=enter0] .plain")
        p.see("<script>window.bad = 1</script>")
        p.see("<svg onload=alert(2)>")
        self.assertEqual(p.js("document.querySelectorAll('img, #app script').length"), 0)


class ZonesTest(PageCase):
    def test_drag_corners_and_the_zone(self):
        p = self.open()
        self.sofa()
        p.drag([p.on_map(210, 125), p.on_map(260, 180)])
        p.drag([p.on_map(100, 80), p.on_map(130, 80)])
        p.drag([p.on_map(90, 87), p.on_map(80, 100)])                    # the small dot on the left edge: a new corner
        p.click("Save")
        z = self.sent()["zones"][0]["poly_cm"]
        self.assertEqual(len(z), 5)
        for got, want in zip(z[:3], ([180, 100], [480, 100], [580, 360])):
            for a, b in zip(got, want):
                self.assertAlmostEqual(a, b, delta=5)

    def test_finger_lens_long_press_and_pinch(self):
        p = self.open(PHONE)
        self.sofa()
        a, b = p.on_map(210, 125), p.on_map(230, 150)

        def touch(kind, *points):
            p.call("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y, "id": i} for i, (x, y) in enumerate(points)]})
        touch("touchStart", a)
        touch("touchMove", ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
        touch("touchMove", b)
        p.until("!!document.querySelector('.lens use')")
        touch("touchMove", b, (b[0] - 60, b[1]))                          # a second finger: the corner goes back
        touch("touchStart", b, (b[0] - 60, b[1]))
        p.until("!document.querySelector('.lens')")
        touch("touchEnd")
        self.assertNotIn("Unsaved changes", p.text())
        wide = p.js("document.querySelector('.scene').viewBox.baseVal.width")
        x, y = p.on_map(320, 300)
        p.pinch((x - 20, y), (x + 20, y), (x - 60, y), (x + 60, y))
        p.until("document.querySelector('.scene').viewBox.baseVal.width < %r" % (wide / 1.5))
        self.assertNotIn("Unsaved changes", p.text())
        p.click("Zoom out")
        p.click("Zoom out")
        p.click("Zoom out")
        p.click("Zoom out")
        p.drag([p.on_map(210, 125)], hold=0.8)
        p.see("Corner removed.")
        gap = "document.querySelector('.foot').getBoundingClientRect().top - document.querySelector('.toast').getBoundingClientRect().bottom"
        p.until("!!document.querySelector('.foot') && " + gap + " >= 0")          # the message does not lie on the buttons
        p.click("Undo", ".toast")
        p.until("document.querySelectorAll('[data-hit^=corner]').length === 4")
        p.drag([p.on_map(210, 125)], hold=0.8)
        p.see("Unsaved changes")
        p.click("Save")
        self.assertEqual(self.sent()["zones"][0]["poly_cm"], [[120, 100], [420, 100], [120, 250]])

    def test_a_moved_zone_goes_back(self):
        p = self.open()
        self.sofa()
        p.drag([p.on_map(100, 80), p.on_map(130, 90)])
        p.see("Zone moved.")
        p.click("Undo", ".toast")
        p.until("!document.body.innerText.includes('Unsaved changes')")

    def test_a_double_click_is_one_corner(self):
        p = self.open()
        self.tab("Zones")
        p.click("Draw zone")
        for x, y in ((300, 60), (380, 60), (380, 150)):
            self.tap_map((x, y), (x, y))
        p.see("3 corners so far.")
        p.click("Close zone")
        p.click("Save")
        self.assertEqual(len(self.sent()["zones"][3]["poly_cm"]), 3)

    def test_corners_are_not_lost_by_leaving(self):
        p = self.open()
        self.tab("Zones")
        p.click("Draw zone")
        self.tap_map((300, 60), (380, 60), (380, 150))
        self.tab("Live")
        p.see("The outline with 3 corners was dropped.")
        p.click("Undo", ".toast")
        p.see("3 corners so far.")
        time.sleep(0.6)
        p.go(self.srv.url)
        p.see("3 corners so far.")
        p.click("Close zone")
        p.click("Save")
        self.assertEqual(len(self.sent()["zones"]), 4)

    def test_rectangle_more_and_delete_with_undo(self):
        p = self.open()
        self.tab("Zones")
        p.click("Rectangle")
        p.drag([p.on_map(380, 60), p.on_map(300, 150)])                   # any direction
        p.type(".inp.title", "Desk")
        p.type("input[aria-label='Time after leaving']", "1,5")
        p.click("More", ".side")
        p.click_css(".side .tick input")
        p.choose(".side details select", "run_leave")
        p.type("input[aria-label='Minutes without a sensor']", "20")
        p.click("Choose")
        p.click("\u2039 All zones")
        p.see("Desk")
        p.click_css(".card.pick:nth-of-type(2)")
        p.click("Delete")
        p.see("\u201cBed\u201d deleted.")
        p.click("Undo", ".toast")
        p.click("Save")
        zones = self.sent()["zones"]
        self.assertEqual([z["name"] for z in zones], ["Sofa", "Bed", "Kitchen table", "Desk"])
        z = zones[3]
        self.assertEqual((z["id"], z["leave"]["after_s"], z["count_passers"], z["on_sensor_loss"]), ("new1", 90, True, {"mode": "run_leave", "after_min": 20}))
        self.assertEqual(z["sources"], ["s2"])                            # the one that sees it now

    def test_the_unit_stays_while_a_time_is_typed(self):
        p = self.open()
        self.sofa()
        css = "input[aria-label='Time after leaving']"
        p.type(css, "1")
        for c in ".25":
            p.call("Input.insertText", {"text": c})
        p.js("document.activeElement.blur()")
        self.assertEqual(p.js("[document.querySelector(%r).value, document.querySelector('select.unit').value]" % css), ["1.25", "min"])
        p.type(css, "40")
        p.choose("select.unit", "s")
        p.click("Save")
        self.assertEqual(self.sent()["zones"][0]["leave"]["after_s"], 40)

    def test_undo_never_takes_back_a_later_change(self):
        p = self.open()
        self.sofa()
        p.click("Delete")
        p.see("\u201cSofa\u201d deleted.")
        p.click_css(".card.pick")
        p.type(".inp.title", "Big bed")
        p.until("!document.querySelector('.toast')")
        p.click("Save")
        self.assertEqual([z["name"] for z in self.sent()["zones"]], ["Big bed", "Kitchen table"])

    def test_a_crossing_outline_is_not_sent(self):
        p = self.open()
        self.sofa()
        p.drag([p.on_map(210, 125), p.on_map(100, 20)])
        p.see("The outline crosses itself.")
        p.click("Save")
        p.see("Not saved.")
        self.assertEqual(self.srv.map.saved, [])

    def test_a_found_place_is_copied(self):
        p = self.open()
        self.tab("Zones")
        p.click("Copy as zone")
        p.click("Save")
        z = self.sent()["zones"][3]
        self.assertEqual((z["name"], z["poly_cm"], z["enter"]["steps"]), ("Desk", F.example_state()["learned_places"][0]["poly_cm"], []))

    def test_the_page_says_how_to_go_further(self):
        p = self.open()
        self.sofa()
        p.see("binary_sensor.radar_zone_sofa (on = occupied), with a people count. Use it as a trigger in Home Assistant\u2019s own automation editor.")


class SensorsTest(PageCase):
    def test_a_second_sensor_and_its_direction(self):
        p = self.open()
        self.tab("Sensors")
        p.click("Add sensor")
        p.click_css("[data-found=node_three]")
        p.drag([p.on_map(180, 415), p.on_map(180, 340)])                   # down where it hangs, drag to where it looks
        p.click("Mirrored")
        p.click("Save")
        s = self.sent()["sources"][2]
        self.assertEqual((s["id"], s["node_prefix"], s["attached"]), ("new1", "node_three", False))
        self.assertAlmostEqual(s["pose"]["x_cm"], 360, delta=5)
        self.assertIn(s["pose"]["heading_deg"], (359, 0, 1))
        self.assertEqual((s["pose"]["mirror"], s["pose"]["mirror_mode"], s["pose"]["heading_mode"]), (True, "hand", "auto"))
        self.assertEqual([x["pose"] for x in self.srv.map.saved[0]["map"]["sources"][:2]], [x["pose"] for x in F.example_map()["sources"]])

    def test_a_ring_turned_later_is_by_hand(self):
        def auto(srv):
            srv.map.doc["sources"][0]["pose"]["heading_mode"] = "auto"
        p = self.open(prepare=auto)
        self.tab("Sensors")
        p.click("Living room radar")
        ring = p.js("(() => { const c = document.querySelector('[data-hit=\"ring:s1\"]').getBoundingClientRect(); return [c.x + c.width / 2, c.y + c.height / 2]; })()")
        x, y = p.on_map(24, 140)
        p.drag([ring, (x + 5, y + 60)])
        p.click("Save")
        pose = self.sent()["sources"][0]["pose"]
        self.assertEqual(pose["heading_mode"], "hand")
        self.assertTrue(150 < pose["heading_deg"] < 200, pose)

    def test_search_and_a_typed_prefix(self):
        p = self.open(PHONE)
        self.tab("Sensors")
        p.click("Add sensor")
        p.click("Search again")
        p.until("true")
        p.type("input[aria-label='Topic prefix']", "node_two")
        p.see("This sensor is on the map already.")
        p.type("input[aria-label='Topic prefix']", "attic/node 4")
        p.see("Letters, digits")
        p.type("input[aria-label='Topic prefix']", "attic/node4")
        p.click("Place it")
        self.tap_map((400, 400))
        p.see("attic/node4")
        self.assertEqual(self.srv.map.scanned, 1)

    def test_by_hand_and_remove(self):
        p = self.open()
        self.tab("Sensors")
        p.click("Living room radar")
        p.see("Direction found: 90\u00b0, not mirrored.")
        p.type("input[aria-label='Direction in degrees']", "120")
        p.see("You set 120\u00b0 by hand; it stays.")
        p.click("Bedroom radar")
        p.see("Direction not checked yet.")
        p.click("Remove")
        p.click("Save")
        doc = self.sent()
        self.assertEqual([s["id"] for s in doc["sources"]], ["s1"])
        self.assertEqual((doc["sources"][0]["pose"]["heading_deg"], doc["sources"][0]["pose"]["heading_mode"]), (120, "hand"))
        self.assertEqual(doc["zones"][1]["sources"], "auto")

    def test_the_pose_in_force_is_drawn_not_the_drawn_one(self):
        def turned(srv):
            real = srv.map.state
            srv.map.state = lambda: (lambda s: (s["sources"][0]["pose"].update(heading_deg=180), s)[1])(real())
        p = self.open(prepare=turned)
        self.tab("Sensors")
        line = p.js("(() => { const l = document.querySelector('.sensor line'); return ['x1', 'y1', 'x2', 'y2'].map(k => +l.getAttribute(k)); })()")
        self.assertAlmostEqual(line[0], line[2], delta=0.5)
        self.assertGreater(line[3], line[1])
        self.assertNotIn("Unsaved changes", p.text())
        p.click("Living room radar")
        p.click("By hand", ".card.sel")                                     # it does not jump back to what was drawn once
        p.click("Save")
        self.assertEqual(self.sent()["sources"][0]["pose"]["heading_deg"], 180)


class SavingTest(PageCase):
    def change(self, name="Couch"):
        self.sofa()
        self.p.type(".inp.title", name)
        self.p.see("Unsaved changes")

    def test_conflict_save_mine(self):
        p = self.open()
        self.change()
        self.srv.map.doc["rev"] = 19
        p.click("Save")
        p.see("Somebody else changed the zones a moment ago.")
        p.click("Save mine")
        p.see("Saved.")
        self.assertEqual([(b["rev"], b["force"]) for b in self.srv.map.saved], [(17, False), (17, True)])
        self.assertEqual(self.srv.map.doc["zones"][0]["name"], "Couch")

    def test_conflict_reload_theirs(self):
        p = self.open(PHONE)
        self.change()
        self.srv.map.doc["rev"] = 19
        self.srv.map.doc["zones"][0]["name"] = "Theirs"
        p.click("Save")
        p.click("Reload theirs")
        p.until("document.querySelector('.inp.title')?.value === 'Theirs'")
        self.assertNotIn("Unsaved changes", p.text())
        p.type(".inp.title", "Again")
        p.click("Save")
        p.see("Saved.")
        self.assertEqual(self.srv.map.saved[-1]["rev"], 19)

    def lost(self, size):
        p = self.open(size)
        self.change()
        self.srv.stop()
        p.see("Connection to the app lost, trying again; your changes are kept in this browser.")
        p.click("Save")
        p.see("Not saved.")
        self.assertEqual(p.js("document.querySelector('.inp.title').value"), "Couch")
        self.srv.restart()                                                    # with a new token, like a restarted app
        p.until("!document.querySelector('.strip')")
        p.click("Save")
        p.see("Saved.")
        self.assertEqual(self.sent()["zones"][0]["name"], "Couch")

    def test_lost_connection_desktop(self):
        self.lost(DESK)

    def test_lost_connection_phone(self):
        self.lost(PHONE)

    def test_a_reload_keeps_the_changes_and_discard_drops_them(self):
        p = self.open()
        self.change()
        time.sleep(0.6)
        p.go(self.srv.url)
        p.see("Changes you had not saved are back.")
        self.tab("Zones")
        p.see("Couch")
        p.click("Discard")
        p.click("Discard", ".sheet")
        p.see("Sofa")
        self.assertNotIn("Unsaved changes", p.text())
        self.assertEqual(self.srv.map.saved, [])

    def test_the_servers_issues_open_the_zone(self):
        p = self.open()
        self.change()
        p.click("\u2039 All zones")
        self.srv.map.issues = [{"path": "zones/1/enter/steps/0/data/message", "code": "required", "text": "The message is missing.", "level": "error"}]
        p.click("Save")
        p.until("document.querySelector('.inp.title')?.value === 'Bed'")
        p.until("document.querySelector('[data-step=enter0]').innerText.includes('The message is missing.')")
        p.see("Not saved. The map has mistakes.")

    def test_somebody_else_saved_and_nothing_is_changed_here(self):
        p = self.open()
        self.srv.map.doc = json.loads(json.dumps(self.srv.map.doc))
        self.srv.map.doc["rev"] = 18
        self.srv.map.doc["zones"][0]["name"] = "Theirs"
        p.until("[...document.querySelectorAll('.side h4')].some(e => e.innerText === 'Theirs')")

    def test_a_new_scale_moves_nothing_on_the_picture(self):
        p = self.open()
        self.tab("Map")
        first = ".side .card:nth-of-type(%d) .f:nth-of-type(%d) .inp.num"
        p.type(first % (1, 1), "3.2")
        p.type(first % (1, 2), "2.4")
        p.type(first % (3, 1), "3.2")
        p.see("Scale: 100 pixels per metre")
        p.click("Save")
        doc = self.sent()
        self.assertEqual(doc["zones"][0]["poly_cm"], [[60, 50], [210, 50], [210, 125], [60, 125]])
        self.assertEqual((doc["sources"][0]["pose"]["x_cm"], doc["picture"]["px_per_m"]), (24, 100))
        self.assertEqual((doc["floor"]["w"], doc["floor"]["h"]), (64, 44))

    def test_sizes_that_contradict_each_other_are_not_saved(self):
        p = self.open()
        self.tab("Map")
        size = ".side .card:nth-of-type(%d) .f:nth-of-type(%d) .inp.num"
        for card, field, v in ((1, 1, "6.4"), (1, 2, "2"), (2, 1, ""), (2, 2, ""), (3, 1, ""), (3, 2, "")):
            if p.js("!!document.querySelector(%r)" % (size % (card, field))):
                p.type(size % (card, field), v)
        p.see("These numbers do not fit each other")
        self.tab("Zones")                                                      # out of sight
        p.click("Save")
        p.see("The sizes of the rooms contradict each other, so the scale is not known.")
        p.see("Not saved.")
        self.assertEqual(self.srv.map.saved, [])
        p.type(size % (1, 2), "")
        p.until("!document.body.innerText.includes('contradict')")
        p.click("Save")
        self.assertEqual(self.sent()["picture"]["scale_from"], "rooms")

    def test_other_picture_and_back_keeps_unsaved_changes(self):
        p = self.open()
        self.tab("Zones")
        for left in (2, 1, 0):                                                # the picture can be changed only without zones
            p.click_css(".card.pick")
            p.click("Delete")
            p.until("document.querySelectorAll('.card.pick').length === %d" % left)
        self.tab("Sensors")
        p.click("Living room radar")
        p.type(".side .card.sel .f:nth-of-type(1) .inp", "My radar")
        self.tab("Map")
        p.click("Other picture")
        p.files("#file", self.shot)
        p.click("Use this area")
        p.see("It drops what you placed on the old one: 2 sensors and the sizes you typed.")
        p.click("Start again")
        p.see("Type at least one number.")
        p.click("Back")
        p.click("Back")
        p.click("Keep the map as it is")
        self.tab("Sensors")
        p.see("My radar")
        p.click("Save")
        self.assertEqual([s["name"] for s in self.sent()["sources"]], ["My radar", "Bedroom radar"])
        self.assertEqual(self.srv.map.saved[0]["map"]["picture"], F.example_map()["picture"])

    def test_delete_the_map(self):
        p = self.open()
        self.tab("Map")
        p.click("Delete map")
        p.click("Delete map", ".sheet")
        p.see("Start with a picture of your home")
        self.assertIsNone(self.srv.map.doc)


class LiveTest(PageCase):
    def test_nothing_is_changed_by_looking(self):
        for size in (DESK, PHONE):
            p = self.open(size)
            for t in ("Zones", "Sensors", "Map", "Activity", "Live"):
                self.tab(t)
                p.until("document.querySelector('[data-tab=%s]').classList.contains('sel')" % t.lower())
                self.fits()
                self.assertNotIn("Unsaved changes", p.text())
            self.sofa()
            self.fits()
            self.assertNotIn("Unsaved changes", p.text())

    def test_states_and_reasons_follow(self):
        p = self.open()
        p.see("Bedroom radar has been silent for 3 min.")
        p.see("1 of 2 sensors live")
        zones = F.example_live()["zones"]
        zones[0].update(state="held", people=0, left_s=220, why="Nobody is seen now.")
        self.srv.map.live_patch = {"zones": zones, "people": []}
        p.see("held \u00b7 3:40 left")
        p.see("Nobody is seen now.")
        self.assertEqual(p.js("document.querySelectorAll('.person').length"), 0)

    def test_typing_survives_the_reading_every_second(self):
        p = self.open()
        self.sofa()
        p.type(".inp.title", "Long na")
        time.sleep(2.3)
        p.call("Input.insertText", {"text": "me"})
        self.assertEqual(p.js("document.activeElement.value"), "Long name")

    def test_pause_and_undo(self):
        p = self.open(PHONE)
        self.tab("Activity")
        p.click("Pause all actions")
        p.see("All actions are paused.")
        self.assertTrue(self.srv.actions.paused)
        p.click("Resume")
        p.until("!document.body.innerText.includes('All actions are paused.')")
        p.click_css(".log .btn")
        p.see("Undone.")
        self.assertEqual(self.srv.actions.undone, ["d-m0001-3"])


if __name__ == "__main__":
    unittest.main()

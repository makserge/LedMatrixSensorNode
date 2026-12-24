"""0.11.2: the defects of the page, in headless Chrome against the made-up server. Skipped without Chrome."""
import copy
import time
import unittest

from tests.test_edpage_browser import DESK, PHONE, PageCase

FOCUSED = "window.kept && window.kept.isConnected && document.activeElement === window.kept"
LAMP = {"id": "logbook.log", "name": "Log", "domain_name": "Logbook", "description": "", "target": None,
        "fields": [{"key": k, "name": k, "description": "", "required": False, "advanced": False, "example": None, "default": None,
                    "selector": s} for k, s in (("name", {"text": None}), ("message", {"text": None}), ("entity_id", {"entity": None}))]}


class FixesTest(PageCase):
    def other_device(self, change):
        doc = copy.deepcopy(self.srv.map.doc)
        change(doc)
        doc["rev"] += 1
        self.srv.map.doc = doc
        time.sleep(2.5)                                                                # the page reads once a second

    def suggestions(self, size=PHONE, prepare=None):
        p = self.open(size, prepare=prepare)
        self.tab("Zones")
        p.until("document.querySelectorAll('[data-sug]').length === 2")
        return p

    def box(self, poly):
        return max(x for x, _ in poly) - min(x for x, _ in poly), max(y for _, y in poly) - min(y for _, y in poly)

    def test_a_place_made_small_is_not_offered_again_after_it_was_added(self):
        p = self.suggestions(DESK)
        p.tap(*p.on_map(280, 180))
        p.until("document.querySelectorAll('[data-hit^=\"sugsize:\"]').length === 4")
        p.drag([p.on_map(310, 225), p.on_map(283, 203)])
        p.until("[...document.querySelectorAll('button')].some(b => b.innerText === 'Reset size')")
        p.click("Add zone", "[data-sug='56_40']")
        p.until("document.activeElement.className.includes('title')")
        p.click("\u2039 All zones")
        p.until("document.querySelectorAll('[data-sug]').length === 1")
        p.js("location.reload()")                                                       # the unsaved zone comes back, and this with it
        p.see("Changes you had not saved are back.")
        self.tab("Zones")
        p.see("SUGGESTED ZONES")
        p.until("document.querySelectorAll('[data-sug]').length === 1")

    def test_a_small_place_can_be_moved_with_a_finger(self):
        def small(srv):
            srv.map.suggested["places"][1]["poly_cm"] = [[500, 350], [580, 350], [580, 410], [500, 410]]
        p = self.suggestions(prepare=small)
        p.tap(*p.on_map(270, 190))
        p.until("document.querySelectorAll('[data-hit^=\"sugsize:\"]').length === 4")
        p.drag([p.on_map(270, 190), p.on_map(310, 220)])
        p.until("[...document.querySelectorAll('button')].some(b => b.innerText === 'Reset size')")
        p.click("Add zone", "[data-sug='56_40']")
        p.until("document.activeElement.className.includes('title')")
        p.click("Save")
        got = self.sent()["zones"][-1]["poly_cm"]
        for have, want in zip(self.box(got), (80, 60)):
            self.assertAlmostEqual(have, want, delta=2)
        self.assertGreater(min(x for x, _ in got), 550)

    def test_a_swipe_over_a_place_that_is_not_chosen_does_not_move_it(self):
        p = self.suggestions()
        p.drag([p.on_map(280, 200), p.on_map(250, 210)])
        time.sleep(0.3)
        self.assertEqual(p.js("[document.querySelectorAll('.card.sel').length, [...document.querySelectorAll('button')].filter(b => b.innerText === 'Reset size').length]"), [0, 0])

    def open_step(self, size, ev, i):
        p = self.open(size)
        self.sofa()
        p.until("!!document.querySelector('[data-list]') || [...document.querySelectorAll('button')].some(b => b.innerText === 'Advanced')")
        if not p.js("!!document.querySelector('[data-list]')"):
            p.click("Advanced")
        self.press_step(p, "%s%d" % (ev, i))
        p.until("!!document.querySelector('.sheet')")
        return p

    def press_step(self, p, key):
        p.until("document.querySelector('[data-step=enter0] b')?.innerText.includes(':')")     # the catalog is there: nothing moves any more
        time.sleep(0.5)
        p.click_css("[data-step='%s'] .plain" % key)

    def delete_sofa(self, doc):
        doc["zones"] = [z for z in doc["zones"] if z["id"] != "m0001"]

    def test_a_zone_deleted_elsewhere_under_an_open_form(self):
        p = self.open_step(DESK, "enter", 0)
        self.other_device(self.delete_sofa)
        self.assertEqual(p.errors(), [])
        p.click("Cancel", ".sheet")
        p.until("!document.querySelector('.sheet') && !document.body.innerText.includes('Sofa')")

    def test_done_does_not_land_on_a_step_another_device_added(self):
        p = self.open_step(DESK, "leave", 1)                                            # the wait of ten minutes
        self.other_device(lambda d: d["zones"][0]["leave"]["steps"].insert(0, {"delay_s": 5}))
        p.type(".sheet .f:nth-of-type(2) .inp", "12")                                       # minutes
        p.click("Done", ".sheet")
        p.see("Somebody else saved the map meanwhile.")
        p.click("Save")
        p.see("Somebody else changed the zones a moment ago.")
        self.assertEqual([s.get("action", s.get("delay_s")) for s in self.sent()["zones"][0]["leave"]["steps"]],
                         ["light.turn_off", 720, "media_player.turn_off"])

    def test_the_lost_connection_strip_keeps_the_field(self):
        p = self.open(PHONE)
        self.sofa()
        p.js("(() => { window.kept = document.querySelector('.inp.title'); window.kept.focus(); window.real = fetch;"
             " window.fetch = (u, o) => String(u).includes('api/live') ? Promise.reject(new TypeError('down')) : window.real(u, o); })()")
        p.until("!!document.querySelector('.strip')")
        self.assertTrue(p.js(FOCUSED))
        p.js("window.fetch = window.real")
        p.until("!document.querySelector('.strip')")
        self.assertTrue(p.js(FOCUSED))

    def test_a_change_of_the_sensor_status_keeps_the_field(self):
        p = self.open(PHONE)
        self.tab("Sensors")
        p.click("Living room radar", ".side")
        p.until("!!document.querySelector('.side .card.sel input[type=text]')")
        p.js("(() => { window.kept = document.querySelector('.side .card.sel input[type=text]'); window.kept.focus(); })()")
        base = self.srv.map.live()["sources"]
        for why in ("It is warming up.", ""):
            self.srv.map.live_patch = {"sources": [dict(base[0], why=why), base[1]]}
            p.until("document.querySelector('.side .card.sel').innerText.includes('warming up') === %s" % ("true" if why else "false"))
            self.assertTrue(p.js(FOCUSED), why)

    def test_an_action_without_a_target_keeps_its_entity(self):
        def log(srv):
            srv.actions.cat["services"].append(LAMP)
            srv.map.doc["zones"][0]["enter"]["steps"] = [{"action": "logbook.log", "target": {"entity_id": ["light.floor_lamp"]},
                                                           "data": {"name": "n", "message": "m"}}]
        p = self.open(DESK, prepare=log)
        self.sofa()
        if not p.js("!!document.querySelector('[data-list]')"):
            p.click("Advanced")
        self.press_step(p, "enter0")
        p.until("!!document.querySelector('.sheet [data-field=message]')")
        p.click("Done", ".sheet")
        p.until("!document.querySelector('.sheet')")
        step = self.srv.actions.checked[-1]["steps"][0]
        self.assertEqual(step["data"].get("entity_id"), ["light.floor_lamp"], step)


if __name__ == "__main__":
    unittest.main()

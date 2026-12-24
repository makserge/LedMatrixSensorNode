"""The editor from the first picture to a light that goes on, in headless Chrome against the whole app: the real service, storage, fusion,
action runner and API client, with a fake broker, two simulated boards and a made-up Home Assistant. Skipped without Chrome.

``RZL_SHOTS=<folder>`` keeps a picture of every stage. Everything shown is made up."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from tests.editor_browser import pictures
from tests.editor_browser.chrome import Browser, find_chrome
from tests.fake_supervisor import TOKEN, FakeSupervisor
from tests.fakes import FakeClock
from tests.test_edmap_flat import walk

CHROME = find_chrome()
DESK, PHONE = (1120, 760, False), (390, 800, True)
LEFT = (50, 185)                                       # where the radars hang, in pixels of the cut-out
RIGHT = (400, 185)
K = 100 / 56.25                                        # centimetres of one pixel, from the typed size
SOFA = ((150, 80), (300, 80), (300, 200), (150, 200))
SEAT = (225 * K, 140 * K)
DOOR = (120 * K, 300 * K)


@unittest.skipIf(CHROME is None, "Chrome is not installed")
class EndToEndTest(unittest.TestCase):
    def setUp(self):
        from tests.editor_browser.app import App
        self.App = App
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data, self.share = Path(tmp.name, "data"), Path(tmp.name, "share")
        self.data.mkdir()
        self.share.mkdir()
        self.shot = str(Path(tmp.name, "shot.png"))
        Path(self.shot).write_bytes(pictures.png(*pictures.screenshot()))
        self.sup = FakeSupervisor()
        self.addCleanup(self.sup.close)
        self.clock = FakeClock(wall_ms=1_767_571_200_000 + 18 * 3600 * 1000)
        self.app = App(self.data, self.share, self.clock, self.sup)
        self.addCleanup(lambda: self.app.stop())
        self.browser = Browser(CHROME)
        self.addCleanup(self.browser.close)
        self.pages, self.n = [], 0

    def open(self, size=DESK):
        p = self.browser.page(self.app.url, *size)
        self.pages.append(p)
        return p

    def keep(self, p, name):
        folder = os.environ.get("RZL_SHOTS")
        if folder:
            self.n += 1
            time.sleep(0.3)
            p.shot(str(Path(folder, "%02d-%s.png" % (self.n, name))))

    def wait(self, what, fn, secs=30):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if self.app.error is not None:
                raise self.app.error
            got = fn()
            if got:
                return got
            time.sleep(0.05)
        self.fail("not seen in %d s: %s; %s" % (secs, what, json.dumps(self.app.layer.view["live"], default=str)[:3000]))

    def calls(self, name):
        return [c[1] for c in self.sup.calls if c[0] == name]

    def stored(self):
        return json.loads((self.data / "map" / "map.json").read_text())

    def save(self, p):
        rev = self.stored()["rev"]
        p.click("Save")
        self.wait("the save", lambda: self.stored()["rev"] == rev + 1)
        p.until("!document.body.innerText.includes('Unsaved changes')")

    def tab(self, p, name):
        p.click(name, ".tabs" if not p.touch else ".bottabs")

    def test_from_the_picture_to_the_light(self):
        app = self.app
        app.node("led_matrix_node", {"x_cm": LEFT[0] * K, "y_cm": LEFT[1] * K, "heading_deg": 90, "mirror": False})
        app.node("node_two", {"x_cm": RIGHT[0] * K, "y_cm": RIGHT[1] * K, "heading_deg": 270, "mirror": True})
        p = self.open()
        try:
            for stage in (self.first_run, self.second_sensor, self.actions, self.live, self.silence, self.leaving, self.more_of_home_assistant,
                          self.two_people_edit, self.restart):
                stage(p)
            self.phone()
        except AssertionError:
            self.keep(p, "failed")
            raise
        for q in self.pages:
            self.assertEqual(q.errors(), [])
        self.assertEqual((self.app.svc.shell_errors, self.app.svc.core_errors, self.app.svc.learner.tap_errors), (0, 0, 0))
        for f in self.data.rglob("*"):
            if f.is_file():
                self.assertNotIn(TOKEN.encode(), f.read_bytes(), f.name)

    def zone(self, p):
        """The zone's own panel; the tab opens on it when it was the last one looked at."""
        self.tab(p, "Zones")
        if not p.until("document.querySelector('.inp.title') ? 'open' : document.querySelector('.card.pick') && 'list'") == "open":
            p.click_css(".card.pick")

    def first_run(self, p):
        p.see("Start with a picture")
        self.keep(p, "first-start")
        p.files("#file", self.shot)
        p.see("Found 4 rooms. The cleaning path was painted over.")
        self.keep(p, "area-found")
        p.click("Use this area")
        p.type(".side .card:nth-of-type(1) .f:nth-of-type(1) .inp.num", "6,4")
        p.see("Scale: 56 pixels per metre")
        self.keep(p, "sizes")
        p.click("Next: sensors")
        p.see("Tap the spot on the map where the sensor hangs.")
        p.drag([p.on_map(*LEFT), p.on_map(LEFT[0] + 120, LEFT[1])])
        self.keep(p, "sensor-placed")
        p.click("Next: zones")
        p.click("Draw zone")
        for at in SOFA + SOFA[:1]:
            p.tap(*p.on_map(*at))
        p.until("document.activeElement.className.includes('title')")
        p.type(".inp.title", "Sofa")
        self.keep(p, "zone-drawn")
        self.assertFalse((self.data / "map" / "map.json").exists())
        p.click("Save and finish")
        p.until("!document.querySelector('.steps')")
        doc = self.stored()
        self.assertEqual((doc["rev"], doc["sources"][0]["attached"], doc["zones"][0]["id"], doc["zones"][0]["name"]), (1, True, "m0001", "Sofa"))
        self.assertEqual((doc["zones"][0]["enter"]["steps"], doc["zones"][0]["leave"]["steps"]), ([], []))        # nothing is preselected

    def second_sensor(self, p):
        self.tab(p, "Sensors")
        p.click("Add sensor")
        p.click("Search again")
        p.click_css("[data-found=node_two]")
        p.drag([p.on_map(*RIGHT), p.on_map(RIGHT[0] - 120, RIGHT[1])])
        p.click("Mirrored")
        self.save(p)
        doc = self.stored()
        self.assertEqual([(s["id"], s["node_prefix"], s["attached"], s["pose"]["mirror"]) for s in doc["sources"]],
                         [("s1", "led_matrix_node", True, False), ("s2", "node_two", False, True)])
        self.wait("both live", lambda: [s["state"] for s in self.app.layer.view["live"]["sources"]] == ["live", "live"])
        self.keep(p, "two-sensors")

    def actions(self, p):
        self.zone(p)
        p.click("Advanced: any action, order, waits, conditions")
        p.click("Add action", "[data-list=enter]")
        p.type("[data-field=' service']", "light.turn_on")
        p.click_css(".found button")
        p.type("[data-pick=target] input", "Floor")
        p.click_css("[data-pick=target] .found button")
        p.type("[data-field=brightness_pct]", "40")
        time.sleep(0.3)
        self.assertEqual(p.js("document.activeElement.getAttribute('data-field')"), "brightness_pct")       # nothing took the focus away
        self.keep(p, "action-form")
        p.click("Add", ".sheet")
        p.until("!document.querySelector('.sheet')")
        p.click("Add action", "[data-list=enter]")
        p.click("YAML")
        p.type("[data-field=' yaml']", "action: homeassistant.restart")
        p.click("Add", ".sheet")
        p.see("can stop or change the system itself")
        self.keep(p, "action-refused")
        p.type("[data-field=' yaml']", "- action: notify.phone\n  data:\n    message: \"{{ zone }}: {{ people }}\"\n- delay: 5\n- action: scene.turn_on\n  target:\n    entity_id: scene.tv")
        self.keep(p, "action-yaml")
        p.click("Add", ".sheet")
        p.until("!document.querySelector('.sheet')")
        p.click("Add action", "[data-list=leave]")
        p.type("[data-field=' service']", "light.turn_off")
        p.click_css(".found button")
        p.type("[data-pick=target] input", "Floor")
        p.click_css("[data-pick=target] .found button")
        p.click("Add", ".sheet")
        p.until("!document.querySelector('.sheet')")
        p.choose("select.unit", "s")
        p.type("input[aria-label='Time after leaving']", "20")
        p.click("Add a condition", "[data-list=enter]")
        p.click("Add a state")
        p.type("[data-pick=cond0] input", "sun")
        p.click_css("[data-pick=cond0] .found button")
        p.type(".sheet input[aria-label=Value]", "below_horizon")
        p.click("Done")
        self.keep(p, "zone-with-actions")
        self.assertEqual(self.sup.calls, [])
        self.save(p)
        z = self.stored()["zones"][0]
        self.assertEqual([s.get("action", s.get("delay_s")) for s in z["enter"]["steps"]], ["light.turn_on", "notify.phone", 5, "scene.turn_on"])
        self.assertEqual(z["leave"]["after_s"], 20)
        time.sleep(0.5)
        self.assertEqual(self.sup.calls, [])                                  # saving runs nothing

    def live(self, p):
        self.tab(p, "Live")
        self.wait("free", lambda: self.app.layer.view["live"]["zones"][0]["state"] == "free")
        self.app.enter(walk(DOOR, SEAT, stay=100_000))
        p.see("Someone has been inside for")
        self.wait("the scene", lambda: self.calls("scene.turn_on"))
        self.assertEqual(self.calls("light.turn_on"), [{"entity_id": ["light.lamp"], "brightness_pct": 40}])
        self.assertEqual(self.calls("notify.phone"), [{"message": "Sofa: 1"}])
        self.assertEqual(self.app.said("radar_zones/map/m0001/people")[-1], "1")           # two radars, one person
        p.until("document.querySelectorAll('.person.glow').length === 1")
        p.see("seen by")
        self.keep(p, "live-occupied")

    def silence(self, p):
        self.app.nodes[0].on = False
        self.wait("silence", lambda: self.app.layer.view["live"]["sources"][0]["state"] == "silent")
        p.see("went silent")
        self.wait("a problem", lambda: self.app.layer.view["live"]["problems"])
        z = self.app.layer.view["live"]["zones"][0]
        self.assertEqual((z["state"], z["sources"]), ("occupied", ["s2"]))
        self.assertEqual(self.calls("light.turn_off"), [])
        p.see("has been silent for")
        self.keep(p, "one-sensor-silent")
        self.app.nodes[0].on = True
        self.wait("both live", lambda: [s["state"] for s in self.app.layer.view["live"]["sources"]] == ["live", "live"])

    def leaving(self, p):
        self.app.enter(walk(SEAT, DOOR, stay=1))
        self.wait("light off", lambda: self.calls("light.turn_off"))
        self.assertEqual(self.calls("light.turn_off"), [{"entity_id": ["light.lamp"]}])
        self.assertEqual(len(self.calls("light.turn_on")), 1)
        self.tab(p, "Activity")
        p.see("Sofa: empty")
        p.see("someone came in")
        self.keep(p, "activity")

    def more_of_home_assistant(self, p):
        """An integration that came after the start appears by itself; 'Test now' runs a list; the pause stops them."""
        self.sup.services.append({"domain": "vacuum", "services": {"start": {"name": "Start cleaning", "target": {"entity": [{"domain": ["vacuum"]}]}, "fields": {}}}})
        self.sup.states["vacuum.robot"] = ("docked", "Robot")
        self.zone(p)
        p.click("Test now", "[data-list=leave]")
        p.click("Run now")
        self.wait("the test", lambda: len(self.calls("light.turn_off")) == 2)
        p.click("Add action", "[data-list=leave]")
        p.click("YAML")
        p.type("[data-field=' yaml']", "action: vacuum.start\ntarget:\n  entity_id: vacuum.robot")      # newer than the page's list
        p.click("Add", ".sheet")
        p.until("!document.querySelector('.sheet')")
        self.save(p)
        self.assertEqual(self.stored()["zones"][0]["leave"]["steps"][1], {"action": "vacuum.start", "target": {"entity_id": ["vacuum.robot"]}, "data": {}})
        enter = self.stored()["zones"][0]["enter"]
        p.see("When someone enters: made in Advanced.")                                  # the devices: only the other list is theirs to change
        p.click("Add device")
        p.type("[data-field=' device']", "second")
        p.see("Lights \u00b7 off")
        p.click_css("[data-add='light.two']")
        p.click("Done")
        self.keep(p, "devices")
        self.save(p)
        z = self.stored()["zones"][0]
        self.assertEqual((z["leave"]["steps"][2], z["enter"]), ({"action": "light.turn_off", "target": {"entity_id": ["light.two"]}, "data": {}}, enter))
        p.click("Remove Second lamp")
        self.save(p)
        self.assertEqual(len(self.stored()["zones"][0]["leave"]["steps"]), 2)
        self.tab(p, "Activity")
        p.click("Pause all actions")
        p.see("All actions are paused.")
        self.wait("the switch", lambda: self.app.said("radar_zones/map/actions")[-1:] == ["OFF"])
        p.click("Resume")
        p.until("!document.body.innerText.includes('All actions are paused.')")

    def two_people_edit(self, p):
        q = self.open(PHONE)
        q.see("Sofa")
        for page, name in ((p, "Couch"), (q, "Settee")):
            self.zone(page)
            page.type(".inp.title", name)
        self.save(p)
        q.click("Save")
        q.see("Save mine")
        self.keep(q, "conflict-phone")
        q.click("Reload theirs")
        q.until("document.querySelector('.inp.title')?.value === 'Couch'")
        self.assertEqual(self.stored()["zones"][0]["name"], "Couch")

    def restart(self, p):
        """The app restarts with somebody on the sofa: the page finds it again, the map is the same, no light goes on twice."""
        self.app.enter(walk(DOOR, SEAT, stay=100_000))
        self.wait("the second time", lambda: len(self.calls("scene.turn_on")) == 2)
        before, old, port = (self.data / "map" / "map.json").read_bytes(), self.app, self.app.page.port
        poses, people = [(n.prefix, n.pose) for n in old.nodes], old.people
        old.stop()
        p.see("Connection to the app lost")
        self.app = self.App(self.data, self.share, self.clock, self.sup, port)
        for prefix, pose in poses:
            self.app.node(prefix, pose)
        self.app.enter(lambda t: SEAT)
        self.wait("occupied again", lambda: self.app.layer.view["live"]["zones"][0]["state"] == "occupied")
        p.until("!document.body.innerText.includes('Connection to the app lost')")
        time.sleep(1)
        self.assertEqual((len(self.calls("light.turn_on")), len(self.calls("light.turn_off"))), (2, 2))
        self.assertEqual((self.data / "map" / "map.json").read_bytes(), before)
        self.app.enter(walk(SEAT, DOOR, stay=1))                               # and the list for leaving still runs
        self.wait("off after the restart", lambda: self.calls("vacuum.start"))

    def phone(self):
        q = self.open(PHONE)
        q.see("Couch")
        for t in ("Live", "Zones", "Sensors", "Map", "Activity"):
            self.tab(q, t)
            q.until("document.querySelector('[data-tab=%s]').classList.contains('sel')" % t.lower())
            self.assertLessEqual(q.js("document.documentElement.scrollWidth"), PHONE[0])
            self.keep(q, "phone-" + t.lower())
        self.zone(q)
        q.see("Use it as a trigger in Home Assistant")
        q.see("binary_sensor.radar_zone_sofa")                                 # renamed since; Home Assistant keeps the id
        self.keep(q, "phone-zone")
        q.go(self.app.url + "status")
        q.see("Zones on your map: 1")
        self.keep(q, "old-status-page")


if __name__ == "__main__":
    unittest.main()

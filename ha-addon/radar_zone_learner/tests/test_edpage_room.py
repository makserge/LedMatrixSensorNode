"""The tab "Room": its pure part in node, and the page in headless Chrome against made-up answers. Skipped without them. ``RZL_SHOTS=<folder>``
keeps pictures. The numbers 46 to 50 are those of docs/ROOM_LIGHT_CONTRACT.md, 8."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from radar_zone_learner.core import roomtypes as R
from radar_zone_learner.shell.editor_http import Reply, error
from tests import editor_fixtures as F
from tests import room_fixtures as RF
from tests.test_edpage_browser import DESK, PHONE, PageCase as _PageCase
from tests.test_edpage_units import ASSETS, HERE, NODE

UNITS = HERE / "editor_browser" / "room_units.mjs"
PLACES = ["nobody", "desk", "bed", "desk_bed", "room", "unknown"]                     # CoreView.place


class FixtureTest(unittest.TestCase):
    def test_the_made_up_answers_have_the_keys_of_the_contract(self):
        room = RF.example_room()
        self.assertEqual(set(room), set(R.ROOM_KEYS))
        for s in (room["settings"], room["defaults"]):
            self.assertEqual(set(s), set(R.SETTINGS_KEYS))
        self.assertEqual(set(room["live"]), set(R.LIVE_KEYS))
        self.assertEqual(tuple(x["role"] for x in room["live"]["lamps"]), R.ROLES)


@unittest.skipIf(NODE is None, "node is not installed")
class RoomUnitsTest(unittest.TestCase):
    def test_room_model(self):
        facts = {"settings": RF.example_settings(), "defaults": RF.example_defaults(), "log": RF.example_live()["log"], "map": F.example_map(), "catalog": RF.catalog(),
                 "roles": R.ROLES, "modes": R.MODES, "active": R.ACTIVE, "labels": R.LABEL_KINDS, "origins": R.ORIGINS, "places": PLACES,
                 "limits": [R.MAX_LABELS, R.MAX_TOPIC, R.MAX_LABEL_TEXT, R.MAX_PLACE_ZONES], "keys": R.SETTINGS_KEYS}
        with tempfile.TemporaryDirectory() as tmp:
            for p in ASSETS.glob("*.js"):
                shutil.copy(p, tmp)
            Path(tmp, "package.json").write_text('{"type": "module"}')
            Path(tmp, "facts.json").write_text(json.dumps(facts))
            r = subprocess.run([NODE, str(UNITS), tmp, str(Path(tmp, "facts.json"))], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout[-6000:] + r.stderr[-3000:])
        self.assertEqual(re.findall(r"^ok (\w+)$", r.stdout, re.M), re.findall(r"^T\.(\w+) = ", UNITS.read_text(encoding="utf-8"), re.M))


class RoomTest(_PageCase):
    def room(self, size=DESK, prepare=None, **live):
        def make(srv):
            srv.actions.cat = RF.catalog()
            srv.room.live_patch = live
            if prepare:
                prepare(srv)
        p = self.open(size, prepare=make)
        self.tab("Room")
        return p

    @staticmethod
    def blank(srv):
        srv.room.settings = RF.example_defaults()

    def keep(self, name):
        if os.environ.get("RZL_SHOTS"):
            time.sleep(0.3)
            self.p.shot(os.path.join(os.environ["RZL_SHOTS"], "room-" + name + ".png"))

    def wait(self, what, n=1):
        end = time.monotonic() + 10
        while len(what) < n and time.monotonic() < end:
            time.sleep(0.03)
        self.assertGreaterEqual(len(what), n)
        return what[n - 1]

    def settings(self):
        self.p.click("Settings: lamps, places, light, times")
        self.p.see("WHICH LAMP IS WHICH")

    def pick(self, key, entity, words=""):
        self.p.click_css("[data-choose=%s] .choose" % key)
        self.p.until("!!document.querySelector('[data-choose=%s] .found .plain')" % key)
        if words:
            self.p.type("[data-choose=%s] .search" % key, words)
        self.p.click_css("[data-choose=%s] [data-pick='%s']" % (key, entity))
        self.p.until("!document.querySelector('[data-choose=%s] .found')" % key)

    def value(self, css):
        return self.p.js("document.querySelector(%s).value" % json.dumps(css))

    def disabled(self, mode):
        return self.p.js("document.querySelector('[data-mode=%s]').disabled" % mode)

    # ------------------------------------------------------------ 46
    def set_up(self, size, name):
        p = self.room(size, self.blank, lamps=[R.LampView(r, text="Not chosen.").json() for r in R.ROLES], now="", because="", log=[], problems=[])
        p.see("Choose at least one lamp below first.")
        p.see("WHICH LAMP IS WHICH")                                                          # open by itself the first time
        self.assertEqual([self.disabled(m) for m in R.MODES], [False, True, True])
        self.keep("first-" + name)
        self.pick("ceiling", "switch.ceiling")
        self.pick("sconce", "switch.sconce", "sconce")
        self.pick("cornice", "light.cornice")
        p.see("Sconce <i>relay</i>")                                                          # a name is text
        p.see("Without a bed the sconce also comes on when somebody sleeps.")
        p.click("Desk", "[data-place=m0001]")
        p.click("Bed", "[data-place=m0002]")
        p.until("!document.body.innerText.includes('Without a bed')")
        self.pick("light", "sensor.panel_illuminance")
        p.type("[data-num=dark]", "12,5")
        p.type("[data-num=level-desk]", "90")
        p.choose("[data-time=night_from]", "22:30")
        p.type("[data-num=empty]", "20")
        self.fits()
        self.keep("form-" + name)
        p.see("Room light: not saved yet.")
        self.assertEqual(self.srv.room.saved, [])
        self.assertEqual([self.disabled(m) for m in R.MODES], [False, True, True])
        p.click("Save", ".foot")
        sent = self.wait(self.srv.room.saved)
        want = {**RF.example_defaults(), "lamps": {"ceiling": {"entity_id": "switch.ceiling", "labels": []}, "sconce": {"entity_id": "switch.sconce", "labels": []},
                "cornice": {"entity_id": "light.cornice", "labels": []}}, "desk_zones": ["m0001"], "bed_zones": ["m0002"], "light_entity": "sensor.panel_illuminance",
                "dark_below_lx": 12.5, "levels": {"desk": 90, "bed": 30, "path": 3, "standby": 2}, "night_from": "22:30", "empty_min": 20}
        self.assertEqual(sent, {"rev": 0, "settings": want})
        self.assertEqual(self.srv.map.saved, [])                                               # the map is another thing
        p.until("!document.querySelector('.foot') && !document.querySelector('[data-mode=show]').disabled")
        p.click_css("[data-mode=show]")
        self.assertEqual(self.wait(self.srv.room.modes), "show")
        p.until("document.querySelector('[data-mode=show]').getAttribute('aria-checked') === 'true'")
        p.js("location.reload()")
        p.see("Someone has been inside for 12 min")
        self.tab("Room")
        self.settings()
        self.assertEqual([self.value(c) for c in ("[data-num=dark]", "[data-num=level-desk]", "[data-time=night_from]", "[data-num=empty]")], ["12.5", "90", "22:30", "20"])
        self.assertEqual(p.js("[...document.querySelectorAll('[data-place] .sel')].map(e => e.innerText)"), ["Desk", "Bed", "Neither"])
        self.fits()

    def test_choose_save_and_reload(self):
        self.set_up(DESK, "desk")

    def test_choose_save_and_reload_phone(self):
        self.set_up(PHONE, "phone")

    def look(self, size, name):
        p = self.room(size)
        for dark in (False, True):                                                             # the page has one theme: it must stay readable in both
            p.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "dark" if dark else "light"}]})
            p.see("The cornice would be at 100 %. Somebody has been at the desk for 24 s and it is dark (6 lx).")
            p.see("Somebody at the desk \u00b7 Light: dark (6 lx)")
            self.assertEqual(p.js("getComputedStyle(document.querySelector('.side')).backgroundColor"), "rgb(255, 255, 255)")
            self.assertEqual(p.js("getComputedStyle(document.querySelector('.side h2')).color"), "rgb(22, 24, 28)")
            self.fits()
            self.keep("%s-%s" % (name, "dark" if dark else "light"))
        self.settings()
        self.fits()
        self.assertEqual(p.js("[...document.querySelectorAll('.side button')].filter(b => b.checkVisibility() && b.offsetHeight < 34).map(b => b.innerText)"), [])

    def test_look_desk(self):
        self.look(DESK, "desk")

    def test_look_phone(self):
        self.look(PHONE, "phone")

    def test_mistakes_are_shown_where_they_are_and_not_sent(self):
        p = self.room(PHONE)
        self.settings()
        p.type("[data-num=level-bed]", "2")
        p.type("[data-num=empty]", "x")
        p.click("Save", ".foot")
        p.see("each number must be the same or smaller")
        p.see("2 things to correct.")
        p.until("!!document.querySelector('[data-issue=empty_min]')")
        self.assertEqual(self.srv.room.saved, [])
        p.type("[data-num=level-bed]", "40")
        p.type("[data-num=empty]", "15")
        p.until("!document.querySelector('[data-issue]')")
        self.srv.room.refuse = Reply(422, {"ok": False, "error": "invalid", "text": "There are mistakes.", "issues": [
            {"path": "lamps/sconce/labels/0/topic", "code": "x", "text": "The app itself listens to this topic.", "level": "error"}]})
        p.click("Save", ".foot")
        p.until("document.querySelector('[data-labels=sconce] [data-issue]')?.innerText === 'The app itself listens to this topic.'")

    def test_topics_that_say_who_switched(self):
        p = self.room(PHONE)
        self.settings()
        p.click("Telling who switched a lamp (optional)")
        p.click("Add a topic", "[data-labels=cornice]")
        p.type("[data-labels=cornice] input", "panel/alarm/light")
        p.choose("[data-labels=cornice] select", "alarm")
        p.click("Remove", "[data-labels=sconce]")
        self.fits()
        p.click("Save", ".foot")
        lamps = self.wait(self.srv.room.saved)["settings"]["lamps"]
        self.assertEqual((lamps["cornice"]["labels"], lamps["sconce"]["labels"]), ([{"topic": "panel/alarm/light", "kind": "alarm", "text": ""}], []))

    def test_only_the_sensors_of_this_room(self):
        p = self.room()
        self.settings()
        p.click("Choose", "[aria-label='Sensors that watch this room']")
        p.js("[...document.querySelectorAll('.tick')].find(e => e.innerText === 'Bedroom radar').querySelector('input').click()")
        p.click("Save", ".foot")
        self.assertEqual(self.wait(self.srv.room.saved)["settings"]["sources"], ["s1"])

    # ------------------------------------------------------------ 47
    USE = {"entity_id": "switch.sconce", "zone": "m0002", "zone_name": "Bed", "event": "leave", "step": 0, "via": "area", "path": "zones/1/leave/steps/0"}

    def test_a_lamp_in_a_list_of_a_zone(self):
        def used(srv):
            srv.room.uses = [self.USE]
            srv.map.doc["zones"][0]["enter"]["steps"].append({"action": "light.turn_on", "target": {"entity_id": ["light.cornice"]}, "data": {}})
        p = self.room(PHONE, used)
        p.see("Also switched by a zone.")
        text = p.js("document.querySelector('[data-uses]').innerText")
        self.assertIn("Cornice strip: \u201cSofa\u201d, when someone enters", text)
        self.assertIn("Sconce: \u201cBed\u201d, when everyone has left (through its area)", text)
        self.assertEqual([self.disabled(m) for m in R.MODES], [False, False, True])
        p.see("Not possible yet: Cornice strip and Sconce are also in a list of a zone")
        self.fits()
        self.keep("uses")
        p.click("Open the zone Sofa")
        p.until("document.querySelector('.inp.title')?.value === 'Sofa'")

    def test_a_use_that_only_the_server_finds(self):
        p = self.room()
        p.see("The cornice would be")
        self.srv.room.uses = [self.USE]
        p.click_css("[data-mode=control]")
        p.click("Control the lamps", ".sheet")
        p.see("Not changed: A lamp is also in a list of a zone.")
        p.until("document.querySelector('[data-uses]')?.innerText.includes('Bed')")
        self.assertTrue(self.disabled("control"))

    # ------------------------------------------------------------ 48
    def test_the_modes(self):
        p = self.room(PHONE)
        p.click_css("[data-mode=control]")
        p.see("Scenes, scripts and groups that switch them cannot be seen from here")
        self.keep("control-question")
        p.click("Cancel", ".sheet")
        self.assertEqual(self.srv.room.modes, [])
        p.click_css("[data-mode=control]")
        p.click("Control the lamps", ".sheet")
        p.until("document.querySelector('[data-mode=control]').getAttribute('aria-checked') === 'true'")
        p.see("controls the lamps")
        p.click_css("[data-mode=off]")
        p.until("document.querySelector('[data-mode=off]').getAttribute('aria-checked') === 'true'")
        self.assertEqual(self.srv.room.modes, ["control", "off"])
        p.until("!document.querySelector('[data-lamp]')")

    def test_off_works_with_unsaved_changes_and_keeps_them(self):
        p = self.room()
        self.settings()
        p.type("[data-num=empty]", "25")
        self.assertTrue(self.disabled("control"))
        p.click_css("[data-mode=off]")
        p.until("document.querySelector('[data-mode=off]').getAttribute('aria-checked') === 'true'")
        time.sleep(1.5)
        p.click("Save", ".foot")
        sent = self.wait(self.srv.room.saved)
        self.assertEqual((sent["rev"], sent["settings"]["mode"], sent["settings"]["empty_min"]), (5, "off", 25))
        p.until("!document.querySelector('.foot')")

    def test_give_back_to_auto(self):
        p = self.room(PHONE)
        p.see("Changed at the wall switch at 19:40.")
        self.assertEqual(p.js("[...document.querySelectorAll('[data-lamp]')].map(e => [e.dataset.lamp, !!e.querySelector('.btn')])"), [["ceiling", False], ["sconce", True], ["cornice", False]])
        self.assertIn("would be on \u00b7 100 %", p.js("document.querySelector('[data-lamp=cornice]').innerText"))
        p.click("Give back to auto", "[data-lamp=sconce]")
        p.see("Sconce: given back to auto.")
        p.click("Give all back to auto")
        self.wait(self.srv.room.released, 2)
        self.assertEqual(self.srv.room.released, ["sconce", None])

    def test_a_lamp_that_only_rests_can_be_given_back(self):
        lamps = RF.example_live()["lamps"]
        lamps[0]["resting"] = True
        p = self.room(PHONE, lamps=lamps)
        p.click("Give back to auto", "[data-lamp=ceiling]")
        self.wait(self.srv.room.released)
        self.assertEqual(self.srv.room.released, ["ceiling"])

    def test_problems_and_the_log(self):
        old = [RF._line(90_000 + i, "change", "Older change %d." % i, role="sconce", origin="ha_user", on=True) for i in range(3)]
        many = [RF._line(i, "change", "Change %d." % i, role="ceiling", origin="wall", on=True) for i in range(56)]
        problem = {"id": "conflict-cornice", "text": "Cornice: also switched by the automation <img src=x>.", "why": "Remove the cornice from that automation, or from this page.", "level": "warning"}
        p = self.room(PHONE, lambda srv: srv.room.older.extend(old), problems=[problem], log=RF.example_live()["log"] + many)
        p.see("also switched by the automation <img src=x>.")
        self.assertEqual(p.js("document.querySelectorAll('.side img').length"), 0)
        self.assertTrue(p.js("!!document.querySelector('[data-lamp=cornice] .btn')"))          # it rests: it can be given back
        p.see("By: Automation \u201cEvening <b>light</b>\u201d")
        p.see("By: Wall switch")
        self.assertNotIn("Somebody came in", p.text())
        p.click("Everything")
        p.see("It was not dark (48 lx).")
        self.fits()
        self.keep("log")
        p.click("Show older ones")
        p.see("Older change 2.")

    def test_paused_and_waiting(self):
        p = self.room(active="paused")
        p.see("The lamps are left alone.")
        self.srv.actions.paused = True
        p.click("Resume")
        end = time.monotonic() + 5
        while self.srv.actions.paused and time.monotonic() < end:
            time.sleep(0.03)
        self.assertFalse(self.srv.actions.paused)

    # ------------------------------------------------------------ 49
    def test_two_pages(self):
        p = self.room()
        self.settings()
        p.type("[data-num=empty]", "25")
        self.srv.room.settings.update(rev=5, dark_below_lx=33)
        p.see("Somebody else changed these settings meanwhile.")
        p.click("Save", ".foot")
        p.see("If you save yours, the other changes are lost.")
        p.click("Cancel", ".sheet")
        self.assertEqual(self.value("[data-num=empty]"), "25")
        p.click("Save", ".foot")
        p.click("Save mine", ".sheet")
        got = self.wait(self.srv.room.saved, 3)
        self.assertEqual((got["rev"], got["settings"]["empty_min"]), (5, 25))
        p.until("!document.querySelector('.foot')")
        p.type("[data-num=empty]", "30")
        self.srv.room.settings.update(rev=9, dark_below_lx=44)
        p.see("Somebody else changed these settings meanwhile.")
        p.click("Discard", ".foot")
        p.see("The room light goes back to what was saved last.")
        self.assertEqual(self.value("[data-num=empty]"), "30")
        p.click("Discard", ".sheet")
        p.until("document.querySelector('[data-num=dark]').value === '44' && document.querySelector('[data-num=empty]').value === '25'")

    def test_only_the_mode_is_changed_elsewhere(self):
        p = self.room()
        self.settings()
        p.type("[data-num=empty]", "25")
        self.srv.room.settings.update(rev=5, mode="control")
        p.until("document.querySelector('[data-mode=control]').getAttribute('aria-checked') === 'true'")
        time.sleep(1.5)
        self.assertNotIn("Somebody else", p.text())
        self.srv.room.settings.update(rev=6, mode="show")                                      # and once more, just before "Save"
        p.click("Save", ".foot")
        p.until("!document.querySelector('.foot')")
        self.assertFalse(p.js("!!document.querySelector('.sheet')"))
        got = self.srv.room.saved[-1]
        self.assertEqual((got["rev"], got["settings"]["mode"], got["settings"]["empty_min"]), (6, "show", 25))

    def test_typed_while_it_is_being_saved(self):
        p = self.room()
        self.settings()
        p.type("[data-num=empty]", "25")
        save, go = self.srv.room.save, threading.Event()
        self.addCleanup(go.set)
        self.srv.room.save = lambda body: (go.wait(10), save(body))[1]
        p.click("Save", ".foot")
        p.until("!!document.querySelector('.busy')")
        p.js("(() => { const e = document.querySelector('[data-num=empty]'); e.focus(); e.value = '40'; e.dispatchEvent(new Event('input', {bubbles: true})); })()")
        go.set()
        p.until("!document.querySelector('.busy')")
        time.sleep(1.5)
        self.assertEqual((self.value("[data-num=empty]"), self.srv.room.settings["empty_min"]), ("40", 25))
        p.click("Save", ".foot")
        p.until("!document.querySelector('.foot')")
        self.assertEqual(self.srv.room.settings["empty_min"], 40)

    def test_errors_after_the_first_reading(self):
        p = self.room()
        p.see("The cornice would be")
        self.srv.room.answer = error(500, "x", "Broken.")
        p.see("The room light cannot be read now; this is the state of")
        self.srv.room.answer = None
        p.until("!document.body.innerText.includes('cannot be read now')")

    def test_where_the_unsaved_changes_are(self):
        p = self.room(PHONE)
        self.settings()
        p.type("[data-num=empty]", "25")
        self.tab("Zones")
        p.see("Room: unsaved")

    def test_another_page_changes_what_is_only_looked_at(self):
        p = self.room()
        self.settings()
        self.srv.room.settings.update(rev=5, empty_min=40)
        p.until("document.querySelector('[data-num=empty]').value === '40'")
        self.assertFalse(p.js("!!document.querySelector('.foot')"))

    def test_lost_connection_and_unsaved_changes(self):
        p = self.room(PHONE)
        self.settings()
        p.type("[data-num=empty]", "25")
        self.srv.stop()
        p.see("Connection to the app lost")
        p.click("Save", ".foot")
        p.see("Not saved.")
        self.srv.restart()                                                                     # with a new token
        p.until("!document.querySelector('.strip')")
        self.assertEqual(self.value("[data-num=empty]"), "25")
        p.js("location.reload()")
        p.see("Someone has been inside for 12 min")
        self.tab("Room")
        p.see("Changes you had not saved are back.")
        self.assertEqual(self.value("[data-num=empty]"), "25")
        p.click("Save", ".foot")
        self.assertEqual(self.wait(self.srv.room.saved)["settings"]["empty_min"], 25)

    def test_the_field_keeps_its_focus_while_the_room_changes(self):
        p = self.room(PHONE)
        self.settings()
        p.type("[data-num=empty]", "2")
        p.js("window.kept = document.activeElement")
        self.srv.room.live_patch = {"problems": [{"id": "radar", "text": "The radar is silent.", "why": "Its board is offline.", "level": "warning"}], "place": "nobody", "log": []}
        p.see("The radar is silent.")
        self.assertTrue(p.js("window.kept.isConnected && document.activeElement === window.kept && window.kept.value === '2'"))

    def test_the_map_keeps_its_own_save(self):
        p = self.open()
        self.sofa()
        p.type(".inp.title", "Couch")
        self.tab("Room")
        p.see("Nothing runs until you save.")
        p.click("Save", ".foot")
        self.assertEqual(self.sent()["zones"][0]["name"], "Couch")
        self.assertEqual(self.srv.room.saved, [])

    # ------------------------------------------------------------ 50
    def test_without_a_map_there_is_no_tab_and_no_question(self):
        self.open(empty=True)
        time.sleep(1.5)
        self.assertEqual(self.p.js("document.querySelectorAll('[data-tab=room]').length"), 0)
        self.assertEqual(self.srv.room.asked, [])

    def test_nothing_is_asked_while_another_tab_is_open(self):
        p = self.room()
        p.see("The cornice would be")
        self.tab("Live")
        time.sleep(0.5)
        n = len(self.srv.room.asked)
        time.sleep(2)
        self.assertEqual(len(self.srv.room.asked), n)

    def test_plain_sentences_when_something_is_missing(self):
        def nothing(srv):
            self.blank(srv)
            srv.actions.cat = {"ok": False, "error": "no_access", "text": "The app has no access to Home Assistant."}
        no = {"id": "no_access", "text": "No access to Home Assistant.", "why": "The lamps cannot be read or switched.", "level": "error"}
        p = self.room(PHONE, nothing, active="waiting", problems=[no], now="", because="", log=[])
        p.see("The lamps cannot be read or switched.")
        self.srv.map.doc = dict(self.srv.map.doc, zones=[], rev=self.srv.map.doc["rev"] + 1)
        p.see("There are no zones yet.")
        p.click_css("[data-choose=sconce] .choose")
        p.see("The app has no access to Home Assistant.")
        self.fits()

    def test_no_bed_is_said_before_control(self):
        p = self.room(prepare=lambda srv: srv.room.settings.update(bed_zones=[]))
        p.see("The cornice would be")
        p.click_css("[data-mode=control]")
        p.see("No bed is chosen, so the sconce also comes on when somebody sleeps.")

    def test_a_deleted_zone_can_be_taken_out(self):
        p = self.room(prepare=lambda srv: srv.room.settings.update(bed_zones=["m0099"]))
        self.settings()
        p.see("A deleted zone (bed)")
        p.click("Remove", "[data-settings]")
        p.click("Save", ".foot")
        self.assertEqual(self.wait(self.srv.room.saved)["settings"]["bed_zones"], [])

    def sensor_gone(self, left):
        """``left`` sensors are on the map; the one that was chosen is not."""
        def gone(srv):
            srv.map.doc["sources"] = srv.map.doc["sources"][:left]
            srv.room.settings.update(sources=["s9"])
        p = self.room(PHONE, gone)
        self.settings()
        p.see("A deleted sensor")
        p.type("[data-num=empty]", "25")
        p.click("Save", ".foot")
        p.until("document.querySelector('[data-issue=sources]')?.innerText === 'Choose at least one sensor.'")
        self.assertEqual(self.srv.room.saved, [])
        time.sleep(0.5)                                                                        # the page scrolls to the mistake
        return p

    def test_the_chosen_sensor_was_deleted_and_one_is_left(self):
        p = self.sensor_gone(1)
        p.click("All", "[aria-label='Sensors that watch this room']")
        p.click("Save", ".foot")
        self.assertEqual(self.wait(self.srv.room.saved)["settings"]["sources"], "auto")

    def test_the_chosen_sensor_was_deleted_and_two_are_left(self):
        p = self.sensor_gone(2)
        p.click("Remove", "[data-settings] [data-gone=sensor]")
        p.js("[...document.querySelectorAll('.tick')].find(e => e.innerText === 'Living room radar').querySelector('input').click()")
        p.click("Save", ".foot")
        self.assertEqual(self.wait(self.srv.room.saved)["settings"]["sources"], ["s1"])

    def test_an_empty_topic_of_a_lamp_that_is_taken_out(self):
        p = self.room(PHONE)
        self.settings()
        p.click("Telling who switched a lamp (optional)")
        p.click("Add a topic", "[data-labels=cornice]")
        p.click("Remove Cornice strip")
        p.click("Save", ".foot")
        self.assertEqual(self.wait(self.srv.room.saved)["settings"]["lamps"]["cornice"], {"entity_id": None, "labels": []})

    def test_a_lamp_is_chosen_but_not_saved(self):
        p = self.room(prepare=self.blank, now="", because="", log=[], problems=[])
        self.pick("sconce", "switch.sconce")
        p.until("document.querySelector('[data-mode=control]').innerText.includes('Save or discard your changes first.')")

    def test_a_part_that_is_not_built(self):
        def off(srv):
            srv.room.answer = error(501, "not_built", "This part is not built yet.")
        p = self.room(prepare=off)
        p.see("This part is not built yet.")
        self.srv.room.answer = None
        p.click("Try again")
        p.see("The cornice would be")


if __name__ == "__main__":
    unittest.main()

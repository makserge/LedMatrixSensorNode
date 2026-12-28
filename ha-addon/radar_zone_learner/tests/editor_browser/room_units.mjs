// Unit tests of room_model.js. Run by tests/test_edpage_room.py: node room_units.mjs <copy of the assets> <facts.json>
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [dir, factsFile] = process.argv.slice(2), facts = JSON.parse(readFileSync(factsFile, "utf8"));
const M = await import(pathToFileURL(dir + "/room_model.js").href);
const copy = (v) => JSON.parse(JSON.stringify(v)), S = () => copy(facts.settings), paths = (s) => M.check(s).map((x) => x.path);
const T = {};

T.words_for_everything_of_the_contract = () => {
  assert.deepEqual(M.ROLES.map((r) => r[0]), facts.roles); assert.deepEqual(M.MODES.map((r) => r[0]), facts.modes);
  assert.deepEqual(Object.keys(M.ACTIVE), facts.active); assert.deepEqual(M.LABELS.map((r) => r[0]), facts.labels);
  assert.deepEqual(Object.keys(M.ORIGINS).sort(), [...facts.origins].sort()); assert.deepEqual(Object.keys(M.PLACES), facts.places);
  assert.deepEqual([M.LIMITS.labels, M.LIMITS.topic, M.LIMITS.text, M.LIMITS.zones], facts.limits);
  assert.deepEqual(M.LEVELS.map((r) => r[0]), Object.keys(facts.defaults.levels));
};
T.good_settings_pass = () => { assert.deepEqual(paths(S()), []); assert.deepEqual(paths(copy(facts.defaults)), []); };
T.every_wrong_value_is_named = () => {
  const one = (change, ...want) => { const s = S(); change(s); assert.deepEqual(paths(s), want, change.toString()); };
  for (const v of [0, 501, NaN, null]) one((s) => { s.dark_below_lx = v; }, "dark_below_lx");
  one((s) => { s.dark_below_lx = 7.5; });
  for (const v of [0, 101, 2.5, NaN]) one((s) => { s.levels.path = v; }, "levels/path");
  one((s) => { s.levels.bed = 2; }, "levels");
  one((s) => { s.levels = { desk: 5, bed: 5, path: 5, standby: 5 }; });
  one((s) => { s.night_to = "23:00"; }, "night_to"); one((s) => { s.night_from = ""; }, "night_from"); one((s) => { s.night_from = "24:00"; }, "night_from");
  one((s) => { s.standby_until = "12:29"; }, "standby_until"); one((s) => { s.standby_until = "00:30"; }, "standby_until"); one((s) => { s.standby_until = "12:30"; });
  for (const v of [4, 61, 7.5, NaN]) one((s) => { s.empty_min = v; }, "empty_min");
  one((s) => { s.sources = []; }, "sources");
  for (const t of ["", " ", "a/+/b", "#", "a/#", "$SYS/x", "radar_zones/x", "a\u0007", "x".repeat(129)]) one((s) => { s.lamps.sconce.labels[0].topic = t; }, "lamps/sconce/labels/0/topic");
  one((s) => { s.lamps.sconce.labels[0].topic = "home/panel/light"; });
};
T.a_zone_is_a_desk_or_a_bed = () => {
  let s = M.setPlace(S(), "m0001", "bed");
  assert.deepEqual([s.desk_zones, s.bed_zones, M.placeOf(s, "m0001")], [[], ["m0002", "m0001"], "bed"]);
  s = M.setPlace(s, "m0001", "");
  assert.deepEqual([s.desk_zones, s.bed_zones], [[], ["m0002"]]);
};
T.deleted_things_are_not_sent = () => {
  const s = { ...S(), desk_zones: ["m0001", "m0099"], sources: ["s1", "s9"] };
  assert.deepEqual(M.gone(s, facts.map), ["m0099"]);
  const c = M.cleaned(s, facts.map);
  assert.deepEqual([c.desk_zones, c.bed_zones, c.sources], [["m0001"], ["m0002"], ["s1"]]);
  assert.deepEqual(Object.keys(c).sort(), [...facts.keys].sort());
};
T.sensors_that_are_gone = () => {
  const s = { ...S(), sources: ["s9"] };
  assert.deepEqual(M.lostSensors(s, facts.map), ["s9"]); assert.deepEqual(M.lostSensors(S(), facts.map), []);
  assert.deepEqual(M.check(s, facts.map).map((x) => x.path), ["sources"]);
  assert.deepEqual(M.check({ ...s, sources: ["s9", "s1"] }, facts.map), []);
};
T.topics_of_a_lamp_that_is_not_chosen = () => {
  const s = S();
  s.lamps.sconce = { entity_id: null, labels: [{ topic: "", kind: "wall", text: "" }] };
  assert.deepEqual(paths(s), []); assert.deepEqual(M.cleaned(s, facts.map).lamps.sconce, { entity_id: null, labels: [] });
};
T.what_is_a_change = () => {
  const s = S();
  assert.equal(M.essence({ ...s, mode: "off", rev: 99 }), M.essence(s));
  assert.notEqual(M.essence({ ...s, empty_min: 20 }), M.essence(s));
};
T.lists_that_use_a_lamp = () => {
  const s = S();
  assert.deepEqual(M.usesOf(s, facts.map, []), []);
  s.lamps.cornice.entity_id = "light.floor_lamp";                                           // in both lists of the sofa
  const told = [{ entity_id: "light.floor_lamp", zone: "m0001", zone_name: "Sofa", event: "enter", step: 0, via: "entity", path: "zones/0/enter/steps/0" },
    { entity_id: "switch.sconce", zone: "m0002", zone_name: "Bed", event: "leave", step: 1, via: "area", path: "zones/1/leave/steps/1" }, { entity_id: "light.other", zone: "m0002", zone_name: "Bed", event: "leave", step: 1, via: "area", path: "x" }];
  const uses = M.usesOf(s, facts.map, told), lines = M.useLines(uses);
  assert.equal(uses.length, 3);
  assert.deepEqual(lines.map((x) => [x.role, x.name, x.text]), [["cornice", "Sofa", "when someone enters and when everyone has left"], ["sconce", "Bed", "when everyone has left (through its area)"]]);
  assert.equal(M.whyNoControl(s, uses), "Not possible yet: Cornice strip and Sconce are also in a list of a zone, see above.");
  assert.equal(M.whyNoControl(s, []), "");
  assert.equal(M.whyNoControl(facts.defaults, []), "Choose at least one lamp below first.");
};
T.what_can_be_chosen = () => {
  const s = S(), ids = (key, q = "") => M.offer(key, s, facts.catalog, q).items.map((x) => x.id);
  assert.deepEqual(ids("cornice"), ["light.floor_lamp", "light.cornice", "light.hall"]);        // the one that cannot be dimmed last
  assert.ok(M.offer("cornice", s, facts.catalog, "hall").items[0].sub.includes("cannot be dimmed"));
  assert.ok(!ids("sconce").includes("switch.ceiling") && !ids("sconce").includes("light.cornice"), "taken by another role");
  assert.ok(ids("sconce").includes("switch.sconce") && !ids("sconce").includes("switch.radar_zones_map_actions"));
  assert.deepEqual(ids("light"), ["sensor.panel_illuminance", "sensor.power"]);
  assert.deepEqual(ids("ceiling", "living relay"), ["switch.ceiling"]);
  const said = { ...facts.catalog, entities: [...facts.catalog.entities, { id: "sensor.wall", name: "Wall", area_id: null, device_id: null, state: "unknown", device_class: "illuminance" }] };
  assert.equal(M.offer("light", s, said, "").items[0].id, "sensor.wall");                       // Home Assistant says what it is; a name only lets one guess
};
T.the_log = () => {
  const who = M.logLines(facts.log, false), all = M.logLines(facts.log, true);
  assert.deepEqual([who.length, all.length], [4, 5]);
  assert.deepEqual(who.map((x) => x.who), ["Presence Map", "Wall switch", "Automation \u201cEvening <b>light</b>\u201d", "Not known; counts as by hand"]);
  const fix = { ...facts.log[1], ms: facts.log[1].ms + 900, origin: "wave", fixes: facts.log[1].ms };
  assert.deepEqual(M.logLines([facts.log[0], fix, ...facts.log.slice(1)], false).map((x) => x.corrected), [false, false, true, false, false]);
};
T.the_state_of_a_lamp = () => {
  const l = { available: true, on: true, level: 30, would: false };
  assert.deepEqual(M.lampChip(l, "control"), ["on", "on \u00b7 30 %"]); assert.deepEqual(M.lampChip({ ...l, would: true }, "show"), ["acc", "would be on \u00b7 30 %"]);
  assert.deepEqual(M.lampChip({ ...l, on: false }, "show"), ["off", "off"]); assert.deepEqual(M.lampChip({ ...l, available: false }, "show"), ["warn", "not reachable"]);
  assert.equal(M.lampChip(l, "off"), null);
};

let bad = 0;
for (const [name, fn] of Object.entries(T)) {
  try { fn(); console.log("ok " + name); } catch (e) { bad++; console.log("FAILED " + name + "\n" + (e.stack || e)); }
}
process.exit(bad ? 1 : 0);

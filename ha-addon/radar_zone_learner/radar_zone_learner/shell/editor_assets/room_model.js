// The room light in the page, without the page: the words, the checks of the settings, which lists use a lamp. Pure. The settings are those of
// docs/ROOM_LIGHT_CONTRACT.md 4.1; the server checks them again.
import { search } from "./steps.js";
import { dimmable, domainOf } from "./devices.js";

const ROLES = [["ceiling", "Ceiling light", "On and off only. The app never switches it on; it switches it off in an empty room."],
  ["sconce", "Sconce", "On and off only. It comes on when somebody enters the dark room."],
  ["cornice", "Cornice strip", "A lamp that can be dimmed. It gives the light at the desk, the soft light and the faint light at night."]];
const roleName = (role) => (ROLES.find((r) => r[0] === role) || ["", role])[1];
const MODES = [["off", "Off", "The lamps are left alone."], ["show", "Only show", "The app decides and writes down what it would do. It switches nothing."],
  ["control", "Control", "The app switches the lamps."]];
const ACTIVE = { off: ["off", "off"], waiting: ["held", "waiting"], paused: ["held", "paused"], show: ["acc", "only shows"], control: ["on", "controls the lamps"] };
const PLACES = { nobody: "Nobody is seen", desk: "Somebody at the desk", bed: "Somebody in the bed", desk_bed: "Somebody at the desk and in the bed", room: "Somebody in the room", unknown: "Not known who is there" };
const ORIGINS = { app: "Presence Map", zone_list: "List of a zone", automation: "Automation", ha_user: "Home Assistant, by hand", wall: "Wall switch", wave: "Hand wave", voice: "Voice",
  alarm: "Light alarm", panel: "Wall panel", unknown: "Not known; counts as by hand" };
const LABELS = [["wall", "Wall switch"], ["wave", "Hand wave"], ["voice", "Voice"], ["alarm", "Light alarm"], ["panel", "Wall panel, any way"]];
const LEVELS = [["desk", "At the desk"], ["bed", "Soft light, when in bed"], ["path", "Way in the dark, at night"], ["standby", "Faint evening light, empty room"]];
const LIMITS = { labels: 4, topic: 128, text: 64, zones: 4, luxMin: 1, luxMax: 500, emptyMin: 5, emptyMax: 60, untilMin: "12:30", untilMax: "23:59" };

// ---------------------------------------------------------------- the settings
// What the owner edits here: the mode has its own buttons, the number of the version is the server's.
const essence = (s) => JSON.stringify({ ...s, mode: undefined, rev: undefined, schema: undefined });
const chosen = (s) => ROLES.map(([role]) => ({ role, id: s.lamps[role].entity_id })).filter((x) => x.id);
const gone = (s, map) => ["desk_zones", "bed_zones"].flatMap((k) => s[k]).filter((id) => !map || !map.zones.some((z) => z.id === id));

const lostSensors = (s, map) => (Array.isArray(s.sources) ? s.sources.filter((id) => !map || !map.sources.some((q) => q.id === id)) : []);

// What is sent: zones and sensors that were deleted meanwhile are left out, and the topics of a lamp that is not chosen: the page does not show them.
function cleaned(s, map) {
  const have = (list, id) => !!map && map[list].some((x) => x.id === id), lamp = (l) => ({ ...l, labels: (l.entity_id ? l.labels : []).map((x) => ({ ...x, topic: x.topic.trim(), text: x.text.trim() })) });
  return { ...s, lamps: Object.fromEntries(ROLES.map(([role]) => [role, lamp(s.lamps[role])])), desk_zones: s.desk_zones.filter((id) => have("zones", id)),
    bed_zones: s.bed_zones.filter((id) => have("zones", id)), sources: Array.isArray(s.sources) ? s.sources.filter((id) => have("sources", id)) : "auto" };
}

const CLOCK = /^([01]\d|2[0-3]):[0-5]\d$/;
function check(s, map) {
  const out = [], bad = (path, text) => out.push({ path, code: "page", text, level: "error" }), whole = (v, a, b) => Number.isInteger(v) && v >= a && v <= b;
  for (const { role } of chosen(s)) {
    s.lamps[role].labels.forEach((l, i) => {
      const at = "lamps/" + role + "/labels/" + i, t = l.topic.trim(), parts = t.split("/");
      if (!t) bad(at + "/topic", "Type the topic, or remove this line.");
      else if (t.length > LIMITS.topic || /[\u0000-\u001f\u007f]/.test(t) || /^[+#$]/.test(t) || parts.some((p) => ["+", "#", "$"].includes(p))) bad(at + "/topic", "This is not the name of one topic. Leave out +, # and a $ at the start.");
      else if (parts[0] === "radar_zones") bad(at + "/topic", "This topic belongs to this app itself.");
    });
  }
  if (Array.isArray(s.sources) && s.sources.length <= (map ? lostSensors(s, map).length : 0)) bad("sources", "Choose at least one sensor.");
  if (!(s.dark_below_lx >= LIMITS.luxMin && s.dark_below_lx <= LIMITS.luxMax)) bad("dark_below_lx", "Type a number from 1 to 500.");
  const L = s.levels, wrong = LEVELS.filter(([k]) => !whole(L[k], 1, 100));
  for (const [k] of wrong) bad("levels/" + k, "Type a whole number from 1 to 100.");
  if (!wrong.length && !(L.standby <= L.path && L.path <= L.bed && L.bed <= L.desk)) bad("levels", "From the top of this list to the bottom, each number must be the same or smaller.");
  for (const k of ["night_from", "night_to"]) if (!CLOCK.test(s[k])) bad(k, "Type a time.");
  if (CLOCK.test(s.night_from) && s.night_from === s.night_to) bad("night_to", "The night needs two different times.");
  if (!CLOCK.test(s.standby_until) || s.standby_until < LIMITS.untilMin || s.standby_until > LIMITS.untilMax) bad("standby_until", "Type a time from 12:30 to 23:59.");
  if (!whole(s.empty_min, LIMITS.emptyMin, LIMITS.emptyMax)) bad("empty_min", "Type a whole number from 5 to 60.");
  return out;
}

const placeOf = (s, id) => (s.desk_zones.includes(id) ? "desk" : s.bed_zones.includes(id) ? "bed" : "");
function setPlace(s, id, place) {                                                 // a zone is a desk or a bed, never both
  const without = (k) => s[k].filter((x) => x !== id);
  return { ...s, desk_zones: place === "desk" ? [...without("desk_zones"), id] : without("desk_zones"), bed_zones: place === "bed" ? [...without("bed_zones"), id] : without("bed_zones") };
}

// ---------------------------------------------------------------- the lists of the zones
// Lists that switch a chosen lamp: seen in the saved map, and what the server found (it also looks into devices and areas).
function usesOf(s, map, told) {
  const out = [], ids = new Map(chosen(s).map((x) => [x.id, x.role])), add = (u) => {
    if (ids.has(u.entity_id) && !out.some((x) => x.path === u.path && x.entity_id === u.entity_id)) out.push({ ...u, role: ids.get(u.entity_id) });
  };
  ((map && map.zones) || []).forEach((z, i) => ["enter", "leave"].forEach((event) => z[event].steps.forEach((st, k) => {
    for (const id of (st.target && st.target.entity_id) || []) add({ entity_id: id, zone: z.id, zone_name: z.name, event, via: "entity", path: "zones/" + i + "/" + event + "/steps/" + k });
  })));
  (told || []).forEach(add);
  return out;
}

// One line for each lamp and zone: {role, zone, name, text}.
function useLines(uses) {
  const out = [];
  for (const u of uses) {
    let x = out.find((y) => y.role === u.role && y.zone === u.zone);
    if (!x) out.push(x = { role: u.role, zone: u.zone, name: u.zone_name, events: [], via: [] });
    if (!x.events.includes(u.event)) x.events.push(u.event);
    if (u.via !== "entity" && !x.via.includes(u.via)) x.via.push(u.via);
  }
  return out.map((x) => ({ role: x.role, zone: x.zone, name: x.name, text: x.events.map((e) => (e === "enter" ? "when someone enters" : "when everyone has left")).join(" and ")
    + (x.via.length ? " (through its " + x.via.join(" and its ") + ")" : "") }));
}

// Why the choice "Control" is not offered; "" when it is.
function whyNoControl(s, uses) {
  if (!chosen(s).length) return "Choose at least one lamp below first.";
  const names = [...new Set(uses.map((u) => roleName(u.role)))];
  return names.length ? "Not possible yet: " + names.join(" and ") + (names.length > 1 ? " are" : " is") + " also in a list of a zone, see above." : "";
}

// ---------------------------------------------------------------- things to choose from
const LUX = /illum|\blux\b|_lux|light.?level|brightness|ambient|\u043e\u0441\u0432\u0435\u0449/i;
const areaOf = (e, cat) => {
  const id = e.area_id || (cat.devices.find((d) => d.id === e.device_id) || {}).area_id, a = cat.areas.find((x) => x.id === id);
  return a ? a.name : "";
};
const isNumber = (t) => typeof t === "string" && t.trim() !== "" && Number.isFinite(+t);

// key: a role or "light". The most likely ones first; what another role has is left out.
function offer(key, s, cat, words, max = 40) {
  const taken = chosen(s).filter((x) => x.role !== key).map((x) => x.id), rank = (e) => (key === "light" ? (e.device_class === "illuminance" ? 0 : LUX.test(e.name + " " + e.id) ? 1 : 2) : key === "cornice" ? (dimmable(e, cat) ? 0 : 1) : domainOf(e.id) === "light" ? 0 : 1);
  const fits = (e) => (key === "light" ? domainOf(e.id) === "sensor" && (isNumber(e.state) || e.device_class === "illuminance" || LUX.test(e.name + " " + e.id)) : (key === "cornice" ? ["light"] : ["light", "switch"]).includes(domainOf(e.id)) && !taken.includes(e.id) && !/\.radar_zones?_/.test(e.id));
  const list = cat.entities.filter(fits).map((e, i) => ({ e, i, r: rank(e) })).sort((a, b) => a.r - b.r || a.i - b.i).map(({ e }) => {
    const area = areaOf(e, cat), now = key === "light" && e.state ? "now " + e.state : "";
    return { id: e.id, name: e.name, area, sub: [area, key === "cornice" && !dimmable(e, cat) && "cannot be dimmed", now, e.id].filter(Boolean).join(" \u00b7 ") };
  });
  return search(list, words, (x) => x.name + " " + x.area + " " + x.id, max);
}

// ---------------------------------------------------------------- the log
const WHO = ["switch", "change", "conflict"];
// The lines to show, each with who did it; a line that a later one corrects is marked.
function logLines(log, all) {
  return log.filter((e) => all || WHO.includes(e.kind)).map((e) => ({ ...e, who: e.kind === "switch" ? ORIGINS.app : e.kind === "change" || e.kind === "conflict" ? (ORIGINS[e.origin] || ORIGINS.unknown) + (e.name ? " \u201c" + e.name + "\u201d" : "") : "",
    corrected: log.some((x) => x !== e && x.fixes === e.ms && x.role === e.role) }));
}

function lampChip(l, active) {
  if (!l || !["show", "control", "paused"].includes(active)) return null;
  if (!l.available) return ["warn", "not reachable"];
  const pct = l.on && l.level ? " \u00b7 " + l.level + " %" : "";
  return l.would ? ["acc", "would be " + (l.on ? "on" : "off") + pct] : [l.on ? "on" : "off", (l.on ? "on" : "off") + pct];
}

export { ACTIVE, LABELS, LEVELS, LIMITS, MODES, ORIGINS, PLACES, ROLES, check, chosen, cleaned, essence, gone, lampChip, logLines, lostSensors, offer, placeOf, roleName, setPlace, useLines, usesOf, whyNoControl };

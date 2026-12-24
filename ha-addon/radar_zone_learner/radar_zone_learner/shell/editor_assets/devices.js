// The simple view of a zone's two lists: devices, and what each does when somebody enters and after everyone has left. Pure. It works on the
// same steps as the full editor. A list with anything it cannot show (a wait, an area, a notification) is never changed here.
import { LIMITS } from "./docmodel.js";
import { search, service } from "./steps.js";

const SWITCHED = [["turn_on", "Turn on"], ["turn_off", "Turn off"], ["toggle", "Toggle"]];
// Domain -> name of the group, choices [action, words, bit of supported_features], and what is chosen when a device is added: the first of the
// list it can do. Nothing is chosen where it could surprise or let somebody in: locks, covers, valves, alarms, heating, robots, buttons.
// careful: such an entity may switch anything, so its name is looked at first.
const KINDS = {
  light: { name: "Lights", act: SWITCHED, enter: ["turn_on"], leave: ["turn_off"] },
  switch: { name: "Switches", act: SWITCHED, enter: ["turn_on"], leave: ["turn_off"], careful: true },
  fan: { name: "Fans", act: SWITCHED, enter: ["turn_on"], leave: ["turn_off"] },
  media_player: { name: "Media players", act: [["media_play", "Play", 16384], ["media_pause", "Pause", 1], ["media_stop", "Stop", 4096], ["turn_on", "Turn on", 128], ["turn_off", "Turn off", 256]], leave: ["turn_off", "media_pause", "media_stop"] },
  scene: { name: "Scenes", act: [["turn_on", "Activate"]], enter: ["turn_on"], careful: true },
  script: { name: "Scripts", act: [["turn_on", "Run"], ["turn_off", "Stop"]], enter: ["turn_on"], careful: true },
  cover: { name: "Blinds, doors and gates", act: [["open_cover", "Open", 1], ["close_cover", "Close", 2], ["stop_cover", "Stop", 8]] },
  climate: { name: "Heating and cooling", act: [["turn_on", "Turn on", 256], ["turn_off", "Turn off", 128]] },
  humidifier: { name: "Humidifiers", act: SWITCHED, enter: ["turn_on"], leave: ["turn_off"] },
  water_heater: { name: "Water heaters", act: [["turn_on", "Turn on", 8], ["turn_off", "Turn off", 8]] },
  vacuum: { name: "Robot vacuums", act: [["start", "Start cleaning", 8192], ["pause", "Pause", 4], ["stop", "Stop", 8], ["return_to_base", "Go to the dock", 16]] },
  lawn_mower: { name: "Robot mowers", act: [["start_mowing", "Start mowing", 1], ["pause", "Pause", 2], ["dock", "Go to the dock", 4]] },
  lock: { name: "Locks", act: [["lock", "Lock"], ["unlock", "Unlock"]] },
  valve: { name: "Valves", act: [["open_valve", "Open", 1], ["close_valve", "Close", 2], ["stop_valve", "Stop", 8]] },
  alarm_control_panel: { name: "Alarms", act: [["alarm_arm_home", "Arm: at home", 1], ["alarm_arm_away", "Arm: away", 2], ["alarm_arm_night", "Arm: night", 4], ["alarm_disarm", "Disarm"]] },
  siren: { name: "Sirens", act: [["turn_on", "Turn on", 1], ["turn_off", "Turn off", 2]] },
  input_boolean: { name: "Helper switches", act: SWITCHED, enter: ["turn_on"], leave: ["turn_off"], careful: true },
  input_button: { name: "Buttons", act: [["press", "Press"]] },
  button: { name: "Buttons", act: [["press", "Press"]] },
};
const ORDER = Object.keys(KINDS), LEVELS = [5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100];
// Words that say a plain switch, scene or script opens, unlocks, disarms or heats something; the last ones are Russian.
const RISKY = /(^|[^a-z])(doors?|gates?|garage|locks?|unlock|valves?|alarms?|disarm|sirens?|open|opener|boiler|heater|oven|stove)([^a-z]|$)|\u0434\u0432\u0435\u0440|\u0432\u043e\u0440\u043e\u0442|\u0433\u0430\u0440\u0430\u0436|\u043a\u0430\u043b\u0438\u0442\u043a|\u0437\u0430\u043c\u043e\u043a|\u0437\u0430\u043c\u043a|\u043a\u043b\u0430\u043f\u0430\u043d|(^|[^\u0430-\u044f])\u043a\u0440\u0430\u043d|\u043e\u0445\u0440\u0430\u043d|\u0441\u0438\u0433\u043d\u0430\u043b\u0438\u0437|\u0441\u0438\u0440\u0435\u043d|\u043e\u0442\u043a\u0440\u044b|\u043a\u043e\u0442[\u0435\u0451]\u043b|\u043f\u043b\u0438\u0442\u0430/;

const domainOf = (id) => id.split(".")[0];
const kindOf = (id) => (Object.prototype.hasOwnProperty.call(KINDS, domainOf(id)) ? KINDS[domainOf(id)] : null);
const risky = (e) => !!(kindOf(e.id) || {}).careful && RISKY.test((e.name + " " + e.id).toLowerCase().replace(/_/g, " "));

// ---------------------------------------------------------------- what can be chosen
const services = new WeakMap();
function known(cat, id) {
  if (!services.has(cat)) services.set(cat, new Set(cat.services.map((s) => s.id)));
  return services.get(cat).has(id);
}

// [[action, words]] this entity can do. Without a catalogue, or for an entity that is not in it, everything its domain knows.
function choices(e, cat) {
  const k = kindOf(e.id), bits = typeof e.features === "number" ? e.features : null;
  if (!k) return [];
  return k.act.filter(([act, , bit]) => (!cat || known(cat, domainOf(e.id) + "." + act)) && (!bit || bits === null || (bits & bit) !== 0)).map(([act, words]) => [act, words]);
}

const dimmable = (e, cat) => domainOf(e.id) === "light" && Array.isArray(e.color_modes) && e.color_modes.some((m) => !["onoff", "unknown"].includes(m))
  && !!cat && ((service(cat, "light.turn_on") || { fields: [] }).fields.some((f) => f.key === "brightness_pct"));

function defaults(e, cat) {
  const k = kindOf(e.id) || {}, can = choices(e, cat).map((c) => c[0]), first = (list) => (!risky(e) && (list || []).find((a) => can.includes(a))) || "";
  return { enter: first(k.enter), leave: first(k.leave) };
}

// Every entity that can be chosen, with its area; sorted by area, kind and name. Made once for a catalogue: it can hold thousands.
const lists = new WeakMap();
function controllable(cat) {
  if (lists.has(cat)) return lists.get(cat);
  const areas = new Map(cat.areas.map((a) => [a.id, a.name])), devices = new Map(cat.devices.map((d) => [d.id, d])), out = [];
  for (const e of cat.entities) {
    const k = kindOf(e.id);
    if (!k || /\.radar_zones?_/.test(e.id) || !choices(e, cat).length) continue;                // the app's own switches are no devices of a room
    const area = e.area_id || (devices.get(e.device_id) || {}).area_id || "", areaName = areas.get(area) || "";
    out.push({ e, id: e.id, name: e.name, kind: k.name, order: ORDER.indexOf(domainOf(e.id)), area: areaName ? area : "", areaName });
  }
  const by = new Intl.Collator().compare;
  out.sort((a, b) => (!a.areaName - !b.areaName) || by(a.areaName, b.areaName) || a.order - b.order || by(a.name, b.name) || (a.id < b.id ? -1 : 1));
  lists.set(cat, out);
  return out;
}

// near: names of the room and the zone; the area of that name comes first.
function offer(cat, { q = "", area = null, kind = "" }, near, max) {
  const names = near.map((n) => n.trim().toLowerCase()).filter(Boolean), here = (x) => names.includes(x.areaName.toLowerCase());
  let list = controllable(cat).filter((x) => (area === null || x.area === area) && (!kind || x.kind === kind));
  if (names.length) list = [...list.filter(here), ...list.filter((x) => !here(x))];
  return search(list, q, (x) => x.name + " " + x.areaName + " " + x.kind + " " + x.id, max);
}

function stateText(e) {
  if (!e || !e.state) return "";
  if (["scene", "script", "button", "input_button"].includes(domainOf(e.id)) && e.state !== "unavailable") return "";
  return e.state.replace(/_/g, " ");
}

// ---------------------------------------------------------------- lists <-> devices
// One step as {id, act, pct}, or the words for why the simple view cannot show it.
function readStep(s) {
  if (s.delay_s !== undefined) return "a wait";
  const [domain, act] = s.action.split("."), k = kindOf(s.action), t = s.target || {}, ids = t.entity_id || [], data = Object.keys(s.data || {});
  if (!k || !k.act.some((a) => a[0] === act)) return "an action that is not in this view";
  if ((t.area_id || []).length || (t.device_id || []).length) return "an area or a device as the target";
  if (ids.length !== 1) return "one action for several targets";
  if (domainOf(ids[0]) !== domain) return "an action that is not in this view";
  const pct = s.action === "light.turn_on" && data.length === 1 ? s.data.brightness_pct : undefined;
  if (data.length && !(Number.isInteger(pct) && pct >= 1 && pct <= 100)) return "further settings of an action";
  return { id: ids[0], act, pct: pct ?? null };
}

// {items} in the order of the list, or {why}: then the list belongs to the full editor.
function readList(steps) {
  const items = [];
  for (const s of steps) {
    const x = readStep(s);
    if (typeof x === "string") return { why: x };
    if (items.some((y) => y.id === x.id)) return { why: "the same device twice" };
    items.push(x);
  }
  return { items };
}

// The devices of a zone: {rows: [{id, enter, leave}], why: {enter, leave}}. idle: devices whose two choices are "nothing" for now.
function devicesOf(z, idle = []) {
  const read = { enter: readList(z.enter.steps), leave: readList(z.leave.steps) }, rows = [];
  for (const ev of ["enter", "leave"]) for (const x of read[ev].items || []) {
    let r = rows.find((y) => y.id === x.id);
    if (!r) rows.push(r = { id: x.id, enter: null, leave: null });
    r[ev] = x;
  }
  for (const id of idle) if (!rows.some((r) => r.id === id)) rows.push({ id, enter: null, leave: null });
  return { rows, why: { enter: read.enter.why || "", leave: read.leave.why || "" } };
}

const mentions = (steps, id) => steps.some((s) => s.target && (s.target.entity_id || []).includes(id));

// The zone with another choice for one device: only its own step is changed, at its place; a new one goes to the end. act "": nothing.
function choose(z, ev, id, act, pct = null) {
  const steps = z[ev].steps, l = readList(steps);
  if (l.why) return z;
  const i = l.items.findIndex((x) => x.id === id), action = domainOf(id) + "." + act;
  const step = act && { action, target: { entity_id: [id] }, data: action === "light.turn_on" && pct ? { brightness_pct: pct } : {} };
  if (i < 0 && (!step || steps.length >= LIMITS.steps)) return z;
  const next = i < 0 ? [...steps, step] : step ? steps.map((s, j) => (j === i ? step : s)) : steps.filter((_, j) => j !== i);
  return { ...z, [ev]: { ...z[ev], steps: next } };
}

function addDevice(z, e, cat) {
  const d = defaults(e, cat);
  return choose(choose(z, "enter", e.id, d.enter), "leave", e.id, d.leave);
}
const removeDevice = (z, id) => choose(choose(z, "enter", id, ""), "leave", id, "");

export { LEVELS, addDevice, choices, choose, controllable, defaults, devicesOf, dimmable, domainOf, kindOf, mentions, offer, removeDevice, risky, stateText };

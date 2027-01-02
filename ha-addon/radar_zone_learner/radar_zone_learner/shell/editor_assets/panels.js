// The tabs Live, Sensors, Map and Activity, and what the map shows in every tab (part C).
import { btn, chip, clock, field, h, input, note, seg, tick } from "./ui.js";
import { seenHeights, turn } from "./geom.js";
import { outline, shown } from "./suggest.js";
import { heatPanel, heatTools } from "./heatpanel.js";
import { LIMITS, covering, dropSource, homeBox, num, scaleOf } from "./docmodel.js";

const STATES = { occupied: ["on", "occupied"], held: ["held", "held"], free: ["off", "free"], unavailable: ["warn", "unavailable"], no_sensor: ["warn", "no sensor"], starting: ["off", "starting"] };
const SOURCES = { live: ["on", "live"], warming_up: ["held", "warming up"], silent: ["warn", "silent"], offline: ["warn", "offline"], off: ["off", "radar off"], disabled: ["off", "disabled"], waiting: ["held", "waiting for data"] };
const left = (s) => (s >= 60 ? Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0") : s + " s") + " left";

// A number typed by hand: the text stays as typed until the field is left; the document gets the number, NaN when it is none.
// ``stay``: is what was typed still wrong? Then it stays too.
function number(A, key, value, set, { stay, ...props } = {}) {
  const shown = A.raw[key] ?? (value === null || value === undefined || Number.isNaN(value) ? "" : String(Math.round(value * 100) / 100));
  return input(shown, (t) => { A.raw[key] = t; set(num(t)); A.render(); }, { inputmode: "decimal", ...props, class: "num " + (props.class || ""),
    onblur: () => { if (!Number.isNaN(num(A.raw[key])) && !(stay && stay())) { delete A.raw[key]; A.render(); } } });
}

const issues = (A, path) => A.issuesAt(path).map((x, i) => h("p", { class: x.level === "error" ? "bad small" : "held small", key: "issue:" + x.path + i }, x.text));

function zoneChip(z) {
  const s = z && STATES[z.state];
  if (!s) return null;
  return chip(s[0], s[1] + (z.state === "occupied" && z.people ? " \u00b7 " + z.people : "") + (z.state === "held" && z.left_s ? " \u00b7 " + left(z.left_s) : ""), z.state === "occupied");
}

const unsaved = (z) => z.id.startsWith("new") && chip("off", "not saved yet");

// ---------------------------------------------------------------- the map of a tab
const picture = (A) => A.blobUrl || (A.doc.picture.sha ? "./picture.png?v=" + encodeURIComponent(A.doc.picture.sha) : null);

function sourceShapes(A, edit) {
  return A.doc.sources.filter((s) => s.enabled || edit).map((s) => {
    const live = A.sourceLive(s.id), info = A.sourceInfo(s.id), pose = A.pose(s), old = A.state.map && A.state.map.sources.find((x) => x.id === s.id);
    const same = info && info.pose && old && Math.round(s.pose.x_cm) === old.pose.x_cm && Math.round(s.pose.y_cm) === old.pose.y_cm && turn(pose.heading_deg, info.pose.heading_deg) < 0.5
      && old.range_cm === s.range_cm && old.fov_deg === s.fov_deg;
    return { id: s.id, name: s.name, pose, range_cm: s.range_cm, fov_deg: s.fov_deg, sector: same ? info.sector_cm : null, beam2: s.beam2 && s.enabled ? { ...s.beam2, seen: live && live.beam2 } : null, edit: edit && A.srcSel === s.id, sel: edit && A.srcSel === s.id,
      cls: !s.enabled ? "off" : live && ["silent", "offline"].includes(live.state) ? "bad" : "good" };
  });
}

const zoneClass = (A, z) => ({ occupied: "on", held: "held", free: "off", starting: "off", unavailable: "na", no_sensor: "na" })[(A.zoneLive(z.id) || {}).state] || "off";

function ignored(A) {
  return A.state.sources.flatMap((s) => {
    const src = A.doc.sources.find((x) => x.id === s.id);
    return src ? (s.ignore || []).map((g) => ({ ...g, pose: A.pose(src), name: src.name })) : [];
  });
}

function heats(A, kind, only) {
  if (!A.heatOn) return [];
  return A.doc.sources.filter((s) => !only || s.id === only).map((s) => ({ pose: A.pose(s), data: A.heatOf(s.id, kind) })).filter((q) => q.data);
}

// A saved picture that is mostly not home (its frame was drawn around a whole screenshot): the part with floor, rooms, zones and sensors, in
// pixels, or null. It is made from what was saved last, so that it stands still while something is changed. The picture itself stays as it is.
const homes = new WeakMap();
function home(A) {
  const m = A.state && A.state.map;
  if (A.wiz || !A.doc || !m || !m.floor || m.picture.sha !== A.doc.picture.sha) return null;
  if (!homes.has(m)) homes.set(m, homeBox(m));
  return homes.get(m);
}

function base(A) {
  const p = A.doc.picture, m = 0.015 * Math.max(p.w, p.h);
  return { w: p.w, h: p.h, box: (!A.whole && home(A)) || [-m, -m, p.w + 2 * m, p.h + 2 * m], k: p.px_per_m / 100, picture: picture(A), scale: p.scale_from !== "guess", onkey: A.key, label: "Map of the home" };
}

const named = (A, more) => A.doc.rooms.map((r, i) => ({ i, box: r.box_px, name: r.name, ...more }));

function scene(A) {
  const o = base(A), tab = A.wiz ? { 3: "map", 4: "sensors", 5: "zones" }[A.wiz.step] : A.tab;
  if (tab === "zones") {
    const z = A.sel && !A.tool ? A.zone(A.sel) : null;
    return { ...o, heats: heats(A, "presence"), sources: sourceShapes(A), draft: A.draft, rect: A.rect,
      zones: [...A.doc.zones.filter((x) => x.id !== A.sel), ...A.doc.zones.filter((x) => x.id === A.sel)].map((x) => ({ ...x, cls: x.id === A.sel ? "edit" : zoneClass(A, x) })),
      places: A.sel || A.tool ? [] : A.state.learned_places, suggested: z || A.tool ? [] : shown(A).map((p) => ({ ...p, poly_cm: outline(A, p), sel: p.id === A.sugSel })), edit: z && { poly_cm: z.poly_cm, corner: A.corner, more: z.poly_cm.length < LIMITS.corners } };
  }
  if (tab === "sensors") return { ...o, heats: A.srcSel ? heats(A, "walk", A.srcSel) : heats(A, "walk"), rooms: named(A), sources: sourceShapes(A, true), ignore: ignored(A), zones: A.doc.zones.map((z) => ({ ...z, cls: "faint" })) };
  if (tab === "map") return { ...o, rooms: sizeShapes(A), rect: A.rect, measure: A.tool === "measure" ? A.points : null };
  return { ...o, rooms: named(A), sources: sourceShapes(A), ignore: ignored(A), zones: A.doc.zones.map((z) => ({ ...z, cls: zoneClass(A, z) })), cells: tab === "activity" && A.hm.layer ? A.heatmap() : null, people: A.live ? A.live.people : [] };
}

function sizeShapes(A) {
  const pic = A.doc.picture, known = pic.scale_from !== "guess";
  const m = (v, key, word, px) => A.raw[key] || (v > 0 ? v : null) ? (v > 0 ? Math.round(v * 100) / 100 + " m" : "?") : known ? "\u2248 " + (px / pic.px_per_m).toFixed(1) + " m" : word;
  return A.doc.rooms.map((r, i) => ({ i, box: r.box_px, name: r.name, outline: true, dims: true, sel: r.id === A.roomSel, wText: m(r.w_m, r.id + "w_m", "width ?", r.box_px[2] - r.box_px[0]), hText: m(r.h_m, r.id + "h_m", "length ?", r.box_px[3] - r.box_px[1]) }));
}

function tools(A) {
  return [tabTools(A), home(A) && btn(A.whole ? "Show only the home" : "Show the whole picture", () => { A.whole = !A.whole; A.render(); }, "sm ghost", { "aria-pressed": String(!!A.whole) })];
}

function tabTools(A) {
  const tab = A.wiz ? { 3: "map", 4: "sensors", 5: "zones" }[A.wiz.step] : A.tab, hint = (t) => h("span", { class: "mut small" }, t);
  const heat = (t) => A.doc.sources.some((s) => /^s\d/.test(s.id)) && btn(t, () => { A.heatOn = !A.heatOn; A.render(); }, "sm" + (A.heatOn ? " sel" : ""), { "aria-pressed": String(A.heatOn) });
  const cancel = btn("Cancel", () => { A.leaveTool(); A.render(); }, "sm ghost");
  if (tab === "zones") {
    if (A.tool === "draw") {
      return [btn("Undo point", () => { A.draft = A.draft.slice(0, -1); A.render(); }, "sm", { disabled: !A.draft.length }),
        btn("Close zone", () => A.closeDraft(), "sm pri", { disabled: A.draft.length < 3 }), cancel];
    }
    if (A.tool === "rect") return [hint("Drag from one corner to the opposite one."), cancel];
    if (A.sel && A.zone(A.sel)) {
      const z = A.zone(A.sel);
      return [btn("Add corner", A.addCorner, "sm", { disabled: z.poly_cm.length >= LIMITS.corners }),
        A.corner !== null && btn("Remove corner", () => A.dropCorner(A.corner), "sm", { disabled: z.poly_cm.length <= 3 }), hint("Drag a corner, or the whole zone. The small dot on an edge adds a corner.")];
    }
    return [btn("Draw zone", () => A.useTool("draw"), "sm pri"), btn("Rectangle", () => A.useTool("rect"), "sm"), heat("Show where people were")];
  }
  if (tab === "sensors") {
    if (A.tool === "place") return [hint("Tap the spot where \u201c" + A.placing.node_prefix + "\u201d hangs, or drag from there to where it looks."), cancel];
    return [heat("Show where people walked"), hint(A.srcSel ? "Drag the dot to where the sensor hangs, drag the ring to where it looks." : "Tap a sensor to move it.")];
  }
  if (tab === "map") {
    return [btn("Room sizes", () => { A.cancelTool(); A.render(); }, "sm" + (!A.tool ? " sel" : "")), btn("Two points", () => A.useTool("measure"), "sm" + (A.tool === "measure" ? " sel" : "")),
      btn("Mark a room", () => A.useTool("room"), "sm" + (A.tool === "room" ? " sel" : "")),
      hint(A.tool === "measure" ? "Tap two points whose distance you know." : A.tool === "room" ? "Drag from one corner of the room to the opposite one." : "Tap a room to find it in the list.")];
  }
  if (tab === "activity") return heatTools(A);
  return [chip("on", "occupied"), chip("held", "held"), chip("off", "free"), chip("warn", "no sensor"), hint("Red dot: a person now.")];
}

// ---------------------------------------------------------------- Live and Activity
function problems(A) {
  const out = [], act = A.state.actions || {};
  if (A.live && A.live.paused) out.push(note("held", h("b", null, "All actions are paused."), " Zones still work as sensors. ", btn("Resume", () => A.pause(false), "sm")));
  if (act.available === false) out.push(note("info", h("b", null, "Actions are off. "), act.reason));
  for (const p of (A.live && A.live.problems) || []) {
    out.push(h("div", { class: "note warn", key: p.id }, h("b", null, p.text), " ", p.why, " ",
      p.zone && A.zone(p.zone) && btn("Open the zone", () => { A.tab = "zones"; A.sel = p.zone; A.render(); }, "sm"),
      !p.zone && p.source && btn("Open the sensor", () => { A.tab = "sensors"; A.srcSel = p.source; A.render(); }, "sm")));
  }
  return out;
}

function log(A, list, empty) {
  if (!list.length) return h("p", { class: "mut small" }, empty);
  return h("ul", { class: "log" }, list.map((e) => h("li", { key: e.id }, h("time", null, clock(e.ms, A.now())), h("span", { class: e.level === "warning" ? "bad" : "" }, e.text, e.why && h("span", { class: "why" }, e.why)))));
}

function adjusted(A, list) {
  if (!list.length) return h("p", { class: "mut small" }, "Nothing yet. When a leave delay or an ignored spot is adjusted from what the sensors saw, it is listed here with the reason.");
  return h("ul", { class: "log" }, list.map((e) => h("li", { key: e.id, class: e.undone ? "gone" : "" }, h("time", null, clock(e.ms, A.now())), h("span", { class: "grow" }, e.text, h("span", { class: "why" }, e.why)),
    e.undone ? chip("off", "undone") : e.can_undo && btn("Undo", () => A.undoAdjust(e.id), "sm"))));
}

const STEP = { ok: "\u2713", failed: "\u2715", running: "\u2026", waiting: "\u25cb", skipped: "\u2013" };
function runCard(A, r) {
  const z = A.zone(r.zone), until = r.state === "waiting" && r.resume_ms ? ", goes on at " + clock(r.resume_ms, A.now()) : "";
  const word = { waiting: "waiting", running: "running", ok: "done", failed: "failed", cancelled: "cancelled", skipped: "skipped" }[r.state] || r.state;
  return h("div", { class: "card", key: "run" + r.id }, h("div", { class: "row" }, h("h4", { class: "grow" }, (z ? z.name : r.zone) + (r.event === "enter" ? ": entered" : ": left") + (r.test ? " (test)" : "")),
    chip(r.state === "ok" ? "on" : r.state === "failed" ? "warn" : ["waiting", "running"].includes(r.state) ? "held" : "off", word)), until && h("p", { class: "small mut" }, "Started " + clock(r.started_ms, A.now()) + until),
  r.held && h("p", { class: "small mut" }, "Waits while somebody is there until its conditions are true. " + r.held),
  h("ul", { class: "stepsrun" }, r.steps.map((s) => h("li", { class: s.state }, h("span", { class: "mark" }, STEP[s.state] || ""), h("span", null, s.text, s.error && h("span", { class: "why bad" }, s.error))))));
}

const runsNow = (A) => ((A.live && A.live.runs) || []).filter((r) => ["waiting", "running"].includes(r.state));

function livePanel(A) {
  const L = A.live, busy = A.doc.zones.filter((z) => (A.zoneLive(z.id) || {}).state === "occupied").map((z) => z.name), n = L ? L.people.length : 0, bad = problems(A);
  return [bad.length > 0 && h("div", { key: "bad" }, h("h2", null, "Something needs attention"), bad),
    h("h2", null, "Now"), h("p", null, L ? (n ? n + (n === 1 ? " person" : " people") + " seen." : "Nobody is seen.") + (busy.length ? " Occupied: " + busy.join(", ") + "." : "") : "Loading\u2026"),
    !A.doc.zones.length && note("info", "No zones yet. Mark a place where somebody stays: a sofa, a desk, a bed. ", btn("Draw a zone", () => { A.tab = "zones"; A.sel = null; A.useTool("draw"); }, "sm")),
    A.doc.zones.map((z) => { const l = A.zoneLive(z.id); return h("div", { class: "card", key: z.id }, h("div", { class: "row" }, h("h4", { class: "grow" }, z.name), l ? zoneChip(l) : unsaved(z)), h("p", { class: "small" }, l ? l.why : unsaved(z) && "It starts when you save.")); }),
    runsNow(A).length > 0 && [h("h3", null, "Running"), runsNow(A).map((r) => runCard(A, r))],
    h("h3", null, "What happened"), log(A, ((L && L.activity) || []).slice(0, 8), "Nothing yet."),
    (L && L.adjusted.length > 0) && [h("h3", null, "Adjusted by itself"), adjusted(A, L.adjusted.slice(0, 5))],
    btn("All activity", () => { A.tab = "activity"; A.render(); }, "sm ghost")];
}

// The same two switches as in Home Assistant. Both are off again after every start of the app.
function remotePanel(A) {
  const s = A.live && A.live.switches;
  return s && [h("h3", null, "Access for a script"),
    tick(s.live, "Map live data", (v) => A.switches({ live: v })), h("p", { class: "small mut" }, "Sends what the map shows (people, zones and their settings) to a sensor in Home Assistant."),
    tick(s.control, "Map remote control", (v) => A.switches({ control: v })), h("p", { class: "small mut" }, "Lets a script turn a radar on the map and change zones. Whoever may publish on your MQTT broker can use it: switch it off when you are done. Both are off again after every start of the app.")];
}

function activityPanel(A) {
  const L = A.live || { activity: [], adjusted: [], runs: [], paused: false };
  return [h("div", { class: "row" }, h("h2", { class: "grow" }, "Activity"), btn(L.paused ? "Resume actions" : "Pause all actions", () => A.pause(!L.paused), "sm")),
    problems(A), L.runs.length > 0 && [h("h3", null, "Lists of actions"), L.runs.map((r) => runCard(A, r))],
    h("h3", null, "What happened"), log(A, L.activity, "Nothing yet."),
    h("h3", null, "Adjusted by itself"), adjusted(A, L.adjusted),
    h("p", { class: "small mut" }, "Only leave delays (never below what you typed), ignored spots and the direction of a sensor left on \u201cAuto\u201d are adjusted. Zones and actions are never moved, added or deleted."),
    heatPanel(A), remotePanel(A),
    h("p", { class: "small" }, h("a", { href: "./status" }, "Status of the learner")), h("p", { class: "small mut" }, "Version " + A.state.version)];
}

// ---------------------------------------------------------------- Sensors
// The room the distances are measured in: the chosen one, else the nearest. In centimetres on the map; the whole picture when no room is marked.
function wallsOf(A, s) {
  const c = A.doc.picture.px_per_m / 100, x = s.pose.x_cm * c, y = s.pose.y_cm * c, far = (r) => Math.hypot(Math.max(r.box_px[0] - x, x - r.box_px[2], 0), Math.max(r.box_px[1] - y, y - r.box_px[3], 0));
  const r = A.doc.rooms.find((m) => m.id === A.more[s.id + "room"]) || [...A.doc.rooms].sort((a, b) => far(a) - far(b) || 0)[0];
  return r ? { id: r.id, x: r.box_px[0] / c, y: r.box_px[1] / c } : { id: "", x: 0, y: 0 };
}

function placeFields(A, s, set) {
  const w = wallsOf(A, s), pin = () => { A.more[s.id + "room"] = w.id; }, at = (key, from) => number(A, s.id + key, Math.round(s.pose[key] - from), (n) => { pin(); set({ [key]: n === null ? NaN : n + from }); }, { "aria-label": key === "x_cm" ? "From the left wall, cm" : "From the upper wall, cm" });
  const opt = (key, label) => field(label, number(A, s.id + key, s.pose[key], (n) => set({ [key]: n })));
  const known = Number.isFinite(s.pose.height_cm) && Number.isFinite(s.pose.tilt_deg), see = known && [100, 200, 300].map((d) => [d / 100, ...seenHeights(s.pose.height_cm, s.pose.tilt_deg, d)]);
  const say = ([m, lo, hi]) => m + " m away: " + (hi <= 0 ? "nothing above the floor" : (lo < 1 ? "from the floor" : "from " + Math.round(lo / 5) * 5 + " cm") + (hi > 250 ? " to the ceiling" : " up to " + Math.round(hi / 5) * 5 + " cm"));
  const blind = known && see.filter(([, lo, hi]) => hi < 60 || lo > 130).map(([m]) => m + " m");
  return [A.doc.rooms.length > 0 && field("Measured in", h("select", { class: "inp", value: w.id, onchange: (e) => { A.more[s.id + "room"] = e.target.value; delete A.raw[s.id + "x_cm"]; delete A.raw[s.id + "y_cm"]; A.render(); } }, A.doc.rooms.map((r) => h("option", { value: r.id }, r.name)))),
    h("div", { class: "row" }, field(w.id ? "From the left wall, cm" : "From the left edge, cm", at("x_cm", w.x)), field(w.id ? "From the upper wall, cm" : "From the upper edge, cm", at("y_cm", w.y))),
    h("div", { class: "row" }, opt("height_cm", "Height over the floor, cm"), opt("tilt_deg", "Tilt down, \u00b0")),
    h("p", { class: "small mut" }, "Left and upper as on the map. Tilt: 0 looks straight ahead, 90 straight down. With the height the distances are worked out along the floor; the tilt only tells what the radar can see."),
    known && note(blind.length ? "warn" : "info", h("b", null, "What it sees up and down (about): "), see.map(say).join("; ") + ".", blind.length > 0 && " At " + blind.join(", ") + " it looks past the body of a person.")];
}

function beamFields(A, s) {
  const b = s.beam2, live = (A.sourceLive(s.id) || {}).beam2, set = (p) => A.editSource(s.id, (x) => ({ ...x, beam2: { ...x.beam2, ...p } })), n = (v, k = 1) => (v === null ? NaN : v * k);
  const pose = A.pose(s), inside = b && A.doc.zones.filter((z) => covering({ ...z, sources: "auto" }, [{ ...s, enabled: true, range_cm: b.range_cm, fov_deg: b.fov_deg }], () => ({ ...pose, heading_deg: pose.heading_deg + b.turn_deg })).length).map((z) => z.name);
  const says = live && (live.state === null ? "It sends no data." : live.state === 0 ? "It sees nobody." : [live.moving_cm && "moving at " + (live.moving_cm / 100).toFixed(1) + " m", live.still_cm && "still at " + (live.still_cm / 100).toFixed(1) + " m"].filter(Boolean).join(", ") || "Somebody is there, it gives no distance.");
  return [tick(!!b, "Show the beam of the LD2412 on this board", (v) => A.editSource(s.id, (x) => ({ ...x, beam2: v ? { turn_deg: 45, range_cm: 300, fov_deg: 150 } : null }))),
    b && h("div", { class: "row" }, field("Turned to the right, \u00b0", number(A, s.id + "b2turn", b.turn_deg, (v) => set({ turn_deg: n(v) }))), field("LD2412 range, m", number(A, s.id + "b2range", b.range_cm / 100, (v) => set({ range_cm: n(v, 100) }))),
      field("LD2412 view, \u00b0", number(A, s.id + "b2fov", b.fov_deg, (v) => set({ fov_deg: n(v) })))),
    b && h("p", { class: "small mut" }, "Seen from the LD2454; a minus turns it to the left. It covers: " + (inside.length ? inside.join(", ") : "no zone") + ". The arc on the map is the distance it reports (solid: moving, dotted: still), not a spot: this radar does not know the direction. The beam is a drawing only and switches nothing."),
    b && says && h("p", { class: "small" }, h("b", null, "LD2412 now: "), says)];
}

const WAY = ["up", "up and right", "right", "down and right", "down", "down and left", "left", "up and left"];

function sensorCard(A, s, i) {
  const live = A.sourceLive(s.id), info = A.sourceInfo(s.id), est = info && info.estimate, st = live && SOURCES[live.state], sel = A.srcSel === s.id, pose = A.pose(s), saved = /^s\d/.test(s.id);
  const set = (p) => A.editSource(s.id, (x) => ({ ...x, pose: { ...x.pose, ...p } })), head = ((Math.round(pose.heading_deg) % 360) + 360) % 360, places = info && info.has_positions === false ? false : true;
  const good = est && est.status === "found", off = good && s.pose.heading_mode === "hand" && est.heading_deg !== null && turn(est.heading_deg, s.pose.heading_deg) > 3;
  const top = h("div", { class: "row" }, sel ? h("h4", { class: "grow" }, s.name || "Sensor") : h("button", { type: "button", class: "plain grow", onclick: () => { A.srcSel = s.id; A.render(); } }, h("h4", null, s.name)),
    !s.enabled ? chip("off", "switched off") : st ? chip(st[0], st[1], live.state === "live") : !saved && chip("off", "not saved yet"));
  const sub = h("p", { class: "small mut" }, (s.type === "ld2454" ? "LD2454 radar" : s.type) + " \u00b7 " + s.node_prefix + (live && live.last_ms ? " \u00b7 last data " + ago(A.now() - live.last_ms) : ""));
  const why = live && live.why && s.enabled && h("p", { class: "small", key: "why" }, live.why);        // keyed: it comes and goes above the fields
  if (!sel) return h("div", { class: "card", key: s.id }, top, sub, why);
  return h("div", { class: "card sel", key: s.id }, top, sub, why, issues(A, "sources/" + i),
    field("Name", input(s.name, (t) => A.editSource(s.id, (x) => ({ ...x, name: t })), { maxlength: LIMITS.name })),
    places && placeFields(A, s, set),
    places && [h("div", { class: "f" }, h("span", null, "Direction it looks"), h("div", { class: "row wrap" },
      seg("Direction it looks", [["auto", "Auto"], ["hand", "By hand"]], s.pose.heading_mode, (v) => set({ heading_mode: v, heading_deg: pose.heading_deg })),
      number(A, s.id + "dir", head, (n) => set({ heading_deg: n === null ? NaN : n, heading_mode: "hand" }), { "aria-label": "Direction in degrees" }), h("span", { class: "mut small" }, "\u00b0 (" + (WAY[Math.round(head / 45) % 8] || "?") + " on the map)"))),
    h("div", { class: "f" }, h("span", null, "Left and right"), h("div", { class: "row" }, seg("Left and right", [["auto", "Auto"], ["no", "Normal"], ["yes", "Mirrored"]], s.pose.mirror_mode === "auto" ? "auto" : s.pose.mirror ? "yes" : "no",
      (v) => set(v === "auto" ? { mirror_mode: "auto" } : { mirror_mode: "hand", mirror: v === "yes" })))),
    est && saved && note(good ? "ok" : est.status === "too_little" || est.status === "no_floor" ? "held" : "warn", h("b", null, good ? "Direction found: " + est.heading_deg + "\u00b0" + (est.mirror ? ", mirrored. " : ", not mirrored. ") : {
      too_little: "Direction not checked yet. ", two_fit: "Two directions fit equally well. ", mirror_unclear: "Left and right cannot be told apart. ", no_fit: "No direction fits. ", no_floor: "The direction is set by hand. " }[est.status] || ""), est.text),
    off && note("held", "You set " + s.pose.heading_deg + "\u00b0 by hand; it stays. ", btn("Use " + est.heading_deg + "\u00b0", () => set({ heading_mode: "auto", heading_deg: est.heading_deg }), "sm")),
    !saved && s.pose.heading_mode === "auto" && note("info", "This is a first guess: towards the largest open floor. Turn the ring if it is wrong. When people have walked around for about 30 minutes, it is checked by itself.")],
    info && info.ignore && info.ignore.length > 0 && h("p", { class: "small mut" }, info.ignore.length + (info.ignore.length === 1 ? " spot is" : " spots are") + " ignored (dashed circles on the map): something shows up there that is not a person. It can be undone in Activity."),
    places && beamFields(A, s),
    h("details", { open: !!A.more[s.id], ontoggle: (e) => { A.more[s.id] = e.target.open; } }, h("summary", null, "More"),
      tick(s.enabled, "Use this sensor", (v) => A.editSource(s.id, (x) => ({ ...x, enabled: v }))),
      places && h("div", { class: "row" }, field("Range, m", number(A, s.id + "range", s.range_cm / 100, (n) => A.editSource(s.id, (x) => ({ ...x, range_cm: n === null ? NaN : n * 100 })))),
        field("Field of view, \u00b0", number(A, s.id + "fov", s.fov_deg, (n) => A.editSource(s.id, (x) => ({ ...x, fov_deg: n === null ? NaN : n })))))),
    h("div", { class: "row wrap" }, btn("Remove", () => { A.srcSel = null; A.dropUndo("\u201c" + s.name + "\u201d removed.", dropSource(A.doc, s.id)); }, "sm danger")));
}

const ago = (ms) => (ms < 60000 ? Math.max(0, Math.round(ms / 1000)) + " s ago" : ms < 3600000 ? Math.round(ms / 60000) + " min ago" : Math.round(ms / 3600000) + " h ago");

function sensorsPanel(A) {
  return [h("div", { class: "row" }, h("h2", { class: "grow" }, "Sensors"), btn("Add sensor", () => { A.sheet = { type: "sensor", prefix: "" }; A.render(); }, "sm", { disabled: A.doc.sources.length >= LIMITS.sources })),
    A.tool === "place" && note("info", "Tap the spot on the map where the sensor hangs."),
    !A.doc.sources.length && A.tool !== "place" && note("info", "No sensor on the map yet. Tap \u201cAdd sensor\u201d, then the spot where it hangs."),
    A.doc.sources.map((s, i) => sensorCard(A, s, i)),
    h("p", { class: "small mut" }, "Rooms without a sensor are fine: zones there show \u201cno sensor\u201d until one is added. Several sensors may look at the same place; a person seen by two is counted once.")];
}

// ---------------------------------------------------------------- Map: sizes of the rooms
function sizesPanel(A, drawn) {
  const pic = A.doc.picture, s = scaleOf(A.doc.rooms), points = pic.scale_from === "points";
  const set = (id, key, v) => A.rooms(A.doc.rooms.map((r) => (r.id === id ? { ...r, [key]: v } : r)));
  const out = [];
  if (A.tool === "measure") {
    const p = A.points, d = num(A.pointsM), px = p.length === 2 ? Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1]) : 0;
    out.push(h("div", { class: "card sel" }, h("h4", null, "Two points"), h("p", { class: "small" }, p.length < 2 ? "Tap two points on the map: the ends of a wall, a door to a window. The further apart, the better." : "How far apart are they?"),
      h("div", { class: "row" }, input(A.pointsM, (t) => { A.pointsM = t; A.render(); }, { inputmode: "decimal", class: "num", "aria-label": "Distance in metres" }), h("span", { class: "mut" }, "m"),
        btn("Set the scale", () => { A.cancelTool(); A.rescaleTo(px / d); }, "pri", { disabled: !(d > 0 && px > 5) }))));
  }
  const bad = (id, key) => !points && s && s.off.find((e) => A.doc.rooms[e.room].id === id && e.key === key);
  A.doc.rooms.forEach((r) => {
    const w = bad(r.id, "w_m"), l = bad(r.id, "h_m"), x = w || l, sel = r.id === A.roomSel;
    const est = (key) => (pic.scale_from !== "guess" ? ((r.box_px[key === "w_m" ? 2 : 3] - r.box_px[key === "w_m" ? 0 : 1]) / pic.px_per_m).toFixed(1) : "?");
    const size = (key, label, wrong) => field(label, number(A, r.id + key, r[key], (n) => set(r.id, key, n > 0 ? n : n === null ? null : NaN), { placeholder: est(key), disabled: !!drawn, class: wrong || Number.isNaN(r[key]) ? "err" : "" }));
    out.push(h("div", { class: "card" + (sel ? " sel" : ""), key: r.id, ref: sel && A.roomShown !== r.id ? (el) => { A.roomShown = r.id; el.scrollIntoView({ block: "nearest" }); } : null },
      h("div", { class: "row" }, input(r.name, (t) => A.set({ ...A.doc, rooms: A.doc.rooms.map((q) => (q.id === r.id ? { ...q, name: t } : q)) }), { maxlength: LIMITS.name, "aria-label": "Name of the room", class: "bare grow", onfocus: () => { A.roomSel = A.roomShown = r.id; A.render(); } }),
        btn("\u2715", () => { if (A.floorSrc && A.floorSrc.keep && r.part) { A.floorSrc.keep[r.part] = 0; A.floorSrc.ver = (A.floorSrc.ver || 0) + 1; } const before = A.doc;
          A.rooms(A.doc.rooms.filter((q) => q.id !== r.id)); A.say("\u201c" + r.name + "\u201d removed.", () => { if (r.part && A.floorSrc && A.floorSrc.keep) { A.floorSrc.keep[r.part] = 1; A.floorSrc.ver++; } A.set(before); }); }, "sm ghost x", { "aria-label": "Remove " + r.name, title: "This is not a room" })),
      h("div", { class: "row" }, size("w_m", "Width, m (left to right)", w), size("h_m", "Length, m (top to bottom)", l)),
      x && h("p", { class: "bad small" }, "This gives " + x.ppm.toFixed(0) + " pixels per metre" + (s.clash ? ", another number gives " : ", the other numbers give ") + x.other.toFixed(0) + ". Check it, or leave it empty."),
      (Number.isNaN(r.w_m) || Number.isNaN(r.h_m)) && h("p", { class: "bad small" }, "Type a number of metres, for example 4.2.")));
  });
  if (!A.doc.rooms.length) out.push(h("p", { class: "mut" }, "No rooms were found in this picture. Use \u201cTwo points\u201d, or \u201cMark a room\u201d and type its size."));
  out.push(A.tooWide() ? note("warn", "With these numbers the map would be more than 50 m wide. Check them.")
    : pic.scale_from === "guess" ? note("held", "Type at least one number. Until then the scale is not known.")
      : !points && s && s.clash ? note("warn", "These numbers do not fit each other, so the scale is not known for sure. Correct one of them, or leave it empty.")
      : note("info", h("b", null, "Scale: " + pic.px_per_m.toFixed(0) + " pixels per metre"), points ? ", from two points" : ", from " + s.used + (s.used === 1 ? " number" : " numbers") + (s.used - s.off.length > 1 ? " that agree within " + Math.max(1, Math.ceil(s.agree)) + " %" : ""),
        ". The whole map is " + (pic.w / pic.px_per_m).toFixed(1) + " \u00d7 " + (pic.h / pic.px_per_m).toFixed(1) + " m. The other sizes, the range of each sensor and the size of every zone follow from this.",
        points && s && btn("Use the room sizes instead", () => A.set({ ...A.doc, picture: { ...pic, scale_from: "guess" } }) || A.rooms(A.doc.rooms), "sm")));
  return out;
}

function mapPanel(A) {
  return [h("h2", null, "Map"), issues(A, "picture"), issues(A, "rooms"), h("p", { class: "small mut" }, "One number is enough; every further one makes the scale more exact. Sensors and zones keep their place on the picture."), sizesPanel(A),
    h("h3", null, "Picture"),
    A.doc.zones.length ? h("p", { class: "small mut" }, "The picture cannot be changed while there are zones on it: they would lie elsewhere. To start again, delete the map.")
      : btn("Other picture", () => { A.startWizard(); }, "sm"),
    A.state.map && h("p", null, btn("Delete map", A.deleteMap, "sm danger"))];
}

export { unsaved, activityPanel, base, issues, livePanel, mapPanel, number, runCard, scene, sensorsPanel, sizesPanel, tools, zoneChip };

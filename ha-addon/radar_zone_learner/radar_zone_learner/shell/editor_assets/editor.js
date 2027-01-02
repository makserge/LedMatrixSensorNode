// The editor (part C): its state, saving, the once-a-second reading and the gestures. What the tabs show is in panels.js, zones.js,
// room.js, wizard.js and sheets.js. The document is never changed in place: every edit makes a new A.doc, so that a gesture can be taken back.
import { read, send } from "./api.js";
import { firstHeading, floorReader, headingTo, makeFloor } from "./geom.js";
import { LIMITS, check, cleaned, copy, freshId, newSource, newZone, rescale, scaleOf } from "./docmodel.js";
import { MapView } from "./mapview.js";
import { btn, chip, draw, h } from "./ui.js";
import { activityPanel, livePanel, mapPanel, scene, sensorsPanel, tools } from "./panels.js";
import { zonesPanel } from "./zones.js";
import { picking } from "./devpanel.js";
import { foundPose, outline, reshape, shown, stretched } from "./suggest.js";
import { leaveSheet, sheet } from "./sheets.js";
import { forgetRoom, roomBar, roomDirty, roomPanel, roomPoll } from "./room.js";
import { startWizard, wizard, wizardStart, wizardMove, wizardEnd, wizardTap } from "./wizard.js";

const DRAFT = "rzl-map-draft", TABS = [["live", "Live"], ["zones", "Zones"], ["room", "Room"], ["sensors", "Sensors"], ["map", "Map"], ["activity", "Activity"]];
const root = document.getElementById("app");

const A = { state: null, live: null, cat: null, catBusy: null, catAt: 0, doc: null, rev: 0, savedJson: "", floorSrc: null, blob: null, blobUrl: null, tab: "live", sel: null,
  srcSel: null, roomSel: null, corner: null, tool: null, draft: [], rect: null, points: [], pointsM: "", placing: null, heatOn: true, heat: {}, hm: { layer: "", days: "7", part: "all" }, hmGot: {}, sheet: null, wiz: null, issues: [], saveErr: "",
  busy: "", toast: null, lost: false, theirs: false, raw: {}, units: {}, menu: null, more: {}, drag: null, restored: false, adv: {}, idle: {}, pick: null, whole: false, sug: { data: null, q: "", at: 0, busy: false, err: "", seq: 0, edits: {} }, sugSel: null, sugShow: null, room: null };

let queued = false;
A.render = () => {
  if (queued) return;
  queued = true;
  queueMicrotask(() => { queued = false; paint(); });
};

// ---------------------------------------------------------------- the document
const ppmOf = (doc) => Math.round(doc.picture.px_per_m * 1000) / 1000;
let floorMemo = {};
A.floor = (doc = A.doc) => {
  const src = A.floorSrc, ppm = ppmOf(doc);
  if (!src) return null;
  if (src.floor && src.ppm === ppm) return src.floor;
  if (floorMemo.src !== src || floorMemo.ppm !== ppm || floorMemo.ver !== src.ver) {
    let at = src.at;
    if (!at) { const f = floorReader(src.floor); at = (x, y) => f((x + 0.5) * 100 / src.ppm, (y + 0.5) * 100 / src.ppm); }
    floorMemo = { src, ppm, ver: src.ver, floor: makeFloor(at, doc.picture.w, doc.picture.h, ppm) };
  }
  return floorMemo.floor;
};
A.tooWide = () => Math.max(A.doc.picture.w, A.doc.picture.h) / A.doc.picture.px_per_m > 50;
A.clean = () => cleaned(A.doc, A.floor());
let dirtyMemo = {};
A.dirty = () => {
  if (!A.doc) return false;
  if (dirtyMemo.doc !== A.doc || dirtyMemo.saved !== A.savedJson) dirtyMemo = { doc: A.doc, saved: A.savedJson, yes: JSON.stringify(A.clean()) !== A.savedJson };
  return dirtyMemo.yes;
};

let draftTimer = null;
A.set = (doc) => {
  A.doc = doc;
  A.saveErr = "";
  if (A.toast && A.toast.undo) A.toast = null;                                  // it would take back this change too
  keepSoon();
  A.render();
};
function keepSoon() { clearTimeout(draftTimer); draftTimer = setTimeout(keepDraft, 400); }
function keepDraft() {
  try {
    if (A.doc && (A.dirty() || A.draft.length)) localStorage.setItem(DRAFT, JSON.stringify({ rev: A.rev, map: A.clean(), step: A.wiz ? A.wiz.step : null, corners: A.draft }));
    else localStorage.removeItem(DRAFT);
  } catch (e) { /* no storage: the changes live as long as the page */ }
}
A.zone = (id) => A.doc.zones.find((z) => z.id === id);
A.editZone = (id, fn) => {
  const i = A.doc.zones.findIndex((z) => z.id === id);
  if (i < 0) return;
  A.issues = A.issues.filter((x) => !x.path.startsWith("zones/" + i + "/"));
  A.set({ ...A.doc, zones: A.doc.zones.map((z) => (z.id === id ? fn(z) : z)) });
};
A.editSource = (id, fn) => {
  const i = A.doc.sources.findIndex((s) => s.id === id);
  A.issues = A.issues.filter((x) => !x.path.startsWith("sources/" + i + "/"));
  A.set({ ...A.doc, sources: A.doc.sources.map((s) => (s.id === id ? fn(s) : s)) });
};
A.dropUndo = (text, doc) => {                       // something was removed: it can be brought back for a while
  const before = A.doc;
  A.issues = [];
  A.set(doc);
  A.say(text, () => { A.set(before); });
};
A.say = (text, undo) => {
  const t = { text, undo };
  A.toast = t;
  setTimeout(() => { if (A.toast === t) { A.toast = null; A.render(); } }, undo ? 9000 : 4500);
  A.render();
};

// Typed sizes give the scale; sensors and zones stay where they are on the picture.
A.rooms = (rooms) => {
  const doc = { ...A.doc, rooms }, s = scaleOf(rooms);
  A.issues = A.issues.filter((x) => !/^(picture|rooms)\b/.test(x.path));
  if (doc.picture.scale_from === "points") A.set(doc);
  else if (s) A.set(rescale(doc, s.ppm, "rooms"));
  else if (doc.picture.scale_from === "rooms") A.set({ ...doc, picture: { ...doc.picture, scale_from: "guess" } });
  else A.set(doc);
};

A.rescaleTo = (ppm) => { A.issues = A.issues.filter((x) => !x.path.startsWith("picture")); A.set(rescale(A.doc, ppm, "points")); };
A.startWizard = () => { A.cancelTool(); startWizard(A); A.render(); };

// The pose in force: what the app found where the owner left it to the app, else what is drawn here.
// ``plain``: without what was found for a sensor that is not saved yet.
A.pose = (s, plain) => {
  const st = A.state && A.state.sources.find((x) => x.id === s.id), old = A.state && A.state.map && A.state.map.sources.find((x) => x.id === s.id), p = s.pose;
  if (!st || !st.pose || !old) {
    const f = plain ? null : foundPose(A, s);
    return f ? { ...p, heading_deg: p.heading_mode === "auto" ? f.heading_deg : p.heading_deg, mirror: p.mirror_mode === "auto" ? f.mirror : p.mirror } : p;
  }
  const same = (k, m) => p[m] === "auto" && old.pose[m] === "auto" && Math.round(p[k]) === Math.round(old.pose[k]);
  return { ...p, heading_deg: same("heading_deg", "heading_mode") ? st.pose.heading_deg : p.heading_deg, mirror: same("mirror", "mirror_mode") ? st.pose.mirror : p.mirror };
};
A.sourceInfo = (id) => (A.state && A.state.sources.find((s) => s.id === id)) || null;
A.sourceLive = (id) => (A.live && A.live.sources.find((s) => s.id === id)) || null;
A.zoneLive = (id) => (A.live && A.live.zones.find((z) => z.id === id)) || null;
A.now = () => (A.live && A.live.now_ms) || (A.state && A.state.now_ms) || Date.now();

function adopt(map, rev) {
  A.rev = rev;
  A.floorSrc = map && map.floor ? { floor: map.floor, ppm: ppmOf(map) } : null;
  A.doc = map ? copy(map) : null;
  if (!map) forgetRoom(A);
  A.savedJson = map ? JSON.stringify(A.clean()) : "";
  if (A.blobUrl) { URL.revokeObjectURL(A.blobUrl); A.blobUrl = null; }
  if (A.toast && A.toast.undo) A.toast = null;
  A.blob = null; A.theirs = false; A.raw = {}; A.points = [];
  if (A.sheet && A.sheet.zone && !(A.doc && A.zone(A.sheet.zone))) A.sheet = null;      // its zone was deleted elsewhere
  if (A.sel && !(A.doc && A.zone(A.sel))) A.sel = null;
  if (A.srcSel && !(A.doc && A.doc.sources.some((s) => s.id === A.srcSel))) A.srcSel = null;
}

A.discard = () => {
  A.issues = []; A.saveErr = ""; A.cancelTool();
  adopt(A.state.map, A.state.rev);
  keepDraft();
  if (!A.doc) startWizard(A);
  A.render();
};

A.refresh = async () => {
  const r = await read("api/state");
  if (r.status !== 200) { lost(r); return false; }
  A.lost = false;
  const s = r.body, was = A.dirty(), wizardOpen = !!A.wiz;
  A.state = s;
  if (s.rev !== A.rev && !A.busy) {
    // an open form keeps the list it edits: the other map is taken when it is closed, or saving asks what to do
    if (was || wizardOpen || (A.sheet && ["action", "cond", "wait"].includes(A.sheet.type))) A.theirs = true;
    else { adopt(s.map, s.rev); if (!A.doc) startWizard(A); }
  }
  A.render();
  return true;
};

// ---------------------------------------------------------------- saving
A.save = async (force = false) => {
  if (A.busy) return false;
  const bad = check(A.doc, A.tooWide());
  if (bad.length) { A.issues = bad; A.saveErr = "Not saved."; showIssue(bad[0]); return false; }
  if (document.activeElement) document.activeElement.blur();                    // what is typed from here on would be lost
  A.busy = "Saving\u2026"; A.issues = []; A.saveErr = ""; A.render();
  const done = (text) => { A.busy = ""; A.saveErr = text; A.render(); return false; };
  if (A.blob) {
    const p = await send("api/picture", A.blob);
    if (p.status !== 200) return done("Picture not accepted: " + p.body.text);
    A.doc = { ...A.doc, picture: { ...A.doc.picture, sha: p.body.sha } };
  }
  const sent = A.clean(), r = await send("api/map", { rev: A.rev, force, map: sent });
  if (r.status === 409) {
    A.sheet = { type: "conflict", text: r.body.text };
    return done("Not saved.");
  }
  if (r.status !== 200) {
    A.issues = Array.isArray(r.body.issues) ? r.body.issues : [];
    const first = A.issues.find((x) => x.level === "error");
    if (first) showIssue(first);
    if (!r.status) A.lost = true;
    return done("Not saved. " + (r.body.text || ""));
  }
  const at = (list, id) => list.findIndex((x) => x.id === id), z = at(sent.zones, A.sel), s = at(sent.sources, A.srcSel), first = !A.state.map;
  sent.zones.forEach((x, i) => {                                                                // new1 has its real id now, and its open parts go with it
    const now = r.body.map.zones[i];
    if (!now || now.id === x.id) return;
    for (const m of [A.adv, A.idle, A.more, A.units]) { if (x.id in m) m[now.id] = m[x.id]; delete m[x.id]; }
    if (A.pick && A.pick.zone === x.id) A.pick.zone = now.id;
  });
  if (z >= 0 && r.body.map.zones[z]) A.sel = r.body.map.zones[z].id;
  if (s >= 0 && r.body.map.sources[s]) A.srcSel = r.body.map.sources[s].id;
  A.state = { ...A.state, map: r.body.map, rev: r.body.rev };
  adopt(r.body.map, r.body.rev);
  A.issues = r.body.issues || [];
  A.busy = ""; A.lost = false;
  if (A.wiz) { A.wiz = null; if (first) { A.tab = "live"; A.sel = null; } }
  keepDraft();
  A.say(A.issues.length ? "Saved. " + A.issues[0].text : "Saved.");
  await A.refresh();
  live();
  return true;
};

function showIssue(x) {
  const m = /^(zones|sources)\/(\d+)/.exec(x.path);
  if (m) {
    const it = A.doc[m[1]][+m[2]];
    if (it && m[1] === "zones") { A.sel = it.id; if (A.wiz) A.wiz.step = 5; else A.tab = "zones"; }
    if (it && m[1] === "sources") { A.srcSel = it.id; if (A.wiz) A.wiz.step = 4; else A.tab = "sensors"; }
    if (it && m[1] === "zones" && /\/(enter|leave)\/(steps|conditions)/.test(x.path)) { A.adv[it.id] = true; if (A.pick) A.pick.open = false; }
    if (it && /on_sensor_loss|margin_cm|sources/.test(x.path.slice(m[0].length))) A.more[it.id] = true;
    if (it && /range_cm|fov_deg/.test(x.path)) A.more[it.id] = true;
  } else if (/^(picture|rooms|floor)/.test(x.path)) { if (A.wiz) A.wiz.step = 3; else A.tab = "map"; }
  A.render();
}
A.issuesAt = (path) => A.issues.filter((x) => x.path === path || x.path.startsWith(path + "/"));

A.test = (id, event) => {
  const run = async () => {
    A.sheet = null;
    if (A.dirty()) {
      const i = A.doc.zones.findIndex((z) => z.id === id);
      if (!await A.save()) return;
      id = A.doc.zones[i].id;
    }
    const r = await send("api/test", { zone: id, event });
    if (r.status === 202) A.say("The actions are running."); else A.say("Not run: " + r.body.text);
    live();
  };
  A.sheet = { type: "test", zone: id, event, run };
  A.render();
};
A.switches = async (want) => {
  const r = await send("api/switches", want);
  if (r.status === 200) { if (A.live) A.live.switches = { live: r.body.live, control: r.body.control, heat: r.body.heat }; } else A.say(r.body.text);
  A.render();
};
A.pause = async (on) => {
  const r = await send("api/actions/pause", { on });
  if (r.status === 200) { A.state.actions.paused = r.body.paused; if (A.live) A.live.paused = r.body.paused; } else A.say(r.body.text);
  A.render();
};
A.undoAdjust = async (id) => {
  const r = await send("api/learn/undo", { id });
  if (r.status === 200) A.say("Undone. It will not be tried again."); else A.say(r.body.text);
  await A.refresh(); live();
};
A.deleteMap = () => {
  A.sheet = { type: "confirm", title: "Delete the map?", text: "The picture, all zones with their actions and all sensors on the map are removed. The zones' sensors disappear from Home Assistant. What the app learned before the map stays.",
    ok: "Delete map", danger: true, run: async () => {
      A.sheet = null;
      const r = await send("api/map/delete", { rev: A.rev });
      if (r.status !== 200) { A.say(r.body.text); return; }
      A.state = { ...A.state, map: null };
      A.sel = A.srcSel = null; A.issues = [];
      adopt(null, 0); keepDraft();
      startWizard(A); await A.refresh();
      if (A.state) A.rev = A.state.rev;
      A.theirs = false; A.render();
    } };
  A.render();
};
A.scan = async () => {
  const r = await send("api/scan", {});
  if (r.status !== 202) { A.say(r.body.text); return; }
  A.state.scanning = true; A.render();
  for (let i = 0; i < 12 && A.state.scanning; i++) {
    await new Promise((ok) => setTimeout(ok, 1500));
    if (!await A.refresh()) return;
  }
};

// ---------------------------------------------------------------- reading
// Read again when it is older than a minute: a script or an integration added meanwhile appears without a reload of the page.
A.loadCat = async (fresh = false) => {
  if (A.catBusy) { await A.catBusy; if (!fresh) return; }                                                  // "Try again" during a reading asks once more
  if (A.catBusy) return A.catBusy;
  if (A.cat && A.cat.ok && !fresh && Date.now() - A.catAt < 60000) return;
  A.catBusy = readCat(fresh);
  try { await A.catBusy; } finally { A.catBusy = null; A.render(); }
};
async function readCat(fresh) {
  const r = await read("api/catalog" + (fresh ? "?fresh=1" : ""), 30000), good = r.status === 200 && r.body.ok;
  A.catAt = Date.now();
  if (good || !(A.cat && A.cat.ok)) A.cat = good ? r.body : { ok: false, text: r.body.text || "The actions of Home Assistant cannot be read now.", services: [], entities: [], devices: [], areas: [] };
}                                                                                                           // else: the older list is better than none
A.catalog = () => (A.cat && A.cat.ok ? A.cat : null);

A.heatOf = (id, kind) => {
  if (!/^s\d+$/.test(id)) return null;
  const key = id + "/" + kind, have = A.heat[key];
  if (!have || Date.now() - have.at > 60000) {
    A.heat[key] = { at: Date.now(), data: have ? have.data : null };
    read("api/heat?source=" + id + "&kind=" + kind).then((r) => { if (r.status === 200 && Array.isArray(r.body.cells)) { A.heat[key].data = r.body; A.render(); } });
  }
  return A.heat[key].data;
};

// The chosen heat map, read again every minute. Counts are drawn on the scale of seconds: once is a minute.
A.heatmap = () => {
  const c = A.hm, key = c.layer + "/" + c.days + "/" + c.part, have = A.hmGot[key];
  if (!have || Date.now() - have.at > 60000) {
    const mine = A.hmGot[key] = { at: Date.now(), data: have ? have.data : null }, f = c.layer === "seen" ? 1 : 60;
    read("api/heatmap?layer=" + c.layer + "&days=" + c.days + "&part=" + c.part).then((r) => { if (r.status === 200 && Array.isArray(r.body.cells)) { mine.data = { ...r.body, cells: r.body.cells.map(([x, y, n]) => [x, y, n * f]) }; A.render(); } });
  }
  return A.hmGot[key].data;
};
A.dropHeat = () => {
  A.sheet = { type: "confirm", title: "Delete the heat maps?", text: "Everything that was collected for them goes. The map, the zones and what was learned stay.",
    ok: "Delete heat maps", danger: true, run: async () => {
      A.sheet = null;
      const r = await send("api/heatmap/delete", {});
      A.hmGot = {};
      A.say(r.status === 200 ? "Heat maps deleted." : r.body.text);
      A.render();
    } };
  A.render();
};

function lost(r) { A.lost = r.status === 0 || r.status >= 502; A.render(); }

let asking = false, stateAt = 0;
async function live() {
  if (asking || !A.state) return;
  asking = true;
  const r = await read("api/live", 8000);
  asking = false;
  if (r.status !== 200) { lost(r); return; }
  const back = A.lost;
  A.lost = false;
  A.live = r.body;
  const waiting = A.theirs && !A.sheet && !A.wiz && !A.dirty();
  if (!A.busy && (back || waiting || r.body.rev !== A.state.rev || Date.now() - stateAt > 60000)) { stateAt = Date.now(); await A.refresh(); }
  A.render();
}

// ---------------------------------------------------------------- zones and sensors on the map
A.cancelTool = () => { A.tool = null; A.draft = []; A.rect = null; A.placing = null; };
A.leaveTool = () => {                               // by the owner's hand: corners he has set can be brought back
  const corners = A.tool === "draw" ? A.draft : [], tab = A.tab, step = A.wiz && A.wiz.step;
  A.cancelTool();
  if (!corners.length) return;
  keepSoon();
  A.say("The outline with " + corners.length + (corners.length === 1 ? " corner" : " corners") + " was dropped.", () => {
    if (A.wiz) A.wiz.step = step; else A.tab = tab;
    A.cancelTool(); A.sel = null; A.tool = "draw"; A.draft = corners; keepSoon(); A.render();
  });
};
A.useTool = (t) => { const same = A.tool === t; A.leaveTool(); if (!same) A.tool = t; A.render(); };
const k = () => A.doc.picture.px_per_m / 100;
A.addZone = (polyCm, name) => {
  if (A.doc.zones.length >= LIMITS.zones) { A.say("There can be at most " + LIMITS.zones + " zones."); return; }
  const z = newZone(A.doc, polyCm, name);
  A.cancelTool();
  for (const m of [A.adv, A.idle, A.more, A.units]) delete m[z.id];                 // an id of a new zone that was dropped comes again
  A.pick = null;
  A.sel = z.id; A.corner = null; A.fresh = z.id;
  if (!A.wiz) A.tab = "zones";
  A.set({ ...A.doc, zones: [...A.doc.zones, z] });
};
A.closeDraft = () => { if (A.draft.length > 2) A.addZone(A.draft.map((p) => [p[0] / k(), p[1] / k()])); };
A.addRoom = (box) => {
  if (A.doc.rooms.length >= LIMITS.rooms) return;
  const id = freshId(A.doc.rooms);
  A.roomSel = id;
  A.set({ ...A.doc, rooms: [...A.doc.rooms, { id, name: "Room " + (A.doc.rooms.length + 1), box_px: box.map(Math.round), w_m: null, h_m: null }] });
};
A.place = (found) => { A.sheet = null; A.cancelTool(); A.tool = "place"; A.placing = found; if (!A.wiz) A.tab = "sensors"; A.render(); };

function clamp(p) { return [Math.min(A.doc.picture.w, Math.max(0, p[0])), Math.min(A.doc.picture.h, Math.max(0, p[1]))]; }
// Onto the same height or the same line as another corner when it is close: most furniture is rectangular.
function snap(p, others) {
  const near = 7 * view.k, q = clamp(p);
  for (const o of others) if (o && Math.abs(o[0] - q[0]) < near) { q[0] = o[0]; break; }
  for (const o of others) if (o && Math.abs(o[1] - q[1]) < near) { q[1] = o[1]; break; }
  return q;
}
function putSensor(p) {
  const c = k(), q = clamp(p), pic = A.doc.picture, s = newSource(A.doc, A.placing, q[0] / c, q[1] / c, 0);
  s.pose.heading_deg = firstHeading(q[0] / c, q[1] / c, floorReader(A.floor()), pic.w / c, pic.h / c, s.range_cm, s.fov_deg);
  A.cancelTool(); A.srcSel = s.id;
  A.set({ ...A.doc, sources: [...A.doc.sources, s] });
  return s.id;
}
A.dropCorner = (i) => {
  const z = A.zone(A.sel);
  if (!z || z.poly_cm.length <= 3) return false;
  A.corner = null;
  A.dropUndo("Corner removed.", { ...A.doc, zones: A.doc.zones.map((x) => (x.id === z.id ? { ...x, poly_cm: x.poly_cm.filter((_, j) => j !== i) } : x)) });
  return true;
};
A.addCorner = () => {
  const p = A.zone(A.sel).poly_cm, len = (i) => Math.hypot(p[i][0] - p[(i + 1) % p.length][0], p[i][1] - p[(i + 1) % p.length][1]);
  if (p.length >= LIMITS.corners) return;
  let i = 0;
  for (let j = 1; j < p.length; j++) if (len(j) > len(i)) i = j;
  insertCorner(i); A.corner = i + 1; A.render();
};
function insertCorner(i) {
  A.editZone(A.sel, (z) => {
    const p = z.poly_cm, q = p[(i + 1) % p.length];
    return { ...z, poly_cm: [...p.slice(0, i + 1), [(p[i][0] + q[0]) / 2, (p[i][1] + q[1]) / 2], ...p.slice(i + 1)] };
  });
}

A.on = (tab) => (A.wiz ? { 4: "sensors", 5: "zones" }[A.wiz.step] === tab : A.tab === tab);
const hooks = {
  redraw: () => A.render(),
  tap(p, hit) {
    if (A.busy) return;
    if (A.wiz && A.wiz.step < 4 && wizardTap(A, p, hit)) return;
    if (A.tool === "draw") {
      if (hit === "first" && A.draft.length > 2) A.closeDraft();
      else if (A.draft.length >= LIMITS.corners) A.say("A zone has at most " + LIMITS.corners + " corners.");
      else {
        const last = A.draft[A.draft.length - 1], q = snap(p, [last, A.draft[0]]);
        if (!last || Math.hypot(q[0] - last[0], q[1] - last[1]) > 6 * view.k) { A.draft = [...A.draft, q]; keepSoon(); }      // a double click is one corner
      }
    } else if (A.tool === "place") putSensor(p);
    else if (A.tool === "measure") A.points = A.points.length > 1 ? [clamp(p)] : [...A.points, clamp(p)];
    else if (!A.tool && A.tab === "room" && !A.wiz) return;                              // the map only shows there: a tap does not lead away from the settings
    else if (!A.tool && hit) {
      const [what, id] = hit.split(":");
      if (what === "zone") { A.sel = id; A.corner = null; if (!A.wiz) A.tab = "zones"; else if (A.wiz.step === 4) A.sel = null; }
      else if (what === "sensor" || what === "dot") { A.srcSel = id; if (!A.wiz) A.tab = "sensors"; }
      else if (what === "corner") A.corner = +id;
      else if (what === "sug") A.sugSel = A.sugShow = id;
      else if (what === "room") A.roomSel = A.doc.rooms[+id].id;
    } else if (!A.tool) A.corner = null;
    A.render();
  },
  start(hit, p) {
    if (A.busy) return false;
    if (A.wiz && A.wiz.step < 4) { const r = wizardStart(A, hit, p); if (r !== null) return r; }
    const [what, id] = (hit || "").split(":"), before = A.doc;
    const go = (d) => { A.drag = { before, from: p, tool: A.tool, ...d }; return true; };
    if (A.tool === "rect" || A.tool === "room") { A.rect = [...clamp(p), ...clamp(p)]; return go({ kind: "rect" }); }
    if (A.tool === "place") { const placing = A.placing; return go({ kind: "ring", id: putSensor(p), placing }); }
    if (what === "measure") return go({ kind: "measure", i: +id, points: A.points });
    if (A.tool) return false;
    if (((what === "sug" && id === A.sugSel) || what === "sugsize") && A.on("zones")) {      // one that is not chosen: the map moves                  // a suggested place: its size and spot, before it is added
      const place = shown(A).find((x) => x.id === (what === "sug" ? id : A.sugSel));
      if (!place) return false;
      A.sugSel = place.id;
      return go({ kind: what, id: place.id, i: +id, poly: outline(A, place), was: A.sug.edits[place.id] });
    }
    if (what === "corner") { A.corner = +id; return go({ kind: "corner", i: +id }); }
    if (what === "mid") {
      if (A.zone(A.sel).poly_cm.length >= LIMITS.corners) return false;
      insertCorner(+id); A.corner = +id + 1;
      return go({ kind: "corner", i: +id + 1 });
    }
    if (what === "zone" && id === A.sel && A.on("zones")) return go({ kind: "zone", poly: A.zone(id).poly_cm });
    if (what === "dot" || what === "ring") {
      const s = A.doc.sources.find((x) => x.id === id);
      return go({ kind: what, id, pose: A.pose(s) });
    }
    return false;
  },
  move(p) {
    const d = A.drag, c = A.doc && k();
    if (!d) return;
    if (d.wizard) { wizardMove(A, p); return; }
    const q = clamp(p);
    if (d.kind === "rect") A.rect = [A.rect[0], A.rect[1], q[0], q[1]];
    else if (d.kind === "measure") A.points = A.points.map((x, i) => (i === d.i ? q : x));
    else if (d.kind === "corner") {
      const z = A.zone(A.sel), n = z.poly_cm.length, s = snap(p, [z.poly_cm[(d.i + n - 1) % n], z.poly_cm[(d.i + 1) % n]].map((x) => [x[0] * c, x[1] * c]));
      A.editZone(z.id, (x) => ({ ...x, poly_cm: x.poly_cm.map((o, i) => (i === d.i ? [s[0] / c, s[1] / c] : o)) }));
    } else if (d.kind === "zone") {
      const xs = d.poly.map((o) => o[0] * c), ys = d.poly.map((o) => o[1] * c), pic = A.doc.picture;
      const dx = Math.min(pic.w - Math.max(...xs), Math.max(-Math.min(...xs), p[0] - d.from[0])), dy = Math.min(pic.h - Math.max(...ys), Math.max(-Math.min(...ys), p[1] - d.from[1]));
      A.editZone(A.sel, (x) => ({ ...x, poly_cm: d.poly.map((o) => [o[0] + dx / c, o[1] + dy / c]) }));
    } else if (d.kind === "sug") {
      const xs = d.poly.map((o) => o[0] * c), ys = d.poly.map((o) => o[1] * c), pic = A.doc.picture;
      const dx = Math.min(pic.w - Math.max(...xs), Math.max(-Math.min(...xs), p[0] - d.from[0])), dy = Math.min(pic.h - Math.max(...ys), Math.max(-Math.min(...ys), p[1] - d.from[1]));
      reshape(A, d.id, d.poly.map((o) => [o[0] + dx / c, o[1] + dy / c]));
    } else if (d.kind === "sugsize") reshape(A, d.id, stretched(d.poly, d.i, [q[0] / c, q[1] / c]));
    else if (d.kind === "dot") A.editSource(d.id, (s) => ({ ...s, pose: { ...s.pose, x_cm: q[0] / c, y_cm: q[1] / c } }));
    else if (d.kind === "ring") {
      const s = A.doc.sources.find((x) => x.id === d.id), x = s.pose.x_cm * c, y = s.pose.y_cm * c;
      if (Math.hypot(p[0] - x, p[1] - y) > 12 * view.k) A.editSource(d.id, (o) => ({ ...o, pose: { ...o.pose, heading_deg: headingTo(x, y, p[0], p[1]), heading_mode: d.placing ? o.pose.heading_mode : "hand" } }));      // corrected by the owner: it stays
    }
    A.render();
  },
  end() {
    const d = A.drag;
    A.drag = null;
    if (!d) return;
    if (d.wizard) { wizardEnd(A, d); return; }
    if (d.kind === "rect") {
      const b = A.rect, box = [Math.min(b[0], b[2]), Math.min(b[1], b[3]), Math.max(b[0], b[2]), Math.max(b[1], b[3])], c = k(), least = 14 * view.k;
      A.rect = null;
      if (box[2] - box[0] < least || box[3] - box[1] < least) A.say("That was very small. Drag from one corner to the opposite one.");
      else if (d.tool === "room") { A.cancelTool(); A.addRoom(box); }
      else A.addZone([[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]]].map((p) => [p[0] / c, p[1] / c]));
    }
    if ((d.kind === "zone" || d.kind === "dot") && A.doc !== d.before) A.say(d.kind === "zone" ? "Zone moved." : "Sensor moved.", () => { A.set(d.before); });
    A.render();
  },
  cancel() {
    const d = A.drag;
    A.drag = null; A.rect = null;
    if (!d) return;
    if (d.wizard) { d.undo(); return; }
    if (d.kind === "sug" || d.kind === "sugsize") { if (d.was) reshape(A, d.id, d.was); else delete A.sug.edits[d.id]; }
    if (d.points) A.points = d.points;
    if (d.placing) { A.tool = "place"; A.placing = d.placing; A.srcSel = null; }
    if (d.before) A.set(d.before);
  },
  hold(hit) { return hit.startsWith("corner:") && !A.tool && !!A.zone(A.sel) && A.dropCorner(+hit.slice(7)); },
};
const view = new MapView(hooks);
A.view = view;

A.key = (e) => {
  if (!A.doc || A.busy) return;
  const step = e.shiftKey ? 25 : 5, d = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
  const c = k(), hold = (x, y) => { const q = clamp([x * c, y * c]); return [q[0] / c, q[1] / c]; };
  if (e.key === "+" || e.key === "=") view.zoomAt(1.3);
  else if (e.key === "-") view.zoomAt(1 / 1.3);
  else if (d && A.on("zones") && A.sel && A.corner !== null) A.editZone(A.sel, (z) => ({ ...z, poly_cm: z.poly_cm.map((p, i) => (i === A.corner ? hold(p[0] + d[0], p[1] + d[1]) : p)) }));
  else if (d && A.on("sensors") && A.srcSel) A.editSource(A.srcSel, (s) => { const q = hold(s.pose.x_cm + d[0], s.pose.y_cm + d[1]); return { ...s, pose: { ...s.pose, x_cm: q[0], y_cm: q[1] } }; });
  else if ((e.key === "Delete" || e.key === "Backspace") && A.on("zones") && A.sel && A.corner !== null) A.dropCorner(A.corner);
  else return;
  e.preventDefault();
};
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (A.sheet) { if (!A.sheet.busy) leaveSheet(A); } else if (A.tool) A.leaveTool(); else if (A.room && A.room.pick) A.room.pick = null; else A.menu = null;
  A.render();
});

document.addEventListener("input", () => { if (A.sheet && A.sheet.leaving) { A.sheet.leaving = false; A.render(); } });      // he goes on typing

document.addEventListener("focusin", (e) => {                                   // the open list of a search closes when another field is used
  if (A.sheet && A.sheet.open && e.target.matches("input,textarea,select") && e.target.getAttribute("role") !== "combobox") { A.sheet.open = null; A.render(); }
});

// ---------------------------------------------------------------- the frame of the page
function topChip() {
  if (A.lost) return chip("warn", "Connection lost", true);
  const all = A.live ? A.live.sources.filter((s) => s.state !== "disabled") : [], up = all.filter((s) => s.state === "live").length;
  const state = !all.length ? null : up === all.length && up ? chip("on", up + (up === 1 ? " sensor live" : " sensors live"), true)
    : chip(all.some((s) => ["silent", "offline"].includes(s.state)) ? "warn" : "held", up + " of " + all.length + " sensors live", true);
  const open = !A.wiz && (A.dirty() || roomDirty(A));
  return [open && chip("held", A.dirty() ? "Unsaved changes" : "Room: unsaved"), h("span", { class: open ? "hide-ph" : "" }, state)];
}

let barShown = null;
function saveBar() {
  const room = A.tab === "room" && !A.wiz && roomBar(A);                                      // the room light is saved apart from the map
  if (room) { barShown = true; return room; }
  if (A.wiz || (!A.dirty() && !A.saveErr) || (A.drag && !barShown)) return barShown = null;           // never under a finger that drags
  barShown = true;
  const text = A.saveErr ? A.saveErr + (A.issues.filter((x) => x.level === "error").length > 1 ? " " + A.issues.filter((x) => x.level === "error").length + " things to correct." : "")
    : A.theirs ? "Somebody else saved the map meanwhile. Saving will ask what to do." : A.restored ? "Changes you had not saved are back." : "Nothing runs until you save.";
  return h("div", { class: "foot", key: "save" }, h("span", { class: A.saveErr ? "bad small" : "mut small", role: "status" }, text),
    h("span", { class: "row" }, btn("Discard", () => { A.sheet = { type: "confirm", title: "Discard your changes?", text: "The map goes back to what was saved last.", ok: "Discard", danger: true, run: () => { A.sheet = null; A.restored = false; A.discard(); } }; A.render(); }),
      btn(A.busy || "Save", () => { A.restored = false; A.save(); }, "pri", { disabled: !!A.busy })));
}

function tabBar(cls) {
  return h("nav", { class: cls }, TABS.map(([id, t]) => h("button", { type: "button", class: "tab" + (A.tab === id ? " sel" : ""), "data-tab": id, "aria-current": A.tab === id ? "page" : null,
    onclick: () => { if (A.tab !== id) { A.leaveTool(); A.menu = null; } else if (id === "zones") A.sel = null; A.tab = id; side.top = true; A.render(); roomPoll(A); } }, t)));
}

const side = { el: null, top: false, ref: (el) => { side.el = el; } };
let place = "";
function paint() {
  if (!A.state) {
    draw(root, [h("p", { class: "loading", key: "load" }, A.lost ? "Connection to the app lost, trying again\u2026" : "Loading\u2026")]);
    return;
  }
  if (!A.doc && !A.wiz) startWizard(A);
  const over = () => [A.sheet && sheet(A), A.toast && h("div", { class: "toast" + (barShown && !A.wiz ? " up" : ""), role: "status", key: "toast" }, h("span", null, A.toast.text), A.toast.undo && btn("Undo", () => { const t = A.toast; A.toast = null; t.undo(); }, "sm")),
    A.busy && h("div", { class: "busy", key: "busy" })];
  let body, now;
  if (A.wiz) { body = wizard(A, side.ref, (s) => view.draw(s)); now = "wiz" + A.wiz.step + A.sel; } else {
    const panel = { live: livePanel, zones: zonesPanel, room: roomPanel, sensors: sensorsPanel, map: mapPanel, activity: activityPanel }[A.tab];
    now = A.tab + "/" + (A.tab === "zones" ? A.sel : "");
    body = [h("div", { class: "body", key: "main" }, h("div", { class: "mapbox" }, view.draw(scene(A)), h("div", { class: "tools" }, tools(A), view.zoomButtons())),
      h("div", { class: "side", ref: side.ref }, panel(A))), saveBar(), tabBar("bottabs")];
  }
  draw(root, [h("div", { class: "app" + (A.tool || (A.drag && A.drag.tool) ? " drawing" : "") + (picking(A) ? " picking" : "") + (A.tab === "room" && !A.wiz ? " roomtab" : ""), key: "app" }, h("header", { class: "top" }, h("b", null, "Radar zones"), A.wiz ? h("span", { class: "mut hide-ph" }, "Set-up") : tabBar("tabs"), h("span", { class: "sp" }), topChip()),
    A.lost && h("div", { class: "strip", role: "alert", key: "lost" }, "Connection to the app lost, trying again; your changes are kept in this browser."),
    body, over())]);
  if ((place !== now || side.top) && side.el) side.el.scrollTop = 0;
  place = now; side.top = false;
}

// ---------------------------------------------------------------- start
root.replaceChildren();
A.keepDraft = keepDraft;
function restore() {
  let d = null;
  try { d = JSON.parse(localStorage.getItem(DRAFT)); } catch (e) { d = null; }
  if (!d || !d.map || !d.map.picture || !Array.isArray(d.map.zones) || !Array.isArray(d.map.sources) || !Array.isArray(d.map.rooms)) return;
  if (!A.state.map && !d.map.picture.sha) return;
  A.floorSrc = d.map.floor ? { floor: d.map.floor, ppm: ppmOf(d.map) } : null;
  A.doc = copy(d.map); A.rev = d.rev;
  const corners = Array.isArray(d.corners) ? d.corners.filter((p) => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite)) : [];
  if (!A.dirty() && !corners.length) { keepDraft(); return; }
  A.restored = true; A.theirs = d.rev !== A.state.rev;
  if (!A.state.map) startWizard(A, Math.max(3, d.step || 3));
  if (corners.length) { A.cancelTool(); A.sel = null; A.tool = "draw"; A.draft = corners; if (!A.wiz) A.tab = "zones"; }
}

async function begin() {
  if (!await A.refresh()) { setTimeout(begin, 2000); return; }
  stateAt = Date.now();
  adopt(A.state.map, A.state.rev);
  if (!A.doc) startWizard(A);
  try { restore(); } catch (e) { adopt(A.state.map, A.state.rev); }
  A.render();
  live();
  const again = () => { if (document.visibilityState === "visible") { live(); roomPoll(A); } };
  setInterval(again, 1000);
  document.addEventListener("visibilitychange", again);
  window.addEventListener("beforeunload", keepDraft);
}
begin();

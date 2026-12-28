// The tab Room: one decision for the three lamps of a room (docs/ROOM_LIGHT_CONTRACT.md). It has its own settings and its own "Save", apart
// from the map. Sentences about what happens and why come from the app and are shown as they are.
import { read, send } from "./api.js";
import { btn, chip, clock, field, h, input, note, seg, select, tick } from "./ui.js";
import { copy } from "./docmodel.js";
import { number } from "./panels.js";
import { ACTIVE, LABELS, LEVELS, LIMITS, MODES, PLACES, ROLES, check, chosen, cleaned, essence, gone, lampChip, logLines, lostSensors, offer, placeOf, roleName, setPlace, useLines, usesOf, whyNoControl } from "./room_model.js";

const DRAFT = "rzl-room-draft";
const fresh = () => ({ data: null, form: null, defaults: null, uses: [], live: null, mapRev: null, err: "", asking: false, theirs: false, restored: false, issues: [], saveErr: "", busy: false,
  open: null, more: false, pick: null, all: false, long: null, fails: 0 });
const state = (A) => (A.room = A.room || fresh());
const saved = (A) => (A.state && A.state.map) || null;

// ---------------------------------------------------------------- reading
function takeAnswer(A, body) {
  const R = state(A), first = !R.data;
  R.data = body.settings; R.defaults = body.defaults; R.uses = body.uses || []; R.err = ""; R.mapRev = A.state.rev;
  if (body.live) R.live = body.live;
  if (R.open === null) R.open = !chosen(R.data).length;
  if (first) restore(A);
}

function restore(A) {
  const R = state(A);
  let d = null;
  try { d = JSON.parse(localStorage.getItem(DRAFT)); } catch (e) { d = null; }
  const s = d && d.settings;
  if (!s || !s.lamps || !ROLES.every(([r]) => s.lamps[r] && Array.isArray(s.lamps[r].labels)) || !Array.isArray(s.desk_zones) || !Array.isArray(s.bed_zones) || !s.levels) return;
  if (essence(s) === essence(R.data)) { keep(A); return; }
  R.form = { ...s, rev: d.rev }; R.open = true; R.restored = true; R.theirs = d.rev !== R.data.rev;
}

function keep(A) {
  const R = state(A);
  try {
    if (roomDirty(A)) localStorage.setItem(DRAFT, JSON.stringify({ rev: R.form.rev, settings: R.form }));
    else localStorage.removeItem(DRAFT);
  } catch (e) { /* no storage: the changes live as long as the page */ }
}

// Called once a second, and when the tab opens. Nothing is asked while another tab is shown.
async function roomPoll(A, again = false) {
  if (A.tab !== "room" || A.wiz || !A.state) return;
  const R = state(A);
  if (R.asking || R.busy || (R.err && !again)) return;
  if (!A.cat && !A.catBusy) A.loadCat();                                            // the names of the lamps
  R.asking = true;
  const whole = !R.data || R.mapRev !== A.state.rev || R.stale, r = await read(whole ? "api/room" : "api/room/live", 8000);
  R.asking = false;
  if (A.room !== R || R.busy) return;                                                // the map was deleted, or something was saved meanwhile
  if (r.status !== 200) {
    if (r.status && !R.data) R.err = r.body.text || "The room light cannot be read now.";
    else if (!r.status) A.lost = true;
    else R.fails++;
    A.render();
    return;
  }
  R.fails = 0;
  if (whole) {
    const old = R.data, was = old && old.rev;
    R.stale = false;
    takeAnswer(A, r.body);
    if (R.form && was !== null && R.data.rev !== R.form.rev) {
      if (!roomDirty(A)) R.form = null;
      else if (R.form.rev === was && essence(old) === essence(R.data)) { R.form = { ...R.form, rev: R.data.rev }; keep(A); }         // only the mode is new
      else R.theirs = true;
    }
  } else {
    R.live = r.body;
    if (r.body.rev !== R.data.rev) R.stale = true;
  }
  A.render();
}

const formOf = (R) => R.form || R.data;
const roomDirty = (A) => { const R = A.room; return !!(R && R.data && R.form && essence(R.form) !== essence(R.data)); };
function forgetRoom(A) {                                                             // the map is gone: its zones get new numbers later
  A.room = null;
  try { localStorage.removeItem(DRAFT); } catch (e) { /* no storage */ }
}

// ---------------------------------------------------------------- changing
function edit(A, fn, path) {
  const R = state(A);
  R.form = fn(R.form || copy(R.data));
  R.saveErr = "";
  if (path) R.issues = R.issues.filter((x) => x.path !== path && !x.path.startsWith(path + "/") && !path.startsWith(x.path + "/"));
  keep(A);
  A.render();
}
const dropRaw = (A) => { for (const k of Object.keys(A.raw)) if (k.startsWith("room:")) delete A.raw[k]; };

function discard(A) {
  const R = state(A);
  Object.assign(R, { form: null, issues: [], saveErr: "", theirs: false, restored: false, pick: null, stale: true });
  dropRaw(A); keep(A); A.render(); roomPoll(A);
}

async function post(A, path, body) {
  const R = state(A);
  R.busy = true; A.busy = "Saving\u2026"; A.render();
  const r = await send(path, body);
  R.busy = false; A.busy = "";
  if (!r.status) A.lost = true;
  return r;
}

async function save(A, rev) {
  const R = state(A);
  if (A.busy) return;
  R.issues = check(R.form, saved(A));
  if (R.issues.length) { R.open = true; if (R.issues.some((x) => x.path.includes("/labels/"))) R.more = true; R.saveErr = "Not saved. " + R.issues[0].text; R.show = true; A.render(); return; }
  if (document.activeElement) document.activeElement.blur();
  R.saveErr = "";
  const mine = R.form, base = rev === undefined ? R.form.rev : rev, r = await post(A, "api/room", { rev: base, settings: { ...cleaned(R.form, saved(A)), mode: R.data.mode, rev: base } }), b = r.body;
  if (r.status === 200) {
    const more = R.form !== mine;                                                       // typed while it was being saved
    Object.assign(R, { data: b.settings, form: more ? { ...R.form, rev: b.settings.rev } : null, issues: b.issues || [], theirs: false, restored: false, stale: true, pick: null });
    if (!more) dropRaw(A);
    keep(A);
    A.say(R.issues.length ? "Saved. " + R.issues[0].text : "Saved.");
    roomPoll(A);
    return;
  }
  if (r.status === 409 && b.error === "conflict" && b.settings && b.settings.rev !== base && base === R.data.rev && essence(b.settings) === essence(R.data)) {
    R.data = b.settings; R.form = { ...R.form, rev: b.settings.rev };                    // only the mode was changed elsewhere, and a save keeps that
    keep(A);
    return save(A);
  }
  R.saveErr = "Not saved. " + (b.text || "");
  if (r.status === 409 && b.error === "conflict" && b.settings) {
    R.data = b.settings; R.theirs = true;
    A.sheet = { type: "confirm", title: "Somebody else changed the room light", text: (b.text ? b.text + " " : "") + "If you save yours, the other changes are lost. To see them first, cancel this and tap \u201cDiscard\u201d: that drops yours.",
      ok: "Save mine", danger: true, run: () => { A.sheet = null; save(A, b.settings.rev); } };
  } else if (r.status === 409 && Array.isArray(b.uses)) R.uses = b.uses;
  else if (Array.isArray(b.issues)) {
    R.issues = b.issues; R.open = true; R.show = true;
    if (R.issues.some((x) => x.path.includes("/labels"))) R.more = true;
    const first = R.issues.find((x) => x.level === "error");
    if (first) R.saveErr = "Not saved. " + first.text;
  }
  A.render();
}

async function setMode(A, mode) {
  const R = state(A);
  if (A.busy) return;
  const r = await post(A, "api/room/mode", { mode }), b = r.body;
  if (r.status === 200) {
    const next = b.settings;
    if (essence(next) === essence(R.data)) { if (R.form && R.form.rev === R.data.rev) R.form = { ...R.form, rev: next.rev }; } else if (R.form) R.theirs = true;       // only the mode is new, or somebody else changed more
    R.data = next;
    if (R.live) R.live = { ...R.live, mode: next.mode };                                  // the rest comes with the next reading
    R.stale = true; keep(A);
    const w = (b.issues || [])[0];
    A.say({ off: "The room light is off.", show: "It only shows what it would do.", control: "The app now switches the lamps." }[mode] + (w ? " " + w.text : ""));
    roomPoll(A);
    return;
  }
  if (Array.isArray(b.uses)) R.uses = b.uses;
  A.say("Not changed: " + (b.text || (b.issues || []).map((x) => x.text).join(" ")));
}

function askMode(A, mode) {
  const R = state(A);
  if (mode !== "control") { setMode(A, mode); return; }
  A.sheet = { type: "confirm", title: "Let the app switch the lamps?", ok: "Control the lamps", run: () => { A.sheet = null; setMode(A, "control"); },
    text: "It switches: " + chosen(R.data).map((x) => roleName(x.role)).join(", ") + ". A lamp you switch by hand is left alone until the room has been empty for " + R.data.empty_min + " minutes. "
      + (R.data.bed_zones.length ? "" : "No bed is chosen, so the sconce also comes on when somebody sleeps. ")
      + "Remove these lamps from your automations first. Scenes, scripts and groups that switch them cannot be seen from here: look at those yourself." };
  A.render();
}

async function giveBack(A, role) {
  const r = await post(A, "api/room/auto", { role });
  if (r.status !== 200) { A.say("Not done: " + (r.body.text || "")); return; }
  A.say(role ? roleName(role) + ": given back to auto." : "All lamps are given back to auto.");
  roomPoll(A);
}

// ---------------------------------------------------------------- the top: what is in force, now, the mode, the lamps
const problemCard = (p) => h("div", { class: "note " + (p.level === "info" ? "info" : "warn"), key: "p:" + p.id, "data-problem": p.id }, h("b", null, p.text), " ", p.why);

function nowCard(A, L) {
  if (!L || !L.now || L.active === "off") return null;
  const more = [PLACES[L.place], L.sleeper && "Somebody sleeps", L.quiet && "Kept dark by hand", L.empty && "The room is empty"].filter(Boolean);
  const lux = typeof L.lux === "number" ? Math.round(L.lux) + " lx" : "", light = L.dark === null ? lux : (L.dark ? "dark" : "not dark") + (lux ? " (" + lux + ")" : "") + (L.light_from === "sun" ? ", by the sun" : "");
  return h("div", { class: "card nowcard", key: "now", "data-now": "" }, h("p", null, h("b", null, L.now), " ", L.because),
    (more.length > 0 || light) && h("p", { class: "small mut" }, [...more, light && "Light: " + light].filter(Boolean).join(" \u00b7 ")), L.light_why && h("p", { class: "small held" }, L.light_why));
}

function modeCards(A, R, uses) {
  const now = R.live ? R.live.mode : R.data.mode, dirty = roomDirty(A), no = whyNoControl(R.data, uses.filter((u) => chosen(R.data).some((x) => x.id === u.entity_id)));
  const why = { off: "", show: dirty ? "Save or discard your changes first." : !chosen(R.data).length ? "Choose at least one lamp below first." : "", control: dirty ? "Save or discard your changes first." : no };
  return h("div", { key: "mode", role: "radiogroup", "aria-label": "Mode" }, MODES.map(([id, name, text]) => {
    const on = now === id, off = !on && !!why[id];
    return h("button", { type: "button", role: "radio", "aria-checked": String(on), "data-mode": id, class: "card pick mode" + (on ? " sel" : ""), disabled: off, onclick: () => { if (!on) askMode(A, id); } },
      h("span", { class: "ring" + (on ? " on" : ""), "aria-hidden": "true" }), h("span", { class: "grow" }, h("b", null, name), h("small", { class: "mut" }, text), off && h("small", { class: "held" }, why[id])));
  }));
}

function lampCards(A, R) {
  const L = R.live, cat = A.catalog(), have = chosen(R.data);
  if (!L || !have.length || !["show", "control", "paused"].includes(L.active)) return null;
  const rows = have.map(({ role, id }) => {
    const l = L.lamps.find((x) => x.role === role), c = lampChip(l, L.active), e = cat && cat.entities.find((x) => x.id === id);
    const back = l && (l.held || l.resting || L.problems.some((p) => p.id === "conflict-" + role || p.id === "lamp-" + role));
    return h("div", { class: "card" + (l && l.held ? " heldcard" : ""), key: "l" + role, "data-lamp": role }, h("div", { class: "row" }, h("h4", { class: "grow" }, roleName(role)), c && chip(c[0], c[1], c[0] === "on")),
      h("p", { class: "small" }, l && l.text), l && l.held && l.held_why && h("p", { class: "small held" }, l.held_why), h("p", { class: "small mut" }, e ? e.name : id),
      back && btn("Give back to auto", () => giveBack(A, role), "sm"));
  });
  return h("div", { key: "lamps" }, h("h3", null, "Lamps"), rows, h("p", null, btn("Give all back to auto", () => giveBack(A, null), "sm ghost")),
    h("p", { class: "small mut" }, "This drops what was switched by hand and lets the app decide again. The lamps do not change at that moment."));
}

function usesNote(A, uses) {
  if (!uses.length) return null;
  return h("div", { class: "note warn", key: "uses", "data-uses": "" }, h("b", null, "Also switched by a zone. "), "Two things must not switch one lamp. Remove it from these zones and save the map:",
    useLines(uses).map((u) => h("div", { class: "useline", key: u.role + u.zone }, h("span", { class: "grow" }, h("b", null, roleName(u.role)), ": \u201c" + u.name + "\u201d, " + u.text),
      A.zone(u.zone) && btn("Open the zone", () => { A.tab = "zones"; A.sel = u.zone; A.corner = null; A.render(); }, "sm", { "aria-label": "Open the zone " + u.name }))));
}

// ---------------------------------------------------------------- the settings
const issuesAt = (R, path) => R.issues.filter((x) => x.path === path || x.path.startsWith(path + "/")).map((x, i) => h("p", { class: x.level === "error" ? "bad small" : "held small", key: "issue:" + x.path + i, "data-issue": x.path }, x.text));

// One thing to choose from Home Assistant: its name, and a search that opens under it.
function chooser(A, key, label, hint, id, onpick, path) {
  const R = state(A), cat = A.catalog(), e = cat && cat.entities.find((x) => x.id === id), open = R.pick && R.pick.key === key, s = formOf(R);
  const toggle = () => { R.pick = open ? null : { key, q: "" }; if (!open) A.loadCat(Date.now() - A.catAt > 10000); A.render(); };
  const pick = (v) => { R.pick = null; onpick(v); }, got = open && cat && offer(key, s, cat, R.pick.q);
  return h("div", { class: "f", key: "c" + key, "data-choose": key }, h("span", null, label), h("div", { class: "row" },
    h("button", { type: "button", class: "inp choose grow", "aria-expanded": String(!!open), "aria-label": label + ": " + (id ? (e ? e.name : id) : "not chosen"), onclick: toggle }, h("span", { class: "grow" }, id ? (e ? e.name : id) : h("span", { class: "mut" }, "Choose\u2026")), h("span", { "aria-hidden": "true" }, "\u25be")),
    id && btn("\u2715", () => pick(null), "sm ghost x", { "aria-label": "Remove " + label })),
  h("small", { class: "mut" }, hint), id && cat && !e && h("p", { class: "held small" }, "It is not in Home Assistant now."), issuesAt(R, path),
  open && (cat ? [input(R.pick.q, (t) => { R.pick.q = t; A.render(); }, { type: "search", placeholder: "Search a name or a room \u2026", "aria-label": "Search: " + label, focus: true, class: "search",
    onkeydown: (ev) => { if (ev.key === "Enter" && got.items.length) { ev.preventDefault(); pick(got.items[0].id); } } }),
  h("div", { class: "found", role: "listbox" }, got.items.map((x) => h("button", { type: "button", role: "option", "aria-selected": String(x.id === id), class: "plain", key: x.id, "data-pick": x.id, onclick: () => pick(x.id) }, h("b", null, x.name), h("small", null, x.sub))),
    !got.items.length && h("p", { class: "small mut" }, "Nothing found."), got.more > 0 && h("p", { class: "small mut" }, "and " + got.more + " more: type to narrow the list"))]
    : A.cat ? note("warn", "The devices of Home Assistant cannot be read. ", A.cat.text, " ", btn("Read again", () => A.loadCat(true), "sm")) : h("p", { class: "small mut" }, "Reading the devices of Home Assistant\u2026")));
}

function lampsPart(A, R, s) {
  const set = (role, id) => edit(A, (x) => ({ ...x, lamps: { ...x.lamps, [role]: { ...x.lamps[role], entity_id: id } } }), "lamps/" + role + "/entity_id");
  return h("div", { key: "s-lamps" }, h("h3", null, "Which lamp is which"), ROLES.map(([role, name, hint]) => chooser(A, role, name, hint, s.lamps[role].entity_id, (id) => set(role, id), "lamps/" + role + "/entity_id")),
    h("p", { class: "small mut" }, "Leave out what the room does not have."));
}

function placesPart(A, R, s) {
  const map = saved(A), zones = map ? map.zones : [], lost = gone(s, map), away = lostSensors(s, map), full = (k) => s[k].length >= LIMITS.zones;
  const put = (id, v) => { if (v && placeOf(s, id) !== v && full(v + "_zones")) { A.say("At most " + LIMITS.zones + " zones can be a " + v + "."); return; } edit(A, (x) => setPlace(x, id, v), v ? v + "_zones" : undefined); };
  const own = Array.isArray(s.sources), sources = map ? map.sources : [];
  return h("div", { key: "s-places" }, h("h3", null, "Desk and bed"), !zones.length && note("info", "There are no zones yet. Draw one around the desk and one around the bed, and save the map. ", btn("Draw a zone", () => { A.tab = "zones"; A.sel = null; A.useTool("draw"); }, "sm")),
    zones.map((z) => h("div", { class: "row zoneplace", key: z.id, "data-place": z.id }, h("span", { class: "grow" }, z.name), seg("What is " + z.name, [["", "Neither"], ["desk", "Desk"], ["bed", "Bed"]], placeOf(s, z.id), (v) => put(z.id, v)))),
    lost.map((id) => h("div", { class: "row zoneplace", key: "gone" + id }, h("span", { class: "grow held" }, "A deleted zone (" + placeOf(s, id) + ")"), btn("Remove", () => edit(A, (x) => setPlace(x, id, "")), "sm"))),
    A.doc.zones.some((z) => z.id.startsWith("new")) && h("p", { class: "small mut" }, "A zone you have just drawn appears here once the map is saved."),
    zones.length > 0 && !s.bed_zones.length && h("p", { class: "small held", key: "nobed" }, "Without a bed the sconce also comes on when somebody sleeps."),
    issuesAt(R, "desk_zones"), issuesAt(R, "bed_zones"),
    (sources.length > 1 || own) && h("div", { class: "f", key: "sources" }, h("span", null, "Sensors that watch this room"), seg("Sensors that watch this room", [["auto", "All"], ["own", "Choose"]], own ? "own" : "auto",
      (v) => edit(A, (x) => ({ ...x, sources: v === "auto" ? "auto" : sources.filter((q) => q.enabled).map((q) => q.id) }), "sources")),
    own && sources.map((q) => tick(s.sources.includes(q.id), q.name, (v) => edit(A, (x) => ({ ...x, sources: v ? [...x.sources, q.id] : x.sources.filter((o) => o !== q.id) }), "sources"))),
    away.map((id) => h("div", { class: "row zoneplace", key: "away" + id, "data-gone": "sensor" }, h("span", { class: "grow held" }, "A deleted sensor"), btn("Remove", () => edit(A, (x) => ({ ...x, sources: x.sources.filter((o) => o !== id) }), "sources"), "sm"))),
    h("small", { class: "mut" }, "With more than one room on the map, choose only the sensors of the room with these lamps."), issuesAt(R, "sources")));
}

const num = (A, s, key, label, value, put, path, unit, hint) => { const R = state(A); return h("div", { key: "n" + key }, field(label, h("span", { class: "row" }, number(A, "room:" + key, value, (n) => edit(A, (x) => put(x, n === null ? NaN : n), path), { class: "short", "data-num": key }), h("span", { class: "mut" }, unit)), hint), issuesAt(R, path)); };
const time = (A, s, key, label) => field(label, input(s[key], (t) => edit(A, (x) => ({ ...x, [key]: t }), key), { type: "time", class: "time", "data-time": key }));

function lightPart(A, R, s) {
  const L = R.live;
  return h("div", { key: "s-light" }, h("h3", null, "When it is dark"),
    chooser(A, "light", "Light sensor in the room", "A sensor of Home Assistant that says how bright the room is. Without one the app goes by the sun.", s.light_entity, (id) => edit(A, (x) => ({ ...x, light_entity: id }), "light_entity"), "light_entity"),
    num(A, s, "dark", "Dark below", s.dark_below_lx, (x, n) => ({ ...x, dark_below_lx: n }), "dark_below_lx", "lx", s.light_entity && L && L.light_from === "sensor" && typeof L.lux === "number" ? "Now " + Math.round(L.lux) + " lx. Look at this number when you would switch on a lamp." : "Look at the sensor when you would switch on a lamp, and type a little more than that."));
}

function levelsPart(A, R, s) {
  return h("div", { key: "s-levels" }, h("h3", null, "Brightness of the cornice strip"), h("div", { class: "two" }, LEVELS.map(([k, name]) => num(A, s, "level-" + k, name, s.levels[k], (x, n) => ({ ...x, levels: { ...x.levels, [k]: n } }), "levels/" + k, "%"))),
    R.issues.filter((x) => x.path === "levels").map((x) => h("p", { class: "bad small", key: "lev", "data-issue": "levels" }, x.text)));
}

function timesPart(A, R, s) {
  return h("div", { key: "s-times" }, h("h3", null, "Times"), h("div", { class: "two" }, time(A, s, "night_from", "Night begins"), time(A, s, "night_to", "Night ends")), issuesAt(R, "night_from"), issuesAt(R, "night_to"),
    h("p", { class: "small mut" }, "At night somebody who enters or gets up gets only the faint light, never the sconce."),
    tick(s.standby, "Faint light in the evening while the room is empty and dark", (v) => edit(A, (x) => ({ ...x, standby: v }), "standby")),
    s.standby && h("div", { key: "until" }, time(A, s, "standby_until", "Until")), issuesAt(R, "standby_until"),
    num(A, s, "empty", "The room counts as empty after", s.empty_min, (x, n) => ({ ...x, empty_min: n }), "empty_min", "min", "Then all three lamps go off, and lamps switched by hand are given back to the app."));
}

// Optional: messages that say who switched a lamp. Only for the log; it works without them.
function labelsPart(A, R, s) {
  const list = (role, fn) => edit(A, (x) => ({ ...x, lamps: { ...x.lamps, [role]: { ...x.lamps[role], labels: fn(x.lamps[role].labels) } } }), "lamps/" + role + "/labels");
  return h("details", { key: "s-labels", open: !!R.more, ontoggle: (e) => { R.more = e.target.open; } }, h("summary", null, "Telling who switched a lamp (optional)"),
    h("p", { class: "small mut" }, "A wall button or a panel may send an MQTT message when it switches a lamp. Type its topic here and the log can name it. It is also how the app knows a light alarm. Everything else works without this."),
    chosen(s).length === 0 && h("p", { class: "small mut" }, "Choose a lamp first."),
    chosen(s).map(({ role }) => h("div", { class: "card", key: role, "data-labels": role }, h("h4", null, roleName(role)), s.lamps[role].labels.map((l, i) => {
      const put = (p) => list(role, (a) => a.map((x, j) => (j === i ? { ...x, ...p } : x)));
      return h("div", { class: "labelrow", key: "t" + i }, field("Topic", input(l.topic, (t) => put({ topic: t }), { maxlength: LIMITS.topic, autocapitalize: "none", spellcheck: "false" })),
        h("div", { class: "two" }, field("It means", select(l.kind, LABELS, (v) => put({ kind: v }))), field("Only if it contains", input(l.text, (t) => put({ text: t }), { maxlength: LIMITS.text, placeholder: "any message" }))),
        issuesAt(R, "lamps/" + role + "/labels/" + i), btn("Remove", () => list(role, (a) => a.filter((_, j) => j !== i)), "sm danger"));
    }), btn("Add a topic", () => list(role, (a) => [...a, { topic: "", kind: "wall", text: "" }]), "sm", { disabled: s.lamps[role].labels.length >= LIMITS.labels }))));
}

function usual(A, R) {                                                                // times and numbers only: the chosen lamps and places stay
  const d = R.defaults, keys = ["dark_below_lx", "levels", "night_from", "night_to", "standby", "standby_until", "empty_min"];
  if (!d || keys.every((k) => JSON.stringify(formOf(R)[k]) === JSON.stringify(d[k]))) return null;
  return h("p", { key: "usual" }, btn("Use the usual times and numbers", () => { dropRaw(A); R.issues = []; edit(A, (x) => ({ ...x, ...Object.fromEntries(keys.map((k) => [k, copy(d[k])])) })); }, "sm ghost"));
}

function settingsPart(A, R) {
  const s = formOf(R), shownAt = /^(lamps\/(ceiling|sconce|cornice)\/(entity_id|labels\/\d+)|desk_zones|bed_zones|sources|light_entity|dark_below_lx|levels|night_from|night_to|standby_until|empty_min)(\/|$)/;
  return h("details", { key: "settings", class: "adv", open: !!R.open, "data-settings": "", ontoggle: (e) => { if (R.open !== e.target.open) { R.open = e.target.open; A.render(); } } }, h("summary", null, "Settings: lamps, places, light, times"),
    R.open && [R.issues.filter((x) => !shownAt.test(x.path)).map((x, i) => h("p", { class: x.level === "error" ? "bad small" : "held small", key: "o" + i }, x.text)),
      lampsPart(A, R, s), placesPart(A, R, s), lightPart(A, R, s), levelsPart(A, R, s), timesPart(A, R, s), usual(A, R), labelsPart(A, R, s)]);
}

// ---------------------------------------------------------------- who switched
async function longer(A) {
  const R = state(A), r = await read("api/room/log?n=500");
  if (r.status === 200 && Array.isArray(r.body.log)) R.long = r.body.log; else A.say(r.body.text || "The log cannot be read now.");
  A.render();
}

function logPart(A, R) {
  const live = (R.live && R.live.log) || [];
  if (!live.length && !R.long && R.data.mode === "off") return null;
  const key = (e) => [e.ms, e.kind, e.role, e.text].join("|"), have = new Set(live.map(key)), list = R.long ? [...live, ...R.long.filter((e) => !have.has(key(e)))] : live, lines = logLines(list, R.all);
  return h("div", { key: "log" }, h("h3", null, "Who switched"), seg("Lines of the log", [["who", "Switched"], ["all", "Everything"]], R.all ? "all" : "who", (v) => { R.all = v === "all"; A.render(); }),
    lines.length ? h("ul", { class: "log" }, lines.map((e) => h("li", { key: key(e), "data-log": e.kind, class: e.corrected ? "gone" : "" }, h("time", null, clock(e.ms, A.now())), h("span", { class: e.kind === "problem" || e.kind === "conflict" ? "bad" : "" }, e.text,
      e.who && h("span", { class: "why" }, "By: " + e.who), e.why && h("span", { class: "why" }, e.why), e.corrected && h("span", { class: "why" }, "Corrected later, see above."))))) : h("p", { class: "mut small" }, "Nothing yet."),
    !R.long && live.length >= 60 && btn("Show older ones", () => longer(A), "sm ghost"));
}

// ---------------------------------------------------------------- the tab
function roomPanel(A) {
  const R = state(A), L = R.live;
  if (R.err && !R.data) return [h("h2", null, "Room light"), note("warn", R.err, " ", btn("Try again", () => { R.err = ""; roomPoll(A, true); }, "sm"))];
  if (!R.data) return [h("h2", null, "Room light"), h("p", { class: "mut" }, "Loading\u2026")];
  const s = formOf(R), uses = usesOf(s, saved(A), R.uses), act = L && ACTIVE[L.active], problems = ((L && L.problems) || []).filter((p) => p.id !== "lamp_in_lists" || !uses.length);
  const toIssue = R.show;
  R.show = false;
  if (toIssue) setTimeout(() => { const el = document.querySelector(".side [data-issue]"); if (el) el.scrollIntoView({ block: "center" }); }, 0);
  return [h("div", { class: "row", key: "head" }, h("h2", { class: "grow" }, "Room light"), act && chip(act[0], act[1], L.active === "control")),
    !chosen(R.data).length && h("p", { class: "small mut", key: "intro" }, "One decision for the lamps of a room: light when you come in, at the desk, faint light at night, and off when the room is empty. Choose the lamps in the settings, save, and begin with \u201cOnly show\u201d."),
    R.fails >= 3 && note("warn", "The room light cannot be read now; this is the state of " + (L ? clock(L.now_ms, A.now()) : "some time ago") + "."),
    L && L.active === "paused" && note("held", h("b", null, "All actions are paused."), " The lamps are left alone. ", btn("Resume", () => A.pause(false), "sm")),
    nowCard(A, L), h("div", { key: "bad" }, problems.map(problemCard), usesNote(A, uses)),
    modeCards(A, R, uses), lampCards(A, R), settingsPart(A, R), logPart(A, R)];
}

// Its own bar at the bottom, in place of the map's.
function roomBar(A) {
  const R = A.room;
  if (!R || !R.data || !R.form || (!roomDirty(A) && !R.saveErr)) return null;
  const many = R.issues.filter((x) => x.level === "error").length;
  const text = R.saveErr ? R.saveErr + (many > 1 ? " " + many + " things to correct." : "") : R.theirs ? "Somebody else changed these settings meanwhile. Saving will ask what to do." : R.restored ? "Changes you had not saved are back." : "Room light: not saved yet.";
  return h("div", { class: "foot", key: "roomsave" }, h("span", { class: R.saveErr ? "bad small" : "mut small", role: "status" }, text),
    h("span", { class: "row" }, btn("Discard", () => { A.sheet = { type: "confirm", title: "Discard your changes?", text: "The room light goes back to what was saved last.", ok: "Discard", danger: true, run: () => { A.sheet = null; discard(A); } }; A.render(); }), btn(A.busy || "Save", () => save(A), "pri", { disabled: !!A.busy })));
}

export { forgetRoom, roomBar, roomDirty, roomPanel, roomPoll };

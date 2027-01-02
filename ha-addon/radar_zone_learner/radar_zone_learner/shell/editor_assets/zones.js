// The tab Zones: the list, one zone, its two lists of actions (part C).
import { btn, field, h, input, note, seg, select, tick } from "./ui.js";
import { bbox, isSimple, polyArea } from "./geom.js";
import { LIMITS, copy, covering } from "./docmodel.js";
import { condsText, fmtWait, stepDetail, stepTitle } from "./steps.js";
import { devicesPanel } from "./devpanel.js";
import { devicesOf } from "./devices.js";
import { nightPanel } from "./nightpanel.js";
import { suggestPanel } from "./suggest.js";
import { issues, number, runCard, unsaved, zoneChip } from "./panels.js";

const count = (n, word) => n + " " + word + (n === 1 ? "" : "s");
const actions = (l) => l.steps.filter((s) => s.delay_s === undefined).length;

function summary(z) {
  const a = actions(z.enter), b = actions(z.leave);
  return !a && !b ? "No actions: a sensor only" : [a && count(a, "action") + " on enter", b && count(b, "action") + " on leave"].filter(Boolean).join(" \u00b7 ");
}

function zonesPanel(A) {
  const z = A.sel && !A.tool && A.zone(A.sel);
  if (z) return onePanel(A, z);
  const drawing = A.tool === "draw" || A.tool === "rect", n = A.draft.length, heat = A.heatOn && A.doc.sources.some((s) => (A.heatOf(s.id, "presence") || { cells: [] }).cells.length);
  return [drawing ? [h("h2", null, "New zone"), h("p", null, A.tool === "draw" ? "Tap the corners one after another. Tap the first corner again, or \u201cClose zone\u201d, to finish. Drag the empty map, or use two fingers, to move it."
    : "Drag on the map from one corner of the zone to the opposite one."), A.tool === "draw" && n > 0 && note("info", count(n, "corner") + " so far."), heat && note("info", "Dark squares show where people were: a zone around a dark patch catches someone who stays there.")]
    : [h("h2", null, "Zones"), !A.doc.zones.length && note("info", "No zones yet. Tap \u201cDraw zone\u201d and mark a place where somebody stays: a sofa, a desk, a bed. Each zone becomes a sensor in Home Assistant and can run actions.")],
  A.doc.zones.map((x, i) => h("button", { type: "button", class: "card pick", key: x.id, onclick: () => { A.cancelTool(); A.sel = x.id; A.corner = null; A.render(); } },
    h("span", { class: "row" }, h("h4", { class: "grow" }, x.name), zoneChip(A.zoneLive(x.id)) || unsaved(x)), h("span", { class: "small mut" }, summary(x)), issues(A, "zones/" + i))),
  !drawing && suggestPanel(A),
  !drawing && A.state.learned_places.length > 0 && [h("h3", null, "Places the app found by itself"), h("p", { class: "small mut" }, "People often stay here (dotted on the map). They do nothing until you copy one as a zone."),
    A.state.learned_places.map((p) => h("div", { class: "card row", key: p.id }, h("h4", { class: "grow" }, p.name), btn("Copy as zone", () => A.addZone(copy(p.poly_cm), p.name.slice(0, LIMITS.name)), "sm")))]];
}

function sizeText(z) {
  const b = bbox(z.poly_cm), m = (v) => (v / 100).toFixed(1), box = (b[2] - b[0]) * (b[3] - b[1]);
  return z.poly_cm.length === 4 && polyArea(z.poly_cm) > 0.98 * box ? m(b[2] - b[0]) + " \u00d7 " + m(b[3] - b[1]) + " m" : (polyArea(z.poly_cm) / 10000).toFixed(1) + " m\u00b2";
}

function onePanel(A, z) {
  const i = A.doc.zones.indexOf(z), info = A.state.zones_info[z.id], live = A.zoneLive(z.id), by = covering(z, A.doc.sources, A.pose), ent = info && info.entity_id, path = "zones/" + i;
  const set = (p) => A.editZone(z.id, (x) => ({ ...x, ...p })), loss = z.on_sensor_loss, fresh = A.fresh === z.id;
  if (fresh) A.fresh = null;
  const unit = A.units[z.id] || (z.leave.after_s >= 60 && z.leave.after_s % 60 === 0 ? "min" : "s"), f = unit === "min" ? 60 : 1, runs = ((A.live && A.live.runs) || []).filter((r) => r.zone === z.id);
  const after = (by) => (n) => { A.units[z.id] = A.units[z.id] || unit; A.editZone(z.id, (x) => ({ ...x, leave: { ...x.leave, after_s: n === null ? NaN : Math.round(n * by) } })); };
  const force = live && z.leave.after_mode === "auto" && !A.raw[z.id + "after"] && live.delay_s !== z.leave.after_s && A.state.map && (A.state.map.zones.find((x) => x.id === z.id) || { leave: {} }).leave.after_s === z.leave.after_s;
  return [btn("\u2039 All zones", () => { A.sel = null; A.corner = null; A.render(); }, "sm ghost back"),
    h("div", { class: "row", key: "head" + z.id }, input(z.name, (t) => set({ name: t }), { maxlength: LIMITS.name, "aria-label": "Name of the zone", class: "title grow", focus: fresh, onfocus: (e) => { if (/^Zone \d+$/.test(z.name)) e.target.select(); } }),
      btn("Duplicate", () => { const c = copy(z), q = 40; A.addZone(c.poly_cm.map((p) => [p[0] + q, p[1] + q]), (z.name + " copy").slice(0, LIMITS.name)); const id = A.sel;
        A.editZone(id, (x) => ({ ...c, id, name: x.name, poly_cm: x.poly_cm })); }, "sm"),
      btn("Delete", () => { A.sel = null; A.dropUndo("\u201c" + z.name + "\u201d deleted.", { ...A.doc, zones: A.doc.zones.filter((x) => x.id !== z.id) }); }, "sm danger")),
    issues(A, path + "/name"), issues(A, path + "/poly_cm"),
    !isSimple(z.poly_cm) && note("warn", "The outline crosses itself. Move a corner, otherwise the zone cannot be saved."),
    !by.length && note("held", "No sensor covers this zone yet: its actions will not run until one does."),
    live && h("p", { class: "small" }, zoneChip(live), " ", live.why),
    devicesPanel(A, z, i),
    nightPanel(A, z, i),
    h("h3", null, "When everyone has left"),
    h("div", { class: "row wrap" }, h("span", { class: "mut" }, "wait"), number(A, z.id + "after", z.leave.after_s / f, after(f), { class: "short", "aria-label": "Time after leaving" }),
      select(unit, [["s", "s"], ["min", "min"]], (u) => { const n = z.leave.after_s / f; A.units[z.id] = u; after(u === "min" ? 60 : 1)(n); }, { class: "unit", "aria-label": "Unit" }),
      seg("How the time is kept", [["auto", "Auto-adjust"], ["fixed", "Fixed"]], z.leave.after_mode, (v) => A.editZone(z.id, (x) => ({ ...x, leave: { ...x.leave, after_mode: v } })))),
    force && h("p", { class: "small mut" }, "In force now: " + fmtWait(live.delay_s) + " (you typed " + fmtWait(z.leave.after_s) + "); it was adjusted by itself, see Activity."), issues(A, path + "/leave/after_s"),
    tick(z.leave.stay_min !== undefined, "Stay on until somebody walks away from it", (v) => { const { stay_min: _, stay_night_min: _n, ...l } = z.leave; delete A.raw[z.id + "stay"]; delete A.raw[z.id + "dark"]; set({ leave: v ? { ...l, stay_min: 120 } : l }); }),
    z.leave.stay_min !== undefined && [h("div", { class: "row wrap" }, h("span", { class: "mut" }, "but at most"), number(A, z.id + "stay", z.leave.stay_min, (n) => set({ leave: { ...z.leave, stay_min: n === null ? NaN : Math.round(n) } }), { class: "short", "aria-label": "Longest stay without being seen, minutes" }), h("span", { class: "mut" }, "min without seeing anybody")),
      z.night && h("div", { class: "row wrap" }, h("span", { class: "mut" }, "at night"), number(A, z.id + "dark", z.leave.stay_night_min, (n) => set({ leave: n === null ? (({ stay_night_min: _, ...l }) => l)(z.leave) : { ...z.leave, stay_night_min: Math.round(n) } }), { class: "short", placeholder: String(z.leave.stay_min || ""), "aria-label": "Longest stay at night, minutes" }), h("span", { class: "mut" }, "min, in the hours of the night light; empty: the same")),
      issues(A, path + "/leave/stay_night_min"),
      h("p", { class: "small mut" }, "For a sofa, a desk or a bed where the radar loses you while you sit still. Whoever stays in one place for 5 seconds has a seat, and so has whoever the radar loses inside for 10 seconds. The time above starts when the last one who sat here has walked away; anybody else who passes or leaves ends nothing. Nobody who is inside for less than 2 seconds switches it on."),
      !z.count_passers && h("p", { class: "small mut" }, "If the radar loses you as soon as you arrive, also switch off \u201cDo not count people who only walk through\u201d under More."), issues(A, path + "/leave/stay_min")],
    ["enter", "leave"].map((ev) => z[ev].conditions.length > 0 && h("p", { class: "small mut" }, (ev === "enter" ? "On entering" : "On leaving") + " only if: " + condsText(z[ev].conditions, A.catalog()) + ".")),
    ["enter", "leave"].map((ev) => runs.filter((r) => r.event === ev).filter((r, i, l) => i === 0 || (i === 1 && l[0].held)).map((r) => runCard(A, r))),
    h("p", { class: "small mut" }, sizeText(z) + " \u00b7 " + (by.length ? "covered by " + by.map((s) => s.name).join(", ") : "no sensor covers it") + (ent ? " \u00b7 " + ent : "")),
    advanced(A, z, i),
    h("details", { open: !!A.more[z.id], ontoggle: (e) => { A.more[z.id] = e.target.open; } }, h("summary", null, "More"),
      tick(!z.count_passers, "Do not count people who only walk through", (v) => set({ count_passers: !v })),
      field("If no sensor is watching", select(loss.mode, [["nothing", "do nothing"], ["run_leave", "run the \u201cleft\u201d list after a while"]], (v) => set({ on_sensor_loss: v === "nothing" ? { mode: v } : { mode: v, after_min: 15 } }))),
      loss.mode === "run_leave" && h("div", { class: "row" }, h("span", { class: "mut" }, "after"), number(A, z.id + "loss", loss.after_min, (n) => set({ on_sensor_loss: { mode: "run_leave", after_min: n === null ? NaN : Math.round(n) } }), { class: "short", "aria-label": "Minutes without a sensor" }), h("span", { class: "mut" }, "min")),
      field("Tolerance at the edge, cm", number(A, z.id + "margin", z.margin_cm, (n) => set({ margin_cm: n === null ? NaN : Math.round(n) }), { class: "short" }), "Someone inside may move this far over the edge before it counts as leaving."),
      A.doc.sources.length > 1 && h("div", { class: "f" }, h("span", null, "Sensors that decide"), seg("Sensors that decide", [["auto", "Automatic"], ["own", "Choose"]], z.sources === "auto" ? "auto" : "own", (v) => set({ sources: v === "auto" ? "auto" : by.map((s) => s.id) })),
        Array.isArray(z.sources) && A.doc.sources.map((s) => tick(z.sources.includes(s.id), s.name, (v) => set({ sources: v ? [...z.sources, s.id] : z.sources.filter((x) => x !== s.id) })))),
      ["on_sensor_loss", "margin_cm", "sources"].map((k) => issues(A, path + "/" + k))),
    note("info", "Need something more involved? This zone is also ", ent ? ["the sensor ", h("b", null, ent)] : "a sensor in Home Assistant once it is saved", " (on = occupied), with a people count. Use it as a trigger in Home Assistant\u2019s own automation editor.")];
}

// The full editor of both lists. It opens by itself where the devices above cannot show a list.
function advanced(A, z, i) {
  const why = devicesOf(z).why, open = A.adv[z.id] ??= !!(why.enter || why.leave);
  return h("details", { class: "adv", open, ontoggle: (e) => { if (A.adv[z.id] !== e.target.open) { A.adv[z.id] = e.target.open; A.render(); } } }, h("summary", null, "Advanced: any action, order, waits, conditions"),
    open && ["enter", "leave"].map((ev) => [h("h3", null, ev === "enter" ? "List: when someone enters" : "List: when everyone has left"), listEditor(A, z, i, ev)]),
    open && h("p", { class: "small mut" }, "A list is cancelled when the opposite event happens before it ends: coming back during a wait stops what is left of it."));
}

// ---------------------------------------------------------------- one list of actions
function move(A, z, ev, from, to) {
  A.menu = null;
  A.editZone(z.id, (x) => { const s = [...x[ev].steps], [it] = s.splice(from, 1); s.splice(to, 0, it); return { ...x, [ev]: { ...x[ev], steps: s } }; });
}
const steps = (A, z, ev, fn) => A.editZone(z.id, (x) => ({ ...x, [ev]: { ...x[ev], steps: fn(x[ev].steps) } }));

function listEditor(A, z, zi, ev) {
  const l = z[ev], cat = A.catalog(), path = "zones/" + zi + "/" + ev, full = l.steps.length >= LIMITS.steps, saved = A.state.map && A.state.map.zones.some((x) => x.id === z.id);
  if (!A.cat && !A.catBusy) setTimeout(() => A.loadCat(), 0);
  const open = (index) => { A.menu = null; A.sheet = { type: "action", zone: z.id, ev, index, start: true }; A.loadCat(); A.render(); };
  const row = (s, i) => {
    const key = ev + i, wait = s.delay_s !== undefined, menu = A.menu === z.id + key, title = stepTitle(s, cat);
    const drop = (e) => { const d = A.dragRow; if (!d || d.zone !== z.id || d.ev !== ev) return; e.preventDefault(); A.dragRow = null; if (d.i !== i) move(A, z, ev, d.i, i); };
    return h("li", { key: "s" + i, "data-step": key, ondragover: (e) => { const d = A.dragRow; if (d && d.zone === z.id && d.ev === ev) e.preventDefault(); }, ondrop: drop }, h("div", { class: "act" + (wait ? " delay" : "") + (A.issuesAt(path + "/steps/" + i).length ? " err" : "") },
      h("span", { class: "grip", draggable: "true", title: "Drag to change the order", "aria-hidden": "true", ondragstart: (e) => { A.dragRow = { zone: z.id, ev, i }; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", title); }, ondragend: () => { A.dragRow = null; } }, "\u283f"),
      h("button", { type: "button", class: "plain grow", onclick: () => (wait ? openWait(A, z, ev, i) : open(i)) }, h("b", null, title), h("small", null, stepDetail(s, cat))),
      h("button", { type: "button", class: "x", "aria-label": "More for " + title, "aria-expanded": String(menu), onclick: () => { A.menu = menu ? null : z.id + key; A.render(); } }, "\u22ee")),
    menu && h("div", { class: "row wrap menu" }, btn("Move up", () => move(A, z, ev, i, i - 1), "sm", { disabled: i === 0 }), btn("Move down", () => move(A, z, ev, i, i + 1), "sm", { disabled: i === l.steps.length - 1 }),
      btn("Duplicate", () => { A.menu = null; steps(A, z, ev, (a) => [...a.slice(0, i + 1), copy(s), ...a.slice(i + 1)]); }, "sm", { disabled: full }),
      btn("Remove", () => { A.menu = null; A.dropUndo("\u201c" + title + "\u201d removed.", { ...A.doc, zones: A.doc.zones.map((x) => (x.id === z.id ? { ...x, [ev]: { ...l, steps: l.steps.filter((_, j) => j !== i) } } : x)) }); }, "sm danger")),
    issues(A, path + "/steps/" + i));
  };
  return h("div", { class: "list", "data-list": ev }, l.steps.length ? h("ol", { class: "acts" }, l.steps.map(row)) : h("p", { class: "small mut" }, ev === "enter" ? "Nothing is run." : "Nothing is run. It does not have to mirror what happens on entering."),
    A.issues.filter((x) => x.path === path || x.path === path + "/steps").map((x) => h("p", { class: "bad small" }, x.text)),
    h("div", { class: "row wrap" }, btn("Add action", () => open(null), "sm", { disabled: full }), btn("Add wait", () => openWait(A, z, ev, null), "sm", { disabled: full }),
      l.steps.length > 0 && btn(A.dirty() || !saved ? "Save and test" : "Test now", () => A.test(z.id, ev), "sm ghost")),
    h("p", { class: "small mut" }, l.conditions.length ? "Only if: " + condsText(l.conditions, cat) + ". " : "Always. ",
      h("button", { type: "button", class: "link", onclick: () => { A.sheet = { type: "cond", zone: z.id, ev, list: copy(l.conditions) }; A.loadCat(); A.render(); } }, l.conditions.length ? "Change" : "Add a condition")), issues(A, path + "/conditions"));
}

function openWait(A, z, ev, index) {
  A.menu = null;
  const s = index === null ? 60 : z[ev].steps[index].delay_s;
  A.sheet = { type: "wait", zone: z.id, ev, index, h: String(Math.floor(s / 3600) || ""), m: String(Math.floor(s % 3600 / 60) || ""), s: String(s % 60 || "") };
  A.render();
}

export { zonesPanel };

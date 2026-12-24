// The devices of a zone on the page: the ones it has, with a choice for each event, and the list to add from.
import { btn, field, h, input, note, select } from "./ui.js";
import { LIMITS } from "./docmodel.js";
import { inPoly, labelPoint } from "./geom.js";
import { LEVELS, addDevice, choices, choose, controllable, defaults, devicesOf, dimmable, kindOf, mentions, offer, removeDevice, risky, stateText } from "./devices.js";
import { stepDetail, stepTitle } from "./steps.js";
import { issues } from "./panels.js";

const WHEN = { enter: "When someone enters", leave: "After everyone has left" }, FIRST = 6, PAGE = 40;
const picking = (A) => !!(A.pick && A.pick.open && A.on("zones") && A.sel === A.pick.zone && !A.tool);

function pickOf(A, z) {
  if (!A.pick || A.pick.zone !== z.id) A.pick = { zone: z.id, open: false, q: "", area: null, kind: "", max: PAGE };
  return A.pick;
}
function openPick(A, z) {
  const P = pickOf(A, z);
  if (P.open) return;
  P.open = P.scroll = true;
  if (Date.now() - A.catAt > 10000) A.loadCat(true);                                  // the states of now
  A.render();
}

const idle = (A, z) => A.idle[z.id] || [];
function change(A, z, fn, id, keep) {
  A.idle[z.id] = [...idle(A, z).filter((x) => x !== id), ...(keep ? [id] : [])];
  A.editZone(z.id, fn);
}
function drop(A, z, r, name) {
  const steps = { enter: z.enter.steps, leave: z.leave.steps }, had = idle(A, z);                              // any other change takes the Undo away
  change(A, z, (x) => removeDevice(x, r.id), r.id, false);
  A.say("\u201c" + name + "\u201d removed.", () => { A.idle[z.id] = had; A.editZone(z.id, (x) => ({ ...x, enter: { ...x.enter, steps: steps.enter }, leave: { ...x.leave, steps: steps.leave } })); });
}

// Names of the room the zone lies in and of the zone itself.
function near(A, z) {
  const c = labelPoint(z.poly_cm), k = A.doc.picture.px_per_m / 100, x = c[0] * k, y = c[1] * k;
  const room = A.doc.rooms.find(({ box_px: b }) => inPoly(x, y, [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]));
  return [room ? room.name : "", z.name];
}

function row(A, z, zi, r, D, cat) {
  const e = (cat && cat.entities.find((x) => x.id === r.id)) || null, own = e || { id: r.id, name: r.id }, can = choices(own, e && cat), at = cat && controllable(cat).find((x) => x.id === r.id);
  const pick = (ev) => {
    const x = r[ev], act = x ? x.act : "", words = (kindOf(r.id).act.find((a) => a[0] === act) || [])[1];
    if (D.why[ev]) return h("div", { class: "f" }, h("span", null, WHEN[ev]), h("p", { class: "small mut" }, mentions(z[ev].steps, r.id) ? "Set in Advanced" : "Not in the list in Advanced"));
    const list = [["", "Nothing"], ...can, ...(act && !can.some((c) => c[0] === act) ? [[act, words]] : [])];
    const set = (a, pct) => change(A, z, (y) => choose(y, ev, r.id, a, pct), r.id, true);
    const steps = z[ev].steps.findIndex((s) => mentions([s], r.id)), levels = x && x.pct && !LEVELS.includes(x.pct) ? [...LEVELS, x.pct].sort((a, b) => a - b) : LEVELS;
    return h("div", null, field(WHEN[ev], select(act, list, (a) => set(a, x && x.pct), { "data-choice": ev, disabled: !act && z[ev].steps.length >= LIMITS.steps })),
      act === "turn_on" && ((e && dimmable(e, cat)) || x.pct) && field("Brightness", select(String(x.pct || ""), [["", "as it was"], ...levels.map((n) => [String(n), n + " %"])], (n) => set(act, +n || null), { "data-level": ev })),
      steps >= 0 && issues(A, "zones/" + zi + "/" + ev + "/steps/" + steps));
  };
  const both = !D.why.enter && !D.why.leave && !r.enter && !r.leave;
  return h("div", { class: "card dev", key: "d" + r.id, "data-device": r.id }, h("div", { class: "row" }, h("div", { class: "grow" }, h("h4", null, own.name),
    h("small", { class: "mut" }, [at && at.areaName, e ? stateText(e) && "now " + stateText(e) : cat && "not in Home Assistant now"].filter(Boolean).join(" \u00b7 "))),
  h("button", { type: "button", class: "x", "aria-label": "Remove " + own.name, onclick: () => drop(A, z, r, own.name) }, "\u2715")),
  h("div", { class: "two" }, pick("enter"), pick("leave")),
  both && h("p", { class: "held small" }, risky(own) ? "Nothing was chosen: by its name this may open, unlock or heat something. Choose it yourself." : "It does nothing yet: choose what it should do."));
}

function list(A, z, D, cat, P) {
  const all = controllable(cat), max = P.open ? P.max : FIRST, got = offer(cat, P, near(A, z), max), out = [];
  let head = null;
  for (const x of got.items) {
    if (!P.q.trim() && P.area === null && head !== x.areaName) { head = x.areaName; out.push(h("p", { class: "grp", key: "a" + x.area }, x.areaName || "No area")); }
    const r = D.rows.find((y) => y.id === x.id), say = (ev) => (r && r[ev] ? (kindOf(x.id).act.find((a) => a[0] === r[ev].act) || [])[1].toLowerCase() : "nothing"), now = stateText(x.e);
    const add = () => {
      if (r) { drop(A, z, r, x.name); return; }
      const d = defaults(x.e, cat), full = ["enter", "leave"].find((ev) => !D.why[ev] && z[ev].steps.length >= LIMITS.steps);
      if (full && (d[full] || !d.enter && !d.leave)) { A.say("A list has at most " + LIMITS.steps + " actions."); return; }
      change(A, z, (y) => addDevice(y, x.e, cat), x.id, true);
    };
    out.push(h("button", { type: "button", class: "devadd" + (r ? " in" : ""), key: x.id, "data-add": x.id, "aria-pressed": String(!!r), onclick: add }, h("span", { class: "grow" }, h("b", null, x.name),
      h("small", null, r ? "Added \u00b7 enter: " + say("enter") + " \u00b7 left: " + say("leave") : [x.areaName, x.kind, now].filter(Boolean).join(" \u00b7 "))), h("span", { class: "mark2", "aria-hidden": "true" }, r ? "\u2713" : "+")));
  }
  if (!got.items.length) out.push(h("p", { class: "small mut" }, all.length ? "Nothing found." : "Home Assistant has no device that can be controlled from here."));
  if (got.more) out.push(btn(P.open ? "Show more (" + got.more + ")" : "Show all " + all.length, () => { if (P.open) { P.max += PAGE; A.render(); } else openPick(A, z); }, "sm ghost"));
  return h("div", { class: "devlist" }, out);
}

function picker(A, z, D, cat, P) {
  const all = controllable(cat), kinds = [...new Set(all.map((x) => x.kind))], areas = [...new Map(all.map((x) => [x.area, x.areaName || "No area"]))];
  const set = (p) => { Object.assign(P, p, { max: PAGE }); openPick(A, z); A.render(); };
  return h("div", { key: "pick", class: "picker", ref: (el) => { if (P.scroll) { P.scroll = false; el.scrollIntoView({ block: "start" }); } } },
    h("div", { class: "row pickbar" }, h("div", { class: "grow" }, input(P.q, (t) => set({ q: t }), { type: "search", placeholder: "Search a light, a switch, a room \u2026", "aria-label": "Search a device", "data-field": " device", onfocus: () => openPick(A, z) })),
      P.open && btn("Done", () => { P.open = false; P.q = ""; A.render(); }, "pri", { "data-done": "" })),
    h("div", { class: "row filters" }, select(P.area === null ? "*" : P.area, [["*", "All areas"], ...areas], (v) => set({ area: v === "*" ? null : v }), { "aria-label": "Area" }),
      select(P.kind, [["", "All kinds"], ...kinds.map((k) => [k, k])], (v) => set({ kind: v }), { "aria-label": "Kind of device" })),
    list(A, z, D, cat, P));
}

// A list that only the full editor can show: its steps in words, nothing to change here.
function closedList(A, z, ev, why, cat) {
  return note("info", h("b", null, WHEN[ev] + ": made in Advanced. "), "It has " + why + ", which this view cannot show, so it is left exactly as it is: ",
    z[ev].steps.map((s) => [stepTitle(s, cat), stepDetail(s, cat)].filter(Boolean).join(" ")).join(" \u2192 "), ".");
}

function devicesPanel(A, z, zi) {
  const cat = A.catalog(), D = devicesOf(z, idle(A, z)), P = pickOf(A, z), locked = D.why.enter && D.why.leave;
  if (!A.cat && !A.catBusy) setTimeout(() => A.loadCat(), 0);
  const show = cat && !locked && (P.open || !D.rows.length);
  return h("div", { key: "devices", class: "devices" }, h("div", { class: "row" }, h("h3", { class: "grow" }, "Devices"), cat && !locked && !show && btn("Add device", () => openPick(A, z), "sm pri")),
    !cat && (A.cat ? note("warn", "The devices of Home Assistant cannot be read. ", A.cat.text, " ", btn("Read again", () => A.loadCat(true), "sm")) : h("p", { class: "small mut" }, "Reading the devices of Home Assistant\u2026")),
    show && !D.rows.length && !P.open && h("p", { class: "small mut" }, "Tap what this zone should control. What it does is chosen for you and can be changed."),
    show && picker(A, z, D, cat, P),
    D.rows.map((r) => row(A, z, zi, r, D, cat)),
    ["enter", "leave"].map((ev) => D.why[ev] && closedList(A, z, ev, D.why[ev], cat)));
}

export { devicesPanel, picking };

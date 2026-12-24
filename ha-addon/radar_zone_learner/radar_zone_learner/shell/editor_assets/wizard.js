// First run: picture, area, sizes, sensors, zones (part C). The document exists from step 3 on; until the last button nothing is saved.
import { send } from "./api.js";
import { btn, h, note } from "./ui.js";
import { num, scaleOf, turnDoc } from "./docmodel.js";
import { growBox } from "./geom.js";
import { clean, cutOut, drawnPlan, openPicture, toPng, turned, PictureError } from "./picture.js";
import { number, scene, sensorsPanel, sizesPanel, tools } from "./panels.js";
import { zonesPanel } from "./zones.js";

const NAMES = ["Picture", "Area", "Sizes", "Sensors", "Zones"];
const GRID = 50, PLAN_W = 1000, PLAN_H = 700, SNAP = 5;                             // a drawn plan: 50 px = 1 m, steps of 10 cm

function startWizard(A, step = 1) {
  A.wiz = { step, msg: "", working: "", canvas: null, url: null, found: null, frame: null, touched: false, plan: null, cut: null, turns: 0,
    before: A.doc ? { doc: A.doc, floorSrc: A.floorSrc, blob: A.blob, blobUrl: A.blobUrl } : null };
  if (step === 4) firstSensor(A);
}

const wait = () => new Promise((ok) => setTimeout(ok, 30));                          // lets the page show what it is doing

// again: the same picture, as it was or turned; what was placed on it stays.
async function take(A, raw, again = false) {
  const w = A.wiz;
  w.working = "Finding the rooms\u2026"; w.msg = ""; A.render();
  await wait();
  const { canvas, found } = clean(raw), url = URL.createObjectURL(await toPng(canvas));
  if (w.url) URL.revokeObjectURL(w.url);
  Object.assign(w, { raw, canvas, found, url, touched: false, plan: null, working: "", step: 2, view: null, whole: false, cut: again ? w.cut : null, turns: again ? w.turns : 0,
    frame: found ? found.frame.slice() : [canvas.width * 0.04, canvas.height * 0.04, canvas.width * 0.96, canvas.height * 0.96].map(Math.round) });
  A.render();
}

async function choose(A, file) {
  if (!file) return;
  const w = A.wiz;
  w.working = "Reading the picture\u2026"; w.msg = ""; A.render();
  try { await take(A, await openPicture(file)); } catch (e) {
    w.working = ""; w.msg = e instanceof PictureError ? e.message : "This picture could not be read."; A.render();
  }
}

// The old room at the same place of the picture, and how much of its width and length is left.
function oldRoom(old, was, box, k, x0, y0) {
  const at = (b, z, x, y) => [b[0] / z + x, b[1] / z + y, b[2] / z + x, b[3] / z + y], area = (b) => Math.max(0, b[2] - b[0]) * Math.max(0, b[3] - b[1]), b = at(box, k, x0, y0);
  let best = null, most = 0.5;
  for (const r of old.rooms) {
    const a = at(r.box_px, was.k, was.x0, was.y0), both = area([Math.max(a[0], b[0]), Math.max(a[1], b[1]), Math.min(a[2], b[2]), Math.min(a[3], b[3])]) / Math.min(area(a), area(b));
    if (both > most) { most = both; best = { r, w: (b[2] - b[0]) / (a[2] - a[0]), h: (b[3] - b[1]) / (a[3] - a[1]) }; }
  }
  return best;
}
const part = (m, share) => (m > 0 && Math.abs(share - 1) > 0.02 ? Math.round(m * share * 100) / 100 : m);      // the frame cuts the room now: the size goes with it

function lostText(old, keep, sources, zones) {
  const n = (k, word) => k > 0 && k + " " + word + (k === 1 ? "" : "s"), sizes = !keep && old.rooms.some((r) => r.w_m > 0 || r.h_m > 0);
  const what = [n(old.sources.length - sources, "sensor"), n(old.zones.length - zones, "zone"), sizes && "the sizes you typed"].filter(Boolean);
  return what.length > 1 ? what.slice(0, -1).join(", ") + " and " + what[what.length - 1] : what[0] || "";
}

// The cut-out becomes the document's picture. Sizes, sensors and zones of an earlier pass through this step keep their place.
async function useArea(A, sure = false) {
  const w = A.wiz;
  if (w.working) return;
  w.working = "Cutting out the map\u2026"; w.msg = ""; A.render();
  await wait();
  try {
    const cut = w.plan ? await drawnPlan(w.plan.map((r) => r.box)) : await cutOut(w.canvas, w.found, w.frame, w.touched);
    let old = A.doc, was = w.cut;
    for (let i = 0; old && was && i < w.turns; i++) { was = { ...was, x0: was.high - was.y0 - old.picture.h / was.k, y0: was.x0, high: was.wide, wide: was.high }; old = turnDoc(old); }
    const x0 = w.plan ? Math.min(...w.plan.map((q) => q.box[0])) - 25 : w.frame[0], y0 = w.plan ? Math.min(...w.plan.map((q) => q.box[1])) - 25 : w.frame[1], k = w.plan ? 1 : cut.w / (w.frame[2] - w.frame[0]);
    const keep = old && was && was.plan === !!w.plan, rooms = cut.rooms.slice(0, 48).map((q, i) => {
      const o = keep && oldRoom(old, was, q.box, k, x0, y0), p = w.plan && w.plan[q.part - 1];
      return { id: "new" + (i + 1), part: q.part, name: o ? o.r.name : "Room " + (i + 1), box_px: q.box, w_m: p ? wideOf(p) : o ? part(o.r.w_m, o.w) : null, h_m: p ? longOf(p) : o ? part(o.r.h_m, o.h) : null };
    });
    const s = scaleOf(rooms), points = keep && !w.plan && old.picture.scale_from === "points";
    const ppm = points ? old.picture.px_per_m * k / was.k : s ? s.ppm : cut.w / 12;
    const shift = (cm, i) => ((cm * old.picture.px_per_m / 100 / was.k + (i ? was.y0 - y0 : was.x0 - x0)) * k) * 100 / ppm;
    const inside = (q) => q[0] >= 0 && q[1] >= 0 && q[0] * ppm / 100 <= cut.w && q[1] * ppm / 100 <= cut.h;
    const sources = keep ? old.sources.map((q) => ({ ...q, pose: { ...q.pose, x_cm: shift(q.pose.x_cm, 0), y_cm: shift(q.pose.y_cm, 1) } })).filter((q) => inside([q.pose.x_cm, q.pose.y_cm])) : [];
    const zones = keep ? old.zones.map((z) => ({ ...z, poly_cm: z.poly_cm.map((p) => [shift(p[0], 0), shift(p[1], 1)]) })).filter((z) => z.poly_cm.every(inside)) : [];
    const lost = old ? lostText(old, keep, sources.length, zones.length) : "";
    if (lost && !sure) {
      w.working = "";
      A.sheet = { type: "confirm", title: keep ? "Part of your map is outside the frame" : "Start again with this picture?", text: (keep ? "The frame leaves this out: " : "This is another picture. It drops what you placed on the old one: ") + lost + ".",
        ok: keep ? "Leave it out" : "Start again", danger: true, run: () => { A.sheet = null; useArea(A, true); } };
      A.render();
      return;
    }
    const r = await send("api/picture", cut.blob);
    if (r.status !== 200) throw new PictureError("Picture not accepted: " + (r.body.text || ""));
    if (A.blobUrl && !(w.before && w.before.blobUrl === A.blobUrl)) URL.revokeObjectURL(A.blobUrl);
    A.blob = cut.blob; A.blobUrl = URL.createObjectURL(cut.blob);
    A.floorSrc = cut.at ? { at: cut.at, keep: cut.keep, ver: 0 } : null;
    w.cut = { x0, y0, k, plan: !!w.plan, wide: w.plan ? 0 : w.canvas.width, high: w.plan ? 0 : w.canvas.height }; w.turns = 0; w.working = ""; w.step = 3;
    A.set({ schema: 1, picture: { sha: r.body.sha, w: cut.w, h: cut.h, px_per_m: ppm, scale_from: points ? "points" : s ? "rooms" : "guess" }, rooms, sources, zones });
  } catch (e) {
    w.working = ""; w.msg = e instanceof PictureError ? e.message : "The map could not be cut out."; A.render();
  }
}
const round = (px) => Math.round(px / GRID * 100) / 100;
const wideOf = (r) => r.w ?? round(r.box[2] - r.box[0]), longOf = (r) => r.h ?? round(r.box[3] - r.box[1]);        // a typed size, else the drawn one

// "Keep the map as it is": what was there when the set-up was opened, unsaved changes included.
function keepMap(A) {
  const b = A.wiz.before;
  if (A.blobUrl && A.blobUrl !== b.blobUrl) URL.revokeObjectURL(A.blobUrl);
  Object.assign(A, { floorSrc: b.floorSrc, blob: b.blob, blobUrl: b.blobUrl, wiz: null });
  A.cancelTool();
  A.set(b.doc);
}

// The app's own radar needs no search: the owner only shows where it hangs.
function firstSensor(A) {
  const own = A.state.found.find((f) => f.attached) || A.state.found[0];
  if (!A.doc.sources.length && own && !A.tool) { A.tool = "place"; A.placing = own; }
}

function go(A, step) {
  A.leaveTool(); A.sel = null; A.corner = null; A.wiz.step = step;
  if (step === 4) firstSensor(A);
  A.keepDraft(); A.render();
}

// ---------------------------------------------------------------- what the steps show
function wizardScene(A) {
  const w = A.wiz;
  if (w.step > 2) return scene(A);
  if (w.plan) return { w: PLAN_W, h: PLAN_H, box: [0, 0, PLAN_W, PLAN_H], k: GRID / 100, scale: true, grid: GRID, label: "Plan of the home", rect: A.rect,
    rooms: w.plan.map((r, i) => ({ i, box: r.box, name: "Room " + (i + 1), outline: true, dims: true, handle: i === w.pick, sel: i === w.pick, wText: wideOf(r) + " m", hText: longOf(r) + " m" })) };
  const c = w.canvas;
  if (!w.view) w.view = around(w.frame, c.width, c.height);
  return { w: c.width, h: c.height, box: w.whole ? [-20, -20, c.width + 40, c.height + 40] : w.view, k: 0, picture: w.url, crop: w.frame, label: "Your picture" };
}

// What is shown of the picture: the frame as large as possible, with room for its handles. It stands still while something is dragged.
function around(f, W, H) {
  const pad = Math.max(16, 0.03 * Math.max(f[2] - f[0], f[3] - f[1])), x = Math.max(-20, f[0] - pad), y = Math.max(-20, f[1] - pad);
  return [x, y, Math.min(W + 20, f[2] + pad) - x, Math.min(H + 20, f[3] + pad) - y];
}

function wizardTools(A) {
  const w = A.wiz;
  if (w.step > 2) return tools(A);
  if (w.plan) return h("span", { class: "mut small" }, w.plan.length ? "Drag to draw the next room. Tap a room to move it, to change its size or to remove it. One square is 1 m." : "Drag on the map to draw the first room. One square is 1 m.");
  return [btn(w.whole ? "Show only the map" : "Show the whole picture", () => { w.whole = !w.whole; w.view = null; A.render(); }, "sm", { "aria-pressed": String(w.whole) }),
    h("span", { class: "mut small" }, "Drag the corners or the edges of the frame.")];
}

// An exact size of the picked room. Rooms behind it make room; what does not fit is said, and nothing is changed. While a number is being typed
// ("1", "12") every step starts from the plan as it was before.
function typeSize(A, axis, n) {
  const w = A.wiz, key = axis ? "h" : "w", id = w.pick + key, t = w.sizing && w.sizing.id === id && w.sizing.out === w.plan ? w.sizing : { id, plan: w.plan }, most = [PLAN_W, PLAN_H][axis];
  const r = t.plan[w.pick], surface = PLAN_W / GRID + " \u00d7 " + PLAN_H / GRID + " m", bad = (text) => { w.sizeErr = { id, text }; };
  w.sizeErr = null; w.sizing = t;
  if (n === null) return;
  if (Number.isNaN(n)) { bad("Type a number of metres, for example 4.2."); return; }
  if (n < 0.5) { bad("A room is at least 0.5 m wide and long."); return; }
  const room = (most - r.box[axis]) / GRID;
  if (n > room + 1e-9) { bad(n + " m does not fit: the drawing surface is " + surface + ", and from this room's " + (axis ? "upper" : "left") + " edge " + round(most - r.box[axis]) + " m are left. " + (n > most / GRID ? "Type a smaller size." : "Drag the room further " + (axis ? "up" : "to the left") + ", or type a smaller size.")); return; }
  const boxes = growBox(t.plan.map((q) => q.box), w.pick, axis, Math.round(n * GRID)), out = boxes.findIndex((b, j) => j !== w.pick && b[axis + 2] > most && b[axis + 2] > t.plan[j].box[axis + 2]);
  if (out >= 0) { bad(n + " m does not fit: it would push Room " + (out + 1) + " off the drawing surface of " + surface + ". Drag the rooms further " + (axis ? "up" : "to the left") + ", or type a smaller size."); return; }
  w.plan = t.out = t.plan.map((q, j) => (j === w.pick ? { ...q, [key]: n, box: boxes[j] } : { ...q, box: boxes[j] }));
}
function endTyping(A) {
  A.wiz.sizing = A.wiz.sizeErr = null;
  for (const k of Object.keys(A.raw)) if (k.startsWith("plan")) delete A.raw[k];
}

function areaPanel(A) {
  const w = A.wiz;
  if (w.plan) {
    const r = w.plan[w.pick], wrong = (key) => !!w.sizeErr && w.sizeErr.id === w.pick + key;
    const size = (label, i, key) => h("label", { class: "f" }, h("span", null, label), number(A, "plan" + w.pick + key, i ? longOf(r) : wideOf(r), (n) => typeSize(A, i, n), { stay: () => wrong(key), class: wrong(key) ? "err" : "" }));
    return [h("h2", null, "Draw the rooms"), h("p", null, "Drag a rectangle for each room, side by side as in your home. The sizes are shown while you drag, in steps of 10 cm. Tap a room to type its exact size; the rooms beside it make room."),
      r && h("div", { class: "row", key: "size" + w.pick }, size("Width, m (left to right)", 0, "w"), size("Length, m (top to bottom)", 1, "h")),
      r && w.sizeErr && h("p", { class: "bad small", role: "alert" }, w.sizeErr.text),
      w.pick !== undefined && w.plan[w.pick] && btn("Remove room " + (w.pick + 1), () => { w.plan = w.plan.filter((_, i) => i !== w.pick); w.pick = undefined; endTyping(A); A.render(); }, "sm danger"), btn("Use a picture instead", () => { w.step = 1; w.plan = null; endTyping(A); A.render(); }, "sm ghost")];
  }
  const n = w.found ? w.found.group.length : 0;
  return [h("h2", null, "Select the area"), h("p", null, n ? "The frame was put around the rooms automatically. Drag its corners or edges if it cut something off or left buttons of the app inside; \u201cShow the whole picture\u201d brings back the rest." : "Drag the frame around the floor plan."),
    n ? note("ok", "Found " + n + (n === 1 ? " room." : " rooms.") + " The cleaning path was painted over.") : note("held", "No coloured rooms were found in this picture. Drag the frame around the floor plan yourself; the sizes are then set from two points in the next step."),
    h("div", { class: "row wrap" }, btn("Find again", () => take(A, w.raw, true), "", { disabled: !!w.working }), btn("Rotate 90\u00b0", () => { w.turns = (w.turns + 1) % 4; take(A, turned(w.raw), true); }, "", { disabled: !!w.working }), btn("Other picture", () => { w.step = 1; A.render(); }, "ghost"))];
}

function firstPage(A, w) {
  const pick = (e) => { const f = e.target.files[0]; e.target.value = ""; choose(A, f); };
  return h("div", { class: "body scroll", key: "first", ondragover: (e) => e.preventDefault(), ondrop: (e) => { e.preventDefault(); choose(A, e.dataTransfer.files[0]); } }, h("div", { class: "drop" }, h("h2", null, "Start with a picture of your home"),
    h("p", { class: "mut" }, "A screenshot of the map from your robot vacuum app works best. A photo of a floor plan or a drawing is fine too."),
    h("p", null, h("label", { class: "btn pri" + (w.working ? " off" : "") }, w.working || "Choose picture", h("input", { type: "file", id: "file", accept: "image/png,image/jpeg,image/webp", class: "hidden", onchange: pick, disabled: !!w.working }))),
    w.msg && note("warn", h("b", null, "Picture not accepted. "), w.msg),
    h("p", { class: "small mut" }, "PNG, JPEG or WebP, up to 12 MB. The picture is cut and cleaned in this browser; only the cut-out map is stored, on your Home Assistant, and it is sent nowhere else."),
    h("p", null, btn("No picture: draw the rooms as rectangles", () => { Object.assign(w, { plan: [], pick: undefined, step: 2, msg: "", sizing: null, sizeErr: null }); A.render(); }, "ghost")),
    A.state.map && w.before ? h("p", null, btn("Keep the map as it is", () => keepMap(A), "ghost")) : A.doc && h("p", null, btn("Go on with the map you began", () => go(A, 3), "ghost"))));
}

function wizard(A, sideRef, drawMap) {
  const w = A.wiz, step = w.step, found = A.state.found.find((f) => f.attached) || A.state.found[0];
  const bar = h("div", { class: "steps", key: "steps" }, NAMES.map((n, i) => h("span", { class: i + 1 < step ? "done" : i + 1 === step ? "cur" : "", "aria-current": i + 1 === step ? "step" : null }, h("i", null, i + 1 < step ? "\u2713" : i + 1), h("b", null, n))));
  if (step === 1) return [bar, firstPage(A, w), h("div", { class: "foot", key: "foot" }, h("span", { class: "mut small" }, found ? "Sensor found: " + found.node_prefix + "." : "No sensor was heard yet; you can add one later."), h("a", { class: "small", href: "./status" }, "Status of the learner"))];
  const sizes = step === 3, drawn = w.cut && w.cut.plan, clash = sizes && A.doc.picture.scale_from === "rooms" && (scaleOf(A.doc.rooms) || {}).clash;
  const ready = !sizes || (A.doc.picture.scale_from !== "guess" && !A.tooWide() && !clash), panel = step === 2 ? areaPanel(A)
    : sizes ? [h("h2", null, "How big is it?"), h("p", null, drawn ? "The sizes come from your drawing. To change one, go back and tap the room." : "Type the size of one room, or more. One number is enough; every further one makes the scale more exact."), sizesPanel(A, drawn)] : step === 4 ? sensorsPanel(A) : zonesPanel(A);
  const back = step === 2 ? () => { w.step = 1; A.render(); } : step === 3 ? () => { if (w.canvas || w.plan) go(A, 2); else go(A, 1); } : () => go(A, step - 1);
  const next = step === 2 ? btn(w.working || (w.plan ? "Use this plan" : "Use this area"), () => useArea(A), "pri", { disabled: !!w.working || (w.plan ? !w.plan.length || !!w.sizeErr : false) }) : step === 3 ? btn("Next: sensors", () => go(A, 4), "pri", { disabled: !ready })
    : step === 4 ? btn(A.doc.sources.length ? "Next: zones" : "Skip: no sensor now", () => go(A, 5), A.doc.sources.length ? "pri" : "") : btn(A.busy || "Save and finish", () => A.save(), "pri", { disabled: !!A.busy || A.tool === "draw" });
  return [bar, h("div", { class: "body", key: "main" }, h("div", { class: "mapbox" }, drawMap(wizardScene(A)), h("div", { class: "tools" }, wizardTools(A), A.view.zoomButtons())), h("div", { class: "side", ref: sideRef }, panel, (w.msg || A.saveErr) && note("warn", w.msg || A.saveErr))),
    h("div", { class: "foot", key: "foot" }, btn("Back", back, "", { disabled: !!w.working || !!A.busy }), step === 5 && h("span", { class: "mut small hide-ph" }, "Zones can also be drawn later."), next)];
}

// ---------------------------------------------------------------- gestures of step 2; null = not ours
const grid = (v, max) => Math.min(max, Math.max(0, Math.round(v / SNAP) * SNAP));

function wizardTap(A, p, hit) {
  const w = A.wiz;
  if (w.step !== 2) return false;
  if (w.plan) { endTyping(A); w.pick = hit && hit.startsWith("room:") ? +hit.slice(5) : undefined; A.render(); }
  return true;
}

function wizardStart(A, hit, p) {
  const w = A.wiz, [what, id] = (hit || "").split(":");
  if (w.step !== 2) return null;
  const drag = (d) => { const plan = w.plan, frame = w.frame; A.drag = { wizard: true, from: p, undo: () => { w.plan = plan; w.frame = frame; A.rect = null; }, ...d }; return true; };
  if (!w.plan) return what === "crop" ? drag({ kind: "crop", side: id }) : false;
  endTyping(A);
  const b = w.plan[w.pick], deep = 12 * A.view.k;                                 // near its edge a new room begins: neighbours share a wall
  if (what === "size" || (what === "room" && +id === w.pick && p[0] > b.box[0] + deep && p[0] < b.box[2] - deep && p[1] > b.box[1] + deep && p[1] < b.box[3] - deep)) { return drag({ kind: what, i: +id, box: w.plan[+id].box }); }
  if (w.plan.length >= 48) return false;
  const q = [grid(p[0], PLAN_W), grid(p[1], PLAN_H)];
  w.pick = w.plan.length;
  return drag({ kind: "new", at: q });
}

function wizardMove(A, p) {
  const w = A.wiz, d = A.drag;
  if (d.kind === "crop") {
    const f = w.frame.slice(), c = w.canvas, least = 40, x = Math.round(p[0]), y = Math.round(p[1]);
    if (d.side.includes("w")) f[0] = Math.max(0, Math.min(f[2] - least, x));
    if (d.side.includes("e")) f[2] = Math.min(c.width, Math.max(f[0] + least, x));
    if (d.side.includes("n")) f[1] = Math.max(0, Math.min(f[3] - least, y));
    if (d.side.includes("s")) f[3] = Math.min(c.height, Math.max(f[1] + least, y));
    w.frame = f; w.touched = true;
  } else {
    const x = grid(p[0], PLAN_W), y = grid(p[1], PLAN_H), least = 25;
    let b;
    if (d.kind === "new") {
      b = [Math.min(d.at[0], x), Math.min(d.at[1], y), Math.max(d.at[0], x), Math.max(d.at[1], y)];
      w.plan = [...w.plan.slice(0, w.pick), { box: b }];
    } else {
      const o = d.box, dx = Math.min(PLAN_W - o[2], Math.max(-o[0], p[0] - d.from[0])), dy = Math.min(PLAN_H - o[3], Math.max(-o[1], p[1] - d.from[1]));
      b = d.kind === "size" ? [o[0], o[1], Math.max(o[0] + least, x), Math.max(o[1] + least, y)] : [o[0], o[1], o[2], o[3]].map((v, i) => v + Math.round((i % 2 ? dy : dx) / SNAP) * SNAP);
      w.plan = w.plan.map((r, i) => (i !== d.i ? r : d.kind === "size" ? { box: b } : { ...r, box: b }));
    }
  }
  A.render();
}

function wizardEnd(A, d) {
  const w = A.wiz, v = w.view, f = w.frame;
  if (d.kind === "crop" && (A.view.zoom === 1 || f[0] < v[0] || f[1] < v[1] || f[2] > v[0] + v[2] || f[3] > v[1] + v[3])) w.view = null;      // he may have zoomed in on a corner
  if (d.kind === "new") {
    const pick = w.pick;
    w.pick = undefined;
    const r = w.plan[pick];
    if (r && (r.box[2] - r.box[0] < 25 || r.box[3] - r.box[1] < 25)) { w.plan = w.plan.slice(0, -1); A.say("That was very small. Drag from one corner of the room to the opposite one."); }
  }
  A.render();
}

export { startWizard, wizard, wizardScene, wizardTools, wizardTap, wizardStart, wizardMove, wizardEnd };

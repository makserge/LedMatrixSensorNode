// First run: picture, area, sizes, sensors, zones (part C). The document exists from step 3 on; until the last button nothing is saved.
import { send } from "./api.js";
import { btn, h, note } from "./ui.js";
import { scaleOf } from "./docmodel.js";
import { clean, cutOut, drawnPlan, openPicture, toPng, turned, PictureError } from "./picture.js";
import { scene, sensorsPanel, sizesPanel, tools } from "./panels.js";
import { zonesPanel } from "./zones.js";

const NAMES = ["Picture", "Area", "Sizes", "Sensors", "Zones"];
const GRID = 50, PLAN_W = 1000, PLAN_H = 700, SNAP = 5;                             // a drawn plan: 50 px = 1 m, steps of 10 cm

function startWizard(A, step = 1) {
  A.wiz = { step, msg: "", working: "", canvas: null, url: null, found: null, frame: null, touched: false, plan: null, cut: null };
  if (step === 4) firstSensor(A);
}

const wait = () => new Promise((ok) => setTimeout(ok, 30));                          // lets the page show what it is doing

async function take(A, raw) {
  const w = A.wiz;
  w.working = "Finding the rooms\u2026"; w.msg = ""; A.render();
  await wait();
  const { canvas, found } = clean(raw), url = URL.createObjectURL(await toPng(canvas));
  if (w.url) URL.revokeObjectURL(w.url);
  Object.assign(w, { raw, canvas, found, url, touched: false, plan: null, working: "", step: 2, cut: null,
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

// The cut-out becomes the document's picture. Sizes, sensors and zones of an earlier pass through this step keep their place.
async function useArea(A) {
  const w = A.wiz;
  if (w.working) return;
  w.working = "Cutting out the map\u2026"; w.msg = ""; A.render();
  await wait();
  try {
    const cut = w.plan ? await drawnPlan(w.plan.map((r) => r.box)) : await cutOut(w.canvas, w.found, w.frame, w.touched);
    const r = await send("api/picture", cut.blob);
    if (r.status !== 200) throw new PictureError("Picture not accepted: " + (r.body.text || ""));
    const old = A.doc, was = w.cut, rooms = cut.rooms.slice(0, 48).map((q, i) => {
      const o = old && was && was.plan === !!w.plan && old.rooms.find((x) => x.part === q.part), p = w.plan && w.plan[q.part - 1];
      return { id: "new" + (i + 1), part: q.part, name: o ? o.name : "Room " + (i + 1), box_px: q.box, w_m: p ? round(p.box[2] - p.box[0]) : o ? o.w_m : null, h_m: p ? round(p.box[3] - p.box[1]) : o ? o.h_m : null };
    });
    const x0 = w.plan ? Math.min(...w.plan.map((q) => q.box[0])) - 25 : w.frame[0], y0 = w.plan ? Math.min(...w.plan.map((q) => q.box[1])) - 25 : w.frame[1], k = w.plan ? 1 : cut.w / (w.frame[2] - w.frame[0]);
    const s = scaleOf(rooms), points = old && was && !w.plan && !was.plan && old.picture.scale_from === "points";
    const ppm = points ? old.picture.px_per_m * k / was.k : s ? s.ppm : cut.w / 12;
    const shift = (cm, i) => ((cm * old.picture.px_per_m / 100 / was.k + (i ? was.y0 - y0 : was.x0 - x0)) * k) * 100 / ppm, keep = old && was && was.plan === !!w.plan;
    if (A.blobUrl) URL.revokeObjectURL(A.blobUrl);
    A.blob = cut.blob; A.blobUrl = URL.createObjectURL(cut.blob);
    A.floorSrc = cut.at ? { at: cut.at, keep: cut.keep, ver: 0 } : null;
    w.cut = { x0, y0, k, plan: !!w.plan }; w.working = ""; w.step = 3;
    const inside = (q) => q[0] >= 0 && q[1] >= 0 && q[0] * ppm / 100 <= cut.w && q[1] * ppm / 100 <= cut.h;
    A.set({ schema: 1, picture: { sha: r.body.sha, w: cut.w, h: cut.h, px_per_m: ppm, scale_from: points ? "points" : s ? "rooms" : "guess" }, rooms,
      sources: keep ? old.sources.map((q) => ({ ...q, pose: { ...q.pose, x_cm: shift(q.pose.x_cm, 0), y_cm: shift(q.pose.y_cm, 1) } })).filter((q) => inside([q.pose.x_cm, q.pose.y_cm])) : [],
      zones: keep ? old.zones.map((z) => ({ ...z, poly_cm: z.poly_cm.map((p) => [shift(p[0], 0), shift(p[1], 1)]) })).filter((z) => z.poly_cm.every(inside)) : [] });
  } catch (e) {
    w.working = ""; w.msg = e instanceof PictureError ? e.message : "The map could not be cut out."; A.render();
  }
}
const round = (px) => Math.round(px / GRID * 10) / 10;

// The app's own radar needs no search: the owner only shows where it hangs.
function firstSensor(A) {
  const own = A.state.found.find((f) => f.attached) || A.state.found[0];
  if (!A.doc.sources.length && own && !A.tool) { A.tool = "place"; A.placing = own; }
}

function go(A, step) {
  A.cancelTool(); A.sel = null; A.corner = null; A.wiz.step = step;
  if (step === 4) firstSensor(A);
  A.keepDraft(); A.render();
}

// ---------------------------------------------------------------- what the steps show
function wizardScene(A) {
  const w = A.wiz;
  if (w.step > 2) return scene(A);
  if (w.plan) return { w: PLAN_W, h: PLAN_H, box: [0, 0, PLAN_W, PLAN_H], k: GRID / 100, scale: true, grid: GRID, label: "Plan of the home", rect: A.rect,
    rooms: w.plan.map((r, i) => ({ i, box: r.box, name: "Room " + (i + 1), outline: true, dims: true, handle: i === w.pick, sel: i === w.pick, wText: round(r.box[2] - r.box[0]) + " m", hText: round(r.box[3] - r.box[1]) + " m" })) };
  const c = w.canvas;
  return { w: c.width, h: c.height, box: [-20, -20, c.width + 40, c.height + 40], k: 0, picture: w.url, crop: w.frame, label: "Your picture" };
}

function wizardTools(A) {
  const w = A.wiz;
  if (w.step > 2) return tools(A);
  if (w.plan) return h("span", { class: "mut small" }, w.plan.length ? "Drag to draw the next room. Tap a room to move it, to change its size or to remove it. One square is 1 m." : "Drag on the map to draw the first room. One square is 1 m.");
  return h("span", { class: "mut small" }, "Drag the corners or the edges of the frame.");
}

function areaPanel(A) {
  const w = A.wiz;
  if (w.plan) {
    return [h("h2", null, "Draw the rooms"), h("p", null, "Drag a rectangle for each room, side by side as in your home. The sizes are shown while you drag, in steps of 10 cm; you can type them exactly in the next step."),
      w.pick !== undefined && w.plan[w.pick] && btn("Remove room " + (w.pick + 1), () => { w.plan = w.plan.filter((_, i) => i !== w.pick); w.pick = undefined; A.render(); }, "sm danger"), btn("Use a picture instead", () => { w.step = 1; w.plan = null; A.render(); }, "sm ghost")];
  }
  const n = w.found ? w.found.group.length : 0;
  return [h("h2", null, "Select the area"), h("p", null, n ? "The frame was put around the rooms automatically. Drag its corners or edges if it cut something off or left buttons of the app inside." : "Drag the frame around the floor plan."),
    n ? note("ok", "Found " + n + (n === 1 ? " room." : " rooms.") + " The cleaning path was painted over.") : note("held", "No coloured rooms were found in this picture. Drag the frame around the floor plan yourself; the sizes are then set from two points in the next step."),
    h("div", { class: "row wrap" }, btn("Find again", () => take(A, w.raw), "", { disabled: !!w.working }), btn("Rotate 90\u00b0", () => { A.doc = null; take(A, turned(w.raw)); }, "", { disabled: !!w.working }), btn("Other picture", () => { w.step = 1; A.render(); }, "ghost"))];
}

function firstPage(A, w) {
  const pick = (e) => { const f = e.target.files[0]; e.target.value = ""; choose(A, f); };
  return h("div", { class: "body scroll", key: "first", ondragover: (e) => e.preventDefault(), ondrop: (e) => { e.preventDefault(); choose(A, e.dataTransfer.files[0]); } }, h("div", { class: "drop" }, h("h2", null, "Start with a picture of your home"),
    h("p", { class: "mut" }, "A screenshot of the map from your robot vacuum app works best. A photo of a floor plan or a drawing is fine too."),
    h("p", null, h("label", { class: "btn pri" + (w.working ? " off" : "") }, w.working || "Choose picture", h("input", { type: "file", id: "file", accept: "image/png,image/jpeg,image/webp", class: "hidden", onchange: pick, disabled: !!w.working }))),
    w.msg && note("warn", h("b", null, "Picture not accepted. "), w.msg),
    h("p", { class: "small mut" }, "PNG, JPEG or WebP, up to 12 MB. The picture is cut and cleaned in this browser; only the cut-out map is stored, on your Home Assistant, and it is sent nowhere else."),
    h("p", null, btn("No picture: draw the rooms as rectangles", () => { Object.assign(w, { plan: [], pick: undefined, step: 2, msg: "" }); A.render(); }, "ghost")),
    A.state.map && h("p", null, btn("Keep the map as it is", () => { A.discard(); A.wiz = null; A.render(); }, "ghost"))));
}

function wizard(A, sideRef, drawMap) {
  const w = A.wiz, step = w.step, found = A.state.found.find((f) => f.attached) || A.state.found[0];
  const bar = h("div", { class: "steps", key: "steps" }, NAMES.map((n, i) => h("span", { class: i + 1 < step ? "done" : i + 1 === step ? "cur" : "", "aria-current": i + 1 === step ? "step" : null }, h("i", null, i + 1 < step ? "\u2713" : i + 1), h("b", null, n))));
  if (step === 1) return [bar, firstPage(A, w), h("div", { class: "foot", key: "foot" }, h("span", { class: "mut small" }, found ? "Sensor found: " + found.node_prefix + "." : "No sensor was heard yet; you can add one later."), h("a", { class: "small", href: "./status" }, "Status of the learner"))];
  const sizes = step === 3, ready = !sizes || (A.doc.picture.scale_from !== "guess" && !A.tooWide()), panel = step === 2 ? areaPanel(A)
    : sizes ? [h("h2", null, "How big is it?"), h("p", null, "Type the size of one room, or more. One number is enough; every further one makes the scale more exact."), sizesPanel(A)] : step === 4 ? sensorsPanel(A) : zonesPanel(A);
  const back = step === 2 ? () => { w.step = 1; A.render(); } : step === 3 ? () => { if (w.canvas || w.plan) go(A, 2); else go(A, 1); } : () => go(A, step - 1);
  const next = step === 2 ? btn(w.working || (w.plan ? "Use this plan" : "Use this area"), () => useArea(A), "pri", { disabled: !!w.working || (w.plan ? !w.plan.length : false) }) : step === 3 ? btn("Next: sensors", () => go(A, 4), "pri", { disabled: !ready })
    : step === 4 ? btn(A.doc.sources.length ? "Next: zones" : "Skip: no sensor now", () => go(A, 5), A.doc.sources.length ? "pri" : "") : btn(A.busy || "Save and finish", () => A.save(), "pri", { disabled: !!A.busy || A.tool === "draw" });
  return [bar, h("div", { class: "body", key: "main" }, h("div", { class: "mapbox" }, drawMap(wizardScene(A)), h("div", { class: "tools" }, wizardTools(A))), h("div", { class: "side", ref: sideRef }, panel, (w.msg || A.saveErr) && note("warn", w.msg || A.saveErr))),
    h("div", { class: "foot", key: "foot" }, btn("Back", back, "", { disabled: !!w.working || !!A.busy }), step === 5 && h("span", { class: "mut small hide-ph" }, "Zones can also be drawn later."), next)];
}

// ---------------------------------------------------------------- gestures of step 2; null = not ours
const grid = (v, max) => Math.min(max, Math.max(0, Math.round(v / SNAP) * SNAP));

function wizardTap(A, p, hit) {
  const w = A.wiz;
  if (w.step !== 2) return false;
  if (w.plan) { w.pick = hit && hit.startsWith("room:") ? +hit.slice(5) : undefined; A.render(); }
  return true;
}

function wizardStart(A, hit, p) {
  const w = A.wiz, [what, id] = (hit || "").split(":");
  if (w.step !== 2) return null;
  const drag = (d) => { const plan = w.plan, frame = w.frame; A.drag = { wizard: true, from: p, undo: () => { w.plan = plan; w.frame = frame; A.rect = null; }, ...d }; return true; };
  if (!w.plan) return what === "crop" ? drag({ kind: "crop", side: id }) : false;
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
      w.plan = w.plan.map((r, i) => (i === d.i ? { box: b } : r));
    }
  }
  A.render();
}

function wizardEnd(A, d) {
  const w = A.wiz;
  if (d.kind === "new") {
    const pick = w.pick;
    w.pick = undefined;
    const r = w.plan[pick];
    if (r && (r.box[2] - r.box[0] < 25 || r.box[3] - r.box[1] < 25)) { w.plan = w.plan.slice(0, -1); A.say("That was very small. Drag from one corner of the room to the opposite one."); }
  }
  A.render();
}

export { startWizard, wizard, wizardScene, wizardTools, wizardTap, wizardStart, wizardMove, wizardEnd };

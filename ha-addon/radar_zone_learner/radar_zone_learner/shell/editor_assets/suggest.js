// Suggested zones: places where people stayed, for the map as it is on the page (part C). The app works them out; nothing is made of one
// before "Add zone", and then it is an ordinary new zone. What a zone covers already is left out here, at once, without asking the app again.
import { send } from "./api.js";
import { btn, clock, h, note } from "./ui.js";
import { bbox, inPoly } from "./geom.js";
import { copy } from "./docmodel.js";

const FRESH = 600000, AGAIN = 60000, COVERED = 0.4, SMALLEST = 30;          // cm: a side of a resized outline

// The share of an outline that lies in another one.
function shareIn(poly, other) {
  const b = bbox(poly), o = bbox(other), n = 12;
  if (b[2] <= o[0] || o[2] <= b[0] || b[3] <= o[1] || o[3] <= b[1]) return 0;
  let all = 0, hit = 0;
  for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
    const x = b[0] + (i + 0.5) * (b[2] - b[0]) / n, y = b[1] + (j + 0.5) * (b[3] - b[1]) / n;
    if (inPoly(x, y, poly)) { all++; if (inPoly(x, y, other)) hit++; }
  }
  return all ? hit / all : 0;
}

// ``added``: place id -> the outline "Add zone" took. A zone over it covers the place too, however small or far from it it was made.
const uncovered = (places, zones, added = {}) => places.filter((p) => !zones.some((z) => shareIn(p.poly_cm, z.poly_cm) >= COVERED
  || (Array.isArray(added[p.id]) && shareIn(added[p.id], z.poly_cm) >= COVERED)));

const ADDED = "rzl-map-added";                                                // over a reload of the page, as the unsaved zone is
function readAdded() {
  try { const d = JSON.parse(localStorage.getItem(ADDED)); return d && typeof d === "object" ? d : {}; } catch (e) { return {}; }
}
function add(A, p) {
  const poly = copy(outline(A, p)), before = A.doc.zones.length;
  A.sugSel = null;
  A.addZone(poly);
  if (A.doc.zones.length === before) return;
  A.sug.added = { ...A.sug.added, [p.id]: poly };
  try { localStorage.setItem(ADDED, JSON.stringify(A.sug.added)); } catch (e) { /* no storage */ }
}

function roomAt(doc, x, y) {
  const k = doc.picture.px_per_m / 100, r = doc.rooms.find((m) => x * k >= m.box_px[0] && x * k <= m.box_px[2] && y * k >= m.box_px[1] && y * k <= m.box_px[3]);
  return r ? r.name : "";
}
const middle = (poly) => { const b = bbox(poly); return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]; };

// What the answer depends on. Zones are not in it.
const question = (A) => JSON.stringify([A.doc.picture.sha, Math.round(A.doc.picture.px_per_m * 1000), A.doc.rooms.map((r) => r.box_px),
  A.doc.sources.map((s) => [s.id, s.node_prefix, s.enabled, A.pose(s, true)])]);

function ask(A) {
  const S = A.sug, q = question(A);
  if (S.busy || A.drag || A.busy || (S.q === q && Date.now() - S.at < (S.err ? AGAIN : FRESH))) return;
  const seq = S.seq;
  S.busy = true;
  setTimeout(async () => {
    const doc = A.doc, now = doc ? question(A) : "";
    let r = null;
    if (doc) {
      const map = A.clean();
      map.sources = map.sources.map((s, i) => { const p = A.pose(doc.sources[i], true); return { ...s, pose: { ...s.pose, heading_deg: Math.round(p.heading_deg), mirror: p.mirror } }; });
      r = await send("api/suggest", { map: { ...map, zones: [] } });
    }
    S.busy = false;
    if (S.seq !== seq) { A.render(); return; }                                    // a place was refused meanwhile: this answer is too old
    if (S.q !== now) S.edits = {};                                                // another map or direction: the places lie elsewhere
    S.q = now; S.at = Date.now();
    S.err = r && r.status === 200 ? "" : (r && r.body.text) || "They cannot be read now.";
    if (!S.err) { S.data = r.body; S.spots = doc.sources.map((s, i) => ({ id: s.id, x: Math.round(s.pose.x_cm), y: Math.round(s.pose.y_cm), pose: r.body.poses[i] })); } else S.data = null;
    A.render();
  }, S.data ? 400 : 0);
}

// The places to show now, with the number they have on the map; [] while something else is done.
let memo = {};
function shown(A) {
  if (!A.doc || !A.doc.sources.length) return [];
  ask(A);
  if (!A.sug.data) return [];
  if (!A.sug.added) A.sug.added = readAdded();
  if (memo.data !== A.sug.data || memo.zones !== A.doc.zones) memo = { data: A.sug.data, zones: A.doc.zones, list: uncovered(A.sug.data.places, A.doc.zones, A.sug.added).map((p, i) => ({ ...p, n: i + 1 })) };
  return memo.list;
}

// The outline of a place as the owner has it now: resized or moved by hand before it is added.
const outline = (A, p) => (A.sug.edits && A.sug.edits[p.id]) || p.poly_cm;
function reshape(A, id, poly) { A.sug.edits = { ...A.sug.edits, [id]: poly }; }
// Corner i of the box around the outline is dragged to "to" (cm); the opposite corner stays where it is.
function stretched(poly, i, to) {
  const b = bbox(poly), at = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]], c = at[i], a = at[(i + 2) % 4];
  const f = [0, 1].map((n) => { const was = c[n] - a[n]; return was ? Math.max(Math.min(1, SMALLEST / Math.abs(was)), (to[n] - a[n]) / was) : 1; });
  return poly.map((p) => [a[0] + (p[0] - a[0]) * f[0], a[1] + (p[1] - a[1]) * f[1]]);
}

// The direction the app found for a sensor that is not saved yet: the same one it will have after the save.
function foundPose(A, s) {
  const at = A.sug.spots && A.sug.spots.find((x) => x.id === s.id && x.x === Math.round(s.pose.x_cm) && x.y === Math.round(s.pose.y_cm));
  return at ? at.pose : null;
}

async function refuse(A, p) {
  const S = A.sug, r = await send("api/suggest/no", { at: p.at });
  S.seq++;
  if (r.status !== 200) { A.say(r.body.text); return; }
  if (S.data) S.data = { ...S.data, places: S.data.places.filter((x) => x.id !== p.id), refused: [{ id: r.body.id, ms: A.now(), at_cm: middle(p.poly_cm) }, ...S.data.refused] };
  if (S.edits) delete S.edits[p.id];
  A.say("It will not be suggested again.", () => again(A, r.body.id));
}

async function again(A, id) {
  const S = A.sug, r = await send("api/suggest/again", { id });
  S.seq++;
  if (r.status !== 200 && r.status !== 404) { A.say(r.body.text); return; }
  S.at = 0;
  if (S.data) S.data = { ...S.data, refused: S.data.refused.filter((x) => x.id !== id) };
  A.render();
}

function placeText(A, d) {
  const room = d.at_cm && roomAt(A.doc, ...d.at_cm);
  return (room ? room + ", refused " : "Refused ") + clock(d.ms, A.now());
}

function suggestPanel(A) {
  if (!A.doc.sources.length) return null;
  const list = shown(A), S = A.sug, d = S.data;
  const body = !d ? h("p", { class: "small mut" }, S.err || "Looking where people stayed\u2026") : [
    list.length > 0 && h("p", { class: "small mut" }, "People stayed here for longer than it takes to walk through. Nothing is made of a place before you add it."),
    list.length > 0 && d.cautions.map((t) => note("held", t)),
    list.length > 0 && h("p", { class: "small mut" }, "Tap a place to change its size before adding: drag a corner of its frame, or the place itself."),
    list.map((p) => {
      const poly = outline(A, p), room = roomAt(A.doc, ...middle(poly)), known = A.state.learned_places.find((x) => shareIn(p.poly_cm, x.poly_cm) >= COVERED);
      return h("div", { class: "card" + (A.sugSel === p.id ? " sel" : ""), key: "sug" + p.id, "data-sug": p.id, onclick: (e) => { if (!e.target.closest("button") && A.sugSel !== p.id) { A.sugSel = p.id; A.render(); } }, ref: (el) => { if (A.sugShow === p.id) { A.sugShow = null; setTimeout(() => el.scrollIntoView({ block: "nearest" }), 0); } } },
        h("h4", null, "Place " + p.n + (room ? " \u00b7 " + room : "")), h("p", { class: "small" }, p.why, known && " It is where the learned place \u201c" + known.name + "\u201d is."),
        h("div", { class: "row wrap" }, btn("Add zone", () => add(A, p), "sm pri"), btn("Not a place", () => refuse(A, p), "sm"),
          poly !== p.poly_cm && btn("Reset size", () => { delete A.sug.edits[p.id]; A.render(); }, "sm ghost")));
    }),
    !list.length && h("p", { class: "small mut" }, d.text || "Every place where people stayed has a zone already."),
    d.left_out.map((t) => h("p", { class: "small mut" }, t)),
    d.refused.length > 0 && h("details", { open: !!A.more.refused, ontoggle: (e) => { A.more.refused = e.target.open; } }, h("summary", null, "Not a place (" + d.refused.length + ")"),
      d.refused.map((x) => h("div", { class: "row", key: x.id }, h("span", { class: "grow small" }, placeText(A, x)), btn("Suggest again", () => again(A, x.id), "sm"))))];
  return [h("h3", null, "Suggested zones"), body];
}

export { suggestPanel, shown, outline, reshape, stretched, foundPose, uncovered, shareIn, question };

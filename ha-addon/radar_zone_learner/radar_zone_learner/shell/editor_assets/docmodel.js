// The map document in the page (part C). Pure. Inside the page lengths are fractions of a centimetre; cleaned() makes what the app takes.
import { bbox, floorReader, inPoly, inSector, isSimple } from "./geom.js";

const LIMITS = { sources: 16, zones: 48, rooms: 48, corners: 24, steps: 20, conditions: 5, name: 48, leaveMin: 3, leaveMax: 900, stayMin: 5, stayMax: 720, waitMax: 21600,
  lossMax: 1440, marginMin: -50, marginMax: 100, nightLamps: 10 };
const PREFIX = /^[A-Za-z0-9_/-]{1,64}$/;

const copy = (v) => JSON.parse(JSON.stringify(v));

// "6,4" and "6.4" -> 6.4; empty -> null; anything else -> NaN.
function num(text) {
  const t = String(text ?? "").trim().replace(",", ".");
  return t === "" ? null : /^-?(\d+\.?\d*|\.\d+)$/.test(t) ? +t : NaN;
}

const median = (a) => { const s = [...a].sort((x, y) => x - y), n = s.length; return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2; };

// Pixels per metre from the typed sizes: {ppm, used, off: [{room, key, ppm, other}], agree (largest difference, %), clash}, or null. clash:
// the numbers contradict each other and nothing says which is right; "other" is what a contradicting number gives.
function scaleOf(rooms) {
  const all = [];
  rooms.forEach((r, i) => {
    if (r.w_m > 0) all.push({ room: i, key: "w_m", ppm: (r.box_px[2] - r.box_px[0]) / r.w_m });
    if (r.h_m > 0) all.push({ room: i, key: "h_m", ppm: (r.box_px[3] - r.box_px[1]) / r.h_m });
  });
  if (!all.length) return null;
  const ppm = median(all.map((e) => e.ppm)), diff = (e) => Math.abs(e.ppm / ppm - 1), good = all.filter((e) => diff(e) <= 0.15).length;
  const lo = Math.min(...all.map((e) => e.ppm)), hi = Math.max(...all.map((e) => e.ppm));
  const clash = all.length > 1 && (good < all.length / 2 || (all.length === 2 && hi / lo > 1.15));
  const off = (clash ? all : all.filter((e) => diff(e) > 0.15)).map((e) => ({ ...e, other: !clash ? ppm : hi - e.ppm > e.ppm - lo ? hi : lo }));
  return { ppm, used: all.length, off, clash, agree: 100 * Math.max(...all.filter((e) => diff(e) <= 0.15).map(diff), 0) };
}

// A new scale: sensors and zones stay on the same spot of the picture.
function rescale(doc, ppm, from) {
  const k = doc.picture.px_per_m / ppm, f = (v) => v * k;
  const out = { ...doc, picture: { ...doc.picture, px_per_m: ppm, scale_from: from },
    zones: doc.zones.map((z) => ({ ...z, poly_cm: z.poly_cm.map((p) => p.map(f)) })),
    sources: doc.sources.map((s) => ({ ...s, pose: { ...s.pose, x_cm: f(s.pose.x_cm), y_cm: f(s.pose.y_cm) } })) };
  return out;
}

// The picture turned by 90 degrees clockwise, with everything on it.
function turnDoc(doc) {
  const p = doc.picture, H = p.h * 100 / p.px_per_m, at = ([x, y]) => [H - y, x];
  return { ...doc, picture: { ...p, w: p.h, h: p.w },
    rooms: doc.rooms.map((r) => ({ ...r, box_px: [p.h - r.box_px[3], r.box_px[0], p.h - r.box_px[1], r.box_px[2]], w_m: r.h_m, h_m: r.w_m })),
    zones: doc.zones.map((z) => ({ ...z, poly_cm: z.poly_cm.map(at) })),
    sources: doc.sources.map((s) => { const [x, y] = at([s.pose.x_cm, s.pose.y_cm]); return { ...s, pose: { ...s.pose, x_cm: x, y_cm: y, heading_deg: (s.pose.heading_deg + 90) % 360 } }; }) };
}

function freshId(list) {
  let n = 1;
  while (list.some((x) => x.id === "new" + n)) n++;
  return "new" + n;
}

function freeName(list, base) {
  let n = list.length + 1;
  while (list.some((x) => x.name === base + " " + n)) n++;
  return base + " " + n;
}

const newZone = (doc, poly, name) => ({ id: freshId(doc.zones), name: name || freeName(doc.zones, "Zone"), poly_cm: poly, count_passers: false, margin_cm: 25,
  sources: "auto", enter: { conditions: [], steps: [] }, leave: { after_s: 120, after_mode: "auto", conditions: [], steps: [] },
  on_sensor_loss: { mode: "nothing" } });

const newSource = (doc, found, x, y, heading) => ({ id: freshId(doc.sources), type: found.type || "ld2454", name: doc.sources.length ? freeName(doc.sources, "Radar") : "Radar",
  node_prefix: found.node_prefix, attached: !!found.attached, enabled: true,
  pose: { x_cm: x, y_cm: y, heading_deg: heading, heading_mode: "auto", mirror: false, mirror_mode: "auto" }, range_cm: 600, fov_deg: 120 });

const given = (o, k) => (o[k] === null || o[k] === undefined ? {} : { [k]: Math.round(o[k]) });         // left out when it is not known

// What goes to the server: known keys in a fixed order, whole centimetres.
function cleaned(doc, floor) {
  if (!doc) return null;
  const r = Math.round, list = (l) => ({ conditions: l.conditions, steps: l.steps });
  return { schema: 1,
    picture: { sha: doc.picture.sha, w: doc.picture.w, h: doc.picture.h, px_per_m: r(doc.picture.px_per_m * 1000) / 1000, scale_from: doc.picture.scale_from },
    rooms: doc.rooms.map((m) => ({ id: m.id, name: m.name, box_px: m.box_px.map(r), w_m: m.w_m ?? null, h_m: m.h_m ?? null })),
    floor,
    sources: doc.sources.map((s) => ({ id: s.id, type: s.type, name: s.name, node_prefix: s.node_prefix, attached: s.attached, enabled: s.enabled,
      pose: { x_cm: r(s.pose.x_cm), y_cm: r(s.pose.y_cm), heading_deg: ((r(s.pose.heading_deg) % 360) + 360) % 360, heading_mode: s.pose.heading_mode,
        mirror: s.pose.mirror, mirror_mode: s.pose.mirror_mode, ...given(s.pose, "height_cm"), ...given(s.pose, "tilt_deg") }, range_cm: r(s.range_cm), fov_deg: r(s.fov_deg),
      ...(s.beam2 ? { beam2: { turn_deg: r(s.beam2.turn_deg), range_cm: r(s.beam2.range_cm), fov_deg: r(s.beam2.fov_deg) } } : {}) })),
    zones: doc.zones.map((z) => ({ id: z.id, name: z.name, poly_cm: z.poly_cm.map((p) => p.map(r)), count_passers: z.count_passers, margin_cm: z.margin_cm,
      sources: z.sources, enter: list(z.enter), leave: { after_s: z.leave.after_s, after_mode: z.leave.after_mode, ...list(z.leave), ...given(z.leave, "stay_min"), ...(z.night && z.leave.stay_min !== undefined ? given(z.leave, "stay_night_min") : {}) },
      on_sensor_loss: z.on_sensor_loss, ...(z.night ? { night: z.night } : {}) })) };
}

// What the page can see by itself before it asks the server. Same shape as the server's issues.
function check(doc, floorTooLarge) {
  const out = [], bad = (path, text) => out.push({ path, code: "page", text, level: "error" });
  if (floorTooLarge) bad("picture/px_per_m", "With this scale the map would be more than 50 m wide. Check the sizes you typed.");
  if (doc.picture.scale_from === "guess" && doc.zones.length) bad("picture/scale_from", "The size of the map is not known yet: type the size of a room.");
  if (doc.picture.scale_from === "rooms" && (scaleOf(doc.rooms) || {}).clash) bad("picture/scale_from", "The sizes of the rooms contradict each other, so the scale is not known. Correct one of them, or leave it empty.");
  doc.rooms.forEach((m, i) => {
    if (Number.isNaN(m.w_m) || Number.isNaN(m.h_m)) bad("rooms/" + i, "The size of \u201c" + m.name + "\u201d is not a number of metres.");
    if (!m.name.trim()) bad("rooms/" + i + "/name", "Give every room a name.");
  });
  doc.zones.forEach((z, i) => {
    const at = "zones/" + i;
    if (!z.name.trim()) bad(at + "/name", "Give this zone a name.");
    if (!isSimple(z.poly_cm)) bad(at + "/poly_cm", "The outline of \u201c" + z.name + "\u201d crosses itself. Move a corner.");
    if (!(z.leave.after_s >= LIMITS.leaveMin && z.leave.after_s <= LIMITS.leaveMax)) bad(at + "/leave/after_s", "The time after leaving must be from 3 seconds to 15 minutes.");
    const stay = z.leave.stay_min;
    if (stay !== null && stay !== undefined && !(stay >= LIMITS.stayMin && stay <= LIMITS.stayMax)) bad(at + "/leave/stay_min", "The longest stay without being seen must be from 5 minutes to 12 hours.");
    const dark = z.leave.stay_night_min;
    if (z.night && stay !== undefined && dark !== null && dark !== undefined && !(dark >= LIMITS.stayMin && dark <= LIMITS.stayMax)) bad(at + "/leave/stay_night_min", "The longest stay at night must be from 5 minutes to 12 hours.");
    if (!(z.margin_cm >= LIMITS.marginMin && z.margin_cm <= LIMITS.marginMax)) bad(at + "/margin_cm", "The tolerance at the edge must be from -50 to 100 cm.");
    if (z.night && !z.night.lamps.length) bad(at + "/night/lamps", "Choose at least one lamp for the night, or switch the night light off.");
    if (z.night && !(z.night.from && z.night.until)) bad(at + "/night/from", "Give the time the night light begins and ends.");
    const l = z.on_sensor_loss;
    if (l.mode === "run_leave" && !(l.after_min >= 1 && l.after_min <= LIMITS.lossMax)) bad(at + "/on_sensor_loss/after_min", "The time without a sensor must be from 1 minute to 24 hours.");
    if (Array.isArray(z.sources) && !z.sources.length) bad(at + "/sources", "Choose at least one sensor, or \u201cAutomatic\u201d.");
  });
  doc.sources.forEach((s, i) => {
    const at = "sources/" + i;
    if (!s.name.trim()) bad(at + "/name", "Give this sensor a name.");
    if (!(s.pose.heading_deg >= -360 && s.pose.heading_deg <= 720)) bad(at + "/pose/heading_deg", "The direction must be a number from 0 to 359.");
    if (Number.isNaN(s.pose.x_cm) || Number.isNaN(s.pose.y_cm)) bad(at + "/pose", "The distance from the wall must be a number of centimetres.");
    if (s.pose.height_cm !== null && s.pose.height_cm !== undefined && !(s.pose.height_cm >= 0 && s.pose.height_cm <= 500)) bad(at + "/pose/height_cm", "The height must be from 0 to 500 cm.");
    if (s.pose.tilt_deg !== null && s.pose.tilt_deg !== undefined && !(s.pose.tilt_deg >= -90 && s.pose.tilt_deg <= 90)) bad(at + "/pose/tilt_deg", "The tilt must be from -90 to 90 degrees.");
    if (s.beam2 && !(s.beam2.turn_deg >= -180 && s.beam2.turn_deg <= 180)) bad(at + "/beam2/turn_deg", "The turn of the LD2412 must be from -180 to 180 degrees.");
    if (s.beam2 && !(s.beam2.range_cm >= 50 && s.beam2.range_cm <= 2000)) bad(at + "/beam2/range_cm", "The range of the LD2412 must be from 0.5 to 20 m.");
    if (s.beam2 && !(s.beam2.fov_deg >= 10 && s.beam2.fov_deg <= 360)) bad(at + "/beam2/fov_deg", "The field of view of the LD2412 must be from 10 to 360 degrees.");
    if (!(s.range_cm >= 50 && s.range_cm <= 2000)) bad(at + "/range_cm", "The range must be from 0.5 to 20 m.");
    if (!(s.fov_deg >= 10 && s.fov_deg <= 360)) bad(at + "/fov_deg", "The field of view must be from 10 to 360 degrees.");
  });
  return out;
}

// Which sensors see at least 30 % of the zone; pose(source) is the pose in force.
function covering(zone, sources, pose) {
  const b = bbox(zone.poly_cm), pts = [];
  for (let i = 0; i < 14; i++) for (let j = 0; j < 14; j++) {
    const x = b[0] + (i + 0.5) * (b[2] - b[0]) / 14, y = b[1] + (j + 0.5) * (b[3] - b[1]) / 14;
    if (inPoly(x, y, zone.poly_cm)) pts.push([x, y]);
  }
  return sources.filter((s) => {
    if (!s.enabled) return false;
    if (Array.isArray(zone.sources)) return zone.sources.includes(s.id);
    const p = pose(s);
    return pts.length > 0 && pts.filter((q) => inSector(p, s.range_cm, s.fov_deg, q[0], q[1])).length >= 0.3 * pts.length;
  });
}

// The part of a saved map's picture with anything of the home on it, [x, y, width, height] in pixels with some air; null when that is most of it.
function homeBox(map) {
  const p = map.picture, f = map.floor, c = p.px_per_m / 100, at = floorReader(f), b = [Infinity, Infinity, -Infinity, -Infinity];
  const take = (x0, y0, x1, y1) => { b[0] = Math.min(b[0], x0); b[1] = Math.min(b[1], y0); b[2] = Math.max(b[2], x1); b[3] = Math.max(b[3], y1); };
  if (!at) return null;
  for (let r = 0; r < f.h; r++) for (let q = 0; q < f.w; q++) {
    const x = q * f.cell_cm, y = r * f.cell_cm;
    if (at(x + 1, y + 1)) take(x * c, y * c, (x + f.cell_cm) * c, (y + f.cell_cm) * c);
  }
  if (b[2] < b[0]) return null;
  for (const m of map.rooms) take(...m.box_px);
  for (const z of map.zones) for (const [x, y] of z.poly_cm) take(x * c, y * c, x * c, y * c);
  for (const s of map.sources) take(s.pose.x_cm * c, s.pose.y_cm * c, s.pose.x_cm * c, s.pose.y_cm * c);
  const pad = 0.06 * Math.max(b[2] - b[0], b[3] - b[1]), x = Math.max(0, b[0] - pad), y = Math.max(0, b[1] - pad), w = Math.min(p.w, b[2] + pad) - x, h = Math.min(p.h, b[3] + pad) - y;
  return w * h < 0.6 * p.w * p.h ? [x, y, w, h] : null;
}

// Zones say sensors by id; a removed sensor leaves their lists.
function dropSource(doc, id) {
  return { ...doc, sources: doc.sources.filter((s) => s.id !== id), zones: doc.zones.map((z) => {
    if (!Array.isArray(z.sources) || !z.sources.includes(id)) return z;
    const left = z.sources.filter((x) => x !== id);
    return { ...z, sources: left.length ? left : "auto" };
  }) };
}

export { LIMITS, PREFIX, copy, num, scaleOf, rescale, turnDoc, freshId, freeName, newZone, newSource, cleaned, check, covering, dropSource, homeBox };

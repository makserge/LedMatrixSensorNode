// Geometry of the map (part C). toMap and toRadar must equal core/mapgeom.py, see POSE_VECTORS in tests/editor_fixtures.py.
// Radar metres -> map centimetres. heading 0 = up, 90 = right. Not mirrored: the radar's +x is at its left hand.
const BODY_CM = 100;                                                       // the trunk of a person, as BODY_CM in core/mapgeom.py
const dropM = (pose) => (pose.height_cm === null || pose.height_cm === undefined || Number.isNaN(pose.height_cm) ? 0 : Math.abs(pose.height_cm - BODY_CM) / 100);
// The radar measures the slanted way to a body; this is the way along the floor.
const alongFloor = (d, y) => (!d || y < 0 ? y : Math.sqrt(Math.max(0, y * y - d * d)));

function toMap(pose, xM, yM) {
  yM = alongFloor(dropM(pose), yM);
  const h = pose.heading_deg * Math.PI / 180, s = Math.sin(h), c = Math.cos(h), u = pose.mirror ? -xM : xM;
  return [pose.x_cm + 100 * (-u * c + yM * s), pose.y_cm + 100 * (-u * s - yM * c)];
}

function toRadar(pose, xCm, yCm) {
  const h = pose.heading_deg * Math.PI / 180, s = Math.sin(h), c = Math.cos(h);
  const dx = (xCm - pose.x_cm) / 100, dy = (yCm - pose.y_cm) / 100, u = -dx * c - dy * s;
  const d = dropM(pose), y = dx * s - dy * c;
  return [pose.mirror ? -u : u, d && y >= 0 ? Math.hypot(y, d) : y];
}

// The SVG matrix that draws radar centimetres on a map with k pixels per centimetre.
function radarMatrix(pose, k) {
  const h = pose.heading_deg * Math.PI / 180, s = Math.sin(h), c = Math.cos(h), m = pose.mirror ? -1 : 1;
  const n = [-m * c * k, -m * s * k, s * k, -c * k, pose.x_cm * k, pose.y_cm * k];
  return "matrix(" + n.map((v) => +v.toFixed(5)).join(" ") + ")";
}

// Degrees from a to b on the picture, 0..359, 0 = up, clockwise.
function headingTo(ax, ay, bx, by) {
  return (Math.round(Math.atan2(bx - ax, -(by - ay)) * 180 / Math.PI) + 360) % 360;
}

function turn(a, b) { return Math.abs(((a - b) % 360 + 540) % 360 - 180); }

function sectorPoly(pose, rangeCm, fovDeg) {
  const out = [[pose.x_cm, pose.y_cm]], half = Math.min(fovDeg, 359) / 2;
  for (let i = 0; i <= 24; i++) {
    const a = (pose.heading_deg - half + i * half / 12) * Math.PI / 180;
    if (dropM(pose)) out.push(toMap({ ...pose, heading_deg: pose.heading_deg, mirror: true }, rangeCm / 100 * Math.sin(a - pose.heading_deg * Math.PI / 180), rangeCm / 100 * Math.cos(a - pose.heading_deg * Math.PI / 180)));
    else out.push([pose.x_cm + rangeCm * Math.sin(a), pose.y_cm - rangeCm * Math.cos(a)]);
  }
  return out;
}

function inSector(pose, rangeCm, fovDeg, x, y) {
  if (dropM(pose)) { const [u, v] = toRadar(pose, x, y); return Math.hypot(u, v) * 100 <= rangeCm && Math.abs(Math.atan2(u, v)) * 180 / Math.PI <= fovDeg / 2; }
  const d = Math.hypot(x - pose.x_cm, y - pose.y_cm);
  return d <= rangeCm && (d < 1 || turn(headingTo(pose.x_cm, pose.y_cm, x, y), pose.heading_deg) <= fovDeg / 2);
}

// From which to which height (cm) a radar with this height and tilt sees at a distance; ``half``: half of its viewing angle up and down.
function seenHeights(heightCm, tiltDeg, distCm, half = 35) {
  const at = (a) => (a >= 90 ? -Infinity : a <= -90 ? Infinity : heightCm - distCm * Math.tan(a * Math.PI / 180));
  return [Math.max(0, at(tiltDeg + half)), Math.max(0, at(tiltDeg - half))];
}

function inPoly(x, y, poly) {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [ax, ay] = poly[i], [bx, by] = poly[j];
    if ((ay > y) !== (by > y) && x < (bx - ax) * (y - ay) / (by - ay) + ax) c = !c;
  }
  return c;
}

function polyArea(poly) {
  let a = 0;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) a += poly[j][0] * poly[i][1] - poly[i][0] * poly[j][1];
  return Math.abs(a) / 2;
}

function bbox(poly) {
  const xs = poly.map((p) => p[0]), ys = poly.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

// Where the name of a zone goes: the centre of gravity, or for a hook-shaped zone the middle of its widest row.
function labelPoint(poly) {
  let a = 0, x = 0, y = 0;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const f = poly[j][0] * poly[i][1] - poly[i][0] * poly[j][1];
    a += f; x += (poly[j][0] + poly[i][0]) * f; y += (poly[j][1] + poly[i][1]) * f;
  }
  const b = bbox(poly);
  if (Math.abs(a) > 1e-6 && inPoly(x / (3 * a), y / (3 * a), poly)) return [x / (3 * a), y / (3 * a)];
  let best = [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2], width = 0;
  for (let r = 1; r < 12; r++) {
    const yy = b[1] + (b[3] - b[1]) * r / 12, xs = [];
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [ax, ay] = poly[i], [bx, by] = poly[j];
      if ((ay > yy) !== (by > yy)) xs.push((bx - ax) * (yy - ay) / (by - ay) + ax);
    }
    xs.sort((p, q) => p - q);
    for (let i = 0; i + 1 < xs.length; i += 2) if (xs[i + 1] - xs[i] > width) { width = xs[i + 1] - xs[i]; best = [(xs[i] + xs[i + 1]) / 2, yy]; }
  }
  return best;
}

function side(a, b, c) { return Math.sign((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])); }
function on(a, b, c) {
  return Math.min(a[0], b[0]) <= c[0] && c[0] <= Math.max(a[0], b[0]) && Math.min(a[1], b[1]) <= c[1] && c[1] <= Math.max(a[1], b[1]);
}
function crossing(a, b, c, d) {
  const p = side(a, b, c), q = side(a, b, d), r = side(c, d, a), s = side(c, d, b);
  return (p !== q && r !== s) || (!p && on(a, b, c)) || (!q && on(a, b, d)) || (!r && on(c, d, a)) || (!s && on(c, d, b));
}
// No edge crosses or touches another one.
function isSimple(poly) {
  const n = poly.length;
  if (n < 3) return false;
  for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
    if (poly[i][0] === poly[j][0] && poly[i][1] === poly[j][1]) return false;
    if (j === i + 1 || (i === 0 && j === n - 1)) continue;
    if (crossing(poly[i], poly[(i + 1) % n], poly[j], poly[(j + 1) % n])) return false;
  }
  return polyArea(poly) > 0;
}

// ---------------------------------------------------------------- the floor: 10 cm cells, one bit each (contract, section 4)
const CELL = 10, MAX_CELLS = 500;

// at(x, y): is this picture pixel floor? null when the map would be larger than the app takes.
function makeFloor(at, wPx, hPx, pxPerM) {
  const w = Math.max(1, Math.ceil(wPx / pxPerM * 10 - 1e-6)), h = Math.max(1, Math.ceil(hPx / pxPerM * 10 - 1e-6));
  if (w > MAX_CELLS || h > MAX_CELLS) return null;
  const bytes = new Uint8Array((w * h + 7) >> 3), s = pxPerM / 10;
  for (let r = 0; r < h; r++) for (let c = 0; c < w; c++) {
    let n = 0;
    for (const dy of [1 / 6, 0.5, 5 / 6]) for (const dx of [1 / 6, 0.5, 5 / 6]) {
      const x = Math.floor((c + dx) * s), y = Math.floor((r + dy) * s);
      if (x < wPx && y < hPx && at(x, y)) n++;
    }
    if (n >= 5) { const i = r * w + c; bytes[i >> 3] |= 1 << (i & 7); }
  }
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return { cell_cm: CELL, w, h, bits_b64: btoa(bin) };
}

// (xCm, yCm) => is it floor, from the document's floor.
function floorReader(floor) {
  if (!floor) return null;
  const bin = atob(floor.bits_b64), cell = floor.cell_cm;
  return (x, y) => {
    const c = Math.floor(x / cell), r = Math.floor(y / cell);
    if (c < 0 || r < 0 || c >= floor.w || r >= floor.h) return false;
    const i = r * floor.w + c;
    return ((bin.charCodeAt(i >> 3) >> (i & 7)) & 1) === 1;
  };
}

// Before any data: from the point where the sensor hangs towards the largest open floor it can see.
function firstHeading(x, y, floorAt, wCm, hCm, rangeCm, fovDeg) {
  if (!floorAt) return headingTo(x, y, wCm / 2, hCm / 2);
  const step = 15, free = [];
  for (let a = 0; a < 360; a += step) {
    const s = Math.sin(a * Math.PI / 180), c = Math.cos(a * Math.PI / 180);
    let d = 0, last = 0, seen = false;
    for (; d <= rangeCm; d += 5) {
      if (floorAt(x + d * s, y - d * c)) { seen = true; last = d; } else if (seen || d > 50) break;
    }
    free.push(last * last);
  }
  let best = 0, sum = -1;
  const half = Math.max(1, Math.floor(fovDeg / 2 / step)), n = free.length;
  for (let i = 0; i < n; i++) {
    let t = 0;
    for (let k = -half; k <= half; k++) t += free[(i + k + n) % n] * (1 - Math.abs(k) / (4 * half));
    if (t > sum * (1 + 1e-9)) { sum = t; best = i; }
  }
  return sum > 0 ? best * step : headingTo(x, y, wCm / 2, hCm / 2);
}

// Rectangles side by side, number i gets the size px along one axis (0: width, 1: length). What lies behind it there is pushed on, just as far
// as needed, and pushes on in turn; so nothing gets under anything. An overlap that was there before stays as it is.
function growBox(boxes, i, axis, px) {
  const a = axis, z = axis + 2, c = 1 - axis, d = c + 2, wall = 5, out = boxes.map((b) => b.slice()), todo = [i];
  out[i][z] = out[i][a] + px;
  while (todo.length) {
    const m = todo.shift(), was = boxes[m], now = out[m];
    boxes.forEach((b, j) => {
      if (j === m || j === i || b[a] < was[a] || b[z] <= was[z] || Math.min(b[d], was[d]) - Math.max(b[c], was[c]) <= wall) return;      // a few pixels: beside each other
      const by = now[z] - Math.max(0, was[z] - b[a]) - out[j][a];
      if (by > 0) { out[j][a] += by; out[j][z] += by; todo.push(j); }
    });
  }
  return out;
}

export { seenHeights, dropM, alongFloor, growBox, toMap, toRadar, radarMatrix, headingTo, turn, sectorPoly, inSector, inPoly, polyArea, bbox, labelPoint, isSimple, makeFloor, floorReader,
  firstHeading, MAX_CELLS };

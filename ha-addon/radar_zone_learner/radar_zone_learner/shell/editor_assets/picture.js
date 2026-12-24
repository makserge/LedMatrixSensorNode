// Screenshot -> map, all in the browser (part C): the original picture never leaves it. analyse() is pure and works on RGBA pixels.
const MAX_FILE = 12 * 1024 * 1024, MAX_PNG = 3 * 1024 * 1024, WORK_SIDE = 2200, MIN_PART = 0.0015;

class PictureError extends Error {}

// Finds the coloured rooms and paints over the cleaning path (in place). null when there are no coloured rooms.
// -> {parts: [{n, box: [x0, y0, x1, y1]}], labels: Int16Array (0 = nothing, i + 1 = part i), group: [part indices], frame}
function analyse(d, W, H) {
  const total = W * H;
  const dist3 = (r, g, b, k) => Math.abs(r - k[0]) + Math.abs(g - k[1]) + Math.abs(b - k[2]);
  const near = (a, b) => dist3(a[0], a[1], a[2], b);
  // is c a mix of the room colour k with white (the soft edge of the path line)?
  function tint(c, k) {
    let num = 0, den = 0, res = 0;
    for (let j = 0; j < 3; j++) { const v = 255 - k[j]; num += (c[j] - k[j]) * v; den += v * v; }
    const a = den ? num / den : 0;
    if (a < 0.1 || a > 1) return false;
    for (let j = 0; j < 3; j++) res += Math.abs(c[j] - (k[j] + a * (255 - k[j])));
    return res < 30;
  }
  // palette: the frequent saturated colours, without the background (the colour of the picture's corners)
  const corners = [0, W - 1, (H - 1) * W, total - 1].map((p) => [d[p * 4], d[p * 4 + 1], d[p * 4 + 2]]);
  const hist = new Map();
  for (let i = 0; i < total * 4; i += 4) {
    const r = d[i], g = d[i + 1], b = d[i + 2];
    if (Math.max(r, g, b) - Math.min(r, g, b) < 55) continue;
    const key = (r >> 3) << 10 | (g >> 3) << 5 | b >> 3;
    let e = hist.get(key);
    if (!e) hist.set(key, e = [0, 0, 0, 0]);
    e[0]++; e[1] += r; e[2] += g; e[3] += b;
  }
  const clusters = [];
  for (const e of [...hist.values()].sort((a, b) => b[0] - a[0])) {
    const c = [e[1] / e[0], e[2] / e[0], e[3] / e[0]], q = clusters.find((x) => near(x.c, c) < 45);
    if (q) q.n += e[0]; else clusters.push({ c, n: e[0] });
  }
  const cols = [], sizes = [];                                                       // a tint of a colour is the edge of the path in it, unless there is a lot of it: a pale room
  for (const q of clusters.sort((a, b) => b.n - a.n)) {
    if (q.n >= total * 0.001 && !corners.some((k) => near(k, q.c) < 45) && !cols.some((k, i) => q.n < 0.3 * sizes[i] && tint(q.c, k)) && cols.length < 64) { cols.push(q.c); sizes.push(q.n); }
  }
  if (!cols.length) return null;
  // The two passes below visit millions of pixels: plain loops over typed arrays, or WebKit (iPhone, Safari) needs half a
  // minute for a phone screenshot and the page looks frozen.
  function classify() {
    const kind = new Int16Array(total).fill(-1), n = cols.length;
    let last = -1, was = -1;                                                        // screenshots are long runs of one colour
    for (let p = 0, i = 0; p < total; p++, i += 4) {
      const rgb = d[i] << 16 | d[i + 1] << 8 | d[i + 2];
      if (rgb !== last) {
        let best = 40;
        last = rgb; was = -1;
        for (let k = 0; k < n; k++) {
          const c = cols[k], v = Math.abs(d[i] - c[0]) + Math.abs(d[i + 1] - c[1]) + Math.abs(d[i + 2] - c[2]);
          if (v < best) { best = v; was = k; }
        }
      }
      kind[p] = was;
    }
    return kind;
  }
  // the path: light pixels with room colour on most sides, before the next wall
  const kind = classify(), fill = new Int16Array(total).fill(-1), wall = new Uint8Array(total);
  for (let p = 0, i = 0; p < total; p++, i += 4) {
    if (d[i] < 165 && d[i + 1] < 170 && d[i + 2] < 180 && Math.abs(d[i] - d[i + 1]) < 20) wall[p] = 1;
  }
  const DX = new Int8Array([1, -1, 0, 0, 1, -1, 1, -1]), DY = new Int8Array([0, 0, 1, -1, 1, -1, -1, 1]);
  const votes = new Float64Array(cols.length);
  for (let y = 0, p = 0; y < H; y++) for (let x = 0; x < W; x++, p++) {
    const i = p * 4;
    if (kind[p] >= 0 || d[i] + d[i + 1] + d[i + 2] < 560) continue;
    let hits = 0;
    votes.fill(0);
    for (let j = 0; j < 8; j++) {
      const dx = DX[j], dy = DY[j];
      let X = x + dx, Y = y + dy, q = p + dy * W + dx;
      for (let t = 1; t <= 22; t++, X += dx, Y += dy, q += dy * W + dx) {
        if (X < 0 || Y < 0 || X >= W || Y >= H || wall[q] === 1) break;
        const k = kind[q];
        if (k >= 0) { hits++; votes[k] += 23 - t; break; }
      }
      if (hits + 7 - j < 5) break;                                                  // five hits are out of reach
    }
    if (hits < 5) continue;
    let top = 0;
    for (let k = 1; k < votes.length; k++) if (votes[k] > votes[top]) top = k;
    fill[p] = top;
  }
  for (let p = 0; p < total; p++) {
    const k = fill[p] >= 0 ? fill[p] : kind[p];
    if (k < 0) continue;
    kind[p] = k;
    const c = cols[k], i = p * 4;
    d[i] = Math.round(c[0]); d[i + 1] = Math.round(c[1]); d[i + 2] = Math.round(c[2]);
  }
  // connected parts of one colour
  const labels = new Int16Array(total), parts = [], bits = [], stack = [];
  const seen = new Uint8Array(total);
  for (let s0 = 0; s0 < total; s0++) {
    if (seen[s0] || kind[s0] < 0) continue;
    const k = kind[s0], got = [];
    let x0 = W, y0 = H, x1 = 0, y1 = 0;
    stack.push(s0); seen[s0] = 1;
    while (stack.length) {
      const q = stack.pop(), x = q % W, y = (q - x) / W;
      got.push(q);
      if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
      if (x > 0 && !seen[q - 1] && kind[q - 1] === k) { seen[q - 1] = 1; stack.push(q - 1); }
      if (x < W - 1 && !seen[q + 1] && kind[q + 1] === k) { seen[q + 1] = 1; stack.push(q + 1); }
      if (y > 0 && !seen[q - W] && kind[q - W] === k) { seen[q - W] = 1; stack.push(q - W); }
      if (y < H - 1 && !seen[q + W] && kind[q + W] === k) { seen[q + W] = 1; stack.push(q + W); }
    }
    if (got.length > total * MIN_PART) {
      parts.push({ n: got.length, col: k, box: [x0, y0, x1 + 1, y1 + 1] });
      for (const q of got) labels[q] = parts.length;
    } else if (got.length > total * 0.00002) bits.push({ got, col: k, box: [x0, y0, x1 + 1, y1 + 1] });
  }
  if (!parts.length) return null;
  // a room's name or an icon cuts a piece off: it goes back to the room of its colour next to it
  const reach = Math.max(W, H) * 0.02, away = (a, b) => Math.max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3], 0);
  for (const b of bits.sort((x, y) => y.got.length - x.got.length)) {
    let best = -1, least = reach;
    parts.forEach((q, i) => { const g = away(q.box, b.box); if (q.col === b.col && g <= least) { least = g; best = i; } });
    if (best < 0) continue;
    const q = parts[best];
    for (const i of b.got) labels[i] = best + 1;
    q.n += b.got.length;
    q.box = [Math.min(q.box[0], b.box[0]), Math.min(q.box[1], b.box[1]), Math.max(q.box[2], b.box[2]), Math.max(q.box[3], b.box[3])];
  }
  const group = mapParts(parts, labels, W, H), f = [W, H, 0, 0];
  for (const i of group) { const b = parts[i].box; f[0] = Math.min(f[0], b[0]); f[1] = Math.min(f[1], b[1]); f[2] = Math.max(f[2], b[2]); f[3] = Math.max(f[3], b[3]); }
  return { parts, labels, group, frame: withMargin(d, W, H, f) };
}

// The parts that are the map: of all groups of neighbours the one with the most floor, so that one wide button is not taken for it. A small
// part (a legend, a button, a chip) belongs to its neighbours only when it nearly touches them, as rooms do; a large one may lie a little apart.
function mapParts(parts, labels, W, H) {
  const far = Math.max(W, H) * 0.025, close = Math.ceil(Math.max(W, H) * 0.01);
  const beside = (a, b, gap) => a[0] <= b[2] + gap && a[2] >= b[0] - gap && a[1] <= b[3] + gap && a[3] >= b[1] - gap;
  const touches = (i, group) => {
    const b = parts[i].box, x1 = Math.min(W, b[2] + close), y1 = Math.min(H, b[3] + close), is = new Uint8Array(parts.length + 1);
    for (const j of group) is[j + 1] = 1;
    for (let y = Math.max(0, b[1] - close); y < y1; y++) for (let x = Math.max(0, b[0] - close), p = y * W + x; x < x1; x++, p++) if (is[labels[p]] === 1) return true;
    return false;
  };
  let rest = parts.map((_, i) => i).sort((a, b) => parts[b].n - parts[a].n), best = [], most = 0;
  while (rest.length) {
    const group = [rest[0]], small = parts[rest[0]].n * 0.1;
    let grew = true;
    rest = rest.slice(1);
    while (grew) {
      grew = false;
      rest = rest.filter((i) => {
        const near = group.some((j) => beside(parts[i].box, parts[j].box, far)) && (parts[i].n >= small || touches(i, group));
        if (near) { group.push(i); grew = true; }
        return !near;
      });
    }
    const n = group.reduce((sum, i) => sum + parts[i].n, 0);
    if (n > most) { most = n; best = group; }
  }
  return best;
}

// The rooms with some air around them, but without what the app writes there: past the outer wall the margin ends before the next line
// that is not plain background.
const MARGIN = 45, INK = 60;
function withMargin(d, W, H, f) {
  const ink = (p, step, n) => {
    let lo = 765, hi = 0;
    for (let i = p * 4, k = 0; k < n; k++, i += step * 4) { const v = d[i] + d[i + 1] + d[i + 2]; if (v < lo) lo = v; if (v > hi) hi = v; }
    return hi - lo > INK * 3;
  };
  const reach = (room, line) => {
    const most = Math.min(MARGIN, room);
    let blank = false;
    for (let k = 1; k <= most; k++) if (!line(k)) blank = true; else if (blank) return k - 1;
    return most;
  };
  const [x0, y0, x1, y1] = f, wide = x1 - x0;
  const top = y0 - reach(y0, (k) => ink((y0 - k) * W + x0, 1, wide)), low = y1 + reach(H - y1, (k) => ink((y1 + k - 1) * W + x0, 1, wide));
  return [x0 - reach(x0, (k) => ink(top * W + x0 - k, W, low - top)), top, x1 + reach(W - x1, (k) => ink(top * W + x1 + k - 1, W, low - top)), low];
}

// The rooms inside the frame, in the frame's pixels, and which pixel is floor. touched: the owner moved the frame, so what he took in counts.
function roomsIn(found, W, frame, touched) {
  if (!found) return { rooms: [], at: null };
  const [fx, fy, fx1, fy1] = frame, rooms = [], keep = new Uint8Array(found.parts.length + 1);
  found.parts.forEach((p, i) => {
    if (!touched && !found.group.includes(i)) return;
    const b = [Math.max(p.box[0], fx), Math.max(p.box[1], fy), Math.min(p.box[2], fx1), Math.min(p.box[3], fy1)];
    if (b[2] <= b[0] || b[3] <= b[1]) return;
    if ((b[2] - b[0]) * (b[3] - b[1]) < 0.5 * (p.box[2] - p.box[0]) * (p.box[3] - p.box[1])) return;
    keep[i + 1] = 1;
    rooms.push({ part: i + 1, n: p.n, box: b.map((v, j) => v - (j % 2 ? fy : fx)) });
  });
  rooms.sort((a, b) => b.n - a.n);
  return { rooms, at: rooms.length ? (x, y) => keep[found.labels[(y + fy) * W + x + fx]] === 1 : null, keep };
}

// ---------------------------------------------------------------- the browser's side
function isPicture(b) {
  const at = (i, s) => [...s].every((c, j) => b[i + j] === c.charCodeAt(0));
  return (b[0] === 0x89 && at(1, "PNG")) || (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) || (at(0, "RIFF") && at(8, "WEBP"));
}

async function openPicture(file) {
  if (file.size > MAX_FILE) throw new PictureError("The picture is larger than 12 MB.");
  if (!isPicture(new Uint8Array(await file.slice(0, 16).arrayBuffer()))) throw new PictureError("This file is not a PNG, JPEG or WebP picture.");
  const url = URL.createObjectURL(file), im = new Image();
  try {
    await new Promise((ok, bad) => { im.onload = ok; im.onerror = bad; im.src = url; });
  } catch (e) {
    throw new PictureError("This picture cannot be read: the file is damaged.");
  } finally { URL.revokeObjectURL(url); }
  if (im.naturalWidth < 50 || im.naturalHeight < 50) throw new PictureError("This picture is too small to be a map.");
  const k = Math.min(1, WORK_SIDE / Math.max(im.naturalWidth, im.naturalHeight));
  return paint(Math.round(im.naturalWidth * k), Math.round(im.naturalHeight * k), (g, w, h) => {
    g.fillStyle = "#fff"; g.fillRect(0, 0, w, h); g.drawImage(im, 0, 0, w, h);
  });
}

function paint(w, h, draw) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  draw(c.getContext("2d", { willReadFrequently: true }), w, h);
  return c;
}

const turned = (raw) => paint(raw.height, raw.width, (g, w) => { g.translate(w, 0); g.rotate(Math.PI / 2); g.drawImage(raw, 0, 0); });

// {canvas (cleaned), found}
function clean(raw) {
  const canvas = paint(raw.width, raw.height, (g) => g.drawImage(raw, 0, 0)), g = canvas.getContext("2d");
  const px = g.getImageData(0, 0, canvas.width, canvas.height), found = analyse(px.data, canvas.width, canvas.height);
  if (found) g.putImageData(px, 0, 0);
  return { canvas, found };
}

const toPng = (canvas) => new Promise((ok, bad) => canvas.toBlob((b) => (b ? ok(b) : bad(new PictureError("The picture could not be made."))), "image/png"));

// The cut-out as a PNG the app accepts: {blob, w, h, rooms: [{part, box}], at(x, y), k}
async function cutOut(canvas, found, frame, touched) {
  const [x0, y0, x1, y1] = frame.map(Math.round), w0 = x1 - x0, h0 = y1 - y0;
  const { rooms, at, keep } = roomsIn(found, canvas.width, [x0, y0, x1, y1], touched);
  for (let k = 1; k > 0.1; k *= 0.8) {
    const w = Math.max(1, Math.round(w0 * k)), h = Math.max(1, Math.round(h0 * k));
    const blob = await toPng(paint(w, h, (g) => g.drawImage(canvas, x0, y0, w0, h0, 0, 0, w, h)));
    if (blob.size > MAX_PNG) continue;
    return { blob, w, h, keep, rooms: rooms.map((r) => ({ part: r.part, box: r.box.map((v) => Math.round(v * k)) })),
      at: at && ((x, y) => at(Math.min(w0 - 1, Math.floor((x + 0.5) * w0 / w)), Math.min(h0 - 1, Math.floor((y + 0.5) * h0 / h)))) };
  }
  throw new PictureError("The cut-out is too large to be stored: make the frame smaller.");
}

// A map without a picture: rooms as rectangles [x0, y0, x1, y1] in pixels.
const ROOM_COLOURS = ["#bcd7f5", "#f7d6b5", "#c6e7c1", "#f3e7a8", "#dccdf1", "#d5dade", "#f5c9cf", "#bfe6e4"];
async function drawnPlan(boxes) {
  const m = 25, x0 = Math.min(...boxes.map((b) => b[0])) - m, y0 = Math.min(...boxes.map((b) => b[1])) - m;
  const w = Math.max(...boxes.map((b) => b[2])) + m - x0, h = Math.max(...boxes.map((b) => b[3])) + m - y0;
  const rooms = boxes.map((b, i) => ({ part: i + 1, box: [b[0] - x0, b[1] - y0, b[2] - x0, b[3] - y0] }));
  const blob = await toPng(paint(w, h, (g) => {
    g.fillStyle = "#fafafa"; g.fillRect(0, 0, w, h); g.strokeStyle = "#4b5058"; g.lineWidth = 3;
    rooms.forEach(({ box: b }, i) => {
      g.fillStyle = ROOM_COLOURS[i % ROOM_COLOURS.length]; g.fillRect(b[0], b[1], b[2] - b[0], b[3] - b[1]); g.strokeRect(b[0], b[1], b[2] - b[0], b[3] - b[1]);
    });
  }));
  const keep = new Uint8Array(rooms.length + 1).fill(1);
  return { blob, w, h, rooms, keep, at: (x, y) => rooms.some(({ part, box: b }) => keep[part] && x >= b[0] && x < b[2] && y >= b[1] && y < b[3]) };
}

export { analyse, roomsIn, openPicture, turned, clean, cutOut, drawnPlan, toPng, isPicture, PictureError };

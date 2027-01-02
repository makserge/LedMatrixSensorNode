// The map: picture, sensors, zones, people, and every gesture on it (part C). Mouse and touch alike: a tap acts, a drag on a handle moves
// it, a drag on the empty map or two fingers move the map, two fingers or the wheel zoom.
import { h } from "./ui.js";
import { alongFloor, bbox, dropM, labelPoint, radarMatrix, sectorPoly, toMap } from "./geom.js";

const pts = (poly, k) => poly.map((p) => (p[0] * k).toFixed(1) + "," + (p[1] * k).toFixed(1)).join(" ");
const HEAT = [3, 15, 60, 240, 900, 3600];

class MapView {
  // hooks: tap(point, hit), start(hit, point) -> may this be dragged?, move(point), end(point), cancel(), hold(hit), redraw()
  constructor(hooks) {
    this.hooks = hooks;
    this.svg = null; this.box = [0, 0, 100, 100]; this.zoom = 1; this.cx = this.cy = null; this.k = 1;
    this.fingers = new Map(); this.g = null; this.lens = null; this.heatPaths = new WeakMap();
    this.onpointerdown = (e) => this.down(e);
    this.onpointermove = (e) => this.moved(e);
    this.onpointerup = (e) => this.up(e);
    this.onpointercancel = (e) => this.lost(e);
    this.onwheel = (e) => this.wheel(e);
    this.setSvg = (el) => this.attach(el);
  }

  attach(el) {
    if (this.svg === el) return;
    this.svg = el;
    if (this.watch) this.watch.disconnect();
    this.watch = new ResizeObserver(() => this.measure());
    this.watch.observe(el);
    el.addEventListener("wheel", this.onwheel, { passive: false });
  }

  // How many picture pixels one screen pixel is: handles and letters keep their size on the screen.
  measure() {
    if (!this.svg || !this.svg.clientWidth) return;
    const v = this.view(), k = Math.max(v[2] / this.svg.clientWidth, v[3] / this.svg.clientHeight);
    if (Math.abs(k / this.k - 1) > 0.01) { this.k = k; this.hooks.redraw(); }
  }

  fit(box) {
    if (this.box.join() === box.join()) return;
    this.box = box; this.zoom = 1; this.cx = this.cy = null;
    setTimeout(() => this.measure(), 0);
  }

  view() {
    const [x, y, w, hh] = this.box, W = w / this.zoom, H = hh / this.zoom;
    const mid = (c, a, len, part) => Math.min(a + len - part / 2, Math.max(a + part / 2, c ?? a + len / 2));
    return [mid(this.cx, x, w, W) - W / 2, mid(this.cy, y, hh, H) - H / 2, W, H];
  }

  point(e) {
    const m = this.svg.getScreenCTM(), p = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse());
    return [p.x, p.y];
  }

  zoomAt(factor, e) {
    const before = e ? this.point(e) : null, z = Math.min(8, Math.max(1, this.zoom * factor));
    if (z === this.zoom) return;
    const v = this.view(), f = this.zoom / z, c = before || [v[0] + v[2] / 2, v[1] + v[3] / 2];
    this.cx = c[0] + (v[0] + v[2] / 2 - c[0]) * f; this.cy = c[1] + (v[1] + v[3] / 2 - c[1]) * f;
    this.zoom = z;
    this.measure(); this.hooks.redraw();
  }

  wheel(e) { e.preventDefault(); this.zoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.002)), e); }

  pan(dx, dy) {
    const v = this.view();
    this.cx = v[0] + v[2] / 2 - dx; this.cy = v[1] + v[3] / 2 - dy;
    const w = this.view();                                                       // held at the edge: do not run away
    this.cx = w[0] + w[2] / 2; this.cy = w[1] + w[3] / 2;
  }

  down(e) {
    if (e.button > 0 || (this.fingers.size && !this.fingers.has(e.pointerId) && e.pointerType === "mouse")) return;
    this.fingers.set(e.pointerId, [e.clientX, e.clientY]);
    try { this.svg.setPointerCapture(e.pointerId); } catch (x) { /* the pointer is gone already */ }
    if (this.fingers.size === 2) { this.stop(); this.g = { kind: "pinch", ...this.two() }; return; }
    if (this.fingers.size > 2) return;
    const el = e.target.closest && e.target.closest("[data-hit]"), hit = el ? el.getAttribute("data-hit") : null, at = this.point(e);
    this.g = { kind: "press", hit, at, from: [e.clientX, e.clientY], touch: e.pointerType !== "mouse", last: at };
    if (hit) this.g.timer = setTimeout(() => {
      if (this.g && this.g.kind === "press" && this.hooks.hold(hit)) { this.g = { kind: "dead" }; this.hooks.redraw(); }
    }, 600);
  }

  two() {
    const [a, b] = [...this.fingers.values()];
    return { d: Math.max(20, Math.hypot(a[0] - b[0], a[1] - b[1])), m: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] };
  }

  moved(e) {
    if (!this.fingers.has(e.pointerId)) return;
    this.fingers.set(e.pointerId, [e.clientX, e.clientY]);
    const g = this.g;
    if (!g) return;
    if (g.kind === "pinch") {
      if (this.fingers.size !== 2) return;
      const n = this.two(), at = { clientX: n.m[0], clientY: n.m[1] };
      const k = 1 / this.svg.getScreenCTM().a;
      this.pan((n.m[0] - g.m[0]) * k, (n.m[1] - g.m[1]) * k);
      this.zoomAt(n.d / g.d, at);
      g.d = n.d; g.m = n.m;
      this.hooks.redraw();
      return;
    }
    if (g.kind === "press") {
      if (Math.hypot(e.clientX - g.from[0], e.clientY - g.from[1]) < (g.touch ? 9 : 4)) return;
      clearTimeout(g.timer);
      g.high = this.svg.parentNode.offsetHeight;
      g.kind = this.hooks.start(g.hit, g.at) ? "drag" : "pan";
    }
    if (g.kind === "drag") {
      const p = this.point(e);
      if (g.touch) {
        const r = this.svg.getBoundingClientRect();
        this.lens = { at: p, x: e.clientX - r.left, y: e.clientY - r.top, w: r.width };
      }
      this.hooks.move(p); g.last = p;
    } else if (g.kind === "pan") {
      const k = 1 / this.svg.getScreenCTM().a, was = g.pan || g.from;
      this.pan((e.clientX - was[0]) * k, (e.clientY - was[1]) * k);
      g.pan = [e.clientX, e.clientY];
      this.hooks.redraw();
    }
  }

  up(e) {
    if (!this.fingers.delete(e.pointerId)) return;
    const g = this.g;
    if (!g) return;
    clearTimeout(g.timer);
    if (g.kind === "pinch" || g.kind === "dead") { this.g = this.fingers.size ? { kind: "dead" } : null; return; }
    this.g = null; this.lens = null;
    if (g.kind === "press") this.hooks.tap(g.at, g.hit);
    else if (g.kind === "drag") this.hooks.end(g.last);
    this.hooks.redraw();
  }

  lost(e) { if (this.fingers.delete(e.pointerId)) { this.stop(); this.g = null; this.hooks.redraw(); } }

  stop() {                                                                        // a second finger or a lost pointer: nothing was moved
    const g = this.g;
    if (g) { clearTimeout(g.timer); if (g.kind === "drag") this.hooks.cancel(); }
    this.lens = null; this.g = { kind: "dead" };
  }

  // ---------------------------------------------------------------- drawing; o describes the scene, lengths in picture pixels, k = px per cm
  draw(o) {
    this.fit(o.box);
    const u = this.k, k = o.k, v = this.view(), scene = [];
    const circle = (x, y, r, cls, extra) => h("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: (r * u).toFixed(2), class: cls, "stroke-width": (3 * u).toFixed(2), ...extra });
    const text = (x, y, size, cls, t, extra) => h("text", { x: x.toFixed(1), y: y.toFixed(1), "font-size": (size * u).toFixed(2), "stroke-width": (3 * u).toFixed(2), class: cls, ...extra }, t);
    const wide = (n) => ({ "stroke-width": (n * u).toFixed(2) });
    if (o.picture) scene.push(h("image", { href: o.picture, x: 0, y: 0, width: o.w, height: o.h, preserveAspectRatio: "none" }));
    if (o.grid) scene.push(h("path", { class: "grid", d: grid(o.box, o.grid), ...wide(1) }));
    (o.rooms || []).forEach((r) => scene.push(this.room(r, o, u, text, wide, circle)));
    (o.heats || []).forEach((q) => scene.push(h("g", { transform: radarMatrix(q.pose, k), class: "heat" }, this.heat(q.data, dropM(q.pose)))));
    if (o.cells) scene.push(h("g", { transform: "scale(" + k + ")", class: "heat", "data-cells": o.cells.cells.length }, this.heat(o.cells, null)));
    (o.sources || []).forEach((s) => {
      const p = s.pose, poly = s.sector && s.sector.length ? s.sector : sectorPoly(p, s.range_cm, s.fov_deg);
      scene.push(h("polygon", { points: pts(poly, k), class: "sector " + s.cls, ...wide(1), "stroke-dasharray": s.cls === "bad" ? 6 * u + " " + 5 * u : null }));
      if (s.beam2) scene.push(h("polygon", { points: pts(sectorPoly({ ...p, heading_deg: p.heading_deg + s.beam2.turn_deg }, s.beam2.range_cm, s.beam2.fov_deg), k), class: "sector beam2", ...wide(2),
        "stroke-dasharray": 10 * u + " " + 6 * u }));
      for (const [key, cls] of s.beam2 && s.beam2.seen ? [["moving_cm", "moving"], ["still_cm", "still"]] : []) {
        const d = s.beam2.seen[key];
        if (d) scene.push(h("polyline", { points: pts(sectorPoly({ ...p, heading_deg: p.heading_deg + s.beam2.turn_deg }, d, s.beam2.fov_deg).slice(1), k), class: "arc2 " + cls, ...wide(5), "stroke-dasharray": cls === "still" ? 2 * u + " " + 7 * u : null }));
      }
    });
    (o.ignore || []).forEach((c) => {
      const p = toMap(c.pose, c.x_m, c.y_m);
      scene.push(h("circle", { cx: p[0] * k, cy: p[1] * k, r: c.r_m * 100 * k, class: "ignore", ...wide(2), "stroke-dasharray": 5 * u + " " + 4 * u }, h("title", null, "Ignored: " + c.name)));
    });
    (o.places || []).forEach((z) => scene.push(h("polygon", { points: pts(z.poly_cm, k), class: "place", ...wide(2), "stroke-dasharray": 3 * u + " " + 4 * u, "data-hit": "place:" + z.id })));
    const names = [], frame = [];
    (o.suggested || []).forEach((z) => {
      const p = pts(z.poly_cm, k), b = bbox(z.poly_cm), x = (b[0] + b[2]) / 2 * k, y = (b[1] + b[3]) / 2 * k;
      scene.push(h("polygon", { points: p, class: "zone halo", ...wide(5) }),
        h("polygon", { points: p, class: "sug" + (z.sel ? " sel" : ""), ...wide(z.sel ? 3.5 : 2.5), "stroke-dasharray": 8 * u + " " + 5 * u, "data-hit": "sug:" + z.id }, h("title", null, "Suggested place " + z.n)));
      names.push(circle(x, y, 11, "sugdot", wide(2)), text(x, y + 5 * u, 14, "sugno", String(z.n), { "text-anchor": "middle" }));
      if (!z.sel) return;                                                        // the chosen one can be resized: a frame with four handles
      const c = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]];
      frame.push(h("polygon", { points: pts(c, k), class: "sugframe", ...wide(1.5), "stroke-dasharray": 3 * u + " " + 3 * u }));
      c.forEach((q, i) => frame.push(circle(q[0] * k, q[1] * k, 8, "corner"), circle(q[0] * k, q[1] * k, 18, "grab", { "data-hit": "sugsize:" + i, ...wide(0) })));
      frame.push(circle(x, y, 12, "grab", { "data-hit": "sug:" + z.id, ...wide(0) }));      // on top: a small place can still be moved
    });
    (o.zones || []).forEach((z) => {
      const p = pts(z.poly_cm, k), c = labelPoint(z.poly_cm), b = bbox(z.poly_cm), room = (b[2] - b[0]) * k / u;
      scene.push(h("polygon", { points: p, class: "zone halo", ...wide(5) }),
        h("polygon", { points: p, class: "zone " + z.cls, ...wide(2.5), "stroke-dasharray": z.cls === "na" ? 7 * u + " " + 5 * u : null, "data-hit": "zone:" + z.id }));
      names.push(text(c[0] * k, c[1] * k + 5 * u, room < 60 ? 11 : 14, "name", z.name, { "text-anchor": "middle" }));
    });
    (o.sources || []).forEach((s) => scene.push(this.sensor(s, o, u, text, wide, circle)));
    scene.push(...names, ...frame);
    (o.people || []).forEach((p) => scene.push(circle(p.x_cm * k, p.y_cm * k, 13, "person glow", wide(0)), circle(p.x_cm * k, p.y_cm * k, 7, "person", wide(2))));
    if (o.edit) {
      const poly = o.edit.poly_cm;
      poly.forEach((p, i) => {
        const q = poly[(i + 1) % poly.length], x = (p[0] + q[0]) / 2 * k, y = (p[1] + q[1]) / 2 * k;
        if (o.edit.more && Math.hypot(q[0] - p[0], q[1] - p[1]) * k / u > 36) scene.push(circle(x, y, 5, "midpoint"), circle(x, y, 14, "grab", { "data-hit": "mid:" + i, ...wide(0) }));
      });
      poly.forEach((p, i) => scene.push(circle(p[0] * k, p[1] * k, 8, "corner" + (i === o.edit.corner ? " sel" : "")), circle(p[0] * k, p[1] * k, 20, "grab", { "data-hit": "corner:" + i, ...wide(0) })));
    }
    if (o.draft && o.draft.length) {
      scene.push(h("polyline", { points: pts(o.draft, 1), class: "draft", ...wide(3) }));
      o.draft.forEach((p, i) => scene.push(circle(p[0], p[1], 7, "corner")));
      if (o.draft.length > 2) scene.push(circle(o.draft[0][0], o.draft[0][1], 15, "closer", { "stroke-dasharray": 3 * u + " " + 3 * u, "data-hit": "first" }));
    }
    if (o.rect) { const b = o.rect; scene.push(h("rect", { x: Math.min(b[0], b[2]), y: Math.min(b[1], b[3]), width: Math.abs(b[2] - b[0]), height: Math.abs(b[3] - b[1]), class: "rect", ...wide(2.5) })); }
    if (o.measure) {
      if (o.measure.length === 2) scene.push(h("line", { x1: o.measure[0][0], y1: o.measure[0][1], x2: o.measure[1][0], y2: o.measure[1][1], class: "draft", ...wide(3) }));
      o.measure.forEach((p, i) => scene.push(circle(p[0], p[1], 7, "corner"), circle(p[0], p[1], 20, "grab", { "data-hit": "measure:" + i, ...wide(0) })));
    }
    if (o.crop) scene.push(...this.crop(o.crop, o, u, circle, wide));
    const bar = o.scale && k > 0 ? barLength(v[2] / k * 0.25) : 0;
    const x1 = v[0] + v[2] - 14 * u, y1 = v[1] + v[3] - 10 * u, L = this.lens;
    const kids = [h("svg", { class: "scene", viewBox: v.map((n) => n.toFixed(2)).join(" "), preserveAspectRatio: "xMidYMid meet", role: "application", tabindex: "0", "aria-label": o.label,
      ref: this.setSvg, onpointerdown: this.onpointerdown, onpointermove: this.onpointermove, onpointerup: this.onpointerup, onpointercancel: this.onpointercancel,
      oncontextmenu: (e) => e.preventDefault(), onkeydown: o.onkey },
    h("g", { id: "mapscene" }, scene),
    bar && h("g", { class: "scalebar" }, h("line", { x1: x1 - bar * k, y1, x2: x1, y2: y1, ...wide(2) }),
      text(x1 - bar * k / 2, y1 - 4 * u, 11, "bartext", bar >= 100 ? bar / 100 + " m" : bar + " cm", { "text-anchor": "middle" })))];
    if (L) {
      const side = L.y < 130 ? { left: (L.x > L.w / 2 ? L.x - 150 : L.x + 40) + "px", top: Math.max(4, L.y - 55) + "px" } : { left: Math.min(L.w - 114, Math.max(4, L.x - 55)) + "px", top: L.y - 145 + "px" };
      kids.push(h("svg", { class: "lens", viewBox: [L.at[0] - 28 * u, L.at[1] - 28 * u, 56 * u, 56 * u].join(" "), style: side, "aria-hidden": "true" },
        h("use", { href: "#mapscene" }), h("path", { d: "M" + (L.at[0] - 6 * u) + " " + L.at[1] + "h" + 12 * u + "M" + L.at[0] + " " + (L.at[1] - 6 * u) + "v" + 12 * u, class: "cross", ...wide(1) })));
    }
    // the hint or the bar below may change while something is dragged: the map must not move under the finger
    return h("div", { class: "map", style: { "--shape": (o.box[2] / o.box[3]).toFixed(3), ...(this.g && this.g.kind === "drag" && this.g.high ? { flex: "none", height: this.g.high + "px" } : {}) } }, kids);
  }

  zoomButtons() {                                                                // they stand beside the map: on it they would cover a corner
    return h("span", { class: "zoom" }, [["+", "Zoom in", 1.4], ["\u2212", "Zoom out", 1 / 1.4]].map(([t, name, f]) => h("button", { type: "button", class: "btn sm zoomer", "aria-label": name, onclick: () => this.zoomAt(f) }, t)));
  }

  sensor(s, o, u, text, wide, circle) {
    const k = o.k, x = s.pose.x_cm * k, y = s.pose.y_cm * k, a = s.pose.heading_deg * Math.PI / 180, r = 46 * u;
    const hx = x + r * Math.sin(a), hy = y - r * Math.cos(a), right = x > o.w / 2, low = y > o.h - 40 * u;
    return h("g", { class: "sensor " + s.cls },
      h("line", { x1: x, y1: y, x2: hx, y2: hy, ...wide(3) }),
      circle(x, y, s.sel ? 11 : 8, "body"),
      text(x + (right ? -14 : 14) * u, y + (low ? -16 : 26) * u, 13, "label", s.name, { "text-anchor": right ? "end" : "start" }),
      s.edit ? [circle(x, y, 22, "grab", { "data-hit": "dot:" + s.id, ...wide(0) }), circle(hx, hy, 10, "ring"), circle(hx, hy, 22, "grab", { "data-hit": "ring:" + s.id, ...wide(0) })]
        : circle(x, y, 18, "grab", { "data-hit": "sensor:" + s.id, ...wide(0) }));
  }

  room(r, o, u, text, wide, circle) {
    const b = r.box, w = (b[2] - b[0]) / u, hh = (b[3] - b[1]) / u, out = [];
    const upright = (x, y) => text(x, y, 12, "roomname", r.name, { "text-anchor": "middle", transform: "rotate(-90 " + x.toFixed(1) + " " + y.toFixed(1) + ")" });     // a narrow room
    if (r.outline) out.push(h("rect", { x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1], class: "room" + (r.sel ? " sel" : ""), ...wide(r.sel ? 3 : 1.5), "data-hit": "room:" + r.i }));
    if (r.dims) {
      const y = b[1] + 14 * u, x = b[0] + 14 * u;
      if (w > 70) out.push(h("path", { class: "dim", d: "M" + (b[0] + 3 * u) + " " + (y + 4 * u) + "H" + (b[2] - 3 * u), ...wide(1.2) }), text((b[0] + b[2]) / 2, y, 12, "dimtext", r.wText, { "text-anchor": "middle" }));
      if (hh > 60) {
        const cy = (b[1] + b[3]) / 2;
        out.push(h("path", { class: "dim", d: "M" + (x + 4 * u) + " " + (b[1] + 20 * u) + "V" + (b[3] - 3 * u), ...wide(1.2) }),
          text(x, cy, 12, "dimtext", r.hText, { "text-anchor": "middle", transform: "rotate(-90 " + x.toFixed(1) + " " + cy.toFixed(1) + ")" }));
      }
      if (w > 70 && hh > 40) out.push(text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2 + 5 * u, 13, "roomname", r.name, { "text-anchor": "middle" }));
      else if (w > 36 && hh > 60) out.push(upright((b[0] + b[2]) / 2 + 13 * u, (b[1] + b[3]) / 2));
    } else if (r.name && w > 60 && hh > 26) out.push(text(b[0] + 6 * u, b[1] + 17 * u, 12, "roomname", r.name));
    else if (r.name && w > 18 && hh > 60) out.push(upright((b[0] + b[2]) / 2 + 4 * u, (b[1] + b[3]) / 2));
    if (r.handle) out.push(circle(b[2], b[3], 8, "corner"), circle(b[2], b[3], 20, "grab", { "data-hit": "size:" + r.i, ...wide(0) }));
    return h("g", null, out);
  }

  crop(c, o, u, circle, wide) {
    const [x0, y0, x1, y1] = c, mx = (x0 + x1) / 2, my = (y0 + y1) / 2, B = [-o.w, -o.h, 3 * o.w, 3 * o.h];              // also beside the part that is shown
    const spots = [["nw", x0, y0], ["ne", x1, y0], ["sw", x0, y1], ["se", x1, y1], ["n", mx, y0], ["s", mx, y1], ["w", x0, my], ["e", x1, my]];
    return [h("path", { class: "shade", "fill-rule": "evenodd", d: "M" + B[0] + " " + B[1] + "h" + B[2] + "v" + B[3] + "h" + -B[2] + "ZM" + x0 + " " + y0 + "H" + x1 + "V" + y1 + "H" + x0 + "Z" }),
      h("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, class: "cropframe", ...wide(3) }),
      ...[["n", x0, y0, x1, y0], ["s", x0, y1, x1, y1], ["w", x0, y0, x0, y1], ["e", x1, y0, x1, y1]].map(([n, a, b, c1, d]) => h("line", { x1: a, y1: b, x2: c1, y2: d, class: "edge", "data-hit": "crop:" + n, ...wide(32) })),
      ...spots.flatMap(([n, x, y]) => [circle(x, y, 10, "corner"), circle(x, y, 24, "grab", { "data-hit": "crop:" + n, ...wide(0) })])];
  }

  heat(data, drop) {
    const have = this.heatPaths.get(data), floor = (y) => (drop ? 100 * alongFloor(drop, y / 100) : y);
    if (!have || have.drop !== drop) {
      const step = data.cell_cm, d = HEAT.map(() => "");
      for (const [x, y, s] of data.cells) {
        let i = -1;
        while (i + 1 < HEAT.length && s >= HEAT[i + 1]) i++;
        if (i >= 0) d[i] += "M" + (x - step / 2) + " " + +floor(y - step / 2).toFixed(1) + "h" + step + "V" + +floor(y + step / 2).toFixed(1) + "h" + -step + "z";
      }
      this.heatPaths.set(data, { drop, paths: d.map((p, i) => p && h("path", { d: p, "fill-opacity": (0.12 + 0.1 * i).toFixed(2) })).filter(Boolean) });
    }
    return this.heatPaths.get(data).paths;
  }
}

function grid(b, step) {
  let d = "";
  for (let x = Math.ceil(b[0] / step) * step; x <= b[0] + b[2]; x += step) d += "M" + x + " " + b[1] + "v" + b[3];
  for (let y = Math.ceil(b[1] / step) * step; y <= b[1] + b[3]; y += step) d += "M" + b[0] + " " + y + "h" + b[2];
  return d;
}

function barLength(cm) { return [2000, 1000, 500, 200, 100, 50, 20, 10].find((n) => n <= cm) || 0; }

export { MapView };

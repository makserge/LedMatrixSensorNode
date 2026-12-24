// A few lines instead of a framework (part C): h() describes elements, draw() changes only what differs, so that focus, the text being
// typed and the scroll position survive the update once a second. Every text goes in as a text node, never as HTML.
const SVG = "http://www.w3.org/2000/svg";
const LIVE = ["value", "checked", "disabled", "selected", "indeterminate"];

function h(tag, props, ...kids) {
  return { tag, p: props || {}, k: kids.flat(Infinity).filter((x) => x !== null && x !== undefined && x !== false && x !== true && x !== "") };
}

function setProp(el, name, v, old, svg) {
  if (name === "key" || name === "focus" || name === "ref") return;
  if (name.startsWith("on")) { el[name] = v || null; return; }
  if (name === "style") {
    for (const k of Object.keys(old || {})) if (!v || !(k in v)) el.style.removeProperty(k);
    for (const [k, x] of Object.entries(v || {})) el.style.setProperty(k, x);
    return;
  }
  if (!svg && LIVE.includes(name)) {
    const want = name === "value" ? String(v ?? "") : !!v;
    if (el[name] !== want) el[name] = want;
    return;
  }
  if (v === old) return;
  if (v === null || v === undefined || v === false) el.removeAttribute(name);
  else el.setAttribute(name === "className" ? "class" : name, v === true ? "" : String(v));
}

function make(v, svg) {
  if (typeof v !== "object") return document.createTextNode(String(v));
  svg = svg || v.tag === "svg";
  const el = svg ? document.createElementNS(SVG, v.tag) : document.createElement(v.tag);
  update(el, { p: {}, k: [] }, v, svg);
  if (v.p.focus) {                                                            // after the mouse events a browser makes of a tap; not when the user was in a field by then,
    let been = false;                                                         // this one included: on a busy computer he has typed and chosen before the timer comes
    const on = (e) => { if (e.target.matches("input,textarea,select")) been = true; };
    document.addEventListener("focusin", on, true);
    setTimeout(() => { document.removeEventListener("focusin", on, true); if (el.isConnected && !been) el.focus(); }, 0);
  }
  return el;
}

function update(el, old, v, svg) {
  for (const n of Object.keys(old.p)) if (!(n in v.p)) setProp(el, n, undefined, old.p[n], svg);
  const late = [];
  for (const n of Object.keys(v.p)) if (!svg && LIVE.includes(n)) late.push(n); else setProp(el, n, v.p[n], old.p[n], svg);
  children(el, old.k, v.k, svg && v.tag !== "foreignObject");
  for (const n of late) setProp(el, n, v.p[n], old.p[n], svg);              // a select takes its value only when it has its options
  if (v.p.ref) v.p.ref(el);
}

const same = (a, b) => (typeof a === "object" && typeof b === "object" ? a.tag === b.tag && a.p.key === b.p.key : typeof a !== "object" && typeof b !== "object");

function children(el, old, now, svg) {
  const nodes = [...el.childNodes];
  now.forEach((v, i) => {
    if (i >= old.length) el.appendChild(make(v, svg));
    else if (!same(old[i], v)) el.replaceChild(make(v, svg), nodes[i]);
    else if (typeof v !== "object") { if (String(old[i]) !== String(v)) nodes[i].data = String(v); }
    else if (old[i] !== v) update(nodes[i], old[i], v, svg || v.tag === "svg");
  });
  for (let i = now.length; i < old.length; i++) nodes[i].remove();
}

function draw(root, vnodes) {
  children(root, root.shown || [], vnodes, false);
  root.shown = vnodes;
}

// ---------------------------------------------------------------- the usual pieces
const btn = (label, onclick, cls = "", props = {}) => h("button", { type: "button", class: "btn " + cls, onclick, ...props }, label);
const chip = (cls, label, dot) => h("span", { class: "chip " + cls }, dot && h("span", { class: "dot" }), label);
const note = (cls, ...kids) => h("div", { class: "note " + cls }, ...kids);
const seg = (label, options, value, onpick) => h("span", { class: "seg", role: "radiogroup", "aria-label": label }, options.map(([v, t]) =>
  h("button", { type: "button", role: "radio", "aria-checked": String(v === value), class: v === value ? "sel" : "", onclick: () => onpick(v) }, t)));
const field = (label, control, hint) => h("label", { class: "f" }, h("span", null, label), control, hint && h("small", { class: "mut" }, hint));

// A whole-width text input; onput gets the text.
const input = (value, onput, props = {}) => h("input", { type: "text", autocomplete: "off", ...props, class: "inp " + (props.class || ""), value, oninput: (e) => onput(e.target.value) });
const select = (value, options, onpick, props = {}) => h("select", { ...props, class: "inp " + (props.class || ""), value, onchange: (e) => onpick(e.target.value) },
  options.map(([v, t]) => h("option", { value: v }, t)));
const tick = (on, label, onflip) => h("label", { class: "tick" }, h("input", { type: "checkbox", checked: on, onchange: (e) => onflip(e.target.checked) }), h("span", null, label));

function clock(ms, now) {
  const d = new Date(ms), t = String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
  if (new Date(now).toDateString() === d.toDateString()) return t;
  return now - ms < 6 * 86400000 ? d.toLocaleDateString("en-GB", { weekday: "short" }) + " " + t : d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export { h, draw, btn, chip, note, seg, field, input, select, tick, clock };

// Actions as words, forms and YAML (part C). Pure: the catalogue of Home Assistant is handed in. The server judges; this only helps to type.
import { num, LIMITS } from "./docmodel.js";
import { parseAny, dumpYaml } from "./yaml_lite.js";

const TARGET_KEYS = ["entity_id", "device_id", "area_id"];
const NOT_HERE = ["if", "choose", "repeat", "wait_template", "wait_for_trigger", "parallel", "sequence", "stop", "event", "condition", "variables", "then", "else"];
const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const isMap = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

const service = (cat, id) => (cat && cat.services.find((s) => s.id === id)) || null;
const serviceTitle = (s) => s.domain_name + ": " + s.name;

function thing(cat, key, id) {
  const list = cat ? { entity_id: cat.entities, device_id: cat.devices, area_id: cat.areas }[key] : [];
  const x = (list || []).find((e) => e.id === id);
  return x ? x.name : id;
}

function fmtWait(s) {
  const out = [], h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), r = Math.round(s % 60 * 10) / 10;
  if (h) out.push(h + (h === 1 ? " hour" : " hours"));
  if (m) out.push(m + (m === 1 ? " minute" : " minutes"));
  if (r || !out.length) out.push(r + (r === 1 ? " second" : " seconds"));
  return out.join(" ");
}

const short = (v) => { const t = typeof v === "string" ? v : typeof v === "boolean" ? (v ? "yes" : "no") : JSON.stringify(v); return t.length > 60 ? t.slice(0, 57) + "\u2026" : t; };

function stepTitle(step, cat) {
  if (step.delay_s !== undefined) return "Wait " + fmtWait(step.delay_s);
  const s = service(cat, step.action);
  return s ? serviceTitle(s) : step.action;
}

function stepDetail(step, cat) {
  if (step.delay_s !== undefined) return "";
  const s = service(cat, step.action), out = [], t = step.target || {};
  const names = TARGET_KEYS.flatMap((k) => (Array.isArray(t[k]) ? t[k] : t[k] ? [t[k]] : []).map((id) => thing(cat, k, id)));
  if (names.length) out.push(names.length > 4 ? names.slice(0, 3).join(", ") + " and " + (names.length - 3) + " more" : names.join(", "));
  for (const [k, v] of Object.entries(step.data || {})) {
    const f = s && s.fields.find((x) => x.key === k), unit = f && f.selector && f.selector.number && f.selector.number.unit_of_measurement;
    out.push((f ? f.name.toLowerCase() : k) + " " + short(v) + (unit ? " " + unit : ""));
  }
  return out.join(" \u00b7 ");
}

function condText(c, cat) {
  if (c.type === "time") return c.after && c.before ? "between " + c.after + " and " + c.before : c.after ? "after " + c.after : "before " + c.before;
  return thing(cat, "entity_id", c.entity_id) + ({ is_not: " is not ", above: " is above ", below: " is below " }[c.op] || " is ") + c.value;
}

// "A or B, and C": a condition with `or` belongs to the one before it, and one of such a group is enough.
const condsText = (list, cat) => list.map((c, i) => (i ? (c.or ? " or " : ", and ") : "") + condText(c, cat)).join("");

// ---------------------------------------------------------------- what people paste -> the form of the document
function seconds(v) {
  if (typeof v === "number") return v;
  if (typeof v === "string") {
    const m = /^(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)$/.exec(v.trim());
    if (m) return m[1] === undefined ? m[2] * 3600 + m[3] * 60 : m[1] * 3600 + m[2] * 60 + +m[3];       // "00:10" is hours and minutes, as in Home Assistant
    const n = num(v);
    return n === null ? NaN : n;
  }
  if (isMap(v) && Object.keys(v).length && Object.keys(v).every((k) => ["days", "hours", "minutes", "seconds", "milliseconds"].includes(k))) {
    const n = (k) => (own(v, k) ? num(v[k]) ?? NaN : 0);
    return n("days") * 86400 + n("hours") * 3600 + n("minutes") * 60 + n("seconds") + n("milliseconds") / 1000;
  }
  return NaN;
}

function toStep(v) {
  if (!isMap(v)) throw new Error("An action must look like \u201caction: light.turn_on\u201d.");
  const no = NOT_HERE.find((k) => own(v, k));
  if (no) throw new Error("\u201c" + no + "\u201d is not supported here: put it in a script of Home Assistant and call the script.");
  if (own(v, "delay") || own(v, "delay_s")) {
    const s = seconds(own(v, "delay_s") ? v.delay_s : v.delay);
    if (!(s >= 1 && s <= LIMITS.waitMax)) throw new Error("A wait must be from 1 second to 6 hours.");
    return { delay_s: Math.round(s) };
  }
  const id = own(v, "action") ? v.action : v.service;
  if (typeof id !== "string" || !id.trim()) throw new Error("The line \u201caction: \u2026\u201d is missing.");
  for (const k of Object.keys(v)) {
    if (!["action", "service", "target", "data", "entity_id", "alias", "metadata", "enabled"].includes(k)) throw new Error("\u201c" + k + "\u201d is not a part of an action.");
  }
  if (v.enabled === false) throw new Error("This action is switched off (enabled: false). Remove the line, or do not add the action.");
  if (v.target !== undefined && v.target !== null && !isMap(v.target)) throw new Error("\u201ctarget\u201d must hold entity_id, device_id or area_id.");
  if (v.data !== undefined && v.data !== null && !isMap(v.data)) throw new Error("\u201cdata\u201d must hold \u201cname: value\u201d lines.");
  const target = {}, from = { ...(own(v, "entity_id") ? { entity_id: v.entity_id } : {}), ...(v.target || {}) };
  for (const [k, x] of Object.entries(from)) {
    if (!TARGET_KEYS.includes(k)) throw new Error("\u201c" + k + "\u201d cannot be a target here; use entity_id, device_id or area_id.");
    const ids = (Array.isArray(x) ? x : typeof x === "string" ? x.split(",") : [x]).map((e) => (typeof e === "string" ? e.trim() : e)).filter((e) => e !== "" && e !== null);
    if (ids.some((e) => typeof e !== "string")) throw new Error("\u201c" + k + "\u201d must be an id or a list of ids.");
    if (ids.length) target[k] = [...new Set(ids)];
  }
  return { action: id.trim(), target, data: v.data || {} };
}

// Text of the YAML box -> [steps]; throws an Error with a sentence.
function stepsFrom(text) {
  const v = parseAny(text);
  if (v === null) throw new Error("Type an action first, for example \u201caction: light.turn_on\u201d.");
  const list = Array.isArray(v) ? v : [v];
  if (!list.length) throw new Error("The list is empty.");
  return list.map((x, i) => {
    try { return toStep(x); } catch (e) { throw list.length > 1 ? new Error("Action " + (i + 1) + ": " + e.message) : e; }
  });
}

function stepYaml(step) {
  if (step.delay_s !== undefined) {
    const p = (n) => String(n).padStart(2, "0"), s = step.delay_s;
    return "delay: \"" + p(Math.floor(s / 3600)) + ":" + p(Math.floor(s % 3600 / 60)) + ":" + p(s % 60) + "\"\n";
  }
  const out = { action: step.action }, target = {};
  for (const k of TARGET_KEYS) if (step.target && step.target[k] && step.target[k].length) target[k] = step.target[k].length === 1 ? step.target[k][0] : step.target[k];
  if (Object.keys(target).length) out.target = target;
  if (step.data && Object.keys(step.data).length) out.data = step.data;
  return dumpYaml(out);
}

// ---------------------------------------------------------------- fields of the form
// {kind, ...}: number, boolean, select, text, long, time, date, datetime, entity, device, area, colour, object (a YAML or JSON box)
function fieldKind(f) {
  const sel = f.selector || {}, name = Object.keys(sel)[0], o = isMap(sel[name]) ? sel[name] : {};
  if (name === "number") return { kind: "number", min: o.min, max: o.max, unit: o.unit_of_measurement || "" };
  if (name === "color_temp") return { kind: "number", min: o.min ?? o.min_mireds, max: o.max ?? o.max_mireds, unit: o.unit === "kelvin" ? "K" : "" };
  if (name === "boolean") return { kind: "boolean" };
  if (name === "select" && Array.isArray(o.options)) {
    const options = o.options.map((x) => (isMap(x) ? { value: x.value, label: String(x.label ?? x.value) } : { value: x, label: String(x) }));
    return o.multiple ? { kind: "object" } : { kind: "select", options, custom: !!o.custom_value };
  }
  if (name === "text" && !o.multiple) return { kind: o.multiline ? "long" : "text" };
  if (name === "template") return { kind: "long" };
  if (["icon", "theme", "conversation_agent", "language", "backup_location"].includes(name)) return { kind: "text" };
  if (name === "time" || name === "date" || name === "datetime") return { kind: name };
  if (name === "color_rgb") return { kind: "colour" };
  if (["entity", "device", "area"].includes(name)) return { kind: name, multiple: !!o.multiple, domains: domains(o) };
  return { kind: "object" };
}

// Domains an entity selector or a target allows; null = all.
function domains(o) {
  const list = [].concat(o.filter || [], o.entity || [], o.domain ? [{ domain: o.domain }] : []), out = [];
  for (const f of list) {
    if (!isMap(f) || !f.domain) return null;
    out.push(...[].concat(f.domain));
  }
  return out.length ? out : null;
}

// Stored value -> text in the control.
function toText(kind, v) {
  if (v === undefined || v === null) return "";
  if (kind === "boolean") return typeof v === "boolean" ? String(v) : "";
  if (kind === "colour") return Array.isArray(v) && v.length === 3 ? "#" + v.map((n) => Number(n).toString(16).padStart(2, "0")).join("") : "";
  if (typeof v === "object") return dumpYaml(v).trimEnd();
  return kind === "object" ? dumpYaml(v).trimEnd() : String(v);
}

// Can the control show this value without changing it? Otherwise the field becomes a YAML box.
function fits(k, v) {
  if (v === undefined || v === null) return v === undefined;
  if (k.kind === "object") return true;
  if (k.kind === "number") return typeof v === "number" || (typeof v === "string" && v.includes("{{"));
  if (k.kind === "boolean") return typeof v === "boolean";
  if (k.kind === "colour") return Array.isArray(v) && v.length === 3 && v.every((n) => Number.isInteger(n) && n >= 0 && n <= 255);
  if (["entity", "device", "area"].includes(k.kind)) return typeof v === "string" || (Array.isArray(v) && v.every((x) => typeof x === "string"));
  if (k.kind === "select") return k.options.some((o) => o.value === v) || (k.custom && typeof v === "string");
  return typeof v === "string";
}

// Text of the control -> value; undefined = leave the field out. Throws an Error with a sentence.
function fromText(f, k, text) {
  const t = String(text ?? "");
  if (t.trim() === "") {
    if (f.required) throw new Error("\u201c" + f.name + "\u201d is required.");
    return undefined;
  }
  if (k.kind === "number") {
    if (t.includes("{{")) return t;
    const n = num(t);
    if (Number.isNaN(n) || (k.min !== undefined && n < k.min) || (k.max !== undefined && n > k.max)) {
      throw new Error("\u201c" + f.name + "\u201d must be a number" + (k.min !== undefined && k.max !== undefined ? " from " + k.min + " to " + k.max : k.min !== undefined ? ", at least " + k.min : k.max !== undefined ? ", at most " + k.max : "") + ".");
    }
    return n;
  }
  if (k.kind === "boolean") return t === "true";
  if (k.kind === "colour") return [1, 3, 5].map((i) => parseInt(t.slice(i, i + 2), 16));
  if (k.kind === "select") { const o = k.options.find((x) => String(x.value) === t); return o ? o.value : t; }
  if (k.kind === "datetime") return t.replace("T", " ") + (/T\d\d:\d\d$/.test(t) ? ":00" : "");
  if (k.kind === "time") return /^\d\d:\d\d$/.test(t) ? t + ":00" : t;
  if (k.kind === "object") {
    try { return parseAny(t); } catch (e) { throw new Error("\u201c" + f.name + "\u201d: " + e.message); }
  }
  return t;
}

// ---------------------------------------------------------------- search
function search(list, words, text, max) {
  const w = words.toLowerCase().split(/\s+/).filter(Boolean), hit = [];
  for (const x of list) {
    const t = text(x).toLowerCase();
    if (w.every((q) => t.includes(q))) hit.push([w.length && t.startsWith(w[0]) ? 0 : 1, x]);
  }
  hit.sort((a, b) => a[0] - b[0]);
  return { items: hit.slice(0, max).map((h) => h[1]), more: Math.max(0, hit.length - max) };
}

// The nearest known id for a typing mistake, or null.
function nearest(id, ids) {
  let best = null, least = Math.max(2, Math.floor(id.length / 5)) + 1;
  for (const c of ids) {
    if (Math.abs(c.length - id.length) >= least) continue;
    let row = Array.from({ length: c.length + 1 }, (_, i) => i);
    for (let i = 1; i <= id.length; i++) {
      const next = [i];
      for (let j = 1; j <= c.length; j++) next[j] = Math.min(next[j - 1] + 1, row[j] + 1, row[j - 1] + (id[i - 1] === c[j - 1] ? 0 : 1));
      row = next;
    }
    if (row[c.length] < least) { least = row[c.length]; best = c; }
  }
  return best;
}

export { TARGET_KEYS, service, serviceTitle, thing, fmtWait, stepTitle, stepDetail, condText, condsText, seconds, toStep, stepsFrom, stepYaml, fieldKind, domains,
  toText, fits, fromText, search, nearest };

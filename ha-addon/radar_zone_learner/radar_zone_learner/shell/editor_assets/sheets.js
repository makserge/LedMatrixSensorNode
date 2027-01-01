// Everything that opens over the page: an action, conditions, a wait, a new sensor, questions (part C).
import { send } from "./api.js";
import { btn, field, h, input, note, seg, select } from "./ui.js";
import { LIMITS, PREFIX, copy, num } from "./docmodel.js";
import { TARGET_KEYS, domains, fieldKind, fits, fmtWait, fromText, nearest, search, service, serviceTitle, stepDetail, stepTitle, stepYaml, stepsFrom, thing, toText } from "./steps.js";
import { dumpYaml, parseAny } from "./yaml_lite.js";

const EVENT = { enter: "when someone enters ", leave: "when everyone has left " };
const close = (A) => { A.sheet = null; A.render(); };

// Escape: first the open list, then the sheet; something typed is not thrown away without a question.
const typed = (S) => JSON.stringify({ action: [S.service, S.query, S.target, S.texts, S.rest, S.yaml], cond: [S.list], wait: [S.h, S.m, S.s] }[S.type] || null);
function leaveSheet(A) {
  const S = A.sheet;
  if (S.leaving) S.leaving = false;
  else if (S.open) S.open = null;
  else if (S.base !== undefined && typed(S) !== S.base) S.leaving = true;
  else A.sheet = null;
}

function frame(A, S, title, body, foot, head) {
  if (S.base === undefined && !S.start) S.base = typed(S);                       // as it was opened
  if (S.leaving) foot = [h("span", { class: "bad small grow", role: "alert" }, "Drop what you entered?"), btn("Keep editing", () => { S.leaving = false; A.render(); }, "", { key: "keep" }), btn("Drop it", () => close(A), "red", { key: "drop" })];
  return h("div", { class: "sheetwrap", key: "sheet" + S.type }, h("div", { class: "sheet", role: "dialog", "aria-modal": "true", "aria-label": title },
    h("div", { class: "row wrap" }, h("h2", { class: "grow" }, title), head), body, h("div", { class: "row end" }, foot)));
}

function sheet(A) {
  const S = A.sheet;
  return { action: actionSheet, cond: condSheet, wait: waitSheet, sensor: sensorSheet, confirm: confirmSheet, conflict: conflictSheet, test: testSheet }[S.type](A, S);
}

function put(A, S, steps) {                                                      // the finished steps into the list
  A.sheet = null;
  A.editZone(S.zone, (z) => {
    const l = z[S.ev].steps, i = S.index === null ? l.length : S.index;
    return { ...z, [S.ev]: { ...z[S.ev], steps: [...l.slice(0, i), ...steps, ...l.slice(S.index === null ? i : i + 1)] } };
  });
}
const room = (A, S, n) => A.zone(S.zone)[S.ev].steps.length - (S.index === null ? 0 : 1) + n <= LIMITS.steps;

// ---------------------------------------------------------------- one action
function load(A, S, step) {                                                      // a step into the form
  const s = service(A.catalog(), step.action);
  S.service = step.action; S.query = null; S.target = copy(step.target || {}); S.texts = {}; S.boxes = {}; S.errs = {};
  const rest = {};
  // an action without a target section has its entity_id as a field: the server moved it into the target
  for (const [k, v] of Object.entries({ ...(s && !s.target ? step.target : {}), ...step.data })) {
    const f = s && s.fields.find((x) => x.key === k);
    if (!f) { rest[k] = v; continue; }
    const kind = fieldKind(f);
    if (!fits(kind, v)) S.boxes[k] = true;
    S.texts[k] = Array.isArray(v) && ["entity", "device", "area"].includes(kind.kind) && !S.boxes[k] ? v : toText(S.boxes[k] ? "object" : kind.kind, v);
    if (f.advanced) S.advanced = true;
  }
  S.rest = Object.keys(rest).length ? dumpYaml(rest).trimEnd() : "";
}

function begin(A, S) {
  S.start = false; S.mode = "form"; S.msg = []; S.yaml = "";
  const step = S.index === null ? null : A.zone(S.zone)[S.ev].steps[S.index];
  if (!step) S.open = "service";                                                  // open from the start: nothing jumps when the field gets the focus
  load(A, S, step || { action: "", target: {}, data: {} });
  if (step && !service(A.catalog(), step.action)) { S.mode = "yaml"; S.yaml = stepYaml(step); }
}

const kindOf = (S, f) => (S.boxes[f.key] ? { kind: "object" } : fieldKind(f));

function build(A, S) {                                                           // the form into a step; null when something is wrong
  const s = service(A.catalog(), S.service), data = {};
  S.errs = {}; S.msg = [];
  if (!s) { S.msg = [unknown(A, S.query || S.service)]; return null; }
  for (const f of s.fields) {
    const v = S.texts[f.key];
    try {
      const x = Array.isArray(v) ? (v.length ? v : fromText(f, { kind: "text" }, "")) : fromText(f, kindOf(S, f), v);
      if (x !== undefined) data[f.key] = x;
    } catch (e) { S.errs[f.key] = e.message; if (f.advanced) S.advanced = true; }
  }
  if (S.rest.trim()) {
    try {
      const x = parseAny(S.rest);
      if (x === null || typeof x !== "object" || Array.isArray(x)) throw new Error("\u201cname: value\u201d lines are expected.");
      Object.assign(data, x);
    } catch (e) { S.errs[" rest"] = e.message; }
  }
  if (Object.keys(S.errs).length) return null;
  const target = {};
  if (s.target) for (const k of TARGET_KEYS) if (S.target[k] && S.target[k].length) target[k] = S.target[k];
  return { action: S.service, target, data };
}

function unknown(A, id) {
  const cat = A.catalog();
  if (!id) return "Choose what to do first.";
  if (!cat) return "The actions of Home Assistant cannot be read now.";
  if ((cat.blocked || []).includes(id)) return "\u201c" + id + "\u201d can stop or change the system itself. It is refused unless \u201callow_system_actions\u201d is switched on in the options of this app.";
  const c = nearest(id, cat.services.map((s) => s.id));
  return "\u201c" + id + "\u201d is not an action of this Home Assistant." + (c ? " Did you mean " + c + "?" : "");
}

async function submit(A, S) {
  let steps;
  if (S.mode === "form") {
    const s = build(A, S);
    if (!s) { A.render(); return; }
    steps = [s];
  } else {
    try { steps = stepsFrom(S.yaml); } catch (e) { S.msg = [e.message]; A.render(); return; }
    const strange = () => A.catalog() && steps.find((s) => s.action && !service(A.catalog(), s.action));
    if (strange() && !(A.catalog().blocked || []).includes(strange().action)) {                             // perhaps it is newer than the list
      S.busy = true; S.msg = []; A.render();
      await A.loadCat(true);
      S.busy = false;
      if (A.sheet !== S) return;
    }
    const bad = strange();
    if (bad) { S.msg = [unknown(A, bad.action)]; A.render(); return; }
  }
  if (!room(A, S, steps.length)) { S.msg = ["A list has at most " + LIMITS.steps + " actions and waits."]; A.render(); return; }
  S.busy = true; S.msg = []; A.render();
  const r = await send("api/check", { steps, conditions: [] });
  S.busy = false;
  if (A.sheet !== S) return;
  const bad = (Array.isArray(r.body.issues) ? r.body.issues : []).filter((x) => x.level === "error");
  if (bad.length || (r.body.ok === false && ![0, 501, 503].includes(r.status))) {
    S.msg = bad.length ? [] : [r.body.text || "Home Assistant would not accept this."];
    for (const x of bad) {
      const m = /^steps\/\d+\/data\/([^/]+)/.exec(x.path), s = service(A.catalog(), S.service);
      if (m && S.mode === "form" && s && s.fields.some((f) => f.key === m[1])) { S.errs[m[1]] = x.text; S.advanced = S.advanced || s.fields.find((f) => f.key === m[1]).advanced; } else S.msg.push(x.text);
    }
    A.render();
    return;
  }
  put(A, S, r.status === 200 && Array.isArray(r.body.steps) && r.body.steps.length === steps.length ? r.body.steps : steps);
}

function flip(A, S, mode) {
  if (mode === S.mode) return;
  S.msg = [];
  if (mode === "yaml") {
    if (S.service) { const s = build(A, S); if (!s) { A.render(); return; } S.yaml = stepYaml(s); }
  } else if (S.yaml.trim()) {
    let s;
    try { s = stepsFrom(S.yaml); } catch (e) { S.msg = [e.message]; A.render(); return; }
    if (s.length > 1 || s[0].delay_s !== undefined) { S.msg = ["The form shows one action. Add a list or a wait from here."]; A.render(); return; }
    if (!service(A.catalog(), s[0].action)) { S.msg = [unknown(A, s[0].action)]; A.render(); return; }
    load(A, S, s[0]);
  }
  S.mode = mode; A.render();
}

// A text field with a list under it. items: {items, more}; each item {id, title, sub}.
function finder(A, S, key, text, onput, found, onpick, props = {}) {
  const open = S.open === key && !S.leaving;
  return h("div", { class: "finder" }, input(text, (t) => { S.open = key; onput(t); A.render(); }, { ...props, role: "combobox", "aria-expanded": String(open), onfocus: () => { S.open = key; A.render(); },
    onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); if (open && found.items.length) onpick(found.items[0]); } if (e.key === "Tab") { S.open = null; A.render(); } } }),
  open && h("div", { class: "found", role: "listbox" }, found.items.map((x) => h("button", { type: "button", role: "option", class: "plain", key: x.id, onclick: () => onpick(x) }, h("b", null, x.title), h("small", null, x.sub))),
    !found.items.length && h("p", { class: "small mut" }, "Nothing found."), found.more > 0 && h("p", { class: "small mut" }, "and " + found.more + " more: type to narrow the list")));
}

// Chosen things as chips and a search for more. groups: [[target key, domains or null]]; value and onset: {key: [ids]}.
function picker(A, S, key, groups, value, onset, one) {
  const cat = A.catalog(), all = [], q = (S.q && S.q[key]) || "", KIND = { entity_id: "entity", device_id: "device", area_id: "area" };
  for (const [g, doms] of groups) {
    const fit = doms && cat.entities.filter((e) => doms.includes(e.id.split(".")[0]));
    if (g === "entity_id") for (const e of fit || cat.entities) all.push({ g, id: e.id, title: e.name, sub: e.id });
    else {
      const dev = fit && new Set(fit.map((e) => e.device_id)), area = fit && new Set(fit.map((e) => e.area_id || (cat.devices.find((d) => d.id === e.device_id) || {}).area_id));
      for (const x of g === "device_id" ? cat.devices : cat.areas) if (!fit || (g === "device_id" ? dev : area).has(x.id)) all.push({ g, id: x.id, title: x.name, sub: g === "device_id" ? "device: everything of it" : "area: everything in it" });
    }
  }
  const has = (x) => (value[x.g] || []).includes(x.id), found = search(all.filter((x) => !has(x)), q, (x) => x.title + " " + x.id, 40);
  if (/^[a-z0-9_]+\.[a-z0-9_]+$/.test(q) && !all.some((x) => x.id === q)) found.items.push({ g: "entity_id", id: q, title: "Use \u201c" + q + "\u201d", sub: "not known to Home Assistant now" });
  const pick = (x) => { (S.q = S.q || {})[key] = ""; S.open = null; onset(one ? { [x.g]: [x.id] } : { ...value, [x.g]: [...(value[x.g] || []), x.id] }); A.render(); };
  return h("div", { "data-pick": key }, h("div", { class: "row wrap chips" }, Object.entries(value).flatMap(([g, ids]) => ids.map((id) => h("span", { class: "chip acc", key: g + id }, (g === "entity_id" ? "" : KIND[g] + ": ") + thing(cat, g, id),
    h("button", { type: "button", class: "x", "aria-label": "Remove " + thing(cat, g, id), onclick: () => { onset({ ...value, [g]: ids.filter((x) => x !== id) }); A.render(); } }, "\u2715"))))),
  finder(A, S, key, q, (t) => { (S.q = S.q || {})[key] = t; }, found, pick, { placeholder: groups.length > 1 ? "Search an entity, a device or an area" : "Search" }));
}

function control(A, S, f) {
  const k = kindOf(S, f), v = S.texts[f.key], put1 = (t) => { S.texts[f.key] = t; delete S.errs[f.key]; A.render(); }, hint = f.default !== null && f.default !== undefined ? "Default: " + toText("text", f.default) : f.example !== null && f.example !== undefined ? "For example: " + toText("text", f.example).slice(0, 60) : "Optional";
  const props = { placeholder: f.required && hint === "Optional" ? "" : hint, class: S.errs[f.key] ? "err" : "", "data-field": f.key, "aria-label": f.name };
  if (k.kind === "boolean") return select(v || "", [["", "\u2013"], ["true", "Yes"], ["false", "No"]], put1, props);
  if (k.kind === "select" && !k.custom) return select(v || "", [["", "\u2013"], ...k.options.map((o) => [String(o.value), o.label])], put1, props);
  if (k.kind === "select") {
    const found = search(k.options.map((o) => ({ id: String(o.value), title: o.label, sub: "" })), v || "", (o) => o.title, 40);
    return finder(A, S, "f:" + f.key, v || "", (t) => { S.texts[f.key] = t; delete S.errs[f.key]; }, found, (x) => { S.open = null; put1(x.id); }, props);
  }
  if (k.kind === "number") return h("div", { class: "row" }, input(v, put1, { ...props, placeholder: hint.replace(/^[A-Z][a-z ]+: /, ""), title: hint, inputmode: "decimal", class: props.class + " num" }), k.unit && h("span", { class: "mut" }, k.unit), k.min !== undefined && k.max !== undefined && h("span", { class: "mut small" }, k.min + " to " + k.max));
  if (k.kind === "time" || k.kind === "date") return input(v, put1, { ...props, type: k.kind, step: "1" });
  if (k.kind === "datetime") return input(String(v || "").replace(" ", "T"), put1, { ...props, type: "datetime-local", step: "1" });
  if (k.kind === "colour") return h("div", { class: "row" }, input(v || "#ffffff", put1, { ...props, type: "color", class: "colour" }), v ? btn("Leave out", () => put1(""), "sm ghost") : h("span", { class: "mut small" }, "not set"));
  if (["entity", "device", "area"].includes(k.kind) && A.catalog()) {
    const g = k.kind + "_id", ids = Array.isArray(v) ? v : v ? [v] : [];
    return picker(A, S, "f:" + f.key, [[g, k.domains]], { [g]: ids }, (x) => put1(k.multiple ? x[g] : (x[g] || [])[0] || ""), !k.multiple);
  }
  if (k.kind === "object" || k.kind === "long") return h("textarea", { ...props, class: "inp code " + props.class, rows: Math.min(8, Math.max(2, String(v || "").split("\n").length + 1)), placeholder: k.kind === "object" ? "YAML or JSON" : props.placeholder, value: v || "", spellcheck: "false", oninput: (e) => put1(e.target.value) });
  return input(v, put1, props);
}

function formBody(A, S) {
  const cat = A.catalog(), s = service(cat, S.service), out = [];
  const found = search(cat.services.map((x) => ({ id: x.id, title: serviceTitle(x), sub: x.id })), S.query || "", (x) => x.title + " " + x.id, 60);
  out.push(h("div", { class: "f" }, h("span", null, "What to do (any action your Home Assistant offers; type to search)"), finder(A, S, "service", S.query ?? (s ? serviceTitle(s) : S.service), (t) => { S.query = t; }, found,
    (x) => { S.service = x.id; S.query = null; S.open = null; S.errs = {}; S.msg = []; const n = service(cat, x.id), keep = {}; for (const f of n.fields) if (f.key in S.texts && !S.boxes[f.key]) keep[f.key] = S.texts[f.key]; S.texts = keep; S.boxes = {}; A.render(); },
    { "data-field": " service", "aria-label": "What to do", focus: !S.service, placeholder: "For example: light, notify, scene, script" })));
  if (!s) return out;
  out.push(h("p", { class: "small mut" }, s.id + (s.description ? " \u00b7 " + s.description : "")));
  const doms = s.target && domains(s.target);
  out.push(h("div", { class: "f" }, h("span", null, "Target"), s.target ? picker(A, S, "target", [["entity_id", doms], ["device_id", doms], ["area_id", doms]], S.target, (t) => { S.target = t; }) : h("p", { class: "small mut" }, "This action has no target.")));
  const row = (f) => h("div", { class: "f", key: "f" + f.key }, h("span", null, f.name + (f.required ? " (required)" : ""), f.name.toLowerCase() !== f.key && h("span", { class: "key" }, " " + f.key)), control(A, S, f), f.description && h("small", { class: "mut" }, f.description), S.errs[f.key] && h("p", { class: "bad small", role: "alert" }, S.errs[f.key]));
  out.push(s.fields.filter((f) => !f.advanced).map(row));
  const adv = s.fields.filter((f) => f.advanced);
  if (adv.length) out.push(S.advanced ? adv.map(row) : btn("Show " + adv.length + (adv.length === 1 ? " more field" : " more fields"), () => { S.advanced = true; A.render(); }, "sm ghost"));
  if (S.rest || S.errs[" rest"]) out.push(h("div", { class: "f" }, h("span", null, "Other data (YAML or JSON)"), h("textarea", { class: "inp code", rows: 3, value: S.rest, spellcheck: "false", oninput: (e) => { S.rest = e.target.value; A.render(); } }), S.errs[" rest"] && h("p", { class: "bad small" }, S.errs[" rest"])));
  const errs = S.errs, msg = S.msg, adv0 = S.advanced, step = build(A, S);                    // only to look: what was shown stays
  S.errs = errs; S.msg = msg; S.advanced = adv0;
  out.push(h("p", { class: "small mut" }, "Texts may use templates: {{ zone }}, {{ event }}, {{ people }}."));
  if (step) out.push(h("details", { open: !!S.same, ontoggle: (e) => { S.same = e.target.open; } }, h("summary", null, "The same as YAML"), h("pre", { class: "yaml" }, stepYaml(step))));
  return out;
}

function actionSheet(A, S) {
  const cat = A.catalog(), title = (S.index === null ? "New action \u00b7 " : "Action \u00b7 ") + EVENT[S.ev] + A.zone(S.zone).name;
  if (!A.cat) return frame(A, { type: S.type, start: true }, title, h("p", { class: "mut" }, "Reading the actions of Home Assistant\u2026"), btn("Cancel", () => close(A)));
  if (S.start) begin(A, S);
  if (!cat && S.mode === "form") { S.mode = "yaml"; if (S.index !== null) S.yaml = stepYaml(A.zone(S.zone)[S.ev].steps[S.index]); }
  const body = [!cat && note("warn", h("b", null, "The actions of Home Assistant cannot be read. "), A.cat.text, " ", btn("Try again", async () => { await A.loadCat(true); if (A.catalog() && !S.yaml.trim()) S.mode = "form"; A.render(); }, "sm")),
    S.mode === "form" ? formBody(A, S) : h("div", { class: "f" }, h("span", null, "One action or a list of actions, as in Home Assistant (YAML or JSON)"),
      h("textarea", { class: "inp code", rows: 10, value: S.yaml, spellcheck: "false", "data-field": " yaml", "aria-label": "Action as YAML", placeholder: "action: light.turn_on\ntarget:\n  entity_id: light.floor_lamp\ndata:\n  brightness_pct: 60", oninput: (e) => { S.yaml = e.target.value; S.msg = []; A.render(); } }),
      h("small", { class: "mut" }, "Conditions, loops and branches go into a script of Home Assistant; call the script here.")),
    S.msg.map((m) => note("warn", m))];
  return frame(A, S, title, body, [btn("Cancel", () => close(A)), btn(S.busy ? "Checking\u2026" : S.index === null ? "Add" : "Done", () => submit(A, S), "pri", { disabled: !!S.busy })],
    cat && seg("How to edit", [["form", "Form"], ["yaml", "YAML"]], S.mode, (v) => flip(A, S, v)));
}

// ---------------------------------------------------------------- conditions
const numeric = (op) => op === "above" || op === "below";

function condSheet(A, S) {
  const cat = A.catalog(), edit = (i, p) => { S.list[i] = { ...S.list[i], ...p }; S.msg = null; A.render(); };
  const time = (c, i, k, label) => field(label, h("input", { type: "time", class: "inp", value: c[k] || "", oninput: (e) => edit(i, { [k]: e.target.value || null }) }));
  const join = (c, i) => h("div", { class: "row", key: "j" + i }, seg("Joined with the condition above by", [["and", "and"], ["or", "or"]], c.or ? "or" : "and", (v) => { const { or: _, ...rest } = S.list[i]; S.list[i] = v === "or" ? { ...rest, or: true } : rest; A.render(); }));
  const remove = (i) => {                                                        // "or" stays only where both the removed one and the next were joined by it
    if (S.list[i + 1] && !(i > 0 && S.list[i].or)) delete S.list[i + 1].or;
    S.list.splice(i, 1); A.render();
  };
  const rows = S.list.map((c, i) => [i > 0 && join(c, i), h("div", { class: "card", key: "c" + i + c.type }, h("div", { class: "row" }, h("h4", { class: "grow" }, c.type === "time" ? "Time" : "State of an entity"), btn("Remove", () => remove(i), "sm danger")),
    c.type === "time" ? [h("div", { class: "row" }, time(c, i, "after", "From"), time(c, i, "before", "Until")), h("p", { class: "small mut" }, "Over midnight is fine: 17:00 to 01:00. One of the two may stay empty.")]
      : [h("div", { class: "f" }, h("span", null, "Entity"), cat ? picker(A, S, "cond" + i, [["entity_id", null]], c.entity_id ? { entity_id: [c.entity_id] } : {}, (t) => edit(i, { entity_id: (t.entity_id || [])[0] || "" }), true) : input(c.entity_id, (t) => edit(i, { entity_id: t.trim() }), { placeholder: "sun.sun", "aria-label": "Entity" })),
        h("div", { class: "row under" }, select(c.op, [["is", "is"], ["is_not", "is not"], ["above", "is above"], ["below", "is below"]], (v) => edit(i, { op: v }), { "aria-label": "Comparison", class: "unit" }),
          input(c.value, (t) => edit(i, { value: t }), { placeholder: numeric(c.op) ? "a number, for example 30" : "on, off, home, below_horizon \u2026", inputmode: numeric(c.op) ? "decimal" : "text", "aria-label": "Value" }))])]);
  const done = async () => {
    const bad = S.list.find((c) => (c.type === "time" ? !c.after && !c.before : !/^[a-z0-9_]+\.[a-z0-9_]+$/.test(c.entity_id) || !String(c.value).trim()));
    if (bad) { S.msg = bad.type === "time" ? "Give at least one of the two times." : "Choose an entity and type the state it should have."; A.render(); return; }
    if (S.list.some((c) => numeric(c.op) && !Number.isFinite(Number(String(c.value).trim().replace(",", "."))))) { S.msg = "Above and below need a number, for example 30."; A.render(); return; }
    if (S.list.some((c) => c.type === "time" && c.after === c.before)) { S.msg = "The two times are the same."; A.render(); return; }
    S.busy = true; A.render();
    const list = S.list.map((c, i) => ({ ...(c.type === "time" ? { type: "time", after: c.after || null, before: c.before || null } : { type: "state", entity_id: c.entity_id, op: c.op, value: String(c.value).trim() }), ...(i && c.or ? { or: true } : {}) }));
    const r = await send("api/check", { steps: [], conditions: list });
    S.busy = false;
    if (A.sheet !== S) return;
    const err = (Array.isArray(r.body.issues) ? r.body.issues : []).find((x) => x.level === "error");
    if (err) { S.msg = err.text; A.render(); return; }
    A.sheet = null;
    A.editZone(S.zone, (z) => ({ ...z, [S.ev]: { ...z[S.ev], conditions: list } }));
  };
  const add = (c) => { S.list.push(c); A.render(); }, full = S.list.length >= LIMITS.conditions;
  return frame(A, S, "Only if \u00b7 " + EVENT[S.ev] + A.zone(S.zone).name, [h("p", { class: "small mut" }, (S.list.length < 2 ? "This must be true." : S.list.some((c, i) => i && c.or) ? "Of conditions joined by \u201cor\u201d one is enough; all the others must be true." : "All of these must be true.")
    + (S.ev === "enter" ? " If not, the list waits while somebody is there and runs once as soon as it is so." : " Checked at the moment the list starts; otherwise it does not run.")), rows,
    h("div", { class: "row wrap" }, btn("Add a time", () => add({ type: "time", after: null, before: null }), "sm", { disabled: full }), btn("Add a state", () => add({ type: "state", entity_id: "", op: "is", value: "" }), "sm", { disabled: full })), S.msg && note("warn", S.msg)],
  [btn("Cancel", () => close(A)), btn(S.busy ? "Checking\u2026" : "Done", done, "pri", { disabled: !!S.busy })]);
}

// ---------------------------------------------------------------- small ones
function waitSheet(A, S) {
  const n = (k) => num(S[k]) ?? 0, s = n("h") * 3600 + n("m") * 60 + n("s"), ok = [n("h"), n("m"), n("s")].every((x) => x >= 0) && s >= 1 && s <= LIMITS.waitMax;
  const f = (k, label) => field(label, input(S[k], (t) => { S[k] = t; A.render(); }, { inputmode: "decimal", class: "num", placeholder: "0", "aria-label": label }));
  return frame(A, S, "Wait", [h("div", { class: "row" }, f("h", "Hours"), f("m", "Minutes"), f("s", "Seconds")), h("p", { class: ok ? "small mut" : "small bad" }, ok ? "The next action starts " + fmtWait(Math.round(s)) + " later, unless the opposite event happens before." : "A wait must be from 1 second to 6 hours.")],
    [btn("Cancel", () => close(A)), btn(S.index === null ? "Add" : "Done", () => put(A, S, [{ delay_s: Math.round(s) }]), "pri", { disabled: !ok })]);
}

function sensorSheet(A, S) {
  const used = (p) => A.doc.sources.some((s) => s.node_prefix === p), free = A.state.found.filter((f) => !used(f.node_prefix)), p = S.prefix.trim(), ok = PREFIX.test(p) && !used(p);
  return frame(A, S, "Add sensor", [h("p", { class: "small mut" }, "Sensors that send data now. Choose one, then tap the spot on the map where it hangs."),
    free.map((f) => h("button", { type: "button", class: "card pick", key: f.node_prefix, "data-found": f.node_prefix, onclick: () => A.place(f) }, h("h4", null, f.node_prefix), h("span", { class: "small mut" }, (f.type === "ld2454" ? "LD2454 radar" : f.type) + (f.attached ? " \u00b7 the first radar of this app" : "")))),
    !free.length && h("p", { class: "small" }, A.state.scanning ? "Listening for sensors\u2026" : "No other sensor was heard."), btn(A.state.scanning ? "Listening\u2026" : "Search again", A.scan, "sm", { disabled: A.state.scanning }),
    h("div", { class: "f" }, h("span", null, "Or type its topic prefix"), h("div", { class: "row" }, input(S.prefix, (t) => { S.prefix = t; A.render(); }, { placeholder: "node_two", "aria-label": "Topic prefix", autocapitalize: "none", spellcheck: "false" }),
      btn("Place it", () => { const f = A.state.found.find((x) => x.node_prefix === p); A.place(f || { node_prefix: p, type: "ld2454", attached: false }); }, "", { disabled: !ok }))), p && !ok && h("p", { class: "small bad" }, used(p) ? "This sensor is on the map already." : "Letters, digits, _, - and / only."),
    h("details", null, h("summary", null, "What does a second board need?"), h("p", { class: "small" }, "Its own MQTT client id and its own topic prefix. Both are constants in the firmware today, so the second board is built with other values and flashed once. The first board stays as it is."))], btn("Cancel", () => close(A)));
}

function confirmSheet(A, S) {
  return frame(A, S, S.title, h("p", null, S.text), [btn("Cancel", () => close(A), "", { focus: true }), btn(S.ok, S.run, S.danger ? "red" : "pri")]);
}

function conflictSheet(A, S) {
  return frame(A, S, "Not saved", [h("p", null, S.text), h("p", { class: "small mut" }, "Your changes are still here. Reload theirs drops your changes; Save mine replaces what the other tab or phone saved.")],
    [btn("Back", () => close(A), "ghost"), btn("Reload theirs", async () => { A.sheet = null; if (await A.refresh()) A.discard(); }), btn("Save mine", () => { A.sheet = null; A.save(true); }, "pri")]);
}

function testSheet(A, S) {
  const z = A.zone(S.zone), cat = A.catalog(), l = z[S.event].steps.filter((s) => s.delay_s === undefined), cond = z[S.event].conditions.length, waits = l.length < z[S.event].steps.length;
  return frame(A, S, "Run these actions now?", [h("ol", { class: "plainlist" }, l.map((s) => h("li", null, h("b", null, stepTitle(s, cat)), " ", h("span", { class: "mut" }, stepDetail(s, cat))))),
    h("p", { class: "small mut" }, "They really run in your home." + (waits ? " Waits are skipped." : "") + (cond ? " Conditions are ignored." : "") + (A.dirty() ? " Your changes are saved first." : ""))],
  [btn("Cancel", () => close(A)), btn(A.dirty() ? "Save and run" : "Run now", S.run, "pri", { disabled: !l.length })]);
}

export { leaveSheet, sheet };

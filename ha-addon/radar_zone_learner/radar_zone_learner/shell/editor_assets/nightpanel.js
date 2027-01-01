// The night light of a zone: other lamps, from a time in the evening on.
import { field, h, input, seg, select, tick } from "./ui.js";
import { LIMITS } from "./docmodel.js";
import { LEVELS, controllable, dimmable, domainOf, risky, stateText } from "./devices.js";
import { issues } from "./panels.js";

const START = { from: "22:00", until: "sunrise", lamps: [] }, LAMPS = ["light", "switch", "fan"];

function lampRow(A, z, path, lamp, k, cat, set) {
  const e = (cat && cat.entities.find((x) => x.id === lamp.entity_id)) || null, name = e ? e.name : lamp.entity_id, pct = lamp.brightness_pct;
  const levels = pct && !LEVELS.includes(pct) ? [...LEVELS, pct].sort((a, b) => a - b) : LEVELS;
  const change = (x) => set({ lamps: z.night.lamps.map((l, i) => (i === k ? x : l)) });
  return h("div", { class: "card dev", key: "n" + lamp.entity_id, "data-night": lamp.entity_id },
    h("div", { class: "row" }, h("div", { class: "grow" }, h("h4", null, name), h("small", { class: "mut" }, e ? stateText(e) && "now " + stateText(e) : cat ? "not in Home Assistant now" : "")),
      h("button", { type: "button", class: "x", "aria-label": "Remove " + name + " from the night light", onclick: () => set({ lamps: z.night.lamps.filter((_, i) => i !== k) }) }, "\u2715")),
    ((e && dimmable(e, cat)) || pct) && field("Brightness at night", select(String(pct || ""), [["", "as it was"], ...levels.map((n) => [String(n), n + " %"])],
      (n) => change(+n ? { entity_id: lamp.entity_id, brightness_pct: +n } : { entity_id: lamp.entity_id }), { "data-night-level": "" })),
    issues(A, path + "/lamps/" + k));
}

function nightPanel(A, z, i) {
  const n = z.night, cat = A.catalog(), path = "zones/" + i + "/night", set = (p) => A.editZone(z.id, (x) => ({ ...x, night: { ...x.night, ...p } }));
  const toggle = (v) => A.editZone(z.id, ({ night: _, ...x }) => (v ? { ...x, night: START } : x));
  const left = n && cat ? controllable(cat).filter((x) => LAMPS.includes(domainOf(x.id)) && !risky(x.e) && !n.lamps.some((l) => l.entity_id === x.id)) : [];
  const add = (id) => id && set({ lamps: [...n.lamps, { entity_id: id }] });
  return h("div", { key: "night", class: "night" }, h("h3", null, "Night light"),
    tick(!!n, "Use other lamps at night", toggle),
    n && [h("div", { class: "row wrap" }, h("span", { class: "mut" }, "from"), input(n.from || "", (t) => set({ from: t || null }), { type: "time", class: "clock", "aria-label": "The night light begins" }),
      h("span", { class: "mut" }, "until"), seg("The night light ends", [["sunrise", "Sunrise"], ["time", "A time"]], n.until === "sunrise" ? "sunrise" : "time", (v) => set({ until: v === "sunrise" ? v : "07:00" })),
      n.until !== "sunrise" && input(n.until || "", (t) => set({ until: t || null }), { type: "time", class: "clock", "aria-label": "The night light ends at" })),
    issues(A, path + "/from"), issues(A, path + "/until"),
    n.lamps.map((l, k) => lampRow(A, z, path, l, k, cat, set)),
    n.lamps.length < LIMITS.nightLamps && left.length > 0 && field("Add a lamp for the night", select("", [["", "Choose\u2026"], ...left.map((x) => [x.id, x.name + (x.areaName ? " \u00b7 " + x.areaName : "")])], add, { "data-night-add": "" })),
    issues(A, path + "/lamps"),
    h("p", { class: "small mut" }, "Whoever comes in during this time gets these lamps instead of the actions for entering, under the same conditions. Whoever is there already keeps the lamps they have. After everyone has left, these lamps go off by themselves; one that another zone still needs stays on, as bright as that zone wants it.")]);
}

export { nightPanel };

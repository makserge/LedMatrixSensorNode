// Heat maps collected over days, in map centimetres: the switch, the choice of what the map shows, the file (part C).
import { btn, h, select, tick } from "./ui.js";

const WHAT = [["", "No heat map"], ["seen", "Where people were seen"], ["end", "Where the radar lost them"], ["begin", "Where the radar first saw them"]];
const DAYS = [["1", "today"], ["7", "7 days"], ["14", "14 days"]], PARTS = [["all", "day and night"], ["day", "7:00 to 22:00"], ["night", "22:00 to 7:00"]];
const on = (A) => !!(A.live && A.live.switches && A.live.switches.heat);

// Above the map, in the tab Activity.
function heatTools(A) {
  const c = A.hm, pick = (k) => (v) => { A.hm = { ...c, [k]: v }; A.render(); };
  return [select(c.layer, WHAT, pick("layer"), { class: "hm", "aria-label": "Heat map" }),
    c.layer && select(c.days, DAYS, pick("days"), { class: "hm", "aria-label": "Days of the heat map" }), c.layer && select(c.part, PARTS, pick("part"), { class: "hm", "aria-label": "Time of day of the heat map" })];
}

function heatPanel(A) {
  const got = A.hm.layer ? A.heatmap() : null;
  return h("div", { key: "heatmaps" }, h("h3", null, "Heat maps"),
    tick(on(A), "Collect heat maps", (v) => A.switches({ heat: v })),
    h("p", { class: "small mut" }, "Keeps where people are seen, and where the radar first sees and loses them, by the hour for 14 days. It is for finding better zones; nothing is switched by it, and it stays in this app. Choose above the map what it shows."),
    got && h("p", { class: "small" }, got.days.length ? "Collected: " + got.days.length + (got.days.length === 1 ? " day." : " days.") + (got.cells.length ? "" : " Nothing at this time yet.") : "Nothing was collected yet."),
    h("div", { class: "row wrap" }, h("a", { class: "btn sm", href: "./api/heatmap/file", download: "presence-map-heat.json" }, "Download"), btn("Delete heat maps", A.dropHeat, "sm danger")));
}

export { heatPanel, heatTools };

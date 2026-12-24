// Unit tests of the page's pure modules. Run by tests/test_edpage_units.py: node units.mjs <copy of the assets> <facts.json>
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [dir, factsFile, only] = process.argv.slice(2), facts = JSON.parse(readFileSync(factsFile, "utf8"));
const load = (f) => import(pathToFileURL(dir + "/" + f).href);
const G = await load("geom.js"), Y = await load("yaml_lite.js"), D = await load("docmodel.js"), S = await load("steps.js"), P = await load("picture.js");
const near = (a, b, d = 1e-6) => assert.ok(Math.abs(a - b) <= d, a + " is not " + b);
const T = {};

// ---------------------------------------------------------------- geometry
T.pose_vectors = () => {
  assert.ok(facts.vectors.length > 5);
  for (const [pose, m, cm] of facts.vectors) {
    G.toMap(pose, ...m).forEach((v, i) => near(v, cm[i]));
    G.toRadar(pose, ...cm).forEach((v, i) => near(v, m[i]));
    const n = /matrix\((.*)\)/.exec(G.radarMatrix(pose, 0.5))[1].split(" ").map(Number), [x, y] = m.map((v) => v * 100);
    near(n[0] * x + n[2] * y + n[4], cm[0] * 0.5, 0.01); near(n[1] * x + n[3] * y + n[5], cm[1] * 0.5, 0.01);
  }
};
T.heading = () => {
  assert.deepEqual([[0, -5], [5, 0], [0, 5], [-5, 0]].map(([x, y]) => G.headingTo(0, 0, x, y)), [0, 90, 180, 270]);
  assert.equal(G.turn(350, 10), 20); assert.equal(G.turn(90, 270), 180);
};
T.outlines = () => {
  const sq = [[0, 0], [100, 0], [100, 100], [0, 100]];
  assert.ok(G.isSimple(sq));
  assert.ok(!G.isSimple([[0, 0], [100, 100], [100, 0], [0, 100]]), "a bow tie");
  assert.ok(!G.isSimple([[0, 0], [50, 0], [100, 0]]), "a line");
  assert.ok(!G.isSimple([...sq, [0, 0]]), "a corner twice");
  assert.equal(G.polyArea(sq), 10000);
  const hook = [[0, 0], [300, 0], [300, 40], [40, 40], [40, 300], [0, 300]];
  assert.ok(G.inPoly(...G.labelPoint(hook), hook), "the name lies in the zone");
};
T.floor_bits_as_the_server_reads_them = () => {
  const f = facts.map.floor, rooms = facts.map.rooms.map((r) => r.box_px);
  const got = G.makeFloor((x, y) => rooms.some((b) => x >= b[0] && x < b[2] && y >= b[1] && y < b[3]), 640, 440, 50);
  assert.deepEqual(got, f);
  const at = G.floorReader(f);
  assert.ok(at(200, 200)); assert.ok(!at(10, 10)); assert.ok(!at(-5, 50)); assert.ok(!at(5000, 50));
  assert.equal(G.makeFloor(() => true, 640, 440, 1), null, "a map of 640 m is refused");
};
T.first_heading = () => {
  const f = G.floorReader(G.makeFloor((x, y) => x >= 20 && x < 320 && y >= 20 && y < 220, 340, 240, 50)), at = (x, y) => G.firstHeading(x, y, f, 680, 480, 600, 120);
  assert.deepEqual([at(36, 240), at(644, 240), at(340, 36), at(340, 444)], [90, 270, 180, 0], "from the middle of each wall");
  assert.ok(G.turn(at(38, 38), 120) <= 30, "from a corner into the room");
  assert.equal(G.firstHeading(100, 100, null, 1000, 200, 600, 120), 90, "no floor known: towards the middle");
};
T.a_room_that_grows_pushes_its_neighbours = () => {
  const row = [[0, 0, 200, 150], [200, 0, 400, 150], [400, 0, 500, 150], [200, 150, 400, 300]], x = (b) => b.map((q) => [q[0], q[2]]);
  assert.deepEqual(x(G.growBox(row, 0, 0, 250)), [[0, 250], [250, 450], [450, 550], [200, 400]], "the row, and not the room below");
  assert.deepEqual(x(G.growBox(row, 0, 0, 100)), [[0, 100], [200, 400], [400, 500], [200, 400]], "a smaller one pulls nothing");
  assert.deepEqual(G.growBox(row, 1, 1, 200).map((q) => [q[1], q[3]]), [[0, 150], [0, 200], [0, 150], [200, 350]]);
  assert.deepEqual(x(G.growBox([[0, 0, 200, 150], [250, 0, 400, 150]], 0, 0, 240)), [[0, 240], [250, 400]], "a gap is used first");
  assert.deepEqual(x(G.growBox([[0, 0, 200, 150], [190, 0, 400, 150]], 0, 0, 240)), [[0, 240], [230, 440]], "an overlap that was drawn stays that wide");
  assert.deepEqual(x(G.growBox([[200, 0, 400, 150], [0, 0, 200, 150]], 0, 0, 300)), [[200, 500], [0, 200]], "what lies before it stays");
  assert.deepEqual(row[1], [200, 0, 400, 150], "the old plan is untouched");
};

// ---------------------------------------------------------------- YAML
const yaml = (text, want) => assert.deepEqual(Y.parseYaml(text), want, text);
const refuse = (text, re) => assert.throws(() => Y.parseAny(text), (e) => e instanceof Y.YamlError && re.test(e.message), text);
T.yaml_of_home_assistant = () => {
  yaml("action: light.turn_on\ntarget:\n  entity_id:\n    - light.a\n    - light.b\ndata:\n  brightness_pct: 60\n  rgb_color: [255, 0, 10]\n  flash: \"on\"\n",
    { action: "light.turn_on", target: { entity_id: ["light.a", "light.b"] }, data: { brightness_pct: 60, rgb_color: [255, 0, 10], flash: "on" } });
  yaml("- action: a.b\n  data:\n    x: 1\n# a note\n\n- delay:\n    minutes: 5   # five\n- delay: 00:10:00", [{ action: "a.b", data: { x: 1 } }, { delay: { minutes: 5 } }, { delay: "00:10:00" }]);
  yaml("target:\n  entity_id:\n  - light.a\n  - light.b\ndata: {}", { target: { entity_id: ["light.a", "light.b"] }, data: {} });
  yaml("data:\n  data: {push: {sound: default, badge: 1}, actions: []}\n  empty:\n  last: x", { data: { data: { push: { sound: "default", badge: 1 }, actions: [] }, empty: null, last: "x" } });
};
T.yaml_scalars = () => {
  yaml("a: yes\nb: off\nc: ~\nd: 007\ne: 1.50\nf: -3\ng: 'it''s'\nh: \"a\\n\\u00e4\"\ni: a#b\nj: http://x.y/z\nk: 1e3\nl: 12:30", { a: true, b: false, c: null, d: "007", e: 1.5, f: -3, g: "it's", h: "a\n\u00e4", i: "a#b", j: "http://x.y/z", k: 1000, l: "12:30" });
  yaml("m: >-\n  one\n  two\n\n  three\nn: |\n  a: 1\n    b\no: 1", { m: "one two\nthree", n: "a: 1\n  b\n", o: 1 });
  yaml("t: \"{{ zone }} # not a note\"  # a note", { t: "{{ zone }} # not a note" });
  yaml("a: [1,\n  2, 3]\nb: 1", { a: [1, 2, 3], b: 1 });
  assert.equal(Y.parseYaml("\n# nothing\n"), null);
};
T.yaml_refusals = () => {
  refuse("message: {{ zone }}", /quotes/);
  refuse("a: 1\na: 2", /twice/);
  refuse("a:\n\tb: 1", /tabs/);
  refuse("a: &x 1", /anchors/);
  refuse("a: !secret x", /tags/);
  refuse("a: note: this", /colon/);
  refuse("a: 1\n   b: 2", /indented|colon/);
  refuse("a:\n  b: 1\n c: 2", /indented|fit/);
  refuse("a: \"open", /quote/);
  refuse("a: [1, 2", /not closed/);
  refuse("just words\nmore", /fit|expected/);
  refuse("__proto__:\n  x: 1", /allowed/);
  refuse("{\"a\": {\"__proto__\": 1}}", /allowed/);
  refuse("a: 1\n---\nb: 2", /document|expected/);
  assert.match((() => { try { Y.parseYaml("a: 1\nb: 2\nc: *x"); } catch (e) { return e.message; } return ""; })(), /^Line 3/);
};
T.yaml_there_and_back = () => {
  const hard = ["yes", "on", "null", "~", "12", "1.5", "007", "10:30:00", "2024-01-01", "- a", "a: b", "a:", "a #b", "#x", " x", "x ", "", "{{ zone }}", "[1", "\"q\"", "it's", "a\nb", "\t", "!x", "&x", "%", "@me", "0x1f", "\u0434\u0430", "x\u2028y", "=", "1_000", "+5", ".5", "-", "?", "1e5"];
  const v = { action: "a.b", data: { list: hard, map: Object.fromEntries(hard.map((k, i) => [k, i])), deep: [[1, [2]], { a: [{ b: null }] }, [], {}], t: true, n: -0.25 } };
  assert.deepEqual(Y.parseYaml(Y.dumpYaml(v)), v);
  assert.deepEqual(Y.parseAny(JSON.stringify(v)), v);
};

// ---------------------------------------------------------------- actions
const cat = facts.catalog;
T.pasted_actions = () => {
  const one = (t) => S.stepsFrom(t)[0];
  assert.deepEqual(one("service: light.turn_on\nentity_id: light.a, light.b"), { action: "light.turn_on", target: { entity_id: ["light.a", "light.b"] }, data: {} });
  assert.deepEqual(one("action: x.y\ntarget:\n  area_id: hall\nmetadata: {}\nalias: Hello"), { action: "x.y", target: { area_id: ["hall"] }, data: {} });
  assert.deepEqual(["delay: 5", "delay: \"00:10:00\"", "delay: \"01:30\"", "delay:\n  hours: 1\n  minutes: 2", "delay_s: 7"].map((t) => one(t).delay_s), [5, 600, 5400, 3720, 7]);
  assert.equal(S.stepsFrom("- action: a.b\n- delay: 3\n- action: c.d").length, 3);
  for (const [t, re] of [["if:\n  - x\nthen: []", /script/], ["choose: []", /script/], ["repeat: {}", /script/], ["wait_for_trigger: []", /script/], ["parallel: []", /script/], ["stop: x", /script/], ["event: x", /script/],
    ["delay: 0", /1 second/], ["delay: \"{{ x }}\"", /1 second/], ["delay: 9:00:00", /6 hours/], ["data: {}", /missing/], ["just text", /must look like/], ["", /first/], ["[]", /empty/], ["action: a.b\ntarget: x", /target/],
    ["action: a.b\ntarget:\n  label_id: x", /label_id/], ["action: a.b\ndata: [1]", /data/], ["action: a.b\nfoo: 1", /foo/], ["action: a.b\nenabled: false", /switched off/], ["- action: a.b\n- if: []", /^Action 2/]]) {
    assert.throws(() => S.stepsFrom(t), (e) => re.test(e.message), t);
  }
};
T.words = () => {
  const [on, scene] = facts.map.zones[0].enter.steps;
  assert.equal(S.stepTitle(on, cat), "Light: Turn on"); assert.equal(S.stepDetail(on, cat), "Floor lamp \u00b7 brightness 60 %");
  assert.equal(S.stepTitle(scene, null), "scene.turn_on"); assert.equal(S.stepDetail(scene, null), "scene.evening_tv");
  assert.deepEqual([600, 1, 90, 3661].map(S.fmtWait), ["10 minutes", "1 second", "1 minute 30 seconds", "1 hour 1 minute 1 second"]);
  assert.equal(S.condText({ type: "time", after: "17:00", before: "01:00" }, cat), "between 17:00 and 01:00");
  assert.equal(S.condText({ type: "state", entity_id: "sun.sun", op: "is_not", value: "x" }, cat), "Sun is not x");
  assert.equal(S.nearest("light.turn_onn", cat.services.map((s) => s.id)), "light.turn_on"); assert.equal(S.nearest("vacuum.start", cat.services.map((s) => s.id)), null);
};
T.step_as_yaml_and_back = () => {
  for (const z of facts.map.zones) for (const ev of ["enter", "leave"]) for (const s of z[ev].steps) assert.deepEqual(S.stepsFrom(S.stepYaml(s)), [s]);
};
T.fields = () => {
  const f = (selector, more) => ({ key: "k", name: "K", selector, ...more }), k = (sel) => S.fieldKind(f(sel));
  const pct = f({ number: { min: 0, max: 100, unit_of_measurement: "%" } }), kp = S.fieldKind(pct);
  assert.equal(S.fromText(pct, kp, "6,5"), 6.5); assert.equal(S.fromText(pct, kp, ""), undefined); assert.equal(S.fromText(pct, kp, "{{ 1 }}"), "{{ 1 }}");
  for (const bad of ["101", "-1", "abc", "1.2.3"]) assert.throws(() => S.fromText(pct, kp, bad), /from 0 to 100/);
  assert.throws(() => S.fromText(f({ text: null }, { required: true }), k({ text: null }), " "), /required/);
  const sel = k({ select: { options: ["a", { value: 2, label: "two" }] } });
  assert.deepEqual(sel.options.map((o) => o.label), ["a", "two"]); assert.equal(S.fromText(f({}), sel, "2"), 2);
  assert.equal(S.fromText(f({}), k({ boolean: {} }), "false"), false);
  assert.deepEqual(S.fromText(f({}), k({ color_rgb: {} }), "#ff000a"), [255, 0, 10]); assert.equal(S.toText("colour", [255, 0, 10]), "#ff000a");
  assert.equal(k({ something_new: {} }).kind, "object", "an unknown kind of field is a YAML box"); assert.equal(k(null).kind, "object");
  assert.deepEqual(S.fromText(f({}), k({ object: null }), "a: 1"), { a: 1 }); assert.throws(() => S.fromText(f({}), k({ object: null }), "a: [1"), /K.*closed/);
  assert.deepEqual(k({ entity: { filter: [{ domain: ["light", "switch"] }], multiple: true } }), { kind: "entity", multiple: true, domains: ["light", "switch"] });
  assert.deepEqual(k({ entity: { domain: "light" } }).domains, ["light"]); assert.equal(k({ entity: null }).domains, null);
  assert.equal(S.domains({ entity: [{ domain: ["light"] }, { integration: "hue" }] }), null, "one filter without a domain allows every domain");
  assert.ok(!S.fits(kp, "bright")); assert.ok(!S.fits(k({ text: null }), 5)); assert.ok(!S.fits(k({ boolean: null }), "on"));
};

// ---------------------------------------------------------------- the document
T.scale = () => {
  const box = [0, 0, 320, 240], r = (w_m, h_m, b = box) => ({ box_px: b, w_m, h_m });
  assert.equal(D.scaleOf([r(null, null)]), null);
  near(D.scaleOf([r(6.4, null)]).ppm, 50);
  const s = D.scaleOf([r(6.4, 4.8), r(null, 5.2, [0, 0, 280, 200])]);
  near(s.ppm, 50); assert.deepEqual(s.off.map((o) => [o.room, o.key, Math.round(o.ppm)]), [[1, "h_m", 38]]);
  assert.deepEqual(["6,4", " 6.4 ", "6.", ".5", ""].map(D.num), [6.4, 6.4, 6, 0.5, null]);
  for (const bad of ["1e3", "6m", "1.2.3", "-", "NaN"]) assert.ok(Number.isNaN(D.num(bad)), bad);
};
T.rescaling_keeps_the_place_on_the_picture = () => {
  let doc = D.copy(facts.map);
  const px = (d) => [...d.zones.flatMap((z) => z.poly_cm.flat()), ...d.sources.flatMap((s) => [s.pose.x_cm, s.pose.y_cm])].map((v) => v * d.picture.px_per_m / 100), before = px(doc);
  for (const ppm of [500, 5, 71.3, 50]) doc = D.rescale(doc, ppm, "rooms");               // as while somebody types
  px(doc).forEach((v, i) => near(v, before[i], 1e-6));
  assert.deepEqual(D.cleaned(doc, facts.map.floor), D.cleaned(facts.map, facts.map.floor));
};
T.sizes_that_contradict_each_other = () => {
  const room = (w, h, w_m, h_m) => ({ box_px: [0, 0, w, h], w_m, h_m }), s = D.scaleOf([room(360, 280, 6.4, 3.6)]);
  assert.ok(s.clash); assert.deepEqual(s.off.map((e) => [Math.round(e.ppm), Math.round(e.other)]), [[56, 78], [78, 56]]);
  assert.ok(!D.scaleOf([room(360, 280, 6.4, 4.9)]).clash);
  assert.ok(!D.scaleOf([room(360, 280, 6.4, null)]).clash);
  const three = D.scaleOf([room(360, 280, 6.4, 5), room(360, 100, 9, null)]);
  assert.ok(!three.clash); assert.deepEqual(three.off.map((e) => [e.room, Math.round(e.other)]), [[1, 56]]);
  assert.ok(D.scaleOf([room(100, 100, 1, 1), room(100, 100, 2, 2)]).clash, "two against two");
};
T.a_contradiction_is_not_saved = () => {
  const with_ = (from, ...sizes) => ({ ...facts.map, picture: { ...facts.map.picture, scale_from: from }, rooms: facts.map.rooms.map((r, i) => ({ ...r, w_m: (sizes[i] || [])[0] ?? null, h_m: (sizes[i] || [])[1] ?? null })) });
  const said = (doc) => D.check(doc, false).map((x) => x.path), r = facts.map.rooms[0], w = (r.box_px[2] - r.box_px[0]) / 50, l = (r.box_px[3] - r.box_px[1]) / 50;
  assert.deepEqual(said(with_("rooms", [w, l])), []);
  assert.deepEqual(said(with_("rooms", [w, l * 2])), ["picture/scale_from"]);
  assert.deepEqual(said(with_("points", [w, l * 2])), [], "two points give the scale");
};
T.a_turned_map_turns_everything = () => {
  const m = facts.map, one = D.turnDoc(m), c = m.picture, back = D.turnDoc(D.turnDoc(D.turnDoc(one)));
  assert.deepEqual([one.picture.w, one.picture.h], [c.h, c.w]);
  assert.equal(one.sources[0].pose.heading_deg, (m.sources[0].pose.heading_deg + 90) % 360);
  assert.deepEqual([one.rooms[0].w_m, one.rooms[0].h_m], [m.rooms[0].h_m, m.rooms[0].w_m]);
  assert.deepEqual(D.cleaned(back, null), D.cleaned(m, null));
  m.zones.forEach((z, i) => assert.deepEqual(D.covering(one.zones[i], one.sources, (s) => s.pose).map((s) => s.id), D.covering(z, m.sources, (s) => s.pose).map((s) => s.id)));
};
T.what_is_sent_is_the_contracts_form = () => {
  const sent = D.cleaned(D.copy(facts.map), facts.map.floor), want = D.copy(facts.map);
  delete want.rev; delete want.next_zone; delete want.next_source;
  assert.deepEqual(sent, want);
  const z = D.newZone(facts.map, [[1.4, 2.6], [100, 0], [50, 50]]), all = { ...facts.map, zones: [...facts.map.zones, z] };
  assert.deepEqual(z.enter.steps.concat(z.leave.steps), [], "nothing is preselected");
  assert.equal(z.id, "new1"); assert.equal(D.newZone(all, []).id, "new2"); assert.deepEqual(D.cleaned(all, null).zones[3].poly_cm[0], [1, 3]);
};
T.checks_before_saving = () => {
  assert.deepEqual(D.check(facts.map, false), []);
  const bad = (f) => { const d = D.copy(facts.map); f(d); return D.check(d, false).map((x) => x.path); };
  assert.deepEqual(bad((d) => { d.zones[1].poly_cm = [[0, 0], [100, 100], [100, 0], [0, 100]]; }), ["zones/1/poly_cm"]);
  assert.deepEqual(bad((d) => { d.zones[0].leave.after_s = NaN; }), ["zones/0/leave/after_s"]);
  assert.deepEqual(bad((d) => { d.zones[0].leave.after_s = 901; d.zones[2].name = " "; }), ["zones/0/leave/after_s", "zones/2/name"]);
  assert.deepEqual(bad((d) => { d.picture.scale_from = "guess"; }), ["picture/scale_from"]);
  assert.deepEqual(bad((d) => { d.rooms[0].w_m = NaN; }), ["rooms/0"]);
  assert.deepEqual(bad((d) => { d.sources[1].pose.heading_deg = NaN; }), ["sources/1/pose/heading_deg"]);
  assert.deepEqual(D.check(facts.map, true).map((x) => x.path), ["picture/px_per_m"]);
};
T.limits_are_the_servers = () => {
  const L = D.LIMITS, M = facts.limits;
  assert.deepEqual([L.sources, L.zones, L.rooms, L.corners, L.steps, L.conditions, L.name, L.leaveMin, L.leaveMax, L.waitMax, L.lossMax, L.marginMin, L.marginMax, G.MAX_CELLS],
    [M.MAX_SOURCES, M.MAX_ZONES, M.MAX_ROOMS, M.MAX_CORNERS, M.MAX_STEPS, M.MAX_CONDITIONS, M.MAX_NAME, M.LEAVE_MIN_S, M.LEAVE_MAX_S, M.WAIT_MAX_S, M.SENSOR_LOSS_MAX, M.MARGIN_MIN_CM, M.MARGIN_MAX_CM, M.MAX_FLOOR_SIDE]);
};
T.several_sensors = () => {
  const m = D.copy(facts.map), by = (z) => D.covering(z, m.sources, (s) => s.pose).map((s) => s.id);
  assert.deepEqual(m.zones.slice(0, 2).map(by), [["s1"], ["s2"]]);
  assert.deepEqual(by(D.newZone(m, [[600, 780], [700, 780], [700, 860], [600, 860]])), [], "nobody looks there");
  const middle = D.newZone(m, [[500, 180], [780, 180], [780, 320], [500, 320]]);
  assert.deepEqual(by(middle), ["s1", "s2"]);
  m.sources[0].enabled = false; assert.deepEqual(by(middle), ["s2"]);
  const left = D.dropSource(m, "s2");
  assert.equal(left.zones[1].sources, "auto"); assert.equal(left.sources.length, 1); assert.equal(m.sources.length, 2);
};

// ---------------------------------------------------------------- the picture
T.rooms_in_a_screenshot = () => {
  const { w, h, file, rooms } = facts.screenshot, rgb = readFileSync(file), d = new Uint8ClampedArray(w * h * 4);
  for (let i = 0, j = 0; i < rgb.length; i += 3, j += 4) { d[j] = rgb[i]; d[j + 1] = rgb[i + 1]; d[j + 2] = rgb[i + 2]; d[j + 3] = 255; }
  const found = P.analyse(d, w, h);
  assert.equal(found.group.length, 4, "the button of the app is not a room");
  const boxes = found.group.map((i) => found.parts[i].box.join()).sort();
  assert.deepEqual(boxes, rooms.map((r) => r.box.join()).sort());
  for (const r of rooms) {                                                          // the path is gone, soft edges included
    let light = 0;
    for (let y = r.box[1] + 5; y < r.box[3] - 5; y++) for (let x = r.box[0] + 5; x < r.box[2] - 5; x++) if (d[(y * w + x) * 4 + 1] > r.colour[1] + 12) light++;
    assert.ok(light < 0.002 * (r.box[2] - r.box[0]) * (r.box[3] - r.box[1]), light + " light pixels left");
  }
  const all = P.roomsIn(found, w, found.frame, false), half = P.roomsIn(found, w, [0, 0, 506, 950], true);
  assert.equal(all.rooms.length, 4); assert.equal(half.rooms.length, 2);
  assert.deepEqual(all.rooms[0].box, [45, 45, 405, 325]); assert.ok(all.at(100, 100)); assert.ok(!all.at(5, 5));
  assert.ok(P.roomsIn(found, w, [0, 0, w, h], true).rooms.length > 4, "a frame drawn wider takes in what is there");
};
T.a_grey_plan_has_no_rooms = () => assert.equal(P.analyse(new Uint8ClampedArray(200 * 100 * 4).fill(200), 200, 100), null);
T.file_kinds = () => {
  const b = (...x) => new Uint8Array([...x, ...new Array(16).fill(0)]), s = (t) => b(...[...t].map((c) => c.charCodeAt(0)));
  assert.ok(P.isPicture(b(0x89, 0x50, 0x4e, 0x47))); assert.ok(P.isPicture(b(0xff, 0xd8, 0xff))); assert.ok(P.isPicture(s("RIFF1234WEBP")));
  assert.ok(!P.isPicture(s("<svg xmlns"))); assert.ok(!P.isPicture(s("GIF89a")));
};

if (only === "--list") console.log(Object.keys(T).join("\n"));
else {
  let bad = 0;
  for (const [name, fn] of Object.entries(T)) {
    try { fn(); console.log("ok " + name); } catch (e) { bad++; console.log("FAILED " + name + "\n" + (e.stack || e)); }
  }
  process.exit(bad ? 1 : 0);
}

# Map editor: contract between the three parts

**Merged in 0.9.0.** This is now the description of the internal interfaces; the ownership table is history. Changed at the merge: `api/catalog`
also carries `blocked`, the ids that `allow_system_actions` would allow, so that the page can say why one is refused; the entity ids of
`zones_info` are kept in `sources.json` (`entities`) and do not follow a renamed zone, as in Home Assistant. `tests/test_editor_e2e.py` runs
the page against the whole app.

**0.10.0.** The entities of `api/catalog` also carry `state` (at most a minute old; the page asks with `fresh=1` when the list of devices opens) and, when Home
Assistant says them, `features` (`supported_features`), `color_modes` and, since 0.14.0, `device_class`. `devices.js` is the simple view of a zone: a projection of `enter.steps` and
`leave.steps`, nothing of its own is stored. It changes a list only when every step is one known action for one entity with no data (or a `brightness_pct`);
any other list it shows and leaves alone. The view of a picture (`docmodel.homeBox`, the zoom of the Area step) never changes the document.

**0.11.0.** Suggested zones: `core/suggest.py` (pure), `suggest.js`. `api/suggest` gets the map as the page has it, also before the first save, and
changes nothing. The worker only copies the stays; everything else runs on the thread of the request, one at a time. The answer does not depend on
the zones: the page itself leaves out what a zone covers, so drawing does not ask again. It asks when the picture, the rooms or a sensor changed, and every
10 minutes. A refusal is kept in the radar's own coordinates under a key that outlives the map (`own` or the node prefix). `PositionSource` has two
more methods, `stays` and `set_paused`.

Branch `radar-map-editor`. Three people work at the same time: **A** server geometry, **B** actions and learning, **C** the page. Each
part changes only its own files; what crosses a border is in this document, in `core/maptypes.py`, `core/mapports.py` and in the
examples of `tests/editor_fixtures.py`. When the text and the examples disagree, the examples win.

The stubs are safe to run: without a saved map the app is 0.8.0, except that the page opens on the editor and the old page is at
`./status`. A stub that is not built raises `NotImplementedError`; the router answers 501.

## 1. Who owns which file

Paths from `ha-addon/radar_zone_learner/`; `app/` = `radar_zone_learner/`. A part may add files that match its last line.

<!-- ownership -->
| File | Part |
|---|---|
| `app/core/mapgeom.py` | A |
| `app/core/mapmodel.py` | A |
| `app/core/sources.py` | A |
| `app/core/source_ld2454.py` | A |
| `app/core/fusion.py` | A |
| `app/core/poseest.py` | A |
| `app/shell/maplayer.py` | A |
| `app/shell/mapstore.py` | A |
| `app/shell/topics_map.py` | A |
| `app/shell/mappub.py` | A |
| `app/shell/discovery_map.py` | A |
| `app/shell/api_map.py` | A |
| `app/core/actionmodel.py` | B |
| `app/core/maplearn.py` | B |
| `app/shell/haapi.py` | B |
| `app/shell/actions.py` | B |
| `app/shell/api_actions.py` | B |
| `app/shell/editor_assets/editor.html` | C |
| `app/shell/editor_assets/editor.css` | C |
| `app/shell/editor_assets/editor.js` | C |
| `app/shell/editor_assets/api.js` | C |
| `app/shell/editor_assets/geom.js` | C |
| `app/shell/editor_assets/picture.js` | C |
| `app/shell/editor_assets/yaml_lite.js` | C |
| `app/core/maptypes.py` | frozen |
| `app/core/mapports.py` | frozen |
| `app/core/learner.py` | frozen |
| `app/shell/editor_http.py` | frozen |
| `app/shell/editor_wiring.py` | frozen |
| `app/shell/workercall.py` | frozen |
| `app/shell/webpage.py` | frozen |
| `app/shell/service.py` | frozen |
| `app/shell/mqtt_io.py` | frozen |
| `app/shell/options.py` | frozen |
| `tests/editor_fixtures.py` | frozen |
| `tests/test_editor_contract.py` | frozen |
| `docs/EDITOR_CONTRACT.md` | frozen |
<!-- /ownership -->

New files: A `tests/test_edmap_*.py`, `replay/pose_check.py`, `ha-addon/autotest/map_scenarios.py`, `ha-addon/autotest/tests/test_at_map.py`.
B `tests/test_edact_*.py`, `tests/fake_supervisor.py`. C `app/shell/editor_assets/*` (names: `[a-z0-9_]+` with `.js .css .svg .png`),
`tests/test_edpage_*.py`, `tests/editor_browser/*`.

*Frozen* files and every file of the repository that is not named here (`README.md`, `CHANGELOG.md`, `config.yaml`, `translations/`,
`core/types.py` with the version, the rest of the learner, all older tests) are changed by **nobody** of the three. Texts for the README
and the change log go into the final report of the part; whoever merges writes them and sets the version to 0.9.0. A needed change of a
frozen file is reported, not made.

Private data (the owner's screenshot, the week of exports, anything derived from them) never enters a file of the repository.

## 2. Threads

- The **worker** owns the learner, the layer, the sources, the fusion and `MapLearning`. Nothing there waits.
- **Page threads** (at most 8 requests at once) read snapshots (`layer.view`, `runner.view()`, `learning.adjustments()`: tuples and dicts
  that are replaced as a whole) and change things only with `call(fn, *args)` (`WorkerCaller`): `fn` runs on the worker, its result or
  exception comes back; no answer in 5 s is `WorkerBusy` -> 503.
- **`rzl-actions`** (part B) makes every call to Home Assistant that belongs to a run. Catalogue and validation call it on page threads.

## 3. Coordinates and pose

Map: centimetres from the picture's top-left, x right, y down; `cm = px * 100 / px_per_m`. Radar: metres, x sideways, y away.
`heading_deg` 0 = up on the picture, 90 = right, clockwise. **Not mirrored: the radar's +x is at its left hand** (as in the prototype;
its `angle` = `heading - 180`). `core/mapgeom.to_map` and `editor_assets/geom.js` are complete and tested against `POSE_VECTORS`.

A document holds the pose the owner *drew*. The pose *in force* (after the estimate) is in `api/state`, `sources[].pose`; the page draws
the one in force, and while the owner drags, the one being dragged.

## 4. The document (`/data/map/map.json`, schema 1)

`editor_fixtures.example_map()` is a complete example. Lengths in cm are integers.

- `rev`, `next_zone`, `next_source`: the server's; what the page sends in them is ignored (the `rev` of a save is beside the document).
- `picture` `{sha, w, h, px_per_m, scale_from: "rooms"|"points"|"guess"}`. `sha` is what the upload returned. "guess" cannot be saved
  with zones.
- `rooms[]` `{id: "r1"|"new1", name, box_px: [x0,y0,x1,y1], w_m, h_m}`; a size not typed is `null`. The page computes the scale for the
  screen, the server computes it again from the rooms (median; more than 15 % off is a warning).
- `floor` `{cell_cm: 10, w, h, bits_b64}` or `null` (a photo of a plan: no direction from walking). Row by row; cell `i` = bit `i & 7`,
  least significant first, of byte `i >> 3`. The page makes it from the picture.
- `sources[]` `{id: "s1"|"new1", type, name, node_prefix, attached, enabled, pose: {x_cm, y_cm, heading_deg, heading_mode:
  "auto"|"hand", mirror, mirror_mode: "auto"|"hand", height_cm?, tilt_deg?}, range_cm, fov_deg, beam2?: {turn_deg, range_cm, fov_deg}}`. At most one is
  `attached`: the learner's own radar. The keys with `?` (0.15.0) are left out when not known; `api/live` then has `sources[].beam2` `{state, moving_cm, still_cm}`.
- `zones[]` `{id: "m0001"|"new1", name, poly_cm, count_passers, margin_cm, sources: "auto"|[ids], enter, leave, on_sensor_loss}`.
  - `enter` `{conditions, steps}`; `leave` `{after_s, after_mode: "auto"|"fixed", conditions, steps, stay_min?}`. `stay_min` (0.15.0, 5..720, left out
    when off): the zone stays occupied after the last sighting until somebody walks away from it, from inside or `STAY_NEAR_CM` around it (then `after_s` runs) or that many minutes are over; `Fusion` does it. Who came in from outside while it was on is a guest and ends nothing (0.15.5). Empty lists are normal: such a
    zone is a sensor only.
  - `on_sensor_loss` `{mode: "nothing"}` or `{mode: "run_leave", after_min}`.
  - step: `{action: "domain.service", target: {entity_id: [], device_id: [], area_id: []}, data: {}}` (empty target keys left out) or
    `{delay_s}`. The server also accepts what people paste from Home Assistant, `service` for `action`, one id instead of a list,
    `delay` as seconds, `"HH:MM:SS"` or `{hours, minutes, seconds}`, and stores the form above. `if`, `choose`, `repeat`,
    `wait_*`, `parallel`, `stop`, `event`, `condition` steps are refused with the advice to put them in a script and call the script.
  - condition: `{type: "time", after: "HH:MM", before: "HH:MM"}` (over midnight when after > before; one of the two may be `null`) or
    `{type: "state", entity_id, op: "is"|"is_not"|"above"|"below", value}` (for `above` and `below` the value is a number as text,
    strictly compared; a state that is no number does not hold). Either may have `or: true` (0.15.3; left out otherwise, never on the first):
    it then belongs to the condition before it, and of such a group one is enough. All groups must hold when the list starts.
    An `enter` list that may not start asks again every 10 s while somebody is there and runs once (0.15.3); its run is `waiting` meanwhile, with the reason in `held`. The pause ends it for good.
- An id is never used again. The page sends `new<n>` for a new thing and takes the real id from the answer.
- Limits: constants at the top of `core/maptypes.py`.

Other files in `/data/map/`: A `picture.png`, `picture.staged.png`, `map.json.bak-<rev>`, `sources.json` (pose estimates, grids of further
radars, since 0.11.0 their stays), `places.json` (refused suggestions); B `learn.json`, `runtime.json`. Only the save writes `map.json`; a test of A and one of B check that learning leaves its bytes.

## 5. HTTP

Paths are relative to the page (`./api/...`); the ingress path is not known. Writes need the header `X-RZL-Token` with the `token` of
`api/state`; without it 403 `token` (the app was restarted: load the state again, keep the unsaved changes). Errors:
`{"ok": false, "error": code, "text": "English sentence"}`. An `issue` is `{path, code, text, level: "error"|"warning"}`; `path` runs
from the root of what was sent (`zones/0/enter/steps/1/data/brightness_pct`).

| Route | Part | Request | Answer |
|---|---|---|---|
| `GET ./`, `./static/<file>` | C | | the page and its files |
| `GET ./status` | (0.8.0) | | the old status page |
| `GET ./api/state` | A, key `actions` B | | `example_state()`; `map` is `null` before the first save |
| `GET ./api/live` | A and B | | `example_live()`; the page asks once a second while it is visible |
| `GET ./api/catalog?fresh=1` | B | | `example_catalog()`; `{ok: false, error: "no_access"/"unreachable", text}` with 200 |
| `GET ./api/heat?source=s1&kind=walk` | A | `kind` walk, presence | `{source, kind, cell_cm, cells: [[x, y, seconds]]}` in **radar cm** |
| `POST ./api/switches` | A | `{live?, control?, heat?}` (0.15.3, `heat` 0.17.0) | `{ok, live, control, heat}`: 'Map live data', 'Map remote control' and 'Collect heat maps', also in `api/live` `switches`; 400, 500 |
| `GET ./api/heatmap?layer=seen&days=7&part=all` | A | `layer` seen, begin, end; `days` 1, 7, 14; `part` all, day, night (0.17.0) | `{layer, part, cell_cm, days: ["2027-01-02"], cells: [[x, y, n]]}` in **map cm**; seconds for `seen`, else times |
| `GET ./api/heatmap/file` | A | | the file to download: `{schema, zones, days}`, see `core/heatlog.py` |
| `POST ./api/heatmap/delete` | A | | `{ok}` |
| `POST ./api/suggest` | A | `{map}`, zones not needed | `example_suggest()`: `places[]` `{id, poly_cm, why, minutes, days, at}`, `text` when there is none, `left_out[]`, `cautions[]`, `poses[]` (in force or estimated, in the order of `sources`), `refused[]` `{id, ms, at_cm}` |
| `POST ./api/suggest/no` | A | `{at}` of a place | `{ok, id}` |
| `POST ./api/suggest/again` | A | `{id}` of a refusal | `{ok}`; 404 |
| `GET ./picture.png?v=<sha>` | A | | PNG: the staged one if `v` is its sha, else the one in force |
| `POST ./api/picture` | A | the PNG, at most 3 MB | `{ok, sha, w, h}`; 422 `bad_picture` |
| `POST ./api/map` | A, lists B | `{rev, force, map}` | 200 `{ok, rev, map, issues}` (warnings); 422 `{ok: false, error: "invalid", text, issues}`; 409 `{ok: false, error: "conflict", text, rev, map}`; `force` saves over it |
| `POST ./api/map/delete` | A | `{rev}` | `{ok}`; 409 |
| `POST ./api/scan` | A | `{}` | 202 `{ok, until_ms}`; results in `api/state` `found`, `scanning` |
| `POST ./api/check` | B | `{steps, conditions}` | `{ok, steps, conditions, issues, texts}`: clean forms and one line per step; for the action sheet, saves nothing |
| `POST ./api/test` | B | `{zone, event}` | 202 `{ok, run}`; runs the **saved** list, progress in `api/live` `runs` |
| `POST ./api/actions/pause` | B | `{on}` | `{ok, paused}` |
| `POST ./api/learn/undo` | `pose:...` A, else B | `{id}` | `{ok}`; 404 |

Values: zone `state` occupied, held, free, unavailable, no_sensor, starting; source `state` live, warming_up, silent, offline, off,
disabled, waiting; run `state` waiting, running, ok, failed, cancelled, skipped; its step `state` waiting, running, ok, failed, skipped.
`problems[]` `{id, text, why, zone, source, level}` is what needs attention now. The page never builds a sentence about *why* itself: it
shows `why` and `text`. All names and texts go into the page with `textContent`.

The page's CSP allows no inline script or style (`script-src 'self'; style-src 'self'`); setting `element.style` from script is allowed.

Save, step by step: page thread: `mapmodel.validate(doc, old, prefix)` (A) -> `actions_api.check_zones(doc, old)` (B) -> any error: 422 ->
`call(layer.apply_map, doc, rev, force, now)` on the worker: compare `rev`, store, `_set_doc`.
Home Assistant not reachable: a changed list of actions is an error (`no_catalog`), everything else can be saved.

## 6. A calls B

`MapLayer._map_tick` and `_set_doc` contain the calls and their order; `mapports.py` says what each means. In short, once a second on the
worker: spells and tracks -> learning; `MapZoneEvent`s -> actions, then learning; `actions.tick(now, {zone: ZoneNow})`; `learning.tick`.

- `radar_zones/map/pose/set` (0.15.1): only while the switch `radar_zones_map_control` is on; `rev` and `node` must fit, then `mapmodel.validate` and `apply_map`.
- `radar_zones/map/zone/set` (0.15.2): the same switch and `rev`; one zone by id or "new". `core/remotezone.py` says what it may hold; then the way of `POST ./api/map` (`MapApi.save`) on a thread of its own.
- A leave by `stay_min` has `via` "moved" or "limit" and `due_ms` = `at_ms`: the delay was waited before.
- `MapZoneEvent.due_ms` already contains the leave delay; B never adds it again. B starts the list at `due_ms` and cancels it when the
  opposite event comes, waits included.
- There is no event for a change from or to `unavailable`, `no_sensor`, `starting`. B sees them in `tick` and does everything about
  silence, restart and `on_sensor_loss` from there. After a silence or a restart the first valid state is compared with the last event
  in `runtime.json`; when that comparison asks for the "left" list, B waits `ZoneNow.delay_s` first. A "leave" that was seen before the
  silence is no such case: its list goes on, delay and waits included. `runtime.json` keeps it (`left`: due time, `rest`: the step reached and the
  steps Home Assistant did not know) over a restart of the app and over a brake of the flap guard; it begins when no sensor has said
  anything for 2 minutes after that.
- A sector knows no walls. `Fusion` keeps for every zone the sources that have seen somebody there (or were chosen by hand); it is stored as
  `seen` in `sources.json`. When all of those are silent, the others cannot say "free": the zone is `unavailable`.
- `learning.overrides()`: A looks at `version` once a tick and reconfigures sources and fusion when it grew. A delay in it wins over
  `after_s`; A clamps nothing, B keeps its bounds.
- `actions.last_run_text(zone)` is appended to `ZoneNow.why` by A.
- `actions.paused` / `set_paused`: the MQTT switch 'Zone actions' (A publishes it) and `api/actions/pause` (B) are the same setting.
- A may use `NullActions` and `NullLearning` in tests, B a hand-made list of events and `ZoneNow`s, C `python -m tests.editor_fixtures 8123`.

## 7. Sensors

`core/sources.py` is the only thing fusion, layer and page know about a sensor. A new type is one module and one line in `registry()`.
The learner's radar is read through `Learner.taps` (built: `begin_batch`, `on_frame`, `on_time`, `on_censor`, `on_tick`, each right after
the learner's own `ZoneEval`; an exception is counted in `tap_errors` and stays there). 'Forget all' makes a new learner without taps:
attach again in `bind`.

Further nodes: `mqtt.set_extra([ExtraTopic, ...])` (built, worker thread) replaces the list of additional subscriptions; their messages
come as `SourceMessage` to `MapLayer.on_event`. A topic of the learner's own list cannot be taken. A wildcard is for the 10 s search
only: while it overlaps the learner's frames topic a broker may deliver a batch twice, which `Observation` drops as a duplicate.

A second node needs its own MQTT client id and topic prefix; both are constants in the firmware today (`MQTT_CLIENT_ID`,
`led_matrix_node/...`), so the **second** board is built with other constants and flashed once. The first board is not touched.

MQTT of the map zones: `shell/topics_map.py`; discovery not retained like the rest; states and availability retained; unique ids
`radar_zones_map_<id>`. The page says under every zone that its binary_sensor can be used in Home Assistant's own editor.

## 8. Changes from the design

- Pose estimates and the grids of further radars are in `sources.json` (A), not in `learn.json` (B): one writer per file.
- `Origin` is not compared: behind the ingress proxies its host may differ from `Host`. The token does that work; `Sec-Fetch-Site` is
  checked when the browser sends it (it does not on plain http).
- Added: `api/check`, `api/scan`, `api/map/delete`; the picture is staged by its sha and comes into force with the save.
- `./api/heat` is in radar coordinates, so that the picture turns while the owner drags the direction.

Not verified (no contact with Home Assistant): the shape of `/services` and `/template`, that the Supervisor hands `POST` bodies on with a
`Content-Length` (without it the app answers 411), and the field of view of the LD2454 (120 degrees, 6 m).

## 9. Done means

A: a synthetic two-radar flat, end to end over HTTP and the fake broker: overlap counted once, one radar silent neither clears nor holds a
zone for ever, restart, mirrored radar, estimate cases. B: against `tests/fake_supervisor.py`: conditions, waits, cancel, failure in the
middle, silence, restart in all four combinations, blocked services, no access. C: headless Chrome at 1120 and 390 px against the
made-up server: first run to save, zone with actions by form and by YAML, conflict, lost connection. All: the full old suite passes.

Run: `python -m pytest -p no:cacheprovider -q tests` in `ha-addon/radar_zone_learner`, the same in `ha-addon/autotest`.

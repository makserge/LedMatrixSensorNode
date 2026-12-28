# Room light: contract between the three parts (0.14.0)

One decision for the three lamps of a room: **ceiling** and **sconce** (on/off), **cornice** (dimmable). Three people work at the same time:
**core** (pure decisions), **shell** (threads, files, Home Assistant, MQTT, HTTP), **page**. Each changes only its own files. What crosses a border
is here and in `core/roomtypes.py` (built, frozen); when the two disagree, names and constants of `roomtypes.py` win, meanings of this text win.
**Merged in 0.14.0.** This is now the description of the internal interfaces; the ownership table is history. Where the build departs from the text of
sections 1 to 9, section 10 says how, and section 10 wins.
`docs/EDITOR_CONTRACT.md` stays valid for everything it describes; the word FROZEN in a file listed below is lifted for its owner here.

Without `room.json`, or in mode "off", the app is 0.13.1: no thread, no subscription, no request, no file, no message more than before.

## 1. Who owns which file

`app/` = `radar_zone_learner/` in the add-on's folder.

<!-- ownership -->
| File | Part |
|---|---|
| `app/core/roomsettings.py` | core |
| `app/core/roompresence.py` | core |
| `app/core/roomdark.py` | core |
| `app/core/origin.py` | core |
| `app/core/roomlight.py` | core |
| `app/core/source_ld2454.py` | core |
| `app/shell/roomlayer.py` | shell |
| `app/shell/roomstore.py` | shell |
| `app/shell/hastream.py` | shell |
| `app/shell/lampdrive.py` | shell |
| `app/shell/api_room.py` | shell |
| `app/shell/haapi.py` | shell |
| `app/shell/maplayer.py` | shell |
| `app/shell/api_actions.py` | shell |
| `app/shell/editor_wiring.py` | shell |
| `app/shell/editor_http.py` | shell |
| `app/shell/editor_assets/room.js` | page |
| `app/shell/editor_assets/editor.js` | page |
| `app/shell/editor_assets/editor.css` | page |
| `app/core/roomtypes.py` | frozen |
| `docs/ROOM_LIGHT_CONTRACT.md` | frozen |
<!-- /ownership -->

Tests and the rest:

- core: `tests/test_room_core_*.py`, `tests/room_sim.py` (a made-up room that plays people, lamps and light against `RoomLight`).
- shell: `tests/test_room_shell_*.py`, `tests/test_room_contract.py` (ports, ownership, HTTP keys), `tests/fake_supervisor.py`, and the version:
  `config.yaml`, `app/__init__.py`, `app/core/types.py`, `CHANGELOG.md` ("0.14.0 - Room light"), `README.md` and every test that contains `0.13.1`
  (`grep -rn "0\.13\.1"`; the old CHANGELOG entry and the docstring of `tests/test_edpage_fixes.py` keep it).
- page: `tests/test_edpage_room.py`, `tests/room_fixtures.py` (`example_room()`, `example_live()`, `FakeRoomApi`), `tests/editor_browser/*`;
  further files `app/shell/editor_assets/room_*.js` if `room.js` grows too long.
- **Nobody** changes anything else, in particular `actions.py`, `actionmodel.py`, `service.py`, `mqtt_io.py`, `mapstore.py`, `learner.py`,
  `fusion.py`, `zoneeval.py`, `maptypes.py`, `mapports.py`. Report a needed change, do not make it.
- `api/state`, `api/live`, `FakeMapApi` and `FakeActionsApi` keep their keys and public methods: `tests/test_editor_contract.py` must stay green.

UI, log and error texts: English, plain words. Python: standard library and paho only. Synthetic data only.

## 2. Threads

| Thread | Does | Never |
|---|---|---|
| worker (`Service.step`) | owns `RoomLight`, `RoomLayer`, `RoomSettings` | waits, network, disk (one exception: 5.1) |
| `rzl-room-ha` (`HaStream`) | reads the event stream or polls; hands finished items over | touches the core |
| `rzl-room-<role>`, one per configured lamp (`LampDrive`) | HTTP calls, fades made of steps, a second try | touches the core |
| `rzl-room-files` (`RoomStore`) | writes `room_state.json`, appends `room_log.jsonl` | |
| page threads | read `RoomLayer.view` (replaced as a whole), change through `WorkerCaller` | |

A thread gives its result to the worker with `events.put_nowait(WorkerCall(fn, args))`. `WorkerCall.run` swallows exceptions, so `fn` is always
wrapped in `RoomLayer._safe`, which logs. `queue.Full`: the item is dropped and `RoomLayer.resync_wanted` (an `Event`) is set; `HaStream` then
reads all states again. All threads are daemons, start with the first active mode (5.3) and end within 2 s in `stop()` (a socket that is being
read is closed from outside).

## 3. Interfaces

### 3.1 Core

```python
# core/roomsettings.py
def defaults() -> dict                                              # the body of a new room.json, rev 0
def validate(raw: object, doc: Optional[dict]) -> tuple             # (RoomSettings | None, [Issue]); strict, for the page. doc = the map
def load(raw: object) -> tuple                                      # (RoomSettings, [str]); tolerant, for the file (section 4)
def to_json(s: RoomSettings) -> dict                                # exactly SETTINGS_KEYS
def areas(s: RoomSettings, doc: Optional[dict]) -> Areas            # zones that no longer exist are left out
def find_uses(doc: Optional[dict], entity_ids: Collection[str], catalog: Optional[dict]) -> list
    # [{"entity_id", "zone", "zone_name", "event": "enter"|"leave", "step": int, "via": "entity"|"device"|"area", "path"}]
    # path = "zones/<i>/enter/steps/<k>". catalog: body of api/catalog, for steps that name a device or an area

# core/roomlight.py
class RoomLight:                                                    # roomtypes.RoomCore
    def __init__(self, state: Optional[dict], now: Now) -> None     # state = what export() gave; anything wrong in it is ignored

# core/source_ld2454.py, additions to Ld2454Source (nothing else changes)
    on_batch: Optional[Callable[[object], None]] = None             # called with the source at the very end of on_time(), both modes
    def sights(self, now_ms: int) -> tuple                          # of Sight: tracks with a kept detection in the batch that just ended
    def quick(self, payload: bytes, recv_ms: int) -> Optional[Sight]    # section 6.1; None = not usable
```

`roompresence.py`, `roomdark.py`, `origin.py` are the core's own business. `RoomLight` calls no clock. Every method may be called in any order
from the first moment; before `configure` they return `()`.

`Sight.hits` counts *kept* detections (after floor and ignore areas) within the last second of device time. `sights()` lists tracks from their
first kept detection on; what counts as somebody is decided in 7.2.

### 3.2 Shell

```python
# shell/haapi.py, additions
class HaApi:
    on_call: Optional[Callable[[str, dict], None]] = None           # (service, target) just before every call() with watched=True
    def call(self, service, target, data, *, watched: bool = True) -> str        # as before; LampDrive passes watched=False
    def states_full(self, entity_ids) -> dict                       # id -> {"state", "attributes", "context"}; a missing entity is left out
    def open_stream(self, path: str, read_timeout_s: float)         # context manager with readline(limit) -> bytes; HaError when not opened

# shell/hastream.py
class HaStream:
    def __init__(self, api, deliver: Callable[[list], None], *, monotonic=time.monotonic) -> None
    def watch(self, roles: Mapping[str, str], light: Optional[str]) -> None      # role -> entity id; any time; a change reads the states again
    def start(self) -> None;  def stop(self) -> None;  def resync(self) -> None
    mode: str                                                       # "stream" | "poll" | "down"
    # deliver gets lists of LampState, LightReading, SunReading, HaMark

# shell/lampdrive.py
class LampDrive:                                                    # roomtypes.LampPort
    def __init__(self, api, done: Callable[[Result], None], *, monotonic=time.monotonic, sleep=...) -> None
    def abilities(self, role: str, attributes: dict) -> None        # from the first states: supported_features, supported_color_modes

# shell/roomstore.py
class RoomStore:
    def __init__(self, data_dir: Path) -> None
    def load_settings(self) -> Optional[dict];  def save_settings(self, data: dict) -> None      # OSError when it cannot be written
    def load_state(self) -> Optional[dict];     def put_state(self, make: Callable[[], dict]) -> None    # see 4.2
    def append(self, lines: Sequence[LogLine]) -> None;  def tail(self, n: int) -> list                  # the newest first
    def start(self) -> None;  def stop(self, last_state: Optional[dict]) -> None

# shell/roomlayer.py
class RoomLayer:                                                    # roomtypes.RoomPort
    def __init__(self, api, call, events, time_model, store, *, clock_ms, monotonic, node_prefix) -> None
    view: dict                                                      # LIVE_KEYS without "now_ms", replaced as a whole
    def settings_json(self) -> dict                                 # worker
    def apply(self, raw: dict, base_rev: int, uses: list) -> tuple  # worker; (True, settings) | (False, settings) on another rev; OSError
    def release(self, role: Optional[str]) -> None                  # worker
    def lamps_in_control(self) -> frozenset                         # any thread: entity ids while the mode is "control"
```

### 3.3 Where it is connected (shell)

- `editor_wiring.wire_editor` builds `RoomStore`, `RoomLayer`, `RoomApi`, calls `layer.attach_room(room)`, sets
  `actions_api.room_lamps = room.lamps_in_control` and gives `EditorHttp(..., room_api=RoomApi(...))` (keyword, default `None` -> 501).
- `MapLayer`: `self.room = NullRoom()`, `attach_room(room)`. Every call below goes through `_map_safe`.
  - `start`: after `_load_map`: `room.start(now_ms)`. `shutdown`: `room.stop()` before `actions.stop`.
  - `_set_doc`: after `actions.set_map`: `room.set_map(doc, now_ms)`.
  - `_configure`: for every source `src.on_batch = self._room_batch`; it calls `room.on_batch(src.sights(now), now)` when the source belongs to
    the room (`RoomSettings.sources`; `None` = all enabled ones with positions).
  - `_set_topics`: `extra += room.topics()`. `RoomLayer` keeps a `topics_changed` callback, set by `attach_room` to `self._set_topics`.
  - `_source_message`: key `"room"` -> `room.on_message`. The quick message goes to the source first (`src.quick`) and then to `room.on_batch`.
  - `_map_tick`: **last**, after `learning.tick`: `room.tick(now_ms, self._room_states, self.actions.paused)`; `_room_states` are the `SourceNow`s
    of this second. Also when there is no map. The order of the calls to `actions` and `learning` does not change (a test checks it).
- `ActionsApi.room_lamps: Callable[[], frozenset] = frozenset`; `check_zones` adds one error per use (4.3).
- `HaApi.on_call` is set to a function of `RoomLayer` that makes `HaMark("zone_list", roles=...)` when a target names one of its lamps. It is
  called on the threads `rzl-actions-<n>`, so it only compares ids and hands the mark to the worker as in section 2.

## 4. Files in `/data/map/`

`map.json` is never read or written by this part. All three files are written by the shell only; `Delete map` does not remove them (4.3).

### 4.1 `room.json` (settings, schema 1)

```json
{"schema": 1, "rev": 4, "mode": "show",
 "lamps": {"ceiling": {"entity_id": "switch.ceiling", "labels": []},
           "sconce": {"entity_id": "switch.sconce", "labels": [{"topic": "stat/sconce/RZL", "kind": "wall", "text": ""}]},
           "cornice": {"entity_id": "light.cornice", "labels": [{"topic": "panel/alarm/light", "kind": "alarm", "text": ""}]}},
 "desk_zones": ["m0001"], "bed_zones": ["m0002"], "sources": "auto",
 "light_entity": "sensor.panel_illuminance", "dark_below_lx": 20,
 "levels": {"desk": 100, "bed": 30, "path": 3, "standby": 2},
 "night_from": "23:00", "night_to": "07:00", "standby": true, "standby_until": "23:00", "empty_min": 15}
```

| Field | Strict (`validate`, 422 with `Issue`s) | Tolerant (`load`) |
|---|---|---|
| `schema` | 1 (may be missing) | larger than 1: defaults with mode "off", the file is kept as `room.json.newer` |
| `rev` | ignored, the server's | integer >= 0, else 0 |
| `mode` | "off", "show", "control" | else "off" |
| `lamps.<role>.entity_id` | `null` or `light.*` / `switch.*`; the cornice only `light.*`; no entity twice | that lamp becomes `null` |
| `lamps.<role>.labels` | at most 4; `topic` 1..128 characters, no `+ # $` at its start or as a level, no control characters, not a topic of this app (`radar_zones/...`, the learner's list); `kind` of `LABEL_KINDS`; `text` at most 64 | that label is dropped |
| `desk_zones`, `bed_zones` | at most 4 ids of the saved map each, none in both | ids of the right form are kept; one in both stays a bed |
| `sources` | "auto" or 1..16 ids of the saved map | "auto" |
| `light_entity` | `null` or `sensor.*` | `null` |
| `dark_below_lx` | 1..500 | 20 |
| `levels` | integers 1..100, `standby <= path <= bed <= desk` | all four defaults |
| `night_from`, `night_to` | "HH:MM", different | both defaults |
| `standby_until` | "12:30".."23:59" | "23:00" |
| `standby` | bool | true |
| `empty_min` | integer 5..60 | 15 |

Unknown keys: strict = error `unknown_key`, tolerant = ignored. An unreadable file is renamed to `room.json.corrupt` (one is kept), the defaults
are used and the page says so. Mode "control" needs at least one lamp; without a bed zone it is allowed with the warning `no_bed` ("Without a bed
the sconce also comes on when somebody sleeps").

### 4.2 `room_state.json` and `room_log.jsonl`

`room_state.json` = `{"schema": 1, "saved_ms": <wall>, "core": RoomLight.export(now)}`. The core stores *ages* in ms, never monotonic values; on
loading, an age grows by the time the app was not running (`wall - saved_ms`, 0..7 days, 0 when the clock went back) **except** the watched times
(marked W in 7.2), which stand still. Contents: `holds`, `kinds` with the state they belong to, `sleeper`, `quiet`, `unseen`, `last_place`,
`empty`, `need_light`, `bed_day`, `declined_day`, `alarm`. Written after `SaveState`, at most every 10 s (the worker makes the dict, the file thread writes
it), and in `stop()`. Every wrong or missing field: that field starts fresh; a wrong file: everything starts fresh, no hold.

`room_log.jsonl`: one `LogLine.json()` per line, appended; at 1 MB it becomes `room_log.1.jsonl` (one is kept). This is the material for a later
self-learning. A damaged line is skipped. When writing fails the app goes on; one warning per hour.

### 4.3 The map and the lists of actions of the zones

- A lamp used in a list of a zone cannot be put under "control": `POST api/room` answers 409 `lamp_in_lists` with `uses`. "off" and "show" can be
  saved. The other way round `POST api/map` answers 422 with the issue code `room_lamp` at the step's path ("Sconce is controlled on the page Room.
  Remove it there first."). Uses inside a scene, a script or a group cannot be seen; the page says so once, beside the choice of "control".
- `set_map` repeats the check on the worker (a restored backup, a race of two saves). A use found there: `active` = "show" and the problem
  `lamp_in_lists` until it is gone.
- `set_map(None)` ("Delete map"): ids of zones start again at 1, so the places could mean something else later. `desk_zones` and `bed_zones` are
  emptied, `sources` becomes "auto", `mode` "off"; stored at once.
- A deleted zone: its id stays in `room.json`, is left out of `Areas`, and the problem `zone_gone` names it.

## 5. HTTP

Paths, token, errors and `Issue` as in the editor's contract. New in `GET_ROUTES`: `api/room`, `api/room/live`, `api/room/log`; in `POST_ROUTES`:
`api/room` (16 KB), `api/room/mode` and `api/room/auto` (4 KB each).

| Route | Request | Answer |
|---|---|---|
| `GET api/room` | | `ROOM_KEYS`: `settings` (`SETTINGS_KEYS`), `defaults` (the same keys), `uses` (3.1, of the lamps chosen now), `live` |
| `GET api/room/live` | | `LIVE_KEYS`; the page asks once a second while its tab "Room" is visible |
| `GET api/room/log?n=200` | 1..500, default 200 | `{ok, log: [LogLine.json()]}`, the newest first |
| `POST api/room` | `{rev, settings}` | 200 `{ok, settings, issues}` (warnings); 400 `bad_rev`; 422 `invalid` with `issues`; 409 `conflict` with `settings`; 409 `lamp_in_lists` with `uses`; 500 `not_stored` |
| `POST api/room/mode` | `{mode}` | as `POST api/room`; only the mode changes, on the present `rev` |
| `POST api/room/auto` | `{role: "sconce" \| null}` | `{ok}`; `null` = all lamps; 400 `bad_request` |

Entities to choose from come from `api/catalog`. `GET` never waits for Home Assistant; `POST api/room` may read the catalogue (at most 10 s) for
`uses`; if it cannot, `find_uses` works with `None` (devices and areas are not looked into) and the warning `no_catalog` is added.

### 5.1 Save, step by step

Page thread: `validate(raw, doc)` -> `find_uses` -> `call(room.apply, raw, rev, uses)`. Worker: compare `rev`, validate again against the map in
force, `store.save_settings` (the one small write on the worker, as for the map), `core.configure`, `topics_changed()`, `stream.watch(...)`.

### 5.2 `api/room/live`

(`lamps` and `log` are shortened here; their entries are `LampView.json()` and `LogLine.json()`.)

```json
{"ok": true, "now_ms": 1780000000000, "rev": 4, "mode": "show", "active": "show",
 "now": "The cornice would be at 100 %.", "because": "Somebody has been at the desk for 24 s and it is dark (6 lx).",
 "place": "desk", "sleeper": false, "quiet": false, "empty": false, "dark": true, "light_from": "sensor", "light_why": "", "lux": 6,
 "lamps": [{"role": "ceiling", "available": true, "on": false, "level": null, "kind": null, "held": false, "held_why": "", "would": false,
            "text": "Off."}, "sconce ...", "cornice ..."],
 "problems": [{"id": "conflict-sconce", "text": "Sconce: also switched by the automation Evening light.",
               "why": "Two things control one lamp. Remove the sconce from that automation, or from this page.", "level": "warning"}],
 "log": ["LogLine.json(), at most 60, the newest first"]}
```

`lamps` always has three entries in the order of `ROLES`; one that is not configured has `available: false` and the text "Not chosen.". The page
shows `now`, `because`, `text` and `why` as they are and never makes up a reason. Everything goes in as text nodes.

Problem ids: `no_map`, `no_access`, `ha_down`, `no_lamps`, `lamp_in_lists`, `lists_unknown`, `zone_gone`, `sensor_gone`, `unsaved`, `lamp-<role>` (unavailable, or does not obey),
`light_sensor`, `no_sun`, `radar`, `conflict-<role>` (24 h after the last conflict), `file`.

### 5.3 `active`: what is in force (the first that applies)

| # | When | `active` |
|---|---|---|
| 1 | mode "off" | off |
| 2 | no saved map, no lamp chosen, or no access to Home Assistant | waiting |
| 3 | the switch 'Zone actions' is off | paused |
| 4 | mode "control" and a lamp is in a list of a zone, or it is not known yet whether it is (section 10, 9) | show |
| 5 | else | the mode |

## 6. Messages

### 6.1 MQTT

| Topic | Direction | Retained | |
|---|---|---|---|
| `<prefix>/radar/ld2454/sighting` | node -> app | no | the quick first sighting, optional |
| label topics of `room.json` | anybody -> app | ignored when retained | who switched a lamp |

Both are `ExtraTopic`s with the key `"room"`; channel `"quick:<source id>"` (QoS 0, at most 256 bytes) or `"label"` (QoS 1, at most 1024 bytes; one per
topic, `RoomLayer` finds the lamps). A label topic the learner uses is left out with a warning (`set_extra` would refuse the whole list). Subscribed
only while `active` is not "off". This part publishes nothing over MQTT.

**Quick message.** The task proposed `<prefix>/radar/seen` with `{"v","boot","seq","t_ms","seen"}`. The firmware branch `fast-presence` has built a better
one, with the position, so the app follows the firmware (`ld2454_sighting.h`; compared at the merge: what `formatSighting` writes, its largest values included, is read by `Ld2454Source.quick`):

`{"v":1,"b":"9f3c21aa","n":17,"t":81234567,"s":1234562,"a0":230,"a1":30,"q":45200,"p":[0,-120,1850,-35]}`

`b` boot id as in the frames, `n` number of the sighting, `t` uptime ms, `s` frame number, `a0`/`a1` age of the first and the confirming frame, `q` ms without
a target before, `p` slot, x mm, y mm, speed cm/s. `Ld2454Source.quick` returns `None` when: retained; not exactly this form (unknown keys are allowed,
`v` must be 1, integers in range, `a1 <= a0 <= 120000`); a boot id other than that of the frames, once frames have come; `n` not larger than the last
one of this boot; older than 3 s; the point is in an ignore area or off the floor by the rule of `_keep`. Else `Sight(id, -1, x, y, hits=3, age_ms)`.

**Confirmation and its price.** One noisy detection must not light the sconce. Both ways ask for **3 detections of one target**: the node 3 of 4
frames within 1 m, the app one track with 3 kept detections within 1 s.

| Way | From the first detection to the app, at 10 frames/s |
|---|---|
| quick message | 200 ms (300 ms with one frame missed) + up to 90 ms in the node + network |
| frames only | about 500 ms (the first frame goes out at once, the third comes with the next batch) + up to 90 ms + network |

Add the call to Home Assistant and the lamp's own delay; neither has been measured. Noise that stays in one place for 3 frames is not told from a person.

### 6.2 The event stream of Home Assistant

`GET /stream?restrict=state_changed,automation_triggered,script_started,homeassistant_started` below `BASE_URL`, header
`Accept: text/event-stream`. Lines `data: <json>`, `data: ping` every 50 s, blank lines. **Not verified:** that the Supervisor passes the stream
on, and that it passes `restrict`; so every event is also filtered here.

1. Connect, then read the states of all watched entities (`states_full`), then handle what came meanwhile in order. Events of a watched entity
   older than its read state (`last_updated`) are dropped.
2. Deliver after the first connection of the app: `HaMark("restarted")`, the states with `resync=True`, `HaMark("back")`. After a gap:
   `HaMark("lost")` when it breaks, and later the states with `resync=True` and `HaMark("back")`; `"restarted"` before them when Home Assistant ended the
   stream itself, answered 502/503 meanwhile, or sent `homeassistant_started`.
3. Read timeout 75 s; no line in that time = broken. Waits before another try: 1, 2, 4, 8, 16, 30 s, then 30 s; after a minute of data again 1 s.
4. A line longer than 1 MB is skipped to its end. Before `json.loads` a line must contain a watched entity id or one of the other three event names.
5. The stream is refused (401, 403, 404) or ends three times within 10 s without a single `data:` line: `mode = "poll"`: `states_full` of the watched
   entities once a second, a change = an item. The stream is tried again every 10 min. Names of automations are missing then.
6. `state_changed` -> `LampState`: "on" / "off"; `unavailable`, `unknown`, no new state -> `available=False`. `level = brightness * 100 / 255`, `None` when
   absent or off. `ctx` from `new_state.context` (`id`, `parent_id`, `user_id`, `null` = ""). Attribute changes other than brightness are not delivered.
7. `automation_triggered`, `script_started` -> `HaMark(kind, name, ctx)`; the name from `data.name`, cleaned as in `haapi._text`.
8. The light entity: a finite number 0..200000 -> `LightReading(lux)`, else `LightReading(None)`. `sun.sun` is always watched: `SunReading(attributes.elevation)`.

### 6.3 Calls (`LampDrive`)

`<domain>.turn_on` / `turn_off` with `{"entity_id": id}`; `light.turn_on` with `brightness_pct` for a level. One mailbox per lamp: the newest command
wins, also in the middle of a fade.

- A lamp with the feature 32 (transition): one call with `transition` in seconds. Any other: steps, at least 500 ms apart, at most 40 calls, each at least 1 %;
  a fade to off goes to 1 % and then calls `turn_off`; a fade from off begins at 1 %.
- `HaError` "unreachable": again after 2 s, once; then `Result(ok=False)`. "unsure" and "still running" count as sent. "refused", "no_access": `ok=False`.
- `halt(role)` stops steps that have not been sent; a transition that the lamp makes itself goes on.
- The core waits for the state (7.6 O2). When it does not come within the fade + 10 s, the core sends the command **once** more; after the second time the
  lamp counts as not obeying (`RETRY_MS`).

## 7. Decision rules

Constants are in `roomtypes.py`; settings are written `<like_this>`. "Seen" always means *confirmed* (P1).

### 7.1 Order of every step

Each call of the core: (1) take the input into the memory (7.2 - 7.4, 7.6), (2) if `active` is "show" or "control", Home Assistant is not "lost" and the first states have been
read, go through the table 7.5 once, (3) return the outputs. In "waiting" and "paused" only the memory goes on; on entering "paused" a `Halt` goes out for every lamp with a running
fade. After a pause the rules look at the present; nothing is made up for. "off": the core keeps nothing.

The rules look at states, not at a wish to hold a lamp at some value: **a rule acts only when the lamp is not yet what the rule wants, and nothing
is ever sent again because somebody changed it.** So two controllers never fight.

"Show": no `Command` is made. The core treats its own decision as if it were done (`would`), until the real lamp changes; then the real state counts.
The light a lamp would have given is missing from the measurement; that is the known weakness of "show". A foreign change makes no rest (7.6) there.

### 7.2 Who is there

| # | Memory | Rule |
|---|---|---|
| P1 | seen | A track counts from the moment it has `SIGHT_HITS` (3) detections within 1 s, and with every detection from then on. Less is ignored. "Now" = at most `FRESH_MS` (3 s) ago |
| P2 | watched (W) | True while at least one sensor of the room is "live". `sensors`: any live -> "live"; else all "off" -> "off"; else "fault" ("warming_up", "silent", "offline", "waiting", none) |
| P3 | `unseen` (W) | Watched time since anybody was seen anywhere. Stands still while nobody watches |
| P4 | place of a person | bed if inside a bed area (zone grown by its margin), else desk, else other. Bed wins where they overlap |
| P5 | `departed` | `unseen >= 15 s` and the last sighting was "other". 120 s instead of 15 s while `wish` (P11) runs, until it is known whether he left (`wished`), and in `quiet` without a `sleeper` |
| P6 | `EMPTY` | `unseen >= <empty_min>` minutes, whatever the last place was |
| P7 | settled at the desk / in the bed | Sightings there for 20 s / 180 s with gaps of at most 10 s (a gap in which nobody at all is seen does not count and does not start again). Ends: a track last seen there is seen elsewhere for 5 s and nobody else is there; or nobody there for 5 min while somebody is seen elsewhere; or `departed`; or `EMPTY`. The loss of a still person alone does not end it |
| P8 | `sleeper` | Set when settled in the bed. Ends: a track seen in the bed is then seen more than 30 cm outside every bed for 1 s, and no sighting in a bed for 60 s from there on (watched time); or a hand ON of any lamp (7.6 H3), an alarm excepted; or 4 h watched without a sighting in a bed. Also set without the 180 s: at the end of a `wish` in the dark, last seen in the bed (20 s there, or seen later than 15 s after the switch); at `EMPTY` in the dark or with `need_light`, last seen in the bed after 20 s there; and again within 10 min after a hand ON had ended it, when nothing is lit any more and nobody was seen to leave the bed (`slept`). A lost target and `EMPTY` do not end it |
| P9 | `up` | Set by the exit from the bed of P8 (if `sleeper` or settled in the bed held at that moment). Also set when `sleeper` holds and a new track is seen outside every bed while nobody is seen in one. Ends: somebody seen in the bed and nobody outside; `departed`; `EMPTY`; a hand OFF; an arrival |
| P10 | arrival | The first sighting (P1, or the quick message) after `departed` or `EMPTY`. Stays open 30 s; closed earlier by a rule that used it, a hand action, "not dark" (7.4), or somebody settled at a place. `certain` is False when nobody watched for 15 min or more (restart included) and the room was neither `departed` nor `EMPTY` before; then the first sighting is an arrival too |
| P11 | `wish` | A hand OFF that leaves nothing lit (H4). For 60 s no rule switches anything on. Then `quiet` if it is dark (7.4 True). `wished` goes on until somebody is seen later than 60 s after the switch (he stayed), or `departed` comes (he left): then the holds of the lamps he switched off end |
| P12 | `quiet` | From P11 and P13. Ends: a hand ON; `departed`; `EMPTY` without `sleeper`; `need_light` turns False; settled at the desk for 5 min **and** 05:00 has passed since it was set |
| P13 | going to bed | When `sleeper` becomes True, nothing is lit and it is dark (7.4 True): holds of lamps that are off end and `quiet` is set. So a cornice switched off by hand at bedtime still gives the faint path light at night |
| P14 | `bed_day` | The date on which `sleeper` was last set after 18:00 |
| P15 | `declined_day` | The date on which the standby light was switched off by hand in an empty room |

The quick message (track -1) sets P1, P3, P4, P10 and nothing else; it never starts P7, P8, P9.

### 7.3 Words of the table

- `night`: `<night_from>` <= time < `<night_to>`, over midnight. `out`: somebody seen now, not in a bed. `out60`: nobody seen outside a bed for 60 s (watched).
  `bed_now`: somebody seen now in a bed.
- **lit**: a lamp that is on, except the cornice with kind `standby`. **strongly lit**: also except kind `path`. During a fade the target counts.
  A lamp that is unavailable is not lit.
- `free`: the ceiling is not on and no `wish` runs.
- `dim`: `night`, or `sleeper`, or `bed_now`, or not `certain`.
- `due` (standby light): `<standby>`, 12:00 <= time < `<standby_until>`, `need_light`, no `quiet`, `wish`, `sleeper`, nobody settled in the bed, today is neither
  `bed_day` nor `declined_day`, and ceiling and sconce are off or are switched off in this same step.
- **may act** (each lamp): configured, available, no hold, no rest, not waiting after disobedience. C2, S2, K1 ignore holds and the rest: P6 has ended
  the holds, and `<empty_min>` is watched per lamp.
- **old**: the last change of this lamp is at least `<empty_min>` minutes ago (watched), and no light alarm runs on it (H5).
- `kind`: why a lamp is lit by the app. It is lost with any change that is not the app's.

### 7.4 Dark or not (`roomdark.py`)

| # | Rule |
|---|---|
| L1 | **value** = the last lux of `<light_entity>`, however old it is (the sensor reports only changes). While the standby light is on, what it added is taken off: the reading 30 s after it came on minus the one before, between 0 and T/2. T = `<dark_below_lx>` |
| L2 | Nothing is judged during a fade and for 25 s after the last change of any lamp. The judgement is "unknown" then, and before the first value |
| L3 | **dark** (this moment): value < T -> True, else False; unknown stays unknown and is not dark: an arrival waits (P10), nothing is switched on |
| L4 | **need_light** (lasting; stored). True: an arrival while dark; or value < T for 5 min. False: value >= 1.25 T for 60 s while nothing is lit; or `bright`. Otherwise it stays, `EMPTY` included. Before the first judgement False |
| L5 | **bright**: value above 2.5 T and above baseline + T for 15 min. Baseline = the value 30 s after the last change of a lamp; every change of a lamp starts baseline and time again. It sets `need_light` to False at once |
| L6 | The times of L4 and L5 start again with every unknown judgement |
| L7 | **Fallback to the sun** when: no `<light_entity>`; or no number for 10 min; or the value was 0 all the time for 24 h watched by the app although the sun was above 10 degrees for at least 2 h of it. Back with the first good value above 0 (first case: never). Then dark = elevation < 3; not dark = above 6; between: as before, at the start dark. L2 does not apply. `need_light` as in L4 with "below 3 for 5 min" and "above 6 for 60 s"; `bright` = above 6 for 15 min |
| L8 | No sun either: unknown for ever. Nothing is switched on by the light; the problem `no_sun` says so |

An old value alone is never a fault.

### 7.5 The table

For each lamp the **first** line that applies acts, on one snapshot for all three. Every line means: the lamp *may act*, else the next line is **not** tried
for it (it stays as it is), except C2, S2, K1 as said in 7.3. Nothing applies: nothing happens. That is the answer for every case not listed.

**Nobody watches** (P2 not "live"): only C1 and S1 exist; everything stays as it is.

| Rule | Lamp | When | Then | Fade |
|---|---|---|---|---|
| C1, S1 | cornice, sconce | `sensors` has been "off" (radar switched off, e.g. at night) for 60 min and the lamp has a `kind` | off | 60 s |
| | | a fault, or a shorter time | nothing | |

**Somebody watches:**

| Rule | Lamp | When | Then (`kind`) | Fade |
|---|---|---|---|---|
| K1 | ceiling | `EMPTY`, on, old | off | |
| S2 | sconce | `EMPTY`, on, old | off | |
| C2 | cornice | `EMPTY`, lit, old | `due`: `<standby>` % (standby), else off | 20 s |
| S3 | sconce | `bright`, kind arrival | off | |
| C3 | cornice | `bright`, any kind | off | 60 s |
| S4 | sconce | arrival, `out`, dark, `free`, not `dim`, off, nothing strongly lit | **on** (arrival) | none |
| C4 | cornice | arrival, `out`, dark, `free`, `dim`, nothing lit | `<path>` % (path) | none |
| C5 | cornice | arrival, `out`, dark, `free`, not `dim`, nothing strongly lit, **and** the sconce is not configured or not available | `<bed>` % (soft) | none |
| C6 | cornice | settled at the desk, `need_light`, no `quiet`, `free`, not (`night` and (`sleeper` or `bed_now`)), and the cornice is off or of kind standby, path or soft | `<desk>` % (work) | 20 s; 60 s if `need_light` came after the settling |
| C7 | cornice | `up`, no open arrival, `out`, (`night` or `quiet` or `sleeper`), dark, `free`, nothing lit | `<path>` % (path) | none |
| C8 | cornice | settled in the bed, not at the desk, kind work | `<bed>` % (soft) | 20 s |
| C9 | cornice | kind path, `out60` | off; `<standby>` % (standby) if `EMPTY` and `due` | 20 s |
| C10 | cornice | kind standby, and: `EMPTY` and not `due`; or not `EMPTY` and (`wish`, `quiet`, `sleeper`, settled in the bed, or not `need_light`) | off | 20 s |
| C11 | cornice | `EMPTY`, `due`, off, nothing lit | `<standby>` % (standby) | 20 s |

What follows from it, and is meant so:

- The ceiling is never switched on. The sconce is never switched on at night, with a sleeper, or by C5 to C11.
- A held or resting sconce on arrival: nothing, and the cornice does not stand in for it (C5 needs a sconce that is not there).
- The clock switches nothing while somebody is in the room: 07:00, 23:00 and `<standby_until>` only change what the next event does. A standby light that is on when
  somebody comes stays at its 2 % beside the sconce until one of the lines takes it.
- C6 never lowers; only C8 does. Ceiling off by hand while another lamp is lit: nothing changes.
- A line that has acted no longer applies in the next step. The table was checked with a small model over 7.3 million combinations of its
  conditions (not part of the repository): no lamp gets two commands in a row from one situation, no light under the ceiling light, no lamp touched that the app did not light except in
  `EMPTY`. The model did not contain time; T-SIM (section 8) must.

### 7.6 Who changed a lamp, and what follows

A **change** is a `LampState` that differs from the last one in `on`, or in the level by more than 1 point. Not a change: anything from or to
`available=False` (the state is taken as it is: a lamp that comes back keeps its hold, loses its `kind` if it differs). The first line that applies:

| # | Origin | When |
|---|---|---|
| O1 | (none) | within 120 s after `HaMark("restarted")` was followed by "back", or `resync` directly after "restarted": the state is taken, the `kind` goes if it differs, no hold; in "control" the lamp rests 10 min |
| O2 | `app` | matches a command: the same `on` as its target, or still on during a fade to off; level between start and target +- 2; not later than its fade + 10 s (3 s after a newer command replaced it). During a fade not when it goes more than 5 points against its direction, or is more than 20 points ahead of its time; not with an unused label and more than 8 points beside its time; never with a user who is known not to be the app's (two commands were seen with the app's user). The state opposite to the newest command never matches |
| O3 | `wall` | a "wall" label of this lamp within 1.5 s |
| O4 | `zone_list` | `HaMark("zone_list")` for this lamp within 10 s before |
| O5 | `automation` | `ctx.id` or `ctx.parent` belongs to a "automation" or "script" mark (the last 200); without a mark: `ctx.parent` set and `ctx.user` empty, name unknown |
| O6 | `ha_user` | `ctx.user` set, and not the user that O2 changes carry (the Supervisor's own) |
| O7 | `wave`, `voice`, `alarm`, `panel` | such a label within 1.5 s; `alarm` also: a light alarm began on this lamp at most 70 s ago and the lamp is on |
| O8 | `unknown` | else |

A label may come up to 1.5 s after the change. The change is handled at once as `unknown`; when the label comes, its effects are taken back and done
again for the right origin, and a log line with `fixes` is written. A label without a change within 1.5 s means nothing. A change after a gap
(`resync` without "restarted") goes through the same table; it usually ends at O8.

**By hand** = `wall`, `wave`, `voice`, `panel`, `ha_user`, `unknown`; also `automation` and `zone_list` when the state is the opposite of a command that is
not older than its fade + 10 s (that ends a fight at once). Every change by hand stops a running fade of that lamp (`Halt`).

| # | Change | Effect |
|---|---|---|
| H1 | by hand, any | **hold** on this lamp, `kind` lost. The hold ends: `EMPTY` and the hold is at least `<empty_min>` minutes old; button "Auto"; P11 (left); P13 (bedtime); H6. Exceptions H2, H5, H6, H7 |
| H2 | OFF within 5 s after the app's arrival light (S4, C4, C5) was seen to come on (or was sent, if no state came) | a habit at the switch: no hold, no `wish`, no `quiet`. The arrival is used up |
| H3 | ON, or another level | also ends `sleeper`, `quiet`, `wish`, and an open arrival |
| H4 | OFF, and nothing is lit any more | also starts `wish` (P11), ends `up` |
| H5 | `alarm`, on | hold as by hand and a light alarm is running (at most 60 min): `EMPTY` does not switch this lamp off. `sleeper` and `quiet` stay |
| H6 | `alarm`, off | the alarm was dismissed: the hold of this lamp and the alarm end; no `wish`, no `quiet`. Getting up in the dark then gives C7, because `sleeper` still holds |
| H7 | OFF by hand of a standby light while `EMPTY` | `declined_day` = today; no hold, no `wish` |
| F1 | `automation`, `zone_list`, not by hand | no hold; `kind` lost; in "control" the lamp **rests** 10 min (ends early with `departed` or `EMPTY`); log line and problem "conflict" with the name and the hint to remove the lamp there |

Any other OFF by hand during a light alarm ends the alarm and is a normal hand OFF. "Auto" (`release`): ends the hold, the rest and the wait after
disobedience of this lamp, or of all, and `quiet` and `wish`; it switches nothing by itself.

Disobedience: `Result(ok=False)`, or no matching state after two tries. The `kind` is again that of the light that is really on (part of the way to `work`: `soft`), so the same rule applies after the wait; the lamp waits 1, 5, then always 15 min; the first obeyed
command or any change of the lamp starts at 1 min again. Problem `lamp-<role>`.

### 7.7 Log

One line for each: a command or a would-be command (`switch`, with rule, lux, level), an arrival that did **not** switch the sconce with the reason (`decision`, one
per arrival), a change that is not the app's (`change`, origin and name), `sleeper`, `quiet`, holds beginning or ending, `EMPTY` (`memory`), F1 (`conflict`), a problem that
begins or ends (`problem`). Not logged: steps of a fade, sightings, every new lux value. More than 30 arrivals an hour: one `problem` line; arrivals are never limited.

## 8. Acceptance tests

T-SIM and the numbers T1 to T30 belong to **core** (`tests/room_sim.py`, time made by the test), 31 to 45 to **shell**, 46 to 50 to **page**.

| # | Test |
|---|---|
| T-SIM | 300 made-up days with a seed: people, sleep, lost targets, lamps with delays, presses, alarms, an automation, restarts. In every step: no command for a held lamp except in `EMPTY`; no sconce ON at night or with a sleeper; no ON under the ceiling light; not more than 2 changes of direction of the cornice in 10 min without a new event; `export` -> new object -> the same decisions |
| 1 | Arrival by day in the dark: sconce command within the same call; by the quick message and by frames; one and two detections: none |
| 2 | Arrival 23:00 - 07:00, and by day with a sleeper: cornice 3 %, never the sconce |
| 3 | First sighting in the bed, room dark: nothing; 10 s later outside: C4 or S4 |
| 4 | Arrival 10 s after a lamp went off (unknown light): decided when the 25 s are over, only if still seen |
| 5 | Ceiling on at entry: nothing; ceiling off by hand with the sconce lit: nothing |
| 6 | 20 walks desk - bed - desk: no OFF, only fades |
| 7 | Dusk at the desk: 100 % after 5 min below the threshold, 60 s fade; the desk at 20:00 and past 23:00: nothing |
| 8 | Dead band: 20 -> 24 -> 20 lx for an hour: no switching |
| 9 | Brighter: 15 min above both limits -> off once; the app's own light alone never does it |
| 10 | Desk at 06:15 after a night, alone: 100 %; the same with somebody seen in the bed: at most 3 % |
| 11 | Bed 3 min: 100 -> 30 %; with somebody at the desk: nothing |
| 12 | Nap with a lost target for 20 min, seen again in the bed: nothing switched on. Nap by day in the light: no `quiet`, the desk light at dusk works |
| 13 | Toilet at night: 3 % on getting up, off 60 s later, 3 % on return, off when back in bed |
| 14 | Cornice off by hand at bedtime, up at 03:00: 3 % (P13) |
| 15 | Two people, one leaves: nothing |
| 16 | Hand OFF of the last lamp, staying in the dark: nothing for hours, also at the desk; also after 5 min at the desk the same evening |
| 17 | Hand OFF and out, back after 5 min: sconce on. Hand OFF of the sconce, cornice lit: the sconce stays off until 15 min empty |
| 18 | Habit press: ON by the app, OFF after 2 s, ON by hand: obeyed, no `quiet` |
| 19 | A held lamp: no command by any rule until `EMPTY`; then everything off, hand-lit included |
| 20 | A lamp switched on from the phone in an empty room: off 15 min after that, not earlier |
| 21 | Standby: 2 % after `EMPTY` in the evening dark, replaced on arrival, off at 23:00 if empty, not at 23:00 if somebody is there; not at 06:30; not after going to bed at 21:00; not after H7 |
| 22 | Alarm: fade of 60 s in ten states, all alarm; no command meanwhile; OFF -> no hold, no `quiet`; getting up at 07:30 in the dark -> 3 % |
| 23 | Wave and voice: hold like the wall |
| 24 | A label 1 s after its change: origin and effects corrected |
| 25 | An automation switches the sconce off: no hold, 10 min rest, conflict with its name; opposite within the 10 s after a command: hold |
| 26 | All origins O1 - O8, each with its nearest wrong neighbour |
| 27 | Radar off at night: app lamps off after 1 h, hand-lit ones stay; radar fault: nothing changes; `unseen` stands still |
| 28 | Restart of the app in every state of 7.2; of Home Assistant: 120 s without holds; a lamp unavailable and back |
| 29 | Light: `None`, text, always 0 in daylight -> the sun and back; an old value is no fault; no sun |
| 30 | A lamp that does not obey: two tries, then 1, 5, 15 min, a problem; the others go on |
| 31 | "show": same log as "control" for the same day as long as the lamps are not looked at; **no** request that switches anything reaches the fake Supervisor |
| 32 | "off": no thread, topic, request or file; every older test is green |
| 33 | Pause: `Halt`, no call for an hour; then the present state only |
| 34 | Stream: order of states and events, break, 502, ping timeout, a line over 1 MB, unknown events, half a line, refused -> poll |
| 35 | The Supervisor's token is in no log, answer or exception |
| 36 | Fades with and without the feature 32; a new command in the middle; `halt`; at most 40 calls |
| 37 | A slow or dead lamp does not delay the sconce |
| 38 | A full worker queue: nothing blocks, states are read again |
| 39 | `room.json`: every line of 4.1, strict and tolerant; damaged and newer file; disk full -> 500, the old settings stay |
| 40 | Lamp in a list of a zone: both directions of 4.3, by entity, device and area; a restored backup -> "show"; `Delete map` |
| 41 | `map.json` keeps its bytes through everything here |
| 42 | Routes: token, sizes, bad bodies, conflict, keys = `ROOM_KEYS`, `LIVE_KEYS`, `SETTINGS_KEYS` |
| 43 | MQTT: retained labels and quick messages ignored; two lamps on one topic; a topic of the learner |
| 44 | From frames on the fake broker to the HTTP call of the sconce, end to end, below 100 ms on the test computer; the same with the quick message |
| 45 | `test_room_contract.py`: ports against classes (names and arguments), ownership table, constants in `RULES` = the table 7.5 |
| 46 | Tab "Room": choose lamps and zones, save, reload; 1120 and 390 px, light and dark |
| 47 | A lamp used in lists: the page names the zones and does not offer "Control" |
| 48 | The three modes, "Auto" for one and all lamps, problems and the log with names that contain HTML |
| 49 | Conflict of two pages, lost connection, unsaved changes stay |
| 50 | No map yet, no access, no bed: plain sentences |

At the owner's home, later, and not part of the build: 20 arrivals (at least 19 lit in time), 20 presses per lamp (at least 19 recognised, none of the app's commands taken for a
press), 20 walks desk - bed without a hard switch, one week in "show" before "control".

## 9. Decided here (open points of the specification)

1. **Off and out.** "A lamp changed by hand is left alone until 15 min empty" and "switched off and left: the sconce works again on return" contradict each other.
   Taken: the general rule, except when he really left within the minute after switching the last lamp off (P11).
2. **Bedtime.** A strict hold would take away the path light every night. So a hold of a lamp that is *off* ends when somebody has settled in bed in the dark and nothing is lit (P13); a nap by day changes nothing.
3. `quiet` needs darkness: switching the ceiling off at noon does not keep the desk dark in the evening. It ends at the desk only after a 05:00 has passed; otherwise a film in the dark would end after 5 min.
4. An arrival by day needs that nothing is strongly lit; without a usable sconce the cornice gives 30 % (C5).
5. Night and somebody in bed: the desk does not go to 100 % (C6). By day it does.
6. `sleeper` also makes C7 work outside 23:00 - 07:00; else the alarm at 07:30 would leave the owner in the dark. An alarm does not end `sleeper`.
7. The standby light stays at 2 % beside the sconce; it goes off at bedtime, with `quiet`, and in daylight. "Went to bed that evening" = after 18:00. Not before 12:00. Switched off by hand in the empty room: not again that day.
8. A foreign automation: the lamp rests 10 min instead of being taken back at once.
9. A state opposite to a fresh command is by hand even when an automation did it.
10. A wall label is stronger than Home Assistant's context, which keeps an old context for 5 s; other labels are weaker, because a panel may use the same command topic as Home Assistant.
11. The fallback is the sun, not a clock window. A sensor that says 0 for 24 h with 2 h of sun counts as stuck.
12. Radar off for an hour: only lamps lit by the app go off; a fault changes nothing. The "3 min path light at the door" of the base is gone: without a door sensor there is no approach.
13. After 15 min without observation an arrival is uncertain and gives the faint light only.
14. In "show", foreign changes cause no rest, otherwise the existing zone lists would silence it.
15. The event stream may not pass the Supervisor: polling once a second is the way out.
16. The quick message follows the firmware branch, not the proposed `radar/seen`.
17. Sources: all sensors of the map by default. A flat with several rooms must choose the sensors of this room; there is no room outline in this version.
18. The mode is stored in `room.json` and is not an entity in Home Assistant in this version. The existing switch 'Zone actions' stops this part too.
19. A later door sensor is a further source of `Sight`s; the rules need no change for it.

**Known limits.** A person sitting still outside desk and bed for 15 s is taken as gone; seen again in the dark with nothing lit, the sconce comes on. A press that asks for the same state
as the app's own command cannot be seen. A level set by hand inside a running fade is recognised only after the fade. A time-triggered automation without the event
stream looks like a hand. A second sleeper the radar has lost is forgotten when the first one gets up.

**Not verified** (no contact with Home Assistant, broker or devices): the event stream and `restrict` through the Supervisor; which user the app's calls carry; whether the
three lamps report hand switching, brightness and transitions; the topics of the panel; the exact Tasmota rule for the wall label; all delays after the app.

## 10. Decided at the merge

1. **Dark after the app's own change (L2, L3).** While the light cannot be judged after a change the app itself made, the room still counts as dark when it was dark, or
   light was needed, before the change. A fade plus 25 s can outlast the 30 s an arrival waits; somebody who came back just as the light went off would have
   stood in the dark. After anybody else's change the light is "unknown", as written.
2. **Bedtime (P13)** happens whenever somebody is settled in the bed, nothing is lit and it is dark, not only at the moment `sleeper` begins. Switching the lamp
   off after reading for an hour is going to bed too, and the path light must work afterwards. It sets `sleeper` again when a hand ON had ended it.
3. **Leaving (P11)** also releases the lamps that were switched off by hand within the minute before the last one.
4. After 15 min or more **without a watching sensor** nobody is settled at the desk or in the bed any more.
5. **End of a fade.** Later than 3 s after a finished fade only its target counts as the app's own state (O2).
6. **A lamp that rounds its brightness** obeys when it reported a state on the way and is on or off as ordered.
7. **`room_state.json`**: `core` has more fields than 4.2 lists, its own time `wall` among them. The core makes the ages grow from that; the shell passes `core` on
   as it is, and `saved_ms` is for people who read the file.
8. The shell drops a **retained** quick message before `quick` is called: the source cannot see the flag.
9. **Lists aimed at a device or an area.** What belongs to it is known only from the catalogue of Home Assistant. Until that has been read, "control" only shows
   (`lists_unknown`); it is asked for every 30 s. Without such a list nothing waits.
10. `LampView` has the key `resting`: left alone for a while after an automation or a restart, or because it did not obey. The page then offers *Give back to auto*.
11. The entities of `api/catalog` carry `device_class` when Home Assistant says it; the page offers illuminance sensors first.
12. In the app's own log (level info) are commands, conflicts and problems. Who came, sleeps or pressed something is on the page only.
13. Kept, although it can feel slow: after a night the desk goes to full light only after 5 min at the desk, and not before 05:00 (P12). A lamp switched on by hand ends that at
    once.
14. Test numbers 46 (dark): the page has a light theme only; the test checks that it stays readable when the device asks for dark.

15. **A fade that is cut off** (failure, pause, lamp unavailable, restart of the app or of Home Assistant). The core keeps what was lit before and where the command leads
    (`way`, also in `room_state.json`). A lamp found between the two was changed by nobody else: no rest, no hold, and the rules decide again. A lamp that becomes unavailable
    gets a `Halt`.
16. **A step under way when somebody switches off.** For 1 s after a hand change in a fade, one further step in its direction, at most 6 points on and without a label or
    another user, is the app's own; if the lamp was off, one OFF is sent again and the hold stays. Anything else is the hand.
17. The app's own user is learned only from states that reach the target of a command.
18. **A lamp that makes the fade itself** may tell the target first and then its real levels. When the target came before any level on the way, every level between the start
    and the target is the app's until 3 s after the fade; no direction or lead is judged. An OFF told so early in a fade to off is therefore not taken for a hand; steps not sent yet are halted all the same.
19. **A `Halt` also for a lamp whose command is done**, at every change by somebody else and when the core gives up: the drive may still wait for its second try. When `active`
    leaves "control", the shell halts every lamp, whatever the core says.
20. **Off, and Only show after Control, need no disk.** When `room.json` cannot be written they are in force all the same, the answer is 200 with the warning `not_stored`, and the
    problem `unsaved` stays until a save works; a restart brings the old mode back. Every other change is refused with a 500 as written.
21. **A lamp that cannot be as faint as the path or the standby light**: told twice, gone down, and still at the same level of at most 25 %: that is its faint light.

`tests/test_room_evening.py` runs a whole evening through the real wiring: frames on the fake broker, a made-up Home Assistant, the page's routes.

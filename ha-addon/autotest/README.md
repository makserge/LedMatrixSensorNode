# Autotest of the Radar Zone Learner on a Home Assistant instance

An automated suite for the Home Assistant side of the add-on, started with ONE command. It lives outside the add-on package
(`ha-addon/radar_zone_learner` is not touched) and needs only Python 3.12 and `paho-mqtt` (`python -m pip install paho-mqtt`) on
the PC that runs it. The learning over days is tested by the replay suite (`ha-addon/radar_zone_learner/replay`); this suite
tests the running app: its status, its counters and, with a simulated node, the zone entities.

A real radar cannot be simulated, so what the radar physics does to a still person stays a manual job (see the last section).

## Files

| File | What it does |
|---|---|
| `common.py` | MQTT helper (paho; env vars), the add-on's own topic names (`build_topics_p7`), retained-topic reader, `Report` (PASS/FAIL/SKIP/WARN/INFO, text and JSON, exit codes) |
| `live_check.py` | READ-ONLY checks of the running app over MQTT (nothing is published) |
| `sim_node.py` | a simulated LED matrix node: node topics and radar frames in the real format, real time |
| `scenarios.py` | the scripted persons (sit, walk through, walk past, leave, vanish, ghost, reboot, mark series) with the expected outcome as data |
| `sim_test.py` | the ACTIVE test: the simulated node drives the app, the zone entity is measured |
| `run_all.py` | the one command: unit tests, replay smoke profile, live check, optional active test; writes the report |
| `inproc.py` | the add-on's real service in this process behind a fake broker (for `--dry-run` and the unit tests) |
| `tests/` | unit tests of all of the above, no broker needed |

## The three commands

Set the connection in your own shell, never in a file. PowerShell:

```powershell
$env:RZL_MQTT_HOST = "192.168.8.100"      # the broker of the test Home Assistant
$env:RZL_MQTT_PORT = "1883"               # optional, 1883 is the default
$env:RZL_MQTT_USER = "..."
$env:RZL_MQTT_PASSWORD = "..."
```

bash: `export RZL_MQTT_HOST=... RZL_MQTT_PORT=1883 RZL_MQTT_USER=... RZL_MQTT_PASSWORD=...` (type the password at the prompt with
`read -s RZL_MQTT_PASSWORD; export RZL_MQTT_PASSWORD` so it stays out of the shell history). The password is never printed,
logged or written by these scripts. TLS is not used.

Then, from `ha-addon/autotest`:

1. **Read-only check of the running app** (about 70 s, changes nothing):

   ```
   python live_check.py
   ```

2. **Full automated run** (unit tests, replay smoke profile, live check; add `--linux` for the unit tests in WSL as well):

   ```
   python run_all.py --linux
   ```

3. **Active simulated run** (needs the one-time prefix change below; takes about 25 minutes):

   ```
   python run_all.py --active
   ```

   or only the active test: `python sim_test.py`.

Exit codes: `0` nothing failed, `1` at least one check failed, `2` could not run (no `RZL_MQTT_HOST`, broker refused, the app is
not on the sim prefix). Reports go to `autotest/out/` (ignored by git): `run_report_<UTC stamp>.txt` and `.json`,
`live_check_*`, `sim_test_*`, `unit_*.log`, `replay_*`.

## The one-time, reversible prefix change (active test only)

The active test must talk to a SIMULATED node and never to the real one. In Home Assistant:

1. Settings > Apps > Radar Zone Learner > Configuration: set `node_prefix` to `led_matrix_node_sim`. Save and restart the app.
2. Run `python run_all.py --active`.
3. Afterwards set `node_prefix` back to `led_matrix_node` and restart the app.

While the prefix is the sim one the app sees no real frames: the real node and its automations are not affected (the app only
reads the node's topics), but the app's learning for that time comes from the simulation. Use the test Home Assistant, not the
production one: the simulated stays and tracks go into the app's learning data (a nightly run would see them); `Forget all learned
data` on the test instance removes them.

The script proves the prefix before it presses anything: it drops the simulated node's status to `offline` and expects the app's
state to leave `learning` (it would not, if the app still listened to the real node), brings the node back and expects the app to
report the simulated boot id. It also refuses when the app reports the boot id of the real node's frames. If no real frames can be
seen (the real node is off, e.g. in its night window) the proof still runs, but you must add `--i-switched-the-prefix` to say you
changed the option. The script never publishes under `led_matrix_node`.

## What is checked

### live_check.py (read-only)

App status topic `online`; learner state `learning` while the node is online; version equals the repo's `APP_VERSION` (or
`--expect-version`); `observing` and `node_online` true; `rss_mb` < 60; `cpu_pct_1h` < 5; `core_errors`, `nightly_errors`,
`p7_shell_errors`, `zone_shell_errors`, `tuning_write_errors`, `queue_dropped` and `ingest.parse_errors`, `bad_seq`, `bad_time` all 0;
zone, review and reconnect counts are shown. An attribute that does not exist is a SKIP, never a FAIL.

`frames_lost` and `seq_gaps` are judged as DELTAS over `--window` seconds (default 60). The app publishes its attributes when its
state changes and at least every 5 minutes, so a short window usually holds no second publish. The check therefore also reads the
node's frames topic itself and compares every batch's `s` with the end of the previous batch (same boot id): that is the number of
lost frames the link shows right now. If the app did publish twice in the window its own counters are compared; a long-lived absolute
value alone (the 553 and 5 of the report) only warns. For the app's own delta use `--window 330`.

### sim_test.py (active)

One run, about 25 minutes of real time. The thresholds are in the table `THRESHOLDS` at the top of the script; each line of the
report carries the measured value next to its limit.

| Step | What happens | Pass when |
|---|---|---|
| precondition | app online; prefix proof (above) | proof succeeds |
| V2 | press with nobody in the room | `last_mark` is `failed`, `no_stay` |
| V1 | a simulated person sits 26 s, press | `ok`; creates the test zone |
| V3 | the radar loses the person (detections stop), press 20 s later | `ok` (a pending stay inside `mark_grace_s`) |
| V3b | the person walks out, press 20 s later | measured only (the stay is then committed, not pending) |
| V4 | detections stop, press 90 s later | `failed`, `no_stay` |
| V5 | two presses 4 s apart | first `ok`, second `failed` `too_soon` |
| Z1 | walk in, sit 45 s, perfect detection | zone ON within 4 s; no OFF while seated |
| Z2 | sit 90 s, intermittent detection (runs of detection and gaps, jitter, outliers: the field report) | zone ON within 8 s; **flicker count** (OFF periods while seated, longest OFF, share ON) reported; limit 0: expected to FAIL while the defect exists |
| Z3 | sit, walk out | OFF within clear delay + 10.9 s |
| Z3b | sit, vanish inside the zone | OFF between clear delay - 2 s and + 6 s |
| Z3c | sit, the radar stops detecting but the person stays | time ON measured |
| Z4, Z5, Z6 | walk through; walk past at 1.3 m (stays OFF); at 0.6 m (measured) | as listed |
| Z7 | a static ghost (fixed detection, 1 cm jitter), a press while it is shown | zone stays OFF; the press must be refused (`no_stay`) |
| Z8 | node reboot: will `offline`, new boot id, seq restarted, warm-up | zone unavailable within 15 s, available again within 40 s of the return, no enter/leave event |
| end | error counters of the app | all 0 |
| cleanup | zones this run created are removed with the add-on's own command (`radar_zones/review/answer`, `{"op":"advanced","item":"adv:remove:<zid>"}`); the sim node's retained topics are emptied | removal confirmed |

What the test changes on the app, all of it undone at the end: one or more zones created by the presses (removed again), the clear
delay of the test zone (set to 15 s so the leave is measurable; the zone is removed), and the sim prefix's retained topics.
A zone that existed before the run is never removed or changed. If the first press finds the review's bed item selected, the zone
is named `Bed` and that review item closes; removing the zone brings the item back. If the Advanced list is not available yet (the
app has had fewer than `review_min_nights` nights) the removal is not possible: the report says WARN and names the zone to remove
by hand.

Offline, the same test runs against the add-on's real service in this process: `python sim_test.py --dry-run` (virtual time, a few
seconds, no broker).

## Reading the report

Each line is `STATUS  name  = measured value (limit ...)  - detail`. `PASS`/`FAIL` are verdicts, `WARN` needs a look, `SKIP` could
not be judged (the reason is in the line), `INFO` is a measurement without a verdict. The JSON has the same lines plus the
thresholds. In `run_report_*.txt` the lines of the sub-runs carry the prefixes `live_check:` and `sim_test:`; unit test failures
list the failing test names, and the full log is `unit_*.log`.

## Offline validation of the suite itself

```
python -I -B -m unittest discover -s ha-addon/autotest/tests -t ha-addon/autotest
```

Runs without a broker or paho: every simulated payload goes through the add-on's `parse_frames` and through the real `Learner`
and shell service (fake broker), the Mark results and zone entity states are asserted, `live_check` and `sim_test` run end to end
in process, and `MqttBus` runs against a small fake of paho and its broker. On Linux use `python3`.

## Everyday quality (0.7.3)

The test that needs no hand task: see `../TEST_EVERYDAY.md`. `python live_check.py --quality` (or `--quality-only`, a few seconds, no window)
adds a WARN-only section: the app's `zone_quality_yesterday` / `zone_quality_today` against `thresholds.py` (the same table
`radar_zone_learner/replay/daily_report.py` uses), `daily_exports` rising from run to run (the last count is kept in `out/quality_state.json`;
WARN when older than 36 h) and `daily_export_refused` = 0. A missing attribute is a SKIP. `daily_check.ps1` / `.cmd` run it together with the
daily report and write one text file (the Task Scheduler line is in the header; nothing is registered).

## What remains manual

* **The radar itself.** Whether the LD2454 reports a still person, how long it drops her, what a real reflection looks like: the
  simulation uses a model of the field report, not the radar. For that, switch the Debug capture on, reproduce the situation and
  use `Export debug data` (see the add-on's README and `TEST_INSTRUCTION.md`), then analyse with `replay/analyze_capture.py`.
* **Learning over days** (nightly runs, suggestions, merge, retire): the replay suite on the PC.
* **Home Assistant behaviour** that MQTT cannot show: the recorder, the logbook, a blueprint's notification, the review push.
* The prefix change in the add-on's configuration and its restoration.

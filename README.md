# Led Matrix Node

A custom build based on a "LED Music Spectrum Rhythm Lights Voice Sensor 1624 RGB Atmosphere Level Indicator with Clock Display" panel driven by a Seeed XIAO ESP32-S3 Plus. It shows the time, ambient CO₂/temperature, a live audio spectrum analyzer, scrolling alert messages, or MQTT-pushed pixel-art icons; tracks room presence and people via mmWave radar; and is fully controllable and observable over MQTT (with Home Assistant auto-discovery).

The Home Assistant app that turns the radar data into zones (a desk, a sofa, a bed) for lights is in [`ha-addon/radar_zone_learner`](ha-addon/radar_zone_learner/README.md); its README starts with a one-page guide.

---

## Architecture

The firmware is split into FreeRTOS tasks, each pinned to a core. They share state through global objects, each guarded in its own way: the CO₂, temperature/humidity and light readings are atomics (`SensorReading`, `sensor_reading.h`) in global sensor objects, the LD2454 targets sit behind a spinlock and the LD2412 presence is a single `bool`, the view, message, icon and beeper requests sit behind `DisplayManager`'s spinlock, the spectrum levels behind the analyzer's spinlocks, the clock text goes through a queue, and the I²C bus is guarded by a mutex (below).

| Task (name in panics and task lists) | Core | Priority | Stack (bytes) | Runs every | Responsibility |
|---|---|---|---|---|---|
| `MatrixEngine` (`LedMatrix::displayTaskEngine`) | 1 | 5 | 4096 | frame (5 ms) | Bit-bangs the panel's HUB75-style interface from double-buffered R/G/B column data. It busy-waits each column's full 180 µs window (lit part and dark remainder alike, so its CPU use does not depend on brightness) and sleeps one tick per frame: about 4.5 ms of every 5 ms, roughly 90% of core 1 |
| `Ballistics` | 1 | 3 | 3072 | 10 ms | Automatic gain, peak model (hold, gravity), bar rows and sleep fade of the spectrum |
| `DisplayTask` | 1 | 1 | 4096 | 33 ms (10 ms in spectrum, 50 ms panel off / WiFi down, 200 ms during OTA) | Renders the views; view state machine, CO₂ alarm logic, the beeper (alarm and MQTT beeps), button input (rev2: the GPIO8 ladder), OTA screen |
| `NtpClockTask` | 1 | 1 | 3072 | 500 ms | Keeps wall-clock time via NTP, pushes the formatted clock text through a queue |
| `MqttTask` | 1 | 1 | 8192 (rev2: 10240) | 40 ms | Connects/reconnects to the broker, publishes sensor + radar data, dispatches incoming commands |
| `AudioViewSwitch` | 1 | 1 | 4096 | 10 ms | Spectrum auto-entry/return |
| Arduino `loopTask` | 1 | 1 | 8192 | 5 ms | Runs `setup()`, then `loop()`: the web UI / OTA server (`webUi.loop()`) and WiFi link supervision |
| `StreamIngest` | 0 | 4 | 8192 | 1 ms tick | Fetches and parses the WAV audio stream and runs both FFTs (their callbacks run inside its writes to the FFTs: smoothing and the band values of the spectrum are computed there) |
| `CO2Task`, `TempHumTask`, `LightTask`, `LD2412Task`, `LD2454Task` | 0 | 1 | 4096 each | 30 s (5 s without a value), 15 s, 2 s, 500 ms, 50 ms | Poll their respective sensors |
| `RadarPower` (board revision 2 only) | 0 | 1 | 4096 | 1 s tick (5-100 ms steps while switching; woken early by commands) | Owns GPIO9, the radar power switch, and the night schedule: the park handshake with `LD2454Task`, the minimum ON / OFF times and the throttle, the offline failsafe, the `radar` NVS settings. It never publishes: `MqttTask` reads the `RadarStatus` snapshot it keeps |

Priorities and stack sizes are the `*_TASK_PRIORITY` / `*_TASK_STACK_SIZE` constants in `constants.h` (the Arduino core sets `loopTask`'s). The other tasks on core 1 only run while `MatrixEngine` sleeps between frames, roughly 0.5 ms of every 5 ms. ESP-IDF's own WiFi, TCP/IP and `esp_timer` tasks run on core 0, above all of these. `setup()` starts `DisplayTask` (which starts `MatrixEngine`) first, then blocks in the WiFi setup (the captive portal can take up to 180 s), and only then creates the audio, sensor, clock and MQTT tasks. On board revision 2 (see [Build variants](#build-variants)) `setup()` drives GPIO9 first thing after `Serial.begin()` (`radarPowerEarlyInit()`), and the radar tasks (`RadarPower`, `LD2412Task`, `LD2454Task`) start before the WiFi setup, because `LD2454Task` must answer the park requests of `RadarPower` while the captive portal blocks.

I²C sensors (SCD4x CO₂, HTU21D temp/humidity, BH1750 light) share the bus behind a single `i2cMutex` (`i2c_mutex.h`) — every I²C transaction, including `begin()` calls, must be wrapped in `xSemaphoreTake`/`Give`.

Rendering follows a **Command Pattern**: each screen lives in its own `src/screen_*.cpp` file (`screen_clock`, `screen_temp`, `screen_co2`, `screen_spectrum`, `screen_alert`, `screen_icon`), all declared through one `screen_renderers.h` registry and dispatched from a single `switch` in `displayTask`. The OTA screen (a static "OTA") is drawn by `displayTask` itself before that switch; `screen_ota.cpp`'s percentage/progress-bar renderer (`renderOtaProgressView`) is not called anywhere.

**OTA pausing** is centralized in `task_registry.h`/`.cpp`: every sensor, clock, MQTT and audio task calls `waitWhileOtaPaused()` at a safe point of its loop, so that whole layer parks as a unit during an update (see [WiFi & OTA](#wifi--ota)). `DisplayTask` switches to its OTA screen instead, and `MatrixEngine` keeps scanning.

---

## Hardware / Pinout

Board: Seeed XIAO ESP32-S3 Plus (Arduino-style `Dx` pin aliases used for most GPIO), driving the 1624 RGB Atmosphere Level Indicator panel's HUB75-style interface.

| Function | Pin(s) |
|---|---|
| Panel RGB data | `R1`=42, `G1`=D3, `B1`=10 |
| Panel clock/latch/enable | `CLK`=D4, `LAT`=D6, `OE`=D5 |
| Panel address (column within a chip-select group of 8) | `A`=D0, `B`=38, `C`=39 |
| Panel chip-selects | `L_EN`=40, `M_EN`=41, `R_EN`=D2 |
| I²C bus (CO₂/temp/light sensors) | `SDA`=12, `SCL`=7 |
| Beeper | 13 |
| Mode button (current board) | D9 (`INPUT_PULLUP`) |
| Power toggle button (current board) | D10 (`INPUT_PULLUP`) |
| Both buttons (rev2) | D9 = GPIO8, one ADC input (ADC1) reading a resistor ladder, no `INPUT_PULLUP`: idle about 3.3 V (R1 pull-up), mode button 0 V (both buttons pressed also read 0 V), power / LED-off button about 1.65 V (through R8, 10 k) |
| Radar power enable (rev2) | D10 = GPIO9, output: drives Q2 -> Q1 (AO3401A), which switches RADAR_5V for both radars; HIGH = radars on; R7 (100 k) keeps them on while the pin is not driven (reset, bootloader) |
| LD2412 presence (digital) | D1 (`INPUT_PULLDOWN`: high = someone present; an unplugged radar reads as nobody) |
| LD2454 UART (Serial1) | `RX`=11, `TX`=D7 @ 256000 baud |
| LD2454 power (current board) | VBUS (5 V) — the LD2454 manual specifies DC 5 V, >200 mA |
| LD2454 / LD2412 power (rev2) | RADAR_5V, switched by GPIO9 (not VBUS) |

The radar header's pin order is not the LD2454's J1 order (1 `5V`, 2 `G`, 3 `T`, 4 `R`), so the cable is **not** 1:1: header 1 (VBUS) → J1-1, header 4 (GND) → J1-2, header 3 (`RADAR_T`, to GPIO11) → J1-3, header 2 (`RADAR_R`, from D7) → J1-4. The schematic (`schematics/`) carries the same note; its PDF render predates these changes, so re-plot it from KiCad.

The panel is driven by a **hand-rolled HUB75-style engine** (`led_matrix.cpp`/`.h`): it bit-bangs GPIO registers directly, splits the 24-column panel across 3 chip-select groups of 8, and controls brightness with on-time PWM within a fixed 180µs column window. Each pixel has one bit per color channel, so the panel shows **8 colors** (black, red, green, blue, yellow, cyan, magenta, white): every RGB color the firmware is given (clock color, icons, messages) is reduced by switching a channel on when it is above 127 (`LedMatrix::color565`), so `FF8800` shows as yellow and `7F7F7F` as black. The shift loop's set/clear masks for `R1`/`G1`/`B1`/`CLK` are computed at compile time from `pins.h` (each pin in its own register bank, GPIO 0–31 or 32–48), so moving one of those pins in `pins.h` is enough. Text is rendered with a hand-authored 4×14 PROGMEM font (`font_4x14.h`) covering `0–9`, `A–Z` (lower case is drawn as upper case), `:`, `.`, `-`, `!`, `?`, `/`, `%`, `+`, `,`, `'`, and a degree glyph mapped to `*` in source strings. Any other character is drawn as a small solid block, never dropped, so `-5` can't turn into `5` and a text keeps its width.

---

## Configuration

Copy `secrets.example.h` to `secrets.h` and fill in your own values (git-ignored):

```cpp
static const char* const MQTT_HOST = "192.168.x.x";
static const char* const MQTT_USER = "your_mqtt_user";
static const char* const MQTT_PASS = "your_mqtt_password";
static const char* const AUDIO_STREAM_URL = "http://192.168.x.x:8000/stream.wav";
static const char* const WIFI_BACKUP_SSID = "backup-network";
static const char* const WIFI_BACKUP_PASS = "backup-password";
```

`WIFI_BACKUP_SSID`/`PASS` are optional — leave blank to disable the fallback network.

`AUDIO_STREAM_URL` must be a plain `http://host[:port]/path` URL serving a live **WAV stream of 16-bit PCM** (see [Audio Spectrum Analyzer](#audio-spectrum-analyzer) for the exact requirements).

### Build variants

- `pio run` (and `pio run -t upload`) builds only the **current board**: `platformio.ini` sets `default_envs = seeed_xiao_esp32s3`. On this board GPIO9 (D10) is the power / LED-off button and the firmware has no radar switch, no radar entities and no night schedule.
- `pio run -e seeed_xiao_esp32s3_rev2` builds the **board revision 2** firmware (`-D BOARD_REV2`): GPIO9 drives the radar power switch, both buttons are read as a ladder on GPIO8, and the night schedule and the manual radar control exist (the sections below mark these *rev2*). **Never flash the rev2 image to the current board**: GPIO9 is a button there and would be driven as an output. A rev2 image shows `"board":"rev2"` on the web page's status (`GET /api/ota/status`), and its boot log starts with a `[BOARD] BOARD_REV2 firmware ...` line.
- Every rev2 line of code is inside `#ifdef BOARD_REV2`; the rev2 constants are in `include/radar_constants.h` (not `constants.h`).

### Library dependencies

`WiFiManager`, `PubSubClient` (2.8.0 with two fixes, kept in `lib/PubSubClient`: a read that times out in the middle of a packet closes the connection, and a topic length past the received bytes is not parsed; `make -C test/host mqtt` tests both), `ArduinoJson`, `Preferences`, `SensirionI2cScd4x`, `HTU21D`, `BH1750`, and `AudioTools` (with `AudioRealFFT`). The spectrum's signal processing (`spectrum_dsp.*`) needs no library. The web UI / OTA uses the core's synchronous `WebServer` and `Update` (no extra library). The LD2454 radar driver is built in (`ld2454_sensor.cpp`) — no external library.

---

## Display & View Management

- **Views:** `VIEW_TIME`, `VIEW_TEMP_DATA`, `VIEW_CO2`, `VIEW_SPECTRUM`, `VIEW_CUSTOM_MSG`, `VIEW_CUSTOM_ICON`.
- **Persistence:** the clock color and the spectrum *manual override* (see *View arbitration*) are stored in NVS (`Preferences`, namespace `"display"`) and restored on boot. The view itself is not: the node always boots to the clock, temp/CO₂ are 5s peeks, and spectrum comes up by itself when audio plays (unless the override is set). A deliberate choice via `selectView()` (button/MQTT `display/mode`) writes NVS only when it changes the override; transient views (custom message, icon, CO₂ popup) never do.
- **Auto-return:** temp/CO₂ auto-return after `DISPLAY_AUTO_RETURN_DELAY_MS` (5s). Icons end after `ICON_DISPLAY_DURATION_MS` (15s), scrolling messages after their whole passes (below).
- **Scrolling messages** move 1 px every `MSG_SCROLL_STEP_MS` (154ms), timed from the previous step so slow frames don't stretch the scroll; a pass takes (25 + 5 × characters) steps, e.g. 16.9s for `PACKAGE DELIVERED`. A message runs as many **whole passes** as come closest to its duration (`MQTT_MSG_DURATION_MS`, 15s; the IP address: `WIFI_IP_DISPLAY_DURATION_MS`, 15s), at least one, so even a 31-character text is shown to its end, and at most `MSG_MAX_SCROLL_PASSES` (3): `HI` runs 3 passes (16.2s), `DOOR OPEN` one (10.8s). A backstop `MSG_EXPIRY_MARGIN_MS` (2s) after the last pass is due ends a message that couldn't scroll (panel off, WiFi down). A new message starts from the right edge with all of its passes, also when it replaces one that is still scrolling. An empty message is ignored rather than blanking the panel.
- **View arbitration:**
  - Spectrum's automatic entry **cannot interrupt** an active custom message, icon or CO₂ popup: it waits and switches to spectrum once the overlay has ended (if audio is still active). View changes go through a compare-and-set (`DisplayManager::trySetView()`), so a message or icon arriving at the same moment is never overwritten by spectrum's entry or return.
  - As soon as audio is no longer active (see *Activity and sleep* under [Audio Spectrum Analyzer](#audio-spectrum-analyzer)), spectrum returns to the clock, but not before it has been on screen for `MIN_SPECTRUM_DISPLAY_MS` (5s) since it was entered; if someone is present (LD2412/LD2454) it stays until audio has been inactive for `SPECTRUM_PRESENCE_OVERRIDE_MS` (5s). Transient views (temp/CO₂/message/icon) are never the return target.
  - Selecting spectrum manually (button or MQTT `display/mode spectrum`) shows it for at least `MIN_SPECTRUM_DISPLAY_MS` from the selection; with no audio it then falls back to the clock like an automatic entry, and it re-enables automatic entry.
  - Once the user manually switches to a view other than spectrum (button or MQTT `display/mode`, temp/CO₂ included), spectrum's automatic re-entry is **suppressed** until the user manually selects spectrum again — audio staying active no longer yanks the display back. This override is persisted, so it survives a reboot.
  - Custom messages and MQTT-pushed icons **restore the view that was active before they interrupted it** (including spectrum) once they expire, rather than always falling back to the clock — the same pattern the CO₂ alarm popup already used. The exception is a temp/CO₂ peek or the CO₂ popup: its time is up by then, so the message or icon hands back to the clock instead (spectrum re-enters by itself if audio is active). A message or icon that the CO₂ popup interrupts is replayed from the start (with its full duration) after the popup. Manually cycling to temp/CO₂ via the button still auto-returns to the clock after 5s, unchanged — that's deliberate browsing, not an interruption.
- **Buttons:** mode button cycles `TIME → TEMP → CO2 → SPECTRUM`; power button blanks/wakes the panel without stopping any background task. Each press acts **once**, as soon as a poll (every 10–50ms) sees it; holding a button does not repeat, and it is re-armed only after reading released for `BUTTON_DEBOUNCE_MS` (30ms), so contact bounce can't fire it twice. A button held while the node boots acts only after it has been let go and pressed again. On rev2 both buttons share one ADC pin (GPIO8, see [Hardware / Pinout](#hardware--pinout)): a press is decoded from the voltage (`LADDER_*` bands, confirmed by a second read 3ms later), the mode button wins when both are held, and a press is acted on once as before.
- **Timers** (view auto-return, message/icon duration, CO₂ popup length and interval) are kept as start time + length and compared as elapsed time, so they stay correct across the 49.7-day `millis()` rollover.
- **Persistent clock color:** MQTT-settable, survives reboots (see [MQTT Topics](#mqtt-topics)). It is shown in the nearest of the panel's 8 colors (see [Hardware / Pinout](#hardware--pinout)).
- **No artificial startup delay** — `displayTask` initializes the matrix immediately rather than waiting a fixed period before starting.

## RLE Icon Display

Pixel-art icons can be pushed to the panel over MQTT as a compact run-length-encoded binary payload:

**Topic:** `led_matrix_node/display/icon`
**Payload:** repeating runs — `[runLength, r, g, b]`, one byte each — covering up to 384 pixels (24×16) in row-major order. Colors are quantized to the panel's native 3-bit palette (each channel thresholds at >127). Pixels the runs don't cover are black (never left over from the previous icon); a payload whose runs cover more than 384 pixels, or none, is rejected. The icon is decoded into a separate buffer and swapped in whole, together with the view switch, so no frame mixes the old and new icon.

Two payload formats are accepted, auto-detected:

- **ASCII hex string** (recommended — plain text, works from MQTT Explorer's payload box or Home Assistant's `mqtt.publish` service with no binary handling needed):
  ```
  C0000000C0FFFFFF
  ```
  (top half of the panel black, bottom half white — 192 black pixels + 192 white pixels = 384 total)

  ```yaml
  # Home Assistant automation action
  action: mqtt.publish
  data:
    topic: led_matrix_node/display/icon
    payload: "C0000000C0FFFFFF"
  ```

  Whitespace anywhere in the hex text is ignored, so the final newline that `mosquitto_pub -f icon.txt` or a YAML block scalar adds, or a line-wrapped string, still works. The payload counts as hex when it holds nothing but hex digits and whitespace; the digit count must be a multiple of 8 (4 bytes per run).

- **Raw binary** is also accepted (auto-detected) for programmatic publishing, but the hex-string format above is recommended for all use cases — it works identically from a script, MQTT Explorer, or Home Assistant with no extra encoding step.

An empty payload (e.g. clearing a retained icon) is ignored. A payload of plain text with a non-hex character in it is rejected rather than drawn as raw bytes (it could only come out black). Every rejection is logged on the serial console with its reason (`[ICON] rejected: …`).

The icon is kept in RAM on the node and **redrawn every frame** while `VIEW_CUSTOM_ICON` is active (it is not stored across reboots, and is protected from spectrum's automatic re-entry the same way custom messages are — spectrum waits until the icon has ended). After `ICON_DISPLAY_DURATION_MS` (15s) the panel returns to the view the icon interrupted (see *View arbitration*).

> ⚠️ **If using raw binary instead of the hex format above:** `mosquitto_pub -m "\xc0\x00..."` does **not** interpret `\xNN` as byte escapes — it sends those characters literally as ASCII text. Don't pipe binary into `mosquitto_pub -l` either: it sends one message per line and measures each line with `strlen()`, so the message ends at the first `0x00` byte, which nearly every icon has (black is `000000`). The node then gets only the bytes before it (usually just one) and rejects the payload, or draws a fragment. Send all of stdin as one message with `-s`, or a file with `-f icon.bin`:
>
> ```bash
> printf '\300\000\000\000\300\377\377\377' | mosquitto_pub -t led_matrix_node/display/icon -s
> ```
>
> (Octal escapes work in every `printf`; `\xNN` needs bash's or GNU coreutils' `printf`, dash — `/bin/sh` on Debian/Ubuntu — doesn't know it.) This is exactly the trap the hex-string format above avoids — prefer it unless you have a specific reason to send raw binary.

### Example icons

Two ready-to-use icons for a washing-machine status use case — publish either directly to `led_matrix_node/display/icon`.

**Washing in progress:**
```
.....#############......
.....#...........#......
.....#...........#......
.....#...........#......
.....#...........#......
.....#############......
.....#...........#......
.....#.....#.....#......
.....#....#.#....#......
.....#...#...#...#......
.....#..#.....#..#......
.....#...#GGG#...#......
.....#....#G#....#......
.....#.....#.....#......
.....#...........#......
.....#############......
```
```
050000000D00FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000D00FF000B0000000100FF000B0000000100FF000B0000000100FF00050000000100FF00050000000100FF000B0000000100FF00040000000100FF00010000000100FF00040000000100FF000B0000000100FF00030000000100FF00030000000100FF00030000000100FF000B0000000100FF00020000000100FF00050000000100FF00020000000100FF000B0000000100FF00030000000100FF00030000FF0100FF00030000000100FF000B0000000100FF00040000000100FF00010000FF0100FF00040000000100FF000B0000000100FF00050000000100FF00050000000100FF000B0000000100FF000B0000000100FF000B0000000D00FF0006000000
```

**Washing complete** (same machine, shifted left with a checkmark badge alongside):
```
.#############..........
.#...........#..........
.#...........#..........
.#...........#..........
.#...........#........##
.#############.......##.
.#...........#.......##.
.#.....#.....#......##..
.#....#.#....#......##..
.#...#...#...#..#..##...
.#..#.....#..#..##.##...
.#...#GGG#...#...###....
.#....#G#....#...###....
.#.....#.....#....#.....
.#...........#..........
.#############..........
```
```
010000000D00FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF000B0000000100FF00080000000200FF00010000000D00FF00070000000200FF00020000000100FF000B0000000100FF00070000000200FF00020000000100FF00050000000100FF00050000000100FF00060000000200FF00030000000100FF00040000000100FF00010000000100FF00040000000100FF00060000000200FF00030000000100FF00030000000100FF00030000000100FF00030000000100FF00020000000100FF00020000000200FF00040000000100FF00020000000100FF00050000000100FF00020000000100FF00020000000200FF00010000000200FF00040000000100FF00030000000100FF00030000FF0100FF00030000000100FF00030000000300FF00050000000100FF00040000000100FF00010000FF0100FF00040000000100FF00030000000300FF00050000000100FF00050000000100FF00050000000100FF00040000000100FF00060000000100FF000B0000000100FF000B0000000D00FF000A000000
```

(`#`=green outline, `G`=blue door accent — `.` renders as black/off)

## NTP Clock

Syncs via `configTzTime` against `pool.ntp.org` (`TIME_ZONE`: CET/CEST). Shows 24-hour time without a leading zero, `H:MM` before 10:00 and `HH:MM` from 10:00, with the colon blinking once a second; shows `SYNC` until the first successful fix. The local time is read without waiting (`readLocalTime()` in `ntp_clock.cpp`): the core's `getLocalTime()` polls for up to 5s while the time is unset, which used to freeze the display task on every CO₂ popup.

## Environmental Sensors

Every value has a validity and freshness check: a sensor keeps its last *good* value plus the time it was read, and a value that was never read, was invalidated, or is older than the sensor's stale limit counts as **unknown**. The sensor task drops a value once it is stale, so it stays unknown even when the 32-bit `millis()` age wraps after 49.7 days. An unknown value is never shown as a number (the CO₂ view shows `----`, the temperature view `--*C`), never published over MQTT, and never drives the CO₂ alarm, so a dead or unplugged sensor can't pass off a frozen or error value as live.

- **CO₂ (Sensirion SCD4x):** 0-ppm glitch rejection. Start-up checks the stop/start commands and logs the Sensirion error text; the start is tried `CO2_START_ATTEMPTS` (3) times, `CO2_START_RETRY_MS` (1s) apart. Polled every `CO2_SENSOR_INTERVAL` (30s), but every `CO2_FAST_POLL_MS` (5s) while there is no fresh value, so the first reading arrives 5–10s after boot instead of 30s. Watchdog: no successful read for `CO2_DATA_TIMEOUT_MS` (90s) makes the value unknown and restarts the measurement (logging the last I²C error). A good sample older than `CO2_DATA_STALE_MS` (120s) is unknown as well.
- **Temperature/Humidity (HTU21D):** temperature and humidity are checked separately: the library's error value 255 (I²C NACK, short read, CRC) is rejected, and so is anything outside −40…125°C or 0…100%. A failure streak is logged once. Unknown after `TEMP_HUM_DATA_STALE_MS` (60s) without a good read; a sensor missing at boot is picked up as soon as it answers. The temperature view shows the rounded value with its sign (`-5*C`; a five-character value such as `-15*C` uses the full 24 columns).
- **Ambient Light (BH1750):** drives automatic matrix brightness. The lux value is clamped to `LUX_MIN_THRESHOLD`–`LUX_MAX_THRESHOLD` (2–30 lx) and mapped onto `MATRIX_MIN_BRIGHTNESS`–`MATRIX_MAX_BRIGHTNESS` (20–255) along a power curve (normalized lux^0.6, so it brightens fastest in the dark range); each reading then moves the brightness a fifth of the way to that target, so it glides instead of jumping. The library's error values (−1 failed read, −2 not configured) are never used as lux. A failed `begin()` is retried every `LIGHT_SENSOR_RETRY_MS` (30s), and `LIGHT_SENSOR_MAX_FAILED_READS` (3) failed reads in a row re-run it. Unknown after `LIGHT_DATA_STALE_MS` (10s) without a good read; brightness then glides to `MATRIX_FALLBACK_BRIGHTNESS` (128) instead of the minimum.

## CO₂ Alarm System

Hysteresis band between `CO2_WARNING_THRESHOLD` (1200ppm) and `CO2_ALARM_LOW_THRESHOLD` (1000ppm); a red popup repeated every `CO2_ALARM_INTERVAL_MS` (10 min) while the alarm is active, with quiet-hours-gated beeping (3 × 500ms, only 08:00–21:00). A beeping popup closes when its beeps end (about 2.5s), a silent one after `CO2_ALARM_DISPLAY_DURATION_MS` (10s), and the view's own timer `CO2_ALARM_POPUP_SAFETY_MS` (20s) is a backstop, so it can never get stuck on screen. The CO₂ reading is drawn red for as long as the alarm is active (down to 1000ppm), not only above 1200ppm.

Quiet hours **fail closed**: the popup beeps only while the local time is known and inside the window. Without an NTP fix since boot (the clock shows `SYNC`) the popup still shows every 10 min, silently (for `CO2_ALARM_DISPLAY_DURATION_MS`, 10s). The display task is the beeper's only driver: an MQTT beep waits until an alarm sequence has finished, and an alarm takes over a running MQTT beep. When an OTA upload starts, the beeper is switched off (the alarm logic is paused for the upload).

An unknown CO₂ value (see [Environmental Sensors](#environmental-sensors)) ends the alarm: the popup closes and the beeper stops. If a fresh reading at or above 1000ppm (still in the alarm band) comes back before any reading below 1000ppm, the alarm resumes and its next popup keeps the 10-min schedule the alarm already had (it shows at once only if that time has passed), so a sensor that keeps dropping out can't beep on every recovery.

## Audio Spectrum Analyzer

Dual-resolution FFT (2048-pt bass / 1024-pt mid-high) driving a 24-column display in **one fixed look** (below): the classic hi-fi analyzer. There are no user options: no MQTT keys, no Home Assistant entities, nothing stored in NVS. Auto-enters `VIEW_SPECTRUM` on active audio (respecting the view-arbitration rules above) and fades to sleep on sustained silence. Bar heights are relative to the music's loudness: an automatic gain keeps the loudest band at about 14 of the 16 rows (below), and a tilt of +3 dB per octave balances bass and treble.

**Stream source.** `StreamIngest` fetches `AUDIO_STREAM_URL` with an `HTTP/1.0` GET (so compliant servers send the body as-is; `Host` carries the port when it isn't 80) and expects:

- status `HTTP/1.x 200` or `ICY 200` — anything else (404 of an offline Icecast mount, redirects, 401 …) is logged and retried, never fed to the FFT;
- a plain or `Transfer-Encoding: chunked` body — chunked framing is decoded before the WAV parser and the FFT see any byte (ffmpeg's built-in HTTP server, `-listen 1`, always answers chunked, even to an HTTP/1.0 request); malformed framing is logged and retried;
- a **RIFF/WAVE header** (RF64 accepted) — the chunks are walked up to `data`, so `LIST`/`JUNK`/… chunks (ffmpeg adds a `LIST`) are fine — with **16-bit PCM** (`WAVE_FORMAT_PCM`, or `EXTENSIBLE` with a PCM sub-format), **1–8 channels** (downmixed to mono) at **8–48 kHz**. The FFT strides follow the stream's sample rate (30 bass / 100 mid-high frames per second). Other formats are rejected with one log line, e.g. `[Audio] unsupported WAV format (tag 3, 2 ch, 32-bit, 48000 Hz) - need 16-bit PCM`.

The connection is dropped and re-established if the HTTP and WAV headers aren't complete within `STREAM_HEADER_TIMEOUT_MS` (5s; checked on every byte, so a peer that keeps sending non-HTTP data can't hold it open) or no data arrives for `STREAM_RX_TIMEOUT_MS` (5s) — a stalled or half-open socket would otherwise hang forever, as the node only receives. Failed attempts (connect error, bad status/headers/format) back off from `STREAM_RETRY_MIN_MS` (2s) doubling to `STREAM_RETRY_MAX_MS` (30s); when a valid stream ends or goes quiet the node reconnects after 2s. TCP reads may end mid-sample; the partial frame is carried over to the next read. The reader drains up to `STREAM_READ_BURST_BYTES` (2 KB) per 1 ms tick before yielding (≈2 MB/s, well above the 768 kB/s of 8 ch × 48 kHz), so even the largest accepted format never falls behind real time. Each connection starts with empty FFT windows, so nothing of the previous stream leaks into it.

**Activity and sleep.** Each 2048-point frame's level (mean bin magnitude, 22 Hz–16 kHz; `SPECTRUM_ABS_SILENCE_MAG` = 0.15 ≈ −43 dBFS RMS) drives both:

- *Audio active* (auto-entry and holding the view): `SPECTRUM_ACTIVE_MIN_FRAMES` (3, ≈100ms) loud frames in a row start it, any loud frame keeps it, and it ends `AUDIO_SILENCE_TIMEOUT_MS` (2s) after the last loud frame — or as soon as the bars have faded out. It is judged only on frames that actually arrive, so a stream that stops sending (or reconnects) can't keep the view on a blank spectrum; a disconnect resets it.
- *Sleep fade*: the bars fade out over `SPECTRUM_SLEEP_FADE_MS` (2s) when the 2s average level drops below `SPECTRUM_SLEEP_ENTER_MAG` (0.12) or no frame arrived for `SPECTRUM_FRAME_STALE_MS` (200ms), and fade back in over `SPECTRUM_WAKE_FADE_MS` (250ms) once it rises above `SPECTRUM_SLEEP_EXIT_MAG` (0.18), always from the current brightness.

**Analysis.** Both FFTs use a tabulated Blackman window (the Web Audio `AnalyserNode` window, alpha 0.16) on samples scaled to ±1.0. Per bin: `|X| / 2048` (the 1024-point FFT is scaled to the long one's noise level, so a pure tone in the 500 Hz+ bands reads about 3 dB lower than in the bass bands and broadband content doesn't step at `SPECTRUM_SPLIT_HZ`, 500 Hz), then the `AnalyserNode` smoothing filter on the linear magnitude (`s = τ·s + (1−τ)·|X|`, τ = 0.7 at 60 frames/s, applied per FFT frame with τ^(60/fps): 30 fps bass, 100 fps mid-high), then dB. A band's value is the larger of the interpolated dB values at its two edge frequencies and of every bin between them, plus the band's tilt (+3 dB per octave relative to 1 kHz: -13.5 dB for the lowest band, +11.6 dB for the highest); it is held until the next frame of its FFT. The 24 columns are the 24 bands. Bands with a centre below 500 Hz come from the 2048-point FFT, the rest from the 1024-point one. The exact formulas and numbers are in `spectrum_dsp.h` and the host test.

**Band layout.** 24 bands from 30 Hz to 16 kHz (limited to the Nyquist frequency), lowest frequencies on the left, equally spaced on a warped frequency axis `ln(1 + f / 140 Hz)`: close to linear in Hz at the bottom, logarithmic above. The range below 500 Hz takes 7 columns (it took almost 11 on a plain log axis, which left too little room for mids and highs), and no band is narrower than 1.5 FFT bins, so every bass column reads bins of its own (neighbours share only the bin at their common edge; a pure bass tone still lights two or three columns, because the bins are 21.5 Hz wide and the window's main lobe spans six of them). At 22.05 kHz streams the range ends at 11 kHz and 500 Hz lies at column 7.6. Edges at 44.1/48 kHz: 30, 66, 108, 160, 223, 299, 391, 502, 636, 798, 993, 1230, 1516, 1862, 2281, 2787, 3398, 4137, 5031, 6111, 7417, 8995, 10904, 13211, 16000 Hz.

**Automatic gain.** Every 10 ms `Ballistics` moves a reference level towards the loudest band (weighted dB): up with a 0.1 s time constant - at once if the band is more than 6 dB above it, so no column is ever cut off at the top - and down with a 3 s time constant, never below -60 dB. The panel shows the 48 dB below "reference + 6 dB" at 3 dB per row. So the loudest band of steady music sits at 14 rows whether the stream is loud or quiet, loud bass no longer pins the left columns at 16 rows, 16 rows appear only for about 0.1 s after a sudden rise, and after a drop in loudness the bars grow back within a few seconds. Signals whose loudest band is below the floor are shown lower instead of being amplified, and silence is not amplified at all: the sleep fade above works on the raw frame level. The gain takes two cues from it. While a frame is below the sleep level (`SPECTRUM_SLEEP_ENTER_MAG`: a pause, the noise after a track) the reference goes down only as far as leaves that input below the bottom row (`sd_agc_quiet`), so noise is not raised into view in the seconds before the bars fade. While the bars are completely faded out the reference sits on the loudest band (`sd_agc_snap`) and the peak dots are cleared, so every wake-up (new stream, end of a long pause) starts settled at 14 rows on what plays now.

**The fixed look** (compile-time constants in `spectrum_dsp.h`; change them there and rebuild if another look is wanted):

| Setting | Value |
|---|---|
| Bands / scale / range | 24, warped axis `ln(1 + f/140 Hz)` (7 columns below 500 Hz), 30 Hz - 16 kHz (`SD_WARP_HZ`) |
| Weighting | tilt +3 dB per octave around 1 kHz (`SD_TILT_DB_PER_OCTAVE`, `SD_TILT_REF_HZ`) |
| Smoothing | 0.7 (analyser time constant at 60 frames/s) |
| dB range | automatic gain: 48 dB, top row 6 dB above the reference, i.e. 3 dB per row (`SD_AGC_RANGE_DB`, `SD_AGC_HEADROOM_DB`) |
| Gain timing | reference follows the loudest band with 0.1 s up / 3 s down, floor -60 dB (`SD_AGC_ATTACK_S`, `SD_AGC_RELEASE_S`, `SD_AGC_FLOOR_DB`) |
| LED bars | solid, 16 rows: the bar is `value x 16` rounded to the nearest row (0..16 rows), as in the original firmware |
| Peaks | on: hold 500 ms, then fall with an accelerating fall of 13.77 panel heights/s^2 (the same as the firmware's earlier peak dots) |
| Colours | classic: green below row 7, yellow below row 12, red above; blue peak dots |
| Column order | band 0 (lowest) on the left |

**The fixed preset in short.** The analysis state is four float arrays (smoothed magnitude and dB per bin of both FFTs, 12288 B of `.bss`) plus small structs owned by `SpectrumAnalyzer` (the tilt per band and the automatic gain add about 200 B); `spectrum_dsp.*` itself has no globals, locks, heap or Arduino headers (reentrant, C99 / C++ common subset), and the PC test in `test/host` builds the same source and checks it against numbers that `tools/tests/spectrum_reference.py` regenerates from the formulas (see TESTING.md). Expected readings with a steady tone at 44.1 kHz (columns counted from 0 on the left; with the automatic gain the loudest column of any steady tone settles at 14 rows, whatever its level): 1 kHz lights columns 9 and 10 with 14 rows, 100 Hz columns 1 and 2 with 13 and 14 rows (and column 0 with 9), 250 Hz column 4 with 14 rows (column 3: 11), 10 kHz column 21 with 14 rows; a full-scale 1 kHz tone looks the same as one at -6 dBFS. A lone sine must be louder than about -18 dBFS to wake the bars at all (the sleep rule, unchanged), so test with -6 dBFS or more (TESTING.md section 9). Pink noise: all 24 columns at about 12-13 rows.

The `led_matrix_node/spectrum/...` topics, their Home Assistant entities and the NVS namespace `spectrum` of the earlier option-based version do not exist. A retained `spectrum_*` discovery config of such a build can be removed from the broker with an empty retained publish. The panel itself has no spectrum controls: mode button and `display/mode` only select the view.

**Peak dots** are stepped every `BALLISTICS_TICK_MS` (10 ms = 100 frames/s): a bar at or above the peak takes it over and restarts the hold; after the 500 ms hold the peak falls by `n · 0.0013768` of the panel height per frame (n = frames since the hold ended, the fall accelerates like a dropped object). Frames that arrive in a TCP burst faster than the 10 ms tick are merged by keeping each band's maximum, so short transients still show. A bar's smoothing is the 0.7 smoothing filter (above); there is no separate bar decay.

## mmWave Radar

**LD2412** — binary presence on a single GPIO (its OUT pin, high while someone is present, the factory polarity). The input has an internal pulldown, as the board has no pull resistor: an unplugged or unpowered radar reads as "nobody" instead of a floating pin that flaps the presence topic. **LD2454** — up to 3 tracked targets over UART (256000 baud, 10 frames/s), implemented against Hi-Link's *HLK-LD2454 串口通信协议 V1.00* (LD2450-compatible frames: `AA FF 03 00 … 55 CC`, sign-magnitude coordinates in mm, speed in cm/s). The radar's factory default is **single-target** tracking and the protocol has no command to read the mode back, so the driver sends enable-config → multi-target (`0x90`) → end-config and only reports multi-target mode once every step is ACKed. It re-applies the mode whenever the gap between two frames reaches `LD2454_RESTART_GAP_MS` (a radar reboot would otherwise silently revert it; the pause around its own configuration is ignored), retries a failed attempt with backoff from `LD2454_CONFIG_RETRY_MIN_MS` up to `LD2454_CONFIG_RETRY_MS` (immediately once a silent radar starts reporting again), resyncs on every frame header so a truncated frame can't swallow the next frame or ACK, and its watchdog clears the targets and fully re-inits the link on a stall — UART desync doesn't self-heal the way the frame-redrawn matrix does. Multi-target mode needs the ESP's TX (`D7`) wired to the radar's `R` pin; receiving targets only needs `RX`=11 ← radar `T`.

### Board revision 2: radar power switch, night schedule, manual control

`radar_power.cpp` / `radar_constants.h`; compiled only for rev2 (see [Build variants](#build-variants)); MQTT and Home Assistant side: [Radar control and state](#radar-control-and-state-board-revision-2-only).

- **One switch for both radars.** GPIO9 (`RADAR_PWR_EN_PIN`) HIGH = LD2454 and LD2412 powered (RADAR_5V, through Q2 -> Q1); the 100 k pull-up R7 keeps them on while the ESP resets. The `RadarPower` task is the only writer of the pin. `setup()` latches the stored state first thing after `Serial.begin()` (`gpio_set_level()` before `pinMode()`, so the pin never glitches).
- **Night schedule.** The radars are off inside the night window, by default 00:00-06:00 every day (NVS `ns` = 0, `ne` = 360; a window that crosses midnight works, start = end means never). **The schedule is off on a fresh flash**: switch 'Radar night schedule' on at commissioning.
- **Five states** ('Radar state', and the frames' `sm`): `on` (`A`: schedule on, outside the window), `night_off` (`N`: the automatic OFF), `forced_on` (`F`: schedule off, radars on around the clock), `forced_off` (`X`: the manual 'Radars' switch is off) and `failsafe_on` (`S`: radars on although the schedule says off: no valid clock, Home Assistant not online for 5 minutes, the throttle, or a park fault). The attribute `reason` says why.
- **Manual switch.** 'Radars' off switches both radars off now and is stored in NVS: it **persists across reboots, OTA and Home Assistant outages** until it is switched on again. A manual OFF waits for the minimum ON time and is never throttled. Switching on hands control back to the schedule. A command equal to the stored value writes nothing (every NVS commit blanks the panel for a moment).
- **Settings are rate limited.** Each setting (Radars, schedule, night start, night end, schedule without HA, legacy JSON) is stored in NVS at most once per second. A script or time entity that flaps a setting cannot wear the flash (the `radar` NVS partition has only four usable pages) or blank the panel on every message. The first change after a quiet second is applied at once; a changed value that arrives sooner waits and is applied one second after the previous store of that setting. The newest value wins, and a newer value equal to the stored one cancels the waiting one. The settings are independent of each other. While a change waits, the state topics keep showing the stored value and converge when it is applied.
- **The night OFF waits for the settings to settle.** An automatic OFF (the night schedule) does not start within 0.5 s of an applied setting change, so a multi-command update such as the HA app's night start, night end and schedule (about 41 ms apart) never parks the LD2454 link or switches the radars off for an intermediate window. 'Radar state' may show reason `pending` for that half second. Never delayed: a manual 'Radars' OFF, a park that is already running, the withdrawal of a park, and a window start by the clock when no setting changed in the last half second.
- **A failed NVS write** leaves the setting as it was and the state topic shows the stored value (log `[RADAR] NVS write failed: <key>`). The one exception is 'Radars' ON: it is applied to RAM although the write failed (log `[RADAR] NVS write failed: en (applied to RAM only)`), so a broken NVS that holds 'Radars' OFF cannot lock the radars off. A reboot reloads the stored OFF.
- **Park rule: TX high-Z before GPIO9 falls.** There is no series resistor in the radar's UART lines, so a powered-down radar could be fed through its RX pin. `LD2454Task` therefore closes Serial1 and puts TX / RX to high-Z / pulldown, then acknowledges; only after that acknowledgement does `RadarPower` drive GPIO9 low. The radars are never switched off without it: no acknowledgement within `PARK_ACK_TIMEOUT_MS` (6s) is the fault `park_timeout` and the radars stay on. After each power-up `LD2454Task` waits for the first tracking frame, then re-applies multi-target mode (the radar loses it while off).
- **Guards.** Minimum ON time 60s and minimum OFF time 10s; at most 12 power-ups per hour for automatic OFFs (a refused OFF shows as `failsafe_on` with reason `throttle`); the radars count as powered 5ms after GPIO9 rises and as off 50ms after it falls; GPIO9 never toggles faster than that. No frames for 8s after a power-up is the fault `ld2454_no_frames` (the radars are power-cycled once, at most once an hour).
- **Offline failsafe.** Inside the window the radars go off only while the clock is valid and Home Assistant is online (`homeassistant/status`). Home Assistant not online for `RADAR_OFFLINE_GRACE_MS` (5 min; a lost WiFi or MQTT connection counts, and so does a boot) or no valid clock keeps them on. 'Radar schedule without HA' switches the Home Assistant condition off.
- **No detection while off.** No presence, no targets, no frames with targets; the learner shows its zones `unavailable`. The LD2454 data timeout is not a fault while the radars are off or parked. **'Radar observing'** is on only when the radars are powered, multi-target mode is confirmed, five frames have followed, and 12s have passed since the power-up (`LD2412_STATIC_WARMUP_MS`).
- **LD2412 `presence()`.** A tri-state next to the unchanged `isPresent()` (the raw OUT level; the spectrum view still uses it): UNKNOWN from the park request until 3s after a power-up (`LD2412_OUT_IGNORE_MS`), PRESENT once OUT has been high for 2s (`LD2412_OUT_MIN_HIGH_MS`), and a low OUT is UNKNOWN, not ABSENT, until 12s after the power-up. 'Radar presence' is on while the radars observe and the LD2412 reads PRESENT or the LD2454 tracks a target; an LD2454 target holds it on for 3s after the last one (`RADAR_PRESENCE_HOLD_MS`), because the target flag follows every frame and flickers at the edge of the field of view.
- **OTA.** `RadarPower` pauses with the other tasks during an upload (and leaves the task watchdog for that time); GPIO9 does not change meanwhile, and a park pending when the upload starts restarts its 6s timeout afterwards.

## WiFi & OTA

- `WiFiManager` captive portal (180s timeout) for first-time setup, followed by an automatic **backup network** attempt (`WIFI_BACKUP_SSID`/`PASS`, `WIFI_BACKUP_TIMEOUT_MS` = 15s) if the primary/portal path fails, before finally restarting.
  - The backup is only ever a temporary fallback. Before joining it (at boot, or later through link supervision below) the driver's WiFi config is switched to RAM-only (`esp_wifi_set_storage(WIFI_STORAGE_RAM)`), so the primary network that WiFiManager saved stays in NVS and the next boot tries it first. `WiFi.persistent(false)` would not be enough here: core 3.2.0 applies it only when the driver is first initialised, which `autoConnect()` has already done.
  - While on the backup, the node scans for the primary's SSID every `WIFI_PRIMARY_RETRY_MIN_MS` (5 min). The scan keeps the backup link up. When the primary is in range the node switches back to it and shows the new IP. If the switch hasn't connected within `WIFI_PRIMARY_CONNECT_TIMEOUT_MS` (20s), the node returns to the backup and doubles the scan interval, up to `WIFI_PRIMARY_RETRY_MAX_MS` (1 h).
- **Link supervision** (`updateWiFiManagement()`, called from `loop()`): the core's auto-reconnect retries only some disconnect reasons. It does not retry `ASSOC_LEAVE`, `BSS_TRANSITION_DISASSOC`, or `AUTH_FAIL` after the first connect (for example while the router reboots), so one of those used to leave the node offline until it was power-cycled.
  - After `WIFI_RECONNECT_INTERVAL_MS` (30s) without a connection, the node starts a fresh connect attempt (`esp_wifi_disconnect()` + `esp_wifi_connect()`, which also aborts a stuck attempt) and repeats it every 30s.
  - With a backup network configured, after `WIFI_SWITCH_NETWORK_AFTER_MS` (10 min) offline the node moves to the other network in place, without a restart: from the primary to the backup (RAM-only, as above, and the primary scan brings it back), or from a dead backup to the primary. It keeps alternating every 10 min while the outage lasts. Without a backup it just keeps up the 30s attempts.
  - A lost link never restarts the node. A reboot would block in the WiFi setup for the whole outage: no sensor or MQTT tasks, no CO₂ alarm, and the open setup AP broadcast. Offline, the sensors and the CO₂ alarm beeper keep running (the panel shows `WIFI`). To re-enter credentials after a router password change, power-cycle the node: a boot whose saved network doesn't connect opens the setup portal.
  - Supervision is skipped while an OTA upload is running.
- Post-connect, the panel shows the assigned IP address (green, scrolling in whole passes for about 15s — one pass for a typical address) — protected from being interrupted by spectrum auto-entry.
- **Web UI at `http://<node-ip>/`** (`web_server_ui.cpp`, the same design as the gps-logger firmware): a *Firmware update (OTA)* panel and a *Reset WiFi* button. The server is the core's synchronous `WebServer`, serviced by the Arduino `loop()` (`webUi.loop()` every 5 ms). The panel also shows the **MD5 and size of the running firmware image** plus IP and uptime (`GET /api/ota/status`) — the MD5 changes with every flashed build, so after an update it shows at a glance whether the new firmware is really running.
- **OTA updates** (`POST /update`, multipart file `firmware`, streamed straight into `Update` chunk by chunk) take over the whole node:
  - **Only an image for this board is accepted.** Each build carries its board's marker (`include/ota_image.h`); a file without it is refused after the upload (500, shown on the page) and the node keeps running the old firmware. That covers the other board revision's `firmware.bin` and any build older than the markers, so going back to such a build takes USB. The setup portal's own update page (WiFiManager) does not check.
  - **A new image is on trial** (`ota_trial.h`, `ota_trial_policy.h`). A crash or watchdog reset during the trial makes the bootloader boot the previous image again. The image is kept after the web UI has run for 60s, or, with no Wi-Fi to try it on, after 60s in the Wi-Fi setup: a missing router or broker never rolls it back, and neither does a deliberate restart. The node goes back by itself if Wi-Fi has been connected for 60s without a web server, if `loop()` (which serves it) stops for 60s (the chunks of a body arriving at `/update` count as running, so a slow upload does not), or if `setup()` hangs before the Wi-Fi setup for 60s. During the trial a further upload is refused, as it would overwrite the image to go back to. A power cut or reset button during the trial also goes back. Images flashed over USB are not tried. The bootloader must have app rollback; OTA never replaces it, so a node whose serial log says it has none needs one USB flash.
  - OTA mode starts only when firmware data actually arrives (`UPLOAD_FILE_START`), never on a bare request. The panel then shows a static **"OTA"** for the transfer, at the fixed `DISPLAY_BRIGHTNESS` (20) since the light sensor is paused, blanking briefly for each flash erase/write (see below). On success the device answers `OK, rebooting` and **restarts into the new firmware** right away (the page confirms via `/api/ota/status`, then reloads after 8 s). On failure it resumes whatever view was active beforehand — no explicit "restore" logic needed, since the underlying view state is simply untouched while the OTA flag is set.
  - The background tasks park themselves for the duration of the update — sensors, clock and MQTT *and* the audio pipeline (stream ingestion, ballistics, spectrum view-switching), freeing CPU and I²C/UART/network bandwidth for the flash write. They pause cooperatively via `waitWhileOtaPaused()` (`task_registry.h`) rather than being `vTaskSuspend()`-ed, because a task frozen mid-call can hold the lwIP core lock and stall the upload.
  - An upload that is cut off (browser tab closed, WiFi drop, client stalled past the `WebServer` read timeout) reaches the handler as `UPLOAD_FILE_ABORTED`: the update is discarded, the boot partition is untouched and normal operation resumes — no reboot.
  - Buttons, CO₂ alarm logic, and normal view rendering are all paused until the update finishes. The beeper is switched off when the upload starts (a beep that was sounding would otherwise last until the reboot), and pending MQTT beeps are dropped.
  - **The panel stops refreshing while flash is erased or written.** This ESP-IDF 5.4 build has no SPI-flash auto-suspend, so every flash erase or write (each OTA chunk, and NVS commits such as a new clock color or spectrum override) suspends the scheduler on both cores and parks the other core in a busy-wait with its flash cache off. `MatrixEngine` is an ordinary task, so it stops for that time: milliseconds per write, tens to hundreds of milliseconds per erase (`Update` erases the OTA partition in 64 KB blocks). The panel goes dark meanwhile; if the operation started on core 0 and caught the engine in the middle of a column, that one column stays lit instead. `displayTaskEngine` being `IRAM_ATTR`, with `gpio_ll_set_level()` pin writes instead of `digitalWrite()`, doesn't change this: it keeps the scan loop free of flash-cache misses, so the column timing is steady, but a task can't run while the scheduler is suspended, wherever its code lives. Refreshing through a flash operation would take an IRAM-safe interrupt (this core's GPTimer driver isn't built IRAM-safe) or a DMA-driven refresh.
- **Reset WiFi** (`POST /api/reset-wifi`) clears the saved WiFi credentials and reboots into the config portal; the reply is sent before the restart. It switches WiFi storage back to flash first, so the erase also reaches NVS while the node is on the backup network.
- **Radars** (rev2 only): a *Radars* card on the page shows the radar state, reason, window, schedule, power-ups, HA state and the last button-ladder voltage, with *Radars ON* / *Radars OFF* buttons. `POST /api/radar` with `{"en":0}` / `{"en":1}` (JSON) or `en=0` / `en=1` (form or query, e.g. `curl -d en=0 http://<node-ip>/api/radar`) is the same manual switch as MQTT's `radar/power`, and the local way back while Home Assistant is down. `GET /api/ota/status` gains `"board":"rev2"` and a `radar` object (`en`, `sched`, `offl`, `legacy`, `state`, `reason`, `phase`, `powered`, `observing`, `pw`, `ns`, `ne`, `next`, `ups24`, `on24`, `thr`, `fault`, `parkTimeouts`, `ha`, `ladderMv`).
- **Cross-site / DNS-rebinding guard** (no login, by design): every request's `Host` must be an IP literal, a single-label name or a local-only suffix (`.local`, `.lan`, `.home`, `.home.arpa`, `.internal`, `.fritz.box`, …; add your own with `-D WEB_EXTRA_HOST_SUFFIX=\".corp.example.com\"`), and state-changing requests (`/update`, `/api/reset-wifi`, and on rev2 `/api/radar`) are refused when their `Origin`/`Referer` names another host — so a web page open in a browser on your LAN cannot flash firmware or wipe WiFi. Non-browser clients (curl, scripts) send neither header and stay allowed.

---

## MQTT Topics

### Commands (subscribe)

| Topic | Payload | Effect | Example |
|---|---|---|---|
| `led_matrix_node/display/mode` | `time` \| `temp` \| `co2` \| `spectrum` | Selects a view (`temp`/`co2`: for 5s, then the clock). `time`/`temp`/`co2` turn spectrum's automatic entry off, `spectrum` turns it back on; that choice persists across reboots | `mosquitto_pub -t led_matrix_node/display/mode -m "co2"` |
| `led_matrix_node/display/message` | text (≤31 chars, auto-uppercased; surrounding whitespace dropped; a UTF-8 `°` shows as the degree sign, other non-ASCII characters as a block) | Scrolling red alert in whole passes, about 15s (1–3 passes, a long text always to its end); empty payload ignored | `mosquitto_pub -t led_matrix_node/display/message -m "Package delivered"` |
| `led_matrix_node/display/power` | `1` \| `0` | Panel on/off | `mosquitto_pub -t led_matrix_node/display/power -m "0"` |
| `led_matrix_node/display/color` | `RRGGBB` / `#RRGGBB` / `r,g,b` | Sets and persists the clock color. The panel shows 8 colors: each channel is on above 127, off otherwise, so use `00`/`FF` per channel (`FF8800` would show as yellow) | `mosquitto_pub -t led_matrix_node/display/color -m "00FFFF"` |
| `led_matrix_node/display/icon` | RLE hex string, or raw RLE bytes (see above) | Shows a pixel-art icon for 15s; empty payload ignored | see examples above |
| `led_matrix_node/beeper` | any | Single 100ms beep, at any hour (quiet hours apply only to the CO₂ alarm). Waits for a running alarm sequence and for 100ms of silence after the last beep; requests arriving meanwhile merge into one | `mosquitto_pub -t led_matrix_node/beeper -m "1"` |

### State (publish)

| Topic | Format | Interval | Notes |
|---|---|---|---|
| `led_matrix_node/sensors/state` | `{"co2":812,"temp":21.4,"hum":47.2,"lux":18.6}` | 10s | A field is left out while its sensor has no fresh value (missing, failing, still starting); sent even if that leaves `{}` |
| `led_matrix_node/sensors/status` | `online` / `offline` | on connect / LWT | Retained |
| `led_matrix_node/radar/ld2412` | `1` / `0` | on change, else 60s | Retained; the raw OUT level. Rev2: `1` / `0` from `presence()`, and a retained `None` (unknown) while the radars are off or warming up, with no heartbeat while it is `None` |
| `led_matrix_node/radar/ld2454` | `{"targets":[{"id":0,"x":-120,"y":1850,"speed":0,"distance":1854}],"count":N,"multi_target":true}` | not sent | Legacy 1 Hz JSON, off: nothing reads it (the code path stays, for a later switch). Rev2: the 'Legacy radar JSON' switch turns it on (1 Hz with targets, else a 30s heartbeat, only while the radars observe) |
| `led_matrix_node/radar/ld2454/frames` | `{"v":1,"b":"9f3c21aa","t":81234567,"s":1234560,"n":5,"a0":480,"a1":40,"mt":1,"p2":1,"pw":3,"sm":"A","f":[[0,480,0,-15,1193,55],[4,40,0,-761,5446,58]]}` | ≤500ms with targets, else 5s | Every parsed LD2454 frame, batched; QoS 0, not retained, dropped (not queued) while MQTT is down. The batch holds frames `s`…`s+n-1` of boot `b` (random per boot), so a seq gap means lost frames; `t` = uptime in ms; `a0`/`a1` = age in ms of the first/last frame; `f` = `[k, age, slot, x, y, speed, …]` per frame with targets (k = seq − `s`; mm, cm/s); `mt` = multi-target mode, `p2` = LD2412 OUT. Rev2: `pw` and `sm` come from the radar state (see [Radar control and state](#radar-control-and-state-board-revision-2-only)), `mt` / `p2` are left out while not observing, and the heartbeat is 30s while the radars are off |

```bash
mosquitto_sub -v -t 'led_matrix_node/#'
```

`tools/frames_checker.py` (Python 3 with `paho-mqtt` 2.x; an MQTT 5 broker such as Mosquitto 1.6+) checks the frames stream (seq gaps, cadence, rates, sizes), the legacy radar topics and the discovery configs on the broker, by default for 24 h: `read -rs MQTT_PASSWORD; export MQTT_PASSWORD; python3 tools/frames_checker.py --host <broker> --user <user>`. `python3 -I tools/tests/frames_batcher_model.py` tests the batching logic on the PC. On rev2 add `--phase p2` to the checker (the radars are off at night: a 30s heartbeat, `pw` 0, `mt` / `p2` only with their `pw` bit, LD2412 `None`). The rev2 logic has host tests in `tools/tests/` as well (`python3 -I -B tools/tests/<file>`, exit code 0 = all passed): `radar_power_model.py` and `ld2454_park_model.py` (RadarPower and the park handshake), `mqtt_radar_model.py`, `discovery_payloads_check.py`, `ladder_model.py`, `ld2412_presence_model.py` and `board_gate_check.py` (the default build contains no rev2 symbol).

### Home Assistant Auto-Discovery

Retained discovery configs are published under `homeassistant/sensor/Led_Matrix_Node_{id}/config` for `co2`, `temp`, `hum`, `lux` on every broker connection. Each has:

- `state_class: measurement`, so Home Assistant keeps long-term statistics for it.
- a value template that turns a missing field into `None`, e.g. `{{ value_json.co2 if 'co2' in value_json else None }}`, which HA shows as **unknown**. A plain `{{ value_json.co2 }}` would render an empty string, which HA ignores, so the old value would stay.
- `expire_after` = `MQTT_EXPIRE_AFTER_S` (30s, 3 publish intervals): if no state arrives at all (node hung or gone), the sensor turns **unavailable**.

### Radar control and state (board revision 2 only)

Retained discovery configs for ten more entities, under the same device (`homeassistant/<component>/Led_Matrix_Node_{id}/config`, every payload below the 512 B buffer, largest 422 B):

| Entity (HA name) | Component, id | Entity id to expect (check in HA after the first discovery) |
|---|---|---|
| **Radars** (the manual switch) | `switch`, `radar_power` | `switch.led_matrix_node_radars` |
| **Radar night schedule** | `switch`, `radar_schedule` | `switch.led_matrix_node_radar_night_schedule` |
| Radar power (read-only: the switch really is on) | `binary_sensor`, `radar_powered` | `binary_sensor.led_matrix_node_radar_power` |
| Radar observing (diagnostic) | `binary_sensor`, `radar_observing` | `binary_sensor.led_matrix_node_radar_observing` |
| Radar state (enum, diagnostic; attributes: the status JSON) | `sensor`, `radar_state` | `sensor.led_matrix_node_radar_state` |
| Radar presence (unavailable while the radars are off) | `binary_sensor`, `radar_presence` | `binary_sensor.led_matrix_node_radar_presence` |
| Radar schedule without HA (config) | `switch`, `radar_sched_offline` | `switch.led_matrix_node_radar_schedule_without_ha` |
| Legacy radar JSON (config) | `switch`, `radar_legacy` | `switch.led_matrix_node_legacy_radar_json` |
| Radar night start / Radar night end (config) | `time`, `radar_night_start` / `radar_night_end` | `time.led_matrix_node_radar_night_start` / `..._end` |

The read-only **'Radar power'** is not the **'Radars'** switch: automations switch the radars with `switch.led_matrix_node_radars` and read the real state from `binary_sensor.led_matrix_node_radar_power`.

**Commands** (QoS 0, **never publish them retained**: a stray retained radar command is deleted from the broker with an empty retained message at every connect, before the node subscribes):

| Topic | Payload | Effect |
|---|---|---|
| `led_matrix_node/radar/power` | `1` \| `0` (also `ON` / `OFF`, any case) | 'Radars': `0` = both radars off now (manual OFF, persisted), `1` = enabled, the schedule applies. Anything else is ignored and logged |
| `led_matrix_node/radar/schedule` | `1` \| `0` | 'Radar night schedule' (`0` = radars on around the clock); persisted |
| `led_matrix_node/radar/night_start`, `.../night_end` | `HH:MM:SS` (what HA's time entity sends), `HH:MM`, `H:MM` | Window start / end to the minute, persisted; `None`, `24:00`, signs and trailing text are refused |
| `led_matrix_node/radar/sched_offline` | `1` \| `0` | 'Radar schedule without HA' |
| `led_matrix_node/radar/legacy` | `1` \| `0` | 'Legacy radar JSON' (default off) |
| `homeassistant/status` (subscribed) | `online` \| `offline` | HA's birth and will: the node resends its discovery and states after a random 0-2s when HA comes up (not for the retained `online` that follows its own connect) |

**States** (all retained): `led_matrix_node/radar/power/state`, `.../schedule/state`, `.../sched_offline/state`, `.../legacy/state` (`1` / `0`: the stored setting; an unchanged command is echoed again, a failed NVS write shows the stored value), `.../night_start/state`, `.../night_end/state` (always a valid `HH:MM:SS`), `led_matrix_node/radar/powered` and `.../observing` (`ON` / `OFF`), `led_matrix_node/radar/state` (`on`, `night_off`, `forced_on`, `forced_off`, `failsafe_on`), `led_matrix_node/presence` (`ON` / `OFF`, on change; an LD2454 target holds it `ON` for 3s after the last one). `led_matrix_node/radar/state/attr` is the status JSON, e.g. `{"sw":0,"since":81234,"next":"06:00","reason":"manual","ha":"online","ups24":1,"on24":75.0,"thr":0,"fault":"","b":"9f3c21aa","seq":1234565}`: `sw` the switch, `since` uptime seconds at the last change, `next` the next scheduled or pending change (local time, `""` if none), `reason` one of `schedule manual failsafe ha_unknown ota fault throttle pending`, `ha` `online` / `offline` / `unknown`, `ups24` power-ups and `on24` percent on-time in the last 24h, `thr` the throttle refused an OFF, `fault` `""` / `park_timeout` / `ld2454_no_frames`, `b` / `seq` the frames boot id and sequence counter.

**Frames stream, rev2:** `pw` bit 0 = the LD2454 observes (powered, multi-target confirmed, warmed up), bit 1 = the LD2412 observes (powered, 12s warm-up over); `sm` = `A` on, `N` night_off, `F` forced_on, `X` forced_off, `S` failsafe_on. `mt` is left out while `pw` bit 0 is 0, `p2` while bit 1 is 0; `p2` is 1 only while `presence()` is PRESENT. While the radars are off the stream is a 30s heartbeat, e.g. `{"v":1,"b":"9f3c21aa","t":81244567,"s":1234615,"n":0,"pw":0,"sm":"X"}`; in every other phase it is 5s as before.

**Setup (Home Assistant):**

1. Home Assistant **2026.5 or newer** (the night start and end are MQTT `time` entities).
2. **Enable retain for HA's MQTT birth and will messages** (Settings -> Devices & services -> MQTT -> Configure -> MQTT options). Check: `mosquitto_sub -v -t homeassistant/status -C 1 -W 3` must print a retained `online` at once. Without it the node never learns HA's state: it stays `unknown`, and after 5 minutes inside the night window the radars stay on (`failsafe_on`, reason `ha_unknown`; the web page shows a hint). The same reason also shows while the MQTT broker has been unreachable for 5 minutes.
3. Switch **'Radar night schedule' on**. Check the entity ids above in HA.

**Automations:** state triggers on 'Radar power' need `not_from: ['unavailable', 'unknown']`, otherwise every restart of the node fires them (the entity goes `unavailable`, then back to its retained state): use `to: 'off'` for the night switch-off and `to: 'on'` for the morning power-up. No automation can react to presence while the radars are off. Radar commands from automations or scripts are plain `switch.turn_on` / `switch.turn_off` calls; do not publish them with `retain`.

### Connection

When the broker is unreachable or refuses the login, the node retries after `MQTT_RECONNECT_MIN_MS` (2s), doubling the gap up to `MQTT_RECONNECT_MAX_MS` (60s), instead of every 40ms. A dropped connection is retried at once, but never sooner than 2s after the previous attempt, so a broker that kicks the node right away (e.g. a duplicate client ID) doesn't get a reconnect storm. `MQTT_SOCKET_TIMEOUT_S` (5s) bounds the wait for the broker's CONNACK, and that wait sleeps instead of busy-spinning on core 1. When WiFi drops, the MQTT connection is closed at once: the dead socket would otherwise look connected for minutes and block every publish. It is re-established, with `online`, once the link is back.

---

## Key Tunables (`constants.h`)

| Category | Constant | Value |
|---|---|---|
| Display | `DISPLAY_AUTO_RETURN_DELAY_MS` | 5000ms |
| Display | `MQTT_MSG_DURATION_MS` / `MSG_MAX_SCROLL_PASSES` | 15000ms / 3 (message: whole passes closest to 15s, 1–3) |
| Display | `MSG_SCROLL_STEP_MS` / `MSG_EXPIRY_MARGIN_MS` | 154ms per px / 2000ms (backstop after the last pass) |
| Display | `BUTTON_DEBOUNCE_MS` | 30ms (released this long before a button can act again) |
| Display | `DISPLAY_BRIGHTNESS` | 20 (of 255; at boot until the light sensor takes over, and during OTA) |
| Tasks | `MATRIX_ENGINE_TASK_PRIORITY` / `STREAM_TASK_PRIORITY` / `BALLISTICS_TASK_PRIORITY` | 5 / 4 / 3 (every other task 1; see [Architecture](#architecture)) |
| Beeper | `BEEP_DURATION_MS` | 100ms (MQTT beep, and the silence before it) |
| WiFi | `WIFI_CONFIG_TIMEOUT` / `WIFI_BACKUP_TIMEOUT_MS` | 180s / 15000ms |
| WiFi | `WIFI_IP_DISPLAY_DURATION_MS` | 15000ms |
| WiFi | `WIFI_RECONNECT_INTERVAL_MS` / `WIFI_SWITCH_NETWORK_AFTER_MS` | 30000ms / 600000ms offline (reconnect attempt / primary ↔ backup switch) |
| WiFi | `WIFI_PRIMARY_RETRY_MIN_MS` → `WIFI_PRIMARY_RETRY_MAX_MS` | 300000ms doubling to 3600000ms (primary scan while on the backup) |
| WiFi | `WIFI_PRIMARY_CONNECT_TIMEOUT_MS` | 20000ms |
| Icon | `ICON_DISPLAY_DURATION_MS` | 15000ms |
| CO₂ Alarm | `CO2_WARNING_THRESHOLD` / `CO2_ALARM_LOW_THRESHOLD` | 1200 / 1000 ppm |
| CO₂ Alarm | `CO2_ALARM_INTERVAL_MS` / `CO2_ALARM_BEEP_COUNT` | 600000ms / 3 |
| CO₂ Alarm | `CO2_ALARM_START_HOUR`–`END_HOUR` | 08:00–21:00 |
| CO₂ Alarm | `CO2_ALARM_BEEP_ON_MS` / `CO2_ALARM_BEEP_OFF_MS` | 500ms / 500ms |
| CO₂ Alarm | `CO2_ALARM_DISPLAY_DURATION_MS` / `CO2_ALARM_POPUP_SAFETY_MS` | 10000ms (silent popup) / 20000ms (backstop) |
| CO₂ sensor | `CO2_SENSOR_INTERVAL` / `CO2_FAST_POLL_MS` | 30000ms / 5000ms (poll; fast while there is no fresh value) |
| CO₂ sensor | `CO2_DATA_TIMEOUT_MS` / `CO2_DATA_STALE_MS` | 90000ms (watchdog: value unknown, restart) / 120000ms (good sample older → unknown) |
| CO₂ sensor | `CO2_START_ATTEMPTS` / `CO2_START_RETRY_MS` | 3 / 1000ms |
| Temp/humidity | `TEMP_HUM_SENSOR_INTERVAL` / `TEMP_HUM_DATA_STALE_MS` | 15000ms / 60000ms |
| Light | `LIGHT_SENSOR_INTERVAL` / `LIGHT_DATA_STALE_MS` | 2000ms / 10000ms |
| Light | `LIGHT_SENSOR_RETRY_MS` / `LIGHT_SENSOR_MAX_FAILED_READS` | 30000ms / 3 |
| Light | `MATRIX_FALLBACK_BRIGHTNESS` | 128 (of 255, without a fresh light reading) |
| Light | `LUX_MIN_THRESHOLD` / `LUX_MAX_THRESHOLD` | 2 lx / 30 lx (clamp range of the brightness curve) |
| Light | `MATRIX_MIN_BRIGHTNESS` / `MATRIX_MAX_BRIGHTNESS` | 20 / 255 |
| Matrix | `MATRIX_WIDTH` / `MATRIX_HEIGHT` | 24 / 16 |
| MQTT | `MQTT_PUBLISH_INTERVAL` / `MQTT_RADAR_PUBLISH_INTERVAL` | 10000ms / 1000ms |
| MQTT | `MQTT_EXPIRE_AFTER_S` | 30s (HA `expire_after`) |
| MQTT | `MQTT_RECONNECT_MIN_MS` → `MQTT_RECONNECT_MAX_MS` | 2000ms doubling to 60000ms |
| MQTT | `MQTT_SOCKET_TIMEOUT_S` | 5s |
| Radar | `LD2454_DATA_TIMEOUT_MS` | 10000ms |
| Radar | `LD2454_CONFIG_RETRY_MIN_MS` → `LD2454_CONFIG_RETRY_MS` | 2000ms doubling to 60000ms |
| Radar | `LD2454_ACK_TIMEOUT_MS` / `LD2454_RESTART_GAP_MS` | 1500ms / 1000ms |
| Radar (rev2) | `RADAR_ON_SETTLE_MS` / `RADAR_OFF_SETTLE_MS` | 5ms / 50ms (GPIO9 high -> radars powered / GPIO9 low -> radars off) |
| Radar (rev2) | `RADAR_MIN_ON_MS` / `RADAR_MIN_OFF_MS` / `RADAR_MAX_POWERUPS_PER_H` | 60000ms / 10000ms / 12 (the throttle applies to automatic OFFs only) |
| Radar (rev2) | `RADAR_OFFLINE_GRACE_MS` / `PARK_ACK_TIMEOUT_MS` / `RADAR_FAULT_CYCLE_MIN_MS` | 300000ms / 6000ms / 3600000ms |
| Radar (rev2) | `LD2454_BOOT_TIMEOUT_MS` / `LD2454_WARMUP_FRAMES` | 8000ms / 5 frames |
| Radar (rev2) | `LD2412_OUT_IGNORE_MS` / `LD2412_OUT_MIN_HIGH_MS` / `LD2412_STATIC_WARMUP_MS` | 3000ms / 2000ms / 12000ms |
| Radar (rev2) | `LD2454_STREAM_OFF_IDLE_MS` / `LEGACY_HEARTBEAT_MS` | 30000ms / 30000ms |
| Buttons (rev2) | `LADDER_MODE_MAX_MV` / `LADDER_POWER_MIN_MV`-`LADDER_POWER_MAX_MV` / `LADDER_IDLE_MIN_MV` / `LADDER_CONFIRM_MS` | 500mV / 1150-2150mV / 2600mV / 3ms |
| Spectrum | `SPECTRUM_FFT_LOW_SIZE` / `SPECTRUM_FFT_HIGH_SIZE` / `SPECTRUM_SPLIT_HZ` | 2048 / 1024 / 500 Hz (FFT points; bands below the split come from the long FFT) |
| Spectrum | the fixed look (bands, tilt, automatic gain, smoothing, peaks, solid 16-row bars, colours) | compile-time constants in `spectrum_dsp.h`, see *The fixed look* above |
| Spectrum | `SPECTRUM_ABS_SILENCE_MAG` / `SPECTRUM_ACTIVE_MIN_FRAMES` | 0.15 / 3 frames |
| Spectrum | `SPECTRUM_SLEEP_ENTER_MAG` / `SPECTRUM_SLEEP_EXIT_MAG` | 0.12 / 0.18 |
| Spectrum | `SPECTRUM_SLEEP_FADE_MS` / `SPECTRUM_WAKE_FADE_MS` / `SPECTRUM_FRAME_STALE_MS` | 2000ms / 250ms / 200ms |
| Spectrum | `AUDIO_SILENCE_TIMEOUT_MS` / `MIN_SPECTRUM_DISPLAY_MS` / `SPECTRUM_PRESENCE_OVERRIDE_MS` | 2000ms / 5000ms / 5000ms |
| Audio stream | `STREAM_HEADER_TIMEOUT_MS` / `STREAM_RX_TIMEOUT_MS` | 5000ms / 5000ms |
| Audio stream | `STREAM_READ_BURST_BYTES` | 2048 bytes per 1 ms tick |
| Audio stream | `STREAM_RETRY_MIN_MS` → `STREAM_RETRY_MAX_MS` | 2000ms doubling to 30000ms |

See `constants.h` for the full list. The board-revision-2 constants (the rows marked *rev2*, and the radar MQTT topics) are in `radar_constants.h`.

---

## Security Notes

- `secrets.h` contains live credentials (backup WiFi, MQTT, audio stream URL; the primary WiFi network is entered in the setup portal and kept in NVS) — keep it out of version control.
- MQTT is plain TCP on port 1883 (`MQTT_PORT`) without TLS, so the broker login and every command travel unencrypted on the LAN; anyone who can publish to the broker can drive the panel and the beeper.
- On rev2 the radar commands (`led_matrix_node/radar/...`) are as unauthenticated as the display commands: anyone who can publish to the broker, or reach `POST /api/radar` from the LAN, can switch the radars off, and a manual OFF persists across reboots until it is switched on again. There are no ACLs on the broker by design.
- The RLE icon generator (`RLE icon generator/`) saves the MQTT password only when its *Remember* box is ticked, and then in plain text in the browser's storage (see its README).
- The web UI (`/`, `/update`, `/api/reset-wifi`, and `/api/radar` on rev2) has no login: any device on the local network can flash firmware, reset WiFi or switch the radars off (e.g. with curl). Other *websites* are blocked by the Origin/Host guard above, but treat the LAN itself as trusted. The WiFiManager setup access point is open (no password) while it runs — only at boot, when the saved network doesn't connect; a link lost later never reopens it.
## License

The code of this repository is licensed under the Apache License 2.0 (see `LICENSE`). A firmware binary also contains third-party libraries, notably the GPLv3 licensed arduino-audio-tools: a distributed image has to be offered under GPLv3 terms as a whole. See `NOTICE`.

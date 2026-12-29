# Testing

Step-by-step checks for the firmware and the hardware, written to be followed later on any computer (macOS, Linux or Windows with Git Bash). Commands are for bash/zsh. The mmWave radars are a separate node with its own firmware (`radar_sensor`) and are not tested here.

## 1. One-time setup on a new computer

1. Clone and check out the work branch:

   ```bash
   git clone <repo-url> LedMatrixSensorNode
   cd LedMatrixSensorNode
   git checkout ld2454-zone-learning-p1
   ```

   Line endings and file modes are pinned in `.gitattributes` and in git itself, so a fresh checkout on macOS shows no changes (`git status` is clean). Do not `chmod` tracked files by hand: the scripts that need it are already executable in git.

2. Tools:
   - **Python 3.10+** (macOS: `brew install python`).
   - **PlatformIO Core**: `python3 -m pip install --user platformio`, or the PlatformIO extension in VS Code. The first build downloads the pinned platform (pioarduino 54.03.20) and the libraries.
   - **Mosquitto clients** for `mosquitto_sub` / `mosquitto_pub` (macOS: `brew install mosquitto`; Debian/Ubuntu: `sudo apt install mosquitto-clients`).
   - **KiCad 10** for the schematic.

3. Credentials: copy `include/secrets.example.h` to `include/secrets.h` and fill in the MQTT host, user and password, the audio stream URL and the optional backup WiFi. `secrets.h` is git-ignored; never commit it.

4. Broker password for the commands below, without putting it on screen or in the shell history (set it once per terminal):

   ```bash
   read -rs MQTT_PASSWORD; export MQTT_PASSWORD
   ```

## 2. PC-only checks (no hardware)

1. Host test of the spectrum core (`include/spectrum_dsp.h`, `src/spectrum_dsp.cpp`): band edges and bin mapping (the warped axis: 7 columns below 500 Hz, no band narrower than 1.5 bins, at 44.1 / 48 / 32 / 22.05 / 8 kHz), tilt, smoothing, the automatic gain (steady tone, loud bass with quiet treble at three loudness levels, steps up and down in level, silence, a signal below the floor, and its three moves: noise after music is not raised into view, a wake-up starts at 14 rows), peak steps, bar row mapping (solid bars, 0..16 rows), and a synthetic-tone chain, compared with reference values from the formulas in `tools/tests/spectrum_reference.py`. Needs a C or C++ compiler, `make` and Python 3:

   ```bash
   python3 -I -B tools/tests/spectrum_reference.py --check   # the reference header is up to date
   make -C test/host                                         # build and run (g++)
   make -C test/host CXX=gcc LANGOPT="-x c -std=c99"         # with only a C compiler (the sources are C99 / C++ compatible)
   ```

   Expected: `60144 checks, 0 failed` and `ALL PASSED`.

   Optional, about 20 s: `python3 -I -B tools/tests/spectrum_reference.py --music` runs music-like input (pink noise, a kick drum, a bass line) at -30, -18 and -6 dBFS RMS through the model of the chain as it was before 2026-11-25 and as it is now, and prints the mean bar height per column and how often a column shows 16 rows. Expected now: the same picture at all three levels (mean 9.0-9.1 rows, loudest column about 13 rows), 0 % of the ticks with a column at 16 rows (before: 74-100 % for the bass columns at -6 dBFS RMS). `--panel` (about 2 minutes) runs the test signals of section 8 through the same model together with the sleep logic (wake delay, settled columns, sweep, burst, level switch, noise after music, wake-up); the expected readings of section 8 are its output.

2. MQTT library and web update tests (a C++ compiler; the MQTT test uses AddressSanitizer):

   ```bash
   make -C test/host mqtt ota
   make -C test/host clean
   ```

   Expected: each test ends with `ALL PASSED`.

3. Button ladder model (board revision 2; standard library only). It mirrors the decoder in `src/display_manager.cpp`, reads its constants from `include/constants.h` and checks the source statements of both build variants; it does not run the C++:

   ```bash
   python3 -I -B tools/tests/ladder_model.py
   ```

   Expected: last line `ALL PASSED`, exit code 0.

4. Firmware build, both variants:

   ```bash
   pio run                              # current board (default_envs)
   pio run -e seeed_xiao_esp32s3_rev2   # board revision 2
   ```

   Expected: `[SUCCESS]` twice, no warnings from `src/` or `include/` (the `FFTReal.h` warnings come from the audio-tools library). If PlatformIO only installs packages and exits, run it again. The images are `.pio/build/<environment>/firmware.bin`.

   | Image | RAM | Flash |
   |---|---|---|
   | default (`seeed_xiao_esp32s3`) | 64932 B (19.8 %) | 1134666 B (36.1 %) |
   | rev2 (`seeed_xiao_esp32s3_rev2`) | 65180 B (19.9 %) | 1145366 B (36.4 %) |

   The flash size changes by a few bytes with the repository folder (build-folder paths inside the audio-tools assert strings).

## 3. Flashing

- **First time, or when OTA is not possible:** USB-C, then `pio run -t upload`. Serial log: `pio device monitor -b 115200`.
- **Over WiFi (OTA):** open `http://<node-ip>/`, choose `firmware.bin`, flash. Or from the command line:

  ```bash
  curl -F firmware=@.pio/build/seeed_xiao_esp32s3/firmware.bin http://<node-ip>/update
  ```

  The node answers `OK, rebooting` and restarts. The web page then shows the MD5 of the running firmware; compare it with `md5 -q .pio/build/seeed_xiao_esp32s3/firmware.bin` (macOS) or `md5sum` (Linux).

After flashing, check what the node publishes:

```bash
mosquitto_sub -h <broker> -u <user> -P "$MQTT_PASSWORD" -v -t 'led_matrix_node/#'
```

Expected: `led_matrix_node/sensors/status online` and `.../sensors/state` every 10 s. Under Home Assistant's device *Led Matrix Node* the firmware publishes CO2, Temperature, Humidity and Illuminance, with the same entity ids and history as before. Retained radar topics and configs of an earlier build may still be on the broker (README, *MQTT Topics*).

## 4. Hardware: board revision 2 (button ladder)

1. **Board rework.** Cut the trace from J8 pin 2 to GPIO9. The power / LED-off button (J8 pin 2) goes through R8 10 k to GPIO8; the mode button (J8 pin 3) stays direct to GPIO8; R2 is not fitted.
2. **Measure GPIO8** with a multimeter: idle about 3.3 V, mode button 0 V, power button about 1.65 V (about 1.8 V while the default image still enables the internal pull-up). With the default image on a reworked board the power / LED-off button does nothing (1.65 V is not a digital low); the mode button works as before.

## 5. Board revision 2 on the device: ADC buttons

> **WARNING: never flash the rev2 image on the unreworked (current) board.** Its buttons are wired separately: the rev2 firmware does not read the power / LED-off button on GPIO9 at all and decodes the mode button on GPIO8 as an analog ladder, without the internal pull-up. `pio run` and `pio run -t upload` without `-e` build and flash the **default** image only (`default_envs`). The web update refuses the other board's image; USB does not check. The rev2 image reports `"board":"rev2"` in `/api/ota/status`, the default image has no `board` field.

Do section 4 first.

1. **Flash the rev2 image.** By USB, `pio run -e seeed_xiao_esp32s3_rev2 -t upload`, or, on a node that already runs a rev2 image, over WiFi:

   ```bash
   curl -F firmware=@.pio/build/seeed_xiao_esp32s3_rev2/firmware.bin http://<node-ip>/update
   ```

   A node running the default image refuses this file over WiFi (it has no marker of its board), so the first flash of a reworked board goes over USB.
2. **Buttons on the GPIO8 ladder.** `curl -s http://<node-ip>/api/ota/status` shows `ladderMv`: idle about 3000-3300, mode button about 0, power button about 1650. The bands are `LADDER_*` in `include/constants.h` (mode up to 500 mV, power 1150-2150 mV, idle from 2600 mV); change them only if the real cable reads outside them. Expected: the mode button cycles the views, the power button blanks and wakes the panel, both pressed together act as the mode button, a button held during boot acts only after it is released and pressed again, and 600 presses (300 each, count them on screen) give 0 misdecodes and no double actions. No visible panel flicker while the buttons are polled and pressed.
3. **Default image regression.** Flash the default image on the current board (section 3): both buttons work, and there is no `board` field in `/api/ota/status`.

## 6. Line endings and file modes

- `.gitattributes` keeps text files LF in the repository and native in the working tree; the add-on (`ha-addon/`), shell scripts and Dockerfiles are always LF because they run on Linux.
- Executable scripts carry the executable bit in git (mode 100755). On Windows, set it with `git update-index --chmod=+x <file>` (Windows does not track it on disk); on macOS and Linux, `chmod +x` before `git add`.
- To check a checkout: `git ls-files --eol` (index column `i/lf` for text) and `git ls-files -s` (100755 for scripts). `git status` should be clean right after a clone.

## 7. Presence Map app on Home Assistant

The app in `ha-addon/radar_zone_learner` works with the radar node, not with this firmware. Installation, options and its own checks are in its [README](ha-addon/radar_zone_learner/README.md). Set its option `node_prefix` to `radar_node`.

## 8. Spectrum analyzer (fixed look): one test round, about 15 minutes

The analyzer has one fixed look (README, *Audio Spectrum Analyzer*): 24 bands 30 Hz - 16 kHz on a warped axis (7 columns below 500 Hz), tilt +3 dB/octave, smoothing 0.7, automatic gain (48 dB range, the loudest band at about 14 rows), solid bars of 16 rows, peaks 500 ms hold then falling, green/yellow/red. There are no options, MQTT keys or HA entities to test. Test with tones, so the expected result can be stated. Serve a WAV stream the node can fetch (the URL in `secrets.h`), for example with ffmpeg's built-in server (stops after one client; restart it for each tone):

```bash
# 1 kHz sine, mono, 44.1 kHz. ffmpeg's sine source has an amplitude of 0.125 = -18 dBFS; volume=12dB makes it 0.5 = -6 dBFS
ffmpeg -re -f lavfi -i "sine=frequency=1000:sample_rate=44100" -af volume=12dB -ac 1 -c:a pcm_s16le -f wav -listen 1 http://0.0.0.0:8000/stream.wav
# pink noise (no -af):  -f lavfi -i "anoisesrc=color=pink:amplitude=0.3:sample_rate=44100"
# sweep (no -af):       -f lavfi -i "aevalsrc='0.5*sin(2*PI*30*20/log(533.33)*(exp(t*log(533.33)/20)-1))':s=44100:d=20"
#                       (30 Hz to 16 kHz in 20 s, the same time for every octave, then the stream ends)
```

**Keep `-af volume=12dB` on every tone.** The sleep rule (unchanged) wakes the bars only when the 2 s average of the frame level passes its threshold, and a lone sine at ffmpeg's default -18 dBFS sits right on it: at 1 kHz the bars appear only after about 6 s, at 60 Hz never. At -6 dBFS every tone shows its first rows after about 0.6 s and is at full brightness after about 0.8 s (the sweep after about 1.1 s). The height no longer depends on the level, so louder is always fine. These ffmpeg lines were not run when this was written (no ffmpeg on that PC); the readings come from the model fed with the same signals (`spectrum_reference.py --panel`).

1. **Band positions.** A 1 kHz sine at -6 dBFS: columns 9 and 10 (counted from 0 on the left; 1 kHz is the edge between them), both 14 rows high as solid bars (no dark rows; green, then yellow, two red rows at the top), blue peak dots above them; all other columns at most 2 rows. The bars fade in over 0.25 s at 14 rows; they do not overshoot. 100 Hz: column 1 with 13 rows and column 2 with 14 (the bass FFT's bins are 21.5 Hz wide and the tilt favours the upper neighbour), column 0 about 9 rows. 60 Hz: column 0 with 13 rows, column 1 with 14, column 2 about 6. 250 Hz: column 4 with 14 rows, column 3 about 11, column 5 about 5. 500 Hz: columns 6 and 7 with 14 and 13 rows (the edge between the two FFTs). 10 kHz: column 21, 14 rows. Each tone is within +-1 column and +-2 rows of this; a tone that appears in several far columns, or never, is a fault.
   **Automatic gain.** The same tones at full scale (`-af volume=18dB`) settle at the same 14 rows. Switching between loud and quiet while the stream runs (`-af "volume=18dB,volume='if(lt(mod(t,20),10),1,0.25)':eval=frame"`: full scale for 10 s, 12 dB down for 10 s): on the way down the bar drops to about 10 rows, is at 12 rows after about 2 s, 13 after about 4 s and 14 again after about 7 s; on the way up it jumps to the top row for about 0.1 s and is back at 14 rows within 0.3 s. (A lone tone cannot be tested quiet: below about -18 dBFS it is under the sleep threshold and the bars stay dark or fade out, as before. Quiet music is the test for that, step 4.)
2. **Sweep.** The bars appear about 1 s after the start (the sweep is at about 40 Hz then). The bright column moves smoothly left to right at 14 rows, with no jump of more than two columns and no gap at columns 6-7 (about 500 Hz, the split between the two FFTs; it is there at about 9 s). Highest column at 2, 4, 6, 8, 10, 12, 14, 16, 18 s: 1, 2, 3, 5, 8, 11, 14, 17, 20. So the 7 bass columns (30-500 Hz) take the first 9 of the 20 seconds, although that range is 4 of the 9 octaves: about 1.7 columns per octave in the bass, 3.4 above 1 kHz.
3. **Noise.** Pink noise: all 24 columns lit at about the same height, 12-13 rows (the tilt makes pink noise flat); no step between columns 6 and 7 (about 500 Hz, the split between the two FFTs). White noise (`color=white`) rises from about 5 rows on the left to about 14 on the right. The height does not depend on `amplitude`. Silence (stop ffmpeg): the bars fade out over about 2 s, and the previous view (the clock) returns about 5 s after the audio stops being active (`SPECTRUM_SILENCE_HOLD_MS`). If your source keeps sending a noise floor instead of digital silence (an analogue input, some lossy codecs), pause real music on it: the bars drop within 0.3 s and nothing may creep back up in the treble columns during the following seconds, until the clock returns.
4. **Smoothing and peaks.** A full-scale tone burst, 0.5 s on and 1 s off (`-af "volume=18dB,volume='if(lt(mod(t,1.5),0.5),1,0)':eval=frame"`; a quieter or shorter burst stays under the sleep threshold and shows nothing): the bar rises and falls within a few frames (smoothing 0.7: a fall of about 0.2-0.3 s; the automatic gain does not hold it up); the peak dot stays at the burst's height for about 500 ms, then falls faster and faster (gone about 0.35-0.4 s after the hold ends, like the dots before the port). The bar touches rows 15-16 for the first 0.1-0.2 s of each burst and then stands at 14: during the silent second the reference has sunk a little.
   **Music.** Loud and quiet tracks, or the same track at different stream volumes, fill the panel alike: the loudest columns around 12-14 rows, the left (bass) columns not stuck at 16 rows, mids and highs clearly visible. After a loud passage ends, a quiet one grows back to full height within a few seconds. A new track after a pause long enough for the clock to return fades in at its normal height, with no flash to the top row and no peak dot stuck on row 16.
5. **No options.** `mosquitto_sub -v -t 'led_matrix_node/spectrum/#'` shows nothing after a reconnect, no `spectrum_*` entities appear in Home Assistant (remove retained ones from an earlier build with an empty retained publish on their `homeassistant/<component>/Led_Matrix_Node_{id}/spectrum_<key>/config` topics), and the node's other MQTT behaviour (sensor states every 10 s, display commands) is unchanged.
6. **Load.** With a stereo 48 kHz stream of music (the largest normal case): no flicker of the panel (the MatrixEngine must not be disturbed), the clock returns after the music stops, `mosquitto_sub -v -t 'led_matrix_node/#'` keeps delivering the sensor states every 10 s, no watchdog reset in 30 minutes. Note the free heap and the `StreamIngest` stack high-water mark (8192 B) once.

Not verifiable on a PC: the panel's look, the CPU load on both cores and the free heap. The numbers in steps 1-4 follow from the formulas (host test) and were not seen on the real panel when this round was written: correct a figure here if the panel shows something different and the host test still passes.

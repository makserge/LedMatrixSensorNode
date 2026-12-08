# Radar Zone Learner 0.7.4: testing from everyday life (no hand tasks)

Written 2026-11-30 after the 0.7.1 hand test (`Radar_Zone_Learner_0.7.1_Test_Report.md`): hand tasks in front of a real radar cannot be scored,
because the radar drops a person who sits still. So the test now comes from your normal days. The app counts its own quality every day, saves
the radar frames of the day once a night, and the PC reads them. You do nothing except look at one line, at most once a week.
This page replaces `TEST_ROUND_0.7.2.md` (kept for the record). `TEST_INSTRUCTION.md` stays valid for the optional hand tests.

## 1. One-time setup (10 minutes)

1. Update the app to **0.7.4** (Settings > Apps > Radar Zone Learner > Update; or reinstall from the GitHub repository on the test instance).
2. Open the learner device and look at the switch **Daily export**. It must be **ON** (it is on by default and keeps its position over
   restarts). While it is on, the app also records the radar frames continuously (rolling capture); that is intended.
3. The next morning, after about 04:00, check that a folder exists in the Home Assistant share:
   `\\<address of Home Assistant>\share\radar_zone_learner\daily\<yesterday's date>\` (for the first test instance `\\192.168.8.233\share\...`).
   The share is the Samba add-on's share called `share` (Settings > Apps > Samba share must be running); inside Home Assistant it is `/share`.
   The folder holds `capture-*.jsonl`, `state.json`, `quality.json` and `README.txt`.
4. In the status attributes of the learner (Tools > States, the learner status entity) look for `daily_exports` (1 after the first night) and
   `daily_export_refused` (0). If the folder or the counters are missing the next morning: send me a screenshot of the status attributes.
5. On the PC, once: `python -m pip install paho-mqtt` and set `RZL_MQTT_HOST`, `RZL_MQTT_USER`, `RZL_MQTT_PASSWORD` in your own shell (never in a
   file; see `autotest/README.md`).

## 2. What happens by itself every day

* **All day**: the learner counts, per zone, how many times it turned on and off, how many of those were very short, how often it turned off
  and on again within 30 s (a flip), how it turned off (it saw the person leave / the hold timer ran out / the track vanished at a door), how
  long a person was missing inside the zone, and how long the zone was occupied. These are the `zone_quality_today` attributes.
* **Night (as before)**: the nightly learning run; its tuning line now also carries the pooled quality counters (no zone ids).
* **At about 04:00**: yesterday's counters become `zone_quality_yesterday`, and the app writes the daily folder to the share (the day exported is
  yesterday). The newest 7 daily folders are kept; older ones are removed by the app itself, so the share cannot fill up.
* Nothing is sent anywhere and nothing changes in your home. The folder holds radar detections (positions): it stays on your share, and the
  report that is made from it holds counts only.

## 3. What you do, at most once a week (2 minutes)

On the PC, from the repository:

```
python -I -B ha-addon/radar_zone_learner/replay/daily_report.py \\192.168.8.233\share\radar_zone_learner\daily --out C:\rzl\report
python ha-addon/autotest/live_check.py --quality-only
```

Read the last line of the first command. It is one of:

* `VERDICT: OK` - nothing to do.
* `VERDICT: WATCH` - slightly off; nothing to do unless it is there again next week.
* `VERDICT: CHECK` - read the flags listed under it; if the advice says so, send me the daily folder named in the flag.

`live_check.py --quality-only` takes a few seconds, changes nothing, and prints WARN lines only (it never fails): the app's own numbers for
yesterday and today, whether `daily_exports` went up since the last run, and `daily_export_refused`.
The same two commands, written to one text file, are `ha-addon/autotest/daily_check.ps1` (or `.cmd`); its header shows how to schedule it
with Task Scheduler (a one-line `schtasks`). Scheduling it is optional and is not done for you.

Files written by the report, in `--out`: `daily_report_<date>.md` and `.json` (every kept day, thresholds table first, flags, verdict last)
and `trend.csv` (one row per day, opens in Excel).

## 4. The thresholds: what each flag means and what to do

Every flag is a WARN. Nothing fails, nothing is switched off. The numbers live in `ha-addon/autotest/thresholds.py`, used by both commands.

| Flag | Fires when | In plain words | You do |
|---|---|---|---|
| `flips` | more than 24 flips per occupied hour (0.7.3 text: 6) | the zone turns off and straight on again: a light would flicker | send me the daily folder |
| `short` | more than 70 % of the periods last under 10 s (from 5 periods; 0.7.3 text: 20 %) | passers-by or noise switch the zone on | send me the daily folder |
| `gap` | `gap_max_s` above 120 (0.7.3 text: 15) | the radar lost a person inside the zone for longer than the zone's own clear delay allows | nothing; send the folder if it comes back |
| `ghost` | at least 60 periods a day, at least 70 % of them under 10 s, and occupied under 1 h a day | ghost zone: probably a reflection or a mark made on a ghost | remove it in the review device (Advanced list > Remove zone); its flips and short flags are then not repeated |
| `lost` | any frame lost in steady state | the stream from the node has holes (Wi-Fi, broker) | nothing unless every day |
| `hold` | more than 50 % of the leaves came from the hold timer (from 4 leaves) | the zone clears by timer, the app rarely sees you leave | nothing unless every week |
| `occ` | a zone occupied more than 20 h in a day | a ghost target or a stuck zone | send me the daily folder |
| `unused` | a zone used yesterday had no occupancy at all | you were away, or the zone broke | nothing if you were away |
| `export` (live check) | last export older than 36 h, or `daily_export_refused` above 0 | the nightly export did not happen | check that the switch is ON and the share works |
| `crosscheck` | three or more app counters differ from the offline replay | the app's counters and the replay of its own frames disagree | send me the daily folder once |
| `baseline` | a metric outside median +- 3 median absolute deviations of your first week | this day is unlike your normal days | nothing if it was an unusual day |

`CHECK` appears for `flips`, `short`, `gap`, `ghost`, `occ`, `export` or three baseline flags; the others give `WATCH`. The verdict is that of the newest day.

### Where the numbers come from (0.7.4)

The first limits (6 flips an hour, 20 % short, 15 s gap) were guesses and flagged every real day. They were recalibrated from 7 real days
of the owner's radar (2026-11-29 to 12-05; counts only are kept here), by replaying the days through the 0.7.4 rules with
`replay/real_day_sweep.py --chain --gaps` (one real zone, `l0001`; one false zone made by a 'Mark spot here' press with nobody present,
`l0002`, the ghost example):

| Number (real zone, one day each) | 0.7.3 rules | 0.7.4 rules | Old limit | New limit |
|---|---|---|---|---|
| flips per occupied hour (floor 0.5 h) | 6.6 to 30 (median 19.6) | 5.5 to 18 (median 11.5) | 6 | **24** |
| share of periods under 10 s | 0.21 to 0.59 (median 0.38) | 0.19 to 0.60 (median 0.40) | 0.20 | **0.70** |
| `gap_max_s` (the app's counter / the replay) | 30 to 51 / 23 to 61 | 40 to 73 (replay) | 15 | **120** |
| hidden spells of the zone (the last 50) | median 6 s, p90 17 s, max 27 s | the same list | | |
| periods a day / occupied hours | 17 to 33 on 6 days, 280 on the heavy Saturday / 0.2 to 1.8 h, 6.4 h on Saturday | 15 to 27, 178 / 0.2 to 1.8 h, 7.0 h | | |

Reasoning. A real zone is still lost by the radar for up to about 100 s while a person sits (the 7 days: the replayed `gap_max_s` of the real
zone is 40 to 73 s, bounded by the zone's own clear delay of 40 to 100 s), so a gap limit must lie above the clear delay: 120 s. A real zone
turns on and off again within 30 s (a flip) 5 to 18 times per occupied hour even with the 0.7.4 rules, and 40 % of its periods are under 10 s
(a person at the zone edge, a pass), so the limits are set about one third above the worst real day: 24 flips an hour and 70 % short. The
false zone does 56 to 146 flips an hour and 72 to 91 % short periods a day (60 to 252 periods, 0.25 to 1.6 h occupied): both limits flag it
and the new `ghost` flag names it. The limits are **WARN-only** and not final: they flag a zone that is much worse than the owner's real
one, not a good zone. The heavy Saturday (1488 tracks, 6.4 h occupied, 280 periods) is a real day: see section 5 for weekdays against weekends.

## 5. The first-week baseline (once, after 7 days of exports)

After the share holds 7 daily folders (about a week after setup):

```
python -I -B ha-addon/radar_zone_learner/replay/daily_report.py \\192.168.8.233\share\radar_zone_learner\daily --out C:\rzl\report --make-baseline --baseline C:\rzl\baseline.json
```

This writes the median and the median absolute deviation of every metric over those 7 days. From then on add `--baseline C:\rzl\baseline.json`
to the weekly command: a metric that leaves median +- 3 median absolute deviations is flagged `baseline`. Copy the 7 daily folders somewhere
before the app removes them if you want to keep them as reference. If your life changes (guests for weeks, a trip), make a new baseline later.

**Weekdays against the weekend (0.7.4).** A week of 7 days holds 5 weekdays and 2 weekend days, and a weekend day can be very different (the
owner's heavy Saturday: 6.4 h occupied against 0.2 to 1.8 h on the other days, 10 times the periods). The baseline is made from all 7 days
as before; the simplest honest handling is a warning, not a second baseline from 2 days: `--make-baseline` writes `weekday_days`,
`weekend_days` and `mixed_week` into the baseline file and prints a `WARNING` line when the week mixes both, and every later report that
uses the file repeats it in the note under the title. Read a `baseline` flag on a Saturday or a Sunday (`occ_h`, `periods`, `enters`,
`tracks`, `frames_per_h`) with care and trust it only when it comes on several days. For a better baseline copy the daily folders before the
app removes them and make the baseline from two full weeks.

## 6. What is verified automatically, and what only everyday data can show

On the PC, without a radar and without a broker:

* the add-on's unit tests (`python -I -B -m unittest discover -s tests -t .` in `ha-addon/radar_zone_learner`), including the quality counters,
  the export and `tests/test_daily_report.py` (the report on synthetic daily folders: numbers, flags, baseline, privacy);
* the rule scenarios `replay/p6_rules.py` (a still person with dropouts, walk-out latency, passes, Mark with nobody, outages);
* the simulated-node suite `ha-addon/autotest` (`python run_all.py`; the active run needs the prefix change described there).

Only everyday data can show: how often the real LD2454 drops a still person in YOUR rooms, how the zones behave with your real routines (sleep,
cooking, guests), whether flips and short periods stay rare over weeks, whether the node's Wi-Fi link loses frames, and whether the nightly
learning keeps its zones. That is exactly what the daily counters, the capture statistics and the trend measure.

## 7. The only manual tasks left

1. **Answer the learner's suggestions** in the review device when it asks (a few times in the first weeks). That is normal use, not a test.
2. **Delete old exports when done**: when the test is over, switch **Daily export** OFF and delete `\\...\share\radar_zone_learner\daily` and any
   old `export-*` folders.
3. **One optional 10-minute check, whenever convenient** (skip it freely): sit in one of your learned zones for 10 minutes the way you normally
   do (reading, phone), then leave the room. Write down the clock time. If the next verdict is `CHECK`, send the daily folder and that time; it
   lets me find that stretch in the capture. A capture of the empty room is NOT needed: the 'Mark spot here' rule stays unchanged.

## 8. Limits of this plan

The report's counters for gaps are approximate: the replay does not know the app's internal track timing, so `gaps` and `gap_max_s` may differ
slightly between the app and the replay (the cross-check tolerates that). A day with a node reboot or an app restart has a few lost frames by
nature; one such day is not a problem. The thresholds are first guesses and WARN-only; after the first weeks they are tuned from your own `trend.csv`.

## 9. Testing a change on your own real week: `real_day_sweep.py` (0.7.4)

The daily folders hold the radar frames of your real days, so a change to the rules can be tried on them without waiting a week. On the PC
(copy the daily folders somewhere first if you want to keep them; the tool only reads):

```
python -I -B ha-addon/radar_zone_learner/replay/real_day_sweep.py \\192.168.8.233\share\radar_zone_learner\daily --utc-offset-min 60 --chain ^
       --variants base old-delay leave:3of3 fixed:90 --zones l0001 --out C:\rzl\sweep
```

* `--variants` names the rules to compare; the first is the baseline of the 'extra on-time' column. `base` is this version, `old-delay` the
  0.7.3 learned delay (p95), `old-leave` the 0.7.2 leave rule, `leave:KofN` a leave rule, `fixed:SECONDS` a fixed clear delay in every zone
  (`fixed:90@l0001` in one), `p6:key=value,key=value` any P6 parameter; join parts with `+` (`old-delay+leave:3of3` is the 0.7.3 behaviour).
* `--chain` replays all days in order in ONE learner, so the learned delay is learned by each variant's own rule night after night, as in
  the app. Without it every day is replayed on its own from the state of the day before.
* The table per variant gives, for every zone, periods, short periods, flips, bounces (an edge leave followed by an enter into the same
  zone within 5 s), hold leaves, edge leaves, occupied seconds, the extra on-time against the first variant (what the lights cost) and the
  mean and 95th percentile of the delay the learner had in force. `--gaps` adds the radar gaps (slower). A change is good when periods,
  flips and bounces fall and the extra on-time stays small (the 0.7.4 rules: minus 30 % periods, minus 36 % flips, plus 6.6 minutes a day).
* About 70 s of PC time for 7 days and one variant; `--jobs 2` runs two variants at the same time.
* The output holds counts and zone ids only. The raw folders stay private: do not attach them anywhere.

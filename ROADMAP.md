# JKS roadmap

## Done: Phase 1 (foundation) and Phase 2 (print lifecycle) = JKS Macro 0.1.0, extended in 0.2.0 and 0.3.0

- Loader, update-safe `jks_user/` folder, defaults plus user override by section merge
- Popup builder (Mainsail/Fluidd prompts, numbered console fallback, `JKS_PICK`)
- Hardware detection: kinematics, probes, leveling, mesh, chamber, filter fan, LEDs, beeper, sensors, MMU / multi-tool, base PAUSE/RESUME/CANCEL names
- Opt-in print and toolhead aliases
- Engine bridge commands plus Macro explainer popups
- `_JKS_PRINT_START` stage chain: preflight → heat → soak → level → mesh → heat → purge → finish
- Material, nozzle size and nozzle type mismatch guard, abrasive-filament guard, thermistor sanity check, contact-probe 150 °C rule
- Chamber/bed soak with live popup and Skip, adaptive mesh, adaptive purge line
- Pause / resume / cancel, nozzle cool-down while paused, exclude-object menu
- Load / unload / M600 / cold pull / set material / set nozzle
- Air filter during and after print, auto power-off
- Full nozzle list: material, style (CHT, high flow, Volcano), max flow, your own nozzles (`_JKS_ADD_NOZZLE`). Style speeds up the purge
- Calibration wizards (`JKS_CALIBRATE`): hardware check, PID, extruder, leveling and mesh, Z offset and babystep save, axis twist, input shaper, skew, and per-material temperature tower, PA lines, flow squares, retraction towers and max flow, drawn by JKS itself. Ideas and maths taken from Calibration_Hub
- Happy Hare: slicer tool data passed with `MMU_START_SETUP` / `MMU_START_CHECK` in Orca, JKS pause popup on Happy Hare pauses (`user_pause_extension`), gate material check at print start
- Park picker (back / front / centre / here, for pause and end of print)
- Build plates with a Z offset each (`_JKS_PLATE`, Orca `[curr_bed_type]`)
- `_JKS_EXPORT_DIAGNOSTICS`
- First-time setup wizard (`JKS_SETUP`)
- Layer actions (pause / temp / fan / speed / flow / any command at a layer), Mainsail pause-at-layer
- Opt-in slicer G-code aliases (M900, M141/M191, M201/M203/M205, G27, M701/M702, M601/M602) and temperature offset / fan scaling
- Per-print switches (`MESH=`, `LEVEL=`, `PURGE=`, `SOAK=`, `PLATE=`), user stage hooks, settings popup
- Saved mesh per build plate; pausable and stoppable test prints; tick-box picker for steps done before JKS

**Rule: JKS Macro gets everything a macro can do.** The tiers are "works on any printer" and "more automatic on a printer that can run a Python extra", not free and paid. JKS Engine only holds what needs Python.

## Then: Phase 3, JKS Engine

Design settled 2026-12-06 (Claude + Gemini brainstorm).

**Shape: a standalone daemon, not a Klipper extra or Moonraker component.**
- Its own repo/folder (`~/jks-engine`), own `[update_manager jks_engine]` block, talks to Moonraker over its websocket (JSON-RPC). Never touches Klipper's or Moonraker's folders, so no "dirty" updater and no Klipper boot failure if it vanishes.
- Can run on the printer (systemd unit on Debian; `/etc/init.d` procd script on the Sonic Pad) **or on another box** (home server) pointed at one or more printers. One daemon can serve Larry and Chris.
- A Klipper extra was rejected: a slow network call blocks the reactor ("Timer too close"), vendor forks change internals, and a firmware wipe leaves a `[jks_engine]` section that stops Klipper booting.
- Remote-safe rules: read logs via Moonraker HTTP (`/server/files/logs/klippy.log`, Range for the tail), never local disk; reconnect with backoff and re-query state; keep Engine's own data on the Engine host.
- **Change from the old plan:** the bridge macros call `_JKS_ENGINE_*` commands that a Klipper extra would have registered. Those need rewiring to the `_JKS_STATE` + remote-method handshake below.

**Handshake (heat-window sync).** Klipper renders a macro's whole template before it runs, and `virtual_sdcard` keeps reading the file once a macro returns, so no wait loops and no `delayed_gcode` watchdogs.
1. Stage 1 (`_JKS_PRINT_START`): bump `request_id` in `_JKS_STATE`, call the Engine remote method (`action_call_remote_method jks_sync`) with event, filename, request_id. Heat to a safe soak temp (`M190`/`M109`).
2. Engine answers during heat-up: writes values into `_JKS_STATE` with `SET_GCODE_VARIABLE`, then `ack_id = request_id` and `engine_version`.
3. Stage 2 (`_JKS_PRINT_START_2`, rendered after heating): if `ack_id == request_id` use Engine values (adjust bed/nozzle to final temps), else fall back to slicer/Macro defaults. Hot restarts (near-zero heat window) just fall back; harmless.
- Every Engine-only feature checks the ack first. Macro never needs Engine.

**What Engine does (only what needs Python):**
- Spoolman sync, including the active Happy Hare gate's spool on Chris; write usage back if Moonraker isn't already.
- Read the slicer settings from the gcode header via `/server/files/metadata` (filament type, nozzle, first-layer temps, max volumetric speed) so stock slicer start gcode works.
- Automatic speed test (idea from Nozzle's Ender 6 script): home, read the motor step counts with `GET_POSITION` (from `gcode_store`), run the move, home again, compare - no mark to check by eye, so it can run unattended. Ladder acceleration then speed, stop a level after two fails in a row, suggest about 85% of the last clean result. Uses the per-motor paths from the Macro test (X / Y, CoreXY A / B diagonals, AWD one-motor-alone, delta towers). Tolerance: one full step with physical switches, looser for sensorless homing. A big loss (tens of mm) means a slipping pulley or jumped belt rather than a skipped step - say so.
- Crash diagnosis: on `webhooks.state` shutdown/error, tail klippy.log, match common faults, and print a plain-English cause to the console.
- Later: learn heat-soak time from past prints (ambient/bed/chamber vs Z drift).

**Moved to Macro instead** (doable with `save_variables`): Z offset per plate+material, abrasive-weighted nozzle wear, and the volumetric flow limit `V = Q / (w × h)` via `SET_VELOCITY_LIMIT`.

**Engine 0.1 build order:** websocket client (reconnect, API key, multi-printer config, remote method, ack) → gcode header reading → Spoolman + HH gate → crash diagnosis.
**Left out of 0.1:** heat-soak learning (needs history), PA/flow curves, any web UI (console only), and Engine never rewrites printer.cfg / `SAVE_CONFIG` (overrides stay in `_JKS_STATE` only).
**Details from the full chat:**
- Stage 1 heats the bed to target but the nozzle only to a 150 °C no-ooze standby; Stage 2 sets the final nozzle temp just before the purge (also avoids ooze during probing).
- On Chris, Stage 2 must run before Happy Hare's `MMU_START_LOAD_INITIAL_TOOL` so the right gate's values are in place.
- 0.1 should quietly log bed/chamber/ambient temps and Z drift per print, so 0.2 has real data for soak learning.
- One daemon, many printers: one session per printer in `jks_engine.toml`, `printer_id` on every stored record, optional `api_key` for Moonraker auth.
- Crash bundles saved per printer on the Engine host (`crashes/<printer_id>/`).
**Checked 2026-12-07:** the Sonic Pad's Moonraker (Larry, v0.10) and Chris's (v0.11) both accept an outside client registering the `jks_engine` remote method.

**Built so far (engine/jks_engine.py, 0.1.0, not released):**
- Websocket client (stdlib only, Python 3.7+), reconnect with backoff, API key, many printers from one daemon (`jks_engine.cfg`, INI rather than TOML because Python 3.7-3.10 have no TOML reader).
- Handshake: `_JKS_ENGINE_HELLO VERSION FEATURES`, `_JKS_ENGINE_BYE` when Engine stops, and `_JKS_ENGINE_ACK` after each button (`[delayed_gcode _JKS_ENGINE_WATCH]` drops Engine after 10 s of silence while the printer is idle). The 5-minute heartbeat went in 0.3.1: Moonraker keeps every command in the console history, so it filled it, `_JKS_ENGINE_SAY`, `_JKS_ENGINE_PING`, and `_JKS_ENGINE_CALL` which hands a button to Engine only when Engine lists that feature (else the Macro teaser).
- Typo catcher (proven on both printers from the PC) and crash explainer (proven on Chris's real ERCF undervoltage log), crash notes in `crashes/<printer>/`.
- `engine/install.sh`: systemd service (crontab @reboot without systemd), moonraker.asvc, `[update_manager jks-engine]` when cloned with git (the name must match the service or Moonraker refuses it). Installed and running on Chris 2026-12-08.
- 0.2.0: Spoolman - not-enough-filament check at print start and every 2 min (file `filament_total` minus `filament_used` against the spool's `remaining_length`), material mismatch warning, `_JKS_SPOOL_SET` picker, spool sets the loaded material (not on an MMU), `--dry-run`. Happy Hare's own `spoolman_support: push` keeps the active spool in step on tool changes.
- 0.3.0: slicer check - on upload, at print start and on `_JKS_SLICER_CHECK`, reads the file's start (512 KB) and the slicer's settings block at the end (160 KB) over HTTP Range, and pops up when JKS won't run right. Tried on the real files on Chris and Larry 2026-12-08: old `_PRINT_START_PHASE_INIT` / `PRINT_START_SET` and a `JKS_PRINT_START` (no underscore) start caught, JKS-sliced files pass. Macro side: first-run "Is your slicer set up?" popup, and `_JKS_PRINT_START` treats missing or `[unfilled]` values as missing and falls back to the material's temperatures.
- Automatic speed test: built in 0.4.8, needs its first real run.

## Calibration and tuning: the full list

Goal: every calibration and tuning test a Klipper printer can do, in JKS. Macro if a macro can do it (draw the test, ask for the pick, save it); Engine only for what needs Python (reading sensor data, files, logs). Results the slicer has to carry are checked by Engine in each file (`calibration_tips`).

**In JKS now (Macro):** hardware check (motor buzz, live endstops and probe, probe accuracy), PID (nozzle and bed), extruder 100mm test, bed level (screws tilt, Z tilt / QGL) and full mesh, Z offset (paper test, save babystep), plate Z offsets, axis twist, input shaper (accelerometer, or a printed ringing box), max speed and acceleration, skew, and per material: temperature tower, pressure advance lines, flow squares, retraction towers, max flow, bridging (flow, then speed - 2026-12-10).

**Added 2026-12-10 (16. More material tests, 17. More printer checks):** first layer patches with live babystep, retraction speed towers, overhang and fan, minimum layer time, PA tower, PA smooth time, size and elephant foot, hole sizes, ironing flow, filament diameter, corner speed (SCV), sensorless homing, endstop phase, heat soak time, bed flatness report, fans and heaters, second nozzle offset (IDEX vernier), Happy Hare calibration steps. Engine 0.3.3 checks the slicer-only results in each file. None printed on a real printer yet.

**0.4.0 (2026-12-10), public beta:** purge modes `line` / `flush` / `both` / `none` (flush into a bucket at `flush_x`/`flush_y` or a pad in the bed corner away from the print); `hh_spoolman_mode` switches Happy Hare's Spoolman sync on after Moonraker is up (no boot error); top-level `install.sh` links `jks/` to the git clone and adds one `[update_manager jks]` (restarts Klipper and Engine). Chris and Larry run from the clone. Beta tester guide: docs/BETA_TESTING.md.

**Engine 0.4.3:** `[update_manager jks]` restarts only Klipper (Moonraker refuses `jks-engine` there: a warning in Mainsail); Engine restarts itself when its file changes, not during a print. `jks_update_entry.py` drops services Moonraker won't take.

**0.4.1 (Macro) / 0.4.2 (Engine), 2026-12-10.** **Test files:** every Calibrate print test is also a G-code file (`test_files/`, linked to `gcodes/JKS_tests`). The file starts the test with `FILE=1`, then 400 `_JKS_CAL_RUN` lines each draw the next part, so Klipper times it and counts filament, and Pause / Cancel work like any print. Happy Hare gets `MMU_START_SETUP` / `MMU_START_CHECK` / `MMU_END` in file mode. Tests from the menu time themselves and count filament from the toolhead. Engine 0.4.2 passes test files in the slicer check. Tests unload Happy Hare at the end (its `unload_tool`).

**0.4.2 (Macro) / 0.4.4 (Engine), 2026-12-11.** `START` / `STEP` for minimum layer time, overhang fan, PA smooth time, corner speed and ironing. Minimum layer time: `KIND=fast` (5 to 1 s, new test file), speeds now count corners, the Z move and retraction, that test and corner speed use `max_velocity` and the hotend's flow limit instead of a fixed 120 mm/s, bands the printer can't reach are left out, and "Never slow down (0)" is offered when the quickest band is 1.5 s or less. Engine: layer time tips know when slowing down is switched off in Orca, and warn from 0.5 s difference.

**0.4.3 (Macro), 2026-12-11.** The groove that marks each band on the test boxes is now only in the middle third of each side. It used to go right round, and the corners just above it curled, so band 1 always looked best. Pressure advance lines and smooth time run at `cal_accel` (5000 mm/s2, in the settings file) instead of `max_accel`: at 25000 the corners were over before pressure advance could act, and every value looked the same.

**0.4.4 (Macro), 2026-12-11.** New corner speed test, using the method of OrcaSlicer's cornering test (credited in the README): an 80mm box with one spiral wall and 5 pointed teeth, corner speed rising every layer, a small dent in the side walls every 5mm to read the height. The old 30mm box printed a layer in 1.8 s and got worse going up even with the same corner speed in every band. Each turn now takes 4 s or more, at `cal_accel`. A check print with a 3 s pause after every layer confirmed it was heat. The smooth time box is now 50mm for the same reason.

**0.4.5 (Macro and Engine), 2026-12-11.** Groundwork for the rest of the Engine list. Calibration results are always saved by Macro first, and Engine only gets a copy (before, an Engine with the `calibration` feature would have replaced Macro's save). An updated Engine waits for JKS tests and for anything else Klipper is running, not just prints, before it restarts itself. Soak history: one line per print (temperatures, bed power, Z offset, mesh, stage times) and per heat soak test in `soak/<printer>.jsonl`. A normal print doesn't probe twice, so it has no real Z drift: only the heat soak test measures that.

**0.4.6 (Macro and Engine), 2026-12-11.** File checks for flow ratio (warns when the slicer's ratio and JKS's saved flow would multiply), max volumetric speed and nozzle temperature (not on Dynamic Flow Temp files, and not at print start, where Macro says it). On a multi-tool file the first tool's filament is checked. `_JKS_EXPORT_DIAGNOSTICS` also saves a file through Engine. Nozzle wear is a Macro feature now: metres and hours per nozzle, saved when a print ends however it ended, with a reset for a new nozzle.

**0.4.6, I changed something (Macro):** `jks/maintenance/swaps.cfg`. Pick the swapped part: the steps it affects are taken out of `jks_cal_done` and kept in `jks_swap`, so a step is done as soon as its normal test ticks it. Plate Z offsets and soak times that no longer fit are put aside (Undo brings them back) and saved meshes are ignored until the mesh step is done. Print start stops only while a Z offset step is left. Engine marks the swap in the soak history.

**0.4.7, flow guard and smart soak (Macro, both off by default):** `flow_guard` caps the speed for a print at max flow / line area and gives it back on end, cancel or the next start. `smart_soak` compares the bed power of the last 90 s with the 90 s before and starts when they are within 0.03. Checked against real Z readings on Chris (350 mm bed) and Larry at 60C; hotter beds still need a test.

**0.5.1, Find my printer size with bed edges (Macro and Engine):** X and Y now take three readings, one axis at a time with the other near the middle (many printers can't reach the 0,0 corner): bed edge on the 0 side (should read 0, else everything shifts together), bed edge on the far side (bed size for the slicer) and the hard end. position_max is never set under the Happy Hare cutter's press-in spot or the JKS purge bucket. Several printer.cfg options change in one go (cfg_set SET=). `JKS_FIND_SIZE AXIS=X` goes straight to that axis. 2 mm clear now rounds the safe way for negative numbers too. Not yet run on a real printer.

**0.5.0, input shaper in words (Macro and Engine):** `jks/calibrations/shaper.cfg`. Step 7 with an accelerometer goes through Engine when it has the `shaper` feature (older Engine: plain SHAPER_CALIBRATE as before). Engine runs SHAPER_CALIBRATE, reads Klipper's fitted shapers and pick for each axis, and says in words which shaper, what it does, how much ringing is left, the max_accel it allows against printer.cfg's, a lighter shaper when it is nearly as good, two strong peaks in the csv (something loose), and under 30 Hz. Saved as `jks_shaper_auto`; Save and restart uses SAVE_CONFIG. Not yet run on a real printer.

**0.6.1 (Engine and Macro), speed curve made closer to printing** (after Larry's first run, 12-22: no limit at all up to 800 mm/s and 7000 mm/s2, 45 minutes, yet Larry skips in prints, and the final check barely moved the bed): on a bed slinger X and Y climb together on 45-degree diagonals (Klipper's limits x1.41 so each motor gets the tested speed and acceleration), about half the tries; the homing count says which motor slipped and the other climbs on alone, and the result says which gave up first. The final check is now diagonals at full effort, then print-like moves: bed-direction zigzag rows, Y jabs of 40/20/10/5 mm and 12 mm turns, where the bed reverses at full acceleration again and again. If nothing gives up anywhere, nothing is offered for printer.cfg or Orca and no curve is saved (the first run offered 726 / 5600). The user ruled out a long heat run: better moves, not more of them. Simulator only.

**0.6.0 (Engine and Macro), speed curve:** a new automatic speed test, `Speed curve (Orca + printer.cfg)` in the speed test menu (needs Engine 0.6.0, feature `speed_curve`). Motors lose torque as they spin faster, so one max_velocity and one max_accel is too simple. For each motor on its own, at speeds from about 30% of max_velocity up (x1.35 each step, never faster than the bed length allows), it climbs acceleration (x1.25) until steps are lost; any loss counts, even if the retry is clean (the old test let a one-off pass, part of why it found no limit while Larry still skipped in prints). 20% is kept back and the curve never rises with speed. The travel point is the one that does 10/30/80/150 mm moves fastest. It must then pass 8 rounds of both motors together plus short moves (Ellis's torture idea: warm motors); if not, the whole curve drops 15% and it tries again. The travel point is the printer.cfg ceiling (same two yes presses and .bak). The curve and the shaper's max_accel are saved as `jks_speed_curve` for JKS Orca Sync 0.3.0, which sets travel, outer wall (shaper limit), inner wall and infill speeds and accelerations (speeds capped by max flow). Checked against Ellis's TEST_SPEED, Klipper's ringing tower and Orca's calibrations: none of them tests acceleration at several speeds. Simulator only, not run on a real printer yet: Larry first, Chris after its new bed.

**0.5.2 (Macro), dry the filament first:** `jks/calibrations/dry.cfg`, `JKS_DRY`. The first material step in Calibrate (unnumbered, before 10), from CN3D Docs' calibration order (idea only, nothing copied): damp filament throws off PA, flow and retraction. `dry_temp` and `dry_hours` per material in `materials_default.cfg`, typical of filament makers' data sheets; a user material without them falls back to the built-in one. On the bed: homes, lifts the nozzle to `dry_lift` (100 mm) and moves it to the back, bed to the drying temperature (kept 5C under the bed max_temp), hotend and part fan off, idle timeout stretched to cover it, a timer every minute, a warning if the bed is 10C short after 20 min, stops if a print or test starts or the bed is turned off, bed off and 3 beeps at the end, `dried` event, idle timeout put back. Or tick it dry after a filament dryer or a sealed bag. Ticks are per material (`jks_dry_done`); material test popups ask about it until it is ticked. Simulator only, nothing dried on a real printer yet. Also in 0.5.2: Max flow moves ahead of pressure advance, flow and retraction (now 10 temperature, 11 max flow, 12 PA, 13 flow, 14 retraction, 15 bridging), so the speed limit is known before the line tests. The nozzle PID now runs with the part fan at the material's print speed (`fan_max`, or `FAN=` 0-100) and turns it off after, so the tune matches printing; the bed PID still runs with the fan off.

**After 0.5.2 (Macro), purge after a filament change:** the first print after a filament change draws a bigger purge line (`purge_change_amount`, 60 mm), then goes back to `purge_amount`. Set by the JKS load and unload, a new active Spoolman spool (Engine), a different Happy Hare gate at print start, or a button in the JKS menu. Both amounts are in the settings popup. Simulator only, not printed yet.

**0.5.2 (Macro), fine tuning tests:** `jks/calibrations/cal_tune.cfg`. Ideas and maths from OverCalibrated (Martin Bost, AGPL-3.0, credited in the README, no code copied) and Calibration_Hub. In 17: a Z offset strip (one layer, the nozzle 0.1 mm higher on the left down to 0.4 x layer height on the right, ruler tabs every 14 mm, the pick moves the babystep or the plate offset, then a fine pass of +-0.04 mm) and motor currents (each TMC run_current, rated x 0.8 kept under a safe top per driver chip, tried with SET_TMC_CURRENT until a restart). In 16: adaptive PA (2 speeds x up to 3 accelerations, 11 nested chevrons per block, saved as Orca's PA, flow, accel lines), small area flow (islands of 2, 3, 4 and 6 mm lines, 10 mm deep and 5 layers tall, the picks fitted to Orca's length, factor model), scarf seam (4 tubes of 0 to 30 mm scarf, 5 bands of scarf flow), overhang speeds (5 boxes, 4 zones that lean out more, one speed per Orca overhang level), size and X-Y compensation (3 tubes, 20/30/40 mm with 16/26/36 mm holes, caliper readings give shrinkage, contour and hole compensation) and fit tolerance (rings with pins printed in place). PA, PA tower, flow and retraction offer a fine pass after a coarse pick. New test files for each. The first versions of the Z strip, adaptive PA, small area flow and scarf seam printed fine but were too small to read, so every one of these tests was made bigger (and the PA tower bands went from 3 to 5 mm). The bigger versions printed on both printers 12-15 to 12-18 (small area flow, scarf, overhang, size and fit), picks saved; adaptive PA and the Z strip still only printed in their small versions.

**0.5.3 (Macro) and Engine 0.5.2, bug reports:** `JKS_BUG_REPORT WHAT="short title"` (also "Report a bug" in the JKS menu) runs the diagnostics and prints a GitHub link that fills in the JKS version, Engine version, kinematics, probe and MMU. No logs, addresses or paths go in the link; the user attaches the diagnostics file after a look and posts it themselves. GitHub issue forms: Bug report, Calibration test result (feeds a "tested on" list) and Idea; blank issues off, questions go to Discussions and the CHTT Discord. Engine's diagnostics now also hide logins inside URLs, IPv6 addresses, `.ts.net` / `.local` / `.lan` host names and the long serial number in `/dev/serial/by-id` names (the board type stays, so `rp2040` or `stm32h723xx` still shows). Engine no longer says the computer's host name. Checked against real klippy.log and moonraker.log from Chris and Larry: nothing wrongly hidden. Not run on a printer yet.

**Engine 0.5.3, no host name in file names:** diagnostics and crash files were named after the printer's section in `jks_engine.cfg`, and `engine/install.sh` wrote that section as `[printer $(hostname)]`, so a file attached to a public bug report showed the computer's host name (found on Chris 2026-12-22). Files and the crash folder now use `printer` when the name is the host name (this computer's, or Klipper's own from `printer.info`); a name you chose, like `chris` or `larry`, stays. New installs write `[printer printer]`. Redaction now also hides this computer's and Klipper's host name wherever it shows (old "saved <host>-....txt" messages in the console and klippy.log too), any case, but never names under 4 letters or words like `printer` and `klipper`. Crash notes now go through the same redaction as the diagnostics file and no longer give the Moonraker address. Older files keep their old names: delete them from Mainsail's Logs if you don't want them. Tried on Chris 2026-12-22 (Engine copied over, then put back): file `printer-20261222-162133.txt`, no host name, IP, MAC, email, home folder or key in it. Crash notes not tried on a printer.

**0.5.4 (Macro), results save under the right material name:** a material name with a `|` in it (like `PLA|primary`) made calibration saves write a stray variable such as `jks_cal_pla|primary_safc`, which nothing reads. `_JKS_SAVE_CALIBRATION` (engine_bridge.cfg, used by SAFC and the other result saves) and the size test `_JKS_CAL_DIMS` (cal_tune.cfg) now keep only the part before the `|`, so SAFC saves as `jks_cal_pla_safc`. An old stray line stays in variables.cfg until you delete it; it does no harm. Not run on a printer yet.

**0.5.5 (Macro), the loaded gate sets the material on Happy Hare:** on an MMU, the Spoolman spool never set the loaded material (the active spool changes with every swap), and nothing else did, so the Calibrate menu and the material tests could use PLA while an ABS gate was loaded (found on Chris 2026-12-22). Now a good JKS gate load sets the loaded material from Happy Hare's gate material when `spool_sets_material` is on (`PLA+` counts as PLA, `PETG-CF` as PETG-CF or PETG). The Calibrate menu names the selected gate, and when its material differs from the one the tests would use, says so with a button to switch. Print start already checked each gate itself. Not run on a printer yet.

**0.4.9, belts and motor sync (Macro and Engine):** `jks/calibrations/belts.cfg` (_JKS_BELTS, in the speed menu as "do first" and in More printer checks). Belt compare on CoreXY with an accelerometer: TEST_RESONANCES AXIS=1,1 and 1,-1, Engine reads Klipper's csv (needs Engine on the printer), compares the peaks (2 Hz = match) and how alike the shapes are. Motor sync where the motors_sync plugin is installed: Engine runs SYNC_MOTORS and reads its console lines; the speed test syncs first on those printers. Other printers get a plain note, never a broken button. Plugin installer (`_JKS_PLUGIN_INSTALL`, Engine `install_plugin`, list in `PLUGINS`): only plugins a JKS check needs, now motors_sync for two motors on one axis plus an accelerometer. Two yes presses; git clone to ~, symlink into klippy/extras (+ Klipper's .git/info/exclude), [section] above SAVE_CONFIG in printer.cfg and [update_manager] in moonraker.conf, .bak of each; restarts Klipper (old printer.cfg back if it won't start), then Moonraker last. Needs Engine on the printer. Russell OK'd moonraker.conf edits for this on 2026-12-14. Speed test: sensorless homing counts a loss only from 3 full steps (a real skip is 4+) and allows 2.5 steps of homing spread; a fail after an earlier pass says so instead of 'slowest try'.

**0.4.8, automatic speed test (Macro and Engine):** `jks/calibrations/speed_auto.cfg` makes every move and puts the limits back; Engine's `SpeedTest` reads the counts from `GET_POSITION` and picks the next try. Homes 4 times first to see how well homing repeats. Acceleration first, then speed, one motor at a time, two losses in a row end a climb, 85% of the best, then both motors together twice. Cartesian and CoreXY only. Engine writes every try to `speed_test/<printer>.jsonl` before the move (synced to disk), so after a power cut or emergency stop the next start up says how far it got. The final check adds short 8 mm zigzags. Go higher (2 or 3 times printer.cfg, from the last result) or your own V_TOP / A_TOP; no cap of our own, only the speed the head can reach in the length of the bed. Use these: `jks_speed_use` is set at every start and by every limit reset. Or Engine writes them into printer.cfg (`set_printer_cfg`) after two yes presses: finds the file with [printer] through the includes, saves a `.bak` copy, keeps each old line as a comment above the new one, restarts Klipper, and puts the old file back if Klipper won't start. Russell lifted the never-edit-printer.cfg rule for this on 2026-12-12.

**0.4.8, chart, infill test and printer size:** the chart climbs acceleration at 4 speeds for each motor (from v^2/room, so every try can reach its speed) and shows a table; nothing saved. The infill test runs the last result through zigzags, diagonals, wavy lines and tiny moves twice, 15% slower up to 3 times. `JKS_FIND_SIZE`: motors off, push the axis to the far end by hand, `G28` that axis, and Engine turns the step counts of the homing move into the axis length (`size_result`), then offers position_min / position_max with 2 mm kept clear, through the same two-yes printer.cfg change. Z keeps X/Y on and only switches off the Z motors. Not yet run on a real printer.

**To add to Engine (needs Python):**
- ~~Belt tension compare for CoreXY~~ done in 0.4.9 (see below)
- ~~Accelerometer shaper results in words~~ done in 0.5.0 (see below)
- Max flow from the extruder or ERCF encoder: watch for slip while pushing faster, no listening needed
- Heat-soak learning from past prints (bed/chamber/ambient against Z drift)
- Slicer settings vs every saved result - bridging, shrinkage, elephant foot, holes, ironing, overhang fan, layer time, diameter, retraction speed and slicer PA done (0.3.3), flow ratio, max volumetric speed and temperature done (0.4.6)
- Per-spool results in Spoolman (flow, PA, temperature per spool, not just per material)

## Later projects (after the list above)

- Less common printers: CoreXZ and other kinematics, IDEX copy / mirror modes, tool changers
- Lidar first-layer scanning (needs hardware Klipper supports first)
- **The root maker** (idea 2026-12-17, comes first): a guided way to root a Sonic Pad, Nebula Pad and similar, which then installs JKS and builds the printer.cfg. Think Creality Helper Script, but much better.
  - Says which pad and firmware you have, whether it can be rooted, and what you could lose, before touching anything.
  - Backs up first and shows the way back to stock.
  - Installs what is missing (Moonraker, Mainsail or Fluidd), then JKS, with the paths for their old Moonraker / Python.
  - Makes a printer.cfg from your printer and parts, and checks motors, endstops, heaters and probe one at a time before the first home.
  - Every step can be run again and carries on where it stopped.
- JKS Mainsail / Fluidd makeover
- MMU setup and colour change tests (idea 2026-12-17, after the root maker). Today `_JKS_CAL_MMU` is only a list of buttons for Happy Hare's own commands.
  - **Guided Happy Hare setup:** one step at a time, checks what Happy Hare already has saved, says what to load where, reads the result back and only then moves on. Happy Hare still does the calibrating and saving.
  - **Gate test:** load and unload each gate several times, compare gear movement with the encoder, and name the gates that slip. Retry slower for slippery filament (silk) and suggest a per-gate speed.
  - **Tip test:** cut or shape the tip a few times and check it reloads cleanly.
  - **Colour change test:** two gates, dark to light and light to dark, purge amount rising in bands; pick the first clean band, give the flush volume for Orca.
  - **Swap test:** many tool changes in a row with no print, counting failures and seconds per swap, before trusting a long print.
  - Fixed first: the JKS load and unload now ask Happy Hare how it went instead of always saying it worked.

## After that: Phase 4, Engine extras

- Read calibration results automatically (ERCF encoder or extruder load for max flow), save per spool in Spoolman

## Known limits (Macro)

- Klipper can't define a macro only when it's missing, so the `START_PRINT` / `PAUSE` / `LOAD_FILAMENT` aliases are opt-in includes rather than automatic.
- A Voron Tap looks like a plain `[probe]`. Set `nozzle_contact_probe: True`.
- Material and nozzle checks need `[save_variables]`.
- Larry (Sonic Pad) and Chris (Cartographer + ERCF + Happy Hare v4) both printed fine 2026-12-06. Run on real hardware since: PA, temperature tower and retraction (Larry), flow squares and the gate check (Chris), setup wizard, park picker, plate mapping from Orca, slicer and scaling aliases, fan scale, diagnostics, manual pause and resume (both), cancelling a normal print, and Happy Hare load / unload from a pause (Chris). Not yet: Tune this print, layer actions, runout, the Happy Hare error popup on a real print, max flow, plate Z save, the live hardware check, AFC and Trad Rack load / unload, slow cooldown, nozzle change, probe accuracy, M420, the speed test and the ringing input shaper test.
- With Happy Hare, leave the JKS print aliases off: Happy Hare's `client_macros.cfg` owns PAUSE / RESUME / CANCEL_PRINT, and JKS calls those.

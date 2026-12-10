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
- Still to do: the automatic speed test.

## Calibration and tuning: the full list

Goal: every calibration and tuning test a Klipper printer can do, in JKS. Macro if a macro can do it (draw the test, ask for the pick, save it); Engine only for what needs Python (reading sensor data, files, logs). Results the slicer has to carry are checked by Engine in each file (`calibration_tips`).

**In JKS now (Macro):** hardware check (motor buzz, live endstops and probe, probe accuracy), PID (nozzle and bed), extruder 100mm test, bed level (screws tilt, Z tilt / QGL) and full mesh, Z offset (paper test, save babystep), plate Z offsets, axis twist, input shaper (accelerometer, or a printed ringing box), max speed and acceleration, skew, and per material: temperature tower, pressure advance lines, flow squares, retraction towers, max flow, bridging (flow, then speed - 2026-12-10).

**To add to Macro (printed tests or wizards):**
- First layer: big thin patches you live-tune with babystep, saved per plate
- Overhang and cooling: overhang wedges (30-70 degrees) in fan bands, saved as the material's fan for overhangs
- Retraction speed: towers like the retraction test, speed per band
- Square corner velocity: corner bands at rising SCV, pick the last clean one (`SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY`)
- Minimum layer time: thin tower at falling layer times, pick where it stops slumping
- Pressure advance tower / pattern as a second PA method (for bowden and when the lines are hard to read)
- PA smooth time (`SMOOTH_TIME`) bands
- Dimensional accuracy: print a known size, enter caliper readings, save XY shrinkage per material (slicer setting, Engine checks it)
- Hole / peg clearance and elephant foot: printed set, pick the fit (slicer XY hole and elephant foot compensation)
- Filament diameter: enter three caliper readings, saved per material or spool
- Sensorless homing: step `driver_SGTHRS` up/down with test homes until it homes cleanly
- Endstop phase (`ENDSTOP_PHASE_CALIBRATE`) wizard
- Heat soak: probe Z every minute while heating, show when it stops drifting, save the soak time per material
- Bed flatness report from the mesh (range, worst corner, which screw)
- Fan and heater checks: fan tach RPM at 25/50/100%, heat-up time to target compared with last time (spots a dying heater or thermistor)
- Multi-tool / IDEX nozzle offsets: printed crosshair lines, pick the aligned pair
- MMU: wrap Happy Hare's `MMU_CALIBRATE_*` (gear, encoder, gates, bowden) in the JKS wizard
- Ironing flow: small patches at different ironing flows (slicer setting, Engine checks it)

**To add to Engine (needs Python):**
- Automatic speed test (motor step counts, no mark to read by eye) - already planned above
- Belt tension compare for CoreXY: run `TEST_RESONANCES` on the A and B belt paths and compare the peaks in numbers, no graph
- Accelerometer shaper results in words: read the CSV, say which shaper and why
- Max flow from the extruder or ERCF encoder: watch for slip while pushing faster, no listening needed
- Heat-soak learning from past prints (bed/chamber/ambient against Z drift)
- Slicer settings vs every saved result (flow ratio, max volumetric speed, temperature, retraction, shrinkage, hole compensation, fan) - bridging done
- Per-spool results in Spoolman (flow, PA, temperature per spool, not just per material)

## Later projects (after the list above)

- JKS on rooted Creality Nebula Pad and Sonic Pad (installer and paths for their old Moonraker / Python)
- JKS Mainsail / Fluidd makeover

## After that: Phase 4, Engine extras

- Read calibration results automatically (ERCF encoder or extruder load for max flow), save per spool in Spoolman
- Diagnostics written to a file you can download, with klippy.log excerpts

## Known limits (Macro)

- Klipper can't define a macro only when it's missing, so the `START_PRINT` / `PAUSE` / `LOAD_FILAMENT` aliases are opt-in includes rather than automatic.
- A Voron Tap looks like a plain `[probe]`. Set `nozzle_contact_probe: True`.
- Material and nozzle checks need `[save_variables]`.
- Larry (Sonic Pad) and Chris (Cartographer + ERCF + Happy Hare v4) both printed fine 2026-12-06. Run on real hardware since: PA, temperature tower and retraction (Larry), flow squares and the gate check (Chris), setup wizard, park picker, plate mapping from Orca, slicer and scaling aliases, fan scale, diagnostics, manual pause and resume (both), and Happy Hare load / unload from a pause (Chris). Not yet: Tune this print, layer actions, runout, the Happy Hare error popup on a real print, cancel, max flow, plate Z save, the live hardware check, AFC and Trad Rack load / unload, slow cooldown, nozzle change, probe accuracy, M420, the speed test and the ringing input shaper test.
- With Happy Hare, leave the JKS print aliases off: Happy Hare's `client_macros.cfg` owns PAUSE / RESUME / CANCEL_PRINT, and JKS calls those.

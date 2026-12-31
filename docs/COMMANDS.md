# All JKS commands

[Back to the README](../README.md)

Only the everyday commands show as buttons in Mainsail and Fluidd's macro list: `JKS`, `JKS_SETUP`, `JKS_CALIBRATE`, `JKS_LOAD`, `JKS_UNLOAD`, `JKS_PARK`, `JKS_COLD_PULL`, `JKS_DRY`, `JKS_PAUSE`, `JKS_RESUME`, `JKS_CANCEL_PRINT`, `JKS_PICK`, `JKS_SPEED` and `JKS_HELP`. Everything else starts with `_`, including the ones Orca calls (`_JKS_PRINT_START`, `_JKS_PRINT_END`, `_JKS_LAYER_HOOK`, `_JKS_M600`) and `_JKS_RUNOUT`, so they stay out of the way. They still work when typed in the console, and the `JKS` menu reaches all of it.

| Command | What it does |
|---|---|
| `JKS` | Main menu |
| `JKS_SETUP` | First-time setup wizard |
| `_JKS_START_MENU` | Pick which steps run at the start of a print (`PRESET=everything`, `quick` or `bare`, or `STEP=mesh VALUE=full`) |
| `_JKS_SETTINGS_MENU` / `_JKS_SETTINGS_LIST` | Change or list settings |
| `_JKS_PRINT_START` / `_JKS_PRINT_END` | Called by OrcaSlicer |
| `JKS_PAUSE` / `JKS_RESUME` / `JKS_CANCEL_PRINT` | Pause menu, reheat and prime on resume |
| `JKS_HELP` | Lists the commands. `JKS_HELP FIND=word` searches all of them and copes with typos, `JKS_HELP ALL=1` shows the hidden ones too. |
| `JKS_SLICE_STOP` | Stop slicing an STL |
| `JKS_SLICE_NUMBERS` | Walls, infill, layer height, brim and supports for every sliced STL |
| `JKS_SLICE` | Slice a small STL or 3MF with your calibrated settings, `FILE=part.stl COPIES=4 SCALE=150`, or a popup with your newest one, a cube, a scraper and a Benchy. Needs JKS Engine. |
| `JKS_LOAD` / `JKS_UNLOAD` / `_JKS_M600` | Filament. On an MMU (Happy Hare, AFC, Trad Rack) they hand over to the MMU's own load and unload, and `JKS_LOAD` asks which gate (or `JKS_LOAD GATE=n`). |
| `JKS_COLD_PULL` | Guided nozzle cleaning |
| `JKS_DRY` | Dry a spool on the heated bed under a box (or see the dryer temperature and time for it). `JKS_DRY STOP=1` stops it |
| `_JKS_SET_MATERIAL` / `_JKS_SET_NOZZLE` | Tell JKS what's loaded. `_JKS_SET_NOZZLE DIAMETER=0.4 TYPE=hardened_steel STYLE=cht` (optional `MAX_FLOW=25`) |
| `_JKS_SWAP` | I changed something: pick the part (nozzle, hotend, extruder, probe, bed, surface, MMU, toolhead, belts, mainboard) and JKS lists what to test again, in order. `_JKS_SWAP_LIST` carries on |
| Smart soak (Print start) | Waits at print start until the bed heater power levels off, instead of a fixed time (off by default, needs a PID bed) |
| `JKS_FIND_SIZE` | Find how far each axis really travels (push it to the far end by hand, JKS homes and counts the steps), and fix position_min / position_max in printer.cfg (JKS Engine) |
| `JKS_SPEED_TEST` | The automatic speed test from the macros panel, with boxes for your own top and start numbers |
| `_JKS_SPEED_AUTO` | Automatic speed test (JKS Engine): finds the fastest speed and acceleration that loses no steps, with no mark to check |
| `_JKS_SPEED_USE` | Use your own speed and acceleration limits without changing printer.cfg (JKS sets them at every start). `CLEAR=1` goes back. With Engine, the result can be written into printer.cfg instead, after two yes presses |
| `_JKS_FLOW_GUARD` | Hold prints to the speed your max flow test allows (off by default, slows travel too) |
| `_JKS_NOZZLE_WEAR` | Filament and hours on each nozzle. `RESET=1` when you fit a new one |
| `_JKS_ADD_NOZZLE` | Your own nozzle: `NAME=bimetal_copper KIND=material SAFE=1` or `NAME=cht_volcano KIND=style FLOW=2.6` |
| `JKS_CALIBRATE` | Calibration wizards (also in the `JKS` menu) |
| `_JKS_CAL_LIST` | Run several tests one after the other, `KEYS=pid,level,pa` or `ALL=1`. `_JKS_CAL_SELECT` ticks them in a popup |
| `JKS_FIRST_CHECK` | A new printer or new wiring: checks every part one at a time before the first home. It remembers what was good (`NEW=1` starts over) |
| `JKS_CHANGE_FILE` | Makes a copy of a sliced file for another filament (`FILE=part.gcode MATERIAL=ABS`, `TOOL=2` with a filament changer) |
| `JKS_ADD_BRIM` | Makes a copy of a sliced file with a brim around the parts (`FILE=part.gcode WIDTH=8`) |
| `JKS_SWAP_TEST` | Happy Hare: many filament changes without a print, counts failures and seconds (`TOOLS=0,4 SWAPS=20`). One tool is the tip test |
| `JKS_GATE_TEST` | Happy Hare: shows how often each gate failed or slipped so far, then loads and unloads the gates you pick and names the bad ones (`GATE=2`, `ALL=1`, `ROUNDS=3`, `STOP=1`) |
| `_JKS_CAL_COLORS` | Happy Hare: how much to flush from a dark color to a light one and back |
| `_JKS_CAL_TEMP` / `_JKS_CAL_PA` / `_JKS_CAL_FLOW` / `_JKS_CAL_RETRACT` / `_JKS_CAL_MAX_FLOW` | Material tests. Finer passes: `_JKS_CAL_PA GO=1 START=0.02 STEP=0.002`, `_JKS_CAL_FLOW GO=1 CENTER=0.95 STEP=0.02` |
| `_JKS_CAL_MIN_LAYER` / `_JKS_CAL_OVERHANG` / `_JKS_CAL_PA_SMOOTH` / `_JKS_CAL_SCV` / `_JKS_CAL_IRONING` | More tests, with your own numbers if you like: `GO=1 START=4 STEP=-0.5`. Overhang fan and ironing are in %. `_JKS_CAL_MIN_LAYER GO=1 KIND=fast` goes from 5 seconds a layer down to 1, for strong cooling |
| `_JKS_CAL_EXTRUDER LEFT=20` / `_JKS_CAL_SKEW AC= BD= AD=` | Type your measurements in after those tests |
| `_JKS_SAVE_CALIBRATION KEY=pa VALUE=0.04` | Saved per material (`pa`, `flow`, `temp`, `retract`, `max_flow`, `bridge_flow`, `bridge_speed`, `retract_speed`, `pa_smooth`, `overhang_fan`, `min_layer_time`, `shrink`, `elephant_foot`, `hole_comp`, `ironing_flow`, `diameter`, `soak`). PA, smooth time, flow and soak are applied at every print start, retraction length and speed too with `[firmware_retraction]` |
| `JKS_PARK` / `_JKS_PARK_MENU` / `_JKS_CLEAN_NOZZLE` / `_JKS_EXERCISE_AXES` | Motion helpers. `_JKS_PARK_MENU` changes where it parks |
| `_JKS_PLATE` | Build plates, their Z offsets and saved meshes |
| `_JKS_LAYER_MENU` | Layer actions during a print |
| `_JKS_PAUSE_AT_LAYER LAYER=` / `_JKS_PAUSE_NEXT_LAYER` | Pause at a layer |
| `_JKS_AT_LAYER LAYER=30 CMD="M117 hi"` | Run any command at a layer (`LAYER=+5` = five from now). Also `_JKS_TEMP_AT_LAYER`, `_JKS_FAN_AT_LAYER`, `_JKS_SPEED_AT_LAYER`, `_JKS_FLOW_AT_LAYER`, `_JKS_LAYER_LIST`, `_JKS_LAYER_CLEAR` |
| `_JKS_TEMP_OFFSET EXTRUDER= BED=` / `_JKS_FAN_SCALE PERCENT=` | This print only, reset at the end |
| `_JKS_HOME` | Home only the axes that aren't homed |
| `_JKS_CHAMBER TEMP= [WAIT=1]` | Chamber heater, or wait for the chamber sensor |
| `_JKS_EXPORT_DIAGNOSTICS` | Everything JKS knows, to paste into a support question |
| `_JKS_REPORT` / `_JKS_STATUS` | Hardware report |
| `_JKS_AUTO_POWER_OFF` | Switch off after this print |
| `JKS_PICK N=` | Choose a popup option from the console |
| `_JKS_RUNOUT` | Use as your sensor's `runout_gcode` |

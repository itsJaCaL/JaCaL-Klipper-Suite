# Everything JKS does

[Back to the README](../README.md)

Everything a macro can do is in JKS Macro: print start and end, pause, filament, safety, nozzles, build plates, parking, Happy Hare and every calibration wizard. JKS Engine (`jks_engine.py`) adds only what needs Python: Spoolman sync, a live flow guard, nozzle wear and reading test results by itself.

## Hardly tested yet

**Beta, hardly or never run on a real printer.** Unless it says otherwise, these have only been tested on a PC. Try them on something small, and stay with the printer:

| What | Command |
|---|---|
| A sliced file in another filament | `JKS_CHANGE_FILE` |
| A brim on a sliced file (one real print so far) | `JKS_ADD_BRIM` |
| First check of a new printer | `JKS_FIRST_CHECK` |
| Several tests in a row, and calibrating the probe itself (0.7.0) | Calibrate menu, `_JKS_CAL_LIST` |
| Guide through Happy Hare's own calibration (v3 and v4) | `_JKS_CAL_MMU` |
| Happy Hare gate, swap, tip and color tests | `JKS_GATE_TEST`, `JKS_SWAP_TEST`, `_JKS_CAL_COLORS` |
| Copies (one real print, stopped partway), other sizes and 3MF files in the slicer | `JKS_SLICE COPIES= SCALE=` |
| The printer.cfg maker | `tools/jks_make_cfg.py` |
| The root guide | `tools/jks_root.py`, `install_root.sh` |

## What it does

- **First-time setup** (`JKS_SETUP`): a few popups for material, nozzle, plate, park and print start, then the exact Orca G-code printed in the console, then on to calibration. The boot message and the menu remind you until it's done.
- **Is your slicer set up?** JKS only runs when the slicer calls it, so the first start asks, in a big popup, with a button that prints the G-code to paste. It stops asking when you say yes, when a print starts with the full JKS start line, or when JKS Engine reads a file that is set up right. If a print starts with only part of the settings (or an Orca line pasted into another slicer, with `[names]` left unfilled), JKS uses the material's defaults and tells you what is missing. Menu: **Slicer G-code**.
- **Print start**: heats, homes, levels the gantry (QGL or Z-tilt), meshes only where the print is, heats to print temperature, then lays a purge line just outside the print.
- **Nozzle-contact safety**: with a Voron Tap, load cell or Creality PRTouch, the nozzle is held at 150 °C or below whenever it touches the bed.
- **Checks before anything heats**: if the slicer was set up for PETG and you told JKS that PLA is loaded, or for a 0.6 nozzle when a 0.4 is fitted, a popup asks you which is right. Carbon or glass fibre filament on a brass or stainless nozzle is stopped too. A broken thermistor stops the print before any heater turns on.
- **Chamber soak**: for ABS, ASA and nylon it waits for the chamber to warm up, with a **Skip** button and the time on the status line.
- **Per-print switches**: add `MESH=0`, `LEVEL=never`, `PURGE=0`, `SOAK=0` or `PLATE=` to the start line to change one print without touching the config.
- **Pause**: lifts and parks the head. After 15 minutes it turns the nozzle heater off so the filament doesn't cook, and reheats when you resume. The pause popup has Load, Unload, **Skip a failed part** and Cancel.
- **Speed now and later**: `JKS_SPEED SPEED=70 UNTIL=2` slows the print now and goes back to 100% at layer 2 - handy when the first layer was sliced too fast. `UP=10` / `DOWN=10`, `UNTIL=+3 BACK=90`, or `PLAN="2:85 3:100 40:80"` for your own layers. Buttons in the JKS menu during a print.
- **Babystepping sticks**: nudge Z during a print and, when it finishes, that plate's Z offset keeps the change (`plate_autosave: False` to turn it off).
- **Your own commands on events**: `variable_event_gcode: {'end': 'M117 Done'}` in your settings, or `_JKS_ON_EVENT EVENT=pause CMD="..."` for now. Events: ready, start, printing, pause, resume, cancel, end, cooled, load, unload, runout. Or make `_JKS_USER_EVENT`.
- **Checks at boot**: JKS warns about settings that won't work (a word where a number goes, a choice that doesn't exist) and about a `[bed_mesh]` the probe can't reach. Run them any time with `_JKS_SETTINGS_CHECK` and `_JKS_MESH_CHECK`.
- **M300 beep** (opt-in `beeper_aliases.cfg`) and **LAZY_HOME** (in the slicer aliases) for start G-code written for klipper-macros.
- **Layer actions**: pause at a layer, or change temperature, fan, speed or flow at a layer, from the menu during a print. Mainsail's own "pause at layer" buttons work too (with the print aliases on).
- **Tune this print**: during a print the `JKS` menu has nozzle and bed ±5 °C and part fan 50 / 75 / 100 % buttons, plus "Back to as sliced". Everything resets when the print ends.
- **Temperature offset and fan scaling**: `_JKS_TEMP_OFFSET EXTRUDER=5` or `_JKS_FAN_SCALE PERCENT=80` for this print only. Applies to the slicer's own M104 / M106 with `scaling_aliases.cfg` turned on.
- **Parking**: pick back, front, centre or "here" from the menu (separately for pause and end of print). No config editing.
- **Build plates**: each plate keeps its own Z offset. Babystep once, press Save, and every print on that plate starts right. Each plate can keep its own saved mesh too. Orca can pick the plate for you.
- **Nozzle change** (in the `JKS` menu): unloads, parks the head at the front within reach, heats for a hot swap with a 15-minute safety switch-off, asks which nozzle went in, then reminds you to redo the Z offset.
- **Slow bed cooldown**: after ABS, ASA, PC, PA and other warm-chamber materials the bed steps down 10 C every 3 minutes instead of switching off, so corners don't lift and layers don't crack. On by default for those materials, changeable in Settings.
- **MMUs**: Load and Unload use the MMU's own commands on Happy Hare, AFC / BoxTurtle and Trad Rack, so it forms the tip and keeps track of the filament.
- **Happy Hare**: JKS works alongside it. An ERCF error gets the same pause popup, with MMU status and recover buttons, and the print stops before heating if a gate holds a different material from what the slicer expects.
- **Filament**: load, unload with tip shaping, M600 colour change, and a guided cold pull.
- **Nozzles**: size, material (brass, plated copper, stainless, hardened steel, tungsten carbide, ruby, diamond) and style (standard, CHT, high flow, Volcano). Add your own with `_JKS_ADD_NOZZLE`. A CHT or Volcano purges faster.
- **Test all or test selected** (**Calibrate → Pick tests**): tick the tests you want and JKS works through them, over restarts too. It stops only when it needs you: to clear the bed, measure something or pick a result.
- **Calibration wizards** (`JKS_CALIBRATE`): hardware check (live endstop and probe check, probe accuracy), PID (the nozzle with the part fan on, as when printing), extruder 100mm test, bed leveling and full mesh, Z offset (paper test or save your babystep), axis twist, input shaper (with an accelerometer, or a printed ringing box you measure with calipers), max speed and acceleration (does the head land back on its mark), skew, then per material: dry the filament first (on the heated bed under a box, with a temperature and time for each material, or tick it dry after a filament dryer), temperature tower, max flow, pressure advance lines, flow squares, retraction towers and bridging (5 bridges at different flows, then speeds, about 1.5 g). **16. More material tests:** first layer (5 patches you babystep live), retraction speed, overhangs and fan, minimum layer time, a pressure advance tower, PA smooth time, adaptive pressure advance (speed x acceleration, as Orca's table), small area flow, scarf seam, overhang speeds, size and elephant foot, hole sizes, size and X-Y compensation from 3 tubes, fit tolerance, ironing flow and filament diameter. **17. More printer checks:** calibrating the probe itself (Cartographer, Beacon, Eddy), the probe's X and Y offset, a Z offset strip with a ruler, corner speed (square corner velocity), sensorless homing, endstop phase, heat soak time, bed flatness report, fans and heaters, second nozzle offset (IDEX), motor currents and the Happy Hare calibrations in order. After a coarse pick, the PA, flow, retraction, Z strip and the new tests offer a fine pass around it. JKS draws the test prints itself - no slicer needed - and you can pause or stop a test like a print. Every print test is also a G-code file you can print like any other (see Calibration notes), and a test ends with its time and filament like a print. With Happy Hare a test loads the gate at the start and unloads it at the end. The menu marks the next step, lets you tick off steps you did before JKS, and keeps an unpicked test result after a restart.
- **Diagnostics**: `_JKS_EXPORT_DIAGNOSTICS` prints everything JKS found and how it is set up, ready to paste into a support question. With JKS Engine it also saves a file you can download.
- **Extras**: the air filter runs during and after ABS/ASA prints, status LEDs and beeper work if fitted, and the printer can power off once it has cooled.
- **Print start popup**: pick which steps run at the start of a print: material check, heat soak, leveling, bed mesh, nozzle wipe and purge. One press for Everything, Quick or Bare minimum, or change a single step. JKS menu, Print start. The slicer G-code stays the same.
- **Settings popup**: the common settings can be flipped from the menu (Settings), no config editing. Saved across restarts.
- **Your own hooks**: define `_JKS_USER_BEFORE_<STAGE>` (e.g. `_JKS_USER_BEFORE_MESH`), `_JKS_USER_PAUSE`, `_JKS_USER_RESUME`, `_JKS_USER_CANCEL` or `_JKS_USER_LAYER_HOOK` in `jks_user` and JKS calls them.
- **Popups everywhere**: older Sonic Pad and K1 screens that can't show popups get a numbered console menu instead (`JKS_PICK N=2`).

## What it detects

| | |
|---|---|
| Kinematics | Cartesian, CoreXY, CoreXZ, hybrids (rectangle). Delta (circle). Anything else gets Z-lift only. |
| Probes | Cartographer / Scanner, Beacon, BDsensor, Eddy current, load cell / PRTouch, Smart Effector, BLTouch, generic probe, no probe (loads your saved mesh) |
| Leveling | Quad gantry level, Z-tilt, delta |
| Filament | Single extruder, Happy Hare, AFC / BoxTurtle, TradRack, toolchanger / IDEX / multi-extruder |
| Peripherals | Runout and motion sensors, chamber sensor and heater, air filter fan, NeoPixel / DotStar LEDs, beeper / M300 |

Type `_JKS_REPORT` in the console to see what it found on your printer.

## What JKS needs

| Part | Size on disk | Memory |
|---|---|---|
| Macros | 0.8 MB | part of Klipper |
| Test files and ready-made STLs | 1.4 MB | none |
| JKS Engine | 0.3 MB | about 30 MB |
| Slicing a cube / a Benchy | the G-code: 0.2 / 3 MB | about 15 / 50 MB more, only while it slices |

Klipper and Moonraker have to run already. Engine needs Python 3.7 or newer and no extra packages. Any Pi 3 or newer should be fine. The memory was measured on a PC. On a Sonic Pad (2 GB) two small brackets took about 20 seconds each, going by the file times. A Pi Zero 2 (512 MB) should have room, but nobody has timed slicing on one yet, and nobody has timed a bigger part. The macros work without Engine.

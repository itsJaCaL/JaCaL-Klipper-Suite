# JaCaL Klipper Suite (JKS)

One set of Klipper macros that works out what your printer has and adapts to it. That covers a stock Sonic Pad Ender 3 up to a 48 V AWD CoreXY with a Cartographer and an ERCF. Every step that needs you opens a plain-English popup in Mainsail or Fluidd. Nothing has to be typed or remembered.

By **JaCaL** (ItsJaCaL / 3D RoyaL Lab).

> **Status: JKS Macro 0.7.10 and JKS Engine 0.6.14, public beta - still being built and tested.** Expect bugs. Some tests have only been checked in simulation, not printed on a real printer yet (ROADMAP.md says which). Anything that changes printer.cfg asks twice and keeps a `.bak` copy first, but keep your own backup of your config too. Please report what goes wrong. Everything a macro can do is in JKS Macro: print start and end, pause, filament, safety, nozzles, build plates, parking, Happy Hare and every calibration wizard. JKS Engine (`jks_engine.py`) adds only what needs Python: Spoolman sync, a live flow guard, nozzle wear and reading test results by itself. See [ROADMAP.md](ROADMAP.md). Testing it? Start with [docs/BETA_TESTING.md](docs/BETA_TESTING.md).

**Beta, hardly or never run on a real printer.** Unless it says otherwise, these have only been tested on a PC. Try them on something small, and stay with the printer:

| What | Command |
|---|---|
| A sliced file in another filament | `JKS_CHANGE_FILE` |
| A brim on a sliced file (one real print so far) | `JKS_ADD_BRIM` |
| First check of a new printer | `JKS_FIRST_CHECK` |
| Several tests in a row, and calibrating the probe itself (0.7.0) | Calibrate menu, `_JKS_CAL_LIST` |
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

## Install with updates (recommended, needs SSH)

Over SSH, as your normal printer user:

    cd ~
    git clone https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git
    ~/JaCaL-Klipper-Suite/install.sh

It points your config folder's `jks/` at the clone, copies `jks_user/` in if you don't have one (updates never touch it), and adds `[update_manager jks]` to moonraker.conf. Restart Moonraker, then do steps 2 to 7 below. From then on JKS shows in Mainsail's and Fluidd's Update Manager like Klipper does, and Klipper restarts itself after a JKS update (JKS Engine restarts itself too, once no print is running).

Want JKS Engine too? Run `~/JaCaL-Klipper-Suite/engine/install.sh` as well. It uses the same update entry.

## Rooted Creality printers and pads (K1, K2, Nebula Pad, Sonic Pad)

**Early test version: it has only run on fake printer folders, not on a real printer or pad yet.** Keep a way back to stock firmware.

**Can your device be rooted?** There are three kinds, and only the first is one JKS can do for you:

1. **Root switch on the screen** - K1 / K1C / K1 Max / K1 SE, the K2 family, the Ender-3 V3 family, the Nebula Pad, and the Sonic Pad on 2024-and-earlier firmware. If the screen has a **Root account** menu, you are here: turn it on and run the guide below. This is the supported way.
2. **No root menu, but the chip is still open** - the 2025 K1C and newer K1-series, where Creality took the menu away. People get in with a community *software* exploit, not a cable. It is a bug, it is **not part of JKS**, and a Creality update can close it again. At your own risk: <https://gist.github.com/C0DEbrained/c6f508109e34f43a39f4c22e901408dd>
3. **Secure boot locked** - X2600E boards (the 2025 K1C chip). The chip checks a signature before it runs anything, so USB boot mode and the board buttons do not help: it answers the PC but refuses unsigned code, for good. There is no software way in. Stop here.

Not sure? Run `python tools/jks_root.py YOUR_IP --check` - it tells you which case you are in before anything is touched. Cases 2 and 3 are community reports, not checked by us.

**Not rooted yet, or want help with it?** On your PC (Python 3 and ssh, both are on Windows 11 or a click away), in the JKS folder:

```
python tools/jks_root.py 192.168.1.50
```

Creality has a root switch on the screen of these printers. The guide shows where it is, says what it can cost you, looks at the printer, saves your config on your PC, then sends JKS over and installs it. If the printer has no Moonraker yet (K1, Nebula Pad), it can put that on too, with JKS Deck as the page for your browser on port 7140. Your PC fetches Moonraker and checks it, nothing is compiled on the printer, and it is all taken out again when it does not work. The page comes with JKS, in [`deck/`](deck/README.md). If the pad has a Moonraker of its own, like a Sonic Pad on Creality's firmware, it leaves that alone and can put just JKS Deck next to it, also on port 7140. At the end it can add the JKS line to `printer.cfg` and restart Klipper. If Klipper does not start with it, your old `printer.cfg` goes back by itself. It asks before each change, and your PC's own ssh asks for the password. Run it again any time, it carries on from what is there. `--check` only looks, `--backup` only saves, `--restore FILE` puts your config back. It does not flash firmware.

**No Python on your PC?** Log in to the pad with PuTTY and run it there. The pad needs Python 3.7 or newer, but no git. This is for the dev version, on a Sonic Pad:

```sh
C=$(find /usr /etc/ssl -name cacert.pem 2>/dev/null | head -n 1); [ -n "$C" ] && export SSL_CERT_FILE=$C
python3 -c "import urllib.request as u,zipfile,io; zipfile.ZipFile(io.BytesIO(u.urlopen('https://github.com/itsJaCaL/JaCaL-Klipper-Suite/archive/dev.zip').read())).extractall('/mnt/UDISK/jks-get')"
cd /mnt/UDISK && python3 jks-get/JaCaL-Klipper-Suite-dev/tools/jks_root.py here
```

The backup stays on the pad then, in `/mnt/UDISK/jks-root-backups`. Copy it to your PC: a factory reset deletes it.

**No printer.cfg yet** (a pad on another printer, a new board, a self-built one)? On the pad or Pi where Klipper is:

```
python3 tools/jks_make_cfg.py
```

It asks which printer or board you have and starts from the sample Klipper ships for it, so the pins are never a guess. It never writes over a file. Then type `JKS_FIRST_CHECK` in the console: it goes through temperatures, heaters, fans, switches, probe and motor directions one at a time, says what to change when something is wrong, and homes last.

**By hand instead:**

Copy the JKS folder to the big partition (`/usr/data` on a K1 or Nebula Pad, `/mnt/UDISK` on a K2 or Sonic Pad), start Klipper, then:

    sh install_root.sh --check     # looks only, changes nothing
    sh install_root.sh             # macros and JKS Engine (--no-engine for macros only)

`--check` also names the macros your firmware already has, so you know which JKS alias files to leave off. `--uninstall` takes JKS out again and keeps your settings.

It asks the running Klipper where its config is, so a Sonic Pad on Creality's firmware, one moved to the newer folder layout and one set up by hand all work. More than one printer on the pad? It lists them, and you pick one with `--config=/path/to/its/config/folder`. If Klipper on your pad runs as a normal user (a Debian Sonic Pad does), it sends you to `install.sh`.

## JKS look and buttons in Mainsail

A skin on the real Mainsail, not a different one, so Mainsail keeps updating as normal:

    python3 tools/jks_mainsail.py              # on the printer
    python3 tools/jks_mainsail.py --host IP    # or from a PC

It adds the JKS colours and logo, two button groups (**JKS** when idle and **JKS print** during a print), and a **JKS page** in the side menu: the next calibration step, results per material, and when each value changed. Use `--only theme`, `--only buttons` or `--only page` for one of them, `--dry-run` to see what would change, and `--undo` to put everything back. Reload the page afterwards. The look is for dark mode.

The page comes from JKS Engine 0.6.4 or newer. New Engine installs have it on. On an older one, add `page_port: 7130` under `[engine]` in `engine/jks_engine.cfg` and restart Engine. It only shows things, but it has no password, so anyone on your network can read it. It can't show inside a Mainsail you open over https, or from outside your network. If Engine runs on another computer, add `--page-url http://THAT-IP:7130/name`.

## JKS look and buttons in Fluidd

```bash
python3 tools/jks_fluidd.py --host 192.168.1.50 --dry-run    # says what it would change
python3 tools/jks_fluidd.py --host 192.168.1.50
```

Dark theme in the JKS colours, and the main JKS macros in a category of their own. Calibrate, dry and the other idle-only buttons are off during a print. Your logo, own macros and own `custom.css` are kept, and `--undo` puts everything back. Fluidd can't add a page to its menu, so `--only page` shows the JKS page in a camera card instead (it needs `page_port`, see above). Other apps that list your cameras show it too.

## Your own colours

Pink and black is only the default. For the Mainsail and Fluidd looks, run the same tool with your colours, and again without them after an update: it keeps what you picked.

```bash
python3 tools/jks_mainsail.py --color 00aaff --accent ffb000 --background 101418
python3 tools/jks_fluidd.py --color 00aaff --accent ffb000 --background 101418
```

`default` instead of a colour puts the JKS one back. The main colour can also be picked in Mainsail's or Fluidd's own settings, and the look follows it. The small browser tab icon stays pink.

## What JKS needs

| Part | Size on disk | Memory |
|---|---|---|
| Macros | 0.8 MB | part of Klipper |
| Test files and ready-made STLs | 1.4 MB | none |
| JKS Engine | 0.3 MB | about 30 MB |
| Slicing a cube / a Benchy | the G-code: 0.2 / 3 MB | about 15 / 50 MB more, only while it slices |

Klipper and Moonraker have to run already. Engine needs Python 3.7 or newer and no extra packages. Any Pi 3 or newer should be fine. The memory was measured on a PC. On a Sonic Pad (2 GB) two small brackets took about 20 seconds each, going by the file times. A Pi Zero 2 (512 MB) should have room, but nobody has timed slicing on one yet, and nobody has timed a bigger part. The macros work without Engine.

## Print a small STL or 3MF without a slicer

Put an STL or 3MF in the G-code or config folder, or type `JKS_SLICE` and pick one. If the part could lie another way, JKS first asks how it should lie. JKS Engine slices it for the loaded material with your calibrated temperature, max flow, retraction and the rest, then asks **Print it** or **Look at it first**. It never starts a print by itself. In Mainsail and Fluidd, upload the STL on the page with your config files.

- For small, simple, single-colour parts: as big as your bed (a big detailed one can take long, and it stops after 45 minutes), 3 walls, 15% infill, 0.2 mm layers with a 0.4 nozzle, a brim when the part needs one. The part goes in the middle of the bed, the way it lies in the file. If another side down needs clearly less support, or only fits that way, the popup has a "Turn it" button that slices it again on that side.
- **Settings** in the popup changes what the printer can't know: walls, infill %, layer height, brim and supports. Pick a number. It counts for that STL until you start it again with `JKS_SLICE` or Engine restarts. "Use these for every STL" keeps them. Everything else comes from your config and your tests.
- **Your own numbers for every STL:** `JKS_SLICE_NUMBERS WALLS=4 INFILL=20 LAYER=0.16 BRIM=5 SUPPORTS=0`, any of them. `auto` lets JKS pick again. Mainsail and Fluidd show boxes to fill in next to that macro.
- Supports go in by themselves where a part hangs over more than about 55 degrees. They are thin walls that snap off, with a small gap to the part. Put `nosupport` in the file name to leave them out: `hook_nosupport.stl`.
- Narrow walls get narrower or wider lines, so a wall of 0.6 mm is as full as one of 3 mm. The thinnest it prints is half a line: about 0.23 mm with a 0.4 nozzle.
- It refuses a part with holes in the model, one that doesn't fit, or one that starts in mid-air where no support fits, and says why.
- Ready-made ones to try: a 20 mm cube, a scraper and a Benchy. Type `JKS_SLICE` and pick one.
- Another material: put it in the file name, like `clip_PETG.stl`. If something else is loaded, a popup asks which one you mean. On Happy Hare it uses the selected tool, or the one in the name: `clip_T2.stl`.
- It waits for a print or test to end, and stops slicing when a print starts.
- **More than one, or another size:** `JKS_SLICE FILE=part.stl COPIES=4 SCALE=150`, or Copies and Size under Settings. SCALE is in percent, and 2540 is for a part drawn in inches. They count for that file only.
- **3MF:** only the shape is used, not the colors or settings in it. Of a file with several plates it takes the first.
- The STL stays where you put it. The result goes in the main G-code folder as `<name>_jks.gcode`, with a short code in the name when the STL was in another folder.
- Several separate parts in one STL each get a label, so you can skip one that fails: press Pause, then **Skip a failed part**. It needs `[exclude_object]` in printer.cfg.
- **Look at it first** closes the popup so you can open the file in the G-code viewer. Do that for the first few prints. Then start it from the file list, or type `JKS_SLICE` again. For anything that matters, use a real slicer.
- `slice_stl: 0` under `[engine]` in `jks_engine.cfg` switches it off.

## Print a sliced file in another filament

Sliced for PLA, but you want it in ABS, PETG or TPU, and slicing again is not an option? Type `JKS_CHANGE_FILE` and pick the file and the filament (needs JKS Engine). When the wrong filament is loaded at print start, the popup also has a button for it.

- JKS makes a second file. The first one stays as it is.
- It changes the nozzle, bed and chamber temperature, the fan, the speeds and the pressure advance. It reads what each line is (outer wall, bridge, infill), so each gets its own limit, and nothing goes faster than your Max flow result for that filament. Short layers are slowed down.
- With a Size test result for the new filament, the part is drawn that much bigger, so it ends up the right size.
- **What it can't change:** supports, layer height and infill. A big ABS part without a brim lifts at the corners, so then the popup has a button to add one.
- One filament per file. It takes files from OrcaSlicer, Bambu Studio, PrusaSlicer, Creality Print and Cura.
- Slicing it again is always better. Look at the changed file in the G-code viewer, and stay with the first layers.

## Add a brim to a sliced file

Sliced without a brim, and the corners could lift? Type `JKS_ADD_BRIM`, pick the file and how wide (needs JKS Engine). `JKS_ADD_BRIM FILE=part.gcode WIDTH=8` does it at once.

- JKS makes a second file, `part_brim.gcode`. The first one stays as it is, and the print itself does not change.
- The brim goes around the outside of every part, as thick and as fast as the first layer. It stays off supports, a prime tower, a purge line in the file and the edge of the bed. A skirt that is in the way is left out.
- In a hole of a part nothing is drawn, except around another part in there when the whole brim fits.
- The mesh and the JKS purge line move along. With your own start macro, check that its purge line stays off the brim.
- It says no when the file has a brim already, stands on a raft, or prints one object after the other.
- Look at the first layer in the G-code viewer before you print it.

## Your results in OrcaSlicer (beta)

JKS Orca Sync is an OrcaSlicer plugin that puts your calibration results into your Orca profiles, with a preview of every change. It is a local install for now: see [`orca-sync/`](orca-sync/README.md).

## Install by hand (no SSH, no updates)

1. Upload the **`jks`** folder and the **`jks_user`** folder into your config folder, next to `printer.cfg`. In Mainsail: Machine → upload folder. In Fluidd: Configuration → upload.
2. Add this line near the top of `printer.cfg`:
   ```ini
   [include jks/jks_loader.cfg]
   ```
3. Make sure `printer.cfg` has these sections. Add any that are missing:
   ```ini
   [pause_resume]
   [exclude_object]
   [respond]
   ```
   `[respond]` isn't required by JKS, but you'll want it anyway.
4. Open `jks_user/jks_user_config.cfg` and set up `[save_variables]`. Instructions are in the file.
5. Restart Klipper. The console should say `JKS 0.7.10-macro ready - ...` (the number is whatever version you installed).
6. Set up OrcaSlicer: see [docs/ORCA_SETUP.md](docs/ORCA_SETUP.md).
7. Type **`JKS_SETUP`**. It asks for the material, nozzle, plate and park, and prints the Orca G-code for you. After that, **`JKS`** is the menu.

### Optional: use the normal command names

By default JKS uses its own names (`_JKS_PRINT_START`, `JKS_PAUSE`...) so it never clashes with factory Creality, QIDI or Elegoo macros. To make the Mainsail/Fluidd Pause/Resume/Cancel buttons, `START_PRINT` and `M600` go through JKS, uncomment this line in `jks_user_config.cfg`:

```ini
[include ../jks/aliases/print_aliases.cfg]
```

Two more opt-in files, same idea:
- `slicer_aliases.cfg` - G-codes other slicers and printers send: `M900 K` (pressure advance), `M141` / `M191` (chamber), `M201` / `M203` / `M205` (limits), `G27` (park), `M701` / `M702` (load / unload), `M601` / `M602` (pause / resume), `M420 S1` / `S0` (load / clear the saved mesh). Also `LAZY_HOME`.
- `slicer_aliases_no_chamber.cfg` - the same without `M141` / `M191`, for printers whose firmware has its own (Creality K2). Use one or the other, not both.
- `beeper_aliases.cfg` - `M300` beeps on an `[output_pin beeper]`, or stays quiet without one. Skip it if your config already has an `M300` macro.
- `scaling_aliases.cfg` - wraps `M104` / `M109` / `M140` / `M190` / `M106` so `_JKS_TEMP_OFFSET` and `_JKS_FAN_SCALE` change what the slicer asks for.

First remove any other `PAUSE`, `RESUME`, `CANCEL_PRINT` and `START_PRINT` macros, for example `mainsail.cfg` or Creality's `gcode_macro.cfg`. Klipper merges sections with the same name instead of warning you. `toolhead_aliases.cfg` does the same for the Load / Unload / Clean / Park buttons on the toolhead card.

## Changing settings

Never edit files inside `jks/`, because updates replace them. Copy any `variable_...` line from `jks/core/settings_default.cfg` into the `[gcode_macro _JKS_SETTINGS]` section of `jks_user/jks_user_config.cfg` and change it there. Your copy wins.

Common ones:

| Setting | Default | What it does |
|---|---|---|
| `ui_mode` | `'auto'` | `'console'` for screens with no popups |
| `nozzle_contact_probe` | `'auto'` | Set `True` for a Voron Tap |
| `abrasive_check` | `True` | Stop CF / GF filament on a brass or stainless nozzle |
| `touch_home_cmd` | `''` | e.g. `'CARTOGRAPHER_TOUCH_HOME'` |
| `mesh_mode` | `'adaptive'` | `'full'`, `'load'` or `'off'` |
| `purge_mode` | `'line'` | Print start purge: `'line'`, `'flush'`, `'both'` or `'none'` |
| `purge_amount` | `30.0` | mm of filament in the purge line |
| `purge_change_amount` | `60.0` | mm in the purge line on the first print after a filament change, then back to `purge_amount`. `0` = off |
| `flush_amount` | `100.0` | mm of filament in the flush (colour change, dirty nozzle) |
| `flush_x` / `flush_y` | `-1` | Your purge bucket. `-1` = flush onto a pad in a bed corner away from the print |
| `hh_spoolman_mode` | `''` | Happy Hare: see below |
| `park_pos` / `end_park` | `'back'` | `'front'`, `'center'`, `'custom'` |
| `load_fast_length` | `0` | Bowden tube length, for a fast load |
| `start_level` / `start_soak` / `start_wipe` | `True` | `False` = never level, soak the bed or wipe the nozzle at print start |
| `bed_soak_min` | `0` | Minutes to soak the bed before leveling |
| `power_off_after_print` | `False` | Uses a Moonraker `[power]` device |

### Purge and flush

The **line** primes the nozzle next to the print. The **flush** pushes a lot more through, for a colour change or a nozzle with old plastic in it: into your purge bucket if you set `flush_x` and `flush_y`, otherwise onto a flat pad in the bed corner furthest from the print. **both** flushes, wipes on the brush if you have one, then draws the line. Add `PURGE=flush` (or `line`, `both`, `none`) to the slicer start line to choose per print.

The first print after a filament change draws a bigger purge line (`purge_change_amount`), then it goes back to normal by itself. JKS notices when you load or unload with its own buttons, when the active Spoolman spool changes (JKS Engine), and when a print starts on a different Happy Hare gate. If you swapped filament by hand, press **I changed filament by hand** in the `JKS` menu. Both amounts are in the `JKS` menu under Settings. Needs `[save_variables]`.

### Happy Hare and Spoolman

Happy Hare sends its gate list to Spoolman 2.5 seconds after Klipper starts, before Moonraker is ready, so you get a red "Error while pushing gate map to spoolman" line. JKS sends it again 12 seconds later, so Spoolman is right either way. To lose the red line, set `spoolman_support: off` in Happy Hare's `mmu.cfg` and `variable_hh_spoolman_mode: 'push'` (or `'pull'` / `'readonly'`) in your JKS settings. JKS then switches Happy Hare's Spoolman sync on once Moonraker is ready.

Give each gate its Spoolman spool with `MMU_GATE_MAP GATE=1 SPOOLID=73` (gate and spool number). Happy Hare clears the active spool when it unloads and sets it again from the gate when it loads, so without this Spoolman, and the JKS Engine checks, don't know which spool is printing. Happy Hare fills in the gate's material and colour from Spoolman.

## Commands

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

## Files

```
jks/                     <- replaced by updates
  jks_loader.cfg         <- the one file printer.cfg includes
  core/                  <- settings, print lifecycle, layers, helpers, filament, parking, safety, Engine bridge
  hardware/              <- auto-detection
  ui/                    <- popup builder, menu, settings, setup wizard, LEDs, Engine previews
  calibrations/          <- calibration wizards and test prints
  maintenance/           <- build plates, diagnostics, nozzle wear, swaps, flow guard
  profiles/              <- built-in materials
  aliases/               <- opt-in START_PRINT / PAUSE / LOAD_FILAMENT names, slicer G-codes, scaling
test_files/              <- each Calibrate test as a G-code file, and ready-made STLs (linked to gcodes/JKS_tests)
deck/                    <- JKS Deck, the page for your browser, and its source
orca-sync/               <- the OrcaSlicer plugin for your results (local install)
jks_user/                <- YOURS, never touched
  jks_user_config.cfg
  jks_user_materials.cfg
  jks_variables.cfg      <- created by Klipper (save_variables)
```

## Checking changes

`tools/check_jks.py` parses every file the way Klipper does, compiles every macro, and renders the main ones against a fake printer. Run it after editing:

```
python tools/check_jks.py
python tools/check_engine.py
```

`check_engine.py` tests Engine. `check_convert.py` changes files to another filament and compares them with the first ones, move by move (add your own G-code files to its command). `check_buttons.py` presses random JKS buttons on made-up printers and looks for anything that fails, moves during a print or heats too far, and then plays whole print files with pauses, runouts and cancels in them. `check_chaos.py` runs Engine against a Moonraker that drops out, goes silent and fills its disk. `check_slicer.py` (the little slicer), `check_mainsail.py`, `check_fluidd.py`, and on Linux `check_rootguide.py`, `check_root.sh` and `check_pad.py` (the real Moonraker, downloaded the first time) do the same for the other parts. `check_make_cfg.py /path/to/klipper` puts every sample config of Klipper through the printer.cfg maker. Two more for Linux: `check_install.py` cuts the installers off after every command and fills the disk, and `check_klipper.py /path/to/klipper` runs the macros, the test prints and sliced files inside the real Klipper code, without a printer (it needs a Klipper folder, gcc and Klipper's Python packages).

## Calibration notes

- **Tests from the menu are real prints.** The Calibrate menu starts them through `JKS_tests/JKS_menu_test.gcode`, so Mainsail shows them printing and no other print can start on top. If that file is missing, the test still runs without it.
- **Test files.** Every print test in the Calibrate menu is also a G-code file, in the `JKS_tests` folder of your G-code files (the installer links it; without SSH, upload the files from `test_files/`). Print one like any file: it runs the JKS print start and end, Happy Hare's own start and end if you have it, shows progress, time and filament like a sliced print, and Pause and Cancel work as usual. The test is worked out for your printer when it starts, so the same file fits every printer. It uses the material JKS has saved; add `MATERIAL=PETG` to the file's first command line for another. From the menu, a test ends with its own time and filament too.
- **Flow** is saved per material and applied with `M221` at print start, on top of the slicer's flow ratio. Leave Orca's flow ratio at 1.0 for that filament if you use the JKS flow test, or the two multiply.
- **Max flow** is saved per material. Put about 85% of it into Orca's *Max volumetric speed* for that filament. JKS Engine will enforce it while printing.
- **Temperature** from the tower is saved per material and used by the other JKS tests. Put it in the Orca filament profile too. JKS won't override the slicer's temperature, but it tells you at print start when they differ by 5 °C or more.
- **Bridging** flow and speed are saved per material, but only the slicer knows when it prints a bridge, so put them in the slicer: *Bridge flow ratio* and *Bridge speed*. The test matches Orca with *Thick bridges* off. JKS Engine reads each file and says when it uses something else.
- **Slicer-only results** - overhang fan, minimum layer time, shrinkage, elephant foot, hole compensation, ironing flow and filament diameter - are saved per material and the popup says which Orca box each goes in. JKS Engine checks each file against them, and warns when the file turns on its own pressure advance, which replaces the one JKS sets.
- **Corner speed** (square corner velocity) is set by JKS at every print start. Put it in printer.cfg's `[printer]` section to make it the default.
- **Heat soak** from the soak test is waited out after heating at every print start of that material. `bed_soak_min` wins if it is longer.
- **Retraction** is set by JKS at print start if printer.cfg has `[firmware_retraction]` (and Orca has *Use firmware retraction* on). Otherwise put it in Orca's filament retraction length.
- **Build plate offsets** are set with `SET_GCODE_OFFSET` at print start. If you later save a babystep into the probe with `Z_OFFSET_APPLY_PROBE`, reset the plate offsets to 0 or they add up.
- Machine results (PID, mesh, Z offset, twist, input shaper, skew) are written to printer.cfg with `SAVE_CONFIG`, which restarts Klipper. The extruder test can't be saved that way - JKS tells you the `rotation_distance` to put in printer.cfg.

## Credits

JKS runs on [Klipper](https://github.com/Klipper3d/klipper), and Engine talks to the printer through [Moonraker](https://github.com/Arksine/moonraker). Filament changers are driven by [Happy Hare](https://github.com/moggieuk/Happy-Hare). JKS is not part of any of them.

- The **corner speed** test uses the method of the cornering test in [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer): one spiral wall with pointed teeth, and a corner speed that rises with height. JKS draws its own shape.
- The **pressure advance** test is an arrow pattern with the values printed on it, an idea from [Andrew Ellis' pressure advance pattern](https://ellis3dp.com/Pressure_Linear_Advance_Tool/). JKS draws its own.

## Licence

GPL-3.0, the same as Klipper. See [LICENSE](LICENSE).

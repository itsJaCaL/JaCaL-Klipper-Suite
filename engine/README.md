# JKS Engine

The Python half of the JaCaL Klipper Suite. JKS Macro does everything a macro
can do; Engine only does what needs Python. It is a small service that talks to
Moonraker, the same way Mainsail and Fluidd do. It never edits Klipper,
Moonraker or your printer.cfg, so if Engine stops, the printer just carries on
with JKS Macro.

Python 3.7 or newer, standard library only. Nothing to pip install.

## What it does

- **Typo catcher.** Type `JKS_UNLAOD` and the console answers
  `JKS_UNLAOD is not a command. Did you mean JKS_UNLOAD or JKS_LOAD?`
  It ignores the G/M codes slicers send that Klipper doesn't have.
- **Crash explainer.** When Klipper shuts down or won't start, Engine reads the
  end of klippy.log, says in plain words what went wrong (driver undervoltage,
  lost board, thermistor, heater, probe, config typos and more), saves a crash
  note in `crashes/<printer>/`, and posts the explanation in the console as soon
  as Klipper is back.
- **Spoolman** (when Moonraker has a `[spoolman]` section). When a print
  starts, and every two minutes while it runs, Engine compares what the file
  still needs with what Spoolman says is left on the spool, and pops up a
  warning (with a Pause button) if it will run out. It also warns when the file
  was sliced for a different material from the spool's. `_JKS_SPOOL_SET` shows
  your recently used spools to pick from (`ID=` for any other), and picking one
  sets JKS's loaded material too. Spoolman is reached through Moonraker, so
  Engine needs no address or login for it. With Happy Hare, give each gate its
  spool (`MMU_GATE_MAP GATE=1 SPOOLID=73`) so the active spool follows the gate.
  Engine stays quiet when Happy Hare clears the spool on an unload.
- **Slicer check.** Each G-code file you upload, Engine reads the settings the
  slicer saved at the end of it (Orca, Prusa, SuperSlicer, Bambu Studio) and the
  start of the G-code. If JKS won't run right it pops up and says which box to
  fix: no `_JKS_PRINT_START` (old start G-code), an Orca start line pasted into
  another slicer, no `_JKS_PRINT_END`, arcs without `[gcode_arcs]`, firmware
  retraction without `[firmware_retraction]`. Smaller things (no layer hook,
  Label objects off, a leftover macro that isn't on this printer) go to the
  console. It checks again when a print starts, with a Cancel button if that
  print isn't using JKS at all. `_JKS_SLICER_CHECK` checks your newest file
  (`FILE=` for another). `slicer_check: False` keeps it to the console.
  JKS test files (the Calibrate tests as G-code) pass without a slicer.
- **Calibration results in the slicer.** Some results only the slicer can
  use (bridge flow and speed, shrinkage, elephant foot, hole compensation,
  ironing flow, overhang fan, layer time, filament diameter, retraction speed,
  flow ratio, max volumetric speed, nozzle temperature).
  Engine compares each file with what your JKS tests saved for that material
  and says in the console when they differ. It also warns when the file turns
  on its own pressure advance, which would replace the one JKS sets. Flow is
  the odd one out: JKS applies your flow result itself, so the slicer's flow
  ratio should stay at 1, and Engine says when the two would add up. Files that
  Dynamic Flow Temp has edited skip the temperature check.
- **Diagnostics file.** The Diagnostics button (`_JKS_EXPORT_DIAGNOSTICS`) also
  saves a file in `diagnostics/` next to the crash notes: the JKS report,
  versions, the last console lines and the end of klippy.log. Addresses, home
  folder names, keys and passwords are taken out. The newest 10 are kept.
- **Soak history.** For each print, Engine notes the bed and sensor temperatures,
  bed heater power, Z offset, mesh and how long each print start stage took, and
  it keeps all the readings of the heat soak test. Parts you swap (I changed
  something, in the JKS menu) are marked, so old and new beds don't get mixed. Nothing uses it yet: it is
  what Engine will learn heat soak times from. It stays on the machine Engine
  runs on, in `soak/<printer>.jsonl` next to the crash notes, about 2 MB at most.
- **Calibration history and the JKS page.** Engine writes down every calibration
  result that is new or changed, with the date, in `calibrations/<printer>.jsonl`
  next to the crash notes. With `page_port: 7130` under `[engine]` it also shows a
  read-only page at `http://<this computer>:7130`: the next step, results per
  material and the history. No password. 0 turns it off.
- **Little slicer.** A small STL that lands in the G-code or config folder is
  sliced with the saved calibration values (`jks_slicer.py`, one background
  process at low priority), with supports where they are needed. If another side down
  needs less support, the popup can turn the part over. It waits for prints and tests, and is stopped when a
  print starts. A popup offers to print it. `slice_stl: 0` turns it off.
- **Another filament.** `JKS_CHANGE_FILE` makes a copy of a sliced file for another
  material (`jks_convert.py`, one background process at low priority). It needs about
  2.3 times the size of the file as free disk space, and stops when a print starts.
- **A brim.** `JKS_ADD_BRIM` makes a copy of a sliced file with a brim around the parts
  (`jks_brim.py`). It takes the same room on the disk, and also stops when a print starts.
- **Handshake.** Tells JKS it is running (`_JKS_STATUS` shows `+ Engine` and its version).
  `_JKS_ENGINE_PING` checks it is answering. Engine-only buttons hand over to
  Engine only for the features it says it has.

## Install on the printer

Over SSH, as your normal printer user:

    cd ~
    git clone https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git
    ~/JaCaL-Klipper-Suite/install.sh

and say yes to JKS Engine. It is the installer for all of JKS.

It checks Python, makes `jks_engine.cfg` for this printer, starts Engine as a
service (systemd, or a crontab `@reboot` line on hosts without it), lets
Moonraker restart it, and adds an `[update_manager jks]` block to
moonraker.conf (with a backup) so updates show in Mainsail and Fluidd.
JKS Macro and Engine share one `[update_manager jks]`
entry, which restarts Klipper after an update. Moonraker won't restart other
services from that entry, so Engine notices its own code changed and starts
itself again within a minute, never during a print or a JKS test.
Crash notes go in `printer_data/logs/crashes/`, so they show under Logs in
Mainsail. `~/JaCaL-Klipper-Suite/engine/install.sh --uninstall` takes the service away again.

## Run it by hand

On the printer host:

    python3 jks_engine.py

From another computer, for one or more printers:

    python3 jks_engine.py --printer larry=192.168.1.20 --printer chris=192.168.1.21

`--dry-run` watches and logs what Engine would do, but sends nothing to the
printer - handy for trying it on a printer that is mid-print.

Or copy `jks_engine.cfg.example` to `jks_engine.cfg` and list the printers there.


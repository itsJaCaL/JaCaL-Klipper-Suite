# JKS beta testing

Thanks for testing the JaCaL Klipper Suite. This page covers setting it up, which half to use, what to try and how to report back.

JKS is in beta. It runs every day on two of my own printers (an AWD CoreXY with triple Z, Cartographer and an ERCF, and a Sonic Pad Ender 3 S1 Pro), but it hasn't met your printer yet. Back up your config folder before you start.

## Testing the root guide?

JKS can root a Creality printer or pad from the Root switch on its screen, then install itself. If you'd like to help test that:

- **Most devices (K1 / K2 / Ender-3 V3 / Nebula Pad / Sonic Pad):** open [root_test_screen_switch.html](root_test_screen_switch.html) in your browser (type your printer's IP and every command fills in), or read [ROOT_TEST_SCREEN_SWITCH.md](ROOT_TEST_SCREEN_SWITCH.md).
- **A 2025 K1C with no Root menu:** that one may be locked — use [root_test_2025_k1c.html](root_test_2025_k1c.html) / [ROOT_TEST_2025_K1C.md](ROOT_TEST_2025_K1C.md), which works out whether it can be rooted at all before anything is changed.

The guide has only run on fake printers so far, so back up your config and keep a stock firmware file handy first.

## The two halves

**JKS Macro** is a set of Klipper macros. It works on any Klipper printer with nothing else installed: print start and end, pause and resume, filament load and unload, parking, bed mesh, gantry leveling, nozzle and plate tracking, Happy Hare, and the calibration wizards. Every step that needs you opens a popup in Mainsail or Fluidd.

**JKS Engine** is a small Python service that sits next to Moonraker. It only does what macros can't:

- explains Klipper crashes in plain English when the printer comes back
- catches typos in commands and suggests the right one
- checks your Spoolman spool has enough filament (and the right material) before and during a print
- reads each sliced file when you upload it and tells you if your slicer isn't set up for JKS
- compares your slicer settings with your calibration results

**Use Macro only** if you can't SSH into your printer, run a locked-down screen, or just want the macros. Nothing in Macro needs Engine.

**Add Engine** if you use Spoolman, want crash explanations, or want JKS to check your sliced files. If Engine stops, the printer carries on with Macro.

## Set up JKS Macro

### With updates (recommended, needs SSH)

    cd ~
    git clone https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git
    ~/JaCaL-Klipper-Suite/install.sh

Then:

1. Add `[include jks/jks_loader.cfg]` near the top of `printer.cfg`.
2. Make sure `printer.cfg` has `[pause_resume]`, `[exclude_object]` and `[respond]`.
3. Set up `[save_variables]` in `jks_user/jks_user_config.cfg` (instructions are in the file).
4. Restart Moonraker, then Klipper. The console should say `JKS 0.7.10-macro ready` (or newer).
5. Set up your slicer: [ORCA_SETUP.md](ORCA_SETUP.md).
6. Type `JKS_SETUP`. It walks you through material, nozzle, plate and park, and gives you the start G-code to paste. After that, `JKS` opens the menu.

Updates then show in Mainsail and Fluidd under the Update Manager as **jks**, and Klipper restarts itself after one. JKS Engine restarts itself too, once no print is running.

### Without SSH

Upload the `jks` and `jks_user` folders into your config folder from Mainsail or Fluidd, then do steps 1 to 6. You won't get updates in the Update Manager this way.

## Add JKS Engine

    ~/JaCaL-Klipper-Suite/engine/install.sh

It asks for your sudo password once to set up the service. Restart Moonraker afterwards. Type `_JKS_STATUS` and it should show `+ Engine` and its version.

## Your settings

Never edit files inside `jks/`, because updates replace them. Copy any `variable_` line from `jks/core/settings_default.cfg` into `jks_user/jks_user_config.cfg` and change it there. Most everyday settings are also in **JKS → Settings**.

## What to test

Anything you'd normally do. The things I most want real-world reports on:

- a normal print start and end on your printer
- the setup wizard (`JKS_SETUP`)
- pause, filament change and resume
- the calibrations in **JKS → Calibrate**, especially 16 and 17
- new in 0.7.0: **Pick tests, or run them all**. Start with two or three tests and stay with the printer
- new in 0.7.0: **Calibrate the probe itself**, if you have a Cartographer, Beacon or Eddy. It has not run on a real printer yet, so keep a hand on the power switch
- the same tests as G-code files, from the `JKS_tests` folder in your G-code files
- purge modes: `purge_mode: 'line'`, `'flush'` or `'both'`
- Engine: Spoolman checks, the slicer check, a crash explanation if Klipper ever stops

## Reporting a problem

Post in the JaCaL beta channel or open an issue on GitHub with:

1. your printer, board, probe and anything unusual (AWD, multi Z, MMU)
2. what you did and what happened
3. the console lines around it, and `klippy.log` if Klipper stopped
4. the output of `_JKS_STATUS`

## Extras you can try

All beta. The first two are for printers that already run well with JKS.

- **Slice a small STL on the printer** (Engine): upload it, or use `JKS_SLICE`. See the [README](../README.md#print-a-small-stl-or-3mf-without-a-slicer).
- **Speed curve** (Engine): JKS finds how fast your motors can go. In the speed test menu.
- **JKS look and buttons in Mainsail or Fluidd**: see the [README](../README.md#jks-look-and-buttons-in-mainsail).
- **JKS Deck**: a page for your browser with JKS built in, next to your normal Mainsail. See [deck/](../deck/README.md).
- **JKS Orca Sync**: puts your results into your Orca profiles. See [orca-sync/](../orca-sync/README.md).

The table at the top of the README says what has not run on a real printer yet. Try those only if you can stay with the printer.

## Coming later

- calibration results saved per spool
- more for less common printers: IDEX copy and mirror modes, tool changers

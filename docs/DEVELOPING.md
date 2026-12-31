# For developers

[Back to the README](../README.md)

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

`check_engine.py` tests Engine. `check_convert.py` changes files to another filament and compares them with the first ones, move by move (add your own G-code files to its command). `check_buttons.py` presses random JKS buttons on made-up printers and looks for anything that fails, moves during a print or heats too far, and then plays whole print files with pauses, runouts and cancels in them. `check_chaos.py` runs Engine against a Moonraker that drops out, goes silent and fills its disk. `check_slicer.py` (the little slicer), `check_mainsail.py`, `check_fluidd.py`, and on Linux `check_choices.py` (the installer, answered like a person does), `check_rootguide.py`, `check_root.sh` and `check_pad.py` (the real Moonraker, downloaded the first time) do the same for the other parts. `check_make_cfg.py /path/to/klipper` puts every sample config of Klipper through the printer.cfg maker. Two more for Linux: `check_install.py` cuts the installers off after every command and fills the disk, and `check_klipper.py /path/to/klipper` runs the macros, the test prints and sliced files inside the real Klipper code, without a printer (it needs a Klipper folder, gcc and Klipper's Python packages).

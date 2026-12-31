# Calibration notes

[Back to the README](../README.md)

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

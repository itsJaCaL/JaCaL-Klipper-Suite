# Print without a slicer, and change a sliced file

[Back to the README](../README.md)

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

JKS Orca Sync is an OrcaSlicer plugin that puts your calibration results into your Orca profiles, with a preview of every change. It is a local install for now: see [`orca-sync/`](../orca-sync/README.md).

# OrcaSlicer setup for JKS

**Quickest:** type `JKS_SETUP` in the console. Its last step prints the right boxes for your printer (normal or Happy Hare) so you can copy them straight from the console.

Open **Printer settings → Machine G-code** and paste these three boxes. They are the same for JKS Macro and JKS Engine, so you never have to change them when you upgrade.

## Machine start G-code

```gcode
_JKS_PRINT_START BED_TEMP=[bed_temperature_initial_layer_single] EXTRUDER_TEMP=[nozzle_temperature_initial_layer] CHAMBER_TEMP=[chamber_temperature] FILAMENT_TYPE=[filament_type] NOZZLE_DIAMETER=[nozzle_diameter] NOZZLE_TYPE=[nozzle_type] LAYER_HEIGHT=[layer_height] LINE_WIDTH=[line_width] INITIAL_TOOL=[initial_tool] MESH_MIN={first_layer_print_min[0]},{first_layer_print_min[1]} MESH_MAX={first_layer_print_max[0]},{first_layer_print_max[1]} WAIT=1
_JKS_START_WAIT
_JKS_START_WAIT
SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]
```

Keep the `_JKS_PRINT_START` line on **one line**, with the two `_JKS_START_WAIT` lines right under it. They hold the print there while the bed or chamber heat soaks, so your printer doesn't send a pause and a resume message. Without them (and `WAIT=1`) the soak still works, but it pauses the print.

The last line tells Klipper how many layers there are. Without it Klipper ignores the layer number too, so your screen cannot show "layer 12 of 100". JKS 0.6.17 and older left this line out for printers without a filament changer: add it if yours is missing.

**Optional, build plates:** if you set the plate type in Orca (Plate settings), add `PLATE="[curr_bed_type]"` to the end of that line, quotes included. JKS then uses that plate's saved Z offset. Orca's "Smooth PEI Plate / High Temp Plate" counts as Smooth PEI in JKS. Leave it out if you don't use Orca's plate types, or every print says "Cool Plate".

**Optional, per-print switches** at the end of the same line: `MESH=0` (no mesh), `LEVEL=always|never|auto`, `PURGE=0`, `SOAK=0`. Handy in a second printer profile, e.g. "quick print, no mesh". To change a step for every print, use Print start in the JKS menu and leave these out: what stands in this line wins.

## Before layer change G-code

```gcode
SET_PRINT_STATS_INFO CURRENT_LAYER={layer_num + 1}
_JKS_LAYER_HOOK LAYER={layer_num + 1}
```

This also drives layer actions (`_JKS_LAYER_MENU`, pause at a layer). Don't add a second `SET_PRINT_STATS_INFO CURRENT_LAYER` line elsewhere, or each layer counts twice (JKS ignores the repeat, but other tools may not).

## After layer change G-code

Leave it **empty**. JKS does everything it needs in Before layer change.

If you came from KM (klipper-macros) or another macro set, this box often still has `AFTER_LAYER_CHANGE` or `BEFORE_LAYER_CHANGE` in it. Those macros were part of the old set, so Klipper prints `Unknown command` on every layer until you delete them.

## Machine end G-code

```gcode
_JKS_PRINT_END
```

## Filament change G-code (multi-colour on a single extruder)

```gcode
_JKS_M600
```

## Happy Hare (ERCF, Tradrack...) instead

Use these boxes on an MMU printer in place of the ones above.

**Machine start G-code.** Keep the `MMU_START_SETUP` line on one line, and the `_JKS_PRINT_START` line on one line:

```gcode
MMU_START_SETUP INITIAL_TOOL={initial_tool} TOTAL_TOOLCHANGES=!total_toolchanges! REFERENCED_TOOLS=!referenced_tools! TOOL_COLORS=!colors! TOOL_TEMPS=!temperatures! TOOL_MATERIALS=!materials! FILAMENT_NAMES=!filament_names!
MMU_START_CHECK
_JKS_PRINT_START BED_TEMP=[bed_temperature_initial_layer_single] EXTRUDER_TEMP={nozzle_temperature_initial_layer[initial_tool]} CHAMBER_TEMP=[chamber_temperature] FILAMENT_TYPE={filament_type[initial_tool]} NOZZLE_DIAMETER=[nozzle_diameter] NOZZLE_TYPE=[nozzle_type] LAYER_HEIGHT=[layer_height] LINE_WIDTH=[line_width] INITIAL_TOOL=[initial_tool] MESH_MIN={first_layer_print_min[0]},{first_layer_print_min[1]} MESH_MAX={first_layer_print_max[0]},{first_layer_print_max[1]} WAIT=1
_JKS_START_WAIT
_JKS_START_WAIT
SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]
```

- `MMU_START_SETUP` and `MMU_START_CHECK` stay Happy Hare's. They pass your colours and materials to the MMU and check that every tool the print needs has filament.
- Leave out `MMU_START_LOAD_INITIAL_TOOL`. JKS loads the first tool itself, after the nozzle is hot and the bed is meshed.
- `[initial_tool]` picks the temperature and material of the first tool you print with, not always T0.
- JKS skips its "loaded material" check on an MMU. Happy Hare knows what is in each gate.

**Machine end G-code:**

```gcode
MMU_END
_JKS_PRINT_END
```

**Change filament G-code:** keep `T[next_extruder]`. Happy Hare runs the tool change, not JKS and not M600.

**Leave the JKS print aliases off.** Happy Hare's `client_macros.cfg` already owns PAUSE / RESUME / CANCEL_PRINT, and JKS calls them.

**Pause popup and gate check.** JKS sets Happy Hare's `user_pause_extension` and `user_resume_extension` at start-up (only if they are empty), so an ERCF error opens the JKS pause popup. At print start JKS checks each tool's material against the gate it maps to. Turn them off with `hh_pause_popup: False` or `gate_material_check: False` in `jks_user_config.cfg`.

## Other Orca settings that matter

| Setting | Where | Why |
| --- | --- | --- |
| **Label objects** = on | Others → G-code output | Lets JKS mesh only under the print and lets you skip a failed part. Needs `[exclude_object]` in printer.cfg. |
| **Arc fitting** = off, unless you have `[gcode_arcs]` | Quality → Precision | Klipper rejects G2/G3 moves without it. |
| **Use firmware retraction** = optional | Printer → Extruder | Only if printer.cfg has `[firmware_retraction]`. |
| **Filament type** set correctly | Filament → Basic information | JKS checks this against what you told it is loaded. |
| **Nozzle diameter** set correctly | Printer → Extruder | JKS checks this against the nozzle you said is fitted. |
| **Nozzle type** set correctly | Printer → Basic information | JKS checks it against the nozzle you said is fitted, and stops a CF / GF filament from printing on a brass or stainless nozzle. Leave it on "Undefine" and JKS just uses what you told it. |

## Where JKS test results go in Orca

JKS saves these per material and shows them in the popup when you pick. Orca has to carry them, because only the slicer knows which line is short, which is an overhang and where the seam is.

| Result | Where in Orca |
| --- | --- |
| Adaptive pressure advance (lines of PA, flow, acceleration) | Filament → Advanced: tick **Enable adaptive pressure advance**, paste the lines into the measurements box |
| Small area flow (lines of length, factor) | Process → Quality: tick **Small area flow compensation**, paste into **Flow compensation model** |
| Scarf seam length and flow | Process → Quality → Seam: **Scarf joint seam**, **Scarf length**, **Scarf joint flow ratio** |
| Overhang speeds (4 numbers) | Process → Speed: tick **Slow down for overhangs**, then the 10-25%, 25-50%, 50-75% and 75-100% boxes |
| Shrinkage XY and Z | Filament → Advanced: **Shrinkage (XY)**, **Shrinkage (Z)** |
| X-Y contour and hole compensation | Process → Quality → Precision: **X-Y contour compensation**, **X-Y hole compensation** |

## Runout sensor

In printer.cfg, set your sensor to call JKS instead of the plain pause:

```ini
[filament_switch_sensor runout]
pause_on_runout: False
runout_gcode: _JKS_RUNOUT
switch_pin: ...
```

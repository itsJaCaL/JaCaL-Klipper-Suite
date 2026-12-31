# JKS settings

[Back to the README](../README.md)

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

## Purge and flush

The **line** primes the nozzle next to the print. The **flush** pushes a lot more through, for a colour change or a nozzle with old plastic in it: into your purge bucket if you set `flush_x` and `flush_y`, otherwise onto a flat pad in the bed corner furthest from the print. **both** flushes, wipes on the brush if you have one, then draws the line. Add `PURGE=flush` (or `line`, `both`, `none`) to the slicer start line to choose per print.

The first print after a filament change draws a bigger purge line (`purge_change_amount`), then it goes back to normal by itself. JKS notices when you load or unload with its own buttons, when the active Spoolman spool changes (JKS Engine), and when a print starts on a different Happy Hare gate. If you swapped filament by hand, press **I changed filament by hand** in the `JKS` menu. Both amounts are in the `JKS` menu under Settings. Needs `[save_variables]`.

## Happy Hare and Spoolman

Happy Hare sends its gate list to Spoolman 2.5 seconds after Klipper starts, before Moonraker is ready, so you get a red "Error while pushing gate map to spoolman" line. JKS sends it again 12 seconds later, so Spoolman is right either way. To lose the red line, set `spoolman_support: off` in Happy Hare's `mmu.cfg` and `variable_hh_spoolman_mode: 'push'` (or `'pull'` / `'readonly'`) in your JKS settings. JKS then switches Happy Hare's Spoolman sync on once Moonraker is ready.

Give each gate its Spoolman spool with `MMU_GATE_MAP GATE=1 SPOOLID=73` (gate and spool number). Happy Hare clears the active spool when it unloads and sets it again from the gate when it loads, so without this Spoolman, and the JKS Engine checks, don't know which spool is printing. Happy Hare fills in the gate's material and colour from Spoolman.

## Use the normal command names (optional)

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

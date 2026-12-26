# Changelog: JKS Orca Sync

Versions: `X.0.0` public release · `x.Y.0` feature · `x.x.Z` fix · `0.x.x` internal testing.

## 0.3.0 (internal testing, not published)

- **New: speeds and accelerations from the JKS speed curve** (JKS Engine 0.6.0). Travel speed and acceleration from the curve's best travel point; outer wall acceleration from the input shaper's limit (never over travel); inner wall, sparse and solid infill speeds lowered to what the hotend can melt (85% of max flow at that line width and layer height), with the motors' safe acceleration at that speed. First layer is left alone. With no JKS shaper result (no accelerometer), the outer wall limit comes from the shaper in printer.cfg, worked out the way Klipper suggests max_accel. Nothing changes until the speed curve has been run.
- **0.2.1 fixes:** one Orca prompt per printer (asks for the bare address, like Workbench), Put these back leaves the JKS PA table when the old one was empty, History wraps long PA tables so Re-apply stays visible.

## 0.2.0 (internal testing, not published)

- **New: saves the profile for you (newer OrcaSlicer only).** When OrcaSlicer offers plugin tools with `preset_save` (OrcaSlicer 2.6 / current master), the changed profiles are saved automatically after Apply, and after Put these back. Orca 2.5.3 doesn't have them: the tab says so and you save in Orca as before. Switch it off with the tick box under Apply. System profiles are never saved over.
- **New: "What's wrong?"** Tick what you see (stringing, poor extrusion, bulging corners, fast prints failing, layer problems, wrong size) and get the JKS tests to run, in JKS's order, with what each one fixes and where it is in `JKS_CALIBRATE`. It only recommends: nothing starts on the printer.
- **New: calibration session.** "Track these as a session" shows a progress bar and done / next / to do for each test. A test ticks itself off when JKS saves a new result (an old result doesn't count), or tick it by hand. The session is kept if Orca closes.
- **New: PA re-check.** The plugin remembers PA and flow each time it reads a printer. If flow has moved 3% or more since PA was measured, it says to run Pressure advance again (on Read, in the preview notes and in the session).
- **New: History.** The last 30 results applied to each filament profile, with **Re-apply** (a backup is kept first, the same as Apply).
- **Fixed (again): adaptive PA "validation failed" pop-up.** Settings are now always sent to Orca switches-off first, then tables, then switches-on, whatever order they come in (Apply, Put these back, Re-apply). Ticking Adaptive pressure advance without its table, on a profile with the empty 0,0,0 table, now stops with a plain message instead of Orca's pop-up.
- **Fixed: second printer "audit permission".** If you press Read on a printer added since Orca loaded the plugin, it is now saved for you, so turning the plugin off and on asks Orca for its address (before, a printer that was never saved stayed unapproved however often you turned the plugin off and on).

## 0.1.2 (internal testing, not published)

First real test in OrcaSlicer (Chris, 2026-12-18): Apply and the preview worked, no freeze.
- **Fixed: "Adaptive Pressure Advance model validation failed" pop-up on Apply.** The PA table is now set before adaptive PA is switched on (Orca checked its empty 0,0,0 table first). Put these back works in reverse order for the same reason.
- **Fixed: a newly added printer failed with "audit permission required".** Orca can't ask about an address from a background thread, and its prompt at that point only covers one exact web address. Reading now runs on Orca's own worker, and after saving a new address the tab says to turn the plugin off and on once, so Orca approves the whole address.
- **Changed:** the example address has no port (a port makes Orca approve one exact address only) and no printer name. No longer asks for background threads.

## 0.1.1 (internal testing, not published)

- **Fixed: profile edits now happen on OrcaSlicer's own plugin worker.** 0.1.0 edited profiles from a thread it started itself, which Orca's API doesn't cover. Apply and Put these back now run straight from the tab's message handler, the same way Dynamic Flow Temp's "Switch on" button does.
- **Fixed: the "saved file" profile list was always empty.** Orca 2.5.3 gives the profile list as a method, and 0.1.0 read it as a value, so only the selected profiles could ever be picked.
- **Fixed: unsaved edits were ignored.** The preview now reads the unsaved copy Orca slices with, so after Apply nothing is offered a second time and backups hold the right old values.
- **Fixed: saved files keep their own shape.** A setting stored as a list stays a list and a single value stays single (Orca versions differ, e.g. bridge speed).
- **Fixed: old values from Orca are always shown as text**, whether Orca hands them over as text, lists or true/false.
- **Fixed: a stray JKS variable no longer shows as a material** (`jks_cal_pla|primary_safc` on Chris).
- **Changed: no faked permission prompt.** Read first makes one quick real request to the printer, which gives a clear error straight away if the address is wrong.
- **Changed:** the version shows next to the heading; no printer names built in (starts with one empty "Printer 1").

## 0.1.0 (internal testing, not published)

- First version: read JKS results from Moonraker, preview every Orca change, apply ticked ones,
  backups and restore. Flow ratio set to 1 in Orca so it doesn't stack with JKS's M221.

# JKS Orca Sync

**Beta, and a local install for now.** An OrcaSlicer plugin that reads the calibration results JKS saved on your printer
and puts them into your Orca profiles. You see every change first (setting, profile, old value, new value, why), and only
the ones you tick are applied. It will go to the other Orca plugins once a few people have tested it.

Tried in OrcaSlicer 2.5.3 on two printers up to version 0.2.1. The new part of 0.3.0, speeds and accelerations from the
speed curve, has only been tested on the PC.

## Install

1. Save or close your project in OrcaSlicer.
2. **Plugins**, the arrow, **Install local plugin**: pick `JKS_Orca_Sync_any_any.py` from this folder, then **Activate**.
3. Open the **JKS Sync** tab. The top says **v0.3.0**.

There are no automatic updates. For a newer version, do the same again with the new file. Your printers, backups and
history stay.

## Use

1. Run some JKS calibrations on the printer first.
2. Type in the printer's address, like `http://192.168.1.50` (no port), and press **Save printers**.
3. Press **Read from printer**. The first time after Orca starts, Orca asks if the plugin may use that address: press Yes.
4. Pick the material and the profiles, press **Preview changes**, untick what you don't want, then **Apply ticked**.
5. Save the changed profiles in Orca.

Changed your mind? **Backups**, **Put these back**. Every Apply keeps the old values first.

## Who owns what

| Setting | Lives in | What the plugin does |
| --- | --- | --- |
| Flow | **JKS** (at print start) | Sets Orca's flow ratio to 1, so the two never multiply |
| Pressure advance | **JKS** (at print start) | Sets Orca's to the same number |
| Adaptive pressure advance table | Orca | Turns it on and copies the JKS table |
| Max volumetric speed | Orca | About 85% of what JKS measured |
| Temperature | Orca | The JKS tower result; the first layer keeps your offset |
| Retraction | JKS with `[firmware_retraction]`, otherwise Orca | Turns on firmware retraction, or fills in length and speed |
| Fan, layer time, shrinkage, diameter | Orca | Copies the JKS results |
| Bridges, elephant foot, holes, ironing, small areas, scarf seam, overhang speeds | Orca | Copies the JKS results |
| Speeds and accelerations (JKS speed curve) | Orca | Travel, outer wall, inner wall and infill; the first layer is left alone |
| Smooth time, heat soak, corner speed, fit gap | JKS | Shown as notes, nothing to change in Orca |

## Not done yet

- Happy Hare flush volumes (`jks_mmu_flush`) are not copied. Type them into Orca by hand.
- Profiles that are not selected are changed in their file (a copy is kept). Restart Orca to see it. Not tried much yet.
- Saving by itself needs OrcaSlicer 2.6 or newer, and has not been tried on a real one.

## Take it off

**Plugins**, JKS Orca Sync, **Uninstall**. Its own data is in `orca_plugins/jks_orca_sync_data` in Orca's folder: delete that
too if you don't want the backups and history.

## Tests

    python orca-sync/tests/test_jks_orca_sync.py
    python orca-sync/tests/test_speed_curve.py
    python orca-sync/tests/test_v020.py

They use a made-up Orca, so they need no printer and no OrcaSlicer.

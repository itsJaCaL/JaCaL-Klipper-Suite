# Changelog

Older versions are described in [ROADMAP.md](ROADMAP.md).

## 0.6.5 (Macro)

Every calibration test print now shows its values, so nothing has to be counted. The popups start with the same value, like `PA 0.04 (arrow 5)`.

- **Pressure advance:** 11 arrows, 4 layers tall, each with its PA printed in front of it (was 11 lines, one layer thick). About 1 g and 5 minutes.
- **Towers with 10 mm bands and 8 mm numbers:** pressure advance tower, smooth time, ringing and overhang fan. The overhang test is now one tower with a leaning fin on every band.
- **Minimum layer time:** a 14 mm tower (was 10) with 12 mm bands. The plain part above each number is the one to judge. It tries 15, 10, 7, 5 and 3 seconds, or 5, 3, 2, 1.5 and 1 with strong cooling.
- **Corner speed:** the speeds are pressed into the left wall. 70 mm tall, was 35.
- **Flow and ironing:** 25 mm squares (was 20) and more layers, with the percentage in front of each.
- **Small area flow:** the flow in front of every island, and how long its lines are at the end of each bar.
- **Scarf seam:** the length in front of each tube, and a post beside them with the flow of each band.
- **Overhang speeds:** 4 mm zones, with each box's speeds printed behind it.
- **Bridging, Z offset strip, adaptive PA, fit, holes, size and second nozzle:** numbers or letters beside each part.

The taller tests take longer and use more filament. With a 0.4 mm nozzle the PA tower is about 16 g and 30 minutes, and needs 120 mm of Z.

After updating: restart Klipper. No settings to change. A result still waiting from an older test can be picked as normal.

Not run on a real printer yet.

## 0.6.4 (Macro)

- **Retraction test you can read.** Same style as the temperature tower: 10 mm bands with the retraction in mm printed on the front of each, and an open 25 mm window that shows the strings. It pulls back only for the trips over the window. About 13 g and 50 minutes with a 0.4 mm nozzle, and it needs about 80 mm of Z.
- **Retraction speed test** is redone the same way, with the speed on each band. About 11 g and 45 minutes.
- The popups for both now start with the value, like `0.6mm (band 3)`.

After updating: restart Klipper. No settings to change.

Not run on a real printer yet.

## 0.6.3 (Macro)

- **A failed Happy Hare gate check now stops a test.** Tests sent as a file carried on after Happy Hare paused them: they heated up, loaded and drew the purge line, then sat there with the nozzle at Happy Hare's default 200C. JKS now cancels the test before anything heats and says why. Sliced prints were not affected.
- **Happy Hare gets the right tool for a test.** On any tool but T0, the test's temperature and material were stored against T0. They now go to the tool being tested, so the check that the gate holds the right material works for tests too.

After updating: restart Klipper. No settings to change.

Not run on a real printer yet.

## 0.6.2 (Macro and Engine)

- **Temperature tower you can read.** The temperature is printed on the front of every band in 8 mm digits. Bands are 10 mm instead of 5, and each one has a 25 mm bridge, a window that shows strings and a leaning fin, so there is something to judge. It uses about 15 g and an hour with a 0.4 mm nozzle (was 5 g and 23 minutes) and needs about 80 mm of Z.
- **False "Wrong filament?" alarm fixed.** With several filaments in the Orca project, Engine compared the spool with the first one in the list, even when the print didn't use it. It now looks only at the filaments the file uses. On Happy Hare the check of each gate at print start does this job, so Engine stays quiet.

After updating: restart Klipper, then JKS Engine. No settings to change.

The tower has printed from start to finish on two printers, in ABS and TPU. The alarm fix has not been seen working on a real printer yet.

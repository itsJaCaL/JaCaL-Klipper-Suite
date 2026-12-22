# Changelog

Older versions are described in [ROADMAP.md](ROADMAP.md).

## 0.6.2 (Macro and Engine)

- **Temperature tower you can read.** The temperature is printed on the front of every band in 8 mm digits. Bands are 10 mm instead of 5, and each one has a 25 mm bridge, a window that shows strings and a leaning fin, so there is something to judge. It uses about 15 g and an hour with a 0.4 mm nozzle (was 5 g and 23 minutes) and needs about 80 mm of Z.
- **False "Wrong filament?" alarm fixed.** With several filaments in the Orca project, Engine compared the spool with the first one in the list, even when the print didn't use it. It now looks only at the filaments the file uses. On Happy Hare the check of each gate at print start does this job, so Engine stays quiet.

After updating: restart Klipper, then JKS Engine. No settings to change.

Not run on a real printer yet.

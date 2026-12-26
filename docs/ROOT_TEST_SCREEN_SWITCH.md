# Testing the JKS root guide (Creality printers and pads with a Root switch)

Thanks for helping me test this. This is for a Creality printer or pad that has a **Root account** switch on its screen — a K1 / K1C / K1 Max / K1 SE, a K2, an Ender-3 V3 (KE / Plus), a **Nebula Pad**, or a Sonic Pad. (A 2025 K1C with *no* Root menu is a different case — tell me and I'll send you the other guide.)

**Be straight with yourself before you start:** the root guide has only ever run on fake printers I set up on my PC — never a real one. Turning root on is Creality's own switch and is reversible (factory reset, or reflash from their site), but installing over SSH can still go wrong. The guide backs your config up to your PC first and puts it back by itself if Klipper won't start. Go at your own pace, read what it says, and stop and message me the moment anything looks off. Back up your config folder yourself too, if you can, and keep a stock firmware file from Creality handy.

## What you need

- A PC on the same network as the printer.
- Python 3.8 or newer on the PC.
- SSH on the PC. On Windows: Settings → System → Optional features → OpenSSH Client.
- The printer's IP address (on the printer's network screen), e.g. `192.168.1.50`.
- The JKS folder on your PC (the `JaCaL-Klipper-Suite` folder). Run the commands below from inside it.

Everywhere below, swap `YOUR_IP` for your printer's actual address.

---

## Part A — turn Root on (on the screen)

Find the Root account menu for your device:

- **K1 / K1C / K1 Max / K1 SE, K2 / K2 Plus / K2 Pro, Ender-3 V3 / V3 KE / V3 Plus, Nebula Pad** → **Settings → Root account information**
- **Sonic Pad** → **Configure → Other settings → Root account**

Then:

1. Open that menu, read it, tick the box, wait about **30 seconds**, press OK.
2. **Write down the user and password it shows.**
3. **No such menu?** The firmware is too old — update it on the screen first, then look again. (If it's a 2025 K1C and there's still no menu after updating, that's the locked case — tell me and I'll send the other guide.)

That's root on. Now SSH is open and the guide can do the rest.

---

## Part B — install JKS

Low risk: the guide saves a backup to your PC before it changes anything, and if Klipper won't start with JKS, it puts your old `printer.cfg` back on its own.

**1. Run the guide from your PC:**

    python tools/jks_root.py YOUR_IP

This installs the macros **and** JKS Engine. Want the macros only (lighter, no Python service)? Add `--no-engine`:

    python tools/jks_root.py YOUR_IP --no-engine

It will, asking you before every change:

- look at the printer and show you what it found,
- save a backup of your config to your PC,
- offer to put Moonraker and JKS Deck on it **if it has none** (most printers already run Moonraker, so this step is usually skipped),
- send JKS over and install it,
- add one line to `printer.cfg` and restart Klipper — undoing itself if that fails.

Your own SSH asks for the printer password once per step. The tool never sees it.

**2. Check it worked.** In the Mainsail or Fluidd console:

- Type `JKS` — the menu should open.
- Run `JKS_BUG_REPORT WHAT="test"` — it should report the JKS version.
- Open **JKS → Calibrate** and run one calibration (any one) to see a wizard work end to end.

**3. Send me back:**

- whether root switched on, **which device** it is, and the **firmware version** (Settings → about),
- the `JKS_BUG_REPORT` output and the version the `JKS` menu showed,
- one calibration you ran, and anything that looked wrong.

### If something goes wrong in Part B

The guide tries to put your old `printer.cfg` back by itself. If it can't, it prints exactly what to do (remove the one `[include jks/...]` line in Mainsail/Fluidd and restart, or re-run with `--restore`). Send me the **full terminal output**, plus `JKS_BUG_REPORT` and a photo if the screen is involved.

To undo everything later and go back to your saved config (swap in the backup file it saved):

    python tools/jks_root.py YOUR_IP --restore jks-root-backups/THE_BACKUP_FILE.tar.gz

---

## What I most want back

1. Did Root switch on? Which device, and what firmware version?
2. Did JKS install, and what version did it report?
3. One calibration run from **JKS → Calibrate**, and anything that broke.

Message me on the beta channel or open an issue on GitHub. Thank you — this is the stuff I can't do without your printer in the room.

# Testing the JKS root guide on a 2025 K1C

Thanks for helping me test this. You're the first person outside my own bench to run the JKS root guide, and a 2025 K1C is exactly the printer I can't test myself.

**Be straight with yourself before you start:** the root guide has only ever run on fake printers I set up on my PC — never a real one. Rooting a printer can, in the worst case, brick it. Nothing in Part A can hurt your printer. Part B makes changes, but the guide backs your config up to your PC first and puts it back by itself if Klipper won't start. Go at your own pace, read what it says, and stop and message me the moment anything looks off. If you're not comfortable, stop — no hard feelings.

Back up your config folder yourself too, before you touch anything, if you can.

## What you need

- A PC on the same network as the printer.
- Python 3.8 or newer on the PC.
- SSH on the PC. On Windows: Settings → System → Optional features → OpenSSH Client.
- The printer's IP address (on the printer's network screen), e.g. `192.168.1.50`.
- The JKS folder on your PC (the `JaCaL-Klipper-Suite` folder). Run the commands below from inside it.

Everywhere below, swap `YOUR_IP` for your printer's actual address.

---

## Part A — the safe part (no risk, do this first)

Do these two things and send me the results **before** you change anything. Even if we stop here, this part alone is worth a lot to me.

**1. Run the checker from your PC.**

    python tools/jks_root.py YOUR_IP --check

On a printer that isn't rooted yet this **won't** log in — that's expected, not a fault. It prints a list of the three kinds of device and says SSH is closed. Copy everything it printed and send it to me.

**2. Look at the printer's own screen.** This is the real answer for a stock printer.

Go to **Settings** and look for a menu called **Root account information**.

- **The menu is there** → your K1C can be rooted the normal, supported way. Go to Part B.
- **No such menu** → this is the 2025 lockdown. JKS can't root this one, and I'm not going to ask you to run anything risky. Send me a photo of the Settings screen and the **exact firmware version** (Settings → about / firmware), and stop here. That's genuinely the result I need. (If you want to go further on your own, read the last section.)

**3. Either way, send me the exact firmware version.** It's the one number that decides everything on these 2025 boards.

---

## Part B — only if the "Root account information" menu is there

This is the real test. Low risk: the guide saves a backup to your PC before it changes anything, and if Klipper won't start with JKS, it puts your old `printer.cfg` back on its own.

**1. Turn root on, on the screen.** Settings → Root account information → read it, tick the box, wait about 30 seconds, press OK. **Write down the user and password it shows.**

**2. Run the guide from your PC** (no `--check` this time):

    python tools/jks_root.py YOUR_IP

This installs the macros **and** JKS Engine. Want the macros only (lighter, no Python service)? Add `--no-engine`:

    python tools/jks_root.py YOUR_IP --no-engine

It will, asking you before every change:

- look at the printer and show you what it found,
- save a backup of your config to your PC,
- offer to put Moonraker and JKS Deck on it if it has none,
- send JKS over, install it, and add one line to `printer.cfg`,
- restart Klipper — and if that fails, undo itself.

Your own SSH asks for the printer password once per step. The tool never sees it.

**3. Check it worked.** In the Mainsail or Fluidd console:

- Type `JKS` — the menu should open.
- Run `JKS_BUG_REPORT WHAT="k1c test"` — it should report the JKS version.
- Open **JKS → Calibrate** and run one calibration (any one) to see a wizard work end to end.

**4. Send me back:**

- the `JKS_BUG_REPORT` output,
- whether the `JKS` menu opened and what version it showed,
- anything that looked wrong.

### If something goes wrong in Part B

The guide tries to put your old `printer.cfg` back by itself. If it can't, it prints exactly what to do (remove the one `[include jks/...]` line in Mainsail/Fluidd and restart, or re-run with `--restore` and the backup it saved). Send me the **full terminal output**, plus `JKS_BUG_REPORT` and a photo if the screen is involved.

To undo everything later and go back to your saved config:

    python tools/jks_root.py YOUR_IP --restore jks-root-backups/THE_BACKUP_FILE.tar.gz

---

## If there's no Root menu, and you want to go further

Entirely your call, entirely your risk — I can't support this part.

Some 2025 K1Cs can still be rooted with a community software exploit. It is **not mine and not part of JKS**, a Creality firmware update can close it at any time, and rooting can brick the printer. I'm not giving steps for it here. If you choose to do it on your own and get root, come back and do **Part B** — JKS runs the same on a printer that's already rooted.

If you do, the one thing I really want is the **exact firmware version you rooted from**.

---

## What I most want back, in order

1. The `--check` output (Part A, step 1).
2. Is the "Root account information" menu there? And the exact firmware version.
3. If you got JKS on: the `JKS_BUG_REPORT` output.

Message me on the beta channel or open an issue on GitHub. Thank you — this is the stuff I can't do without a real 2025 K1C in the room.

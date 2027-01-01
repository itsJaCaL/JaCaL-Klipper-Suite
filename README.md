# JaCaL Klipper Suite (JKS)

**JKS helps you set up, calibrate and print on any Klipper printer, one step at a time.** It looks at what your printer has and tells you what to do next, in plain words with buttons to press.

By **JaCaL** (ItsJaCaL / 3D RoyaL Lab).

![The Calibrate page in JKS Deck: the tests on the left, the one you are doing on the right](docs/pictures/jks-deck-calibrate.png)

## What JKS does

- **Finds out what your printer has.** Probe, leveling, filament changer, sensors, fans and lights. It adapts to that, from a stock Ender 3 to a CoreXY with a filament changer.
- **Calibrates the printer.** Heater tuning (PID), extruder, bed level, Z offset, input shaper, top speed, skew and more.
- **Calibrates each filament.** Temperature, max flow, pressure advance, flow, retraction, bridging and many more. JKS draws the test prints itself, you pick the best one, and it saves the result for that filament.
- **Starts and ends your prints.** It heats, homes, levels, meshes just where the print is, and purges next to it. You choose which steps run.
- **Stops mistakes before they cost you.** Wrong filament loaded, wrong nozzle, a broken temperature sensor, carbon fibre on a brass nozzle.
- **Looks after pauses and filament.** Load, unload, colour change, cold pull, drying, and a pause that lets the nozzle cool and heats it again when you go on.
- **Changes things during a print.** Speed, temperature or fan now or from a layer you pick, pause at a layer, skip a part that failed.
- **Remembers your plates and nozzles.** Each build plate keeps its own Z offset, and each nozzle its hours and filament.
- **Works with filament changers.** Happy Hare, AFC / BoxTurtle and Trad Rack.
- **Tells you what to test again** after you change a part, like a new nozzle or hotend.
- **With JKS Engine:** explains crashes, checks your slicer files, works with Spoolman, slices small STLs on the printer, and changes a sliced file to another filament.

Every feature in detail: [Everything JKS does](docs/FEATURES.md).

**When do I use it?** On a new printer, after changing a part, or when your prints could look better. Klipper has to run already. JKS is not for printers with Marlin.

> **This is a public beta** (JKS Macro 0.7.12, JKS Engine 0.6.15). Expect bugs, keep a copy of your `printer.cfg`, and stay with the printer the first few times. [What has hardly been tested yet](docs/FEATURES.md#hardly-tested-yet)

## The three parts

| Part | What it is | Do I need it? |
|---|---|---|
| **JKS Macro** | The calibration, print start, filament and menus | Yes, this is JKS |
| **JKS Deck** | The web page in the picture. It goes next to your normal page | No, but it's the easiest way to use JKS |
| **JKS Engine** | A small helper: explains crashes, checks your slicer files, slices small STLs | No |

## Install

The same for every printer: a Raspberry Pi, or a Creality with root on (K1, K2, Ender-3 V3, Nebula Pad, Sonic Pad). Not during a print, please.

1. Log in to the printer with SSH. On a Raspberry Pi as your normal user, on a Creality as `root`.

2. Run these three lines:

   ```
   cd ~
   git clone https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git
   ~/JaCaL-Klipper-Suite/install.sh
   ```

3. It shows what you can install. Say yes or no to each part:

   ```
   JKS: this is what you can install:

     JKS Macro    calibration, print start, filament, menus. This is JKS itself.
     JKS Deck     a web page with JKS built in, next to the page you have.
     JKS Engine   explains crashes, checks your slicer files, slices small STLs.

   JKS: Install JKS Macro? [Y/n]
   JKS: Install JKS Deck? [Y/n]
   JKS: Install JKS Engine? [Y/n]
   ```

4. The rest goes by itself: it adds JKS to your `printer.cfg` and restarts Klipper. If Klipper doesn't start with it, your old file goes back.

5. Said yes to JKS Deck? Open `http://YOUR-PRINTER-IP:7140`.

6. Press **JKS_SETUP** in your macros. It asks for your filament, nozzle and plate.

7. Set up your slicer, or JKS does nothing when you print: [slicer setup](docs/ORCA_SETUP.md).

**Done!** From now on everything is behind the **JKS** button. Start with **Calibrate**: it shows which test comes next.

> **On a Creality this is very new.** It has run on one real Sonic Pad so far, and not yet on a real K1, K2 or Nebula Pad. It saves a copy of your config first. Keep a way back to Creality's firmware.

**No git or no SSH on your printer, or root is not on yet?** See [other ways to install](docs/INSTALL_OTHER_WAYS.md).

## Updates, or adding a part

- **JKS Macro and JKS Engine:** press update for **jks** in Mainsail or Fluidd.
- **JKS Deck:** press update for **JKS Deck** in the same list. Not in the list yet? Run `~/JaCaL-Klipper-Suite/install.sh` once more.
- **A part you skipped:** run `~/JaCaL-Klipper-Suite/install.sh` again and say yes to what you want. Your own settings stay.

## It doesn't work

- **Klipper doesn't start?** Put a `#` in front of `[include jks/jks_loader.cfg]` and restart Klipper. Then you're back to how it was.
- **Still stuck?** Type `JKS_BUG_REPORT WHAT="what went wrong"` in the console and [open an issue](https://github.com/itsJaCaL/JaCaL-Klipper-Suite/issues) with what it says.

## Read more

| | |
|---|---|
| [Everything JKS does](docs/FEATURES.md) | All features, what it detects, what it needs |
| [Slicer setup](docs/ORCA_SETUP.md) | The G-code to paste |
| [Calibration notes](docs/CALIBRATION.md) | Where each result is saved and used |
| [Settings](docs/SETTINGS.md) | Settings, normal command names, purge, Happy Hare |
| [All commands](docs/COMMANDS.md) | The full list |
| [Print without a slicer](docs/SLICING.md) | Small STLs, another filament, adding a brim |
| [Look and colours](docs/LOOKS.md) | JKS in normal Mainsail and Fluidd |
| [Other ways to install](docs/INSTALL_OTHER_WAYS.md) | Without git, without SSH, from your PC |
| [Creality printers and pads](docs/CREALITY.md) | Root, no Python, by hand |
| [JKS Deck](deck/README.md) · [JKS Engine](engine/README.md) · [JKS Orca Sync](orca-sync/README.md) | The other parts |
| [Help testing](docs/BETA_TESTING.md) · [Changelog](CHANGELOG.md) · [Roadmap](ROADMAP.md) · [For developers](docs/DEVELOPING.md) | |

## Credits

JKS runs on [Klipper](https://github.com/Klipper3d/klipper), and Engine talks to the printer through [Moonraker](https://github.com/Arksine/moonraker). Filament changers are driven by [Happy Hare](https://github.com/moggieuk/Happy-Hare). JKS is not part of any of them.

- The **corner speed** test uses the method of the cornering test in [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer): one spiral wall with pointed teeth, and a corner speed that rises with height. JKS draws its own shape.
- The **pressure advance** test is an arrow pattern with the values printed on it, an idea from [Andrew Ellis' pressure advance pattern](https://ellis3dp.com/Pressure_Linear_Advance_Tool/). JKS draws its own.

## Licence

GPL-3.0, the same as Klipper. See [LICENSE](LICENSE).

# Other ways to install JKS

[Back to the README](../README.md)

Most people don't need this page. The normal way is the three lines in the [README](../README.md#install).

## Creality without git, or without root yet: from your PC

A guide on your PC puts JKS on the printer. It also shows where the root switch is.

1. On your PC you need [Python 3](https://www.python.org/downloads/). Windows 11 usually has SSH already.

2. Download [the zip](https://github.com/itsJaCaL/JaCaL-Klipper-Suite/archive/refs/heads/main.zip) and unzip it.

3. Open the unzipped folder until you see `install.sh`. Right-click in it and pick **Open in Terminal**.

4. Look first. This changes nothing. Put your printer's own IP address in place of `YOUR-PRINTER-IP`:

   ```
   python tools/jks_root.py YOUR-PRINTER-IP --check
   ```

   It asks for a password: that's the one the printer showed when you turned root on.

5. Does it find your printer and its config folder? Then run it for real. It asks before each change:

   ```
   python tools/jks_root.py YOUR-PRINTER-IP
   ```

This way JKS is not in the update list. To update, download the zip and run the guide again. More about it: [Creality printers and pads](CREALITY.md).

## Without SSH

You get JKS Macro this way, without updates.

1. Download [the zip](https://github.com/itsJaCaL/JaCaL-Klipper-Suite/archive/refs/heads/main.zip) and unzip it.

2. Upload the folders `jks` and `jks_user` to your config folder, next to `printer.cfg`. In Mainsail that's under **Machine**, in Fluidd under **Configuration**.

3. Open `printer.cfg` and add this near the top:

   ```ini
   [include jks/jks_loader.cfg]
   ```

4. Look in `printer.cfg` for these three. Add the ones that are missing:

   ```ini
   [pause_resume]
   [exclude_object]
   [respond]
   ```

5. Does `printer.cfg` have `[save_variables]` already? Then skip this. If not, open `jks_user/jks_user_config.cfg` and take the `#` away in front of these two lines. Check that the path fits your printer, there are examples above it:

   ```ini
   [save_variables]
   filename: ~/printer_data/config/jks_user/jks_variables.cfg
   ```

6. Restart Klipper, press **JKS_SETUP** in your macros, and set up your slicer: [slicer setup](ORCA_SETUP.md).

To update, upload the `jks` folder again. Leave `jks_user` alone, that one is yours.

## Without questions

    ~/JaCaL-Klipper-Suite/install.sh --all

Or name the parts: `--macros`, `--deck`, `--engine`. On a Raspberry Pi it then leaves `printer.cfg` to you.

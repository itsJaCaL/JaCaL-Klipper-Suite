# Rooted Creality printers and pads

[Back to the README](../README.md)

K1, K2, Ender-3 V3, Nebula Pad and Sonic Pad. With git on the printer, use the three lines in the [README](../README.md#install). This page is for the rest.

**Early test version: it has run on one real Sonic Pad, the rest only on fake printer folders.** Keep a way back to stock firmware.

## Can your device be rooted?

There are three kinds, and only the first is one JKS can do for you:

1. **Root switch on the screen** - K1 / K1C / K1 Max / K1 SE, the K2 family, the Ender-3 V3 family, the Nebula Pad, and the Sonic Pad on 2024-and-earlier firmware. If the screen has a **Root account** menu, you are here: turn it on and run the guide below. This is the supported way.
2. **No root menu, but the chip is still open** - the 2025 K1C and newer K1-series, where Creality took the menu away. People get in with a community *software* exploit, not a cable. It is a bug, it is **not part of JKS**, and a Creality update can close it again. At your own risk: <https://gist.github.com/C0DEbrained/c6f508109e34f43a39f4c22e901408dd>
3. **Secure boot locked** - X2600E boards (the 2025 K1C chip). The chip checks a signature before it runs anything, so USB boot mode and the board buttons do not help: it answers the PC but refuses unsigned code, for good. There is no software way in. Stop here.

Not sure? Run `python tools/jks_root.py YOUR_IP --check` - it tells you which case you are in before anything is touched. Cases 2 and 3 are community reports, not checked by us.

## The guide

On your PC (Python 3 and ssh, both are on Windows 11 or a click away), in the JKS folder:

```
python tools/jks_root.py 192.168.1.50
```

Creality has a root switch on the screen of these printers. The guide shows where it is, says what it can cost you, looks at the printer, saves your config on your PC, then sends JKS over and installs it. If the printer has no Moonraker yet (K1, Nebula Pad), it can put that on too, with JKS Deck as the page for your browser on port 7140. Your PC fetches Moonraker and checks it, nothing is compiled on the printer, and it is all taken out again when it does not work. The page comes with JKS, in [`deck/`](../deck/README.md). If the pad has a Moonraker of its own, like a Sonic Pad on Creality's firmware, it leaves that alone and can put just JKS Deck next to it, also on port 7140. At the end it can add the JKS line to `printer.cfg` and restart Klipper. If Klipper does not start with it, your old `printer.cfg` goes back by itself. It asks before each change, and your PC's own ssh asks for the password. Run it again any time, it carries on from what is there. `--check` only looks, `--backup` only saves, `--restore FILE` puts your config back. It does not flash firmware.

## No Python on your PC?

Log in to the pad with PuTTY and run it there. The pad needs Python 3.7 or newer, but no git. This is for the dev version, on a Sonic Pad:

```sh
C=$(find /usr /etc/ssl -name cacert.pem 2>/dev/null | head -n 1); [ -n "$C" ] && export SSL_CERT_FILE=$C
python3 -c "import urllib.request as u,zipfile,io; zipfile.ZipFile(io.BytesIO(u.urlopen('https://github.com/itsJaCaL/JaCaL-Klipper-Suite/archive/dev.zip').read())).extractall('/mnt/UDISK/jks-get')"
cd /mnt/UDISK && python3 jks-get/JaCaL-Klipper-Suite-dev/tools/jks_root.py here
```

The backup stays on the pad then, in `/mnt/UDISK/jks-root-backups`. Copy it to your PC: a factory reset deletes it.

## No printer.cfg yet

For (a pad on another printer, a new board, a self-built one)? On the pad or Pi where Klipper is:

```
python3 tools/jks_make_cfg.py
```

It asks which printer or board you have and starts from the sample Klipper ships for it, so the pins are never a guess. It never writes over a file. Then type `JKS_FIRST_CHECK` in the console: it goes through temperatures, heaters, fans, switches, probe and motor directions one at a time, says what to change when something is wrong, and homes last.

## By hand

Copy the JKS folder to the big partition (`/usr/data` on a K1 or Nebula Pad, `/mnt/UDISK` on a K2 or Sonic Pad), start Klipper, then:

    sh install_root.sh --check     # looks only, changes nothing
    sh install_root.sh             # macros and JKS Engine (--no-engine for macros only)

`--check` also names the macros your firmware already has, so you know which JKS alias files to leave off. `--uninstall` takes JKS out again and keeps your settings.

It asks the running Klipper where its config is, so a Sonic Pad on Creality's firmware, one moved to the newer folder layout and one set up by hand all work. More than one printer on the pad? It lists them, and you pick one with `--config=/path/to/its/config/folder`. If Klipper on your pad runs as a normal user (a Debian Sonic Pad does), it sends you to `install.sh`.

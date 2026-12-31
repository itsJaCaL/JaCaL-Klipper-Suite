# JKS Deck

The page for your browser with JKS built in: calibration, macro buttons and slicing next to everything Mainsail does.
Beta. It is a changed copy of [Mainsail](https://github.com/mainsail-crew/mainsail) 2.20.0 by the Mainsail crew. It is
not made or supported by them, so report problems here, not there. The licence is GPLv3, the same as Mainsail and JKS.

- `jks-deck.zip`: ready to use. The root guide (`tools/jks_root.py`) finds it here by itself.
- `jks-deck.patch`: every change to Mainsail, so this is the source of the zip.

## Put it on a printer that already has Mainsail

It goes next to Mainsail on port 7140 and leaves the normal page alone. On the printer:

    mkdir -p ~/jks-deck && python3 -m zipfile -e ~/JaCaL-Klipper-Suite/deck/jks-deck.zip ~/jks-deck
    sudo sh ~/JaCaL-Klipper-Suite/deck/deck_site.sh "$HOME"

The second line asks for the printer's password. It copies Mainsail's nginx site to port 7140, tests it, and takes it
back out if nginx doesn't accept it. Then open `http://<printer>:7140`. To take it off:
`sudo sh ~/JaCaL-Klipper-Suite/deck/deck_site.sh --remove`.

## Put it on a rooted Sonic Pad or printer with Creality's own system

There is no Mainsail or systemd there, so the lines above don't work. Run the root guide on your PC instead, and say yes when
it asks about JKS Deck:

    python tools/jks_root.py YOUR_IP

It runs on port 7140 as a small service of its own and uses the Moonraker that is on the pad. Open it with the pad's IP address,
not a name. Not run on a real pad yet, and Creality's Moonraker can be too old for some pages. To take it off, on the pad:
`python3 /mnt/UDISK/jks-pad/jks_pad.py remove --service procd`.

## Build it yourself

    git -c core.autocrlf=false clone --depth 1 -b v2.20.0 https://github.com/mainsail-crew/mainsail.git
    cd mainsail
    git apply --whitespace=nowarn ../JaCaL-Klipper-Suite/deck/jks-deck.patch
    npm ci
    npm run build:jks

The **Calibrate** page runs one test, the ones you tick, or all of them. That needs JKS Macro 0.7.0 or newer on the printer.

It has seven looks: two gears, **UI-Settings, Look of JKS Deck**. **Panels** is the default. The other six are new and have
only run in a browser on a PC, with a demo printer. Each is one file, and `src/jks/themes/README.md` in that folder says how to make one.

`JKS-DECK.md` in that folder says what is different and how to look at it without a printer.

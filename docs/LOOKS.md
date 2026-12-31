# JKS look in Mainsail and Fluidd

[Back to the README](../README.md)

This is for the normal Mainsail and Fluidd. [JKS Deck](../deck/README.md) has it built in.

## JKS look and buttons in Mainsail

A skin on the real Mainsail, not a different one, so Mainsail keeps updating as normal:

    python3 tools/jks_mainsail.py              # on the printer
    python3 tools/jks_mainsail.py --host IP    # or from a PC

It adds the JKS colours and logo, two button groups (**JKS** when idle and **JKS print** during a print), and a **JKS page** in the side menu: the next calibration step, results per material, and when each value changed. Use `--only theme`, `--only buttons` or `--only page` for one of them, `--dry-run` to see what would change, and `--undo` to put everything back. Reload the page afterwards. The look is for dark mode.

The page comes from JKS Engine 0.6.4 or newer. New Engine installs have it on. On an older one, add `page_port: 7130` under `[engine]` in `engine/jks_engine.cfg` and restart Engine. It only shows things, but it has no password, so anyone on your network can read it. It can't show inside a Mainsail you open over https, or from outside your network. If Engine runs on another computer, add `--page-url http://THAT-IP:7130/name`.

## JKS look and buttons in Fluidd

```bash
python3 tools/jks_fluidd.py --host 192.168.1.50 --dry-run    # says what it would change
python3 tools/jks_fluidd.py --host 192.168.1.50
```

Dark theme in the JKS colours, and the main JKS macros in a category of their own. Calibrate, dry and the other idle-only buttons are off during a print. Your logo, own macros and own `custom.css` are kept, and `--undo` puts everything back. Fluidd can't add a page to its menu, so `--only page` shows the JKS page in a camera card instead (it needs `page_port`, see above). Other apps that list your cameras show it too.

## Your own colours

Pink and black is only the default. For the Mainsail and Fluidd looks, run the same tool with your colours, and again without them after an update: it keeps what you picked.

```bash
python3 tools/jks_mainsail.py --color 00aaff --accent ffb000 --background 101418
python3 tools/jks_fluidd.py --color 00aaff --accent ffb000 --background 101418
```

`default` instead of a colour puts the JKS one back. The main colour can also be picked in Mainsail's or Fluidd's own settings, and the look follows it. The small browser tab icon stays pink.

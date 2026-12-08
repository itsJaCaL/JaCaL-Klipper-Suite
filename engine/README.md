# JKS Engine

The Python half of the JaCaL Klipper Suite. JKS Macro does everything a macro
can do; Engine only does what needs Python. It is a small service that talks to
Moonraker, the same way Mainsail and Fluidd do. It never edits Klipper,
Moonraker or your printer.cfg, so if Engine stops, the printer just carries on
with JKS Macro.

Python 3.7 or newer, standard library only. Nothing to pip install.

## What it does

- **Typo catcher.** Type `JKS_UNLAOD` and the console answers
  `JKS_UNLAOD is not a command. Did you mean JKS_UNLOAD or JKS_LOAD?`
  It ignores the G/M codes slicers send that Klipper doesn't have.
- **Crash explainer.** When Klipper shuts down or won't start, Engine reads the
  end of klippy.log, says in plain words what went wrong (driver undervoltage,
  lost board, thermistor, heater, probe, config typos and more), saves a crash
  note in `crashes/<printer>/`, and posts the explanation in the console as soon
  as Klipper is back.
- **Spoolman** (when Moonraker has a `[spoolman]` section). When a print
  starts, and every two minutes while it runs, Engine compares what the file
  still needs with what Spoolman says is left on the spool, and pops up a
  warning (with a Pause button) if it will run out. It also warns when the file
  was sliced for a different material from the spool's. `_JKS_SPOOL_SET` shows
  your recently used spools to pick from (`ID=` for any other), and picking one
  sets JKS's loaded material too. Spoolman is reached through Moonraker, so
  Engine needs no address or login for it.
- **Handshake.** Tells JKS it is running (`_JKS_STATUS` shows `+ Engine 0.1.0`).
  `_JKS_ENGINE_PING` checks it is answering. Engine-only buttons hand over to
  Engine only for the features it says it has.

## Install on the printer

Over SSH, as your normal printer user:

    cd ~
    git clone https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git
    cd JaCaL-Klipper-Suite/engine
    ./install.sh

It checks Python, makes `jks_engine.cfg` for this printer, starts Engine as a
service (systemd, or a crontab `@reboot` line on hosts without it), lets
Moonraker restart it, and adds an `[update_manager jks-engine]` block to
moonraker.conf (with a backup) so updates show in Mainsail and Fluidd.
Crash notes go in `printer_data/logs/crashes/`, so they show under Logs in
Mainsail. `./install.sh --uninstall` takes the service away again.

## Run it by hand

On the printer host:

    python3 jks_engine.py

From another computer, for one or more printers:

    python3 jks_engine.py --printer larry=192.168.1.20 --printer chris=192.168.1.21

`--dry-run` watches and logs what Engine would do, but sends nothing to the
printer - handy for trying it on a printer that is mid-print.

Or copy `jks_engine.cfg.example` to `jks_engine.cfg` and list the printers there.


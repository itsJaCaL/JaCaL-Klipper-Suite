# Changelog

Older versions are described in [ROADMAP.md](ROADMAP.md).

## 0.7.20: the JKS box shows its progress again

- **The JKS box on your own board shows the progress blocks and "9 of 13 done" again.** In 0.7.19 they could be squeezed away or run off the edge when the box was about half the screen wide. The blocks are now on the left and the buttons on the right.
- The title of the JKS box is no longer cut off.
- The Print and JKS boxes need less height when you make them small.
- After updating JKS Deck, reload the page.

## 0.7.19: every box fills up, and a temperature you type needs Enter

Tested in a browser on a PC, with a demo printer. Not on a real printer yet.

- **JKS Deck heated when you only clicked away.** If you typed a temperature for the nozzle or the bed and then clicked somewhere else, it was sent to the printer. Now only **Enter** sends it. Click away or press Esc, and the heater stays as it was.
- On a phone it is the Enter or Go key of the keyboard.
- **On a board you made with Edit look, every box now fills its place**, not only Move and Macros: Filament, Nozzle, Bed, Fan and speed, Print and JKS. The camera keeps the shape of its picture.
- After updating JKS Deck, reload the page.

## 0.7.18: Move and Macros fill their box on your own board

Tested in a browser on a PC, with a demo printer. Not on a real printer yet.

- **On a board you made with Edit look**, the buttons of **Move** and **Macros** stayed small, however big you made the box. Now they fill it: bigger arrows, and your own buttons in rows.
- The pencil that picks the buttons of Move is now in the corner of the box.
- The 8-Bit look keeps its own cross of arrows. Only its Macros box fills up.
- The boards that come with the looks, and the boards on a phone, are the same as before.
- After updating JKS Deck, reload the page.

## 0.7.17: no more "Timer too close" from JKS on a slow pad

**On a Nebula Pad or another rooted Creality: get this one, and run the installer again.** The Update button alone is not enough for this fix.

- **JKS could make a slow pad stand still for a moment**, and Klipper then stops with `Timer too close` (Creality shows it as `key90`). Mostly at the start of a print, sometimes in the middle.
- Klipper copied the whole config for every macro that looks at it, and JKS is most of that config. Now all macros share one copy.
- Klipper also looked through everything JKS loaded each time it cleaned up its memory. Now it skips that part.
- The fix is in the small helper that the installer puts next to Klipper's own files (`jks_fast.py`).
- Measured on a slow pad: such a macro went from 38 to less than 1 millisecond, a clean-up from 26 to less than 1. Not yet proven on a Nebula Pad.
- On a Raspberry Pi or a PC nothing changes.

## 0.7.16: a short Calibrate page in JKS Deck

Tested in a browser on a PC, in PC, tablet and phone sizes. Not on a real printer yet.

- **All tests are in seven groups**: printer basics, bed and first layer, speed and ringing, filament, fine tuning, size and fit, and filament changer. Only one group is open at a time, and each one says how many you have done.
- Every test is there once. "More tests" and the two long "More" menus are gone from the page. The Back buttons go to the groups too.
- You only see the tests that your printer can do.
- On a phone your next test is on top with its Start button, and then the groups.
- **Results**, **History** and **Run several** are buttons at the top.
- In Mainsail and Fluidd the menus stay as they were.
- Update: **jks** and **JKS Deck** in the update list. Klipper restarts.

## 0.7.15: the Happy Hare guide does every selector, and keeps the toolhead numbers

Tested on made-up changers with Happy Hare 3 and 4, not on a real one yet.

- **Rotary selector** (3D Chameleon and others): line up the first gate by hand, then the last one for a better fit. Or let Happy Hare use the sizes of the design.
- **Servo selector** (PicoMMU): buttons turn the servo until a gate is right, then you save that gate and go to the next. It stays inside the limits of your servo.
- **Indexed selector** (BTT ViViD): nothing to line up. On Happy Hare 4 one button measures the order of the gates.
- **Toolhead numbers without the console.** Happy Hare only writes them in the console and forgets them at a restart. JKS Deck now reads them by itself. JKS saves them, and gives them back to Happy Hare at every start. The cutter numbers too.
- When nothing was measured, JKS Deck shows the reason Happy Hare gave.
- In Mainsail or Fluidd you set the numbers with buttons.
- JKS Deck no longer shows the hint to type `JKS_PICK`.
- You can see and change them in the toolhead step, or go back to your config file. If you later write another number in the config file, JKS uses that one.
- Update: **jks** and **JKS Deck** in the update list. Klipper restarts.

## 0.7.14: make your own look for JKS Deck, and share it

Tested in a browser on a PC, in PC, tablet and phone sizes. Not on a real printer, phone or touch screen yet.

- **A new page, Edit look.** Open it from the menu, or from Interface settings. It is there when you use one of the six looks, not with Panels.
- **PC:** drag the boxes of the dashboard to another place, make them bigger or smaller, or hide them. **Phone:** put them in the order you like.
- **Style:** start from any look and change its colors, corners, lines, letters and buttons. Dark and light each have their own colors, and one box can have its own. The whole Deck shows it while you change it.
- If a color makes the text hard to read, the Deck adjusts the text.
- The six looks never change. Your style is saved as a new look with your own name.
- **Share:** save your look as a file, or copy it as a code that fits in one chat message. Someone else opens it on the same page. It holds the look and where the boxes are, nothing about you or your printer.
- A look is saved on the printer, but every device picks its own look.
- Update: **jks** and **JKS Deck** in the update list. Klipper restarts.

## 0.7.13: a guide for the Happy Hare calibration, and five more filament units in the Deck

Tested on made-up changers with Happy Hare 3 and 4, not on a real one yet.

- **Calibrate > More tests > Happy Hare calibration** takes you through it in order: selector, gear, encoder, Bowden length, every gate, toolhead, and then the gate and swap tests.
- It reads the numbers Happy Hare has saved, so it knows what is done. Stop after any step and carry on later, also after a restart.
- It only shows the steps your changer needs. What Happy Hare is set to do by itself says so.
- After each step it looks if a new number was really saved, and says so when it was not.
- The Bowden length no longer needs the console: with a sensor, with only an encoder, or with neither.
- JKS can not guide rotary, servo and indexed selectors yet. It names Happy Hare's own command for them.
- **JKS Deck draws five more filament units:** Tradrack, QuattroBox, EMU, Night Owl and 3MS. It picks yours by the name in Happy Hare, or you choose one in the drawing settings.
- Update: **jks** and **JKS Deck** in the update list. Klipper restarts.

## 0.7.12 (Macro) and JKS Engine 0.6.15: input shaper on a bed slinger

Tested on made-up printers, not on a real one yet.

- **With one sensor on a bed slinger, JKS now stops between X and Y.** X is measured with the sensor on the print head. Then JKS waits while you move it to the bed, and measures Y. Before, it did both in one go, so Y was measured with the sensor in the wrong place.
- **Did you run the input shaper that way before?** Then run it again, the old Y number is not right.
- You can measure only Y again, without doing X over.
- JKS does not home while the sensor is on the bed. When the motors went off, it asks you to take the sensor off first.
- On a CoreXY, or with a sensor in both places, nothing changes: X and Y run straight after each other.
- Update: **jks** and **JKS Deck** in the update list. Klipper restarts.

## 0.7.11: one installer, a short README, and an Update button for JKS Deck

To get it: update JKS, then run `install.sh` once more. Only the installer adds the Deck's Update button.

The one installer and the quick start run on a real Nebula Pad. The Update button is tested on a PC with a real Moonraker, not on a printer yet.

- **One installer for everything.** `install.sh` shows JKS Macro, JKS Deck and JKS Engine, and installs the ones you say yes to. Run it again to update or to add a part.
- **The same on a rooted Creality.** It used to say `install.sh: not found` there. Now it sees what it is on and does it the Creality way, straight from your git copy, so JKS shows in the update list there too.
- **Starts quickly on a Creality pad.** On a Nebula Pad, Klipper needed more than 2 minutes to read all of JKS, and could stop with `Unhandled exception during run` when another program gave up waiting. The installer now gets the macros ready beforehand, with a small helper next to Klipper's own files (`jks_fast.py`). If a firmware update removes it, Klipper still starts, only slowly: run the installer again.
- **Deck: Copy no longer jumps to the top of the page**, and Copy inside a popup copies again. Both went wrong on a normal `http://` address.
- **Deck: an i next to every setting.** Press it on the Settings page and it says what the setting does and what the choices mean. The presets have one too.
- **Deck: "Already done" on every test.** For a printer that was set up before JKS: it ticks the test without running it, and changes none of your settings.
- **Less to do by hand.** It adds JKS to `printer.cfg` by itself, and puts the old file back when Klipper does not start with it. In a new install it also turns on `[save_variables]`, `[pause_resume]`, `[exclude_object]` and `[respond]` when your printer does not have them.
- **JKS Deck has its own Update button.** It is in the update list as **JKS Deck**, in the Deck, Mainsail and Fluidd, and takes the new version from the releases on GitHub. Run `install.sh` once more to get it. Your `config.json` stays.
- **JKS Deck on a pad can be updated now.** Before, the guide left an older one alone.
- **A shorter README:** what JKS does, and one way to install it. The details moved to their own pages in `docs/`.

## JKS Deck, tests on the Calibrate page

Only tested in a browser with a made-up printer, not on a real printer.

- **A test opens on the Calibrate page** instead of in a popup: the tests are on the left, and the one you pick is next to it, from "before you start" to the saved result. On a phone it is under the list.
- **While it runs** you see how far it is and the temperatures. A printed test has Pause and Stop there.
- **After saving,** one button opens the next test.
- **Run several in a row** has the list to tick, as before.
- **The input shaper and axis twist** start to move as soon as they are asked, so the page tells you to clear the bed and waits for Start.
- **On another page** a test that needs you shows one line with a button to it. What needs you right then, like a failed load, is still a popup.
- Works with JKS Macro 0.7.0 or newer. In Mainsail and Fluidd nothing changes.
- Update: only JKS Deck, no restart of Klipper.

## JKS Deck, no console needed

Only tested in a browser with a made-up printer and on JKS's real texts, not on a real printer.

- **Boxes instead of typing a command.** Where a popup asks you to type your measured numbers, JKS Deck has boxes with plain names and a button: size, holes, tubes, filament diameter, extruder, skew, ripples, motor current, Happy Hare gear and bowden, your own nozzle, a spool, and speed, pause, heat or fan at a layer. A wrong number is not sent. A comma works too.
- **Your own numbers** for a test print and the speed test are behind a button in the same popup.
- **What the printer said** stands in the popup now when it says the answer or the reason is in the console, with a Copy button.
- **Presses that were only answered in the console** show the answer at the top of the page. Also for the Happy Hare calibrations, and when a print did not resume.
- Works with the JKS Macro you have. In Mainsail and Fluidd nothing changes.
- Update: only JKS Deck, no restart of Klipper.

## 0.7.10 (Macro) and JKS Deck

Only tested on a PC with made-up printers.

- **JKS Deck has a JKS page** instead of the JKS menu popup, with five parts: Next step, I changed something, Nozzle wear, Setup and Help. The buttons that opened those popups open the page now.
- **I changed something:** pick the part, see what to test again, then tick it off, skip it or undo it on the same page.
- **Setup:** the slicer G-code has a Copy button for each box, and the slicer check shows its answer there.
- **Help:** a bug report, the printer details for a support question, what JKS found, and a search through all commands. No console needed.
- Popups stay for what needs you right then, like a wrong filament, or a test that explains itself before it moves.
- Fixed: the title above "what is left after your swap" on the Calibrate page was missing.
- The page needs JKS Macro 0.7.10. With an older one the buttons open the popups as before.
- For the page, `_JKS_SWAP`, `_JKS_SWAP_GO`, `_JKS_SWAP_LIST`, `_JKS_SWAP_STEP`, `_JKS_SWAP_UNDO` and `_JKS_SLICER_CHECK` can work without a popup (`QUIET=1`). In Mainsail and Fluidd nothing changes.
- Update: get the new files and restart Klipper, then update JKS Deck.

## 0.7.9 (Macro) and JKS Deck

Only tested on a PC with made-up printers.

- **JKS Deck has a Settings page.** Print start, nozzle, plate and material, parking, pause and end, flow guard, sound: every choice is a button, with no popup and no console. The Settings, Set material and Set nozzle buttons open that page now.
- The page needs JKS Macro 0.7.9. With an older one it says so, and the buttons open the popups as before.
- For the page, `_JKS_START_MENU`, `_JKS_SETTING_NEXT`, `_JKS_PARK_SET` and `_JKS_PLATE_SET` can pick a value without opening a popup (`QUIET=1`). In Mainsail and Fluidd nothing changes.
- Update: get the new files and restart Klipper, then update JKS Deck.

## 0.7.8 (Macro)

Only tested on a PC, no print has run with it yet: stay with the printer for the first one.

- **Pick which steps run at the start of a print:** JKS menu, Print start. Check material and nozzle, heat soak, level the gantry, bed mesh, wipe the nozzle, purge and how much. Press Everything, Quick or Bare minimum, or change a single step. Steps your printer doesn't have are not shown. Heating and homing always run.
- The slicer G-code stays the same. If your start line has `MESH=`, `LEVEL=`, `SOAK=` or `PURGE=` in it, that still wins, and the popup marks those steps with (slicer) after the first print.
- **Leveling and the nozzle wipe can be off for good now**, and heat soak off is really off: before, the time saved by the heat soak test still ran. A chamber temperature from the slicer is still waited for. In the config file: `start_level`, `start_soak` and `start_wipe`.
- Off is your choice, but it warns: with leveling off a crooked gantry can put the nozzle into the bed. The check for a Z offset still to do after a swap can't be turned off here.
- First-time setup asks for it too. These settings moved out of the long Settings popup.
- If you change nothing, a print starts as before.
- Update: get the new files and restart Klipper. JKS Engine and JKS Deck are the same.

## 0.7.7 (Macro)

Only tested on a PC. Nothing here has run on a real BDsensor or on a printer with faulty regions yet: stay with the printer the first time, with a hand on the emergency stop.

- **JKS knows the BDsensor** (`[BDsensor]` in printer.cfg). Before, it said "probe: none": no bed mesh at print start, no bed mesh, soak or probe offset steps, and the paper test of a Z switch. Its X and Y offsets count now too.
- **Calibrate a BDsensor from the menu:** Calibrate, More printer checks, Calibrate the probe itself. A paper test, or by itself when your sensor can feel the nozzle touch (`collision_calibrate: 1`). It needs `[force_move]` with `enable_force_move: True`, and JKS says so when that is missing. The sensor keeps the result itself, so there is nothing to save.
- **The check at boot says when `horizontal_move_z` is too high for a BDsensor.** It can't see the bed from Klipper's normal 5 mm, and then the bed mesh stops with an error. Use 1.
- A babystep that would put the `z_offset` of a BDsensor past 0.6 is not saved: Klipper would not start with it.
- **Fixed: a small print on a `faulty_region` stopped at the bed mesh**, with any probe. JKS meshes only under the print, and when all of that is inside a faulty region Klipper has no edge to probe. It also stopped when `zero_reference_position` is in a faulty region and the print is somewhere else. Now the mesh gets bigger until it works, and the console says why. Without faulty regions nothing changes.
- Update: get the new files and restart Klipper. JKS Engine and JKS Deck are the same.

## JKS Engine 0.6.14

Runs on one real Sonic Pad with Creality's firmware.

- **Fixed: the JKS buttons that need Engine on a pad with an old Moonraker**, like a Sonic Pad on Creality's firmware. That Moonraker can't pass a button press on to Engine, so JKS thought Engine had stopped, and slicing said "JKS Engine is not running on this printer". Now Engine takes the presses straight from Klipper. With a newer Moonraker nothing changes.
- Update: get the new files and restart Engine. Klipper does not have to restart.

## Root guide, 2026-12-31

Installed on one real Sonic Pad with Creality's firmware, from PuTTY. Not printed with there yet, and other pads and printers are only tested as made-up ones. Stay with the printer the first time.

- **JKS Deck on a pad that has its own Moonraker**, like a rooted Sonic Pad on Creality's firmware. Before, the guide only gave you the Deck when it also had to put Moonraker on. Now it asks at the end, after JKS itself is on. The Deck gets port 7140, and the pad's own page, Moonraker and nginx stay as they are.
- If the Deck does not start, it is taken out again and JKS stays on. If Moonraker does not let the page in, the guide says which line to add to moonraker.conf.
- With more than one printer on a pad, the Deck shows the one you gave with `--config`. When that Moonraker belongs to another printer, nothing is added.
- Did you root and install before this? Run `python tools/jks_root.py YOUR_IP` again. It keeps your settings and asks about the Deck at the end.
- **Without a PC:** put `here` in place of the address to run the guide on the pad itself, from PuTTY. The lines are in the README, under rooted printers.
- **Fixed:** a Sonic Pad starts Klipper with two slashes in its folder name. The guide thought that was another printer's folder and left the Deck off.
- **Fixed:** the guide waited only 90 seconds for Klipper. A Sonic Pad can need longer to read JKS, and then the guide took the JKS line out again. Now it waits up to 5 minutes. Every restart of Klipper takes that long on such a pad.
- **`gcode command M600 already registered`** after you turn on the print aliases on a stock Sonic Pad: Creality's Klipper has its own M600. New two lines in `jks_user/jks_user_config.cfg` fix that. An update does not touch your copy of that file, so if you have it already, add them yourself: `[gcode_macro M600]` and under it `rename_existing: M600.1`.
- To take only the Deck off: `python3 /mnt/UDISK/jks-pad/jks_pad.py remove --service procd` on the pad.

JKS Macro is the same.

## JKS Deck, 2026-12-30

Not run on a real phone or printer yet: the new looks have only been tested in a browser on the PC, with a demo printer. Stay with the printer the first time.

- **Six new looks:** Circuit, Short Circuit, Comic book, 8-Bit, Boot Level and Strata. Find them under the two gears, **UI-Settings, Look of JKS Deck**. The look you have now is called **Panels**. It stays the default and did not change.
- Every look has a dashboard with a drawing that follows your printer: the print, the temperatures, the fan and the filament unit. It only shows what the printer really reports.
- **New page: Controls**, with the new looks only. It has Mainsail's panels and your own macro groups. On a phone it is behind **More**.
- You can pick the printer and the filament unit in the drawing yourself, and switch the animations off. They are off by themselves when your device asks for less motion.
- **Dark and light for every look.** Pick **Dark**, **Light** or **Same as my device** under the looks. Until you pick, a look stays as it was. Your own three JKS colors are used in the dark Circuit, Short Circuit and Boot Level.
- The look is kept in your browser, so your PC and your phone can each have their own.
- **The camera shows the whole picture**, with no zoom, crop or empty bars. The Deck measures the picture that comes in, turns it like you set it, and gives the box that shape: wide for a normal camera, tall for one on its side.
- **The dashboard fills your screen.** Boxes, text and buttons grow with it.
- **Circuit, Short Circuit and Boot Level:** the printer stands on a table, with your macros as its drawers. The print files and the console are wide, side by side under that. A camera on its side gets a big, tall place.
- **The drawing of the printer has depth:** you look into it a bit from above, with a room inside, a thick bed and a top. That goes for every kind of printer and filament unit, in the four looks that draw it with lines.
- **Less scrolling on a small laptop:** the row with the printer can now get lower, so the dashboard fits on a 1440x900 screen without scrolling, also with 10 macros.
- **A clock in the heat soak popup** that really ticks, with a bar. In the soak test it says if the middle and the edges are steady. Needs JKS Macro 0.7.6 for the soak test.
- **Check gate** in the Filament box, for Happy Hare 3 and 4: see if there is filament in the gate you picked, or in all of them. If there can still be filament in the head it says first that this gets taken out. Off during a print.
- **The nozzle in the drawing is free:** the dot of its line was on top of it.
- **The filament unit looks more like the real one:** ERCF, LowRider, MMX and AMS are drawn new, and there is a Box Turtle.
- **You can type a temperature while it heats or cools.** Every new reading put the old target back in the box. The same for X and Y when you send the head to a place. Fast presses on + and − all count now.
- **A Macros box** with up to 10 buttons. Press **+ Add** to pick them: bed mesh, JKS buttons or your own macros. In a print your own macros ask first.
- **More in the Move box:** Z tilt or gantry level (with a tick when it is done), home X, Y or Z alone, motors off, and steps of 0.1 mm. Press the pencil to pick which ones you want.
- **Your six newest print files** are in the Print box. Every print from there asks first, also **Print again**.
- **The Filament box uses Spoolman:** the name, the spool number and the grams that are left, with a button to change the spool. With Happy Hare that works for each gate.
- **A look is one small file** with colors, a font and a layout, so more can follow. `src/jks/themes/README.md` in the source says how.

**When the computer or the printer lags**, on all pages and with every look

- A command that has no answer yet is not sent again, however often you press. Steps of the head stop at three. Before, every press was kept and run later.
- Presses from before a question or popup appeared no longer answer it. Pause pressed many times no longer lands on Resume.
- Uploading the same file twice at once uploads it one time. The browser asks before a refresh throws an upload away.
- Two popups that open in the same moment no longer freeze the page.
- Commands from the JKS pages were in the console twice. Now once.
- The small console on the dashboard leaves out what JKS Engine and JKS Macro tell each other. The page Console still has it all.
- Going back from a new look to **Panels** works without a refresh.

JKS Macro and JKS Engine are the same. To update the Deck, unpack `deck/jks-deck.zip` again (see [deck/README.md](deck/README.md)), then close and open the page.

## 0.7.6 (Macro)

Only tested on a PC, with a made-up bed. The soak test moves the probe to the corners now: stay with it the first time.

- **The heat soak popup stays put.** It came back every 30 seconds, also when you had closed it. Now it opens once, and the time counts down on the status line (`M117`) every 10 seconds. A popup in Mainsail or Fluidd can't hold a clock. JKS Deck can, and shows one. Without `[display_status]` the popup still comes back, because there is no other place for the time.
- **The heat soak test also measures the edges.** It probed only the middle, but the edges warm up last. Now it probes the middle and the four corners of your `[bed_mesh]` area every minute, and is done when all of them are steady. The result says how long the middle took and how long the edges took. On a round bed it takes four places at the edge. A corner in a faulty region is left out. Without a mesh area it still measures only the middle, and says so.
- **It takes averages now**, so a probe that is not that exact doesn't keep the test going, and it goes by the real time when a round takes longer than a minute.
- **If a probe goes wrong**, the test tries once more and then stops. Before, it stood there as "running" for ever.

After updating: restart Klipper. Your saved soak times stay. Run the soak test again (JKS_CALIBRATE, More printer checks) to get a time that counts the edges too, it can be longer.

## 0.7.5 (Macro)

Only tested with made-up printers that refuse what the code of Happy Hare 3 and 4 refuses. Not run on a real filament changer yet. Stay with it the first time.

**Fixed: three buttons under JKS_CALIBRATE, More printer checks, Happy Hare calibration.** They sent a command that Happy Hare does not take like that. Now they work for Happy Hare 3 and 4.

- **Selector:** Happy Hare 4 gave an error. The text was wrong too: the selector does not have to be homed, you line it up with the first gate by hand. There is a button to switch the motors off for that, and a second way with only the two end gates. A changer without a selector says so. A rotary, servo or indexed selector gets the name of the right command.
- **Gear:** always gave an error, because the measured length was missing. Now it goes to the first gate, feeds 100 mm, and you press the number that you measured.
- **Toolhead:** only printed a reminder. Now it has a button each for a clean nozzle, a used nozzle and the cutter. The text said the nozzle must be hot, but Happy Hare measures with a cold one. Without a toolhead sensor it says that it can't be measured.
- None of these steps start in a print, during a JKS test, or with filament loaded. With more than one unit JKS asks which one.

After updating: restart Klipper. There is nothing to change in your config.

## 0.7.4 (Macro)

- **Find my printer size keeps nothing clear where Happy Hare's cutter is.** The 2 mm JKS kept free at the hard end could stop the head just before the cutter really cuts. If you changed `position_max` or `position_min` with 0.7.3 or older and your cutter sits at that end, check that a cut still goes all the way through.

After updating, restart Klipper. JKS Engine and JKS Deck did not change.

## 0.7.3 (Macro)

**Find my printer size**

- **0 stays reachable.** The 2 mm JKS keeps clear of the hard end never takes any of the bed any more. A printer whose nozzle stops right at the bed edge was told to start at 3.
- A hard end and a bed edge within 0.5 mm of each other count as the same spot. The popup says so, with a button if they really are apart.
- If the nozzle can't reach the edge of the bed, JKS says how much it misses and stops there, not at 0.
- The popup says which way your axis homes, and which side the hard end is on.
- The button to change printer.cfg only comes after all three readings. The readings are kept over a restart.
- **Z can be measured on a bed with several Z motors again:** lower the bed all the way down onto its stops, where it can't sink any further. Only a hanging gantry (`quad_gantry_level`) is still left out.
- If Happy Hare's cutter arm starts to press before the bed ends, JKS says where the slicer's bed has to end, so a print can't press the cutter.
- Before a change to printer.cfg, JKS warns that a bed or gantry on several Z motors can sink in the restart, and that a calibration you did not save is lost.

After updating, restart Klipper. JKS Engine and JKS Deck did not change.

## 0.7.2 (Macro)

- **Find my printer size keeps Z on.** It switched every motor off for each reading, so a bed or gantry that hangs on its Z motors could sink crooked, and the nozzle could hit the bed on the next home. Now only X and Y go loose. This needs `[force_move]` with `enable_force_move: True` in printer.cfg, and a Klipper from 2025 or newer. Without those, a printer with one Z motor works as before, and a printer that levels with several (`z_tilt`, `quad_gantry_level`) is told what is missing and nothing is switched off.
- For the bed edges the nozzle now sits 5 mm above the bed, so you can line it up. It goes back up to 10 mm before X or Y homes.
- Z itself is no longer measured on printers that level with several Z motors, because that means letting the bed or gantry go. Use a ruler there.

After updating, restart Klipper. JKS Engine and JKS Deck did not change.

## 0.7.1 (Macro)

- **Fixed:** `_JKS_CAL_WARM`, typed in the console, homed the printer and heated the nozzle on printers without an eddy probe. It is only for Klipper's own eddy probes, and now says so and does nothing on any other printer. No button led to it there.

After updating, restart Klipper. JKS Engine and JKS Deck did not change.

## 0.7.0 (Macro) and JKS Deck, 2026-12-29

Not run on a real printer yet: everything here has only been tested on the PC, in the real Klipper software and with a demo printer in the browser. Stay with the printer the first time.

**Calibrating**

- **JKS calibrates your probe itself.** Cartographer (new and old plugin), Beacon and Klipper's own eddy current probes (BTT Eddy and others). Before, JKS sent you to the probe maker's guide. Find it under **Calibrate → More printer checks → Calibrate the probe itself**, and in the list after a new bed or probe. It only counts when there is a real result to save.
- **Test all, or only the tests you tick:** **Calibrate → Pick tests, or run them all**, or `_JKS_CAL_LIST KEYS=pid,level,pa`. Heater tuning and bed leveling run and save by themselves. Every other test stops when it needs you: to clear the bed, measure something or pick a result. The list is kept over a restart, and only goes on by itself when JKS made that restart.
- **Probe X and Y offset with buttons:** mark the spot under the probe, drive the nozzle over the mark, and JKS works out both numbers. You still put them in printer.cfg yourself.
- **Warm probe correction** starts from a button (Cartographer and Eddy). It takes 1 to 3 hours.
- **Eddy probes:** the probe step was missing from the list after a new bed, and three tests left out the probe's offset (heat soak, probe accuracy and finding the middle of the bed). Fixed.

**Popups**

- The JKS menu and the Calibrate menu are short now, with the rest in smaller menus. No more scrolling through 25 buttons.

**JKS Deck**

- **New page: Calibrate.** Tick the tests you want and press Run. It shows what JKS is doing, what is left after you changed a part, and all results per filament. No console needed.
- **A "Waiting for you" sign** in the top bar on every page, when a list or a result needs you.
- **Better popups:** big buttons side by side, less text at first with a **Read more**, and the title and the Back button always in sight. Warnings are never folded away.
- **Clearer names in the side menu:** Bed mesh (was Heightmap), Print files (G-Code Files), Print preview (G-Code Viewer), Past prints (History), Camera (Webcam), Slice a model (Slice), Timelapses (Timelapse), and Config and updates (Machine).

After updating, restart Klipper. JKS Engine did not change. For the Deck, unpack `deck/jks-deck.zip` again (see [deck/README.md](deck/README.md)), then close and open the page. The new Deck also works with an older JKS, but then without the test list.

## JKS Deck, 2026-12-28

- **Choosing a file on a phone:** a phone can drop the connection while its file picker is open. The Deck then rebuilt the page, forgot the file you picked and said nothing. Now it uploads it, on the Slice page, in the file lists and with **Upload & Print**. The upload progress and its cancel button stay too.

JKS Macro and JKS Engine are the same. To update the Deck, unpack `deck/jks-deck.zip` again (see [deck/README.md](deck/README.md)), then close and open the page.

## 0.6.18 (Macro) and Engine 0.6.13

- **Layer count on printers without a filament changer:** the Orca start G-code from `JKS_SETUP` and the Orca guide missed `SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]`. Klipper ignores the layer number without it. JKS cannot change your saved Orca profile: add that line yourself, as the last line of **Machine start G-code**.
- JKS Engine tells you when a sliced file misses that line.
- The beta guide is up to date again.

After updating, restart Klipper, then JKS Engine.

## 0.6.17 (Macro)

- **Skipping the last part:** when every part on the bed is skipped, the pause popup now says there is nothing left to print and offers to cancel. Before, Resume ran a hot nozzle through the rest of the file with nothing to print. It works for parts skipped in Mainsail or Fluidd too, once the print is paused.

After updating, restart Klipper. JKS Engine did not change.

## 0.6.16 (Macro) and Engine 0.6.12

Not run on a real printer yet: the brim has only been tested on the PC, with real sliced files and in the real Klipper software.

- **Add a brim to a sliced file** (`JKS_ADD_BRIM`, needs Engine): pick a file and a width from 3 to 15 mm, and JKS makes a copy with a brim around every part. For big ABS and ASA parts that were sliced without one. It stays off supports, a prime tower, purge lines and the edge of the bed, and leaves out a skirt that is in the way. The print itself stays exactly the same.
- After changing a big part to ABS or ASA, the popup has a button to add an 8 mm brim.
- The README says which features are beta and have not run on a real printer yet.
- **JKS Deck comes with JKS now**, in `deck/`: the ready page, its source as a patch on Mainsail, and how to put it on. The root guide finds it by itself, so there is no separate file to get.
- **JKS Orca Sync 0.3.0** is in `orca-sync/`, as a local install for OrcaSlicer: it puts your JKS results into your Orca profiles, with a preview of every change. Beta.

After updating, restart Klipper, then JKS Engine.

## 0.6.15 (Macro) and Engine 0.6.11

Not run on a real printer yet: everything here has only been tested on the PC, with real sliced files.

- **Print a sliced file in another filament** (`JKS_CHANGE_FILE`, needs Engine): makes a copy of a PLA file for ABS, PETG, TPU and so on. Temperatures, fan, speeds per line type, pressure advance and the start line change. Your own calibration results are used, and with a Size test result the part is drawn bigger to make up for shrinking. Made for big prints: it reads one layer at a time. The popup shows the new print time and warns about warping, supports and a missing brim.
- When the file is for another filament than the loaded one, the popup at print start has a button to change the file.
- **Swap test and tip test for Happy Hare** (`JKS_SWAP_TEST`): changes filament 20 times or more without a print, and counts what fails and how long it takes. With one tool it unloads and loads the same filament, to see if the tip is good.
- **Root guide: tells you up front whether your device can be rooted at all.** `tools/jks_root.py --check` and the README now split devices into three: a root switch on the screen (K1/K1C/K1 Max/K1 SE, the K2 family, Ender-3 V3 family, Nebula Pad, Sonic Pad on 2024-and-earlier firmware — the one JKS does for you); no root menu but the chip still open (2025 K1C and newer K1-series, where only a community software exploit gets in, not JKS and killable by a Creality update); and secure boot locked (X2600E, the 2025 K1C chip, where USB boot and the board buttons cannot help). When ssh is open it also names your recovery route if the board ever bricks. So nobody spends a night with a cable on a device that can't take it.
- **Root guide: install the macros only.** `tools/jks_root.py --no-engine` puts the JKS macros on without JKS Engine — handy for a locked-down screen, a printer with no spare Python, or a first test. Without the flag it installs both, as before.
- **A tester pack for the 2025 K1C.** `docs/root_test_2025_k1c.html` (open it and type your printer's IP; every command fills in) and `docs/ROOT_TEST_2025_K1C.md` walk a tester through a zero-risk check before anything is changed.

After updating, restart Klipper, then JKS Engine.

## 0.6.14 (Macro)

Not run on a real printer yet: everything here has only been tested on the PC. JKS Engine stays at 0.6.10.

- **Gate test for Happy Hare** (`JKS_GATE_TEST`): shows how often each gate failed and how much it slipped so far, from Happy Hare's own counts. Then it can load and unload the gates you pick, 3 times each, and name the ones that slip or fail. The filament stops before the extruder, so nothing gets hot and no filament is used. A bad gate gets a button to run it at 70% speed. When filament gets stuck, it stops.
- **Color change test for Happy Hare** (`_JKS_CAL_COLORS`): changes from a dark color to a light one and back without purging, and prints 11 patches after each. You pick the first clean one, and get the two flushing volumes for OrcaSlicer.
- **First check for a new printer** (`JKS_FIRST_CHECK`): temperatures, heaters, fans, switches, probe, motors and directions, one at a time, and the first home last. When something is wrong it says what to change: swapped heaters, a switch the wrong way round, which motor to turn around, also on CoreXY.
- **printer.cfg maker** (`python3 tools/jks_make_cfg.py`, on the pad or Pi): starts from the sample Klipper ships for your printer or board, asks for what you know, and lists what is still to check. Pins only come from that sample. It never writes over a file.
- **Root guide:** a printer without Moonraker can get it from the guide now, with JKS Deck as the page on port 7140. No other script is needed. It is Moonraker 0.10.0, the last one for the old Python on these printers. When it does not reach Klipper, everything is taken out again.

After updating, restart Klipper.

## 0.6.13 (Macro) and Engine 0.6.10

Not run on a real printer yet: everything here has only been tested on the PC.

- **More than one:** `JKS_SLICE FILE=part.stl COPIES=4`, or Copies under Settings in the popup. They are laid out in the middle of the bed. When fewer fit, it says how many. With `[exclude_object]` each copy can be skipped on its own.
- **Another size:** `SCALE=150` prints it at 150%, also under Settings as Size. A part drawn in inches comes out right with 2540. When a part is too big or too small, the popup has a button for another size.
- **3MF files:** drop a `.3mf` where you would drop an STL. Units, turned and moved parts, and files from OrcaSlicer, Bambu Studio and PrusaSlicer work. It uses the shape only, not the colors or settings in the file. Of a file with several plates it takes the first one and says so. A `.gcode.3mf` was sliced already, so it leaves that alone.
- Copies and Size count for one file. They are never kept for every STL.
- **Root guide:** `tools/jks_root.py` can now do the last step too. It adds the JKS line to `printer.cfg` and restarts Klipper, if you say yes. When Klipper does not start with it, your old `printer.cfg` goes back by itself and it tells you what Klipper said.

After updating, restart Klipper. Engine restarts by itself.

## 0.6.12 (Macro) and Engine 0.6.9

- **Fixed: sliced STLs stopped straight away on Happy Hare.** With any tool but T0 the print was cancelled at the start with "MMU_SLICER_TOOL_MAP ... unable to parse". The start line listed the temperature and material once, and Happy Hare wants them for every tool up to the one in use. **Slice those STLs again:** the old files keep the old line.
- **Pick how the part lies before it slices.** When an STL could lie another way, JKS first asks "How should it lie?" with the size and how much hangs over for each way, the best one marked. So you no longer wait for a slice you don't want. A part with one good way is sliced straight away as before.
- **See how far slicing is.** The console and the printer's screen show the percentage and about how long it still takes. JKS Deck shows a bar with a picture of the part, and pictures of every way it can lie.
- **`JKS_SLICE_STOP`** stops slicing. Picking another side while it slices stops the old one and starts the new one.
- **Faster on small computers.** Printers with 1 GB of memory used one core for the slowest step. Now it uses as many as fit in the free memory, and always leaves one for Klipper.
- **No tool selected on Happy Hare?** If exactly one gate holds the material JKS has as loaded, that one is used. Otherwise it still asks you to select a tool.

After updating: restart Klipper, then JKS Engine.

## 0.6.11 (Macro) and Engine 0.6.8

- **Numbers instead of light, normal and strong.** Settings in the slicer popup now shows walls, infill in %, layer height in mm and brim in mm, and you pick a number. `JKS_SLICE_NUMBERS WALLS=4 INFILL=20 LAYER=0.16 BRIM=5` sets them for every STL (`auto` lets JKS pick again), and `SUPPORTS=0` leaves supports out. The popup says which numbers a part was sliced with.
- **Infill is the percentage it says.** It used to be rounded to every so many lines, so 40% would have been 50%. The normal 15% was really 14%.
- **Sliced STLs keep to your input shaper result.** The file never said how fast to speed up, so a printer with a high `max_accel` in printer.cfg used all of it, also on outer walls. Now it is what the shaper test found, or 5000 without a test, and never more than printer.cfg allows. After the print your own limit is back.
- **Less stringing from the slicer.** An inner wall now ends next to where the outer wall starts, so the nozzle steps across instead of pulling the filament back and travelling there. About 1 in 8 of all pull-backs are gone. Support lines are printed in a shorter order, and moves without printing are faster when `max_velocity` allows it.
- **The print time of a sliced STL is right now.** It uses the same sums as Klipper. The Benchy was said to take 68 minutes and really is 56.
- **Slicing curved parts is faster.** The slowest step takes less than half the time and gives exactly the same result.
- **Look at a sliced STL before it prints.** The popup only had Print it, Settings and Not now. "Look at it first" closes it and says where the file is, and `JKS_SLICE` then has a button to print it.
- **Pictures of sliced STLs** in the file list, the preview and on KlipperScreen. JKS draws the part itself. Files sliced before this need slicing again.
- **Label objects is on in sliced STLs.** Every body that stands apart gets a name, so you can skip one that fails and print the rest: Pause, then Skip a failed part. Bodies that touch count as one. It needs `[exclude_object]` in printer.cfg. For other slicers the message no longer says JKS meshes the whole bed: that depends on MESH_MIN and MESH_MAX.

After updating: restart Klipper, then JKS Engine.

## 0.6.10 (Macro) and Engine 0.6.7

- **Turn the part over before you print it.** When an STL would need clearly less support lying on another side, the "sliced" popup has "Turn it" buttons with the new size and how much still hangs over. Press one and it is sliced again that way. A part that is too tall or too long gets the same buttons when another side fits.
- **Bigger parts.** The 150 mm limit is gone: your bed and height are the limit. A long part is turned a quarter when only that fits. Slicing may take up to 45 minutes and never uses more than 60% of the free memory.
- **Probe drift test (Cartographer with touch):** `_JKS_CAL_DRIFT`, under Calibrate, 17. More printer checks. The bed warms up, and every minute the nozzle touches the bed and the probe scans the same spot. What changes between the two is the probe itself, and that is what makes a first layer differ between a cold and a warm start. It tells you when a temperature calibration is worth it. Nothing is changed for you.
- **Settings in the slicer popup:** strength, layer height, brim and supports, for that one STL. The rest comes from your config and your tests.
- **Narrow walls in the slicer.** A wall of 0.5 mm got 60% too much plastic, one of 1.2 mm had an empty gap down the middle, and under 0.45 mm it was left out. Now the lines get narrower or wider to fit, gaps get a thin line, and walls down to 0.23 mm (0.4 nozzle) are printed.
- **Opening Max flow during another test** changed the settings of the test that was printing. It now says to wait.
- **Too hot for your printer:** a file that asks for more than `max_temp` is refused at the start with the reason, before anything heats or moves. Unload, soak and max flow stay 5C under `max_temp`, heater tuning 15C.
- **Hotter during a print can't cancel it any more.** "+5" and a planned temperature at a layer could go over `max_temp` later in the file, and then Klipper stops the print. Both now stop at `max_temp`.
- **Park now** in the menu does nothing while something prints. `JKS_PARK` typed by hand still parks.
- **Fixed errors** on printers without `[bed_mesh]` (saving a calibration, starting a print), with an MMU but no `[pause_resume]`, in the bug report while Happy Hare is still starting, and in the soak and drift tests without a heated bed.
- **The slicer never goes over your max flow.** Bridges and thick lines did, mostly with nozzles of 0.8 mm and up.
- **Broken saved values** (a negative flow, text instead of a number) fall back to normal ones, and a file name that can't be shown no longer blocks the next STL.
- **The slicer asks when the file name and the loaded material differ.** `PC case.stl` with PLA loaded was sliced for PC at 270C. Now a popup asks which one.
- **Two STLs never share one G-code file.** Names with spaces or other letters, or in a folder, get a short code. Before, "Print it" on an older popup could print another part.
- **More notes in the slicer popup:** is the bed clear (after a print), supports in a closed space that can't come out, and a part that gets another height because of whole layers.
- **Root installer:** a comment behind Moonraker's port no longer ends up in the port. It follows all includes from printer.cfg, so `--uninstall` stops while any of them still needs JKS, and a commented-out include doesn't count. The same goes for the last step in `install.sh`.
- **Slicing is faster.** Layers with the same outline are worked out once, and on a printer host with three or more cores and enough free memory it uses the spare ones (one always stays free for Klipper). On a PC with one core: a Benchy 10 seconds instead of 14, a cookie cutter with straight walls 15 instead of 59.
- **Compared with OrcaSlicer on 36 real parts.** The shape is the same: walls, tops and bottoms are closed as well as Orca's. Three things were worse and are fixed. It pulled the filament back almost three times as often as Orca, and now less often than Orca on 32 of the 36 (not inside the part, where the next layer covers it). It finishes one piece of a layer before the next, which saves about 40% of the empty moves. And walls of about 1 mm, as on a cookie cutter, came out 0.09 mm too thick.
- **Better top surfaces from the slicer.** The first solid layer over infill is now printed as OrcaSlicer does it: slower, with the fan on, and with round threads as thick as the nozzle that reach from one infill line to the next. It takes about 1% more plastic and 2% more time.
- **An STL is not lost any more** when Moonraker or Klipper restarts, or the network drops, while it is being sliced: Engine tries again. A newer version of the same file that comes in meanwhile is sliced instead of the old one, and a download that was cut short is noticed. When the disk is full it says so.
- **Engine comes back by itself** when Moonraker goes quiet without closing the connection (Wi-Fi gone, pad unplugged), and after a missed answer while it was starting. Before, it could sit there until you restarted it. It also reconnects quickly again after a long time with a few drops.
- **A mistake in `jks_engine.cfg`** no longer stops Engine from starting. The log says what is wrong.
- **The reason for a crash** is also shown when the disk is too full to save the crash file, and an update waits until an STL is finished.
- **Cancel on a printer without `[pause_resume]`** switched the heaters off, but the file went on. It now stops the file.
- **Load during a pause that JKS didn't start** (the Pause of Mainsail itself, without the JKS print aliases) used the material's temperature instead of the print's, and after a while the print went on with a cold nozzle.
- **A speed set during a print** goes back to 100% when it ends or is cancelled.
- **"Heat to" in the extruder test** stays 5C under `max_temp`.
- **A model with almost nothing to print** is refused instead of giving a file of 0 seconds.
- **moonraker.conf:** an old `[update_manager jks-engine]` next to `[update_manager jks]` is taken out, and the first backup is never written over. A `managed_services` list over several lines no longer ends up with klipper in it twice.
- **Root guide:** the backup and restore work when the config folder is a link or has hard-linked files in it.
- **Delta printers:** parking, cancelling, the end of a print and the nozzle swap gave "Move out of range" near the top, because the reachable circle gets smaller there. JKS now stays inside it.
- **Cancel in the very last moment of a file** could shut the whole printer down. That is a mistake in Klipper's own `CANCEL_PRINT` (in Klipper since 30 July 2026); JKS now leaves it out when the file has just ended, and still switches everything off. Pause then says there is nothing left to pause.
- **The paper test starts in the middle of the bed.** It used to start where the head was parked, which could be at the edge or off the bed.
- **A paper test or bed screw test you left open** made the next print or test stop with "Already in a manual Z probe". JKS closes it first and says so. Nothing from it is saved.
- **Power cut or full disk while installing or updating:** `moonraker.conf` is replaced in one go, so it can't end up half written (Moonraker would not start with that). A half-copied `jks_user` or an empty `jks_engine.cfg` is made again the next time instead of being kept.
- **Engine on a host without systemd and with an empty crontab** was not started after a reboot, because the line was never added. Run `engine/install.sh` again if that is yours.
- **Engine waits until an update is complete** before it restarts into it.
- **New checks:** `tools/check_klipper.py` runs JKS inside the real Klipper code, and `tools/check_install.py` cuts the installers off after every command.

After updating: restart Klipper. Engine restarts itself.

Not run on a real printer yet. The slicer has not printed a part yet.

## 0.6.9 (Macro) and Engine 0.6.6

- **The little slicer makes supports.** Only where a part hangs over more than about 55 degrees or starts in mid-air. Thin walls with a closer roof, a small gap to the part, and never through the part. `nosupport` in the file name leaves them out.
- **Ready-made STLs:** a 20 mm cube, a scraper and a Benchy (public domain, with fewer triangles so it loads faster). `JKS_SLICE` now asks which one, or your newest STL. There is a button for it in the `JKS` menu.
- **Your own colours** in the Mainsail and Fluidd looks: `--color`, `--accent`, `--background`. The looks also follow the main colour picked in the app itself.

After updating: restart Klipper. Engine restarts itself.

Not run on a real printer yet. The slicer has not printed a part yet.

## 0.6.8 (Macro) and Engine 0.6.5

- **Print a small STL without a slicer (Engine).** Drop an STL in the G-code or config folder, or type `JKS_SLICE`. It is sliced with your calibrated values for the loaded material, and a popup offers to print it. Small, single-colour parts without supports. What it can't do well it refuses, and says why. `slice_stl: 0` in `jks_engine.cfg` turns it off.
- **JKS look and buttons for Fluidd:** `tools/jks_fluidd.py`, with `--undo`.
- **Root guide:** `tools/jks_root.py` runs on your PC and takes you through switching root on, a backup, and installing JKS on a K1, K2, Ender-3 V3, Nebula Pad or Sonic Pad. `--restore` puts your config back.

After updating: restart Klipper. Engine restarts itself. Slicing is on unless you turn it off.

Not run on a real printer or pad yet. The slicer has not printed a part yet.

## 0.6.7 (Macro) and Engine 0.6.4

- **"Use this roll for all tests" (Happy Hare).** Tick it in the "Which tool?" popup, or in the Calibrate menu when a tool is selected, and every test uses that roll without asking. It unticks itself after 24 hours, after a Klipper restart, and when that gate is emptied or gets another filament. You can untick it in the Calibrate menu. A test for another material leaves it alone, and `TOOL=` still wins.
- **JKS root for pads:** `install_root.sh` now also does Nebula Pads and Sonic Pads: on Creality's firmware, moved to the newer folder layout, or set up by hand. It asks the running Klipper where its files are, uses the right Moonraker port, and with several printers on one pad it asks which.
- **JKS page (Engine):** the next calibration step, results per material, and a history with dates. `tools/jks_mainsail.py` puts it in Mainsail's side menu.
- **Calibration history (Engine):** every new or changed result is written down with its date. Results from before this version have no date.
- **JKS look:** lists and tables inside panels are black too.

After updating: restart Klipper. Engine restarts itself. For the page on an Engine you already have, add `page_port: 7130` under `[engine]` in `engine/jks_engine.cfg` and restart Engine.

Not run on a real printer or pad yet.

## 0.6.6 (Macro) and Engine 0.6.3

- **Tests no longer guess T0 on Happy Hare.** With no tool selected (after an unload), a test now uses the only gate that holds the test's material. If there are none or several, it stops before anything heats and asks which tool. You can also add `TOOL=2` to a test.
- **max_accel and the shaper:** when `max_accel` in printer.cfg is well above what the saved input shaper result allows, the Calibrate menu offers to lower it. It asks twice, keeps a copy of printer.cfg, and "Keep" stops it asking.
- **Accelerometer check before the shaper (Engine):** a sensor that doesn't read gravity stops the test before the printer shakes. A noisy one still runs, with a note.
- **Creality K2:** `slicer_aliases_no_chamber.cfg` leaves the printer's own `M141` / `M191` alone.
- **JKS root, first version:** `install_root.sh` for rooted K1 and K2 printers, with a look-only `--check`.
- **JKS look and buttons for Mainsail:** `tools/jks_mainsail.py`, with `--undo`.

Fixes from a full check of the code:

- **Tests and motion macros refuse during a print:** axis exercise, endstop phase, PID, max flow, probe accuracy, leveling and mesh from the menu, speed test, extruder test, cold pull and brush wipe. A click used to home or heat in the middle of a print. `JKS_LOAD` and `JKS_UNLOAD` ask you to pause first (`M701` / `M702` in a file still work).
- **A heat soak test stops when a print starts.** It kept probing every minute.
- **Drying on the bed:** a print now holds and asks you to take the spool off before anything homes. Tests that home refuse too. Auto power-off waits for drying and for running tests, and a slow cooldown no longer turns the bed down while you dry.
- **Happy Hare first load failed:** Try again heats the nozzle first if it had cooled down.
- **Happy Hare refuses to resume:** the print stays properly paused, with its cool-down timer and long timeout.
- **Paused prints:** a temperature offset set during a pause is kept, the nozzle cools again after a load or unload, and the last print's pause temperature is forgotten.
- **Layer plans:** a pause planned for the same layer as a speed or flow change no longer undoes that change on Resume.
- **Pressure advance and retraction** that JKS set for one material go back to printer.cfg when the print ends, so the next material does not inherit them.
- **Names with capitals** such as `[temperature_sensor Chamber]` work for chamber, filter and LEDs. They stopped the print start.
- **Small ones:** "keep the bed on" also turns the chamber heater off, cancelling clears the one-time power-off, and pressure advance tests always use their own acceleration.
- **Changing printer.cfg (Engine):** if the upload or the restart fails, the old file goes back and you are told. A refused change is no longer counted as done, which used to clear your own speed limits.

If your own end G-code calls `JKS_UNLOAD` before `_JKS_PRINT_END`, move it after that line or use `JKS_UNLOAD FILE=1`.

After updating: restart Klipper. Engine restarts itself. No settings to change.

Not run on a real printer yet.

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

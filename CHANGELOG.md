# Changelog

## 1.0.0 beta 4 — not released yet

`audit` finds more real mistakes and says much less that leads nowhere, symbols look clean in every
terminal, and kt no longer makes some mistakes that a review found.

What `audit` finds now:

- **Pins that KiCad has elsewhere.** It compares your symbols with KiCad's, even if you drew or
  downloaded them. It finds a part by its order number among about 18,000.
- **Mistakes in the connections**: supply and ground mixed up, SDA and SCL or another pair of lines
  swapped, LEDs, diodes, transistors and electrolytic capacitors the wrong way round, parts with both
  ends on one net, USB-C sockets without the right resistors, a pin number that a symbol has twice, and
  one voltage on two nets that aren't connected. It asks KiCad's `kicad-cli` for them, and says so if
  that isn't there. Which end of a diode is the cathode, its drawing says, because some symbols have
  the names of their pins the wrong way round. For a processor, it looks at what KiCad's symbol says
  that each pin can do.
- **Boards that would never start**: a crystal with nanofarads instead of picofarads, an ESP32 module
  whose EN pin is left open or whose IO0 is held low, and an STM32 with BOOT0 on the supply.
- **Pins in another order than in the package**, such as a transistor with base and emitter swapped, a
  crystal with four pads, or a Qwiic plug the wrong way round. For a transistor it names KiCad's
  symbol that fits. Capacitors that have lost their ground, too.
- A mirrored footprint, if some of its pads are larger than the others. AI models sometimes draw them
  that way, and KiCad's checks don't notice it.
- A pin whose pad only has solder paste, or is a hole without plating. It needs copper.

What it no longer says:

- The same thing several times: parts with the same wrong connection share a message.
- What only matters to others, such as missing 3D models or lost libraries, is left to `verify`, and
  so is the option `--level`. If a lost library keeps `audit` from comparing some parts, it says so in
  one line. Sheets that nothing opens, default footprints, and holes that only have another size than
  in the library are gone too.
- In some projects of KiCad 6, every part seemed to have no footprint. `audit` and `prepare_audit` now
  read what KiCad 6 kept in the root sheet. Parts whose symbol names no library are checked too, and a
  footprint name that KiCad can't read no longer stops anything.
- What an update from the library would change is no warning any more. It is in a quiet list at the
  end (`updates` in JSON), because the board is right as it is.
- A part without a footprint is only a mistake if the board needs it: most parts are there, and one of
  its nets leads only to parts on the board, or it is a test point. If it may be beside the board, on
  wires, it is a question. A sheet that is set to stay off the board stays out.
- A pin without a pad is only a mistake if a connection gets lost, or if the footprint is plainly for
  another part. If nothing on the board is connected to it, or if other pins of the part reach the
  same net, it is a question. The metal of a plug that has none needs no pad, nor does a part that is
  only an outline on the board. A pin of a changed symbol may move along its wire, and a diode that
  works both ways has no direction.
- What the files can't tell is a question now, in a list of its own (`questions` in JSON): a thermal
  pad without a pin or the other way round, pads after the last pin, contacts that somebody may have
  left out on purpose, several pins of a chip for one contact, pads that run clockwise, diodes on
  footprints that KiCad didn't draw, a chip that may stand for a module, data lines that may only have
  the wrong labels, and a diode or transistor whose symbol is for another package, but whose wires
  fit.
- `audit` compares sizes with the pads on your board, not with those in the library, and names the
  one that it means. It also knows a footprint on the board that doesn't say which library it is from,
  and an edited unit of a chip that has its own copy of the symbol.

When kt copies the first part into a project, with `seal`, `pluck` or `browse`, it asks what the
project's own libraries should be called in KiCad. Enter takes `Terrarium`, as until now. Scripts
and agents answer with `--name`.

`seal` checks the design first, like `audit`. If it finds an error, it shows it and asks whether to
seal the project anyway. Scripts and agents get no question, but a line at the end, and the errors as
`audit_problems` in JSON.

`seal` finishes many more projects:

- One symbol or footprint that kt can't copy no longer stops it, and neither does a symbol that names
  no library. Everything else is sealed, and `seal` says which parts are left and why.
- A 3D model that is still in Git LFS doesn't stop it either. `seal` and `verify` say that
  `git lfs pull` downloads it.
- Neither does a sheet that is missing. `seal` names it, and until it is there again it throws no copy
  away that the sheet may need. A top-level sheet that only the project's list still has is no error
  for any command. kt mentions it and leaves it out.
- A footprint that no library and no board has is taken from the project's folder, where many
  downloads of single parts stay, or from your Downloads folder. A lost 3D model can come from there
  too. `seal` only looks into Downloads if something is missing, and it takes a file by its name.
- A footprint whose library isn't named gets the one that is meant. A library may have a dollar sign
  in its name, and its row in the library table may be there twice.
- Two versions of a footprint that only differ in their 3D models no longer stop it. It takes the one
  from the library, if its models are here.
- Two projects in one folder can be sealed one after the other, also if they share a sheet, as long
  as each has one of its own. `seal` stops while KiCad has the other one open, because both use the
  same library tables.
- Symbols from the web often ask for a footprint library that nobody has. The project's copies now ask
  for the footprint that it uses, so you can place them again.
- If only 3D models are missing, `seal` and `verify` say that, and that the board can be made without
  them. The exit code is still 1.
- A lock file that KiCad left behind after a crash no longer stops it, nor one that somebody committed
  to Git by mistake.
- On a Mac, a project with 3D models from somebody's Linux folders takes seconds, not most of a minute.

There is a skill for agents that work in a terminal. It says how to check a board with kt, how to find
out which side is wrong, and what to leave alone. `docs/agents.md` says where to put it.

The other commands:

- Projects with several top-level sheets, which KiCad 10 allows, work with every command.
- Each use of a sheet has parts of its own. If a project uses one several times, all of them count and
  are named. kt used to see only one, so a chip with a half in each copy seemed to lack the other.
- A library, sheet or 3D model beside the project folder is no error any more if it is in the same Git
  repository. `verify` warns that the folder alone isn't enough, and `audit` and `circuit` read such
  sheets.
- `circuit` says once what many parts have in common, such as another footprint on the board than in
  the schematic. It no longer warns about the pins of a unit that is on no sheet.
- `kt browse` draws symbols with lines and fine dots instead of letters. In a terminal that can show
  pictures, such as Ghostty or Kitty, you see a sharp drawing. Circles are round, also where
  characters are higher than usual.
- `circuit` and `audit` give KiCad a copy of your settings. Before, KiCad wrote into the real ones each
  time, even while it was open.
- `verify` mentions 3D models that KiCad's own parts name, although KiCad doesn't have them.
- If a sheet is missing, the JSON of `verify` and `audit` says so once, not once for every use.
- `circuit` and `scan` read projects in which a symbol names no library. `circuit` crashed there.
- `seal` only changes the names of libraries in your design rules. It also renamed a net or a group
  that had the same name as a library.
- `seal` leaves out a lost symbol whose copies in the sheets differ in a pin of the type
  "unconnected". An update from the wrong one would cut that pin off its wire.
- If a project has its own name for one of KiCad's footprint libraries, `pluck` and `sprout` now write
  KiCad's name into the copied symbol. The old one led nowhere in the new place.
- `verify` notices a row in the library table that leads to a file that KiCad doesn't have, such as
  a folder with the ending `.kicad_symdir`.
- The files called `._board.kicad_pro`, which macOS leaves on some disks, no longer count as projects.
- The next step that a command suggests names your project if you are in another folder.
- If several projects have the same name, `kt browse` puts their folder before it, in the search too.
  The closest names are now at the top there, so `led` finds LED before DIAC_Filled.
- A slow connection no longer closes `kt browse`, which took a late answer of the terminal for the key
  Esc.
- If a shell said that the terminal has 0 columns, as zsh can in a script, every command printed
  nothing.
- kt also works for a program that starts it without an input or an output, and `kt browse` puts the
  terminal back in order if it is ended from outside. One Ctrl+C is enough to end `kt mcp`.
- `circuit --json` only has the parts that you asked for. The `format` of the JSON output is 2 now,
  because `audit` has new lists.

## 1.0.0 beta 3 — 25 December 2026

kt notices more files that KiCad can't open, and also takes lost parts from boards of KiCad 11.

- `verify` finds a wrong value in a sheet, a board or a library that keeps KiCad from opening it, such
  as a pin of the type `passiv` or a word where a number belongs. It gives the line and says what
  KiCad expects there. KiCad never writes such files, but scripts and AI agents do.
- `seal`, `pluck` and `sprout` no longer copy a symbol or footprint that KiCad can't read.
- `seal` takes lost footprints from a board that KiCad 11 has saved, too.
- If the placements of a lost footprint differ, `seal` takes the version that most of them have. It
  used to count the same version separately when it was turned, so another one could win.

## 1.0.0 beta 2 — 24 December 2026

kt is safer with projects from somebody else, can be read well in a light terminal, and repairs
more paths to 3D models.

- **Only 3D models are copied as 3D models.** A footprint from somebody else could name any file on
  your computer as its 3D model, such as an SSH key, and `seal`, `sprout` and `pluck` would copy it.
  kt now leaves alone what KiCad can't read as a 3D model, and says so.
- kt asks the terminal how light its background is and picks the colours that suit it. `--theme` and
  `"theme"` in the settings still decide.
- `seal` corrects paths to KiCad's own 3D models that no longer work, such as those from KiCad 7
  with `:KICAD7_3DMODEL_DIR:`.
- A 3D model whose path names a folder from KiCad's settings as `:NAME:` is found and copied.
- `audit` notices a symbol library of yours that hides one of KiCad's own, as it did for footprints.
  It only reports parts that are different there.
- `verify` notices a board that KiCad can't open and says what is wrong in it, as it did for sheets.
- When a lock file of KiCad stops kt, the message now says what to do if KiCad only left it behind.
- `audit` no longer asks for the pads of a unit that nobody placed, such as the second pole of a
  switch. For chips it still does.
- A symbol that `seal` takes from the project's sheets gets its own value back. Older versions of
  KiCad wrote `NAME_1` into the copy.
- `seal` no longer stops when only one unit of a lost part was updated in its sheet, as long as one
  version of the symbol fits all units.
- With `--color always` a file gets the result of `seal` without the moving fern.

## 1.0.0 beta 1 — 24 December 2026

The first version for everybody. 1.0.0 follows once KiCad 11 is out and kt is tested with it.
0.1.0 and 0.2.0 were for testing.

When kt can't be sure that a change is right, it refuses, says why, and leaves every file as it was.
When `verify` passes, the project opens on another computer with all its parts. kt now also compares
your parts with their datasheets, and your AI agent can use it.

### If you used 0.2.0

- **KiCad's own parts stay with KiCad.** `seal` copies only what others don't have, and `verify` and
  `audit` accept the rest outside the project. `--level sealed` brings the full copy back.
- **Exit codes.** kt exits with 2 whenever it can't go on, also when a part or a library isn't
  found. 1 only means that a check found a problem.
- **`fit` is stricter.** It reads values exactly and only fills plain R and C parts. Every part that
  it leaves alone is listed with the reason.
- **`seal` checks its own work.** It lists every part that it removes or replaces, checks the
  project again at the end, and exits with 1 if something is left that it can't fix.
- **Copies of your libraries show up in KiCad's chooser**, so the people you send the project to can
  place more of these parts. A copy that 0.2.0 made stays hidden until you make it visible in KiCad.
- **Backups** all end in `.bak`, so one ignore rule covers them.

### New

- `kt mcp` gives AI agents the checks and previews as tools, so an agent can find a mistake, correct
  it and check again. It needs Python 3.11 and `kicad-terrarium[mcp]`.
- `kt circuit` shows what every pin leads to, in a few lines for each part, so an agent can compare
  the whole circuit with the datasheets. It is the only command that needs KiCad.
- `kt audit` compares parts with their datasheets, once their pins are noted in `datasheets/`.
  Without a datasheet it finds pads that no pin uses, diodes that would be fitted backwards, and
  chips whose pads are numbered the wrong way round.
- `kt audit` warns if updating a symbol or a footprint from its library would break the design.
  `seal` keeps the design's version of such a footprint in the project, and with `--level sealed`
  that of a symbol too.
- `seal` no longer stops at a part that KiCad has renamed or removed, or whose library is lost. It
  takes the part from the project's own sheets and board. A 3D model with a path from somebody
  else's computer is found by its name, if the file is in the project.
- A part brings its footprint and its 3D model along when `sprout`, `pluck` or `browse` copies it.
  `sprout` also takes parts from a download, or from a library that a project borrows.
- `kt browse` draws the selected part, says what comes along with it, and works in any folder. A
  fern moves in the wind beside it.
- Results are easier to read: the verdict first, then short lists, then the command that helps.
  `--precise` shows every message, and `--json` works on every command except `init`, `browse` and
  `mcp`.
- kt works with projects of KiCad 11, tested with 11.0.0-rc1, and runs on Windows, except for
  `browse`.
- `docs/ci.md` checks a project on every push, `docs/jlc2kicad.md` uses parts from JLC2KiCad, and
  `examples/borrowed-parts` is a small project to try kt on.

### More that `verify` and `audit` find

- library tables, libraries and sheets that KiCad can't read, and what is wrong in them;
- paths that only work on this computer, names whose upper and lower case differ from the file, and
  files without their content, such as Git LFS placeholders;
- parts that somebody changed inside KiCad's own libraries, and 3D models of your own in KiCad's
  folder;
- footprints that only one use of a sheet or one variant of the design has;
- SPICE models and drawing sheets outside the project.

### What kt refuses now

- to change a project from anything but its root sheet, because the parts of the other sheets would
  count as unused;
- two libraries that define a used part differently;
- to give a project or a vault a part that its KiCad can't read;
- to rename a library under a pin map of KiCad 11, because pins could connect to other pads;
- to write through links, to files that somebody has changed in the meantime, or while another kt
  works on the same project.

### Fixed

- kt uses the settings, libraries and variables of one KiCad version, looks them up in KiCad's
  order, and finds libraries from the Plugin and Content Manager.
- A write that is interrupted puts everything back. After a power cut the next `seal` finishes it.
- A second `seal` has nothing to do, also after KiCad has saved a sealed library again.
- Custom design rules that name a footprint library keep working after `seal`.
- One broken library in a vault no longer stops `list`, `browse`, `pluck` or `sprout`.
- Files are read as KiCad reads them: without quotes, with a byte order mark, with something after
  their end, and as KiCad 6 to 9 wrote them.

## 0.2.0 and 0.1.0 — August 2026

Early versions for testing: `scan`, `audit`, `verify`, `seal`, `list`, `browse`, `pluck`, `sprout`
and `fit`.

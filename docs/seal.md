# How `kt seal` and `kt verify` work

## What `seal` copies

`seal` reads every schematic file that the project uses, and the board. It looks up each part in
KiCad's library tables, those of the project and those of your computer, including tables that a
table points to. Path variables work as in KiCad.

From every library that doesn't come with KiCad it copies:

- each symbol you use, and the symbols it is derived from;
- each footprint you use;
- each 3D model that a used footprint needs, if the model isn't KiCad's own and isn't in the
  project or embedded already.

It copies only the parts you use, never a complete library. Everything goes into
`library/terrarium/`: symbols beside each other, footprints in `footprints/`, models in `models/`.
If the project already has a folder `Library`, kt uses that one.

Symbols and footprints are small, together mostly less than 100 kB. 3D models take more, because a
STEP file can have several megabytes. kt only copies formats that KiCad can read as a 3D model, such
as STEP and VRML. A project from somebody else can't make it copy your SSH key.

The preview names the KiCad version and the file each part comes from. A library that lies in the
project but isn't in its library table is only added to the table.

A footprint often keeps the path that its 3D model had on somebody else's computer. If the project
has a file with the same name, `seal` corrects the path. If only your Downloads folder has one,
`seal` copies it from there. It also corrects paths that lead to one of KiCad's own models in a way
that no longer works, such as `:KICAD7_3DMODEL_DIR:` from KiCad 7. Any other path stays, and `seal`
lists it. Put the file into Downloads or anywhere in the project's folder, and run `kt seal` again.
A model that is still in Git LFS stays out too, until `git lfs pull` has downloaded it.

## Mistakes in the design

`seal` copies a part as it is, right or wrong. So if there is something to copy, it first checks the
design like `kt audit`. If it finds an error, you see it and are asked whether to seal the project
anyway. Enter stops, and then nothing is changed. `seal` never decides that for you, because `audit`
[can be wrong](commands.md#can-audit-be-wrong). What a seal repairs itself doesn't count, such as a
part that somebody changed in KiCad's own library.

A script, or an agent without a terminal, gets no question. The project is sealed, and the last line
says how many things there are to fix. With `--json` they are in `audit_problems`.

## Parts that no library here has

KiCad renames and removes parts in its own libraries, and a library can lie on a computer that you
don't have any more. KiCad still opens the project, because every sheet has a complete copy of the
symbols on it, and the board one of every footprint. It draws and makes the design from these
copies. So if no library here has a part, `seal` takes it from there:

- A symbol gets the name back that it had in the library. If somebody edited it on some parts, the
  version that most parts have is taken. If the pins of no version fit all of them, the symbol stays
  as it is, because the next update from the library could leave a wire without its pin.
- A footprint becomes what a library would have: on the front, not turned, without nets, with
  `REF**` as its reference, and without the fields that came from the schematic. If placements
  differ, the version that most of them have is taken. The pads decide first.
- If you keep the library in the project yourself, it gets the parts that it lacks. The rest of it
  stays as it is.

The sheets and the board only get the new library names, as always. The preview and the real run
name the parts that came from there. If KiCad then says that one of them doesn't match the copy in
the library, that placement was different from the others before, too. KiCad 11 also says it when a
line of a turned part is a millionth of a millimetre off, which doesn't matter.

If a footprint isn't on the board either, `seal` looks for its file, first in the project's folder
and then in your Downloads folder. Parts from Ultra Librarian, SnapEDA and others often stay there,
in no library table. The name has to be exactly the same, and a zip file has to be unpacked. `seal`
says where the file was. It takes none if there are different files of that name. It also leaves one
that needs a newer KiCad than the project, because the older KiCad then couldn't open any part of
that library.

kt only looks into Downloads if something is lost. On a Mac, the system asks you once whether your
terminal may read that folder. If you said no, `seal` tells you that it couldn't look there. You can
change that in System Settings, under Privacy & Security > Files and Folders.

Some symbols name a footprint without its library. KiCad then takes the first library that has one
of that name, which can be another one on every computer. `seal` writes down which one is meant: the
library that the board names, or the only one that has it. What is only on the board gets a library
of its own, `Terrarium__Board`, and what is only a file in the project's folder or in Downloads goes
into `Terrarium__Project`.

A symbol or footprint that is nowhere keeps its name, and everything else is sealed. `seal` lists it
with its parts and the reason, and exits with 1. It treats a footprint in the same way if the board
was last saved before KiCad 6, or if something in it can't be turned back, such as a dimension, and
a symbol if the project only has a copy with other pins. A symbol that names no library stays as it
is too. KiCad draws it from the sheet, but nobody can place it again.

If a whole sheet doesn't exist, `seal` names it and seals the others. Until the sheet is there again,
`seal` leaves every earlier copy in the project, because the sheet may use it. If one of them would
have to change, `seal` stops.

If the library is only switched off in KiCad, `seal` stops. One click brings it back.

## Parts that KiCad has changed

KiCad also moves and renames pins and pads in its own libraries. Your design doesn't notice,
because it has copies of its own. But when somebody updates such a symbol from the library, the
wires stay where they are, and a pin that has moved loses its wire. KiCad doesn't ask first; its
electrical rules check shows the loose pins afterwards. This is common: with every symbol from
KiCad's libraries updated to version 10.0.3, at least one pin lost its net in 45 of [the 100
most-starred KiCad projects](#how-many-projects-have-this-problem). kt says it before:

- `audit` lists each part that an update would disconnect, and names the pins or pads.
- `seal --level sealed` takes such a symbol from your sheets, so the project keeps the version that
  it was made with. With the default level KiCad's symbols stay outside. If its library has to come
  along anyway, because one of its parts is gone, the symbols from it are treated in the same way.
- `seal` takes such a footprint from your board, with either level.

The preview and the real run name these parts. If the design itself has a part in two versions, no
copy fits both. Then KiCad's is taken, and `audit` names the parts that it doesn't fit. A library
of your own counts as it is, because you may have corrected something there. `audit` lists its parts
too.

## Footprints that you changed on the board

KiCad lets you change the footprint of a single part on the board, for example to put the holes of a
display where yours has them. No library has that version then. KiCad's design rules check says that
the footprint "does not match copy in library", and the next update from the library puts the holes
back.

`seal` saves your version in the project and links the part to it, with either level. It does this
for a footprint from KiCad's libraries if a pad or a hole is elsewhere or was added, if a pad has
another number, or if a hole has another size. `audit` names the parts whose pads or holes are
elsewhere. KiCad's version stays

- if only the drawing or the shape of a pad is different. KiCad has redrawn many of its footprints;
- if the board has the footprint in several versions;
- if the board lacks a pad that the library's version has. The board may just be out of date then.

A library of your own counts as it is. `audit` says which parts differ from it.

## New names for the copies

KiCad knows a library by its nickname, and a project's library hides one with the same nickname on
your computer. If the copy of your `Sensors` library were called `Sensors` too, you would only see
the few parts in it that this project uses, and you couldn't add another sensor. So the copy gets a
name of its own:

```text
Sensors:SHT41                 your library with all its parts, on your computer
Terrarium__Sensors:SHT41      the project's copy with the parts it uses
```

`Terrarium` is only the usual name. When `seal`, `pluck` or `browse` copies the first part into a
project, kt asks what you want to have there, and Enter keeps it. A script, or an agent without a
terminal, gets no question. For them, `kt seal --name my_board` makes it `my_board__Sensors`. A name
can have letters and digits, with single `-` or `_` between them. The project keeps it, and kt can't
change it afterwards. The files are in `library/terrarium/` with every name.

The new name goes into the schematics, onto the board, and into custom design rules that name the
library. The copied symbols ask for the copied footprints, so a part that somebody places again
still has its footprint. Symbols from the web often ask for a library that nobody has, and `seal`
corrects that too if the project uses one footprint of that name.

`seal` stops if a pattern in a rule, such as `'S*:SOT-23'`, would no longer cover the same
footprints. It also stops if a component class names the library, because it never changes the
project file. Both times it says what to write instead. All of that also goes for a footprint that
had no library before.

Everybody who opens the project finds `Terrarium__Sensors` in KiCad's chooser and can place more of
its parts. Your complete `Sensors` library stays in your own list. If only the project's table
listed it, that row goes, because its path works on your computer alone. So does a row that leads
nowhere any more. The preview says so. To keep using the rest of a library, add it in KiCad to your
global libraries.

A library that is already inside the project keeps its name and its place.

A copy is a snapshot. You work on a part in your library or vault, and `pluck` and `seal` copy it
into the project. Nothing happens on its own, so a later change of yours never changes a finished
project. A part that you plucked but didn't place stays until the design uses another one from the
same library. Then the next `seal` lists it and removes it.

There are simpler ways, and each has a price:

- **Copying complete libraries** brings hundreds of parts that nobody uses, and still hides later
  changes in the original.
- **One library for everything** looks tidy, but parts of the same name collide, and nobody can see
  where a part came from.
- **The copies in the schematics and on the board** are enough to open the project anywhere, and to
  make the board. But they are in no library, so nobody can choose such a part or update it until
  somebody exports it.

## What KiCad can do itself

KiCad 10 can collect a project's parts too, with four commands:

1. **Tools > Collect And Embed 3D Models** in the board editor puts the 3D models into the board file.
   That is one step.
2. **File > Export > Footprints** writes every used footprint into one library. You make the library,
   tick the box that links the board to it, and save the board: 7 steps.
3. **Tools > Update Schematic from PCB** takes the new footprint names into the schematic. Seven of its
   eight boxes have to be off for that: 10 steps.
4. **File > Export > Symbols** in the schematic editor does the same with the symbols. In most projects
   you have to close the project and open it again on the way: 16 steps.

A step is a menu command, a box, a button or a name, so together that is 34. KiCad gets most of the
way like this, but there are traps:

- **The symbol export can save nothing.** KiCad doesn't select the library that you made with **New
  Library...**, and without a selection, OK exports nothing and doesn't say so. If the project has no
  symbol table of its own, the new library isn't even in the list until you close the project and
  open it again.
- **Update Schematic from PCB has eight boxes, and only "Footprint assignments" is meant here.** The
  others can change values, fields and net names. If it finds no symbols, tick "Re-link footprints to
  schematic symbols based on their reference designators" too, and save the board again.
- **Parts that aren't on the board keep their old library.**
- **Saving a sheet tidies its wires.** In one project two wires lay on top of each other. KiCad
  removed one of them, and a capacitor lost its connection. Any save in KiCad can do that.
- **An exported footprint arrives in your next project without its 3D model**, because only the board
  file contains it. [`kt pluck`](settings.md#what-a-part-brings-along) takes the model along.

`seal` changes less, too. It copies only what others don't have, and KiCad's own parts stay linked to
KiCad's libraries. The copies stay apart by library, so you can see where a part came from. It names
everything that it can't find, and `--dry-run` shows the changes first.

If you have downloaded a board and only want to change its parts, KiCad's two exports are all you
need.

Whichever way you choose, `kt verify` tells you whether something is still missing.

## What `verify` checks

That a nickname is in a library table isn't enough. A library that the project doesn't bring along
has to be one of KiCad's own, and every part you use from it has to be on the official list. For
all others:

- KiCad accepts the library table, and the entry is enabled, unique, and of a kind kt can read;
- its path starts at the project folder, `${KIPRJMOD}`, stays inside it, and is spelled exactly
  like the file, so it also works on Linux;
- the KiCad version that the schematic needs can read every file of a used library, because one
  bad file makes KiCad drop the whole library;
- no file is empty or a Git LFS placeholder;
- every used symbol is there, and so are the symbols it is derived from;
- each sheet has its own copy of every symbol placed on it, without which KiCad can't draw or
  connect the part;
- an unpacked symbol library doesn't define the same symbol twice in different ways;
- every used footprint has its `.kicad_mod` file in the project, also one that only a design
  variant or one use of a sheet needs;
- the footprints in the schematics and on the board lead to entries of the project's table;
- every 3D model that isn't KiCad's own is embedded with its data, or is a file in the project that
  KiCad finds on every computer. Its path may start at `${KIPRJMOD}`, or be relative to the project
  folder or to the folder of the footprint's library.

A sheet that was written by a script or an AI agent may not open in KiCad at all, and KiCad often
doesn't say why. `verify` does: it names the form or the word that KiCad doesn't accept there.

KiCad's own 3D models are a normal part of its installation, so kt leaves them there. They are on
the list too, so a model of yours in KiCad's folder isn't taken for one of them. If you put such a
file into KiCad's folder yourself, `verify` says so on your computer, because others don't have it.

Nearly half of KiCad's footprints name a model that doesn't exist yet, and old boards name models
that newer versions no longer have. These are missing for everybody, so `verify` only mentions them.

A library, a sheet or a 3D model may also lie beside the project folder, in the same Git repository,
for example because two boards share it. Whoever clones the repository has it, so `verify` only warns
that the folder alone isn't enough. `seal` copies the parts from such a library into the project. It
stops at such a sheet, because it could change the other board with it.

`seal` doesn't copy SPICE models and drawing sheets. If one lies outside the project, `verify`
warns, but still passes.

`audit` asks another question: does the design fit together? It looks for symbols without a
footprint, footprints that can't be found, [symbols, footprints and datasheets](datasheets.md) that
don't match, and connections that can't be right. Only errors make `audit` fail; warnings don't.

## Does a seal change the board?

No. It gives parts another library, and nothing else about them. The copper, the holes, the parts
and the nets stay as they are, so KiCad makes the same files for the manufacturer as before. You can
check that on your own board with the program that comes with KiCad:

```bash
kicad-cli pcb export gerbers board.kicad_pcb -o before
kt seal
kicad-cli pcb export gerbers board.kicad_pcb -o after
diff -r -I CreationDate -I 'Created by' before after
```

If the last command prints nothing, the files only differ in the time when they were made. On a Mac,
`kicad-cli` is in `/Applications/KiCad/KiCad.app/Contents/MacOS/`.

## How many projects have this problem?

These are the 100 KiCad projects with the most stars on GitHub, the boards that most people look at
and build on. On 24 December 2026, KiCad 10.0.3 checked a fresh clone of each one, on a computer
that had only KiCad's own libraries:

| In a fresh clone | Projects |
|---|---|
| a part doesn't come with KiCad: somebody drew or downloaded it | at least 94 |
| KiCad can't find a library | 61 |
| KiCad can't find a 3D model | 42 |
| **at least one of the two** | **67** |
| KiCad's own libraries don't have a part that the project takes from them | 39 |
| nothing is missing | 18 |
| a pin loses its net when the symbols are updated from KiCad's libraries | 45 |

One project can be in several rows. The part that is missing most often is KiCad's old symbol for a
USB-C connector, `USB_C_Receptacle_USB2.0`: 10 of the projects still use it.

What is missing adds up to 204 libraries, 217 3D models and 96 parts. `kt verify` reports every one
of them, and it doesn't need KiCad for that.

The boards still open, because KiCad keeps a copy of every placed part in the project. But without
its library a part is hard to change and hard to use again, and without its 3D model it is missing
in the 3D view and in the STEP file for the case.

How it was counted:

- The numbers are KiCad's own words, not those of kt: its ERC and DRC name the libraries and parts
  that they can't find, and its STEP export names the 3D models.
- The first row is the exception, because KiCad doesn't count that. kt did, on the next day. A part
  is in if neither its library nor the part itself has a name that KiCad 10 or 11 knows, so a copy
  of KiCad's own resistor isn't.
- The list joins two searches: everything that GitHub finds for "kicad", and every repository in
  which [Sourcegraph](https://sourcegraph.com/search) finds KiCad files. A repository is in if it
  has a schematic and a board with at least 20 parts, saved by KiCad 6 or newer.
- If a repository has several boards, the one with the largest file counts. Tests, examples,
  prototypes, panels and third-party code don't.
- Submodules were fetched too. A part that names no library isn't counted, and neither is a 3D model
  from KiCad's own folders, because KiCad doesn't have all of those that its footprints ask for.
- For the last row, a copy of each project got KiCad's current version of every symbol from its own
  libraries, as "Update Symbols from Library" does it. KiCad wrote the netlist before and after. A
  pin has lost its net if none of the pins that it was connected to is on its net any more.

<details>
<summary>The 100 projects, each at the version that was checked</summary>

[scottbez1/smartknob](https://github.com/scottbez1/smartknob/tree/4eb988399c3f),
[justcallmekoko/ESP32Marauder](https://github.com/justcallmekoko/ESP32Marauder/tree/5534e2385089),
[nasa-jpl/open-source-rover](https://github.com/nasa-jpl/open-source-rover/tree/725d5b7e10a9),
[greatscottgadgets/hackrf](https://github.com/greatscottgadgets/hackrf/tree/6166455ade26),
[joeycastillo/The-Open-Book](https://github.com/joeycastillo/The-Open-Book/tree/6bb483f92e58),
[hrvach/deskhop](https://github.com/hrvach/deskhop/tree/7c1e7b217184),
[foostan/crkbd](https://github.com/foostan/crkbd/tree/1747b2623b01),
[gusmanb/logicanalyzer](https://github.com/gusmanb/logicanalyzer/tree/4e88df784e48),
[byrantech/laptop](https://github.com/byrantech/laptop/tree/007e853d2f83),
[StuckAtPrototype/Racer](https://github.com/StuckAtPrototype/Racer/tree/846dd3e61d09),
[opulo-inc/lumenpnp](https://github.com/opulo-inc/lumenpnp/tree/64cf68d5b798),
[google/mozc-devices](https://github.com/google/mozc-devices/tree/1e93c1bc9940),
[Modos-Labs/Glider](https://github.com/Modos-Labs/Glider/tree/ed94ef7fd95a),
[sanni/cartreader](https://github.com/sanni/cartreader/tree/060d8ae0bf4b),
[josefadamcik/SofleKeyboard](https://github.com/josefadamcik/SofleKeyboard/tree/fb294f7c58d0),
[torvalds/GuitarPedal](https://github.com/torvalds/GuitarPedal/tree/1d2d4f02f6e2),
[Circuit-Digest/ESP-Drone](https://github.com/Circuit-Digest/ESP-Drone/tree/ffe853164e95),
[rbaron/b-parasite](https://github.com/rbaron/b-parasite/tree/bf15ebdea045),
[dotnet/iot](https://github.com/dotnet/iot/tree/82776e917706),
[RemiFM/USB-LiDAR-VL53L9](https://github.com/RemiFM/USB-LiDAR-VL53L9/tree/ba859fc25327),
[kata0510/Lily58](https://github.com/kata0510/Lily58/tree/58c649797c18),
[0x23/MicroManipulatorStepper](https://github.com/0x23/MicroManipulatorStepper/tree/552f7736624c),
[GlasgowEmbedded/glasgow](https://github.com/GlasgowEmbedded/glasgow/tree/dea426cd629d),
[davidphilipbarr/Sweep](https://github.com/davidphilipbarr/Sweep/tree/8ba72a256d62),
[joeycastillo/Sensor-Watch](https://github.com/joeycastillo/Sensor-Watch/tree/a7b35c89e1a5),
[GEIGEIGEIST/TOTEM](https://github.com/GEIGEIGEIST/TOTEM/tree/410e566dd474),
[TalismanDesign/PocketMage_PDA](https://github.com/TalismanDesign/PocketMage_PDA/tree/b8d77d67e22d),
[stack-chan/stack-chan](https://github.com/stack-chan/stack-chan/tree/c9479bd18748),
[Nicholas-L-Johnson/flip-card](https://github.com/Nicholas-L-Johnson/flip-card/tree/9ca78ca53337),
[pascallanger/DIY-Multiprotocol-TX-Module](https://github.com/pascallanger/DIY-Multiprotocol-TX-Module/tree/44c80666be0e),
[joric/nrfmicro](https://github.com/joric/nrfmicro/tree/5ac390d9d133),
[jfedor2/hid-remapper](https://github.com/jfedor2/hid-remapper/tree/ccc5e06ff14c),
[AxxAxx/AxxSolder](https://github.com/AxxAxx/AxxSolder/tree/8f350aee5461),
[jankae/LibreVNA](https://github.com/jankae/LibreVNA/tree/b282c4cd4013),
[fossasia/pslab-hardware](https://github.com/fossasia/pslab-hardware/tree/c9d668747cf6),
[joe-scotto/scottokeebs](https://github.com/joe-scotto/scottokeebs/tree/49c7102752b0),
[asimovinc/asimov-1](https://github.com/asimovinc/asimov-1/tree/844a6e625fb8),
[fossasia/badgemagic-hardware](https://github.com/fossasia/badgemagic-hardware/tree/a7e86f878953),
[Wren6991/PicoDVI](https://github.com/Wren6991/PicoDVI/tree/dccd738bfa9a),
[usbarmory/usbarmory](https://github.com/usbarmory/usbarmory/tree/aea8b3cf06d7),
[solosky/pixl.js](https://github.com/solosky/pixl.js/tree/5521e315b62a),
[skuep/AIOC](https://github.com/skuep/AIOC/tree/159895aac4c4),
[system76/launch](https://github.com/system76/launch/tree/04dc963adad4),
[mjbots/moteus](https://github.com/mjbots/moteus/tree/5d9c6693123a),
[SPIRIT-org/SPIRIT](https://github.com/SPIRIT-org/SPIRIT/tree/aeac66a3f5d3),
[skot/bitaxe](https://github.com/skot/bitaxe/tree/942bbd97aab0),
[EEVengers/ThunderScope](https://github.com/EEVengers/ThunderScope/tree/cbcece0018b1),
[jamro/tiny-engineer](https://github.com/jamro/tiny-engineer/tree/a007388a8579),
[ataradov/usb-sniffer](https://github.com/ataradov/usb-sniffer/tree/6506e75a18cf),
[Mentra-Community/OpenSourceSmartGlasses](https://github.com/Mentra-Community/OpenSourceSmartGlasses/tree/5ab7f5a6680d),
[maxritter/diy-thermocam](https://github.com/maxritter/diy-thermocam/tree/76ceddb49958),
[fossasia/pslab-mini-hardware](https://github.com/fossasia/pslab-mini-hardware/tree/127ffab52e07),
[DraftShift/StealthChanger](https://github.com/DraftShift/StealthChanger/tree/2bbd25f99a24),
[GEIGEIGEIST/KLOR](https://github.com/GEIGEIGEIST/KLOR/tree/e2f9c2cde520),
[tompi/cheapino](https://github.com/tompi/cheapino/tree/e4bc9a9757a9),
[Polprzewodnikowy/SummerCart64](https://github.com/Polprzewodnikowy/SummerCart64/tree/a1e7996d2cbe),
[Chestnut-Robotics/aero-hand-open](https://github.com/Chestnut-Robotics/aero-hand-open/tree/7bb2f23485a7),
[stuartpittaway/diyBMSv4](https://github.com/stuartpittaway/diyBMSv4/tree/7cfd12425bcd),
[creapunk/CLN-ClosedLoopNemaDriver](https://github.com/creapunk/CLN-ClosedLoopNemaDriver/tree/2fbd6580de62),
[hackclub/sprig](https://github.com/hackclub/sprig/tree/d413edb3c903),
[lhndo/LH-Stinger](https://github.com/lhndo/LH-Stinger/tree/4fb1e2eb917b),
[schlae/cm5-reveng](https://github.com/schlae/cm5-reveng/tree/7fe61ca84dcf),
[W0rthlessS0ul/nRF24_jammer](https://github.com/W0rthlessS0ul/nRF24_jammer/tree/7ee64acf22c9),
[willem-pennings/balancing-cube](https://github.com/willem-pennings/balancing-cube/tree/f8ec0758860f),
[o7-machinehum/phantomdrive](https://github.com/o7-machinehum/phantomdrive/tree/9c92b0cee1a0),
[VoronDesign/Voron-Hardware](https://github.com/VoronDesign/Voron-Hardware/tree/5e5fca576138),
[hoglet67/RGBtoHDMI](https://github.com/hoglet67/RGBtoHDMI/tree/3c3151783ca7),
[tenderlove/initial-v](https://github.com/tenderlove/initial-v/tree/00ef0ed87dcc),
[fossasia/magic-epaper-hardware](https://github.com/fossasia/magic-epaper-hardware/tree/efa2c0f34614),
[controlpaths/hackbat](https://github.com/controlpaths/hackbat/tree/816d0acb7881),
[JesusFreke/lalboard](https://github.com/JesusFreke/lalboard/tree/eddf521062c8),
[tzarc/keyboards](https://github.com/tzarc/keyboards/tree/21dd586153f7),
[shorepine/tulipcc](https://github.com/shorepine/tulipcc/tree/5456a27d43f4),
[ElectronicCats/CatSniffer](https://github.com/ElectronicCats/CatSniffer/tree/f7af615e3b0c),
[shanteacontrols/OpenDeck](https://github.com/shanteacontrols/OpenDeck/tree/4708651d53f7),
[scottbez1/FaderBuddy](https://github.com/scottbez1/FaderBuddy/tree/531ae6a6f40e),
[jyjblrd/Core-R-Theta-4-Axis-Printer](https://github.com/jyjblrd/Core-R-Theta-4-Axis-Printer/tree/107e2c18c548),
[Architeuthis-Flux/Jumperless](https://github.com/Architeuthis-Flux/Jumperless/tree/d6a272254bd9),
[hackclub/OnBoard](https://github.com/hackclub/OnBoard/tree/4d3caeeabe21),
[cheyao/icepi-zero](https://github.com/cheyao/icepi-zero/tree/c40cd7db8f5d),
[beekeeb/piantor](https://github.com/beekeeb/piantor/tree/cd847afb4f9a),
[Redherring32/OpenTendo](https://github.com/Redherring32/OpenTendo/tree/3bd0b0be5c9e),
[waywardgeek/infnoise](https://github.com/waywardgeek/infnoise/tree/95c5e54dd722),
[VanceVagell/kv4p-ht](https://github.com/VanceVagell/kv4p-ht/tree/88896fe00810),
[dmcke5/Hapticpad](https://github.com/dmcke5/Hapticpad/tree/739746450546),
[tjhorner/upsy-desky](https://github.com/tjhorner/upsy-desky/tree/c64216b91ca8),
[xjtuecho/EBAZ4205](https://github.com/xjtuecho/EBAZ4205/tree/f67da36bb45d),
[gcormier/megadesk](https://github.com/gcormier/megadesk/tree/7498ff71d791),
[soulscircuit/pilet](https://github.com/soulscircuit/pilet/tree/5ab5baea43de),
[brickbots/HandiPi](https://github.com/brickbots/HandiPi/tree/9cb9c32a1406),
[polpo/picogus](https://github.com/polpo/picogus/tree/205460c44e81),
[alvarop/usb_c_cable_tester](https://github.com/alvarop/usb_c_cable_tester/tree/8575dd5249b0),
[loopj/short-stack](https://github.com/loopj/short-stack/tree/2a468f0519c0),
[esphome/home-assistant-voice-pe](https://github.com/esphome/home-assistant-voice-pe/tree/19412c968f5f),
[tanaes/whopping_Voron_mods](https://github.com/tanaes/whopping_Voron_mods/tree/62268ed81787),
[Arrow-air/project-quiver](https://github.com/Arrow-air/project-quiver/tree/5d94e3dbd46e),
[MaltWhiskey/Mega-Cube](https://github.com/MaltWhiskey/Mega-Cube/tree/6974a34e84a9),
[ErichStyger/mcuoneclipse](https://github.com/ErichStyger/mcuoneclipse/tree/d431f5a88231),
[Hanqaqa/Easyduino](https://github.com/Hanqaqa/Easyduino/tree/53b14b66d64f),
[diepala/cantor](https://github.com/diepala/cantor/tree/13f8bc03bb8a).

</details>

## When `seal` refuses

A refusal changes nothing, exits with code 2, and says what to do next. `seal` stops when:

- the sheet isn't one that the project opens first;
- KiCad can't read a sheet of the project, or it lies outside the project's folder;
- KiCad has the project open, or another one in the same folder;
- two projects share a folder, and one would get another version of a part that both use, or kt can't
  read one of them;
- a project only opens the sheets of another one, as for a second layout. Name that other project, or
  better give each its own folder;
- two libraries define a used part differently and the project uses both. Other 3D models alone don't
  count;
- two libraries have names that differ only in upper and lower case, which most disks can't store
  side by side;
- a symbol library's name has a character like `/` in it, which the name of a file can't have;
- symbols in different file formats would change meaning in one library;
- a symbol uses a KiCad 11 pin map, which kt doesn't support yet;
- a file it would change is a link, wasn't created by kt, or is registered under a second name;
- the library of a used part is only switched off in KiCad.

The preview and the real run both list every part that is removed from, or replaced in, the
project's own copies. After a real run `seal` verifies the project. If something is left that it
can't fix, it lists it and exits with 1.

## How kt changes files

Every command that writes plans the complete change first. A plan

- stays inside the project or the vault, and never writes or deletes through a link;
- refuses a part name that could mean two different parts, and sheets outside the project;
- looks for KiCad's lock files beside everything it will change, and beside the sheets of every
  project in the folder;
- keeps a second kt out of the project or vault until it is done;
- remembers every file it read or will change, and stops if one has changed meanwhile;
- writes each new file completely and to the disk before it takes the place of the old one;
- puts everything back after an error or Ctrl-C;
- works in an order that lets you run `kt seal` again if a power cut stopped it halfway;
- keeps the old version beside every file it changes: `board.kicad_sch.bak`, then
  `board.kicad_sch.1.bak`, and so on.

An ignore rule for `*.bak` keeps these copies out of Git. Delete them once you are happy with the
result; kt never reads them.

Close the project in KiCad before you run a command that writes, and any other project in the same
folder too, because both use the same library tables. kt looks for the lock files it knows, but they
can't catch every case. If KiCad crashed and left one behind, kt goes on, as KiCad does: no KiCad
may run, and the lock has to be yours, a week old, or in Git because somebody committed it.

### Undo a seal

With Git it is easiest: commit before the seal, and commit the seal by itself. `git revert` takes
that commit back, also the files that were new in it.

Without Git, close the project in KiCad, give each `.bak` file that the seal made its old name back,
and delete what was new: the folder `library/terrarium/`, and a library table if the project had
none before. If the folder was there already, because you had plucked or sealed something, keep it.
What this seal added to it does no harm.

## Design rules that name a library

Custom design rules and component classes can name a footprint library, as in
`A.memberOfFootprint('Parts:R_0603')`. Such a rule applies to nothing once the library has a new name,
and KiCad doesn't say so. So `seal` writes the new name into the rule. It also corrects one that you
add later with the old name. Run DRC again afterwards.

Component classes are in the project file, which kt never changes. If one of them has the old name,
`seal` stops and says what to write.

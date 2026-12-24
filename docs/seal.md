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

Symbols and footprints are small: in 41 public projects they took about 20 kB, and 1 MB at most.
3D models take more, because a STEP file can have several megabytes.

The preview names the KiCad version and the file each part comes from. A library that lies in the
project but isn't in a library table is registered where it is. A 3D model that can't be found is
listed and left alone.

## Parts that no library here has

KiCad renames and removes parts in its own libraries, and a library can lie on a computer that you
don't have any more. KiCad still opens the project, because every sheet has a complete copy of the
symbols on it, and the board one of every footprint. It draws and makes the design from these
copies. So if no library here has a part, `seal` takes it from there:

- A symbol gets the name back that it had in the library. If somebody edited it on some parts, the
  version that most parts have is taken. Versions with different pins are refused, because the next
  update from the library could leave a wire without its pin.
- A footprint becomes what a library would have: on the front, not turned, without nets, with
  `REF**` as its reference, and without the fields that came from the schematic. If placements
  differ, the version that most of them have is taken. The pads decide first.
- If you keep the library in the project yourself, it gets the parts that it lacks. The rest of it
  stays as it is.

The sheets and the board only get the new library names, as always. The preview and the real run
name the parts that came from there. If KiCad then says that one of them doesn't match the copy in
the library, that placement was different from the others before, too.

`seal` still stops, and says what you can do, when

- a footprint is assigned in the schematic, but isn't on the board. The schematic only has its name;
- the library is switched off in KiCad. Then it is here, and one click brings it back;
- the board was last saved before KiCad 6, or by KiCad 11, whose footprints kt can't take from a
  board yet;
- a footprint has something in it that kt can't turn back, such as a dimension.

## New names for the copies

KiCad knows a library by its nickname, and a project's library hides one with the same nickname on
your computer. If the copy of your `Sensors` library were called `Sensors` too, you would only see
the few parts in it that this project uses, and you couldn't add another sensor. So the copy gets a
name of its own:

```text
Sensors:SHT41                 your library with all its parts, on your computer
Terrarium__Sensors:SHT41      the project's copy with the parts it uses
```

The new name goes into the schematics, onto the board, and into custom design rules that name the
library. The copied symbols ask for the copied footprints, so a part that somebody places again
still has its footprint. `seal` stops if a pattern such as `'Sens*'` would no longer cover the same
footprints. It also stops if a component class names the library, because it never changes the
project file, and says what to write there instead.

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
- **The copies in the schematics and on the board** are enough to open the project anywhere. But
  nobody can choose such a part again, edit it in a library, or update it.

## What `verify` checks

That a nickname is in a library table isn't enough. A library that the project doesn't bring along
has to be one of KiCad's own, and every part you use from it has to be on the official list. For
all others:

- KiCad accepts the library table, and the entry is enabled, unique, and of a kind kt can read;
- its path starts at `${KIPRJMOD}`, stays inside the project, and is spelled exactly like the
  file, so it also works on Linux;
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
- every 3D model that isn't KiCad's own is embedded with its data, or is a file in the project
  with a `${KIPRJMOD}` path.

KiCad's own 3D models are a normal part of its installation, so kt leaves them there. They are on
the list too, so a model of yours in KiCad's folder isn't taken for one of them. Nearly half of
KiCad's footprints name a model that doesn't exist yet, and old boards name models that newer
versions no longer have. kt knows these names and accepts them. If you put such a file into KiCad's
folder yourself, `verify` says so on your computer, because others don't have it.

`seal` doesn't copy SPICE models and drawing sheets. If one lies outside the project, `verify`
warns, but still passes.

`audit` asks another question: does the design fit together? It looks for symbols without a
footprint, footprints and models that can't be found, sheets that the project doesn't use, and
[symbols, footprints and datasheets](datasheets.md) that don't match. In a sealed project it also
warns when a symbol asks for a footprint that others don't have. `seal` only copies footprints that
the design uses, so this happens if you gave the part another one. It matters only when somebody
places this symbol again. Only errors make `audit` fail; warnings don't.

## How many projects have this problem?

In December 2026, `kt verify` 0.3.0 read 150 public KiCad projects from GitHub:

| On another computer | Projects |
|---|---|
| KiCad can't find a library | 70 |
| KiCad can't find a 3D model | 51 |
| **at least one of the two** | **82** |
| KiCad's own libraries don't have a part that the project takes from them | 37 |
| nothing is missing | 51 |

One project can be in several rows. The projects have 136 different owners, between 7 and 1,122
parts, and files from KiCad 6 to 11. Forks, templates and examples were left out. The projects were
picked to cover all of these versions and sizes, so this isn't a survey, and the share among all
KiCad projects can be different. For the first two rows, 60 of kt's messages were compared with the
files, and all of them were right.

## When `seal` refuses

A refusal changes nothing, exits with code 2, and says what to do next. `seal` stops when:

- the sheet isn't the project's only root sheet, or two projects share a folder;
- two libraries define a used part differently and the project uses both;
- two libraries have names that differ only in upper and lower case, which most disks can't store
  side by side;
- a library's name has a character like `/` in it, which the name of a file can't have;
- symbols in different file formats would change meaning in one library;
- a symbol uses a KiCad 11 pin map, which kt doesn't support yet;
- a file it would change is a link, wasn't created by kt, or is registered under a second name;
- a definition or footprint is missing, and the project
  [has no copy that would do](#parts-that-no-library-here-has). The message says whether its library
  isn't registered, can't be found, or doesn't contain it.

The preview and the real run both list every part that is removed from, or replaced in, the
project's own copies. After a real run `seal` verifies the project. If something is left that it
can't fix, it lists it and exits with 1.

## How kt changes files

Every command that writes plans the complete change first. A plan

- stays inside the project or the vault, and never writes or deletes through a link;
- refuses a part name that could mean two different parts, and sheets outside the project;
- looks for KiCad's lock files beside everything it will change;
- keeps a second kt out of the project or vault until it is done;
- remembers every file it read or will change, and stops if one has changed meanwhile;
- writes each new file completely and to the disk before it takes the place of the old one;
- puts everything back after an error or Ctrl-C;
- works in an order that lets you run `kt seal` again if a power cut stopped it halfway;
- keeps the old version beside every file it changes: `board.kicad_sch.bak`, then
  `board.kicad_sch.1.bak`, and so on.

An ignore rule for `*.bak` keeps these copies out of Git. Delete them once you are happy with the
result; kt never reads them.

Close the project in KiCad before you run a command that writes. kt looks for the lock files it
knows, but they can't catch every case.

### Undo a seal

Close the project in KiCad, give each `.bak` file that the seal made its old name back, and delete
what was new: the folder `library/terrarium/`, and a library table if the project had none before.
In a Git repository it is easier to commit before the seal and to go back to that commit.

## Projects sealed by an older version

Close KiCad, commit or copy the project folder, and look at the change first:

```bash
kt seal /path/to/board.kicad_sch --dry-run
kt seal /path/to/board.kicad_sch
kt verify /path/to/board.kicad_sch
```

Older versions gave a copy the name of its original. Only entries whose description says that
Terrarium manages them are renamed, together with every place that uses them. The old files stay
as `.bak`. Then open the project, and look whether its symbols are all there and whether you can
find a part again in a library of yours that was hidden before.

Custom design rules and component classes can name a footprint library, as in
`A.memberOfFootprint('Parts:R_0603')`. kt 0.2.0 renamed the library and not the rule, which then
applied to nothing, and KiCad doesn't say so. `seal` now writes the new name into such a rule, so
run DRC again afterwards. Component classes are in the project file, which kt never changes. If one
of them still has the old name, `seal` stops and says what to write.

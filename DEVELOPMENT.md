# Developing kicad-terrarium

This page says how kt is built and why. [CONTRIBUTING.md](CONTRIBUTING.md) has the first steps.

One rule comes before all others: kt does what can be known from the files, and leaves the rest to
an engineer. It copies a symbol, because there is only one right result. It doesn't pick the package
of an inductor, and it never says that a part is correct.

## Checks before a merge

```bash
.venv/bin/ruff check src tests tools
.venv/bin/ruff format --check src tests tools
.venv/bin/mypy src
.venv/bin/pytest --cov --cov-fail-under=75
.venv/bin/python -m build
.venv/bin/twine check dist/*
```

CI runs them on Linux, with Python 3.10, 3.12 and 3.14, and on a Mac. It also runs the tests on
Windows, and those that need KiCad in KiCad's own container. If you use
[pre-commit](https://pre-commit.com), `pre-commit install` runs both ruff steps before every commit.

- Tests use small real files, not mocks. A file that KiCad can't load stands next to one that it
  can, and a wrong part next to the closest right one, for which kt must stay silent.
- A test for a refusal also checks that every file is still the same, byte for byte.
- `tests/conftest.py` gives every run an empty home folder and an empty KiCad profile. Its
  `workspace` fixture builds a project beside the libraries of a computer.
- The tests write files without naming an encoding, so on Windows they need `PYTHONUTF8=1`. kt
  itself names it everywhere.
- The code has no comments. A docstring says what something does, and this page says why.

`tests/test_kicad_cli.py` seals small projects and lets KiCad judge them, and
`tests/test_kicad_footprints.py` checks the limits for footprints with KiCad's own. Where KiCad
isn't installed they are skipped. `KT_TEST_KICAD` names the version that has to be there, so that a
CI job can't pass by skipping.

- To use a KiCad that isn't installed, such as a release candidate on a mounted disk image, put its
  `kicad-cli` first in `PATH` and set `KT_TEST_KICAD` to what `kicad-cli version` prints.
- `kicad-cli` saves its settings on every start, even for `version`. Set `KICAD_CONFIG_HOME` to an
  empty folder before you run it by hand. It exits with 0 when a library is missing, so read its
  JSON reports.
- `tests/fixtures/kicad11` holds projects saved by KiCad 11.0.0-rc1, so the new formats are tested
  without KiCad too. Save them again with the final release.
- KiCad 11 wraps each footprint file in `kicad_footprint_lib`, which holds the version. Its design
  check also reports `lib_footprint_mismatch` for some footprints that KiCad 10 accepts, in projects
  that kt never touched as well.

## How the code is divided

`cli.py` puts the commands together. `commands/` talks to people, `server.py` to agents over MCP,
and `core/` does the work. `core/` never prints or asks, and knows nothing of Typer, Rich or curses.
`core.report` turns every result into plain data, so `--json` and the MCP tools give the same
answers.

| Job in `core/` | Modules |
|---|---|
| Read and edit KiCad's files | `sexpr`, `measures`, `formats`, `grammar`, `extract`, `definitions`, `discover`, `footprints`, `repoint` |
| Find projects, sheets and libraries | `project`, `models`, `library`, `tables`, `naming`, `kicad`, `resolve`, `portable`, `model_files`, `scan` |
| Know KiCad's own parts | `stock`, `fingerprints`, `installed`, `known_parts` |
| Check a project | `verify`, `audit`, `parts`, `unplaced`, `matching`, `contacts`, `pads`, `overlay`, `pin_names`, `pin_orders`, `diodes`, `datasheets`, `worklist` |
| Check its connections | `connections`, `net_names`, `part_values`, `data_lines`, `polarity`, `start_up`, `marks` |
| Show the circuit and the results | `netlist`, `circuit`, `parity`, `report` |
| Seal | `kinds`, `sources`, `managed`, `neighbours`, `seal_symbols`, `seal_footprints`, `seal_models`, `recover`, `downloads`, `placement` |
| Copy single parts | `companions`, `browse` |
| Change files | `io`, `locks`, `workflows`, `config`, `sizing` |
| Draw in the terminal | `page`, `strokes`, `pen`, `picture`, `fern`, `sketch` and the modules named after it |

The first line of each module says what it is for.

The MCP tools only read. An agent changes files with the `kt` command in its terminal or with its
own editor, and the server's instructions lead it from one step to the next. A tool that writes
would need an approval that names the exact project, and would have to check every input again
before the write. Otherwise a plan that was approved for one project could run on another.

## Reading KiCad's files

`core.sexpr` reads a file into a small tree in which every node and value knows its exact place in
the text, and kt changes only these places. It never writes a file back from the tree, because
sooner or later a serializer drops something that it doesn't know.

- Reading must not depend on indentation, line endings or quotes.
- What kt doesn't know stays as it is, byte for byte.
- A symbol or a footprint is copied as it is written. There are two exceptions: the symbol's
  `Footprint` field, if the footprint is copied too, and a part that is taken from a sheet or the
  board, where kt undoes what KiCad changed when the part was placed.
- A damaged file is an error with a reason, never a best guess.
- Don't search a file's text for something that the tree can answer.

Large boards decide how fast kt feels:

- The tree leaves out the forms named in `UNREAD`, which make up half of a large board. If you need
  one, take it off the list, or read a single part with `everything=True`. A test fails if you
  forget.
- `outline` reads a pin or a property as one node with nothing in it. That is enough to check a
  library, and it takes a quarter of the time and a fifth of the memory.
- The garbage collector is paused while a file is read. Recent trees are kept up to a total size,
  and in any case the largest one, which is usually the board.

### What KiCad accepts

kt judges a file as KiCad does. These rules come from KiCad's source:

- One file that KiCad can't read makes it drop the whole `.pretty` or unpacked symbol folder, so
  `verify` reads all of them. KiCad doesn't look into the folders below, but it does read hidden
  files, such as the `._` files that macOS leaves on some disks.
- KiCad draws and connects a placed symbol by its copy in the same sheet. It finds the copy by the
  exact text of `lib_name`, or else of `lib_id`. Without a copy the part loses its pins.
- One form or value that KiCad doesn't expect is enough, and it doesn't open the sheet, the board or
  the library at all. Its own editors never write such a file, but scripts and AI agents do.
- A symbol library starts with its version, and KiCad doesn't load a file that is newer than itself.
  A version such as `2.02412e+07`, which some converters write, is version 2.
- Library tables are stricter than every other file: no comments, no text before the first bracket,
  no space before a value's closing bracket. The last row with a nickname wins, even when it is
  switched off, and a project's row hides the global one in either case.
- KiCad stops where the first form ends, and never sees what comes after it.
- KiCad 9 writes `filter_ratio` in teardrop settings without its opening bracket, so `core.sexpr`
  allows that one word.

`core.grammar` has the forms and values that KiCad 10 and 11 accept, together in one table, and
`core.formats` says in which line of a file the first mistake is. A mistake in the table turns a
good file into a false error, so anything that isn't checked is written as `...` there, such as
embedded files, padstacks and tables. When a new KiCad adds a form, add it from KiCad's parser. Then
prove the table in three ways:

- Every library that comes with KiCad and many real projects are accepted.
- `tests/test_kicad_cli.py` gives the good and the bad files from `tests/test_formats.py` to KiCad
  itself, which has to agree about each one.
- Change one word or form at random in a few thousand real files, and compare kt with
  `kicad-cli sch|pcb|sym|fp upgrade --force`. kt may miss a mistake, but it may never refuse a file
  that KiCad opens.

Reading every value takes twice as long. So kt looks at KiCad's own libraries only quickly, and on a
board it reads the coordinates, layers and nets only if a quick search finds one that looks wrong.
Whatever a command copies out of a library or takes from a board is checked completely, so kt never
makes a library that KiCad can't read.

A library file has one version, and KiCad reads some content differently from one version to the
next. `core.formats` lists these boundaries, so ask it before a symbol moves into a file of another
version. Two symbols with the same text differ if their versions give it another meaning. Read
KiCad's parser and add its rules before you raise `NEWEST_KNOWN_VERSION`. One boundary is easy to
miss: before 20230122 KiCad swapped the ends of arcs over 180 degrees.

## Finding libraries and models

`core.kicad` picks one KiCad version for a command and takes its settings, its libraries and its
path variables together. `core.resolve` reads the library tables. Both follow KiCad's source:

- The version is the one that last saved the root sheet, if it has settings here. Otherwise it is
  the newest release that has library tables.
- The project's text variables come first, then the environment, then `kicad_common.json`, then the
  default.
- `KICADn_SYMBOL_DIR` and its like of any older version, and `KISYS3DMOD`, mean the folder of the
  current version.
- Libraries of the Plugin and Content Manager are ordinary rows below `KICADn_3RD_PARTY`. Its
  default is in the user's documents folder, and no settings file has it.
- A row of the type `Table` leads to another table. What such a row of the project leads to belongs
  to the project too.
- Any folder that a table names is one library, and so is a `.kicad_symdir`. Every other folder of a
  vault is a group of libraries.
- If the project's row is broken or switched off, KiCad doesn't use a global library with the same
  name, so kt doesn't either. `ResolutionResult.problems` has the reason, and an error message has
  to include it.

**On other computers** only the project's folder and its own text variables are known.
`KicadSetup.expand` says where a path leads here, and `portable.ProjectFiles` where it leads
elsewhere. The path of a library has to start at the project's folder, because KiCad looks up a
relative one from the folder that it was started in. For a 3D model KiCad does more: it reads `\` as
`/` on every system, fills in the variables, and then tries the project's folder, the folder of the
footprint's library, and the folder of its own models. KiCad 7 wrote some of these paths as
`:NAME:path`. KiCad still follows them to every variable in its settings. Others don't have those,
so what `verify` says about a path only counts the folder of the running version:
`:KICAD7_3DMODEL_DIR:` leads nowhere in a new KiCad 10, although `${KICAD7_3DMODEL_DIR}` does work.

**A library that no table mentions.** If the project's folder has exactly one with the right name,
`seal` adds the row, and `verify` and `audit` say where it is instead of calling it missing. If
there are several, kt doesn't guess.

**Which project.** `find_root` takes a folder with one project. For any other folder it says what is
there and what to name. It never looks below the home folder, because macOS would ask for permission
to read the documents, the downloads and the desktop. Commands that write need the root sheet next
to its `.kicad_pro` (`require_own_root`), because with anything less the rest of the project's parts
would count as unused. A project can use files beside its folder, such as a sheet that two keyboards
share. If they are in the same Git repository (`repository_of`), whoever clones it has them, so
everything that only reads follows them, and `verify` says that the folder alone isn't enough. `seal`
copies parts from there like from any other folder, and refuses such a sheet, because it could change
another project.

**Several top-level sheets.** Since KiCad 10 a project can open several, listed in its `.kicad_pro`
with a name and an identifier each. `read_sheet_tree` always follows all of them, whichever one it
gets. KiCad opens the sheet named after the project in place of one that is gone. Otherwise kt
leaves a listed sheet that is gone out, and only mentions it (`SheetTree.gone`): most often its
author has deleted it, and only the list still has it. A missing sub-sheet is an error, because
KiCad shows its frame on the sheet above. `seal` goes on without either. It throws no copy away that
such a sheet may use, and no row of a library, also if it is a sheet of another project in the
folder. For a missing sub-sheet it also gives no copy another version. `kicad-cli` takes only one.
So for the netlist kt writes one more sheet above them into its temporary copy, as KiCad has it in
memory, and puts its identifier before the paths of all parts. The nets then have the same names as
on the board, with the sheet's name from the project file.

**Projects that share a folder** share the library tables and kt's copies, so `seal` reads what the
others use (`core.neighbours`). A library also stays in the table while one of them names one of its
footprints without a library, because it would be gone there. `seal` stops while KiCad has one of
them open, or if it can't read a project file, because that one may list sheets whose parts would be
deleted. Two projects can even open the same sheet. A sheet belongs to the project that is named
after it, or else to the first that opens it, and `root_sheet_of` looks for one that only this
project opens. If there is none, as for a second layout of the same schematic, kt names the other
project and stops. The board of the second one keeps its names when the first is sealed. macOS
leaves `._board.kicad_pro` beside a file on some disks; `project_files` leaves those out.

**Windows.** A project that kt seals on Windows has the same bytes as on a Mac.

- What kt writes into a file, or prints about a place in the project, has forward slashes
  (`as_posix()`).
- `Path` recognises a drive letter only on Windows, so `PureWindowsPath` has to answer whether a
  path leads out of the project.
- `Path` ignores upper and lower case there. To check a spelling, compare text.
- OneDrive moves the folder `Documents`, where KiCad keeps the libraries from its Plugin and Content
  Manager. So kt asks Windows for it.
- Windows doesn't replace a file that another program has open. A virus scanner is through with it in
  a moment, so kt tries again for about a second. It does the same when it reads a file that another
  kt is just replacing.
- Python for Windows has no `curses`. `browse` opens with the package `windows-curses`, but nobody
  has looked at it in a real Windows terminal, so kt doesn't depend on that package yet.

Settings of Flatpak and Snap are found, but nobody has tried kt with either.

## What `seal` does

- A library `Sensors` from outside becomes `Terrarium__Sensors`, in
  `library/terrarium/Sensors.kicad_sym` and `library/terrarium/footprints/Sensors.pretty`. The name
  `Sensors` stays free, so people can still place other parts from the original.
- What stands before the two underscores is up to the project. The first command that copies a part
  into it asks for that, if somebody is at the terminal, or takes `--name` (`commands/question.py`).
  The rows that kt has made in the library tables say what it is (`own_prefix` in
  `core/managed.py`), so there is no other file that could get lost. If the tables are lost, or a
  seal was cut off before it wrote them, the files say it that name the copies. The copies
  themselves come first, because the sheets and the board can have parts of another project, with
  its name. One only counts if its library is in the folder of the copies, and if it isn't the
  user's. Everything that asks whether a library is a copy goes through `KicadSetup.prefix`. A name
  can only have letters, digits, `-` and `_`: an apostrophe would end it in a design rule, and KiCad
  then skips all rules without a word. As long as a project has no name, a refusal that has a new
  name in it also says which `--name` that needs. The folder is always `library/terrarium`, because
  `seal` has to know its own files there even without a table. There is no way to rename the copies
  later. It would change every sheet, the board, the rules and both tables again, for a word.
- A seal copies parts as they are, and whoever gets the project builds on them. So `seal` audits the
  design first, and asks if there is an error (`mistakes_to_seal` in `core/audit.py`). Enter stops,
  because the mistake is easier to correct before there are copies of it. It never refuses: `audit`
  can be wrong, and a script has nobody to ask. What the seal repairs or says itself doesn't count
  (`_LEFT_TO_SEAL`), and without anything to copy there is no audit, because it takes longer than the
  plan. The plan comes before the question, so a project that can't be sealed asks nothing.
- Each library has one copy, with only the parts in use and the symbols that they extend, parents
  first.
- Only the links to these parts change: `lib_id` and the symbols' copies in the sheets, the
  `Footprint` fields, and the links on the board. KiCad compares the default footprint of a symbol
  with its library too, so it changes in both places, and only if the project has that footprint
  afterwards. If a symbol asks for a library that is nowhere, the only used footprint of that name is
  meant. A library that an earlier seal has copied isn't nowhere, although no table has it any more,
  and neither is KiCad's. Otherwise a second seal would change what the first one wrote
  (`FootprintSeal.is_nowhere`). If two projects in a folder share the symbol, it keeps what the first
  one gave it.
- The project's own libraries stay as they are. A part comes from the library that the project asks
  for.
- A part that is nowhere, or whose parent is, keeps its name (`LeftPart`), and so does a footprint
  that kt can't take from the board. Without it, its library can need other parts. So `plan_seal`
  makes the plan again until it finds no more of them. One such part used to stop the whole project.
- If two sources disagree about a part with the same name, the plan fails. If all placements have
  moved to one of them, the copy is replaced, and the result says so. Footprints that only differ in
  their 3D models are one part. The library's version counts then, as long as its models are here.
- A copy that already holds the right parts isn't touched. If something that isn't kt's has a name
  or a place that kt needs, the plan fails.
- kt writes to the folders that are there, in the spelling that they have. A Mac finds `Library` as
  `library`, but on Linux the files would go to a second folder. For the same reason kt refuses two
  libraries whose names differ only in case.
- A copy is hidden in KiCad's chooser only if the original is KiCad's. The copy of a user's library
  is the only one that others have, so they have to find it.
- Design rules that name a library follow it. If a pattern would then cover other footprints, the
  plan fails, because the board would pass a check that its designer wanted to fail. Component
  classes can name footprints too, but they are in the project file, which kt never writes. There
  the plan fails as well. A footprint that had no library until now is only known by its name in such
  a rule (`NewNames` in `core/repoint.py`).
- A dollar sign in a library's name becomes `_` in the name of its file (`named_after`), because KiCad
  takes it for a variable. The library itself keeps its name.
- What is only on the board, without a library, gets one called `Board`. If one of the user's
  libraries has that name already, it is `Board_2`, so the wrong footprint never comes along.
- In a rule, a net or a group can have the same text as a library. So only the places change where
  KiCad compares with a footprint's name: the property `Library_Link`, `memberOfFootprint`, and the
  functions for courtyards if their text has a colon (`pcbexpr_functions.cpp`).
- KiCad 11 looks up a pin map by the footprint's `Library:Name`. Under a new name it would connect
  the pins by their numbers without a word, so `seal` refuses such a project. `audit` says that it
  can't compare these parts.

`core.sources` makes these decisions for symbols and footprints alike. `SourceCase` names every
situation that a library can be in. A new situation belongs there, not into a branch somewhere else.

**3D models.** KiCad's own stay outside at both levels, because everybody who has KiCad can have
them. The others are copied, with a digest of the content in the name, so a copy never changes. A
path that works for everybody stays as it is, except in a copied footprint, whose folder is another
one. The list of KiCad's parts names every model of a release, so a file that somebody added to
KiCad's folder counts as theirs. It also has the models that KiCad's own footprints ask for although
nobody has them, and those of KiCad 4 to 9. Old boards are full of these, and their designers can't
do anything about it. If this computer has such a model after all, somebody added it, so `verify`
reports it. That is its only answer that depends on the computer.

A path that leads nowhere can mean one of KiCad's models or a file of the project.
`:KICAD7_3DMODEL_DIR:` names KiCad's folder and leaves no doubt. But a path from another computer
that ends like one of KiCad's may have led to a folder of the project, so there the project's own
file comes first (`meant_by`, `kicads_own`). The new path always names a STEP file, because KiCad 10
comes with nothing else. Its 3D view replaces the name of a missing VRML file, but its STEP export
leaves the model out.

A footprint or a model that is nowhere else is often still where the browser put it
(`core/downloads.py`). `seal` takes it only by its name, and only if all files of that name are the
same, because that folder has the parts of other projects too. A library, the board and the files of
the project come first. If one of them has a part of that name that kt can't take, or several, the
downloads don't count: they could only have another one, and nobody would notice. If the same seal
adds such a footprint from the board to a library that the user keeps in the project, that counts as
a file of the project at once. Otherwise the next seal would find it and still have something to do.
If the board has a footprint that kt can't take from there, a file only stands in for it with the
same pads and holes in the same places. Another library can have a different part of that name. The
folder is only read if something is lost, because macOS asks for permission when a program does that
for the first time. Without it, `seal` says so, because "nothing is there" would be wrong. `verify`
doesn't look there: a download is on this computer alone.

A model in Git LFS is a small text file until somebody downloads it. The digest in the name of a copy
would be that of this text, so such a model stays out, and `seal` and `verify` name the command. A VRML
model waits for the STEP file beside it, because no later seal would bring that along. If the project
has a copy of the same VRML model already, it uses that.

A footprint is a stranger's text. With `~/.ssh/id_rsa` as its model it could make `seal` put a
private key into a folder that gets published. So only files with an ending that KiCad's own readers
know are copied (`model_format`, from `plugins/3d` in its source), and the file at the end of all
links decides, because a cloned project can bring a link that is called `part.step`.

### KiCad's own parts

The level `portable` leaves KiCad's parts outside, because everybody who has KiCad has them.
`sealed` copies them as well, because the next major version of KiCad removes some parts and gives
others new pins. What counts is what a library's name means on other computers (`stock.stock_name`):

- Without a row here, or with a global one into KiCad's own folder, it means KiCad's library, also
  if the user has switched it off or has no KiCad.
- A row of the project travels with the project, so its path decides, not its name.
- A global row to anywhere else is a library that others don't have, whatever its name is. `verify`
  only reads the project, so everybody gets the same answer from it, and it can't see this. `seal`
  and `audit` can. If the library has the name of one of KiCad's own, `audit` compares the parts and
  is quiet if they are the same, because some people get KiCad's libraries with git.

Which release to compare with depends on the format of the project's sheets, never on the KiCad that
is installed here. Without KiCad's libraries, as on most CI runners, `audit` compares less and says
so. It must never call something an error there that passes with KiCad installed.

**Parts changed inside KiCad.** On a Mac, KiCad saves an edited part into its own libraries. The
name is on the list then, but nobody else has that version. `installed.edited_parts` finds it by a
fingerprint of its pins, or pads and holes. To cost nothing on an untouched KiCad, it only reads
files that were saved more than an hour after most others. If the design still has KiCad's version,
there is nothing to report. A KiCad that is newer than the list can cause a false alarm, so the
message names the last release that kt knows.

### Parts that only the project has

KiCad makes a design from the copies in its sheets and on its board, so a lost library is no reason
to stop. `core.recover` takes its parts from there without asking, because there is no better
source. A library that is only switched off is different: its parts are here, and the user can
decide.

- **Symbols.** If the copies in the sheets differ, the version that most parts have wins. It has to
  connect every placed unit as that unit's own copy does, because the next update could move a pin
  away from its wire. Only the placed units count: KiCad can update one unit of a part and leave the
  others as they were. If no version fits, the symbol keeps its name. Sheets and libraries number
  their formats apart, and `formats.library_version_for` translates. If a library only lacks the
  symbol that another one is derived from, that comes from the sheets. With it, the other one can get
  pins that the design doesn't have, and then its own copy comes from the sheets as well.
- **Footprints.** `core.placement` undoes what KiCad does when it places a footprint, as its own
  "Export Footprints to Library" does (`PCB_IO_KICAD_SEXPR::FootprintSave`). If placements differ,
  the version that most have wins, first by the pads, then by the drawing, then by the texts. A form
  that the module doesn't know is an error, because leaving it out would make another part.
- KiCad 11 has a `(transform ...)` on the board instead of the first `(at ...)`, and measures zones
  and reference points from the footprint. It still reads `(at ...)`, which scripts write, so the
  version of the board decides from where they are measured, not the form. The angles of pads and
  texts still include the footprint's own, and the back is still mirrored. `placed_angle` reads both
  forms. KiCad 11 also writes another thickness for bold text, so a part keeps the format version of
  its board.
- A footprint that was pasted beside the real one has no link to its symbol. It only counts if no
  other copy has a link.

Before you change `core.placement`, let KiCad compare its results on real boards. Its Python module
exports a footprint with `FootprintSave`, and `FootprintNeedsUpdate` is its design check. Do it
again with each footprint turned over and by an odd angle. Small differences remain that don't
change what gets made. KiCad turns texts around so that they stay readable, and KiCad 10 makes a
polygon of a rectangle at an odd angle. KiCad 11 has no Python module. Let it save a board of KiCad
10 again with `kicad-cli pcb upgrade --force`, and compare the parts that kt makes from both.

**Parts that differ from the library's.** An update from the library would move pins off their
wires, or pads and holes on the board. `seal` takes such a footprint from the design at both levels,
because no library has the board's version, and such a symbol only at the level `sealed`. KiCad's or
the user's version stays in these cases:

- The design has two versions, so neither fits both.
- The library is the user's own, or somebody changed it here. It may be a correction that the design
  doesn't have yet.
- The board's footprint only lacks a pad. The board may be out of date.

## What a part brings along

`pluck`, `sprout` and `browse` copy a symbol with its footprint and the 3D models of that.

**Where they go.** The footprint goes into the footprint library with the same name as the symbol's
new library, so nobody needs a list of which belong together, and a vault is an ordinary set of
KiCad libraries. A model in a vault has the path `../<library>.3dshapes/<file>`, which KiCad looks
up beside the footprint's library. In a project the files are laid out as by `seal`, and the name
comes from the folders of the source (`LibrarySource.folders`). kt's own folder `library/terrarium`
doesn't count, so a part from a sealed project gets the name that its library had before.

**Where kt looks** (`FootprintFinder`). A footprint of KiCad's stays outside. For a symbol of a
project the project's own row comes first, as in KiCad, and then kt's copy of that library. Next are
the folders beside the symbol library, where converters and websites put the footprints, and then
the user's own list. For any other symbol kt's copy is the last place, because it can be older than
the original. Only the exact name counts: a similar footprint is a wrong one. If the design gives a
symbol of a project the same footprint everywhere, and the symbol doesn't bring one of its own, that
one comes along.

**A borrowed part.** If a project uses a symbol from a library outside, `LibrarySource.used_in`
remembers the project, because its tables and variables count for the footprint and the models.
Never expand a path of the source with the setup of the destination. `list` and `browse` leave such
parts out, because they would have to read every sheet of every project first.

**The same part or another one.** People copy a part twice, or on two computers. A symbol is the
same if it equals the source with the old or the new name of the footprint. A footprint is the same
if only the paths of its models differ and none leads to another file. Then the copy stays, and gets
what it couldn't bring along before. Two copies that take an equal footprint from different
libraries are the same part too. Everything else is a conflict, and kt never replaces a part. If a
search finds several parts, kt asks for the library instead of choosing one.

**Which KiCad.** One part in a newer format makes KiCad drop a whole library. So a copy has to be
readable at its new place: in a project for the oldest KiCad that opens its sheets, in a vault for
the one whose settings kt uses.

## Changing files

Every command that writes builds one `OperationPlan` first. The preview shows the same plan. Nothing
else may write, delete or back up a file.

- The plan knows which folders it may change, and the digest of every file that it reads or writes.
  It checks them again just before it starts, and stops if one has changed. Read through the plan
  (`read_text`, `list_folder`), or give it the digest (`guard`, `expect`).
- It refuses while KiCad has the project open, and tells that by KiCad's lock files. One of them
  often outlives a crash, and stopped kt for months after it. KiCad takes over a lock of the same
  user on the same computer if no other KiCad runs (`locks.py`). kt does the same, and also after a
  week, because a Mac changes its host name with the network. People commit these files by mistake:
  7 of the 19 refusals on 400 public projects came from that. In a new clone such a lock looks
  fresh. Git has written it if its index has the same time, and its log a clone, a pull or another
  branch within seconds of that. The index alone isn't enough: `git status` gives it the new time of
  a lock that KiCad has just written on another computer. Only a clone logs its line before it writes
  the files, so after any other line the lock is KiCad's. If kt can't list the programs, it refuses.
- It locks these folders against a second kt. The lock is `flock` on the
  folder, so it leaves no file behind. Windows and some network drives don't have it. There a backup
  is never written over, and two identical runs end with the same whole project.
- It writes new files beside the old ones, keeps a `.bak` of each, and then replaces them one by
  one. After an error or Ctrl-C it puts everything back, except a file that somebody else has
  changed since.
- A power cut can leave some files new and some old. `PlannedChange.turn` puts the changes in an
  order that lets the next `kt seal` finish the work: libraries, models and design rules, then
  tables, then sheets and board, then removals.
- Links are never followed below a folder that the plan may change.
- `seal` looks each path of a 3D model up only once (`Origin.places`). On a Mac, `/home` belongs to the
  automounter, and one look at a path from Linux takes milliseconds.

## What `audit` compares

`core.audit` finds the parts, `core.matching` judges each symbol on its footprint once, and
`core.connections` looks at what the parts lead to.

**Only what decides whether the board works.** Files that others don't have are the business of
`verify`: 3D models, paths, default footprints. `audit` used to repeat them, and to name sheets that
nothing opens. In an answer key for 92 of its messages, made by somebody who didn't know the rules,
none of these led to a change.

**The board's copy counts.** KiCad copies a footprint into the board when a part is placed, and that
copy gets made. The library can change later, so kt compares the pins with the board's copy as soon
as there is one. If the library has other pads or holes by now, `footprint-changed` says what an
update would do. The board is right as it is, so this is a note in the quiet list `updates`. `overlay.compare_versions` doesn't line the two versions up, because KiCad
puts the new one exactly where the old one was. A new shape or size of a pad doesn't count, because
KiCad has redrawn many of its own, and neither does a drill of another size, because nothing gets
lost. `seal` keeps both. KiCad has also renumbered the shields of many connectors. An unused
one has nothing to lose, and one with a net is reported as a pin that would lose its pad.

**Symbols change too.** An update replaces the sheet's copy of a symbol and leaves the wires where
they are. `fingerprints.disconnected` finds the pins that would lose their wire, and
`symbol-changed` names them. That is a note, too, because the design is right until somebody updates it.
The board says which pins matter: one without a net has nothing to lose, and one that lands on
another pin of its net stays connected. So does one that moves along its own wire, as many did when
KiCad made its pins longer (`marks.pins_along_a_wire`). A pin whose type has become `no_connect` loses its wire too,
because KiCad joins such a pin with nothing.

**All units are one part.** An op-amp can have its amplifiers on one sheet and its supply on
another. KiCad joins them by their reference and takes the footprint from any of them, so kt does
the same.

**What a part is called.** A sheet can belong to two projects, or be used several times, and each
use has references of its own. They are in `instances`, beside the path to the sheet. The field
`Reference` only has what KiCad showed last. `discover.placed_in` gives each part once for every use
of its sheet, because each of them is a part of its own on the board. Two uses can even share one
part: the first has one half of a dual op-amp, and the second has the other. KiCad 6 kept all of that
in the root sheet, with the value and the footprint of every part, and the fields in the sheets can
be empty or old. `with_every_use` puts them back into the text as KiCad 7 writes them, so nothing
after it has to know. With that, kt reads the same footprints as KiCad's netlist for all 62,000 parts
of 630 public projects.

### Without a datasheet

The same files always get the same answer. That doesn't make every answer right, because the files
don't say everything: which package was meant, what is beside the board, or that a chip stands for a
module. So an error is only what no harmless reason can explain, going by the files. Whatever can
have one becomes a question (`AuditReport.questions`), which names that reason and doesn't count as
wrong. What couldn't be compared is a warning. If somebody finds a new harmless reason, look for the
fact in the files that gives it away, and don't leave out the one board.

- A pin of a unit that no sheet has needs no pad, because KiCad connects nothing there either. A
  chip is the exception: it has all of its pins, whichever units the design uses.
- A pin that leads nowhere needs no pad. `core.marks` works out where each pin ends, because the file
  doesn't say what is attached to it: a wire, a label, a pin of another symbol, or KiCad's cross. On
  102,000 pins of 390 public projects it agreed with KiCad's netlist, except for pins that are only
  stacked on each other. Whether the wire leads to another part, only the netlist says. KiCad can
  lose a net without a name on its way there (`Netlist.lost`), and such a pin counts as connected.
- A pin that lies on another one is joined with it in the sheet. If that one has a pad, the first
  needs none, unless the part is a chip.
- A pin without a pad is only an error if a connection gets lost. It is a question if its net leads to
  nothing, if it only leads to parts that aren't there although most others are, or if other pins of
  the part reach it. In the sixth sample, half of the errors that changed nothing were such pins.
- That has three exceptions. KiCad's packages have every lead, so a chip on one that is too small is
  on the wrong one, unless it is a module. Nor does it need a lead that nobody uses if its symbol is
  named after another part (`_is_borrowed`). A row of contacts that ends too early is too short if
  something leads to the rest. And if symbol and footprint number their contacts in different ways
  (`contacts.numbers_differ`), the other pins may be on the wrong pads, too. The shield of a plug
  doesn't count there, because many footprints number it in their own way.
- While nothing at all is attached to a part, all of its pins count but the crossed ones, because
  somebody still has to wire it. A footprint with enough pads that has most of the numbers is good
  enough until then, and any other is a question.
- `core.contacts` compares the pins without a pad with the pads without a pin. If there is none for
  the metal of a plug, the plug has none, or somebody took it away.
- A footprint with a single pad is a question, because the other contact can be a part of its own, as
  on a key that is a spring on a pad.
- Somebody may have given the net of a pin to a pad with another number, on the board only. That
  works until the next update from the schematic takes it away, so it is a note. KiCad writes the
  name and the kind of the pin beside a net that comes from the schematic. If they are there, the
  symbol has changed since, and the pin is an error like any other. It is one too on a board that has
  no such names at all (`names_its_pins`), 250 of 1,408 public ones: a script made it, or KiCad 5
  was the last to update it, so nobody can tell where the net came from. It stays a note if the
  library's footprint has the number, because then only the board's copy is old. A tab that holds a
  plug is often on ground, so it is no pad for a contact.
- A connector may have the same contact twice, as a USB-C socket has for GND. If one pin of a name
  has a pad, the others of that name need none, unless all pins have the same name. For every other
  part it is a question: a module often has one contact for several pins of its chip, but a chip may
  need every supply pin, and the two poles of a switch have the same names, too. A name without a
  letter, such as the `+` of an amplifier, says nothing.
- A pin that is called a thermal pad is a question if the footprint has none. Many chips come in
  packages with and without one. If the tab of the package is the ground, as in TO-252, it is the
  thermal pad as well.
- A part without a footprint is only an error if the board needs it (`core.unplaced`): most parts
  are there, and one of its nets joins nothing but parts on the board. If a plug, a switch, a test
  point or a bare pad is on every one of its nets, a wire can lead to it. Then it is a question, one
  for all such parts, that says how to mark them in KiCad. The same goes without KiCad's netlist,
  and for a part on a single net, because it connects nothing. A test point connects nothing either,
  but it is only a pad on the board, so without a footprint it is an error. KiCad has the box
  "Exclude from board" for one that is only drawn. While fewer than half of the parts are on the
  board, `without_footprint` lists those that still need one. In 30 judged messages, 17 were
  harmless: parts beside the board, and boards that were barely begun or not made from the
  schematic.
- A sheet can be left off the board as a whole, and so can one above it (`SheetTree.soldered`).
- A part that is on the board already gets made as it is there. If it isn't, and its footprint can't be
  found either, nobody can compare it. `audit` says that in one line for all such parts, and `verify`
  says which library is missing. A part without pins, such as a tab for a panel, needs none. Neither
  does a symbol for a supply, even if somebody gave it a reference without the `#`.
- A footprint without any copper is only an outline, such as a battery on wires or the front side of a
  key. The part needs no pads there, unless it is a chip.
- Somebody may have changed a reference on the board only. If a part isn't there, but the same
  footprint is under a reference that no symbol has, its pads count as well.
- A pin needs a pad with copper. KiCad takes the number away from pads that only have paste or mask
  and from holes without plating, so nothing can be connected there.
- `pad-without-pin` is a question. Most makers want the thermal pad on ground, some leave the choice
  to you, and a few forbid any connection. Many symbols leave out pins that lead nowhere in the
  chip, so of the other pads only those after the last pin count: they can mean a larger package. If
  KiCad's own symbol asks for this footprint, KiCad left the pad out on purpose, so there is nothing
  to ask. If kt knows the part, KiCad's symbol says which pads it has. It can leave out one or two at
  the end. More of them, or any on a small package, are a question, such as a part with three pins on
  SOT-23-5. It only looks at active parts, and at pin headers with more contacts than their symbol.
  Plugs, switches and coils have tabs that are often left open. A pad that only holds the part, or
  that somebody connected on the board, doesn't count.
- Whoever draws a footprint knows which pads the part has, so on one that isn't KiCad's only the
  surface-mounted leads of a chip or a transistor count, and never a thermal pad, a tab or a hole.
  In 2,505 projects that was the case in ten. Four of them had a serious mistake, such as a MOSFET
  with three pins on a package with eight leads, or a pinout that somebody had made up.
- Which pin of a diode is the cathode, its drawing says (`core.diodes`): the triangle points at it.
  A side of the triangle can consist of several lines. Some symbols contradict the drawing with the
  names of their pins, but hide these names. Whoever wires the part sees the drawing, so it counts.
  If everybody can see both, the symbol says nothing.
- `reversed-diode` is an error for KiCad's own footprints and their copies, because pad 1 is always
  the cathode there. A copy has the same description. A diode that works both ways, such as
  SMBJ5.0CA, has no wrong way round. Its own name says so, and not the name of its library. On any
  other footprint only the mark on the silkscreen says where the cathode is, so there it is a
  question. That also goes for a footprint of KiCad's whose mark is no longer on the same side on the
  board. KiCad has drawn many of them anew over the years, so `is_marked_alike` compares on which
  side most of the silkscreen is.
- `mirrored-footprint` is a question, because a few real packages count clockwise. It is typical of a
  script or a small AI model that forgets that KiCad's y axis points down. Some of KiCad's own count
  clockwise without saying so, so kt looks first at KiCad's footprint of the same name. A footprint
  with the same pads on both sides has no right way round. Much larger pads are left out: the tabs of
  a plug say nothing about its numbers. Modules with holes are left out as well, because their makers
  count as they like. One numbered pad may have holes, and copper on the back: that is how a thermal
  pad looks. `is_flat_and_clockwise` looks at the footprint and at KiCad's own one the same way.

### KiCad's own symbol for the same part

`core.known_parts` looks for a symbol of the user's own in KiCad's library, by the order number, the
value or the name of the symbol. KiCad has thousands of parts, and people have compared them with
their datasheets, so this finds a wrong pin without one. The message doesn't say who is right,
because KiCad's library has mistakes, too. `NAMED_WRONG` in `tools/list_stock_libraries.py` lists
those that we know. In KiCad 10 that is BAV99, whose pin 1 is an anode.

- The end of an order number names the package or the reel, so `LM358DR2G` is KiCad's LM358. An `x` in
  KiCad's name stands for any character.
- The name of the symbol doesn't count if the maker's number says another part. A shop's own number
  can't tell that if the maker's number or the value is the name of the symbol.
- A chip has the same numbers in every package with leads on two sides. In any other package KiCad's
  filters for the symbol have to allow the footprint.
- Modules, displays, LEDs, transistors and sensors on a footprint of the user's own are left out: its
  pads can have numbers that nobody else uses. So is a symbol with at least two pins more or less
  than KiCad's. But if four out of five of ten or more pins agree, it counts like KiCad's, and the
  others are mistakes. Some symbols have a pin for each part of the thermal pad, for example.
- Three pins are only a question, because makers order the pins of a transistor differently. So is a
  symbol with the name of a part whose value says something else, because somebody may have changed it
  into another part.
- Somebody who counts from 0 and not from 1 has made no mistake. Nor has one who exchanged two whole
  channels, such as two gates of a 7400, or called one ground after another. RX and TX are no
  channels, and neither are the two sides of an isolator or a level shifter: each has a supply of its
  own.
- If a pin has two names, such as `RFI_HF (GND)`, one of them has to be KiCad's.
- A datasheet file has the last word.

`data/pins-of-parts.json.gz` comes from the same tool: `tools/list_stock_libraries.py . pins 10.0.9`.
Renew it with every new release of KiCad's libraries.

### The order of the pins in a package

Transistors of one kind have the same order in one package, whoever makes them: nearly all bipolar
ones in SOT-23 have base, emitter and collector on pins 1, 2 and 3. `core.pin_orders` has these
orders, and a test compares them with every transistor in KiCad's library. A general symbol such as
`Q_NPN_BCE` on SOT-23 is wrong then (`wrong-pin-order`), and the message names the one that fits. It
is one of the most common mistakes that pass KiCad's checks. TO-92 isn't in the list, because makers
differ there. The same rule knows that a crystal with four pads has its ends on 1 and 3. It only
looks at KiCad's own footprints, and a datasheet file has the last word.

Two mistakes can cancel each other out. If the pad for the emitter is on ground, although the symbol
has another pin there, somebody wired the package and not the drawing. The board works, so this is a
question (`is_wired_to_fit`). So is a diode whose anode is on the pad for the cathode, but whose wires
suit the footprint (`suits_other_way`). The wires of a P-channel transistor say nothing: its source
is at the supply in a switch, and its drain where it protects against a reversed battery. In two
samples of public projects, 63 of them were at a supply, and 31 of these had their drain there.

### What the parts lead to

KiCad's rule check only knows which kinds of pins may meet. The names say more. `core.connections`
has a rule only if it holds on nearly every board, because one false alarm costs more trust than a
found mistake brings. The rules for data lines are in `core.data_lines`, those for parts with a
direction in `core.polarity`, and those for processors that never start in `core.start_up`. The
netlist comes from `kicad-cli`, which works while kt checks the parts. Without KiCad, `audit` says
that nobody looked at the connections.

| Rule | What it leaves out |
|---|---|
| `supply-mixed-up` | pins with several names, and nets such as `VBUS_DET` that only measure a supply. It is a question if nothing in the design has the name of a supply, if a plug only has one of the two on the wrong pin, or if a chip stands on a row of pins although its symbol asks for a chip's package. Then it stands for a module, which can have its pins in another order. Some datasheets want it that way: an op-amp or an ECL chip below ground, a sensor that lives off its data line DQ, and a charge pump that doubles a voltage. If no pin of a chip is called ground, a supply pin on ground can be it under a wrong name, as long as another one has the supply. That is a question, and so is a chip without a ground pin whose V- is on a net of its own, because it may work below ground |
| `swapped-lines` | a single line with an odd name: both have to be swapped, and to lead to another part. Of SPI only the names MOSI and MISO count. SDI and SDO only do on a chip that another one selects: the one that selects others reads from MISO. Its pin for that is an input called CS, SS, CE, SYNC, SEL or LOAD, and not one of the many names of a processor's port. If the symbol doesn't say what kind of pin that is, it is a question, or nothing if the chip has a USB port: such a bridge selects others. It is also a question if no pin at the other end has a fixed name for the line, because a processor can have it on any port, and then the label may be what is wrong. If the pins at both ends agree and only the net's name says the opposite, just the labels are exchanged, which changes nothing on the board. If the nets say nothing, the pins at both ends do, also through a resistor: D+ of one part that leads to D- of another. That only counts for parts with one net for each of the two lines, because a switch or a hub has several and can turn them round itself. A chip with two pins of one name for each line passes them on, as those do that protect a USB port. What else the pins of a processor can do, KiCad's symbols say (`Definition.functions`). Its program can move I²C and SPI to other pins or make them in software, so that is a question, but USB and SWD always have the same pins. For SPI, plugs and pins for four data lines are left out. So are chips that protect the lines, because their channels are all alike. A resistor of 1 kΩ or more pulls a line up and passes nothing on |
| `doubled-pin` | parts without a footprint, such as a block that only stands for something. If only one of the nets leads to another part, it is a question: the second pin is often hidden, and KiCad gives the pad one of the two nets |
| `reversed-part` | diodes that work both ways, two back to back that limit a signal, those that lead to another supply, and Zener diodes, which can protect a gate. A net such as +IN or VIN can be one, but not +5V or VBUS; LEDs count by their symbol, because many diodes share their footprints. The drawing says which end is the cathode. An LED with its cathode at the supply is only a question if chips are at its anode, or if another LED between the same rails is the right way round: such a pair shows whether the supply is reversed. It says nothing if a coil or another supply is there, which can light it, or a battery, because then the LED shows that somebody put it in the wrong way. A transistor only counts if it is of the N type and something pulls its other end up. A JFET works both ways, and a bipolar one is a question. If only the names of its legs are wrong, its wires say nothing |
| `crystal-capacitors` | oscillators, one large capacitor alone, and values without a unit. A nanofarad is a hundred times too much |
| `start-pin` | development boards, which often have a pin called 5V, VBUS or VIN, modules that nobody has connected to a supply yet, and every pin that a plug, a chip or a switch with more than two contacts may move. A button and a capacitor hold no level. Espressif says that EN must not be left open, and that IO0 (IO9 on the newer ones) has to be high to start the program. An STM32 F0 to F4, L0 or L1 with BOOT0 on the supply never starts its flash |
| `bridged-part` | parts that aren't fitted, resistors of 0 Ω, and everything but small parts with two ends |
| `plug-order` | modules with such a plug, which stand on a pin header themselves. If only the shape is the same, or only the name, it is a question |
| `lost-ground` | fewer than three capacitors, and those of which one goes to ground or to the case |
| `usb-c-resistors` | plugs, sockets without VBUS or with their ground on a supply, as on a tester for cables, and chips that have the resistors inside. Both pins may share a net if no resistor leads from there to ground, as in the cable between two halves of a keyboard. A device needs 5.1k, and 20 % more or less is allowed. A resistor to a supply is for the other end of the cable, and a second one or a chip on the net can make up for an odd value |
| `split-supply` | a net that a connector, a switch, a regulator, a coil, a 0 Ω resistor or a diode can feed, also through a filter resistor |

One mistake is said once. Parts with the same one share a message, which names all of them. If three
kinds of parts have their ground on one supply, and no part has it on a real ground, the two are one
net. On one public board that was 15 messages.

These rules were tried and dropped, because they mostly accused good boards: pull-ups that are
missing on I²C, a supply without a capacitor, an LED without a resistor, a coil without a diode, UART
lines that aren't crossed, 3.3 V chips on 5 V, resistors that meet on a net of their own, a chip that
is switched off by a pin on ground, a reset that is only pulled down, and a package that isn't among
KiCad's filters for the symbol. On 1,505 public projects, others found nothing or next to nothing: the
input and the output of a regulator exchanged, a Zener diode the wrong way round, the pins of an ESP32
that choose the voltage of its flash, and supply pins that need a capacitor of their own.

### With a datasheet

**The file is a second opinion.** kt never writes it, not even as a draft, because a file made from
the symbol always agrees with the symbol. For the same reason `prepare_audit` doesn't say what the
symbol calls its pins, and no message calls a part correct.

**Which parts are worth it.** `core.worklist` leaves out what KiCad ships as a pair, and parts with
fewer than three pins. General symbols such as `Q_NMOS_GSD` stay on the list, because only the
datasheet says whether the ordered transistor has its pins in that order. So do symbols of KiCad's
that somebody has changed in the sheet. `data/symbols-before-10.json.gz` has the pins of KiCad 8 and
9, so that an old symbol of KiCad's isn't taken for a changed one.

**Which part a file is about** (`datasheets.PartNames`). A wrong answer is worse than none, because
the part would pass without a word. So a name only counts if it can mean one part in this project.
The maker's number is the best one, then the value, then a shop's number, then the symbol. Symbols
with the same value are one part if they share a number. A field for an alternative isn't an order
number, and one for LCSC has to look like `C20917`, because people also write packages into it.

**Pin names.** A name that belongs to another pin is an error. A name that the datasheet doesn't
have may be a synonym, so it is a warning. The same goes for two grounds or two supplies that a
symbol doesn't tell apart. A pin without a name, like the outputs of KiCad's op-amps, is right when
all others are. New spellings belong into `core.pin_names`, with a test for a pair that must stay
different.

A thermal pad has many names, and all count as one. KiCad's symbols name it after the ground that it
is soldered to, so that is fine too. But on some regulators the pad is the negative input. If the
file gives it a second name, as in `VOUT/EP`, that name counts, and a ground there is wrong. Any
other name is judged as on every pin, because a symbol can have `VIN` on the pad and the pad's name
on the input.

**Packages.** Every source draws the pads of a package a little differently, so kt asks how much of
the smaller pad's area two pads share. Each counts as an upright rectangle:

| Shared part of the smaller pad | Verdict |
|---|---|
| 75 % or more, and the middle of the package's pad is covered | same place |
| 60 to 75 % | warning |
| less | error |

- Drawings of one package nearly always share 75 %, and packages that people confuse share less. An
  0805 on the pads of an 0603 is the known exception.
- Sizes matter less than places. A pad below half the length or width gets a warning, and a hole may
  be 0.2 mm narrower.
- A footprint may be moved and turned in quarter steps. It is laid where most pads fit.
- A thermal or mounting pad with an unknown name may stand in for one that is missing, but never for
  one that is in the wrong place. Otherwise a footprint with six pads would pass as the one with
  five.
- More pads with a name that the package has are fine, because they are one connection.
- Some makers cut off the middle lead of a power part and only solder its tab. So a second, much
  smaller lead without copper is a warning.

Run `tests/test_kicad_footprints.py` before and after you change one of these limits.

## The circuit in short form

`circuit` gives an agent what it would otherwise get by writing its own netlist reader.

- It is the only command that needs KiCad. Which wires and labels belong together follows rules that
  change between KiCad's versions, and a wrong net is worse than none.
- Each line names the other end of a resistor. In a list of nets the reader would have to look it
  up.
- `kicad-cli` writes a `.kicad_prl` file even when it only exports, so it works on a temporary copy.
  It says nothing about a sheet that it can't find and leaves its parts out, so the copy needs the
  links that lead to sheets.
- The netlist and the rule check run at the same time, each with a temporary folder of its own.
  Otherwise one can find the other's lock file still empty and print a note about it. On Linux
  that note makes KiCad lose its later messages, because it writes them as wide text.
  Each also gets a copy of the user's settings (`copy_settings`), because `kicad-cli` saves the last
  folder in `kicad_common.json` on every run and would create all settings of a version that was never
  started.
- The copy has the project file under the name of the root sheet, because `kicad-cli` takes no other
  one. The bus aliases are in it, and the levels of the rule check. It can also list another
  identifier for the root sheet than the sheet has itself. KiCad 10.0.3 then loses every net without a
  name, so the sheet gets the listed one in the copy.
- If KiCad's netlist doesn't mention a pin at all, not even as an open one, `circuit` says so. In
  tests with public projects that only happened where `kicad-cli` had lost nets. The pins of a unit
  that nobody placed aren't there either, which is right. A unit counts as placed if one of the pins
  that only it has is on a net, because units often share their supply pins.
- KiCad's netlist lists the pins of a symbol once, also if two sheets have different versions of it.
  So a pin's name and type come from the net that it's on.
- A symbol can have several pins with the same number, on different nets. KiCad's netlist also has
  parts with the same reference as one part. These are counted in the sheets and left out.
- The board is compared by the pads that belong together, because KiCad makes up names for the nets
  that have none. A pad that is alone on its net is open.
- A note says what isn't KiCad's own, because that is where wrong pins are. Older versions of KiCad
  had other types of pins and shapes of pads, which doesn't count. `circuit` shows and never judges.
- Agents only take in answers up to a certain length. The server leaves out what is over 60,000
  characters and names it, so an agent can ask for it.

## The skill for agents

`skills/kicad-terrarium/SKILL.md` is for agents that use kt in a terminal. It says what kt can't know:
which side to correct when two things disagree, and what to leave alone.

- Good advice can make an agent worse. So try every change of the page on boards with planted
  mistakes, against the same model without the page. An earlier version said that only a datasheet
  proves a mistake. An agent then saw a diode that was the wrong way round, and left it because one
  datasheet was missing.
- It says to correct the source before the board. Without that, some agents drew pads by hand or
  wrote the nets of all pads anew. It doesn't say who does the layout, because that can be the agent
  too.
- The steps for the board file name what agents got wrong there: they left the footprint's angle out
  of its pads, and saved the board with the old copper areas, which then touched the new pads.

## Sizes for resistors and capacitors

`fit` only fills in a footprint where there is none, for resistors and capacitors without polarity
that go on the board and are fitted. Inductors and polarized capacitors need an engineer. Every run
prints the limits of the profile. A list of rules for capacitors needs rising limits and one last
rule without a limit, so that no value is left over.

## The terminal

Every result has the same shape, so people find what they need without reading all of it.
`commands/layout.py` draws it, and `commands/findings.py` turns findings into lists:

| Part | Rule |
|---|---|
| Headline | the project's name in bold and one verdict in colour |
| List | a bold title, its contents two columns in; each name once, in the order people count |
| Message | one sentence where a name isn't enough |
| Warning | like any list, but last and with a quiet `warning` behind its title |
| Note | quiet, one sentence |
| Next step | the command in green and what it does, only if it helps with what was found |
| Long list | 12 names or 8 messages and how many more there are; `--precise` shows every message |
| Width | at most 100 columns; a long line goes on below its own start, but stays whole in a file |

Colour never says anything that the words don't say. There are no emoji and no check marks.
`Explained` in `commands/overview.py` writes the help pages itself, because each version of Typer
writes them in another way.

There is one palette for dark and one for light backgrounds, and in both every coloured word has a
contrast of at least 4 to 1. Quiet words are dim, but grey on a light background, where dim ones are
too weak. `terminal.py` asks the terminal for its background:

- It also asks for the kind of terminal. Nearly all of them know that and answer in order, so kt
  sees at once when the first question was unknown. One that says nothing at all costs a second and
  isn't asked anything else.
- GNU Screen answers the second question first. The colour would come too late and end up in the
  shell, so kt doesn't ask there.
- Keys that are waiting belong to the shell, so then kt doesn't ask. Those that arrive during the
  question go back into the terminal. Many Linux systems forbid that (`TIOCSTI`), and there they are
  lost.
- An answer can come after kt has stopped waiting, for example over a slow connection. It begins
  like the key Esc, so the browser looks at what follows at once, and drops the whole answer.
- kt doesn't ask from the background either, or while another program uses the terminal. Two kt at
  once would mix up their answers and could leave the terminal without echo, so the first one locks
  it.

When `seal` has copied something and nothing is left to fix, a fern grows beside the result for 1.4
seconds. It ends at any key, and the key still reaches the shell. A file, a small window and
`"fern": false` get the words alone. The welcome page does the same.

### The browser

`core/browse.py` knows where the user is, `compose` in `commands/view.py` makes a page as plain
data, so that tests can read it, and the curses loop only paints it and passes keys on.

- Text keeps the terminal's own colour, which suits every background. Only the fern, the marks and
  the pins of a drawing are coloured, and quiet words are grey on a light background.
- Only Enter copies. The right arrow opens folders, and Enter in a search goes to the list first, so
  nobody copies a part that they haven't seen selected.
- A search shows the closest name first, so `led` finds LED before DIAC_Filled.
- The list and the drawing always cover the fern, and a window below 64 columns or 16 rows shows
  only the list. The fern stands still after 90 seconds without a key, and then kt uses no processor
  time.
- A symbol that can't be drawn leaves out the picture and never stops the browser.
- After a key kt looks for changes for at least one more second before it sleeps. curses notices a
  new window size only at the next key if it comes just before the wait.
- `stand` in `core/fern.py` picks the largest pose that fits beside the part, and no leaf enters the
  clear space around the drawing in any wind.

All drawings follow one set of rules, so that all parts look like one family. `tests/test_sketch.py`
and `tests/test_pen.py` hold them:

| What | Rule |
|---|---|
| Grid | one row for 2.54 mm and one column for 1.27 mm, like the grid of KiCad's symbols; most pins of a part meet the middle of a row |
| Pin | 4 characters beside the body, 2 rows above or below it; `○` where it is inverted |
| Number | outside, one blank from the pin, quiet |
| Name | inside, one blank from the outline, in the text colour |
| Straight line | box characters, joined where lines meet |
| Slope and curve | dots, eight to a character |
| Closed shape | one kind of line all the way: with one leaning side, all of it is dotted |
| Thin plate | one line, if it is thinner than a character |
| Arrowhead and small circle | `▶` `◀` `▲` `▼` and `○` `●` `•`, one character |
| Plus and minus | one character |
| Box with pins | one row for each pin, blank rows between groups, at least 17 columns wide |
| Other shapes | enlarged by a whole number, at most 4 times, up to about 23 columns and 9 rows |
| Close labels | step outward like stairs, so none touches another or a line |
| No room | the text is left out and pins are counted (`... 6 more`), nothing is squeezed |

Dots and box characters are in the fonts of nearly all terminals. Letters and punctuation can't draw
a slope that doesn't look like a stair, so only a terminal without the others gets them: one with
another encoding than UTF-8, and the console of Linux. `SIMPLE` in `core/pen.py` replaces one
character by one, so nothing moves.

A shape can consist of several lines that KiCad doesn't connect, such as two halves of a circle. So
the pen looks at where they end: lines that go around something together count as one shape.

A dotted edge that lies exactly between two rows gets its dots from the outer one, so that opposite
sides look the same. The canvas then begins one row higher. A pin that is far away from the body is
cut off where the canvas ends, and a shape that is taller than 2.5 metres has no drawing.

Dots lie on a grid, so a circle of dots is never perfect. Three things make it look round:

- Its dots are the same on all sides. For that, its middle moves by up to half a dot.
- Its flat ends at the top and the side are a little shorter than they would be by rounding alone.
- A character isn't always twice as high as it is wide. `CellSize.tall` says how much it differs, if
  the terminal tells its size, and the circle grows in one direction by as much. That also makes it
  round in a picture. Everything else stays on the grid.

A terminal that can show pictures, such as Ghostty or Kitty, gets the lines of a drawing as one,
behind its own text. All others get the characters, and the page is the same in both.

- A drawing always has both forms. `Canvas.strokes` has its lines, areas and rings with their exact
  places, in columns and rows, and `Canvas.cells` the characters that `core/pen.py` makes of them.
  The layout is the same, so a picture never moves a word. `core/picture.py` only paints the
  strokes, and another painter could use them too.
- Only `browse` asks for pictures. A terminal that doesn't know the question may print it, so kt
  empties the line again, and no other command needs to risk that. tmux and GNU Screen aren't asked,
  because tmux takes the question for a title.
- The terminal says how large a character is. The picture has exactly that many pixels for each
  cell, so it isn't scaled, and level and upright lines cover whole pixels. The size of the window
  alone isn't enough, because it can be a little larger than its characters.
- The text goes first and the picture follows in the same step. When the size changes, curses clears
  the screen, and that also deletes pictures. For the same reason kt sends the picture again after
  Ctrl-Z and `fg`.
- There is one picture with one number, so a new one replaces it and nothing piles up in the memory
  of the terminal. It is only sent when the part, its place or the size of the characters changes.
- Ctrl-C and Ctrl-Z wait until a picture is complete, and the system may not throw away what the
  terminal hasn't read yet. Otherwise the terminal would take the next picture for the rest of this
  one.
- Painting takes up to 20 ms, also for the largest symbols of KiCad and in a very large window. Most
  of the time for a new part goes into reading its symbol.

## Before a release

- `pyproject.toml` and `kicad_terrarium.__version__` have the same version, and `CHANGELOG.md` says
  what changes for users.
- When KiCad releases new libraries, build the lists in `data/` again with
  `tools/list_stock_libraries.py`. It reads the official repositories, because people edit the
  libraries of an installed KiCad. Without a list for a version `seal` refuses its projects, so a
  new major version needs one first. After a change in `core/fingerprints.py` all lists have to be
  built again, and a test fails until you do.
- `tests/test_docs.py` runs the scripts in `docs/ci.md`. Follow `docs/jlc2kicad.md` by hand with a
  real part, because the converter can change its format.
- PyPI shows the README without its folder, so its links and pictures need full addresses. Draw the
  pictures again when a command or a folder gets another name. Each has a dark and a light version.

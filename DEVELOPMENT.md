# Developing kicad-terrarium

Read [README.md](README.md) first for the product. This document describes the
implementation boundaries that should survive future work.

## Product contract

Terrarium has two equally important jobs:

1. make the reuse of custom parts dramatically faster than KiCad's library GUI path;
2. make professional handoffs source-complete and self-contained across symbols,
   footprints, and custom 3D assets.

The governing principle is: **automate declared mechanics; expose engineering
judgment.** Copying an exact symbol block is mechanics. Applying a named fit
profile is declared policy. Choosing an inductor package or pretending package
size proves electrical suitability is not.

## Architecture

```text
src/kicad_terrarium/
  cli.py                  Typer assembly and global terminal options only
  presentation.py         colours for dark and light terminals, NO_COLOR, named styles
  server.py               MCP tools: the checks, the previews, and what to do next
  commands/
    common.py              settings, the chosen project, errors, carrying out a plan
    layout.py              the shape of every result: headline, lists, next step
    findings.py            what a check found, as titled lists
    overview.py            --help, and the few words that say what a command is for
    garden.py              pictures that move for a moment
    inspect.py             scan, circuit, audit, verify
    seal.py                seal: its preview and its result
    transfer.py            list, pluck, sprout
    setup.py               init and fit
    browser.py             what browse offers; no transfer logic
    view.py                what browse looks like, and its curses loop
    welcome.py             what kt shows without a command
    serve.py               starts the optional MCP server
  core/
    models.py              precise shared domain records
    sexpr.py               read-only tree that knows every value's source span
    measures.py            the numbers in a form
    discover.py            placed symbols, sheets, exact footprint edits
    footprints.py          board links and exact model/footprint URI edits
    project.py             a project's root sheet and its sub-sheets
    portable.py            path lookups that behave the same on every computer
    model_files.py         whether a 3D model will be there for others
    formats.py             format versions, accepted forms, refused features
    extract.py             verbatim definition copy/inheritance/merge
    library.py             packed, unpacked, and nested-vault discovery
    tables.py              structural table parsing and span edits
    kicad.py               the KiCad version in use: settings, libraries, variables
    resolve.py             library tables and what each nickname leads to
    verify.py              deep source-completeness proof
    parts.py               the soldered parts of a design, with all their units
    audit.py               parts, sheets and models before a handoff
    definitions.py         what a symbol says about its pins and its footprint
    matching.py            whether a symbol, footprint and datasheet are one part
    pads.py                where a footprint's pads are, and how large
    overlay.py             laying one footprint on another, to see which pads differ
    datasheets.py          what a project notes from its datasheets
    worklist.py            which parts are worth a look into the datasheet
    pin_names.py           spellings of a pin's name, and comparing two pin tables
    scan.py                which libraries and symbols a project uses
    circuit.py             the whole circuit in a few lines per part
    netlist.py             parts and nets as KiCad works them out, from kicad-cli
    parity.py              whether the board still has the connections of the schematic
    stock.py               the parts in KiCad's own libraries, for the portable level
    fingerprints.py        whether a part still has the pins or pads that KiCad released
    report.py              every result as plain data, for --json and MCP
    managed.py             shared Terrarium namespaces and provenance
    kinds.py               what differs between symbol and footprint libraries
    installed.py           KiCad's own libraries here, and the parts changed in them
    sources.py             which libraries seal keeps, copies, rebuilds, or refuses
    seal_symbols.py        symbol half of a seal: libraries, table, links in the sheets
    seal_footprints.py     footprint half of a seal: libraries, table, board, design rules
    seal_models.py         3D models that kt copies into a project or a vault, and their paths
    companions.py          the footprint and 3D models that a copied symbol brings along
    recover.py             parts that only the project's own sheets and board still have
    placement.py           turning a footprint on a board back into a library's part
    sizing.py              validated named R/C assignment policy
    config.py              the settings file, with mistakes named by field
    io.py                  atomic plans, backups, locks, rollback
    workflows.py           every change kt can make, as a complete plan
    browse.py              pure navigation/search state
    page.py                a page of styled characters as plain data
    strokes.py             thin lines drawn with ordinary characters
    sketch.py              a symbol as such a drawing, for the preview, and its rules
    sketch_symbol.py       what a drawing has to know about a symbol
    sketch_chip.py         a box with pins around it, laid out anew
    sketch_shape.py        every other symbol, in the shape that it has in KiCad
    sketch_pieces.py       what all these drawings share: grid, tones, outlines, pins
    fern.py                the fern around a part or the name, and its wind
    repoint.py             targeted library-reference edits
```

Dependency direction is one-way: `cli` → `commands` → `core`. Core modules do
not print, prompt, or depend on Typer/Rich/curses. Commands translate exceptions
and domain results into concise human output.

`server.py` is a second front end beside `commands`. Both turn results into plain data with
`core.report`, so `--json` and the MCP tools give the same answers. An agent changes files with
the `kt` command in its terminal or with its own editor, and the server's instructions lead it from
one step to the next. The tools themselves stay read-only until an approval can name the exact
project and every input is checked again before the write: a plan that was approved for one project
must never run on another. The README doesn't say "it can't write", because that sounds as if an
agent couldn't correct anything.

The command split is by workflow, not one tiny file per verb. Avoid rebuilding a
single CLI wall, but also avoid fragmenting one operation across arbitrary
wrappers.

## KiCad parsing strategy

Do not round-trip project files or symbol libraries through a general object
serializer. An earlier kiutils path dropped KiCad 10 `(hide yes)` and
`(show_name no)` details. Terrarium reads a file into a small tree in which
every node and value knows its exact place in the text, and edits those spans.

Rules:

- reads must not depend on indentation or line endings;
- edits replace only the token/form spans they own;
- unknown and future forms remain byte-for-byte untouched;
- quoted parentheses and escaped quotes must not affect depth;
- packed symbol definitions are copied verbatim, except for one value: the name in the
  `Footprint` field, when the footprint is copied as well;
- assembled wrapper text may be synthesized, but copied blocks may not. A part that is taken from
  a sheet or the board is the one exception. There kt undoes what KiCad changed when the part was
  placed, by edits of spans as well;
- malformed input is a hard, user-facing error — never “best effort” output.

`core.sexpr` never writes a file back from its tree. Keep it small, and never
search a file's text for something the tree can answer: a quoted-token scan once
missed every unquoted value. `recover.FootprintCopies` does compare the text of placements, but
only to turn back one of those that look alike. Which one is right is decided on the tree.

Large boards and libraries decide how fast kt feels, so four things protect their speed:

- Forms named in `UNREAD` are recognized as a whole and left out of the tree. They make up
  half of a big board. Before you read one of them, take its name off the list; a test
  fails if you forget. A single symbol or footprint is small, so the modules that need all of it
  read it with `everything=True` instead.
- `outline` makes one node of a whole pin or property, with nothing in it. The checks of a symbol
  library need no more, and whoever wants to know what is in a symbol reads its block again. All of
  KiCad's 22,744 symbols take 3 seconds and 250 MB this way, instead of 11 seconds and 1.4 GB. A
  sheet has too many short forms to gain much, so it is read as a whole.
- The garbage collector is paused while a file is read, and the trees are dropped before
  the program ends. Otherwise Python goes through millions of live objects again and
  again.
- `core.sexpr` keeps recent trees up to a total size, and in any case the last and the largest
  one. The largest is usually the board, which would take seconds to read again.

A file is only as good as KiCad thinks it is. These rules come from KiCad's
source and were confirmed with `kicad-cli`:

- One unreadable file in a `.pretty` or unpacked symbol folder makes KiCad drop
  the whole library, so `verify` reads all of them, not just the used ones.
- KiCad draws and connects a placed part by the copy of its symbol in the same sheet, and
  finds it by the exact text of `lib_name`, or else of `lib_id`. KiCad 8 wrote the library
  into some `lib_name` fields as well. A part without its copy loses its pins.
- One form that KiCad doesn't know, or a word between the forms, and it doesn't open a sheet at
  all. `kicad-cli` only says "Failed to load schematic". KiCad's own editor never writes such a
  sheet, but scripts and AI agents do: they invent forms, add comments after `;`, copy nets from a
  board, or name the units of a symbol wrongly. `formats.check_sheet` has the lists of forms from
  KiCad's parser. On the 2,265 sheets of 452 public repositories it accepts all 2,166 that KiCad
  10.0.3 opens. Of the 99 others, 29 need KiCad 11, and it says what is wrong in 68 of the
  remaining 70. Boards have no such check, because only 2 of 517 were broken.
- KiCad doesn't look below the top level of either kind of folder. It does read
  hidden files there, including the `._` files that macOS leaves on some disks.
- A symbol library must start with its version. Files newer than the installed
  KiCad don't load.
- Library tables have their own, much stricter syntax than every other file. No
  comments, no text before the first bracket, and no space before a value's
  closing bracket. `core.tables` follows KiCad's grammar to the letter.
- The last row with a nickname wins, even when it is switched off, and a project
  row hides the global one in either case.
- A value means the same with or without quotes.
- KiCad stops where the first form ends. It never looks at what comes after that, such as one
  bracket too many.
- A version such as `2.02412e+07`, which some converters write, is version 2.
- KiCad 9 writes `filter_ratio` in teardrop settings without its opening bracket.
  Generic parsers fail on such boards; `core.sexpr` allows that one word.

`core.formats` keeps the forms each kind of library file may contain. When a new
KiCad adds one, add it there, and run the lists against KiCad's own libraries,
because a missing entry turns a good library into a false error.

It also knows the faults inside these forms that occur in public libraries: a pad without a
number, a kind or a known shape, a 3D model without a path, a form that doesn't belong in
`pin_names` or `pin_numbers`, and a unit that isn't called `NAME_1_1`. KiCad itself only says that
it can't load the library. `tests/test_formats.py` lists files that it loads and files that it
refuses, and `tests/test_kicad_cli.py` asks KiCad about each of them.

## Symbol-library invariants

- A symbol ID is exactly `nickname:name`; colons and path separators are not
  valid Terrarium-generated nicknames.
- Every selected symbol includes the transitive closure of `(extends ...)`
  parents, parents first.
- A same-name, byte-different definition is a conflict, not a duplicate to skip.
  Line endings don't count as a difference; the file's format version does when
  it changes what the block means.
- A library file has one format version, and KiCad reads some content differently
  from one version to the next. `core.formats` lists those boundaries. Never file
  a block under another version without asking it. A version newer than
  `NEWEST_KNOWN_VERSION` is never assumed to be harmless; read KiCad's parser and
  add its rules before raising that number.
- Before 20230122, KiCad swapped the ends of arcs over 180 degrees. `core.formats`
  finds them by the angle at the arc's middle point, which is half the arc on the
  far side and so drops below 90 degrees exactly when the arc exceeds 180.
- Ordinary vault directories contain sub-libraries. A `.kicad_symdir` denotes
  one unpacked logical library. KiCad itself permits any folder as an unpacked
  source; table-resolved folders are therefore treated as one library.
- Ambiguous symbol search must ask for `--from-library`; discovery order must
  never select a winner silently.
- Pluck destinations are derived from the complete source path; every entry
  point must preserve the same deterministic namespace. kt's own folder `library/terrarium`
  isn't part of it (`LibrarySource.folders`), so a part from a sealed project gets the name
  that its library had before.

## What a part brings along

A symbol only has the name of its footprint. `core.companions` finds the file behind the name for
`pluck`, `sprout` and `browse`, and `core.seal_models` does the same for the 3D models.

**Where it goes.** A footprint goes into the footprint library with the name of the symbol library
that the symbol goes into, and the copied symbol asks for it there. So nobody needs a list of which
library belongs to which, and the vault is an ordinary set of KiCad libraries. The path to a model
in the vault is `../<library>.3dshapes/<file>`. KiCad looks for a relative path in the project first
and beside the footprint's library second. In a project the files are laid out as by `seal`, so the
next `seal` finds nothing to do.

**Where kt looks.** `FootprintFinder` has the places in their order. A footprint that KiCad ships,
in a library that means KiCad's here (`installed.kicads_own`), stays outside, unless somebody
changed it on this computer. For a symbol of a project, the project's own row comes first, as in
KiCad, and then kt's copy of that library. Next are the folders beside the symbol library, where
converters and part websites put the footprints, and last the user's own list. kt only takes the
exact name, because a similar footprint is a wrong one. Of 446 symbols with a footprint in public
projects, 233 bring it along like this, 78 ask for one of KiCad's, and for 135 it isn't in the
repository.

A symbol is the project's if the project's table or its `library` folder has its library. A vault
that only lies somewhere below a project's folder doesn't belong to that project. kt's copy of a
library can be older than the original, so for any other symbol it is the last place.

**The footprint of the design.** In public projects, 254 of 1,439 symbols from a library of the
project's own name no footprint, and only the design does. Others name one of KiCad's, or one that
is gone, while the design uses one that somebody drew for the part. That one would stay behind. So
if the design gives a symbol the same footprint everywhere, it comes along, and the copied symbol
asks for it. Two things come first (`FootprintFinder.from_design`):

- One of KiCad's stays away. Nothing would be lost without it, and a general symbol is better off
  without a default size.
- A footprint of its own that the symbol names and that is here stays the symbol's. kt then says
  what the design uses instead, because a design can have a reason that only counts there.

**A borrowed part.** `choose_source` looks through the libraries inside a project first. If the
symbol isn't there, it looks where the design takes a symbol of this name from, through KiCad's
tables. `LibrarySource.used_in` remembers that project, because its tables and paths count for the
footprint and the 3D models too. `list` and `browse` leave borrowed parts out: they would have to
read every sheet of every project before they show anything.

**Before a copy.** `Previews` tells `browse` what a part would bring along. It asks the same
`FootprintFinder` and `ModelCopies` as a copy does, but only about the selected part, which takes
a few milliseconds. What it can't find out, such as a footprint that is damaged, it leaves out,
because the copy says it with the reason.

**Paths of the source.** The model paths in a footprint only have a meaning where the footprint
comes from: with that project's folder and text variables. `Origin` carries this setup. Never expand
them with the setup of the destination.

**The same part or another one.** People copy a part twice, or on a second computer that doesn't
have its footprint. So a symbol counts as the same if it equals the source with the old or with the
new name of the footprint, and one that came without its footprint gets the new name later. A
footprint is the same if only the paths to its 3D models differ, and none of them leads to another
file. Then the copy stays as it is, and only gets a model that it couldn't bring along before
(`Companions._compare`). Everything else is a conflict and is never replaced.

Two copies of one part can also ask for the same footprint in two libraries, because `seal` keeps
footprints in the libraries that they came from, and many people keep them apart in their own
collection. That isn't a conflict either (`definitions.same_part`). The copy that is there already
stays, unless its footprint is gone. kt still compares the two footprints. It once called a part up
to date although its library had a corrected footprint.

**Which KiCad.** KiCad drops a whole library because of one part in a newer format, or because of
one footprint that it can't read. So every copy has to be readable at its new place: in a project
for the oldest KiCad that opens its sheets, in the vault for the one whose settings kt uses.

**Names of models.** In a project a name has a digest of the content, so a copy never changes. In
the vault a file keeps its plain name, and gets the digest only if another model has the name
already.

## Sealing semantics

`seal` is in-place project finalization, not a substitute for ERC/DRC and not a
mandatory pre-commit ritual.

Sealing uses namespaced project-local dependencies:

- map an external `Sensors` source to `Terrarium__Sensors`;
- write its used definition closure under
  `library/terrarium/Sensors.kicad_sym`;
- rewrite only matching `lib_id` and cached-symbol identifiers, and the default footprint of the
  copied symbols if the project has a copy of that footprint afterwards. If a part got another
  footprint, the unused copy goes, and the symbol names the library it came from again. Otherwise it
  would ask for a file that exists nowhere. KiCad compares this field with the library, also for a
  copy that a placement uses through `lib_name`, and reports `lib_symbol_mismatch`. So the copies in
  the sheets change with the library, and only those that asked for a footprint of the same name;
- register the namespaced source with a portable `${KIPRJMOD}` URI;
- write to the folders that are there, in the spelling they have (`portable.existing_spelling`).
  A Mac finds `Library` as `library`; on Linux the files would go to a second folder while the
  table names the first. For the same reason two libraries whose names differ only in case are
  refused everywhere;
- keep the original global nickname unshadowed and searchable;
- hide sealed external dependencies from the chooser while keeping them loaded;
- keep actively plucked workbench libraries visible;
- preserve a valid user-owned source that is already inside the project;
- migrate only old project libraries whose table description identifies them
  as Terrarium-managed;
- fail on a reserved-nickname collision or unregistered canonical destination;
- fail the entire plan if any used definition or parent is unresolved, also in the project's own
  copies;
- take each used symbol from the library it was asked for, and use the other
  sources of the same output only to fill gaps;
- fail when two used sources disagree about a name. If every placement moved to
  one of them, the managed copy is replaced and reported;
- report every definition the managed copy loses or gets a new version of;
- leave a managed file alone when it already holds the right definitions, and
  refuse to change one that another table row also uses.

`core.sources` makes these decisions for symbols and footprints alike.
`SourceCase` names every situation a used library can be in. Add a new situation
there, not as a branch in `workflows.py` or one of the `seal_*.py` modules.

There is at most one managed output library per logical source. Never create
one file per symbol. Multiple per-source files preserve collision domains and
provenance without copying complete upstream catalogs.

Footprint sealing mirrors those principles:

- map an external `Sensors` to `Terrarium__Sensors`;
- copy only referenced `.kicad_mod` files into one managed `.pretty` directory;
- rewrite exact schematic Footprint properties and matching board links;
- preserve valid user-owned project-local footprint libraries;
- keep the complete global footprint source unshadowed and searchable;
- copy non-stock external model files to content-stable project paths;
- leave project-contained, embedded, and standard KiCad model paths in place;
- let the custom design rules in `.kicad_dru` follow a renamed library, and fail the plan
  if a pattern in them would then cover other footprints. A single quote only opens a text
  inside a condition, never in a comment or a rule's name. Component classes can name
  footprints too. They are in the project file, which kt never writes, so the plan fails;
- repair the rules that kt 0.2.0 left behind. A library that is called `Terrarium__Parts` was
  called `Parts` when they were written, so `Parts` means that library, unless the project
  has one of its own with this name. If the board uses the original again beside the copy, no
  name covers both, and the plan fails;
- fail the complete plan if an assigned footprint is neither in a library here nor on the board.

The standard KiCad 3D-model catalog is an accepted installation dependency. Do
not mirror it into projects. This is the physical equivalent of depending on
KiCad itself, not on one engineer's private filesystem. The list of KiCad's own parts
names every model that a release ships, so a user's own file in KiCad's folder counts
as theirs, and KiCad doesn't have to be installed for the answer.

The list also names models that KiCad doesn't ship but knows: those its own footprints ask
for, those of KiCad 5 to 9, and all folders that only KiCad 4 had. An old board is full of
them, nobody has the files, and its designer can't do anything about it, so they are accepted.
If such a file is there after all, somebody added it, and others don't have it. That is the only
answer of `verify` that depends on the computer.

A copy is hidden in KiCad's chooser only when the original is one of KiCad's own. A copy
of the user's library is the only one that others have, so they have to find it.

The library write, table edit, reference rewrites, and retirement of recognized
legacy shadows belong to one `OperationPlan`. An in-place migration therefore
creates recovery backups for every changed schematic, table, and retired source
and rolls back the complete set on failure.

KiCad 6+ embeds symbol copies in schematics and footprint geometry in boards.
`verify` deliberately checks the stronger promise that editable symbol and
footprint sources plus non-stock model files also travel. `audit` separately
checks physical coherence such as assignments and pin/pad agreement.

### KiCad's own libraries

`models.DEFAULT_LEVEL` is `portable`: KiCad's own parts stay outside. The commands and the
functions in core take their default from there, and a test keeps the MCP server the same.

Everybody who has KiCad has these parts, so by default people see what is wrong with their
project, not a list of parts that nobody lacks. What the full copy protects against is KiCad's
next major version, which removes some parts and gives others new pins or pads.

Other computers don't share this one's settings. `stock.stock_name` says which library a
nickname means there, and `sources.kicads_own` whether it means the same one here:

- Without a row here, or with a global row into KiCad's own folder, it means KiCad's library.
  That the user switched the row off or didn't install KiCad makes no difference.
- A project row travels with the project, so its path decides, not its nickname.
- A global row to anywhere else is a library that others don't have, whatever it is called.

`verify` only looks at the project, so it can't see the last case. `seal` copies that library
and `audit` reports it.

`seal` leaves a library out if every release in the list ships every used part. Otherwise it
copies all used parts of that library. A copy from an earlier seal stays, and kt doesn't say
whether it still equals KiCad's part.

The list to use depends on the format of the project's sheets, never on the KiCad that is
installed here. Where KiCad's footprints are missing, as on most CI runners, `audit` can only
compare the pads of parts that are on the board. It says once how many others there are, and
still compares the pins with the datasheets. It must never call something an error there that
passes with KiCad installed.

### Parts that only the project still has

KiCad draws and makes a design from the copies in its sheets and on its board, so a lost library
is no reason to stop. It used to be the main one: of 73 public projects `seal` refused 53, and
with `core.recover` it refuses 16. It doesn't ask first, because there is no better source to
offer. A library that is only switched off is different: its parts are here, and the user can
decide.

**Symbols.** KiCad reads a copy in a sheet with the same code as a library, but numbers the two
formats apart. `formats.library_version_for` gives the number that the same release writes into a
library, and a test makes sure that no rule in `core.formats` starts between two such numbers. If
copies differ, the version that most parts have wins. Copies that connect in different ways
(`fingerprints.connections`) are refused: nothing would happen to the wires at first, but the next
update from the library could move a pin away from its wire.

**Footprints.** `core.placement` undoes a placement as `PCB_IO_KICAD_SEXPR::FootprintSave` does in
KiCad 10.0.3, and its docstrings say what a placement changes. Two rules are easy to miss. The
inner copper layers only change places if the board has at least four copper layers. And the
identifiers stay if a footprint has a group, because that names its members by them. A form that
`core.placement` doesn't know is an error, since leaving it out in silence would make another part.
KiCad 11 keeps a footprint on the board as its library has it, with a `(transform ...)` beside it,
so its boards need code of their own.

If placements differ, the version that most of them have wins: first by the pads, then by the
drawing, then by the texts. A footprint that was pasted beside the real one has lost its `path`,
the link to the symbol. It only counts if no copy has a link, here and in `audit`.

Before you change `core.placement`, let KiCad compare its results on real boards. Its Python module
exports every footprint with `FootprintSave`, and `FootprintNeedsUpdate` is its design check. Then
let it turn each footprint over and by an odd angle, and compare again. For 0.3.0 that was done
with 10,099 footprints on 68 boards. One was refused, because it has a dimension. What remains
doesn't change what gets made:

- KiCad turns texts around to keep them readable. They stay that way.
- It makes a polygon of a rectangle that is turned by an odd angle.
- To its check, a pad at 359.99999997 degrees differs from one at 0. So for a part that lies at an
  angle like -45.00000267 the check fails with KiCad's own export too.
- In sheets from before KiCad 7 it draws an exact half circle as an arc of 179.5 degrees. In a
  newer library it doesn't, and then reports that the symbol differs.

`tests/test_kicad_cli.py` lets KiCad compare one footprint with every kind of item, from both sides.

### Parts changed inside KiCad

Where a user may write to KiCad's folder, as on a Mac, KiCad saves edited parts into its own
libraries. Nobody else has them, although the names are on the list. `installed.edited_parts`
finds such parts, by the same rule for `seal` and `audit`:

- The list has an 18-bit fingerprint for each version of each part. It covers the pins, or
  the pads and holes, but not texts, drawings, 3D models or how a file is written. Saving a
  library again in KiCad doesn't change it.
- Only files saved more than an hour later than most libraries are compared, so an untouched
  KiCad costs nothing. An edit within that hour isn't found.
- As long as the copies in the sheets, or on the board, are still KiCad's, there is nothing
  to report, because everybody has what the project uses. KiCad's rounding can change the
  fingerprint of a footprint that was turned on the board, but that is rare.
- A version counts as KiCad's if it is on the list for the project's KiCad or on the one for
  the KiCad that is installed here.

One false alarm remains, for a KiCad that is newer than the list: its developers changed a used
part, and the file is newer than the rest, because somebody saved into that library or because
the update only replaced some files. The message therefore names the last release that kt knows.
`verify` only reads the project, so it can't see any of this.

## Mutation protocol

Every write command must build one `OperationPlan` before applying it.

The plan owns:

1. explicit filesystem boundaries;
2. expected SHA-256 state for every destination and every input;
3. an exclusive lock on each boundary folder while it is applied, and known KiCad
   project and changed-asset lock-file checks;
4. same-directory temporary staging and `fsync`;
5. unique recovery backups beside each file, all ending in `.bak` so that one
   ignore pattern covers them;
6. atomic `os.replace` commits;
7. reverse-order rollback after a partial failure or Ctrl-C.

Read inputs through the plan (`read_text`, `read_bytes`, `list_folder`), or give
it the digests of files that were read elsewhere (`guard`, `expect`). `apply`
checks all of them again and stops if one has changed. Links are never followed
below a boundary.

The lock is `flock` on the folder itself, so it leaves no file behind and can't outlive
its process. Windows and some network drives don't have it. There, a backup is still
never written over, and a step that another kt has already done counts as done, so
two identical runs end in the same whole project.

Rollback restores a file only if it still holds what kt wrote. Anything newer is
left alone, and the message names the backup to compare with.

Several files can't be replaced in a single step, so a power cut or `kill -9` can leave
some files new and some old. `PlannedChange.turn` puts the changes in an order in which
the next `kt seal` can finish the work: libraries, models and design rules, tables,
sheets and board, removals. A library that is there but in no table is accepted if
nothing in it has to change, and so is a design rule that has the new name already. The
next run also deletes the temporary files if it could lock the folder. The `.bak` files
made just before are the way back.

Dry-run output is rendered from the same plan that real execution applies. Do
not add direct `Path.write_text`, `unlink`, or one-off `.bak` logic to commands.

Commands that write start from `require_own_root`: the project's only root sheet,
next to its `.kicad_pro`. Anything less would treat the rest of the project's
parts as unused.

A project may legally reference a sheet outside its folder. `project_schematics` refuses it
instead of silently changing another project.

## Resolution behavior

`core.kicad` picks one KiCad version per command and takes its settings, stock
libraries, and path variables together. `core.resolve` then reads the library
tables. Both follow KiCad's source, not its documentation:

- The version is the one that last saved the root sheet (`generator_version`), if
  it has settings here. Otherwise it is the newest release that has library
  tables; nightly builds come last.
- A variable of the process environment beats the one saved in
  `kicad_common.json`, which beats the default. The project's text variables beat
  all three.
- `KICADn_SYMBOL_DIR`, `_FOOTPRINT_DIR`, `_3DMODEL_DIR`, and `_3RD_PARTY` of any
  older version, and `KISYS3DMOD`, mean the current version's folder.
- Plugin and Content Manager libraries are ordinary table rows below
  `KICADn_3RD_PARTY`, whose default is in the user's documents folder and isn't
  written to any settings file.
- On a Mac, stock libraries are matched to the settings by the version in the app
  bundle. Linux packages only reveal the major version, in their stock table.
- Nested `(type "Table")` rows are followed in order, with cycle detection. A row
  in a nested project table is a project row.

**What others find.** `KicadSetup.expand` says where a path leads on this computer, and
`portable.ProjectFiles` where it leads on any other one. There only the project folder and the
project's own text variables are known. A library table needs a path that starts at the project
folder, because KiCad looks up a relative one from the folder that it was started in. For a 3D model
KiCad does more (`FILENAME_RESOLVER::ResolvePath`, with the same result in 10.0.3 and 11.0.0-rc1). It
reads `\` as `/` on every system and fills in the variables. Then it looks for a relative path in the
project folder, in the folder of the footprint's library, and in the folder with its own models, in
this order. `verify` once accepted nothing but `${KIPRJMOD}`, and so it called models missing in
well-known projects although everybody had them. `test_kicad_cli.py` gives KiCad and `verify` the
same list of paths.

`seal` leaves a path that works for everybody as it is, as long as the footprint stays in its
library. A copy gets a path from `${KIPRJMOD}`: the folder of its library is another one, and two
sources of one footprint have to be comparable. If the board has lost a model that the library's
copy of the footprint has, it gets that path, as from "Update Footprints from Library" in KiCad.

Never fall back to a global library when a project row with the same nickname is
broken or switched off. KiCad doesn't, and `seal` once copied the wrong symbol
that way. `ResolutionResult.problems` holds the reason for each such nickname, and
error messages must include it.

A library inside the project that no table mentions is registered by `seal`
when exactly one has the right name. Several are refused; kt doesn't guess. Of 124
public projects that use a library which nobody else has, 20 have it in their own
folder, only not in the table. `verify` and `audit` therefore say where it is
(`unlisted-library`) and not that it's missing. KiCad takes any folder with footprints
as a library, so one without `.pretty` counts too, if there is none with it
(`LibraryKind.named`).

**Which project.** `find_root` takes a folder with one project. For any other folder it
says what is there and what to name. It looks at 300 folders below at most, and never
below the home folder: that would take long, and macOS would ask for permission to read
the documents, the downloads and the desktop one after the other.

Flatpak and Snap settings folders are searched, but neither package has been
tested, and their stock libraries can't be found from outside.

**Windows.** Every command but `browse` works there, and a project that kt seals on Windows
has the same bytes as one that it seals on a Mac. Four things need care:

- A path in a KiCad file has forward slashes, on Windows too. What kt writes into a file
  or prints about a place in the project goes through `as_posix()`.
- A path with a drive letter leads out of the project on every system. `Path` knows that only
  on Windows, so `KicadSetup.expand` asks `PureWindowsPath`.
- Two spellings of a path that differ in upper and lower case are equal for `Path`. A check
  for the spelling has to compare text.
- Python for Windows has no `curses`. With the package `windows-curses` the browser opens
  and takes keys, but nobody has looked at its picture in a real Windows terminal. Until
  then kt doesn't depend on the package, `browse` names the other commands, and the first
  screen leaves it out.

## Matching symbols, footprints and datasheets

`core.audit` finds the parts, and `core.matching` judges each symbol on its footprint once,
however often a board uses the two together.

**The board's copy counts.** KiCad copies a footprint into the board when a part is placed, and
that copy is what gets made. The library can change afterwards. KiCad renamed the shield pads of
its USB-C sockets from `S1` to `SH`, for example. For such reasons 11 of the 13 errors about
missing pads in 73 public projects were false: the pad was on the board, connected as it should be.
So kt compares the pins with the board's copy, found by reference and footprint, and with the
library only as long as the part isn't placed. If just the library's version lacks a pad, that is
the warning `footprint-changed`, because updating the footprint would disconnect the pin. Checks
that need the positions of pads read the library's file, because the board's copy is moved, turned
and sometimes flipped.

The same warning comes if a pad or a bare hole is elsewhere on the board. `overlay.compare_versions`
doesn't line the two versions up, unlike the comparison with a datasheet's package:
`PCB_EDIT_FRAME::ExchangeFootprint` puts the new version exactly where the old one was, so if its
origin has moved, every pad moves on the board. Another shape or size of a pad doesn't count,
because KiCad has redrawn many of its own.

**KiCad's symbols change too.** An update from the library replaces the sheet's copy of a symbol and
leaves the wires where they are. A pin that has moved, or that has another number, is then
disconnected. `fingerprints.disconnected` compares the two versions, for the units and body styles
that are placed, and `audit` reports `symbol-changed`. It is a warning, because the design is right
until somebody updates it. KiCad's libraries are large, so they are only read if the design has pins
that the release here doesn't have.

The board says which of these pins matter. One without a net has nothing to lose. One that now lies
on another pin of the same net keeps its connection, such as the ground pins of KiCad's crystals.
To check the warnings, the 100 most-starred KiCad projects and 150 others were updated the way
KiCad does it, and KiCad wrote their netlists before and after. 141 of 153 warnings came true, and
wherever kt was silent although a pin lost its net, the board had no pad for that pin.

At the level `sealed`, `seal` takes such a symbol from the design: from the project's own copy if that
fits, and else from the sheets. For a footprint it does so at both levels. No library has the version
of the board, most often because somebody changed it there, and it is rare enough that `portable`
still changes little. The limits:

- If the design has two versions of the part, neither fits both, so KiCad's stays.
- What somebody changed in KiCad's library here stays too, and so does every library of the user's
  own. It may be a correction that the design doesn't have yet.
- If the board's copy only lacks a pad, KiCad's version stays. The board may be out of date, and then
  `audit` asks for that very update.

**Without a datasheet file** nothing says which package was meant, so a check may only
report what is wrong for nearly every part:

- `pad-without-pin` is a warning because many symbols leave out pins that the maker doesn't
  connect. A datasheet file that calls such a pin `NC` silences it. It only looks at chips and
  other active parts, and at pin headers with more contacts than their symbol. Plugs, switches
  and coils have tabs and contacts that are often left open. In 150 public projects, leaving
  them out took away 32 of 49 warnings and none of the useful ones. Pads that only hold a part,
  called `MP…`, `MH…` or `MECH…`, don't count, and neither does one that somebody connected on
  the board.
- `reversed-diode` looks at KiCad's own diode and LED footprints only, because their pad 1 is
  always the cathode. Other people's footprints may number them the other way.
- `mirrored-footprint` is a warning, because a few real packages do count clockwise. Some of
  KiCad's own footprints do so without saying it, and people copy them into their own
  libraries. So kt first looks at KiCad's footprint of the same name, in whatever library. Pads
  much larger than most are left out, because the tabs of a plug say nothing about its numbering.

**All units of a part are one part.** An op-amp can have its amplifiers on one sheet and its supply
on another, and an edited unit has a symbol copy of its own. KiCad joins them by their reference
and takes the footprint from any unit that has one, so kt does the same.

**What a part is called.** A sheet can belong to two projects, or lie in one project several times,
and each place has references of its own. They are in `instances`, beside the path that leads to the
place, while the field `Reference` has whatever KiCad showed last. So kt follows the paths from the
root sheet. If a sheet lies in several places, it takes the name in the field, or else the first one.
In 241 public projects every name is one that KiCad's own netlist has too. The field alone was wrong
in 8 of them.

**The footprint a symbol asks for** when somebody places it again comes from its library, not from
the older copy in the sheet. That copy only counts while the library isn't here, because `seal`
takes the symbol from there. KiCad's own symbols are left out: a new KiCad has new names for some
footprints, and its symbols ask for those.

**Forgotten sheets.** A folder can hold two projects, earlier versions and empty sheets. None of
these is worth a warning. kt recognises earlier versions by the name of their folder, such as
`old`, `archive` or `backup`.

**The datasheet file is the second opinion.** kt must never write it, not even as a draft:
a file made from the symbol always agrees with the symbol. The MCP instructions tell
agents the same, and `prepare_audit` doesn't say what the symbol calls its pins. For the same
reason no message may call a part correct. It was only compared "against a datasheet". Such a
file is mostly work for an agent, so the docs show it as a step of the MCP server. Somebody who
copies a pin table by hand has already compared it.

**Which parts are worth it.** `core.worklist` leaves out what KiCad ships as a pair, also when
`seal` has copied it, and parts with fewer than three pins. General symbols such as `Q_NMOS_GSD`
are on the list although they are KiCad's, because only the datasheet says whether the ordered
transistor has that order of pins. So are symbols whose copy in the sheet has pins that KiCad's
never had, because "Edit Symbol" in the schematic keeps KiCad's name. A sheet also keeps an old
symbol of KiCad's, so `data/symbols-before-10.json.gz` has the pins of KiCad 8 and 9. Without it the
list had twice as many of these symbols. For the 155 boards in 149 public projects, the list has 4
parts in the middle and 51 at most.

**Which part a file is about.** `datasheets.PartNames` decides it for `audit` and the list alike.
A wrong answer is worse than none: `NMOS.json` once counted for two transistors with their gates on
different pins, and the second one passed without a word. So a name only counts if it can mean one
part here. The maker's number is the best one, because the table has to be the one for the exact
part. Then come the value, which people read, a shop's number, and the symbol. If two parts could
have the same name, the one with the order number gets it before the one with the value, and that one
before the one with the symbol. Otherwise none of them does. What is left then is the value and the
symbol together.

Symbols with the same value are one part if they share a number of the maker, or a shop's number
unless their numbers of the maker differ. One without any number belongs to the only numbered part
with its value and its symbol, but if there are several, it stays alone. A field for an alternative
or an earlier part isn't an order number, and neither is one such as `LCSC Rotation Offset`. A number
of LCSC or JLCPCB has to look like `C20917`, because people also write packages into these fields.

**The circuit in short form.** With kt an agent found the mistakes in a design neither faster nor
cheaper, because `audit` only compares a part with its datasheet. To see what a part is connected to,
every agent first wrote its own netlist reader. `circuit` replaces that:

- The text names the other end of each resistor. A list of nets has the pins, and its reader has to
  go through the whole list for every part.
- `circuit` is the only command that needs KiCad. Which wires and labels belong together follows
  rules that change between its versions, and a wrong net would be worse than none.
- `kicad-cli` writes a `.kicad_prl` file even when it only exports, so it works on a temporary copy
  of the sheets. It says nothing when it can't find a sheet, and simply leaves its parts out. That is
  why the copy also has the links that lead to a sheet.
- The board is compared by the pads that belong together. KiCad makes up a name for each net
  without one, and older versions made up others.
- It says what isn't KiCad's own, because that is where wrong pins are. It never says that a part is
  right.
- An older version of KiCad had other pin types and other shapes of pads. That doesn't matter here, so
  a symbol of KiCad's gets a note only if a pin has the name of another one or is missing, and a
  footprint only if a pad is missing or a lead would miss it. In 241 public projects that left 26
  symbols instead of 185, and footprints on 8 boards.

**Pin names.** A name that belongs to another pin is an error. A name that isn't in the
datasheet at all may be a synonym, so it is a warning and a person decides. Two grounds or
two supplies that a symbol doesn't tell apart are a warning too, unless they really are
exchanged. KiCad's op-amps have no name on their outputs. Such pins are right when all others
are, so they are only reported when several kinds of pin have no name. New spellings belong
into `core.pin_names`, with a test for a pair that must stay different.

A thermal pad has many names, and all of them count as one. Most of KiCad's symbols call it
after the ground that it is soldered to, so that is fine as well. Any other name there gets
the same treatment as on a signal pin. If kt skipped thermal pads altogether, a symbol with
`VIN` on the pad and the pad's name on the input would pass.

If the file gives the pad a second name, as in `VOUT/EP`, that name counts, and a ground is
wrong there. On some regulators the pad is the negative input, so a symbol that calls it `GND`
shorts the supply. That is an error if the file has a ground on another pin, whether `GND`,
`AGND` or `AVSS`, and a warning if not. A symbol that only says `EP` claims nothing and stays
fine.

**Packages.** Every source draws a package's pads a little differently, so two pads are only
asked how much of the smaller one's area they share. Each counts as an upright rectangle, as
wide and as high as the pad is through its middle:

| Shared part of the smaller pad | Verdict |
|---|---|
| 75 % or more, and the middle of the package's pad is covered | same place |
| 60 to 75 % | warning |
| less | error |

- Different drawings of one package nearly always share 75 %: KiCad's variants for hand
  soldering, long pads and thermal vias, the same footprint in other libraries, and the parts
  of converters.
- Packages that people confuse share less, unless one part also fits on the pads of the
  other, as an 0805 does on those of an 0603.
- Sizes matter much less than places. A pad gets a warning below half the length or width,
  and a hole may be 0.2 mm narrower than KiCad's.
- A footprint may be turned in quarter steps and moved. It is laid where most pads fit.
- Thermal and mounting pads have many names. A pad whose name the package doesn't have may
  stand in for one that is missing, but never for one that is in the wrong place. Otherwise
  a footprint with six pads passes as the one with five. A thermal pad may also carry the
  number of a pin that is in place, such as the ground pin. Whatever its name, a pad needs
  the size and the hole.
- Some makers cut off the middle lead of a power part and only solder its tab. So a second,
  much smaller lead without copper is a warning. More pads with a name that the package has
  are fine, because they are the same connection.

`tests/test_kicad_footprints.py` holds these limits in place with KiCad's own footprints. Run
it before and after you change one.

## Fit policy

`hand-solder` is a convenience profile, not a component qualification model.
Every invocation prints its limitations. Custom capacitor rules require:

- parseable positive thresholds;
- unique ascending thresholds;
- exactly one final catch-all;
- non-empty `Library:Footprint` IDs at the CLI boundary.

Only empty, on-board, non-DNP resistors and generic non-polar capacitors are
eligible. Existing footprints are immutable. Inductors and polarized capacitors
remain human decisions.

## Terminal UI

Every result has the same shape, so people find what they need without reading all of it.
`commands/layout.py` draws the shape, and `commands/findings.py` turns findings into lists:

| Part | Rule |
|---|---|
| Headline | the project's name in bold and one verdict in colour |
| List | a bold title, its contents two columns in, the entries in one column; each name once, in the order people count |
| Message | one sentence where a name isn't enough |
| Warning | like any list, but last and with a quiet `warning` behind its title |
| Note | quiet, one sentence |
| Next step | the command in green and what it does, only if it helps with what was found |
| Long list | 12 names or 8 messages and how many more there are; `--precise` shows every message |
| Width | at most 100 columns; a long line goes on below its own start, but stays whole in a file |

Colour never says anything that the words don't say. There are no emoji and no check marks.
`NO_COLOR`, `--color`, `--theme` and the palettes for dark and light terminals are part of the
public behaviour. `row` and `name` of a `Diagnostic` only serve the lists; the JSON output has the
whole message instead.

The help pages have the same shape. `Explained` in `commands/overview.py` writes the usage line and
the arguments itself, because each version of Typer writes them in another way, and a new user gets
the newest one.

When `seal` has copied something and nothing is left to fix, a fern grows beside the result for
1.4 seconds. Any key ends the movement and still reaches the shell. A file, a window without room
for a whole fern and `"fern": false` get the words alone.

The curses browser remains a thin view over the pure navigation state in
`core/browse.py`; symbol transfer belongs in workflows rather than the UI loop.
`compose` in `commands/view.py` makes a whole page as plain data, so tests can read it without
a terminal. The curses loop only paints pages and passes keys on.

- Text keeps the terminal's own colours, because kt can't always tell a dark background from a
  light one. Only the fern, the marks and the pins of a drawing are coloured.
- The list and the drawing of a part always cover the fern. It needs 64 columns and 16 rows, so a
  small window shows only the list. It stands still after 90 seconds without a key, and then kt
  uses no processor time at all.
- Only Enter copies. The right arrow opens folders, and Enter while typing a search goes to the
  list first, so nobody copies a part that they haven't seen selected.
- A symbol that can't be drawn leaves out the picture and never stops the browser.
- Without a project around, the browser opens all the same, and Enter on a part asks for the project
  that it goes into. A row that leads nowhere doesn't offer Enter.

Drawings of parts follow one set of rules, so that all parts look like one family. They are the
same for every symbol, and `tests/test_sketch.py` and `tests/test_strokes.py` hold them:

| What | Rule |
|---|---|
| Grid | one row for 2.54 mm and one column for 1.27 mm, like the grid of KiCad's symbols |
| Pin | 4 characters beside the body, 2 rows above or below it; `o` where it is inverted |
| Number | outside, one blank from the pin, quiet |
| Name | inside, one blank from the outline, in the text colour |
| Level line | `-` in every column |
| Flat slope | one character in every column, by its height in the row: `'` `-` `.` `_` |
| Steep slope | one character in every row, by its lean: `/` `\|` `\` |
| Tip | `<` or `>` where a sharp corner points sideways |
| Arrowhead | `^` `v` `<` `>`, one character |
| Plus and minus | one character |
| Coil | `)` or `(` in every row, `.--.` or `'--'` when it lies |
| Box with pins | one row for each pin, blank rows between groups, at least 17 columns wide |
| Other shapes | enlarged by a whole number, at most 4 times, up to about 23 columns and 9 rows |
| Close labels | step outward like stairs, so none touches another or a line |
| No room | the text is left out and pins are counted (`... 6 more`), nothing is squeezed |

Beside the list, everything has a fixed place: a stage for the part, a caption of five rows under
it, and the root of the fern to the right of both. The stage with two columns and one row around
it is the clear space of the part. No leaf enters it. `stand` in `core/fern.py` picks the largest
pose that fits beside it, and every leaf gets the length that stays inside the room in any wind.
So the fern is never cut off: it bends over the part, stands beside it, or stays small.

`commands/welcome.py` uses the same page and fern for what `kt` shows without a command. The words
are there from the first moment, and the fern takes less than two seconds. A key ends it at once.
kt only notices the key and doesn't read it, so what somebody types meanwhile reaches their shell.

## Quality gate

Set up:

```bash
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

Before merging:

```bash
.venv/bin/ruff check src tests tools
.venv/bin/ruff format --check src tests tools
.venv/bin/mypy src
.venv/bin/pytest --cov --cov-report=term-missing --cov-fail-under=75
.venv/bin/python -m build
.venv/bin/twine check dist/*
```

If you use [pre-commit](https://pre-commit.com), `pre-commit install` runs both ruff steps
before every commit.

Mypy runs in strict mode. CI covers Python 3.10, 3.12, and 3.14 on Linux, adds a
macOS 3.12 gate, runs the tests on Windows, and builds the distribution on the newest Linux
interpreter. The tests write their files without naming an encoding, so on Windows they need
`PYTHONUTF8=1`. kt itself names it everywhere.

Tests should prefer real minimal S-expression fixtures over mocked call graphs.
The highest-value regression corpus includes:

- arbitrary valid formatting and escaped strings;
- missing definitions despite present registrations;
- malformed and multiline library tables;
- namespaced external sources coexisting with their complete global libraries;
- migration of recognized legacy shadows with automatic recovery backups;
- preservation of deliberate project-local libraries;
- project aliases whose nickname differs from filename;
- custom KiCad variables and broken shadow entries;
- directory/unpacked vaults and duplicate symbol ambiguity;
- conflicting same-name definitions and mixed file-format versions;
- stale writes, lock files, path escapes, links, rollback, and unique backups;
- refusals that leave the project byte-for-byte unchanged;
- end-to-end command flows;
- browser transfers preserving nested source identity;
- footprint source namespacing across schematic and board references;
- project/global footprint provenance and missing definitions;
- stock, project-contained, embedded, unresolved, and external model paths;
- files that KiCad itself can't load, each next to a variant that it can;
- wrong parts, each next to the closest right one that must stay silent;
- idempotent custom-model copying and board-only mechanical models;
- a footprint and its models in every place where people keep them, and one that isn't there;
- parts whose library is lost, from every kind of placement, and those that no copy can replace.

`tests/conftest.py` gives every run an empty home folder and KiCad profile, and
its `workspace` fixture builds a project beside a machine's own libraries.

When available, validate generated libraries with the installed KiCad CLI as an
additional integration authority. It saves its settings again on every start,
even for `version` or `--help`, so point it at a scratch profile:

```bash
export KICAD_CONFIG_HOME=/tmp/kicad-profile
kicad-cli sym export svg -o /tmp/terrarium-check library/Foo.kicad_sym
kicad-cli sch erc board.kicad_sch
```

`tests/test_kicad_cli.py` seals small projects and lets KiCad judge them.
`kicad-cli` exits with 0 even when a library is missing, so the tests read its JSON
reports and compare netlists. They are skipped where KiCad isn't installed, like
`tests/test_kicad_footprints.py`. The `kicad` CI job runs both in KiCad's own container
image; its `KT_TEST_KICAD` variable names the version that has to be there, so the job
can't pass by skipping.

To run them with a KiCad that isn't installed, such as a release candidate on a mounted
disk image, put its `kicad-cli` first in `PATH` and set `KT_TEST_KICAD` to what
`kicad-cli version` prints. For 11.0.0-rc1 that is `11.0.0`. `tests/fixtures/kicad11` holds
projects saved by that release candidate, so the new formats are also tested without KiCad.
Save them again with the final release, and build `data/kicad-11.json.gz` again from its tags.

Two differences from KiCad 10 matter here. KiCad 11 wraps each footprint file in
`kicad_footprint_lib`, which holds the version. Its DRC also reports `lib_footprint_mismatch`
for some footprints that KiCad 10 accepts, in projects that kt never touched as well.

`seal` refuses KiCad 11 pin maps because KiCad looks a map up by the footprint's
`Library:Name`, which sealing changes. Without the match, pins connect to pads of the
same number, and neither ERC nor `verify` would notice. `audit` can't tell either which
pad a mapped pin belongs to, so it says that it didn't compare them.

## Release discipline

- Keep `pyproject.toml` and `kicad_terrarium.__version__` synchronized.
- Update `CHANGELOG.md` for user-visible behavior.
- Build both wheel and sdist and run `twine check`.
- When KiCad releases new libraries, rebuild the lists of its own parts with
  `tools/list_stock_libraries.py`. It reads the official repositories. An installed KiCad
  isn't a safe source, because people edit its libraries. The lists also name 3D models that
  don't exist: 47 % of the footprints in KiCad 10.0.9 ask for one, so a missing model there is
  normal, and any other name is somebody's own model. Without a list for a KiCad version
  `seal` refuses its projects, so a new major version needs one before kt supports it. After
  a change in `core/fingerprints.py` write all lists again; a test fails until you do.
- `docs/ci.md` is run by `tests/test_docs.py`, except for the download in its second script.
  Follow `docs/jlc2kicad.md` by hand with real converter output before a release, because the
  converter's format can change.
- The README's pictures show a real board, real folders and a real session of an agent. Draw
  them again when a command or a folder gets another name. Each has a dark and a light version,
  because GitHub can switch between them. PyPI only shows the light one.
- PyPI shows the README without its folder, so its links and pictures need full addresses.
- Do not commit `build/`, `dist/`, egg-info, caches, demo projects, lock files,
  or user configuration.

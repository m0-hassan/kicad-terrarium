# Commands, options and exit codes

| Command | Purpose |
|---|---|
| `init` | Choose your vault and the folders with your projects |
| `browse` | Walk through the vault and your projects, look at a part, and copy it with a few keys |
| `list` | List projects, libraries, or symbols without opening KiCad; `--all` adds backup copies |
| `pluck` | Copy a part into a project |
| `sprout` | Copy a part into the vault, from a project, a library or a download |
| `scan` | Show the libraries and symbols that a project uses |
| `fit` | Fill in empty footprints of resistors and capacitors by fixed rules |
| `circuit` | Show what every pin of every part leads to, in short form |
| `audit` | Check that symbols, footprints, datasheets and connections fit together |
| `seal` | Copy used symbols, footprints, and 3D models that others don't have into the project |
| `verify` | Check that every used symbol, footprint, and 3D model is in the project or comes with KiCad |
| `mcp` | Give an AI agent the checks and previews as tools |

A part is a symbol [with its footprint and its 3D model](settings.md#what-a-part-brings-along).
`kt seal --help` and the like list every option of a command.

## Options that several commands share

- **The project.** `scan`, `fit`, `circuit`, `audit`, `seal` and `verify` take the project's folder or
  its top `.kicad_sch` file. Without it they use the project in the current folder. `browse` works in any
  folder, and outside a project it asks which one a part goes into.
- **`--dry-run`** shows what would change and writes nothing. Every command that writes has it,
  except `browse`, where Enter copies the part at once.
- **`--level`** says how much has to be inside the project, for `seal` and `verify`. See
  [below](#the-levels-portable-and-sealed).
- **`--precise`** shows more: every symbol for `scan`, every part for `fit`, and the full message
  of every finding for `audit` and `verify`.
- **`--json`** prints one JSON object instead of text. Every command except `init`, `browse`, and
  `mcp` has it. [The JSON output](json.md) lists the fields and the problem codes.

The options for [colours](settings.md#colours) go before the command, as in
`kt --color never audit`.

## Exit codes

They are the same for every command, so scripts and CI can rely on them:

| Code | Meaning |
|---|---|
| 0 | done; there may be warnings |
| 1 | `verify` or `audit` found a problem, or `seal` finished but left one it can't fix |
| 2 | kt couldn't go on, for example because of a wrong path, a bad setting, or an unsafe change |
| 130 | stopped with Ctrl-C; a change that wasn't finished is undone |

## Which parts `scan` and `audit` look at

Both count a part once for each schematic file, also when the design uses the same sheet several
times. For `audit`, all units of a part are one part. It leaves out what doesn't go on the board and
what isn't fitted (DNP), also if a whole sheet is set so. Once a part is on the board, the board's own copy of the footprint counts,
because that is what gets made.

## The circuit in short form

`kt circuit` writes a design down so that you or your agent can compare it with the datasheets
without opening KiCad:

```text
U6 MP1584EN, SOIC-8_3.9x4.9mm_P1.27mm (symbol MP1584EN:MP1584EN)
  1 SW (out): C17 100nF > U6.8 BST, D5.K SS34 > GND, L1 22u > +5V
  2 EN (in) = PWR_EN: R14 100k > +12V, U2.17 PB8
  4 FB (in): R15 211k > +5V, R16 40.2k > GND
  open: 5 NC
```

- Each line is one net with the pins of this part on it, the net's name behind `=`, and what else is
  on it behind `:`. `>` goes on to the other end of a resistor or another part with two pins.
- `(in)` and `(out)` are the directions that the symbol gives its pins. For diodes and electrolytic
  capacitors the text has the side: `D5.K` is the cathode of D5.
- A note in brackets says that the symbol or the footprint isn't exactly KiCad's own.
- Long nets such as the supplies come at the end, each with everything on it. A net has the name of
  its label. If two nets have the same one, the name of the sheet comes before it.
- KiCad's netlist mixes up parts that have the same reference, so kt names them and leaves them out
  until you annotate the schematic.

Above the parts are the results of KiCad's own rule check (ERC), what is different on the board, and
the texts on the sheets. On the 100 most-starred KiCad projects this has 9 kB (median), and the
schematic files have 360 kB. `kt circuit . U6 L1` shows only these two parts, and `kt circuit . +5V`
what is on this net. This is the one command that needs KiCad itself, because only KiCad knows for
certain which wires belong together. It gets temporary copies of your project and your settings, so
both stay as they are.

## How long the commands take

On the [100 most-starred KiCad projects](seal.md#how-many-projects-have-this-problem) and a Mac with
an M4 chip:

| | half of the projects | 90 of 100 | the slowest |
|---|---|---|---|
| `verify` | 0.4 s | 1.0 s | 2.8 s |
| `audit` | 1.1 s | 2.3 s | 5.0 s |
| `circuit` | 2.0 s | 3.3 s | 5.2 s |

Most of the time for `audit` and `circuit` is KiCad's own program, which works out the connections.

## Can `audit` be wrong?

Yes, although the same files always get the same answer. The files don't say everything: that a part
is beside the board on wires, that a chip stands for a module, or why somebody left out a contact. So
an error is only what kt knows no harmless reason for. If it knows one, the message is a question at
the end, under "what kt can't tell". Every message says what differs and where, and the decision is
yours.

In December 2026 we tried it on 474 KiCad projects from GitHub that kt had never seen, all with fewer
than ten stars. Boards that many people use have been corrected already, so there is little left to
find in them. AI agents that didn't know kt's rules checked the messages with the files, the board
and the datasheets. If a project had the same message several times, they checked one of them.

| | checked | a real mistake | true, but it made no difference | false |
|---|---|---|---|---|
| Errors | 50 | 44 | 5 | 1 |
| Warnings | 15 | 11 | 3 | 1 |
| Questions | 30 | 19 | 9 | 1 |

One question stayed open, because the files didn't say enough. KiCad's own checks don't report 42 of
the 74 real mistakes: a transistor whose pins are in another order than in its package, a chip with
supply and ground swapped, an LED that is the wrong way round. For 387 of the projects `audit` had
nothing to say, and for 12 it only said which parts it couldn't compare. That doesn't mean that they
have no mistakes, only that kt found none. How many it misses, this doesn't tell.

Where a message made no difference, the design had a reason that kt didn't see. One board has a red
LED that is the wrong way round on purpose: it lights up when somebody swaps the two wires of the
supply. On another, somebody drew a single transistor with the symbol of a double one, so two of its
pins have no pad. One error was false: a diode doesn't short the supply, as kt said, but protects the
board when those wires are swapped. We have corrected what we could since then, and other projects
will have other surprises. If you find one, please [open an
issue](https://github.com/m0-hassan/kicad-terrarium/issues/new/choose).

## The levels portable and sealed

KiCad's own parts are on every computer with KiCad, so a project doesn't have to bring them along.
The level says whether it does:

| | `portable`, the default | `sealed` |
|---|---|---|
| `seal` copies | only parts that don't come with KiCad | every used part |
| Changed in the project | few lines, often none | every line that names a copied part |
| The next big KiCad version brings | its own versions of KiCad's parts | the same parts as now |

Take `sealed` for an archive, or for a product that somebody has to change years from now. KiCad's
libraries change: a new major version removes some footprints and gives others new pads, and symbols
get other pins or move from one library to another. A sealed project keeps the parts it was made
with, also [those that KiCad has changed](seal.md#parts-that-kicad-has-changed) since then. A
portable one can get the full copy later: seal it again with `--level sealed`. Use the same level
for `seal` and `verify`.

**How kt knows KiCad's own parts.** `portable` goes by the names in KiCad's official libraries:
those of 10.0.0 to 10.0.9, or of the first release candidate for a project saved by KiCad 11. The
lists come with kt, so `verify` doesn't need KiCad. `seal` leaves a library out only if each
release on the list has every part you use from it. It still copies a library of your own that
merely has the name of one of KiCad's, and a footprint that you [changed on the
board](seal.md#footprints-that-you-changed-on-the-board).

**If you changed one of them.** KiCad can also save into its own libraries, and then only your
computer has that version. So if a file there was saved after KiCad was installed, `seal` and
`audit` compare the pins and pads of the parts you use with KiCad's. `audit` reports a part that
differs, and `seal` copies it. `verify` can't notice this, because it only reads the project.

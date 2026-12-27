<p align="center">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/logo.webp" width="300" alt="A circuit board on a round bed of moss. Its small display shows a fern and the word terrarium.">
</p>

<h1 align="center">kicad-terrarium</h1>

<p align="center">
  <b>Your KiCad project, complete on any computer.</b><br>
  A CLI and MCP server that checks and seals your PCB design, for you and for your AI agent.
</p>

`kt` checks a KiCad project before you order the board or share it. Is every part right, also the
ones that you or an AI model drew? And is every part in the project, or are some only on *your*
computer? Those it copies in. It is for everyone who shares KiCad projects: with a team, a client,
a manufacturer, or the whole open-source hardware community.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/seal-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/seal-light.webp" alt="One board, two halves. On the left, kt verify marks the parts that come from the folder ../parts. On the right, after kt seal, the parts are in library/terrarium.">
</picture>

- **`kt audit`** checks that symbols, footprints and datasheets agree, and looks for common wiring
  mistakes. It finds missing pads, wrong packages, swapped pins and a reversed LED.
- **`kt seal`** copies the parts that only you have into the project. `--dry-run` shows the changes
  first, and the old files stay as backups.
- **`kt verify`** says whether anything is missing on other computers: symbols, footprints or 3D
  models.
- **`kt circuit`** writes down what every pin leads to, so your agent can compare the whole design
  with the datasheets.
- **`kt browse`** walks through your own library of symbols, footprints and 3D models. A few keys
  put a part into your project.
- **`kt mcp`** gives your AI agent all of this. The agent finds a mistake, fixes it, and checks
  again.

kt works on your computer and uploads nothing: no account, no cloud.

> **Beta.** When kt can't be sure that a change is safe, it doesn't make it and tells you why.

## Why kicad-terrarium?

**Most boards need parts that KiCad doesn't have.** Somebody draws them, downloads them, or lets an
agent draw them: at least 94 of the [100 most-starred KiCad projects on
GitHub](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#how-many-projects-have-this-problem)
use such symbols or footprints. KiCad checks your wiring and your layout, and a part with the wrong
footprint can pass both. Then you find out when the boards arrive. `kt audit` looks before you order.

**AI agents are starting to design hardware.** An agent that writes code has a compiler and tests
that tell it at once what is wrong. kt does that for the parts of a board. The agent draws a symbol,
a footprint and a 3D model, checks them with `audit`, corrects what is wrong, and seals them into the
repository. When a small model [drew 22 chips from their
datasheets](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/agents.md#draw-a-part), seven
footprints were wrong, and six of these were mirror images. KiCad doesn't notice that, and `kt audit`
does. Larger models drew theirs right.

The MCP server knows what a healthy hardware project looks like, so your agent doesn't have to work
that out from megabytes of KiCad files. [In tests with ten projects
each](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/agents.md#what-it-saves), a small
model made a project complete in a quarter of the time and checked a design in little more than
half. A large one saved a quarter of the time on both. They found as many mistakes as without kt.

**KiCad doesn't warn you on your own computer.** All your libraries are there, so it finds
everything. The next person who opens the project gets the warnings, can't update those parts, and
sees a board without some of its 3D models. `kt verify` shows you what is missing first, and `kt
seal` puts it into the project.

**Open-source hardware can work like open-source software.** Find a board, clone it, change it, and
send the improvement back. That needs every part in the repository, and today a library or a 3D
model is missing in 67 of the same 100 projects. If the parts are right and all of them are there,
others can build on your design, reuse a good footprint, and fix a mistake once for everyone. `kt
audit` and `kt seal` get a design ready for that, whether you drew it or your agent did.

**Libraries are the boring part.** Nobody designs boards to look for a footprint or repair the path
of a 3D model. With kt you build your own library of parts that you trust, walk through it in the
terminal, and get back to the interesting work.

**KiCad's libraries change.** New versions rename and remove parts, and 39 of the same 100 projects
ask for one that is gone. kt tells you which, and [brings it
back](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#parts-that-no-library-here-has)
if your schematic or board still has a copy. Other parts got new pin positions or numbers. In 45 of
the 100, updating the symbols takes at least one pin off its net, and `kt audit` tells you [which
ones](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#parts-that-kicad-has-changed)
before you do it.

Why the name? A terrarium has everything it needs inside its glass.

## Install

You need Python 3.10 or newer and [pipx](https://pipx.pypa.io). kt works with projects of KiCad 10
and 11, on macOS and Linux. Windows is new: everything but `kt browse` runs there, but few people
have tried it yet.

```bash
pipx install kicad-terrarium
kt
```

## Check a project

```bash
cd path/to/your/project
kt verify                 # is every part in the project, or does it come with KiCad?
kt audit                  # do symbols, footprints, datasheets and wiring fit together?
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/audit-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/audit-light.webp" alt="The symbol of an OPA320 above a SOT-23-6 footprint. Five pins lead to five pads. Nothing leads to pad 6.">
</picture>

This symbol is for a chip with five pins, and the footprint for one with six. KiCad doesn't report
it, because every pin has a pad. `kt audit` asks whether that is the right package, and once your
agent has noted the datasheet, it knows. It also finds:

- pins without a pad, diodes that would be fitted backwards, and chips whose pads run the wrong way
  round;
- a symbol of your own whose pins are elsewhere than in KiCad's symbol for the same part, and a
  transistor whose pins are in another order than in its package;
- connections that KiCad's rule check lets pass: supply and ground mixed up, SDA and SCL swapped, an
  LED or a capacitor the wrong way round, a USB-C socket without its resistors. For these it asks
  KiCad itself, so KiCad has to be installed.

What it can't know for certain it asks, instead of calling it wrong. AI agents that didn't know kt
checked the errors that it found in 472 projects from GitHub. Of 62 different ones, [47 were real
mistakes](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/commands.md#can-audit-be-wrong),
13 made no difference, and 2 were wrong. KiCad's own checks don't report most of these mistakes.
Swapped pins mostly show only in the datasheet, so for those [your agent reads it
first](#let-your-ai-agent-do-it).

## Seal it

```bash
kt seal --dry-run         # shows what will change, and where each part comes from
kt seal
```

The parts that only you have are now in `library/terrarium/`, and the project uses these copies.
This includes a footprint that you changed on the board, such as a display with its holes moved, so
that the next update from KiCad's library can't move them back.

Your board stays the same. We sealed 252 public boards, and [KiCad made the same Gerber and drill
files](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#does-a-seal-change-the-board)
for each of them before and after.

KiCad [can collect parts too](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#what-kicad-can-do-itself),
in several steps and in two editors. Somebody has to click through them, because KiCad's command
line can't do it, and the symbol export can end without saving anything and without telling you.
`kt seal` is one command, for you or your agent. It says at the end whether something is missing.

KiCad's own parts stay outside, because everyone who has KiCad has them. But a later KiCad version
can change or drop them. For an archive, or a product that has to last for years, `kt seal --level
sealed` copies them too. [What the two levels are good
for](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/commands.md#the-levels-portable-and-sealed)

## Build your own library

A vault is a folder with the parts that you trust: symbols with their footprints and 3D models. `kt
browse` walks through it, shows you each part, and puts it into your project:

<p align="center">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/browse.webp" width="697" alt="kt shows its first commands while a fern grows over its name. Then a walk through kt browse. Folders of a vault on the left, a drawing of the selected part with its pins on the right, and a fern around it that moves in the wind. A search for opa finds an amplifier, and Enter copies it into the project, with its footprint and its 3D model.">
</p>

```bash
kt init                                  # choose a folder for your vault
kt sprout OPA320 --library amplifiers    # from this project into your vault
cd path/to/another/project
kt pluck OPA320                          # from your vault into this one
```

In a terminal that can show pictures, such as Ghostty or Kitty, the drawing is a sharp one. All
others get it in lines and dots, as above.

Its footprint and 3D model [come
along](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/settings.md#what-a-part-brings-along),
unless KiCad has them anyway. `sprout` also takes a part from a download or from somebody else's
project. In your vault it belongs to your library, whatever its old one was called. So a good part
has to be drawn only once.

A project gets a copy of its own. If you change the part in your vault later, a finished project
stays as it is.

## Let your AI agent do it

`kt mcp` gives an agent the checks as tools. It needs Python 3.11 or newer. For Claude Code or
Codex:

```bash
pipx install --force "kicad-terrarium[mcp]"
claude mcp add --scope user kicad-terrarium -- kt mcp
codex mcp add kicad-terrarium -- kt mcp
```

Then ask in your own words:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/agent-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/agent-light.webp" alt="Check the board before I order it. The agent calls prepare_audit, reads four datasheets, calls verify and audit, and answers: Don't order it yet, U303 and U304 have the wrong footprint. Fix the op-amps and check again. It changes two footprints, calls audit, and answers: The op-amps are fixed. Lines lead to the two parts on the board.">
</picture>

This is a real session, shortened. The tools lead the agent through the work:

1. `circuit` shows what every pin leads to. The agent compares that with the datasheets, because
   `audit` only knows the common mistakes in the wiring.
2. `prepare_audit` names the parts that need a closer look. The agent notes their pins and package.
3. `audit` compares the symbol and the footprint with these notes, and checks the wiring.
4. The agent fixes what is wrong and checks again.
5. `verify` and `kt seal` make the project complete.

The notes stay in the project, so every later `kt audit` compares the parts again, with or without
an agent.

[Use kt from an AI agent](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/agents.md)
lists all tools and the settings for other agents. kt itself sends nothing anywhere. Your agent
sends what it reads, also names and paths from your project, to the company that runs its model.

## Check every push

[This GitHub Actions workflow](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/ci.md)
fails when a push uses a part that others don't have, and shows the problem on the file it belongs
to. It doesn't need KiCad.

## Is it safe?

`verify` and `audit` never change a file. The commands that do, such as `seal`:

- show every change first if you add `--dry-run`;
- keep the old version of each file beside it, as `board.kicad_sch.bak`, so you can [undo a
  seal](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#undo-a-seal);
- finish completely or not at all, so an error never leaves you with half a change;
- stop and tell you why if something isn't clear, for example if KiCad has the project open or two
  libraries define the same part differently.

[How `seal` and `verify` work](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md)
has the details.

## What kt doesn't do

- It doesn't choose or download parts.
- It doesn't choose a license for your design, and doesn't know that of a part. Some vendors don't
  let you publish their symbols or 3D models, so look at their terms before you do.
- It doesn't replace KiCad's ERC and DRC, or an engineer who looks at the design.
- It can't take parts out of database or HTTP libraries. It stops and says so.

## Supported KiCad versions

kt is for KiCad 10 and 11. Sealed projects are checked with KiCad itself: same nets, and no missing
library in its reports. For KiCad 11 this was done with its first release candidate, on a Mac; the
final version isn't out yet, and kt is a beta until it is.

## Try it on a sample

The repository has a small board that borrows a resistor from a folder outside the project:

```bash
git clone https://github.com/m0-hassan/kicad-terrarium.git
cd kicad-terrarium/examples/borrowed-parts/project
kt verify
```

```text
  board isn't complete

  missing on other computers
    symbols      Parts
    footprints   Parts

  kt seal        copies them into the project
```

After `kt seal`, `kt verify` says:

```text
  board is complete

  symbols        1
  footprints     1
```

## More

- [All commands, options and exit
  codes](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/commands.md)
- [How `seal` and `verify`
  work](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md)
- [Vaults, `fit` and the settings
  file](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/settings.md)
- [Compare parts with their
  datasheets](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/datasheets.md)
- [Use kt from an AI agent](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/agents.md)
- [Check every push with GitHub
  Actions](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/ci.md)
- [From an LCSC part number to a sealed
  project](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/jlc2kicad.md)
- [The JSON output](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/json.md)

If kt is wrong about your project, please [open an
issue](https://github.com/m0-hassan/kicad-terrarium/issues/new/choose). To work on kt itself, start
with [CONTRIBUTING.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/CONTRIBUTING.md).

[MIT license](https://github.com/m0-hassan/kicad-terrarium/blob/main/LICENSE). Made by
[Mo Hassan](https://m0hassan.xyz).

<p align="center">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/logo.webp" width="300" alt="A circuit board on a round bed of moss">
</p>

<h1 align="center">kicad-terrarium</h1>

<p align="center">
  <b>Your KiCad project, complete on any computer.</b><br>
  A CLI and MCP server that verifies and seals your PCB design in one repository.
</p>

A KiCad project uses symbols, footprints and 3D models from libraries on *your* computer. `kt` finds
the ones that other people don't have, copies them into the project, and checks that nothing is
missing. It also tells you when a symbol, its footprint and the datasheet don't agree. It is for
everyone who shares KiCad projects: with a team, a client, a manufacturer, or the whole open-source
hardware community.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/seal-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/seal-light.webp" alt="One board, two halves. On the left, kt verify marks the parts that come from the folder ../parts. On the right, after kt seal, the parts are in library/terrarium.">
</picture>

- **`kt verify`** checks that every symbol, footprint and 3D model in your design is in the project
  or comes with KiCad.
- **`kt audit`** checks that every symbol fits its footprint, and both the datasheet. It finds
  swapped pins, missing pads and wrong packages.
- **`kt seal`** copies the missing parts into the project. `--dry-run` shows the changes first, and
  the old files stay as backups.
- **`kt browse`** is your own library of symbols, footprints and 3D models. A few keys put a part
  into your project.
- **`kt mcp`** gives your AI agent all of this. It finds a mistake, fixes it, and checks again.

Everything happens on your computer: no account, no cloud, and nothing is uploaded.

> **Beta.** When kt can't be sure that a change is safe, it refuses and leaves every file as it was.

## Why kicad-terrarium?

**KiCad can't warn you.** It reports a missing library only on the computer where it is missing, and
that is never yours. You can export the used parts and embed the 3D models by hand, one editor at a
time. kt does it in one step and checks the result.

**Open-source hardware should be open for everybody.** The idea is that anyone can study a design,
change it and build on it. But in 82 of 150 public KiCad projects, [KiCad can't find a library or 3D
model](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#how-many-projects-have-this-problem)
on another computer. You can open such a board, but its parts are missing when you want to go on.
When they are in the repository, others can change the design, take a good footprint into their own
library instead of drawing it again, and fix a mistake once for everyone.

**AI agents are starting to design hardware.** They draw symbols, footprints and 3D models, and
somebody has to make sure that these are right and end up in the repository. That is what the MCP
server is for. It knows what a healthy hardware project looks like, so your agent doesn't have to
work that out from megabytes of KiCad files. [In a
test](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/agents.md#what-it-saves) it needed
about half the time and half the tokens for the same answer. Both are better spent on the design.

**Libraries are the boring part.** Nobody designs boards to look for a footprint or repair the path
of a 3D model. That is why kt isn't only an MCP server. In the terminal you build your own library
of parts that you trust, walk through it, and get back to the interesting work.

**A wrong footprint costs a new board.** KiCad's own checks look at your wiring and your layout.
They don't know that the chip you ordered has five pins and your footprint six. kt looks at every
part, every time, and can do it on every push.

**Designs outlive libraries.** KiCad renames and removes parts. 37 of the same 150 projects ask its
libraries for a part that isn't there today. kt tells you which one, and [brings it
back](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#parts-that-no-library-here-has)
if your schematic or board still has a copy.

A finished project should be a terrarium: complete inside its glass.

## Install

You need macOS or Linux, Python 3.10 or newer, and [pipx](https://pipx.pypa.io). Windows isn't
supported yet.

```bash
pipx install kicad-terrarium
```

## Check a project

```bash
cd path/to/your/project
kt verify                 # is every part in the project, or does it come with KiCad?
kt audit                  # do the symbols, footprints and datasheets agree?
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/audit-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/audit-light.webp" alt="The symbol of an OPA320 above a SOT-23-6 footprint. Five pins lead to five pads. Nothing leads to pad 6.">
</picture>

This symbol is for a chip with five pins, and the footprint for one with six. KiCad doesn't report
it, because every pin has a pad. `kt audit` does. It also finds pins without a pad, diodes that
would be fitted backwards, and chips whose pads run the wrong way round. For a board with 127 parts
that takes about half a second.

## Seal it

```bash
kt seal --dry-run         # shows what will change, and where each part comes from
kt seal
```

The parts that only you have are now in `library/terrarium/`, and the project uses these copies.

KiCad's own parts aren't copied, because everyone who has KiCad has them. Do you want them inside
too, for an archive or a product that has to last for years? Use `kt seal --level sealed`. [What the
two levels are good
for](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/commands.md#the-levels-portable-and-sealed)

## Build your own library

A vault is a folder with the parts that you trust: symbols with their footprints and 3D models. `kt
browse` walks through it, shows you each part, and puts it into your project:

<p align="center">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/browse.webp" width="697" alt="kt shows its first commands while a fern grows over its name. Then a walk through kt browse. Folders of a vault on the left, a drawing of the selected part with its pins on the right, and a fern around it that moves in the wind. A search for opa finds an amplifier, and Enter copies it into the project.">
</p>

```bash
kt init                   # choose a folder for your vault
kt sprout OPA320          # from this project into your vault
kt pluck OPA320           # from your vault into this project
```

The footprint and the 3D model come along each time. `sprout` works with a downloaded part and with
other people's projects too, so a good part has to be drawn only once.

## Let your AI agent do it

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/agent-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/agent-light.webp" alt="Check the board before I order it. The agent calls prepare_audit, reads four datasheets, calls audit and verify, and answers: Don't order it yet, U303 and U304 have the wrong footprint. Fix the op-amps and check again. It changes two footprints, calls audit and verify, and answers: The op-amps are fixed. Lines lead to the two parts on the board.">
</picture>

This is a real session, shortened. `kt mcp` gives an agent the checks as tools, and they lead it
through the work:

1. `prepare_audit` names the parts that need a look into the datasheet. The agent reads it and notes
   the pins and the package.
2. `audit` compares the symbol and the footprint with that.
3. The agent fixes what is wrong and runs `audit` again.
4. `verify` and `kt seal` make the project complete.

The notes stay in the project, so every later `kt audit` compares the parts again, with or without an
agent.

The server needs Python 3.11 or newer. For Claude Code or Codex:

```bash
pipx install --force "kicad-terrarium[mcp]"
claude mcp add --scope user kicad-terrarium -- kt mcp
codex mcp add kicad-terrarium -- kt mcp
```

[Use kt from an AI agent](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/agents.md)
lists all tools and the settings for other agents. kt itself sends nothing anywhere. Your agent
sends what it reads, also names and paths from your project, to the company that runs its model.

## Check every push

[This GitHub Actions workflow](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/ci.md)
fails when a push uses a part that others don't have, and shows the problem on the file it belongs
to. It doesn't need KiCad.

## Is it safe?

`verify`, `audit`, `scan` and `list` never change a file. The other commands:

- show every change first, with `--dry-run`;
- keep the old version of each file beside it, as `board.kicad_sch.bak`;
- finish completely or not at all, so an error never leaves you with half a change;
- stop and tell you why if something isn't clear, for example if KiCad has the project open or two
  libraries define the same part differently.

[How `seal` and `verify` work](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md)
has the details.

## What kt doesn't do

- It doesn't choose or download parts.
- It doesn't replace KiCad's ERC and DRC, or an engineer who looks at the design.
- It can't take parts out of database or HTTP libraries, or work on a project with several top-level
  sheets. It stops and says so.

## Supported KiCad versions

kt is for KiCad 10 and 11. Sealed projects are checked with KiCad itself: same nets, and no missing
library in its reports. For KiCad 11 this was done with its first release candidate, on a Mac; the
final version isn't out yet. kt refuses to copy or seal symbols that use KiCad 11's new pin maps,
because their pins would connect to other pads.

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

[MIT license](https://github.com/m0-hassan/kicad-terrarium/blob/main/LICENSE).

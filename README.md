<p align="center">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/logo.webp" width="300" alt="A circuit board on a round bed of moss">
</p>

<h1 align="center">kicad-terrarium</h1>

<p align="center">
  <b>Your KiCad project, complete on any computer.</b><br>
  A CLI and MCP server that verifies and seals your PCB design in one repository.
</p>

A KiCad project uses symbols, footprints and 3D models from libraries on *your* computer.
`kt` finds the ones that other people don't have, copies them into the project, and checks
that nothing is missing. It also tells you when a symbol, its footprint and the datasheet
don't agree. It is for everyone who shares KiCad projects: with a team, a client, a
manufacturer, or everybody on GitHub.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/seal-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/seal-light.webp" alt="One board, two halves. On the left, kt verify marks the parts that come from the folder ../parts. On the right, after kt seal, the parts are in library/terrarium.">
</picture>

- **`kt verify`** says what others would miss. It doesn't need KiCad, so it can run on every push.
- **`kt seal`** copies those parts into the project. `--dry-run` shows the changes first, and
  the old files stay as backups.
- **`kt audit`** compares every symbol with its footprint, and both with the datasheet's pin
  table if you add it. It finds swapped pins, missing pads, and wrong packages.
- **`kt browse`** puts one of your own parts into a project with a few keys.
- **`kt mcp`** lets an AI assistant run the checks. It can't write.

Everything happens on your computer: no account, no cloud, and nothing is uploaded.

> **Beta.** When kt can't be sure that a change is safe, it refuses and leaves every file as
> it was.

## Install

You need macOS or Linux, Python 3.10 or newer, and [pipx](https://pipx.pypa.io). Windows isn't
supported yet.

```bash
pipx install kicad-terrarium
cd path/to/your/project
kt verify
```

`verify` only reads, so this can't change anything. What it finds, [`kt seal`](#seal-a-project)
brings into the project.

## Try it on a sample

The sample is a small board that borrows a resistor symbol and its footprint from a folder
outside the project. Send someone only the project folder, and their KiCad can't find either
library.

```bash
git clone https://github.com/m0-hassan/kicad-terrarium.git
cd kicad-terrarium/examples/borrowed-parts/project
kt verify
```

```text
error     Parts: registered symbol library: ../parts/Parts.kicad_sym leaves the project folder
error     Parts: registered footprint library: ../parts/Parts.pretty leaves the project folder
```

Preview the fix, apply it, and check again:

```bash
kt seal --dry-run
kt seal
kt verify
```

```text
done      portable; 1 symbol from 1 library, 1 footprint from 1 library, 0 custom 3D models
```

The project now carries its own copies in `library/terrarium/`. Delete the `../parts` folder, and
KiCad still finds every part.

## Doesn't KiCad do this already?

Partly, and by hand. A schematic keeps a copy of every symbol in it, and a board keeps its
footprints, so both open on any computer. The libraries behind them stay on yours. Nobody else
can pick your part from its library, update it, or see where it came from, and your own 3D models
are missing. KiCad can export the used parts to a new library and embed the models, one editor
at a time.

kt does all of it in one step and leaves KiCad's own parts out. Then it checks the result, also
on a server without KiCad. That check is what the menus don't have: KiCad warns about a missing
library only on the computer where it is missing.

The name is the idea: a finished project should be a terrarium, complete inside its glass.

## Seal a project

Save the project, close it in KiCad, and run these in its folder:

```bash
kt seal --dry-run         # what will change, and where each part comes from
kt seal
kt verify                 # every used part is in the project or comes with KiCad
kt audit                  # pins and pads that don't match, lost footprints, sheets, models
```

Then copy, archive, or commit the complete project folder, including `library/` and
both library tables, the way you always do.

KiCad's own parts stay where they are, because everybody who has KiCad has them too. To put
them into the project as well, add `--level sealed` to `seal`, `verify`, and `audit`;
[here is what each level is good for](#portable-or-sealed).

If no library here has a part any more, because KiCad renamed it or the library is on another
computer, `seal` takes it from the project's own sheets and board and says so. A footprint that
isn't on the board yet can't come from there. In that case `seal` changes nothing, names the
parts, and says [what you can do](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md#parts-that-no-library-here-has).

## Check symbols, footprints and datasheets

`kt audit` compares every symbol with its footprint. It reports pins without a pad, pads that
no pin uses, diodes that would be fitted backwards, and chips whose pads run the wrong way
round. It treats every part alike, whether you, a converter or an AI assistant made it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/audit-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/audit-light.webp" alt="The symbol of an OPA320 above a SOT-23-6 footprint. Five pins lead to five pads. Nothing leads to pad 6.">
</picture>

This symbol is for a chip with five pins, and the footprint for one with six. KiCad's own checks
don't report it, because every pin has a pad, and it costs a new board if nobody notices. kt
checks every part, every time. For a board with 127 parts that takes about half a second.

A symbol and a footprint can also be wrong together. To catch that, copy the pin table from
the datasheet into `datasheets/<part>.json`:

```json
{
  "source": "https://www.ti.com/lit/ds/symlink/opa320.pdf, page 4",
  "package": "Package_TO_SOT_SMD:SOT-23-5",
  "pins": { "1": "OUT", "2": "V-", "3": "+IN", "4": "-IN", "5": "V+" }
}
```

kt then compares the pin numbers, the pin names, and the position and size of every pad:

```text
error     swapped pins (1)
  U3 and U4: the symbol OPA320 has the wrong pins: pin 3 (-IN) is +IN and pin 4 (+IN) is -IN in datasheets/OPA320.json
```

An assistant can write the file from the datasheet, and kt checks the result.
[Check a part against its datasheet](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/datasheets.md) has the rules, a prompt, and what kt can't tell.

## Reuse your own parts

A vault is a folder with the parts that you use again and again. `sprout` copies a part into it,
from any library or project. `pluck` copies it into a project:

```bash
kt init --vault ~/Documents/KiCad/terrarium-vault --projects ~/Documents/electronics
kt sprout SHT41 --from ~/Downloads/SHT41.kicad_sym --library sensors
cd ~/Documents/electronics/my-board
kt pluck SHT41
```

`kt browse` does the same with a few keys, and shows each part before you take it:

<p align="center">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/browse.webp" width="697" alt="kt shows its first commands while a fern grows over its name. Then a walk through kt browse. Folders of a vault on the left, a drawing of the selected part with its pins on the right, and a fern around it that moves in the wind. A search for opa finds an amplifier, and Enter copies it into the project.">
</p>

The part is now in a library of the project. In KiCad, place it under the name that kt printed,
here `Terrarium__sensors:SHT41`.

## Check every push

[This GitHub Actions workflow](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/ci.md) fails when a push uses a library that others don't have, and shows
the problem on the file it belongs to. It runs without KiCad.

## Use it from an AI assistant

`kt mcp` is a server for the Model Context Protocol, which assistants use to call tools. It needs
Python 3.11 or newer and one more package. For Claude Code or Codex:

```bash
pipx install --force "kicad-terrarium[mcp]"
claude mcp add --scope user kicad-terrarium -- kt mcp
codex mcp add kicad-terrarium -- kt mcp
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/assistant-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/assistant-light.webp" alt="Check the board before I order it. The assistant runs audit and verify and answers: Don't order it yet, U303 and U304 have the wrong footprint. Lines lead from the two names to the parts on the board.">
</picture>

This is a real session, shortened. The assistant can check a project, look through your libraries,
and preview changes. It can't write a file: to apply a change, run the command yourself. Its
answers contain names and paths from your projects, and your assistant sends them to the company
that runs its model.

[Use kt from an AI assistant](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/assistants.md) lists the tools and the settings for other assistants.

## Portable or sealed

`seal`, `verify`, and `audit` take `--level`. Use the same one for all three.

| | `portable`, the default | `sealed` |
|---|---|---|
| `seal` copies | only parts that KiCad doesn't ship | every used part |
| Lines changed in the project | few, often none | every reference to a copied part |
| Another computer needs | KiCad with its own libraries | KiCad |
| The next big KiCad version brings | its own versions of KiCad's parts | the same parts |

Take `sealed` for an archive, or for a product that somebody has to change years from now. A
portable project can still get the full copy later. [More about the levels](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/commands.md#the-levels-portable-and-sealed)
says how kt knows KiCad's own parts.

## Is it safe?

`verify`, `audit`, `scan` and `list` only read. For the commands that write:

- `--dry-run` shows every change first.
- All changes are planned before the first one is written. If one fails, or if you press Ctrl-C,
  every file is as it was before.
- The old version of each changed file stays beside it, as `board.kicad_sch.bak`.
- kt stops when it isn't sure: when KiCad has the project open, when a file has changed
  meanwhile, when two libraries define a part differently, or when a part is missing and the
  project has no copy of it either.

[How `seal` and `verify` work](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md) has the details.

## What kt doesn't do

- It doesn't choose or download parts.
- It doesn't replace KiCad's ERC and DRC, or an engineer who looks at the design.
- It can't take parts out of database or HTTP libraries, or work on a project with several
  top-level sheets. It stops and says so.

## Supported KiCad versions

kt is for KiCad 10 and 11. Sealed projects are checked with KiCad itself: same nets, and no
missing library in its reports. For KiCad 11 this was done with its first release candidate, on a
Mac; the final version isn't out yet. kt refuses to copy or seal symbols that use KiCad 11's new
pin maps, because their pins would connect to other pads.

## More

- [All commands, options and exit codes](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/commands.md)
- [How `seal` and `verify` work](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md)
- [Why sealed libraries get their own names](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/namespaced-vendoring.md)
- [Vaults, `fit` and the settings file](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/settings.md)
- [Check a part against its datasheet](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/datasheets.md)
- [Check every push with GitHub Actions](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/ci.md)
- [Use kt from an AI assistant](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/assistants.md)
- [From an LCSC part number to a sealed project](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/jlc2kicad.md)
- [The JSON output](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/json.md)

If kt is wrong about your project, please [open an issue](https://github.com/m0-hassan/kicad-terrarium/issues/new/choose). To work on kt itself, start with
[DEVELOPMENT.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/DEVELOPMENT.md).

[MIT license](https://github.com/m0-hassan/kicad-terrarium/blob/main/LICENSE).

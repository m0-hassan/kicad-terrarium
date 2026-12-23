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
- **`kt seal`** copies those parts into the project. `--dry-run` shows the changes first. kt keeps
  backups, and puts everything back if a step fails.
- **`kt audit`** compares every symbol with its footprint, and both with the datasheet's pin
  table if you add it. It finds swapped pins, missing pads, and wrong packages.
- **`kt browse`** puts one of your own parts into a project with a few keys.
- **`kt mcp`** lets an AI assistant run the checks. It can't write.

Everything happens on your computer, and nothing is uploaded.

> **Beta.** When kt can't be sure that a change is safe, it refuses and leaves every file as
> it was.

## Install

You need macOS or Linux, Python 3.10 or newer, and [pipx](https://pipx.pypa.io). Windows isn't
supported yet.

```bash
pipx install kicad-terrarium
kt --version
```

Start KiCad once before you seal a project of your own, because kt reads the library tables
that KiCad creates on its first start.

## Try it on a sample

The sample is a small board that borrows a resistor symbol and its footprint from a
folder outside the project. Send someone only the project folder, and their KiCad
can't find either library.

```bash
git clone https://github.com/m0-hassan/kicad-terrarium.git
cp -R kicad-terrarium/examples/borrowed-parts .
cd borrowed-parts/project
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

The project now carries its own copies in `library/terrarium/`. Delete the
`../parts` folder, and KiCad still finds every part.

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

## Everyday use

**1. Fill a vault.** A vault is a folder with the parts you want to reuse. It starts
empty, so copy a first part into it from any library or project you have:

```bash
kt init --vault ~/Documents/KiCad/terrarium-vault --projects ~/Documents/electronics
kt sprout SHT41 --from ~/Downloads/SHT41.kicad_sym --library sensors
kt list ~/Documents/KiCad/terrarium-vault
```

**2. Bring a part into a project.** Run these inside a project folder. `browse` shows
each part before you take it, and Enter copies it right away:

```bash
kt pluck SHT41
kt browse
```

<p align="center">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/browse.webp" width="697" alt="kt shows its first commands while a fern grows over its name. Then a walk through kt browse. Folders of a vault on the left, a drawing of the selected part with its pins on the right, and a fern around it that moves in the wind. A search for opa finds an amplifier, and Enter copies it into the project.">
</p>

**3. Place the part in KiCad.** `pluck` adds a library to the project; it doesn't
draw anything. Open the schematic, place the symbol under the name `pluck` printed
(here `Terrarium__sensors:SHT41`), finish the design, save, and close the editors.

**4. Seal the project and check it before a handoff.**

```bash
kt fit --dry-run          # optional: fill in empty R and C footprints by fixed rules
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
parts, and says [what you can do](docs/seal.md#parts-that-no-library-here-has).

## Check symbols, footprints and datasheets

`kt audit` compares every symbol with its footprint. It reports pins without a pad, pads that
no pin uses, diodes that would be fitted backwards, and chips whose pads run the wrong way
round. It treats every part alike, whether you, a converter or an AI assistant made it. Once a
part is on the board, the board's own copy of the footprint counts, because that is what gets
made.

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
[docs/datasheets.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/datasheets.md) has the rules, a prompt, and what kt can't tell.

## Check every push

[docs/ci.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/ci.md) has a GitHub Actions workflow to copy into a hardware
repository. It fails when a push uses a library that others don't have, and shows the
problem on the file it belongs to. It runs without KiCad.

## Use it from an AI assistant

`kt mcp` is a server for the Model Context Protocol, which assistants such as Claude use to
call tools. It needs Python 3.11 or newer and one more package:

```bash
pipx install --force "kicad-terrarium[mcp]"
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/assistant-dark.webp">
  <img src="https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/assistant-light.webp" alt="Check the board before I order it. The assistant runs audit and verify and answers: Don't order it yet, U303 and U304 have the wrong footprint. Lines lead from the two names to the parts on the board.">
</picture>

This is a real session, shortened. Add the server to Claude Code or Codex with one command:

```bash
claude mcp add --scope user kicad-terrarium -- kt mcp
codex mcp add kicad-terrarium -- kt mcp
```

Most other assistants read a JSON file like this one. The first key is `servers` in VS Code's
own file and `context_servers` in Zed's. If your assistant doesn't find `kt`, write the full
path that `which kt` prints:

```json
{
  "mcpServers": {
    "kicad-terrarium": { "command": "kt", "args": ["mcp"] }
  }
}
```

The assistant can then check a project (`verify`, `audit`, `scan`), look through your
projects and libraries (`list_projects`, `list_symbols`), and preview changes
(`preview_seal`, `preview_pluck`, `preview_fit`). None of these tools writes a file. To
apply a change, run the command yourself. This also makes kt a useful second opinion on
projects that another tool or assistant has edited.

The answers contain names and paths from your projects, and your assistant sends them to
the company that runs its model.

## Commands

| Command | Purpose |
|---|---|
| `init` | Choose your vault and the folders with your projects |
| `browse` | Walk through the vault and your projects, look at a part, and copy it with a few keys |
| `list` | List projects, libraries, or symbols without opening KiCad; `--all` adds backup copies |
| `pluck` | Copy a symbol, and those it is derived from, into a project |
| `sprout` | Copy a project's symbol into the vault |
| `scan` | Show the libraries and symbols that a project uses |
| `fit` | Fill in empty footprints of resistors and capacitors by fixed rules |
| `audit` | Check that symbols, footprints and datasheets match, and find lost sheets and models |
| `seal` | Copy used symbols, footprints, and 3D models that others don't have into the project |
| `verify` | Check that every used symbol, footprint, and 3D model is in the project or comes with KiCad |
| `mcp` | Let an AI assistant run the checks and previews; it can't write |

Every command that writes has `--dry-run`. In `browse`, Enter copies the part at once. Options for
colours go before the command:

```bash
kt --color never audit
kt --theme light
kt --version
```

Every command except `init`, `browse`, and `mcp` takes `--json` and then prints one JSON object.
[docs/json.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/json.md) lists the fields and the problem codes.

Exit codes are the same for every command, so scripts and CI can rely on them:

| Code | Meaning |
|---|---|
| 0 | done; there may be warnings |
| 1 | `verify` or `audit` found a problem, or `seal` finished but left one it can't fix |
| 2 | kt couldn't go on, for example because of a wrong path, a bad setting, or an unsafe change |
| 130 | stopped with Ctrl-C; a change that wasn't finished is undone |

`scan` and `audit` count a part once for each schematic file, also when the design uses the
same sheet several times.

## Portable or sealed

`seal`, `verify`, and `audit` take `--level`. Use the same one for all three.

| | `portable`, the default | `sealed` |
|---|---|---|
| `seal` copies | only parts that KiCad doesn't ship | every used part |
| Lines changed in the project | few, often none | every reference to a copied part |
| Another computer needs | KiCad with its own libraries | KiCad |
| The next big KiCad version brings | its own versions of KiCad's parts | the same parts |

Take `sealed` for an archive, or for a product that somebody has to change years from now.
KiCad's libraries do change: a new major version removes some footprints and gives others new
pads, and symbols move from one library to another. A portable project can still get the full
copy later. Seal it again with `--level sealed`.

`portable` goes by the names in KiCad's official libraries: those of 10.0.0 to 10.0.9, or of
the first release candidate for a project saved by KiCad 11. The lists come with kt, so
`verify` doesn't need KiCad. `seal` leaves a library out only if each release on the list has
every part you use from it. It still copies a library of your own that merely has the name of
one of KiCad's.

KiCad can also save into its own libraries, and then only your computer has that version. So
if a file there was saved after KiCad was installed, `seal` and `audit` compare the pins and
pads of the parts you use with KiCad's. `audit` reports a part that differs, and `seal` copies
it. `verify` can't notice this, because it only reads the project.

## Supported KiCad versions

kt is for KiCad 10 and 11. Sealed projects are checked with KiCad itself: same nets,
and no missing library in its reports. For KiCad 11 this was done with its first release
candidate, on a Mac; the final version isn't out yet. One thing is still missing there: kt
refuses to copy or seal symbols that use the new pin maps. KiCad finds a map by the
footprint's library name, which sealing changes, so pins would connect to other pads.
`audit` lists these parts, because it can't compare their pins with the pads.

With only a KiCad 9 setup kt still runs, and says that this version isn't supported.

## Is it safe?

`verify`, `audit`, `scan` and `list` only read. For the commands that write:

- `--dry-run` shows every change first.
- All changes are planned before the first one is written. If one fails, or if you press Ctrl-C,
  every file is as it was before.
- The old version of each changed file stays beside it, as `board.kicad_sch.bak`.
- kt stops when it isn't sure: when KiCad has the project open, when a file has changed
  meanwhile, when two libraries define a part differently, or when a part is missing.

[docs/seal.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md) describes what `seal` copies and renames, what `verify` checks, and
when `seal` refuses.

## What kt doesn't do

- It has no account, no cloud, no background process, and it sends nothing anywhere.
- It doesn't choose or download parts.
- It doesn't replace KiCad's ERC and DRC, or an engineer who looks at the design.
- It can't take parts out of database or HTTP libraries, or work on a project with several
  top-level sheets. It stops and says so.

## More

- [How `seal` and `verify` work](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/seal.md)
- [Vaults, `fit` and settings](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/settings.md)
- [Check a part against its datasheet](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/datasheets.md)
- [Check every push with GitHub Actions](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/ci.md)
- [From an LCSC part number to a sealed project](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/jlc2kicad.md)
- [The JSON output](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/json.md)
- [Why sealed libraries get their own names](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/namespaced-vendoring.md)

If kt is wrong about your project, please [open an issue](https://github.com/m0-hassan/kicad-terrarium/issues/new/choose).

## Develop

Install from a checkout:

```bash
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

Quality gate:

```bash
.venv/bin/ruff check src tests tools
.venv/bin/ruff format --check src tests tools
.venv/bin/mypy src
.venv/bin/pytest --cov --cov-fail-under=75
.venv/bin/python -m build
.venv/bin/twine check dist/*
```

[DEVELOPMENT.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/DEVELOPMENT.md) describes the architecture and the rules.

MIT license.

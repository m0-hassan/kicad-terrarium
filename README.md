# kicad-terrarium

**Send someone your KiCad project, and every part in it works on their computer too.**

A KiCad project uses symbols, footprints and 3D models from libraries on *your* computer.
`kt` finds the ones that other people don't have, copies them into the project, and checks
that nothing is missing. It also tells you when a symbol, its footprint and the datasheet
don't agree. It is for everyone who shares KiCad projects: with a team, a client, a
manufacturer, or everybody on GitHub.

![kt verify finds two borrowed libraries, kt seal copies them in, kt verify passes](https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/docs/first-run.svg)

- **`kt verify`** says what others would miss. It doesn't need KiCad, so it can run on every push.
- **`kt seal`** copies those parts into the project. It shows a preview first, keeps backups,
  and puts everything back if a step fails.
- **`kt audit`** compares every symbol with its footprint, and both with the datasheet's pin
  table if you add it. It finds swapped pins, missing pads, and wrong packages.
- **`kt browse`** puts one of your own parts into a project with a few keys.
- **`kt mcp`** lets an AI assistant run the checks. It can't write.

Everything happens on your computer, and nothing is uploaded.

> **Beta.** When kt can't be sure that a change is safe, it refuses and leaves every file as
> it was.

## Install

You need macOS or Linux, Python 3.10 or newer, and [pipx](https://pipx.pypa.io).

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

## Everyday use

**1. Fill a vault.** A vault is a folder with the parts you want to reuse. It starts
empty, so copy a first part into it from any library or project you have:

```bash
kt init --vault ~/Documents/KiCad/terrarium-vault --projects ~/Documents/electronics
kt sprout SHT41 --from ~/Downloads/SHT41.kicad_sym --library sensors
kt list ~/Documents/KiCad/terrarium-vault
```

**2. Bring a part into a project.** Run these inside a project folder. `browse` lets
you search, and Enter on a part copies it right away:

```bash
kt pluck SHT41
kt browse
```

**3. Place the part in KiCad.** `pluck` adds a library to the project; it doesn't
draw anything. Open the schematic, place the symbol under the name `pluck` printed
(here `Terrarium__sensors:SHT41`), finish the design, save, and close the editors.

**4. Seal before a handoff.**

```bash
kt fit --dry-run          # optional: fill empty R and C footprints by a stated policy
kt seal --dry-run         # what will change, and where each part comes from
kt seal
kt verify                 # every used part is in the project or comes with KiCad
kt audit                  # pins and pads that don't match, lost footprints, sheets, models
```

Then copy, archive, or commit the complete project folder, including `library/` and
both library tables, with the tool you already use for handoffs.

KiCad's own parts stay where they are, because everybody who has KiCad has them too. To put
them into the project as well, add `--level sealed` to `seal`, `verify`, and `audit`;
[here is what each level is good for](#portable-or-sealed).

If a source no longer exists, `seal` changes nothing and says what is missing, for
example `cannot seal missing definition(s): SHT41`. Point KiCad's library table at a
copy of that library, or pick another part, and run it again.

## Why this exists

The name is the idea: a finished project should be a terrarium, complete inside its glass
and alive without one engineer's computer.

KiCad's library managers are capable but expensive to traverse while a project
is taking shape. The common high-friction moment is small: you already made a
good custom part, you know roughly where it lives, and you want it in the new
project now. `pluck`, `list`, and `browse` turn that into a local search and a
couple of keys.

The second problem appears at handoff. Since KiCad 6, schematics embed resolved
symbol copies, which is excellent for opening and rendering a design. That is
not the same as shipping the editable source libraries and project table needed
to select more symbols, inspect provenance, or maintain the project normally.
Terrarium makes that source layer travel too.

This is useful for:

- engineers who repeatedly reuse custom parts across new projects;
- teams reviewing or extending a design on another workstation;
- client, manufacturing, classroom, or open-source handoffs;
- archival handoffs where external library drift is unacceptable.

It is intentionally not a component downloader, electrical-rule oracle, or
replacement for KiCad.

## Commands

| Command | Purpose |
|---|---|
| `init` | Configure a file/folder vault and project search roots |
| `browse` | Full-screen search/navigation across vault and project symbols |
| `list` | List projects, libraries, or symbols without opening KiCad; `--all` adds backup copies |
| `pluck` | Copy one symbol and inherited parents into a project |
| `sprout` | Promote one project symbol into the reusable vault |
| `scan` | Show the libraries and exact symbols used by reachable sheets |
| `fit` | Fill empty resistor/non-polar-C footprints using a named policy |
| `audit` | Check that symbols, footprints and datasheets match, and find lost sheets and models |
| `seal` | Copy used symbols, footprints, and 3D models that others don't have into the project |
| `verify` | Prove that every used symbol, footprint, and 3D model travels or comes with KiCad |
| `mcp` | Let an AI assistant run the checks and previews; it can't write |

Every direct write command supports `--dry-run`. The interactive browser applies
the selected `pluck` or `sprout` action immediately. Global terminal options go
before the command:

```bash
kt --color never audit
kt --theme light browse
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

Project traversal visits each reachable schematic file once. Scan/audit counts
are therefore source placements, not expanded counts for a sheet instantiated
multiple times in a hierarchical design.

## Check symbols, footprints and datasheets

`kt audit` compares every symbol with its footprint. It reports pins without a pad, pads that
no pin uses, diodes that would be fitted backwards, and chips whose pads run the wrong way
round. It treats every part alike, whether you, a converter or an AI assistant made it.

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

Add it to Claude Code or Codex with one command:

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

## Vaults and sub-libraries

All of these are valid vault shapes:

```text
custom_symbols.kicad_sym             one packed library

terrarium-vault/                     a folder of sub-libraries
  passives.kicad_sym
  sensors/
    environmental.kicad_sym
    magnetic.kicad_sym

Device.kicad_symdir/                 one KiCad unpacked library
  R.kicad_sym
  C.kicad_sym
```

An ordinary folder is treated as a hierarchy of logical libraries. A
`.kicad_symdir` is treated as one unpacked logical library. If the same symbol
name exists in several sub-libraries, Terrarium refuses to guess:

```bash
kt pluck SharedPart --from-library sensors/environmental
```

A plucked source such as `sensors/environmental` is always registered under the
project nickname `Terrarium__sensors__environmental`. This deterministic mapping
avoids masking a global library with the same name while keeping nested source
identities distinct.

kt can read an unpacked `.kicad_symdir` library but can't add to one, so use a
file or an ordinary folder as the vault you `sprout` into. A vault file that
doesn't exist yet is created by the first `sprout`.

Parts from an LCSC converter fit in as well. [docs/jlc2kicad.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/jlc2kicad.md) shows
the way from a part number to a sealed project, including the footprint and STEP file.

To sprout into a nested vault library:

```bash
kt sprout MySensor --library sensors/environmental
```

The project side of `browse` indexes project-local source libraries. Run
`seal` first when an older project still resolves all of its sources globally.

## What `seal` guarantees

`seal` reads every reachable schematic and the matching board, resolves KiCad's
project and global symbol/footprint tables, follows nested table entries, and
expands standard and user-defined KiCad path variables. From every library that
doesn't come with KiCad it copies each used symbol definition plus its transitive
`extends` parents and each used footprint source file.

The copies receive deterministic project-local identities such as
`Terrarium__Sensors` and live under `library/terrarium/`. Terrarium rewrites
only the corresponding schematic source identifiers in the same atomic plan.
Your complete `Sensors` library therefore remains searchable in KiCad while
existing project symbols stay pinned to their local editable definitions.
Generated dependency libraries can remain loaded but hidden from the symbol
chooser; actively plucked workbench libraries remain visible.

A valid user-owned project library already organized inside the project is
preserved without renaming. Older same-nickname libraries explicitly marked as
Terrarium-managed are migrated automatically. Their registrations and exact
schematic references are replaced together, and the retired files plus every
changed schematic/table receive adjacent `.bak`, `.1.bak`, … recovery copies.

Footprints use the same collision-free rule. For example, `Sensors:SHT41_DFN-4`
becomes `Terrarium__Sensors:SHT41_DFN-4`, backed by a pruned project library under
`library/terrarium/footprints/`. Terrarium updates both schematic Footprint
properties and matching board library links, while your complete `Sensors`
library remains searchable.

Non-stock 3D files outside the project are copied under
`library/terrarium/models/` and their exact model URI tokens become portable
`${KIPRJMOD}` paths. Existing project-contained and `kicad-embed://` models stay
in place. Standard `${KICAD*_3DMODEL_DIR}` and `${KISYS3DMOD}` references remain
normal KiCad installation dependencies; mirroring the complete official model
catalog would add substantial redundant bulk without removing a personal-machine
dependency.

The preview names the KiCad version and the file each part is copied from. A
library that lies in the project without being in a library table is registered
where it is. A 3D model that can't be found is listed and left alone.

`verify` does not stop at “the nickname appears in a library table.” A library that
the project doesn't bring along has to be one of KiCad's own, and every part you use
from it has to be on the official list. For all others it checks:

- KiCad accepts the library table, and the entry is enabled, unique, and a
  supported source;
- its path starts at `${KIPRJMOD}`, stays inside the project, and is spelled
  exactly like the file, so it also works on Linux;
- every file of a used library can be read by the KiCad version the schematic
  needs, because one bad file makes KiCad drop the whole library;
- no file is empty or a Git LFS placeholder;
- every used symbol definition is present;
- every required inheritance parent is present;
- unpacked symbol libraries contain no conflicting definitions;
- every used footprint has a project-contained `.kicad_mod` source;
- schematic assignments and board links resolve through portable project entries;
- footprints that only one design variant or sheet instance uses are included;
- every non-stock model is embedded, with its data, or exists at a contained
  `${KIPRJMOD}` path.

`verify` proves source containment. `audit` asks a different question: whether
the physical design is coherent. It checks missing assignments, footprint
availability and provenance, model paths, sheet reachability, and whether symbols,
footprints and [datasheets](#check-symbols-footprints-and-datasheets) agree. It also
warns when a sealed symbol still asks for a footprint from an
unsealed library, which matters only if you place that symbol again. If any original
symbol or footprint source is gone, `seal` fails
before writing rather than presenting embedded display/board caches as
provenance-equivalent editable sources.

Audit errors return a failing exit status. Advisory findings such as an orphaned
alternate sheet remain visible warnings but do not fail automation by themselves.

### Portable or sealed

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
`verify` gives the same answer with or without KiCad installed. `seal` leaves a library out
only if each release on the list has every part you use from it. It still copies a library
of your own that merely has the name of one of KiCad's.

KiCad can also save into its own libraries, and then only your computer has that version. So
if a file there was saved after KiCad was installed, `seal` and `audit` compare the pins and
pads of the parts you use with KiCad's. `audit` reports a part that differs, and `seal` copies
it. `verify` can't notice this, because it only reads the project.

### When `seal` refuses

A refusal changes nothing, exits with code 2, and says what to do next. `seal`
stops when:

- the sheet isn't the project's only root sheet, or two projects share a folder;
- two libraries define a used part differently and the project uses both;
- symbols in different file formats would change meaning in one library;
- a symbol uses a KiCad 11 pin map, which kt doesn't support yet;
- a file it would change is a link, wasn't created by kt, or is registered under
  a second name;
- a definition or footprint is missing. The message says whether its library
  isn't registered, can't be found, or doesn't contain it.

The preview and the real run both list every part that is removed from, or
replaced in, the project's own copies. After a real run `seal` verifies the
project. If something is left that it can't fix, it lists it and exits with 1.

### Supported KiCad versions

kt is for KiCad 10 and 11. Sealed projects are checked with KiCad itself: same nets,
and no missing library in its reports. For KiCad 11 this was done with its first release
candidate, on a Mac; the final version isn't out yet. One thing is still missing there: kt
refuses to copy or seal symbols that use the new pin maps. KiCad finds a map by the
footprint's library name, which sealing changes, so pins would connect to other pads.
`audit` lists these parts, because it can't compare their pins with the pads.

With only a KiCad 9 setup kt still runs, and says that this version isn't supported.

### Which KiCad is used

kt reads the settings and libraries of the KiCad version that last saved the
project, or of the newest one installed. These variables change that:

| Variable | Meaning |
|---|---|
| `KICAD_TERRARIUM_KICAD` | the KiCad version to use, such as `10.0` |
| `KICAD_TERRARIUM_SHARE` | the folder that holds KiCad's own `symbols` and `footprints` |
| `KICAD_CONFIG_HOME` | KiCad's settings folder, as for KiCad itself |

Path variables such as `KICAD10_SYMBOL_DIR` work too, but what they lead to doesn't count
as KiCad's own library, because kt can't tell whether it was changed. For a Flatpak or Snap
of KiCad, kt looks for the settings in the usual places, but you have to set
`KICAD_TERRARIUM_SHARE` yourself. Neither package has been tested yet.

### Why the namespace is worth having

KiCad maps one nickname to one underlying library and gives project entries
precedence over globals. A pruned project library named `Connector` would hide
every global connector that was not copied. Namespacing avoids that false
choice: current-design sources are portable and pinned, while the complete
installed catalog remains available for continued design work.

Terrarium creates at most one managed symbol library and one managed `.pretty`
directory per logical source, never one library per part or invocation. It copies
only used definitions rather than mirroring complete KiCad libraries. The vault
and global catalogs remain reusable sources; project copies are deliberate pinned
dependencies.

### Migrating an older Terrarium project

Close KiCad, make a normal version-control commit or copy the project folder,
then preview the exact migration:

```bash
kt seal /path/to/board.kicad_sch --dry-run
```

Only entries whose description identifies them as Terrarium-managed are
automatically migrated; deliberate project-local libraries are preserved. Apply
and verify:

```bash
kt seal /path/to/board.kicad_sch
kt verify /path/to/board.kicad_sch
```

The first command keeps adjacent backups of every changed schematic/table and
each retired legacy library. Open the project and confirm both its existing
symbols and a search in a formerly shadowed global library before treating the
migration as accepted.

## Safe mutation model

Terrarium plans the complete operation before writing anything. A plan:

- rejects paths outside its project/vault boundary;
- rejects ambiguous symbols and conflicting same-name definitions;
- refuses external sub-sheet mutation;
- checks known KiCad lock files for every project asset it will change;
- keeps a second kt out of the project or vault until it is done;
- remembers every file it read or will change, and stops if one has changed;
- never writes or deletes through a link inside the project;
- stages and fsyncs writes beside their destination;
- replaces files atomically and puts everything back on an error or Ctrl-C;
- works in an order that lets you run `kt seal` again if a power cut stopped it halfway;
- keeps a recovery copy beside every file it changes: `board.kicad_sch.bak`, then
  `board.kicad_sch.1.bak`, and so on.

An ignore rule for `*.bak` keeps these copies out of Git. Delete them once you are
happy with the result; kt never reads them.

Do not intentionally run a write command while KiCad has the project open.
Terrarium checks known lock names, but no external lock protocol is infallible.

## `fit` is a policy, not an oracle

`fit` only fills empty resistor and generic non-polar capacitor footprints. It
never overwrites an assignment. It leaves inductors alone because package choice
needs saturation-current data, and leaves polarized capacitors alone because
technology and package cannot be inferred safely from capacitance.

The bundled `hand-solder` profile uses 0603 resistors, 0603 generic capacitors
through 1 µF, and 0805 above. That is an assembly-convenience baseline — it does
**not** validate voltage rating, dielectric, DC-bias derating, power, tolerance,
or availability. The selected policy is printed every time.

`fit` only trusts a plain value: `4k7`, `3,3K`, `100nF`, `1µF`. A part whose value
says more, such as `10;2W`, says less, such as `0.1` on a capacitor, or says `DNP` is
left alone. So are R and C symbols from libraries other than KiCad's `Device`. Every
part it leaves alone is listed with the reason.

Custom rules live in the config:

```json
{
  "vault": "~/Documents/KiCad/terrarium-vault",
  "project_roots": ["~/Documents/electronics"],
  "project_ignore": ["*-recovery-*", "archive"],
  "fit_profile": "custom",
  "sizing": {
    "resistor": "Resistor_SMD:R_0805_2012Metric",
    "capacitor": [
      {"max": "100nF", "footprint": "Capacitor_SMD:C_0603_1608Metric"},
      {"max": "4.7uF", "footprint": "Capacitor_SMD:C_0805_2012Metric"},
      {"footprint": "Capacitor_SMD:C_1206_3216Metric"}
    ],
    "libraries": ["Device", "MyPassives"]
  },
  "theme": "auto"
}
```

`sizing.libraries` names the libraries whose plain R and C symbols the rules cover.
Unknown fields, malformed or equal thresholds (`1uF` and `1000nF` are the same), a
missing catch-all, and malformed footprint IDs are errors rather than silent
fallbacks.

`list` and `browse` leave out projects in folders with "backup" in their name and
anything that matches `project_ignore`. `list` says how many it left out.

## Terminal design

Terrarium uses a restrained botanical identity rather than generic rainbow
status output. Only compact status labels carry semantic color; the useful text
stays neutral. The banner has separate dark- and light-background forest
palettes:

```bash
kt --theme light          # beige, papyrus, or other light terminal background
kt --theme dark
NO_COLOR=1 kt audit       # standard no-color convention
```

The full-screen browser needs `curses` and an interactive input/output terminal.
Search with `/`; all underlying actions remain ordinary scriptable commands.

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

See [DEVELOPMENT.md](https://github.com/m0-hassan/kicad-terrarium/blob/main/DEVELOPMENT.md) for the architecture and invariants, and
[the namespaced-vendoring rationale](https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/namespaced-vendoring.md) for the
central KiCad design decision.

## Explicit non-goals for now

- no cloud account, daemon, telemetry, or proprietary catalog;
- no automatic electrical part selection;
- no inductor sizing from value alone;
- no schematic-wide consolidation as the default;
- no database/HTTP/foreign-library extraction masquerading as supported;
- no mirroring of complete official KiCad libraries or standard 3D-model catalogs;
- no promise that `audit` can replace KiCad ERC, DRC, or engineering review;
- no verdict that a part is right, only that its files agree with each other and with what
  you copied from the datasheet.

## License

MIT

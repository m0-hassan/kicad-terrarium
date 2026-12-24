# Changelog

## 0.3.0 — 2026-12-23

This release is about trust. When kt can't be sure that a write is right, it refuses, says
why, and leaves every file as it was. When `verify` passes, the project really does open on
another computer. kt now also compares your parts with their datasheets, and your AI agent
can use it.

### Different from 0.2.0

- **KiCad's own parts stay with KiCad.** `seal` copies only what others don't have, and
  `verify` and `audit` accept the rest outside the project. kt knows KiCad's parts from lists
  that come with it, so it doesn't need KiCad for that. `--level sealed` brings the full copy
  back, for all three commands.
- **Exit codes.** `kt` exits with 2 whenever it can't go on, also when a symbol or library
  isn't found, or when `verify` can't check a project at all. 1 only means that a check found
  a problem.
- **`fit` is stricter.** It reads values exactly and only fills plain R and C parts from
  KiCad's `Device` library. `10;2W`, `100nF 50V` and `DNP` are left alone. Every part it leaves
  alone is listed with the reason. `sizing.libraries` adds other libraries.
- **`seal` checks its own work.** It lists every part it will remove or replace, checks the
  project again at the end, and exits with 1 if something is left that it can't fix. A 3D
  model that can't be found is one of these; it no longer stops the rest.
- **Sealed copies of your libraries show up in KiCad's chooser**, so the people you send the
  project to can place more of these parts. Only copies of KiCad's own libraries are hidden. A
  copy that 0.2.0 made stays hidden until you make it visible in KiCad's library list.
- **Backups** are called `<file>.bak`, `<file>.1.bak`, and so on, so one ignore rule for `*.bak`
  covers them all.
- **`init`** saves full paths, refuses a vault that kt couldn't use later, and leaves it to
  the first `sprout` to create a vault file. Enter takes the folder that it suggests, and you can
  drag a folder into the terminal.

### New

- `kt mcp` gives AI agents the checks and previews as tools, over the Model Context Protocol, so
  an agent can find a mistake, correct it and check again. It needs Python 3.11 and
  `kicad-terrarium[mcp]`.
- `kt circuit` shows what every pin of a design leads to, in a few lines for each part, so your agent
  can compare the whole circuit with the datasheets. It also has KiCad's rule check, what is different
  on the board, and which parts aren't KiCad's own. It is the only command that needs KiCad.
- A part brings its footprint and its 3D model along when `sprout`, `pluck` or `browse` copies it,
  so your vault can hold complete parts. kt finds them in the project, beside the symbol library,
  as converters and part websites write them, or in the libraries that you added to KiCad. If a
  footprint isn't there, the symbol comes alone as before, and kt says so. If your design uses a
  footprint of your own for the symbol, that one comes along. `docs/settings.md` has the details.
- `sprout` finds a part that a project borrows from a library elsewhere on your computer. Before, it
  only looked at the libraries inside the project. The same goes for `pluck --from PROJECT`.
- After `seal` the copied symbols ask for the footprints in the project, so a part that somebody
  places again still has its footprint.
- `kt audit` compares parts with their datasheets. The tool `prepare_audit` names the parts that
  are worth it, and the agent notes their pins and package in `datasheets/<part>.json`. kt then
  reports swapped and missing pins, other pin names, and pads that are in the wrong place.
  `docs/datasheets.md` has the details.
- Without a datasheet, `audit` finds pads that no pin uses, diodes that would be fitted
  backwards, and chips whose pads are numbered the wrong way round. A pin that KiCad marks as
  unconnected may have no pad.
- `audit` compares the pins of a placed part with the board's own copy of its footprint. It warns
  if the library's version has lost a pad since then, as KiCad's USB-C sockets did, or has a pad or
  a hole elsewhere. `seal` saves the board's version in the project. So a footprint that you changed
  on the board only, for example to move its holes, is safe from the next update.
- `audit` also warns if a symbol has other pins in its library by now, so that an update would take
  a wire off its pin. KiCad has moved the pins of many of its symbols. `seal --level sealed` keeps
  your design's version of them.
- `verify` finds sheets that KiCad can't open and says what is wrong in them. Scripts and AI agents
  sometimes write such a sheet, for example with comments in it or with forms that KiCad doesn't
  know.
- The root sheet of a project may have another name than the project, as KiCad 10 allows.
- `seal` no longer stops at a part that KiCad has renamed or removed, or whose library is lost. It
  takes the part from the project's own sheets and board and names it. If you keep the library in
  the project, it gets what it lacks. `docs/seal.md` says when this isn't possible.
- `--json` works on every command except `init`, `browse` and `mcp`. `docs/json.md` describes
  the fields and the problem codes.
- Projects saved by KiCad 11 can be sealed and checked. This was tested with 11.0.0-rc1.
- `docs/ci.md` has a GitHub Actions workflow that checks a project on every push, and
  `docs/jlc2kicad.md` shows how to use parts from JLC2KiCad.
- `kt browse` works in any folder. Outside a project you choose which one a part goes into.
- `kt browse` has a new look. It draws the selected part with its pin names and numbers, and
  says what the library says about it and whether its footprint and 3D model come along. The
  search shows results while you type. A fern moves in the wind beside the list; `"fern": false`
  in the settings takes it out.
- `kt` without a command shows the first steps, and a fern grows over its name. Any key ends the
  movement. Where text can't move, or `"fern": false` is set, it is a still picture.
- Results are easier to read. The verdict comes first, then short lists that name each thing once,
  then the command that helps. `--precise` shows every message, now also for `verify`. A fern grows
  beside a project that `seal` has just completed.
- `examples/borrowed-parts` is a small project to try kt on.
- `sprout` adds to the vault's library of the same name, also when it is in a subfolder.
- `list` and `browse` leave out backup folders and what matches the new `project_ignore`
  setting. `list --all` shows them.
- Large boards are checked in seconds, and a vault with all of KiCad's symbols opens in a few.
- kt runs on Windows, except for `browse`. A project that is sealed there has the same bytes as one
  that is sealed on a Mac.

### `verify` and `audit` now catch

- library tables and libraries that KiCad drops: one unreadable file in a library folder, such as
  a footprint with a pad that has no number, a missing or unknown format version, a wrong library
  type, a row that is switched off;
- paths that only work on this computer: absolute ones, relative ones in a library table, links
  that leave the project, variables that others don't have, and names whose upper and lower case
  differ from the file;
- files without their content: empty files, Git LFS placeholders, and embedded 3D models
  whose data isn't there;
- footprints that only one sheet instance or design variant uses;
- parts that somebody changed inside KiCad's own library. Nobody else has that version, so
  `seal` copies it and `audit` reports it as `edited-kicad-part`;
- your own 3D models inside KiCad's model folder, also on a computer that doesn't have them.
  Every model that KiCad ships is on kt's list. Models that KiCad's footprints ask for in vain,
  or that only an older KiCad had, are no problem of your project, so kt accepts them;
- a part whose sheet has no copy of its symbol, so KiCad can't draw or connect it;
- SPICE models and drawing sheets outside the project, as a warning;
- a sealed symbol that would lose its footprint when it is placed again.

### kt now refuses

- to change a project from anything but its only root sheet. Sealing a sub-sheet used to
  remove every part that only the rest of the project used;
- two libraries that define a used part differently. Before, the first one won without a word;
- to combine symbols from different file formats if one of them would change its meaning;
- KiCad 11 pin maps, because renaming a library under one can connect pins to other pads;
- to write through links, or to a library that it didn't create or that is registered under
  a second name;
- a 3D-model path that matches two different files, and footprints or libraries whose names
  differ only in upper and lower case;
- to add a part that needs a newer KiCad than the project, because the older one would drop the
  whole library;
- to change a project or vault while another kt does. Before, two `kt seal` runs could undo
  half of each other's work and delete the backups.

### Finding libraries

- kt uses one KiCad version for settings, libraries and path variables: the one that last
  saved the project. `KICAD_TERRARIUM_KICAD=10.0` overrides that.
- Variables are looked up in KiCad's order, `KICAD_CONFIG_HOME` works, and libraries from
  KiCad's Plugin and Content Manager are found.
- `seal` shows where each part is copied from. If one is missing and the project has no copy that
  would do, it says whether its library isn't registered, can't be found, or doesn't contain it.
- `verify` and `audit` follow the path to a 3D model as KiCad does. It can use the project's own text
  variables, or start in the project folder or beside the footprint's library. Such a path stays as
  it is when you seal. Library tables can use the project's variables too.
- A library that is in the project but not in its library table is named as such by `verify`, and
  `seal` only adds it to the table. A folder with footprints doesn't need the ending `.pretty`.
- In a folder without a KiCad project, or with several, kt says which ones are there or below it.
- `browse`, `list` and `sprout` also offer a project's libraries outside its `library/` folder.

### Fixed

- Messages have the name that a part has in this project, also if its sheet belongs to another one
  as well.
- One broken library in a vault no longer stops `list`, `browse`, `pluck` or `sprout`.
- Ctrl-C during a write puts everything back. Undoing a write never overwrites a newer edit.
- A `seal` that a power cut or `kill -9` stopped halfway is finished by the next one.
- A plan is dropped if any file it was based on has changed, not only the files it writes.
- A second `seal` has nothing to do, also after KiCad saved a sealed library again.
- A part that you take from a sealed project gets the name of its library back. It used to arrive in
  the next project as `Terrarium__terrarium__Sensors`.
- Changing a row of a library table keeps its options, description and place.
- Links, properties and model paths written without quotes, and sub-sheets saved by KiCad 6,
  are read. They used to be skipped without a word.
- A part keeps its connections after `seal` when its `lib_name` has the library in it, as in
  some files of KiCad 8. Custom design rules that name a footprint library keep working too, and
  `seal` repairs those that 0.2.0 disconnected. If a component class names a library that gets a
  new name, `seal` stops and says what to change.
- If a project has a folder called `Library`, `seal` on a Mac writes paths that work on Linux too.
- A note such as "N/A" in the footprint field of a part that isn't on the board no longer
  stops `seal`.
- `audit` says once what several parts or sheets have in common, and doesn't look for lost sheets
  in the folders that KiCad 10 makes when it restores an older version.
- An error about a damaged file names the file.
- A file with something after its end, such as one bracket too many, is read as KiCad reads it.
- Boards saved by KiCad 9 with teardrop settings, and symbols in libraries rescued by KiCad 5,
  can be read.
- A `.kicad_pro` file that starts with a byte order mark can be read.
- Mistakes in the settings file name the file and the field. A project path that doesn't exist
  is no longer called "not a .kicad_sch file".
- Output to a file or another program is no longer wrapped, and a character such as `Ω` no
  longer stops kt on Windows.
- A library on somebody else's Windows computer, such as `C:/Users/…`, leaves the project's table
  once `seal` has copied its parts, also on a Mac or Linux. Messages name the path as it is written.
- `fit` shows the whole name of a footprint that has square brackets in it.

## 0.2.0 — 2026-08-27

First release-candidate beta after the repository-wide product and engineering
audit. The earlier in-repository `1.0.0` label was never published or tagged and
overstated the project's readiness; versioning now reflects its real maturity.

### Product direction

- Reframed Terrarium around both halves of its purpose: add custom symbols to a
  new project in a few keystrokes, then ship source-complete, self-contained
  professional handoffs.
- Added file vaults, ordinary directory vaults with nested sub-libraries, and
  KiCad unpacked `.kicad_symdir` discovery.
- Added duplicate-symbol disambiguation by nickname or full nested path with
  `--from-library`, plus sprout targets such as `--library sensors/environmental`.
- Defined `seal` as focused, in-place project finalization; copying and archiving
  remain the responsibility of normal filesystem or version-control tools.
- Replaced pruned same-nickname shadows with namespaced project dependencies
  such as `Terrarium__Connector`, so the complete global KiCad library remains
  searchable while used project symbols resolve from portable local sources.
- Made every `pluck` entry point preserve the complete source identity and map it
  deterministically to a visible `Terrarium__<source>` workbench library.
- Removed the prototype `prune` and `graft` commands: sealing already minimizes
  managed dependencies, while destructive cleanup and arbitrary renaming do not
  belong in the compact core workflow.
- Completed the physical half of sealing: used footprint sources now receive the
  same collision-free project namespace, while schematic assignments, board
  links, and `fp-lib-table` registrations move together.
- Added custom 3D-model containment. External models move to deterministic
  project paths; project-contained, embedded, and standard KiCad models retain
  their appropriate references.

### Reliability and correctness

- Replaced indentation-sensitive schematic discovery and regex table parsing
  with a string-aware S-expression source-span scanner.
- Namespaced sealing edits only actual `lib_id` and cached-symbol identifiers;
  matching descriptions and values are untouched.
- Added deep verification of registration uniqueness, project containment,
  source existence, exact used definitions, inheritance parents, and unpacked
  directory conflicts.
- Made broken project-table shadows authoritative rather than silently falling
  back to a global entry.
- Added cross-platform KiCad config locations, semantic version-directory
  ordering, relative table URIs, nested-table cycle handling, and custom path
  variables from `kicad_common.json`.
- Normalized nested or machine-specific registrations for already-local sources
  into direct `${KIPRJMOD}` entries, and made deep verification reject absolute
  paths, user variables, and project-table symlinks that would break on move.
- Added explicit diagnostics for missing paths, unresolved variables, malformed
  tables, and unsupported DB/HTTP/foreign sources.
- Made same-name, different-definition merges hard conflicts.
- Validated library nicknames and nested vault paths to prevent output escape.
- Refused mutating traversal through external sub-sheets.

### Safe writes

- All normal write commands now build one complete operation plan before
  mutation.
- Added filesystem-boundary enforcement, expected-content hashes, KiCad lock
  checks, same-directory staging, `fsync`, atomic replacement, rollback after
  partial failure, and unique adjacent backups.
- Dry-run uses the same plan as real execution.
- Missing definitions abort a seal before any empty library or partial table is
  written.
- Added automatic migration for legacy libraries explicitly identified as
  Terrarium-managed. Library creation, exact reference rewrites, table changes,
  and old-shadow retirement are one rollback-safe operation with adjacent
  backups for every changed or retired file.

### Fit and audit

- Retained `fit` as a central feature, but made its assumptions explicit through
  named policies.
- The `hand-solder` policy describes itself as an assembly baseline, not an
  electrical qualification model.
- Custom sizing rejects malformed/duplicate thresholds, missing catch-alls, and
  malformed footprint IDs instead of silently broadening a rule.
- Fit only touches empty, on-board, non-DNP resistor and generic non-polar
  capacitor placements; it refuses to infer inductor or polarized-capacitor
  packages.
- Audit now understands formatting-independent placed symbols, respects
  on-board/DNP state, reports missing cached pin data, checks only used footprint
  models, verifies `${KIPRJMOD}` model existence, and discovers orphan sheets
  recursively.
- Audit now distinguishes project-contained footprint sources from personal or
  global sources, treats non-traveling custom model paths as errors, and checks
  model references embedded in the matching board.
- Verify now proves footprint definitions and non-stock model containment in
  addition to editable symbol-source completeness.
- Audit warnings remain visible but no longer masquerade as fatal errors; only
  error-level findings produce a failing exit status.

### CLI and terminal design

- Split the previous 973-line `cli.py` into cohesive inspect, transfer, setup,
  browser, presentation, and workflow layers.
- Added `--version`, `--color auto|always|never`, `NO_COLOR`, and
  `--theme auto|dark|light`.
- Replaced bright check/cross ornament with restrained semantic status labels.
- Replaced the sunset banner with adaptive botanical gradients for dark and
  light/beige terminal backgrounds.
- Embedded the fixed banner directly and removed the runtime `pyfiglet` dependency.
- Added `/` search to the interactive browser.

### Engineering

- Added precise domain records for IDs, placements, table entries, resolution,
  and diagnostics.
- Enabled strict mypy, Python 3.10 targeting, typed-package metadata, branch
  coverage, a 75% CI floor, distribution builds, and `twine check`.
- Expanded the suite from 74 to 160 tests, including adversarial source formats,
  deep verification, library ambiguity, path escapes, lock/stale-write checks,
  rollback, and nested browser transfers.
- Updated CI to test Python 3.10, 3.12, and 3.14 with pip caching, read-only
  permissions, concurrency cancellation, and packaging validation.
- Added a macOS CI gate and narrowed advertised platform support to macOS and Linux.

## 0.1.0 — 2026-08

Initial prototype: scan, byte-preserving symbol extraction, shadow-based seal,
pluck/sprout, fit, prune, audit, verify, graft, and a basic curses browser.

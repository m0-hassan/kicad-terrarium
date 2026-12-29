# JSON output

Every command except `init`, `browse`, and `mcp` takes `--json`. It then prints exactly one JSON
object to standard output, also when it fails, and no other text. Exit codes stay the
same: 0 done, 1 a check found a problem, 2 kt couldn't go on.

```bash
kt verify --json
```

Every object starts with the same fields:

| Field | Meaning |
|---|---|
| `kt` | the version of kt |
| `format` | the version of this description, now 2; it goes up when a field is removed or changes its meaning |
| `command` | the command that ran |
| `ok` | false when the exit code isn't 0 |
| `error` | only when kt couldn't go on: the reason, in one sentence |

New fields can appear at any time, so ignore the ones you don't know. Paths inside the
project are relative to it.

## Fields by command

- **`verify`**: `project`, `level`, `stock_release` (the KiCad release whose library list was used,
  or null), `counts`, `undrawn_models` (3D models that KiCad's own parts name, although KiCad
  doesn't have them, so they are missing for everybody), `gone_sheets` (a sentence for each
  top-level sheet that the project file lists, although it doesn't exist; kt leaves it out),
  `problems`.
- **`audit`**: `project`, `placed_parts`, `datasheet_parts` (how many of them were compared with a
  [datasheet file](datasheets.md)), `problems`, `questions`, `updates`, `without_footprint` (parts
  that still need one, while most parts aren't on the board), `gone_sheets` as for `verify`, and
  `unchecked_connections`: why the connections weren't checked, or null if they were. `questions`
  are what kt can't decide from the files, because the design can have a reason. `updates` are parts
  that are right as they are, but that an update from the library or from the schematic would
  change. Both lists have the same fields as `problems`, with the `level` `question` or `note`, and
  don't count as problems.
- **`circuit`**: `project`, `remarks` (sentences on why this may not be the whole circuit), `parts`,
  `board_differences` (a list of sentences, or null if no part is on a board yet), `rule_check` (what
  KiCad's ERC found, with `code`, `level`, `message` and `places`), and `texts` on the sheets. A part
  has `reference`, `value`, `footprint`, `symbol`, `sheet`, `fitted` (false for DNP), `not_kicads`
  (what isn't exactly KiCad's own, or null), and `pins` with `number`, `name`, `type` and `net`, which
  is null for an open pin. If a symbol has several pins with one number, the number is listed once for
  every net that it's on.
- **`scan`**: `project`, `sheets`, `placements`, `libraries` with `name`, `placements`, and
  `symbols`, `gone_sheets` as for `verify`, `problems`.
- **`list`** without a target: `projects` with `name` and `path`, `left_out`,
  `missing_roots`. With a target: `source`, `libraries` with `name` and `symbols`,
  `problems`.
- **`pluck`** and **`sprout`**: `symbol` as it is called at its destination, `library`,
  `parents`, `footprints`, `dry_run`, `changes`. For `sprout` the paths in `changes` are relative
  to the vault.
  `footprints` has an entry for each copied symbol that can have a footprint. `asked_for` is the
  name at the source, and `name` the one that it has now. `in_design` is the one that the project
  gives the part everywhere, if that isn't `asked_for`. `state` is `copied` if the footprint is in
  the new place, `kicad` if it comes with KiCad, `missing` if it isn't here, and `none` if the
  symbol names none. `models` are the paths of the 3D models that came along, `kicad_models`
  those that come with KiCad, and `missing_models` those that lead to no file, or to one that
  KiCad can't read.
- **`fit`**: `project`, `policy`, `assigned`, `left_unassigned` with `reference`, `value`, and
  `reason`, `gone_sheets` as for `verify`, `dry_run`, `changes`.
- **`seal`**: `project`, `level`, `kicad`, `libraries`, `left_out` (KiCad's own libraries that stay
  outside at the `portable` level, with `kind` and `name`), `missing_sheets` (a sentence for each
  sheet that is drawn on another one, but doesn't exist), `gone_sheets` as for `verify`,
  `custom_models`, `missing_models`, `undownloaded_models` (those of them that are still in Git
  LFS), `closed_downloads` (true if a model is lost and kt isn't allowed to look for it in the
  Downloads folder), `found_models` (3D models whose `path` leads nowhere, with the `file` that is
  meant: one of the same name in the project, or KiCad's own; `copied_from` is the file in the
  Downloads folder if the model was only there), `recovered` (parts that no library here has, taken
  from the project's own sheets and board, with `kind`, `library` and `name`), `found_footprints`
  (footprints that only had a `file` in the project's or the Downloads folder, in no library),
  `named_footprints` (the new `name` of each `footprint` that didn't say which library it is from),
  `left_symbols` and `left_footprints` (those that kt can't copy, with their `parts` and the
  `reason`; they keep their names), `different` (the same for parts that KiCad has with other pins,
  pads or holes than the design), `dry_run`, `changes`, `problems`, which lists what `seal` couldn't
  fix, and `audit_problems`, the errors of `audit` that a seal doesn't repair. They don't change
  `ok`, and the list is empty if there is nothing to seal. In `libraries`, `edited` names the parts
  that somebody changed in KiCad's own library on this computer, and `no_longer_registered` the
  libraries that leave the project's table.

Each entry of `changes` has an `action` (`write`, `delete`, or `mkdir`), a `path`, and a
`description`. With `--dry-run` it is what would happen, without it what happened.

`level` is `portable`, the default, or `sealed`.
[The levels](commands.md#the-levels-portable-and-sealed) says what each one means.

## Problems

Each entry of `problems` has a `level` (`error` or `warning`), a `code`, a `message`, and a
`path`. Rely on the code. Messages may be reworded at any time.

| Code | Meaning |
|---|---|
| `absolute-path` | a path that only exists on this computer |
| `backslash-path` | a path written with `\` |
| `bridged-part` | both ends of a resistor, a coil or another small part are on the same net, which has no effect; not for 0 Ω |
| `crystal-capacitors` | a crystal with nanofarads at both pins, where it needs picofarads |
| `datasheet-pin-mismatch` | a pin number that only the symbol or only the datasheet file has |
| `disabled-library` | a used library is switched off in the table |
| `doubled-pin` | a symbol has one pin number twice, and the two lead to different nets, although a pad has only one |
| `duplicate-registration` | one library name with two different paths |
| `duplicate-symbol` | an unpacked library defines a symbol twice, differently |
| `edited-kicad-part` | one of KiCad's own parts has other pins or pads here, because somebody changed it in KiCad's library on this computer |
| `external-board` | the board file is a link that leaves the project |
| `external-drawing-sheet` | the frame and title block come from a file outside the project |
| `external-footprint-library` | a footprint library of yours hides KiCad's own with the same name, so others get other footprints |
| `external-library` | a used library that is neither in the project nor in its table |
| `external-model` | a 3D model outside the project |
| `external-path` | a path or link that leaves the project and its Git repository |
| `external-project-table` | the library table is a link that leaves the project |
| `external-simulation-model` | a part's SPICE model is a file outside the project, or its path has backslashes, which only Windows follows |
| `external-symbol-library` | a symbol library of yours hides KiCad's own with the same name, so others get other symbols |
| `footprint-changed` | in `updates`: the footprint has other pads or holes on the board than in its library, so updating it would disconnect a pin or move something |
| `inheritance-cycle` | symbols that extend each other in a circle |
| `invalid-board` | a board that KiCad can't open; the message says what is wrong in it |
| `invalid-datasheet-file` | a datasheet file that kt can't use |
| `invalid-footprint` | a footprint that KiCad can't read, which then drops the whole library; the message says what is wrong in it |
| `invalid-footprint-id` | a footprint name that isn't `Library:Name` |
| `invalid-library` | a symbol library that KiCad can't read; the message says what is wrong in it |
| `invalid-project` | the project couldn't be checked at all; `error` is there too, and the exit code is 2 |
| `invalid-schematic` | a sheet that KiCad can't open; the message says what is wrong in it |
| `invalid-symbol-id` | a symbol name that isn't `Library:Name` |
| `invalid-table` | a library table that KiCad can't read |
| `lost-ground` | capacitors that meet on a net that leads nowhere else, and none of them goes to ground |
| `mirrored-footprint` | a question: a chip's pads are numbered clockwise, as if drawn from below |
| `misplaced-model` | a 3D model whose path leads nowhere, although KiCad comes with it, or a file with its name is in the project |
| `missing-cache-symbol` | a placed part without the copy of its symbol in the sheet, so KiCad can't draw or connect it |
| `missing-footprint` | a used footprint isn't in its library |
| `missing-library` | a registered library doesn't exist |
| `missing-model` | a 3D model that is neither in the project nor on this computer, or is empty |
| `missing-path` | a file or folder that doesn't exist |
| `missing-project-table` | the project has no library table |
| `missing-symbol` | a used symbol, or its parent, isn't in its library |
| `newer-library` | a library that needs a newer KiCad than the schematic |
| `newer-stock-part` | one of KiCad's own parts that older releases don't have yet |
| `nonportable-model` | a 3D model that only this computer has: others can't follow its path, or it is in KiCad's folder but doesn't come with KiCad |
| `nonportable-path` | a table path that only works on this computer |
| `outside-folder` | libraries, sheets or 3D models beside the project folder, in the same Git repository |
| `package-differs` | pads that are small, or only partly where the datasheet's package has them |
| `package-mismatch` | the footprint isn't the package that the datasheet file names |
| `package-not-compared` | this computer lacks KiCad's own footprint for that package, or its file is damaged |
| `pad-without-pin` | a question: the symbol has no pin for the thermal pad of a chip, or for pads after the last pin |
| `pin-map-not-checked` | a part with a KiCad 11 pin map, which `audit` can't judge |
| `pin-name-differs` | a pin has another name in the datasheet file, or none in the symbol |
| `pin-pad-mismatch` | a pin without a pad; a question if the part may not need it, and in `updates` if somebody connected another pad on the board instead |
| `pins-elsewhere` | the symbol has pins that KiCad's own symbol for the same part to buy has elsewhere, so one of the two is wrong; a question for parts with three pins, which differ between makers, and if the value says that it is another part |
| `plug-order` | a plug for Qwiic or STEMMA QT cables whose pins aren't GND, 3.3V, SDA and SCL in this order; a question if only its shape or its name is the same |
| `project-root` | the sheet is only part of the project in its folder |
| `reversed-diode` | a diode or LED with its anode on the pad for the cathode; a question if KiCad didn't draw the footprint, or if its wires fit the footprint all the same |
| `reversed-part` | an LED, a diode, a transistor or an electrolytic capacitor that is connected the wrong way round; a question for an LED that leads to a chip, and for a bipolar transistor |
| `skipped-library` | a library that `list` or a search left out |
| `split-supply` | one voltage has two nets, such as `+3V3` and `+3.3V`, and nothing feeds one of them |
| `start-pin` | a pin of an ESP32 module or an STM32 that keeps it from starting its program, such as EN left open or BOOT0 on the supply |
| `supply-mixed-up` | a ground pin on a supply, or a supply pin on ground; a question if the part can be a module, a plug for something else, or a chip that works below ground or whose ground has another name |
| `swapped-lines` | two data lines that are swapped, such as SDA and SCL, MOSI and MISO, or D+ and D-, going by the names of the nets or of the pins at both ends; a question if only their labels may be wrong, if a program can exchange the lines itself, or if the chip may also be the one that selects the others |
| `swapped-pins` | a pin has the name that the datasheet file gives another pin |
| `symbol-changed` | in `updates`: the library has moved, renamed or closed pins of a symbol since the part was placed, so updating it can disconnect them |
| `table-cycle` | library tables that include each other |
| `unassigned-footprint` | a test point without a footprint, or a part without one that isn't on the board, although parts there need it; a question if it may be beside the board, on wires |
| `unchecked-footprints` | parts that aren't on the board and whose footprints aren't on this computer, so their pads weren't compared |
| `unchecked-models` | kt has no list of this KiCad version's own 3D models |
| `undownloaded-model` | a 3D model that is still in Git LFS; `git lfs pull` downloads it |
| `unknown-format` | a file format that this version of kt doesn't know |
| `unknown-stock-library` | kt has no list of this KiCad version's own libraries |
| `unlisted-library` | a used library is in the project, but not in its library table |
| `unreadable-model` | a 3D model outside the project that isn't in a format that KiCad can read, such as STEP or VRML |
| `unstored-model` | an embedded 3D model without its data in the file |
| `unsupported-library-format` | a library that isn't stored as KiCad files |
| `unsupported-library-type` | a library of another program or service |
| `unused-datasheet-file` | a datasheet file that belongs to no part |
| `usb-c-resistors` | a USB-C socket that takes power without its two resistors, or with other ones than 5.1k, so some or all chargers give none |
| `wrong-pin-order` | a transistor or crystal whose symbol is numbered for another package than its footprint; a question if its wires fit the package all the same |
| `wrong-spelling` | upper and lower case differ from the file on disk |

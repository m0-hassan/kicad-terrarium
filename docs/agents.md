# Use kt from an AI agent

`kt mcp` is a server for the Model Context Protocol, which agents such as Claude Code and Codex use
to call tools. It gives them kt's checks, tells them which datasheets to read, and says what to do
next. So an agent can find a wrong part, correct it, and prove that it is right now.

## Set it up

The server needs Python 3.11 or newer and one more package:

```bash
pipx install --force "kicad-terrarium[mcp]"
```

Add it to Claude Code or Codex with one command:

```bash
claude mcp add --scope user kicad-terrarium -- kt mcp
codex mcp add kicad-terrarium -- kt mcp
```

Most other agents read a JSON file like this one. The first key is `servers` in VS Code's own file
and `context_servers` in Zed's:

```json
{
  "mcpServers": {
    "kicad-terrarium": { "command": "kt", "args": ["mcp"] }
  }
}
```

If your agent doesn't find `kt`, write the full path that `which kt` prints.

## Check a board and correct it

Ask for it in your own words:

> Check this board before I order it. Read the datasheets of the parts that need it.

> Correct what you found, and check again.

1. **`prepare_audit`** lists the parts that are worth a look into the datasheet: symbols and
   footprints that don't come with KiCad, and general symbols such as `Q_NMOS_GSD`. For each one it
   has the references, the order number, the link to the datasheet, and the file for the agent's
   notes.
2. The agent reads the datasheets and writes the pins and the package into these files. It takes
   them from the PDF and not from your symbol, because kt compares the two.
3. **`audit`** compares every symbol, footprint and note. The answer names each mistake and the
   parts that have it.
4. The agent corrects the schematic or the board and calls `audit` again.

The notes are small files in the folder `datasheets`. They stay in the project, and every later
audit uses them, also yours in the terminal. [Compare parts with their datasheets](datasheets.md)
says what is in them and what kt compares.

## Make a project complete

> Make this project complete, so that everybody can open it.

**`verify`** says which libraries and 3D models others don't have, and **`preview_seal`** what would
change. Then the agent runs `kt seal` in its terminal, as you would, and calls `verify` again. An
agent without a terminal asks you to run it.

## What it saves

In December 2026 we gave two tasks to Claude Haiku 5.5, a small model, and to Claude Opus 5.6, a
large one, with kt and without it. Without kt they had KiCad's own command line and Python.

**Make a project complete.** We took ten public projects that are complete as published, and moved
their own symbols, footprints and 3D models to a folder that only KiCad on this computer knew. The
agent had to prepare each one for a colleague who has nothing but KiCad.

| Median of ten projects | small model with kt | without | large model with kt | without |
|---|---|---|---|---|
| time | 37 s | 166 s | 87 s | 114 s |
| tokens read | 213,000 | 758,000 | 299,000 | 418,000 |
| tokens written | 7,200 | 29,700 | 8,100 | 10,200 |
| cost | $0.010 | $0.034 | $0.72 | $0.75 |

All 40 results were complete: KiCad found every part, and no connection and no copper had changed.
In 19 of the 20 runs without kt, the agent wrote its own scripts to read and change KiCad's files.
With kt, the small model hardly wrote any. The large one still did, to check what kt had done. `kt
seal` alone needs less than a second for each of these projects.

**Find the mistakes in a design.** We planted two mistakes in each of ten other boards, such as
swapped pins, a wrong package or a diode the wrong way round, and gave the agents the datasheets.
With kt they named every one, and without kt all but one, which they called worth checking. It took
about the same time, and with kt it cost 10 to 20 % more. So kt doesn't make an agent see more. It
keeps what the agent has read: the notes stay in the project, and after every change `kt audit`
compares them again in half a second, without an agent.

<details>
<summary>The ten projects that were made complete, each at the version that was used</summary>

Each has one sheet, 15 to 114 parts, and symbols, footprints and 3D models of its own.

[jandros/Urkel](https://github.com/jandros/Urkel/tree/4d43c416b24c),
[KabukiFlux/Duplicanator-Scart-Duplicator](https://github.com/KabukiFlux/Duplicanator-Scart-Duplicator/tree/6ba5ec0b55c7),
[MouaadO/synchronous-buck-converter](https://github.com/MouaadO/synchronous-buck-converter/tree/0cbd8d325a71),
[myles-parfeniuk/wsen_hids_breakout](https://github.com/myles-parfeniuk/wsen_hids_breakout/tree/924afcb3a51f),
[orz-style/KiCad-RailcomDisplay](https://github.com/orz-style/KiCad-RailcomDisplay/tree/32074d1b983d),
[rabbits-robotics/gamma_turret_p4x_pcb](https://github.com/rabbits-robotics/gamma_turret_p4x_pcb/tree/20e895400953),
[RemiFM/ACDC_TUNS700F](https://github.com/RemiFM/ACDC_TUNS700F/tree/bcd815de7035),
[Searn-1007/ME4169-ViXuLy](https://github.com/Searn-1007/ME4169-ViXuLy/tree/dd6b2fdca50c),
[sideburn/fujinet-xebook-kicad](https://github.com/sideburn/fujinet-xebook-kicad/tree/109895804517),
[silicium-org/occitel_mini](https://github.com/silicium-org/occitel_mini/tree/e899ab8286d1)

</details>

## All tools

| Tool | Answer |
|---|---|
| `circuit` | what every pin of every part leads to, as plain text |
| `verify` | whether every symbol, footprint and 3D model is in the project or comes with KiCad |
| `prepare_audit` | the parts to look up in their datasheets, and where to note what they say |
| `audit` | symbols, footprints and datasheets that don't match, lost footprints, sheets and models |
| `scan` | the sheets of a project, and the symbols it uses from each library |
| `list_projects` | the projects in the folders that you gave `kt init` |
| `list_symbols` | the symbols in your vault, a library or a project; it can search by name |
| `preview_seal` | what `kt seal` would change |
| `preview_pluck` | what `kt pluck` would change to add one part |
| `preview_fit` | which empty footprints `kt fit` would fill, and which not and why |

All others answer with the same fields as [the JSON output](json.md). A long list is cut, and the answer
says so. The tools themselves only read, so your agent can call them at any time without asking you.
Changes go through the `kt` command, with its backups and its checks, or through the agent's own
editor.

For each part, `prepare_audit` has `references`, `value`, `symbol`, `footprints`, `part_numbers`
(fields such as `MPN` or `LCSC`), `datasheet` (the link in the schematic), `file`, `file_exists`,
and `reasons`. `left_out` counts the parts with three or more pins that are KiCad's own.

| Reason | Meaning |
|---|---|
| `own-symbol`, `own-footprint` | KiCad doesn't have it, so somebody drew, downloaded or generated it |
| `changed-symbol` | somebody changed the pins of KiCad's symbol, or it is from KiCad 7 or older |
| `general-symbol` | KiCad has it for many parts, such as `Q_NMOS_GSD`, with a version for each order of pins |

## What leaves your computer

kt sends nothing anywhere. Your agent sends what it reads to the company that runs its model, also
the names and paths in kt's answers.

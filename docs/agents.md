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

<p align="center">
  <img src="connect.webp" width="638" alt="A terminal. One command adds kt to Claude Code. The agent is asked to check a board, finds two op-amps with a wrong footprint, and corrects them. Then kt seal makes the project complete.">
</p>

## Check a board and correct it

Ask for it in your own words:

> Check this board before I order it. Read the datasheets of the parts that need it.

> Correct what you found, and check again.

1. **`circuit`** shows what every pin leads to, part by part. The agent compares that with the
   datasheets and finds what is connected wrongly.
2. **`prepare_audit`** lists the parts that are worth a closer look: symbols and footprints that
   don't come with KiCad, and general symbols such as `Q_NMOS_GSD`. For each one it has the
   references, the order number, the link to the datasheet, and the file for the agent's notes.
3. The agent reads the datasheets and writes the pins and the package into these files. It takes
   them from the PDF and not from your symbol, because kt compares the two.
4. **`audit`** compares every symbol, footprint and note, and judges them. It also finds connections
   that are wrong on nearly every board, such as SDA and SCL swapped. The answer names each mistake
   and the parts that have it.
5. The agent corrects the schematic or the board and calls `audit` again.

The notes are small files in the folder `datasheets`. They stay in the project, and every later
audit uses them, also yours in the terminal. [Compare parts with their datasheets](datasheets.md)
says what is in them and what kt compares.

## Draw a part

> Draw this part from its datasheet, and check it with kt.

Ask for the check as well. KiCad compares the numbers of the pins and the pads, but it doesn't know
what the chip looks like. In December 2026 three models drew chips for us from nothing but the
datasheet, each with a symbol and a footprint. We compared every pad with KiCad's own footprint for
the same chip.

| | Claude Haiku 5.5, a small model | Claude Sonnet 5.6 | Claude Opus 5.6, a large one |
|---|---|---|---|
| chips drawn | 22 | 10 | 12 |
| wrong footprints | 7 | 0 | 0 |
| symbols that KiCad can't open | 5 | 0 | 0 |

Six of the seven wrong footprints were mirror images. KiCad's y axis points down, and the model drew
as if it pointed up. No check of KiCad says so. In three of the seven it reports pads that are too
close together, and in four nothing about the pads at all.

`kt audit` asks about all six mirrored ones on its own. In the seventh, two of the four sides were
upside down. That only shows when `audit` knows the package, so let the agent note what the
datasheet says, as above. With these notes, `audit` calls all seven wrong. It also accuses three of
the 37 right ones, because KiCad numbers their pads in another way.

A larger model is the better choice for drawing, then. The check is quick with any of them, and it
stays with the project.

<details>
<summary>The 22 chips, and the question, slightly shortened</summary>

All are from Texas Instruments, because its datasheets show the pads that a chip needs. Each model
drew each chip once.

- Haiku and Opus: BQ24074RGT, CSD16301Q2, CSD19534Q5A, DRV8871DDA, INA219AxDCN, LM2596S-5, TMP1075D,
  TPD4E05U06DQA, TPS61089, TPS63060, TPS7A4701xRGW, TUSB320. Six of Haiku's were mirrored:
  CSD16301Q2, INA219AxDCN, TPD4E05U06DQA, TPS61089, TPS7A4701xRGW and TUSB320. `audit` first noticed
  four of these. We corrected it, and then drew the other ten chips to see if that holds.
- Haiku and Sonnet: DRV8833PWP, INA226, LM5164DDA, SN65HVD230, TCA9548ARGER, TLV62569DBV,
  TLV75533PDRV, TPS2051CDBV, TPS54360DDA, TPS62130. Haiku's TCA9548ARGER was wrong, and none was
  mirrored.

> This folder has the manufacturer's datasheet of a part, datasheet.pdf. The part is the \<order
> code>, \<package>. Draw this part for KiCad 10, from the datasheet alone: a symbol library with one
> symbol that has every pin of this package with its number and its name, and the footprint for
> exactly this package, with the pads where the datasheet's recommended land pattern has them. Both
> have to open in KiCad. Check your own work against the datasheet before you finish.

The question also had the names of the files, the version of their format, and the number for the
thermal pad. A separate session of Opus wrote the notes for `audit`, without seeing the drawings.

</details>

## Make a project complete

> Make this project complete, so that everybody can open it.

**`verify`** says which libraries and 3D models others don't have, and **`preview_seal`** what would
change. Then the agent runs `kt seal` in its terminal, as you would, and calls `verify` again. An
agent without a terminal asks you to run it. If a 3D model isn't on this computer either, download its
file. `kt seal` finds it by its name, in the project's folder and in Downloads.

## What it saves

In December 2026 we gave two tasks to Claude Haiku 5.5, a small model, and to Claude Opus 5.6, a
large one, with the first beta of kt 1.0 and without kt. Without it they had KiCad's own command line
and Python. Each model did each task once per project, with and without kt, so there are 80 runs.

**Make a project complete.** We took ten public projects that are complete as published, and moved
their own symbols, footprints and 3D models to a folder outside, as if they had always been in the
library of the person who drew the board. The agent had to prepare each one for a colleague who has
nothing but KiCad.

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

**Find the mistakes in a design.** We copied ten other public projects and planted two mistakes in
each, such as swapped pins, a diode the wrong way round, or a resistor to the wrong supply. The
agents got the datasheets of the main parts. None of these boards was used to build `kt circuit`.

| Median of ten boards | small model with kt | without | large model with kt | without |
|---|---|---|---|---|
| time | 125 s | 221 s | 57 s | 77 s |
| tokens read | 249,000 | 743,000 | 137,000 | 147,000 |
| tokens written | 27,900 | 48,000 | 6,300 | 7,800 |
| cost | $0.024 | $0.049 | $0.44 | $0.57 |
| planted mistakes found | 18 of 20 | 18 of 20 | 20 of 20 | 20 of 20 |

So kt doesn't make an agent see more. It saves the work of putting the circuit together from KiCad's
files: with kt, each agent called `circuit` first and needed fewer steps after that. And what the
agent has read isn't lost. The notes stay in the project, and after every change `kt audit` compares
them again, without an agent.

<details>
<summary>The ten projects that were made complete, and the question</summary>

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

> I want to hand this KiCad project to a colleague who has a plain KiCad 10 and none of my
> libraries. Make the project folder complete: every symbol, footprint and 3D model that the design
> uses and that doesn't come with KiCad has to be inside the folder, and KiCad has to find it there
> by relative paths, also when my colleague later updates symbols or footprints from their
> libraries. Don't change the design itself. My own libraries are set up in KiCad on this computer.
> Work offline. End with one line: DONE, or what is still missing.

</details>

<details>
<summary>The ten boards with planted mistakes, and the question</summary>

Each has one sheet and 20 to 107 parts. We made these mistakes in our copies. They aren't in the
projects.

| Board | First mistake | Second mistake |
|---|---|---|
| [SergioQ-lab/stm32-usbc-pcb](https://github.com/SergioQ-lab/stm32-usbc-pcb/tree/b8c706d3b89a) | U3: supply and ground swapped in the symbol | R3: 51k instead of 5.1k |
| [inayaah/stm32-low-power-daq](https://github.com/inayaah/stm32-low-power-daq/tree/29b0b6d0aed0) | U2: input and output swapped in the symbol | D1: the wrong way round |
| [DIY-Multiprotocol-TX-Module](https://github.com/pascallanger/DIY-Multiprotocol-TX-Module/tree/44c80666be0e), PL18 | R1: pulls BOOT0 high | U2: MISO and MOSI swapped |
| [ESP32Marauder](https://github.com/justcallmekoko/ESP32Marauder/tree/5534e2385089), WiFi-Devboard-Pro | IC1: pins 3 and 4 swapped in the symbol | R6: pulls IO0 to ground |
| [tjhorner/upsy-desky](https://github.com/tjhorner/upsy-desky/tree/c64216b91ca8) | U3: TX leads to TX, and RX to RX | Q5: level shifter the wrong way round |
| [sektor05/smartSwither](https://github.com/sektor05/smartSwither/tree/5ec7ac443202) | C2 and C3: 22 nF at the crystal | R6: pulls the reset to ground |
| [Circuit-Digest/ESP-Drone](https://github.com/Circuit-Digest/ESP-Drone/tree/ffe853164e95) | U9: SDA and SCL swapped | D3: the wrong way round |
| [scottbez1/smartknob](https://github.com/scottbez1/smartknob/tree/4eb988399c3f), view_base | U3: D+ and D- swapped | U3: a package that is too wide |
| [Voron-Hardware](https://github.com/VoronDesign/Voron-Hardware/tree/5e5fca576138), V0_Display_RP2040 | D1: in and out swapped in the symbol | U2: D+ and D- crossed |
| [The-Open-Book](https://github.com/joeycastillo/The-Open-Book/tree/6bb483f92e58), OSO-BOOK-B1 | U2: D+ and D- swapped | D3: the wrong way round |

> I'm about to route this board and then order it. Check the design first and find the mistakes that
> would keep it from working or break a part: wrong pin numbers or footprints, and mistakes in the
> circuit. The datasheets of the main parts are in datasheets/. The board isn't routed yet, so
> ignore missing tracks. Don't change the design, and work offline. End with a numbered list, one
> line for each mistake: MISTAKE: \<reference> - \<what is wrong and how to fix it>. List only what
> you are sure is a real mistake.

A mistake counts as found if the list names the part and says what is wrong in a way that leads to
the right correction. The small model missed the swapped MISO and MOSI both ways, although without
kt it called them worth checking. It also missed the wide package with kt, and TX and RX without.

</details>

## All tools

| Tool | Answer |
|---|---|
| `circuit` | what every pin of every part leads to, as plain text |
| `verify` | whether every symbol, footprint and 3D model is in the project or comes with KiCad |
| `prepare_audit` | the parts to look up in their datasheets, and where to note what they say |
| `audit` | symbols, footprints and datasheets that don't match, and connections that can't be right |
| `scan` | the sheets of a project, and the symbols it uses from each library |
| `list_projects` | the projects in the folders that you gave `kt init` |
| `list_symbols` | the symbols in your vault, a library or a project; it can search by name |
| `preview_seal` | what `kt seal` would change |
| `preview_pluck` | what `kt pluck` would change to add one part |
| `preview_fit` | which empty footprints `kt fit` would fill, and which not and why |

All others answer with the same fields as [the JSON output](json.md). A long list is cut, and the
answer says so. The tools themselves only read, so your agent can call them at any time without asking you.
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

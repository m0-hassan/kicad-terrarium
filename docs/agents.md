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

In December 2026 we asked Claude Opus 5.6 the same question eight times, four times with kt and four
times without: does every symbol of this board match its footprint, and will somebody else have all
its parts? The board has 127 parts and two op-amps with a wrong footprint.

| Median of four | with kt | without |
|---|---|---|
| time | 42 s | 85 s |
| tokens written | 3,800 | 8,700 |
| tokens read | 107,000 | 188,000 |
| cost | $0.36 | $0.54 |

All eight answers named the wrong footprint. Without kt, the agent wrote its own scripts to read
KiCad's files, each time anew. This is one board and one model, so take it as an example.

## All tools

| Tool | Answer |
|---|---|
| `verify` | whether every symbol, footprint and 3D model is in the project or comes with KiCad |
| `prepare_audit` | the parts to look up in their datasheets, and where to note what they say |
| `audit` | symbols, footprints and datasheets that don't match, lost footprints, sheets and models |
| `scan` | the sheets of a project, and the symbols it uses from each library |
| `list_projects` | the projects in the folders that you gave `kt init` |
| `list_symbols` | the symbols in your vault, a library or a project; it can search by name |
| `preview_seal` | what `kt seal` would change |
| `preview_pluck` | what `kt pluck` would change to add one part |
| `preview_fit` | which empty footprints `kt fit` would fill, and which not and why |

The answers have the same fields as [the JSON output](json.md). A long list is cut, and the answer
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

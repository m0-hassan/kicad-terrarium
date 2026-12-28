# Use kt from an AI agent

`kt mcp` is a server for the Model Context Protocol, which agents such as Claude Code and Codex use
to call tools. It gives them kt's checks, tells them which datasheets to read, and says what to do
next. So an agent can find a wrong part, correct it, and check it again. An agent that works in a
terminal can also do that with [a skill](#give-it-the-skill) instead of the server.

## Set up the server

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

## Give it the skill

A skill is a page that an agent opens when a task fits it. [kt's
skill](../skills/kicad-terrarium/SKILL.md) says how to check a board: follow every connection to
both ends, compare each chip with its datasheet, find out which side is wrong, and leave the rest
alone. It works with the `kt` command in the agent's terminal, with or without the server.

For Claude Code, save it here:

```bash
curl -fsSL --create-dirs -o ~/.claude/skills/kicad-terrarium/SKILL.md \
  https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/skills/kicad-terrarium/SKILL.md
```

Codex and many other agents look in `~/.agents/skills` instead.

## Check a board and correct it

Ask for it in your own words:

> Check this board before I order it. Read the datasheets of the parts that need it.

> Correct what you found, and check again.

1. **`circuit`** shows what every pin leads to, part by part. The agent doesn't have to put the
   circuit together from KiCad's long files. It compares each part with its datasheet and finds what
   is connected wrongly.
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
what the chip looks like. A model can draw a footprint as a mirror image, because the y axis points
down in KiCad and up in most drawings. Every pin still has its pad then, so KiCad has nothing to say
about it. `kt audit` asks about a chip whose pads run the wrong way round.

It knows more once it knows the package, so let the agent note what the datasheet says, as above.
Then `audit` compares every pad with that, now and after every later change.

## Make a project complete

> Make this project complete, so that everybody can open it.

**`verify`** says which libraries and 3D models others don't have, and **`preview_seal`** what would
change. Then the agent runs `kt seal` in its terminal, as you would, and calls `verify` again. An
agent without a terminal asks you to run it. If a 3D model isn't on this computer either, download its
file. `kt seal` finds it by its name, in the project's folder and in Downloads.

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

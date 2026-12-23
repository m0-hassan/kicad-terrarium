# Use kt from an AI assistant

`kt mcp` is a server for the Model Context Protocol, which assistants such as Claude use to call
tools. It runs on your computer, reads your projects, and writes nothing.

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

Most other assistants read a JSON file like this one. The first key is `servers` in VS Code's own
file and `context_servers` in Zed's:

```json
{
  "mcpServers": {
    "kicad-terrarium": { "command": "kt", "args": ["mcp"] }
  }
}
```

If your assistant doesn't find `kt`, write the full path that `which kt` prints.

## What it can ask

| Tool | Answer |
|---|---|
| `verify` | what others would miss |
| `audit` | pins and pads that don't match, lost footprints, sheets and models |
| `scan` | the sheets of a project, and the symbols it uses from each library |
| `list_projects` | the projects in the folders that you gave `kt init` |
| `list_symbols` | the symbols in your vault, a library or a project; it can search by name |
| `preview_seal` | what `kt seal` would change |
| `preview_pluck` | what `kt pluck` would change to add one symbol |
| `preview_fit` | which empty footprints `kt fit` would fill, and which not and why |

The answers have the same fields as [the JSON output](json.md). A long list of problems or symbols
is cut, and the answer says so.

To apply a change, run the command yourself. That makes kt a useful second opinion on projects
that another tool or assistant has edited.

An assistant can also write down what a datasheet says, so that kt can compare a part with it.
[Check parts against their datasheets](datasheets.md#let-an-assistant-write-it) has a prompt for that.

## What leaves your computer

kt sends nothing anywhere. But its answers contain names and paths from your projects, and your
assistant sends them to the company that runs its model.

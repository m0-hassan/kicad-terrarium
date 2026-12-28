# Check a project on every push

This GitHub Actions workflow fails when the project depends on something that is neither in
the repository nor part of KiCad, and shows each problem on the file it belongs to. It doesn't
need KiCad.

Save it as `.github/workflows/kicad-libraries.yml` and set `PROJECT` to your root sheet.

```yaml
name: KiCad libraries

on:
  push:
    branches: [main]
  pull_request:

permissions:
  contents: read

jobs:
  verify:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    env:
      PROJECT: hardware/board.kicad_sch
    steps:
      - uses: actions/checkout@v7
        with:
          lfs: true
          submodules: true
      - uses: actions/setup-python@v7
        with:
          python-version: "3.12"
      - run: pip install kicad-terrarium==1.0.0b4
      - name: Verify
        shell: bash
        run: |
          code=0
          kt verify "$PROJECT" --json > kt.json || code=$?
          jq -r --arg folder "$(dirname "$PROJECT")" '
            def text: gsub("%"; "%25") | gsub("\r"; "%0D") | gsub("\n"; "%0A");
            def name: text | gsub(":"; "%3A") | gsub(","; "%2C");
            (.error // empty | "::error::\(text)"),
            (.gone_sheets[]? | "::warning::\(text)"),
            (.problems[]? |
              (if .path then " file=\($folder + "/" + .path | ltrimstr("./") | name)" else "" end) as $file |
              "::\(.level)\($file)::\(.message | text)")
          ' kt.json
          if [ "$code" = 0 ]; then echo "every used library travels or comes with KiCad"; fi
          exit "$code"
```

- **The version is fixed,** so that a later kt can't change the result of an old commit. Raise
  the number when you want what is new.
- **Use the level you seal with.** If that is `kt seal --level sealed`, write
  `kt verify "$PROJECT" --level sealed` here too. Then KiCad's own parts have to be in the
  project as well.
- **A top-level sheet that only the project's list has** is a warning. Most often somebody deleted it
  on purpose. If you only forgot to add it to the repository, nothing else will tell you, because
  on your computer the sheet is there.
- **`lfs`** and **`submodules`** matter if your models or libraries are stored that way.
  Without the real files `verify` fails, just as KiCad would.
- **`kt audit`** can run the same way. It looks for missing footprints and for pins and pads
  that don't match, and it uses your [datasheet files](datasheets.md).

The runner doesn't have KiCad's own footprints. `kt audit` compares the pins of parts that are on
the board with the pads there, and says in a warning how many others it can't compare. To check
these too, and everything that needs the position of the pads, add this step before it. It
downloads 12 MB:

```yaml
      - name: Get KiCad's footprints
        run: |
          mkdir -p "$RUNNER_TEMP/kicad/footprints"
          curl -fsSL "https://gitlab.com/kicad/libraries/kicad-footprints/-/archive/10.0.9/kicad-footprints-10.0.9.tar.gz" |
            tar -xz --strip-components 1 -C "$RUNNER_TEMP/kicad/footprints"
          echo "KICAD_TERRARIUM_SHARE=$RUNNER_TEMP/kicad" >> "$GITHUB_ENV"
```

This shows that the sources travel. It doesn't replace ERC and DRC, which need
KiCad: `kicad-cli sch erc --exit-code-violations` and
`kicad-cli pcb drc --exit-code-violations`.

Elsewhere, `kt verify path/to/board.kicad_sch` is enough. It exits with 0 when everything is
there, 1 when something is missing, and 2 when it couldn't check. [json.md](json.md)
describes the `--json` output.

# Vaults, `fit` and settings

## Vaults and sub-libraries

A vault is the place for parts you want to use again. All of these work:

```text
custom_symbols.kicad_sym             one library file

terrarium-vault/                     a folder with several libraries
  passives.kicad_sym
  sensors/
    environmental.kicad_sym
    magnetic.kicad_sym

Device.kicad_symdir/                 one of KiCad's unpacked libraries
  R.kicad_sym
  C.kicad_sym
```

Each file in an ordinary folder is a library of its own, named after its path, such as
`sensors/environmental`. A `.kicad_symdir` folder is one library. If several libraries have a symbol
with the same name, kt doesn't guess, and you choose:

```bash
kt pluck SharedPart --from-library sensors/environmental
```

A part from `sensors/environmental` arrives in the project's library
`Terrarium__sensors__environmental`, so it can't hide a library of yours or KiCad's. If you gave the
project [another name](seal.md#new-names-for-the-copies), that stands in front.

To put a part into a library inside the vault:

```bash
kt sprout MySensor --library sensors/environmental
```

kt can read an unpacked `.kicad_symdir` library but can't add to one, so use a file or an ordinary
folder as the vault you `sprout` into. A library file that doesn't exist yet is created.

`sprout` takes a part from the project that you are in, or from the place that you name with
`--from`: another project, a library, or a download. If a project borrows the part from a library
elsewhere on your computer, `sprout` finds it there, as KiCad does. `browse` only lists the
libraries that are inside your projects.

## What a part brings along

`sprout`, `pluck` and `browse` copy a symbol together with its footprint and its 3D model. In the
vault they are side by side, under the name of the library:

```text
terrarium-vault/
  sensors/
    environmental.kicad_sym          the symbols
    environmental.pretty/            their footprints
    environmental.3dshapes/          and the 3D models of these
```

These are ordinary KiCad libraries, and the paths to the 3D models are relative, so you can move the
vault or keep it in Git. To use a library in KiCad without kt, add the `.kicad_sym` file and the
`.pretty` folder to KiCad's library lists, both under the name `environmental`. In a project the
copies go into `library/terrarium/`, as with `seal`.

kt looks for the footprint that the symbol names

1. in the project's own libraries, if the symbol comes from a project;
2. in a folder with the footprint library's name, with or without `.pretty`, beside the symbol
   library or one folder above it;
3. as a loose file beside the symbol library, as part websites offer it, and in a folder
   `footprints.pretty` there if the symbol doesn't name a library;
4. in the libraries that you added to KiCad.

Only the exact name counts. If the footprint isn't there, the symbol comes alone, and kt says so.
What comes with KiCad stays with KiCad, because everybody has it.

Your project can use another footprint than the symbol names, or the symbol names none. If the
project gives the part the same one everywhere, kt decides like this:

- One that doesn't come with KiCad was drawn or downloaded for this part. It comes along, and the
  copied symbol asks for it, unless the symbol names one of its own that is here.
- Otherwise the symbol stays as it is, and kt says which footprint your design uses.

A part takes the name of the library that it goes into, whatever its own was called. So give a
download a better name than its own:

```bash
kt sprout DP83848C --library ethernet \
  --from ~/Downloads/ul_DP83848C/KiCADv6/2026-01-15_09-30-00.kicad_sym
```

kt never replaces another footprint that has the same name, nor its 3D model. It stops, and you
choose another library or rename one of the two.

## `fit` follows rules, it doesn't choose parts

`fit` fills in empty footprints of resistors and of capacitors without polarity. It never overwrites
one. It leaves inductors alone, because their size depends on the current, and polarized capacitors,
because the value doesn't tell the type or the package.

The built-in profile `hand-solder` uses 0603 for resistors, 0603 for capacitors up to 1 µF, and 0805
above. That is convenient to solder by hand. It says **nothing** about voltage, dielectric, DC bias,
power, tolerance, or whether you can buy the part. Every run prints which rules it used.

`fit` only trusts a plain value: `4k7`, `3,3K`, `100nF`, `1µF`. A part whose value says more, such
as `10;2W`, says less, such as `0.1` on a capacitor, or says `DNP` is left alone. So are R and C
symbols from libraries other than KiCad's `Device`. Every part it leaves alone is listed with the
reason.

## The settings file

`kt init` writes `~/.config/kicad-terrarium/config.json`, or the file that the variable
`KICAD_TERRARIUM_CONFIG` names. Your own rules for `fit` go there as well:

```json
{
  "vault": "~/Documents/KiCad/terrarium-vault",
  "project_roots": ["~/Documents/electronics"],
  "project_ignore": ["*-old", "archive"],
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

`sizing.libraries` names the libraries whose plain R and C symbols the rules cover. A field that kt
doesn't know, a limit that is wrong or there twice (`1uF` and `1000nF` are the same), a list without
a last entry for everything else, and a footprint name that isn't `Library:Name` are errors. kt
doesn't quietly use something else instead.

`"fern": false` takes the fern out of `browse`, of what `kt` shows without a command, and of the
result of `seal`.

`list` and `browse` leave out projects in folders with "backup" in their name and anything that
matches `project_ignore`. `list` says how many it left out.

## Which KiCad is used

kt reads the settings and libraries of the KiCad version that last saved the project, or of the
newest one installed. KiCad creates its library tables on its first start, so start it once before
you seal a project. With only a KiCad 9 setup kt still runs, and says that this version isn't
supported. These variables choose another KiCad:

| Variable | Meaning |
|---|---|
| `KICAD_TERRARIUM_KICAD` | the KiCad version to use, such as `10.0` |
| `KICAD_TERRARIUM_SHARE` | the folder that holds KiCad's own `symbols` and `footprints` |
| `KICAD_CONFIG_HOME` | KiCad's settings folder, as for KiCad itself |

Path variables such as `KICAD10_SYMBOL_DIR` work too, but what they lead to doesn't count as KiCad's
own library, because kt can't tell whether it was changed. For a Flatpak or Snap of KiCad, kt looks
for the settings in the usual places, but you have to set `KICAD_TERRARIUM_SHARE` yourself. Neither
package has been tested yet.

## Colours

In results only the short labels such as `error` and `done` have a colour. kt asks your terminal how
light its background is and picks the colours that suit it. Where it can't ask, as on Windows and in
GNU Screen, it takes the background for a dark one. You can also decide it yourself, with
`"theme": "light"` in the file above, or for one run:

```bash
kt --theme light audit
kt --theme dark audit
NO_COLOR=1 kt audit       # no colours, as in other programs
```

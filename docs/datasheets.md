# Check parts against their datasheets

A symbol and a footprint can agree with each other and still both be wrong, for example
when they were made for another version of the chip. `kt audit` finds that if the project
has a small file with what the datasheet says.

## The file

Put `datasheets/<part>.json` into the project folder, next to the `.kicad_pro` file.
`<part>` is the part's value or, if there is no file with that name, the name of its symbol
without the library. For the value `OPA320AIDBVR` and the symbol `Terrarium__Amps:OPA320`,
kt looks for `OPA320AIDBVR.json` first and then for `OPA320.json`.

Chips, transistors, and connectors that you made or downloaded are worth a file. Resistors
and capacitors aren't.

```json
{
  "source": "https://www.ti.com/lit/ds/symlink/opa320.pdf, page 4",
  "package": "Package_TO_SOT_SMD:SOT-23-5",
  "pins": {
    "1": "OUT",
    "2": "V-",
    "3": "+IN",
    "4": "-IN",
    "5": "V+"
  }
}
```

- **`source`** says where the pins come from: a link or a file name, and the page. kt
  doesn't open it. It is for the person who checks the file.
- **`pins`** lists every pin number with its name in the datasheet. Write `NC` for a pin
  that isn't connected. Give a thermal pad the number that it has in the footprint.
- **`package`** is optional. It names KiCad's own footprint for the package, as KiCad's
  footprint chooser shows it. Leave it out if KiCad has none.

Use the table for the exact part you order. The OPA320 above has five pins. The OPA320S has
six, and its supply is on another pin.

Upper and lower case don't matter in the file name. Characters that a file name can't have,
such as `/`, become `_`.

## What kt compares

| Difference | Result |
|---|---|
| a pin number that only the symbol or only the file has | error |
| a name that belongs to another pin in the datasheet | error |
| a name that kt can't match, or several different pins without a name | warning |
| a pad that is missing, extra, in the wrong place, or without a hole for its pin | error |
| a footprint that is a mirror image of the package | error |
| pads that are only partly in the right place, or less than half as long or wide | warning |
| no copper under a second, smaller lead of a pin, such as the cut-off one of a power part | warning |

An `NC` pin or a thermal pad may be missing from the symbol. The thermal pad may also have
the name of a ground there. Some chips connect it to something else. Then write that down
too, as in `"9": "VOUT/EP"`, and kt reports a symbol that calls this pad `GND`.

Pins of one kind may have no name, like the outputs of KiCad's op-amps, because the other
pins show that they are right.

Different spellings are fine: `+IN` and `IN+`, `V_DD` and `VDD`, `VCC` and `V+`, `nRESET`,
`RST#` and `~{RESET}`, `EN` and `ENABLE`, `B` and `Base`. If a symbol uses a name that the
datasheet doesn't have, check it, and then write both into the file: `"1": "SW/LX"`.

A footprint may be turned, have another origin, or have longer pads for hand soldering.
For the comparison kt needs KiCad's own footprints on the computer. Without them it says so
in a warning and still compares the pins.

When everything fits, `kt audit` says how many parts had a file:
`audit clean; 18 placed parts checked, 2 against a datasheet`.

## Let an assistant write it

An AI assistant can read the datasheet, and kt then checks the result. For example:

> Read the datasheet of OPA320AIDBVR and write `datasheets/OPA320.json` in this project.
> Take the pins from the PDF, for the package with this order number, and don't look at our
> symbol. Then run `kt audit` and tell me what doesn't match.

The file is only worth something if it comes from the datasheet. One that was copied from
the symbol always agrees with it. Look at the page in `source` once before you trust it.

## Without a file

`kt audit` still finds these on its own:

- pins without a pad, and pads that no pin uses;
- diodes and LEDs whose anode is on pin 1, on KiCad's footprints, which have the cathode there;
- chips whose pads are numbered clockwise, which is typical of a footprint drawn from below.

## What kt can't tell

- mistakes in the file itself;
- neighbouring sizes such as 0603 and 0805, because the part fits both;
- a part's height and outline, or how its 3D model is turned;
- whether the circuit is right.

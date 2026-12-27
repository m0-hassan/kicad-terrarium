# Compare parts with their datasheets

A symbol and a footprint can agree with each other and still both be wrong, for example when they
were made for another version of the chip. Only the datasheet can tell. `kt audit` compares both
with it if the project has a small note with what the datasheet says.

## Let your agent write the notes

Reading datasheets is work for an AI agent. With [kt's MCP server](agents.md), one sentence is
enough:

> Check this board before I order it. Read the datasheets of the parts that need it.

`prepare_audit` tells the agent which parts are worth it and where each note goes: chips,
transistors and connectors that somebody drew, downloaded or generated. `audit` then compares them.

A note is only worth something if it comes from the datasheet. One that was copied from the symbol
always agrees with it, so kt tells the agent not to look there, and it never writes a note itself.
Look at the page in `source` once before you rely on it.

The notes stay in the project. Whoever changes a symbol or a footprint later, `kt audit` compares it
again, also without an agent.

## What is in a note

`datasheets/<part>.json` lies next to the `.kicad_pro` file:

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

- **`source`** says where the pins come from: a link or a file name, and the page. kt doesn't open
  it. It is for the person who checks the note.
- **`pins`** lists every pin number with its name in the datasheet, and `NC` for a pin that isn't
  connected. A thermal pad has the number that it has in the footprint.
- **`package`** is optional. It names KiCad's own footprint for the package, as KiCad's footprint
  chooser shows it. Without one in KiCad it stays out.

`<part>` is an order number from a field such as `MPN` or `LCSC`, the part's value, or the name of
its symbol without the library. For the value `OPA320AIDBVR` and the symbol `Terrarium__Amps:OPA320`,
kt looks for `OPA320AIDBVR.json` first and then for `OPA320.json`. Upper and lower case don't matter.
Characters that a file name can't have, such as `/`, become `_`.

A name only counts if it can't mean another part of the project. If two transistors have the value
`NMOS` and different order numbers, a file `NMOS.json` counts for neither, and each needs one with
its order number. Without order numbers the name is the value and the symbol, as in
`S8050_Q_NPN_EBC.json`. The name of a symbol that KiCad has for many parts, such as `Q_NMOS_GSD`,
doesn't count either. `prepare_audit` gives the right name for each part, and `kt audit` says what to
call a note that it can't use.

The table has to be the one for the exact part you order. The OPA320 above has five pins. The
OPA320S has six, and its supply is on another pin.

## What kt compares

| Difference | Result |
|---|---|
| a pin number that only the symbol or only the note has | error |
| a name that belongs to another pin in the datasheet | error |
| a name that kt can't match, or several different pins without a name | warning |
| a pad that is missing, extra, in the wrong place, or without a hole for its pin | error |
| a footprint that is a mirror image of the package | error |
| pads that are only partly in the right place, or less than half as long or wide | warning |
| no copper under a second, smaller lead of a pin, such as the cut-off one of a power part | warning |

The pins are compared as soon as the symbol is in the schematic, also without a footprint.

An `NC` pin or a thermal pad may be missing from the symbol. The thermal pad may also have the name
of a ground there. Some chips connect it to something else. Then the note says that too, as in `"9":
"VOUT/EP"`, and kt reports a symbol that calls this pad `GND`.

Pins of one kind may have no name, like the outputs of KiCad's op-amps, because the other pins show
that they are right.

Different spellings are fine: `+IN` and `IN+`, `V_DD` and `VDD`, `VCC` and `V+`, `nRESET`, `RST#`
and `~{RESET}`, `EN` and `ENABLE`, `B` and `Base`. If a symbol uses a name that the datasheet
doesn't have, check it, and then write both into the note: `"1": "SW/LX"`.

A footprint may be turned, have another origin, or have longer pads for hand soldering. For the
comparison kt needs KiCad's own footprints on the computer. Without them it says so in a warning and
still compares the pins.

`kt audit` says at the end how many parts it compared with a note: `18 parts checked, 2 of them
against a datasheet.`

## Without a note

`kt audit` still finds these on its own:

- pins without a pad, if something is attached to them in the schematic;
- diodes and LEDs whose anode is on pin 1, on KiCad's footprints, which have the cathode there;
- pins that KiCad's own symbol for the same part has elsewhere. KiCad knows about 18,000 parts, and kt
  finds yours by its order number, its value or the name of its symbol;
- supply and ground mixed up, swapped lines such as SDA and SCL, LEDs, diodes and electrolytic
  capacitors the wrong way round, parts with both ends on one net, USB-C sockets without the right
  resistors, a pin number that a symbol has twice, and one voltage on two nets that aren't connected.
  For these kt needs KiCad's `kicad-cli`, and says so if it isn't there.

It also asks you about what it can't decide:

- chips whose pads are numbered clockwise. Nearly all chips count the other way, so the footprint may
  be a mirror image. KiCad says nothing about it, because the numbers still fit the symbol;
- a thermal pad that no pin uses. Most makers want it on ground, but a few forbid any connection;
- pads after the last pin of the symbol. They may lead nowhere in the chip, or it is another package;
- a thermal pad that only the symbol has, or a second pin for a contact that has a pad already, as on
  many modules;
- diodes with the anode on pin 1 on a footprint that KiCad didn't draw, or with wires that fit the
  footprint all the same.

## What kt can't tell

- mistakes in the note itself;
- neighbouring sizes such as 0603 and 0805, because the part fits both;
- a part's height and outline, or how its 3D model is turned;
- whether the rest of the circuit is right.

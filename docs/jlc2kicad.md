# Parts from JLC2KiCad

[JLC2KiCad_lib](https://github.com/TousstNicolas/JLC2KiCad_lib) turns an LCSC part number
into a symbol, a footprint, and a STEP model. kt keeps the parts you trust and makes sure
all three files travel with a project. This recipe was tested with JLC2KiCadLib 1.3.2 and
KiCad 10.0.3 and 11.0.0-rc1.

**1. Convert into an inbox,** not into the vault. The part here is an example.

```bash
JLC2KiCadLib C24112 -dir ~/Documents/KiCad/inbox -symbol_lib Parts
```

This writes `inbox/symbol/Parts.kicad_sym` and `inbox/footprint/`, with the STEP file in
`inbox/footprint/packages3d/`.

**2. Register the footprint folder once.** In KiCad, open *Preferences → Manage Footprint
Libraries*, and on the *Global Libraries* tab add `~/Documents/KiCad/inbox/footprint` with the
nickname `footprint`. The converted symbols ask for their footprints under that name.

**3. Look at the part next to its datasheet.** The converter can't tell whether the pins, the
pads, and the outline are right.

**4. Put the checked symbol into the vault,** and into a project when you need it:

```bash
kt sprout MPU-6050_C24112 --from ~/Documents/KiCad/inbox/symbol/Parts.kicad_sym
cd ~/Documents/electronics/my-board
kt pluck MPU-6050_C24112
```

Place it in KiCad under the name `pluck` prints, here `Terrarium__Parts:MPU-6050_C24112`.

**5. Let kt compare it with the datasheet.** Copy the pin table and the package into
`datasheets/MPU-6050_C24112.json`, as [datasheets.md](datasheets.md) explains, and run
`kt audit`. It reports swapped pins and pads that are in the wrong place. The outline and the
3D model stay yours to check.

**6. Seal before the handoff:**

```bash
kt seal
kt verify
```

`seal` copies the footprint and the STEP file from the inbox into the project. The project
then opens, and exports its 3D model, on a computer without the inbox.

Two things to know:

- The vault holds symbols only. Keep the inbox folder, because footprints and models come
  from there until a project is sealed.
- After sealing, `audit` may warn about a `lost default footprint`. The placed part is fine.
  If you place the same symbol again, choose the sealed footprint that the warning names.

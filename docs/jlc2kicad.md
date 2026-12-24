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

**2. Look at the part next to its datasheet.** The converter can't tell whether the pins, the
pads, and the outline are right.

**3. Put the checked part into the vault:**

```bash
kt sprout MPU-6050_C24112 --from ~/Documents/KiCad/inbox/symbol/Parts.kicad_sym
```

The symbol brings its footprint and its STEP file along. You don't have to register a library in
KiCad, and you can delete the inbox:

```text
Parts.kicad_sym
Parts.pretty/QFN-24_L4.0-W4.0-P0.50-BL-EP2.7.kicad_mod
Parts.3dshapes/QFN-24_L4.0-W4.0-P0.50-BL-EP2.7.step
```

**4. Copy it into a project** when you need it:

```bash
cd ~/Documents/electronics/my-board
kt pluck MPU-6050_C24112
```

Place it in KiCad under the name `pluck` prints, here `Terrarium__Parts:MPU-6050_C24112`. It has
its footprint already.

**5. Let kt compare it with the datasheet.** Copy the pin table and the package into
`datasheets/MPU-6050_C24112.json`, as [datasheets.md](datasheets.md) explains, and run
`kt audit`. It reports swapped pins and pads that are in the wrong place. The outline and the
3D model stay yours to check.

**6. Seal before the handoff:**

```bash
kt seal
kt verify
```

All three files of this part are in the project since `pluck`. `seal` copies the other parts that
only you have. The project then opens, and exports its 3D models, on a computer without your
vault.

Other converters and part websites put their files into other folders. [What a part brings
along](settings.md#what-a-part-brings-along) says where kt looks for them.

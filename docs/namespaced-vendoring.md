# Why sealed libraries get their own names

`kt seal` copies the parts you use from your library `Sensors` into the project, and calls the copy
`Terrarium__Sensors`. This page says why the copy doesn't keep the old name.

## The problem with the same name

KiCad finds a part by the nickname of its library and its own name, as in `Sensors:SHT41`. If your
computer and the project both have a library called `Sensors`, KiCad only uses the project's. It
doesn't merge the two.

A copy has only the parts that this project uses. Under the old name it would hide your complete
library for as long as the project is open. The project would work anywhere, but you could no longer
add another sensor to it.

## Two names, two jobs

```text
Sensors:SHT41                 your library with all its parts, on your computer
Terrarium__Sensors:SHT41      the project's copy with the parts it uses
```

The design uses the copy, and your library stays in KiCad's chooser for new parts. Footprints work
the same way.

- **One copy for each library.** Two parts of the same name from different libraries stay apart, and
  you can see where a part came from.
- **A copy is a snapshot.** You work on a part in your library or vault. `pluck` and `seal` copy it
  into the project, and `sprout` copies it back. Nothing happens on its own, so a change in the vault
  never changes a finished project.
- **It keeps only what the design uses.** A part that you plucked but didn't place stays until the
  design uses another one from the same library. Then the next `seal` lists it and removes it.
- **KiCad's own libraries** get such copies only with `--level sealed`. KiCad's chooser doesn't show
  these, because every KiCad has the originals. It does show the copies of yours, because for
  everybody else they are the only ones.

The new name goes into every place that names the library: the symbols and footprint fields in the
schematics, the footprints on the board, and custom design rules. Apart from the paths of copied 3D
models, nothing else in these files changes. [How `seal` works](seal.md) has the details.

## Other ways, and why kt doesn't take them

- **Keep the old name.** The schematics wouldn't change, but the copy would hide your library.
- **Copy complete libraries.** That brings hundreds of parts nobody uses, and still hides later
  changes in the original.
- **Put everything into one library.** It looks tidy, but parts of the same name collide, and nobody
  can see where a part came from.
- **Rely on the copies in the schematics and on the board.** KiCad draws from them, so the project
  opens anywhere. But nobody can choose such a part again, edit it in a library, or update it.

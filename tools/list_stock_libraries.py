"""Write the list of KiCad's own parts that kt may leave outside a project.

It reads clones of KiCad's official library repositories, never an installed KiCad, whose
libraries may have been changed:

    git clone https://gitlab.com/kicad/libraries/kicad-symbols.git
    git clone https://gitlab.com/kicad/libraries/kicad-footprints.git
    git clone --bare --filter=blob:none https://gitlab.com/kicad/libraries/kicad-packages3D.git
    git clone --bare --filter=blob:none https://github.com/KiCad/kicad-library.git
    .venv/bin/python tools/list_stock_libraries.py . 10.0.0 10.0.1 10.0.2

Give every release of one KiCad version, oldest first. The list has the name of each part,
the first and last release with it, and the fingerprint of every version of it. The 3D
models are listed by name only, so their clones need no files. ``named`` has the models that
KiCad doesn't ship, but that its footprints ask for or that KiCad 5 to 9 had, and ``kicad_4``
the folders that only KiCad 4 had, which called nearly all of its libraries differently. After
a change in ``core/fingerprints.py`` all lists have to be written again.

A sheet keeps the symbol that KiCad had when somebody placed it. With ``older`` instead of the
releases, this writes the pins of KiCad 8 and 9 where they differ from those in the lists:

    .venv/bin/python tools/list_stock_libraries.py . older

``audit`` compares a project's own symbols with KiCad's of the same name. This writes what it
needs for that, the pins and the packages of each part, from the newest release:

    .venv/bin/python tools/list_stock_libraries.py . pins 10.0.9
"""

import gzip
import json
import re
import subprocess
import sys
from collections.abc import Collection, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from itertools import repeat
from pathlib import Path
from typing import Any

from kicad_terrarium.core.definitions import default_footprint, footprint_name, pins_of
from kicad_terrarium.core.extract import extends_closure, symbol_blocks, symbol_definitions
from kicad_terrarium.core.fingerprints import footprint_fingerprint, symbol_fingerprint
from kicad_terrarium.core.known_parts import FEWEST_PINS, KNOWN_PARTS
from kicad_terrarium.core.stock import KICAD_VERSIONS, OLDER_SYMBOLS, stock_libraries

Part = tuple[str, str]

DATA = Path(__file__).resolve().parents[1] / "src/kicad_terrarium/data"
MODELS = "kicad-packages3D.git"
MODEL = re.compile(r"([^/]+)\.3dshapes/([^/]+)\.step")
KICAD_4 = "kicad-library.git"
KICAD_4_TABLE = "template/fp-lib-table.for-github"
ASKED = re.compile(r'([^/"\s]+)\.3dshapes/([^/"]+?)\.(?:step|stp|wrl)\b')
EARLIER_NAMES = (
    re.compile(r"(?:.+/)?([^/]+)\.3dshapes/([^/]+)\.(?:step|wrl)"),
    re.compile(r"([^/]+)\.pretty/([^/]+)\.kicad_mod"),
)
MOST_PINS = 100
NOT_ONE_PART = re.compile(
    r"Connector.*|Device|Diode_Bridge|Fiducial|Graphic|Jumper|Mechanical|Motor|power|Relay.*"
    r"|Simulation_SPICE|Switch|Transformer|Valve"
)
NAMED_WRONG = {"Diode:BAV99"}
FILTERS = re.compile(r'\(property "ki_fp_filters" "([^"]*)"')
KINDS = {
    "symbols": ("kicad-symbols", ".kicad_symdir", ".kicad_sym"),
    "footprints": ("kicad-footprints", ".pretty", ".kicad_mod"),
}


def git(repository: Path, *command: str, given: str = "") -> bytes:
    return subprocess.run(
        ["git", "-C", str(repository), *command],
        input=given.encode(),
        check=True,
        capture_output=True,
    ).stdout


def listing(repository: Path, folder: str, suffix: str) -> dict[str, str]:
    """The entries of a folder with this ending: their names and git's ids for them."""
    lines = git(repository, "ls-tree", "-z", folder).decode().split("\0")
    entries = [line.split("\t", 1) for line in lines if line.endswith(suffix)]
    return {name.removesuffix(suffix): about.split()[2] for about, name in entries}


def texts(repository: Path, files: dict[str, str]) -> dict[str, str]:
    stream = BytesIO(git(repository, "cat-file", "--batch", given="\n".join(files.values())))
    found = {}
    for name in files:
        size = int(stream.readline().split()[2])
        found[name] = stream.read(size + 1).decode()
    return found


def fingerprints(kind: str, repository: Path, folder: str) -> dict[str, str]:
    """Every part of one library. A footprint is called like its file, a symbol may not be."""
    files = texts(repository, listing(repository, folder, KINDS[kind][2]))
    if kind == "footprints":
        return {name: footprint_fingerprint(text) for name, text in files.items()}
    return pins_by_name(files.values())


def pins_by_name(files: Iterable[str]) -> dict[str, str]:
    """The fingerprint of every symbol in a library, which is one file or several."""
    blocks = {name: block for text in files for name, block in symbol_blocks(text).items()}
    return {
        name: symbol_fingerprint(blocks[item] for item in extends_closure({name}, blocks)[0])
        for name in blocks
    }


def older_pins(repository: Path, library: str, file: str) -> set[tuple[str, str]]:
    """The symbols of one library file that have other pins than in KiCad 10 and 11."""
    lists = [listed for kicad in KICAD_VERSIONS if (listed := stock_libraries(kicad))]
    found = pins_by_name([git(repository, "cat-file", "blob", file).decode()])
    return {
        (f"{library}:{name}", pins)
        for name, pins in found.items()
        if all(pins not in listed.fingerprints("symbols", library, name) for listed in lists)
    }


def write_older(clones: Path) -> None:
    """The pins that symbols had in KiCad 8 and 9, which had one file for each library."""
    repository = clones / KINDS["symbols"][0]
    tags = git(repository, "tag", "--list", "[89].*").decode().split()
    releases = [tag for tag in tags if re.fullmatch(r"\d+\.\d+\.\d+", tag)]
    files = {item for tag in releases for item in listing(repository, tag, ".kicad_sym").items()}
    libraries, blobs = zip(*sorted(files), strict=True)
    with ProcessPoolExecutor() as pool:
        found = set().union(*pool.map(older_pins, repeat(repository), libraries, blobs))
    pins: dict[str, str] = {}
    for symbol, fingerprint in sorted(found):
        pins[symbol] = pins.get(symbol, "") + fingerprint
    print(", ".join(releases), "have other pins for", len(pins), "symbols")
    write(OLDER_SYMBOLS, pins)


def packages_of(blocks: Iterable[str], asked: str | None) -> str:
    """The filters for the footprints that fit a symbol, and the one that it asks for."""
    found = [filters for block in blocks for filters in FILTERS.findall(block)]
    names = [*(found[-1].split() if found else ()), *([footprint_name(asked)] if asked else ())]
    return " ".join(dict.fromkeys(names))


def described(repository: Path, library: str, folder: str) -> dict[str, tuple[str, str]]:
    """The pins and the packages of each symbol in a library that stands for one part to buy."""
    files = texts(repository, listing(repository, folder, KINDS["symbols"][2])).values()
    blocks = {name: block for text in files for name, block in symbol_blocks(text).items()}
    symbols = {name: item for text in files for name, item in symbol_definitions(text).items()}
    found = {}
    for name in blocks:
        parents = extends_closure({name}, blocks)[0]
        family = [blocks[item] for item in sorted(parents, key=lambda item: item == name)]
        pins = pins_of(family)
        if FEWEST_PINS <= len(pins) <= MOST_PINS and f"{library}:{name}" not in NAMED_WRONG:
            asked = default_footprint(symbols, name)
            table = "\n".join(f"{number} {pins[number]}" for number in sorted(pins))
            found[f"{library}:{name}"] = table, packages_of(family, asked)
    return found


def write_pins(clones: Path, release: str) -> None:
    """Every part with its pins and packages. Thousands of parts share the same ones."""
    repository = clones / KINDS["symbols"][0]
    folders = listing(repository, release, KINDS["symbols"][1])
    libraries = [name for name in sorted(folders) if not NOT_ONE_PART.fullmatch(name)]
    with ProcessPoolExecutor() as pool:
        listed = pool.map(
            described, repeat(repository), libraries, [folders[name] for name in libraries]
        )
        parts = {name: about for found in listed for name, about in found.items()}
    pins, packages = (list(dict.fromkeys(kinds)) for kinds in zip(*parts.values(), strict=True))
    places = {
        name: [pins.index(table), packages.index(fitting)]
        for name, (table, fitting) in parts.items()
    }
    print(len(parts), "parts with", len(pins), "different sets of pins")
    write(KNOWN_PARTS, {"pins": pins, "packages": packages, "parts": places})


def write(name: str, content: dict[str, Any]) -> None:
    text = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    target = DATA / name
    target.write_bytes(gzip.compress(text.encode(), mtime=0))
    print(target.name, target.stat().st_size, "bytes")


def parts_by_release(kind: str, clones: Path, releases: list[str]) -> list[dict[Part, str]]:
    """The fingerprint of every part in each release. Most libraries are in several."""
    repository, suffix, _part_suffix = KINDS[kind]
    libraries = [listing(clones / repository, release, suffix) for release in releases]
    folders = sorted({folder for found in libraries for folder in found.values()})
    with ProcessPoolExecutor() as pool:
        known = dict(
            zip(
                folders,
                pool.map(fingerprints, repeat(kind), repeat(clones / repository), folders),
                strict=True,
            )
        )
    return [
        {
            (library, name): fingerprint
            for library, folder in found.items()
            for name, fingerprint in known[folder].items()
        }
        for found in libraries
    ]


def models_by_release(clones: Path, releases: list[str]) -> list[set[Part]]:
    """The folder and the name of every 3D model in each release."""
    found = []
    for release in releases:
        paths = git(clones / MODELS, "ls-tree", "-rz", "--name-only", release).decode().split("\0")
        found.append({(m[1], m[2]) for path in paths if (m := MODEL.fullmatch(path))})
    return found


def asked_models(repository: Path, folder: str) -> set[Part]:
    """The 3D models that the footprints of one library ask for."""
    files = texts(repository, listing(repository, folder, ".kicad_mod"))
    return {(m[1], m[2]) for text in files.values() for m in ASKED.finditer(text)}


def names_among(paths: bytes) -> set[Part]:
    """The models and the footprints among some paths, whatever the folders around them."""
    lines = paths.decode().split("\0")
    found = (pattern.fullmatch(line.strip()) for line in lines for pattern in EARLIER_NAMES)
    return {(match[1], match[2]) for match in found if match}


def names_of_5_to_9(repository: Path) -> set[Part]:
    """Every name that a release of KiCad 5 to 9 had, also those of its release candidates."""
    releases = git(repository, "tag", "--list", "[5-9].*").decode().split()
    listings = (git(repository, "ls-tree", "-rz", "--name-only", tag) for tag in releases)
    return set().union(*map(names_among, listings))


def names_of_4(repository: Path) -> tuple[set[Part], set[str]]:
    """Every model that KiCad 4 ever had, and every library, also of those without a model."""
    models = names_among(git(repository, "log", "--no-renames", "--format=", "--name-only", "-z"))
    libraries = {library for library, _name in models}
    for release in ("HEAD", *git(repository, "tag", "--list", "4.*").decode().split()):
        table = git(repository, "show", f"{release}:{KICAD_4_TABLE}").decode()
        libraries |= set(re.findall(r"\(name (\S+)\)", table))
    return models, libraries


def named_models(clones: Path, releases: list[str]) -> tuple[set[Part], set[str]]:
    """Models that KiCad's footprints ask for or older versions had, and KiCad 4's own folders."""
    footprints, suffix, _part_suffix = KINDS["footprints"]
    repository = clones / footprints
    folders = {
        folder for release in releases for folder in listing(repository, release, suffix).values()
    }
    with ProcessPoolExecutor() as pool:
        found = set().union(*pool.map(asked_models, repeat(repository), sorted(folders)))
    found |= names_of_5_to_9(repository) | names_of_5_to_9(clones / MODELS)
    models, libraries = names_of_4(clones / KICAD_4)
    return found | models, libraries - {library for library, _name in found}


def by_library(parts: Collection[Part]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for library, name in sorted(parts):
        found.setdefault(library, []).append(name)
    return found


def spans(found: Sequence[Collection[Part]]) -> tuple[list[Part], dict[str, list[int]]]:
    """What is in every release, and the first and last release of everything else."""
    always = set.intersection(*map(set, found))
    changed = {}
    for library, name in sorted(set().union(*found) - always):
        present = [index for index, item in enumerate(found) if (library, name) in item]
        changed[f"{library}:{name}"] = [present[0], present[-1]]
    return sorted(always), changed


def main(clones: Path, releases: list[str]) -> None:
    content: dict[str, Any] = {"releases": releases}
    models = models_by_release(clones, releases)
    named, kicad_4 = named_models(clones, releases)
    named = {part for part in named.difference(*models) if part[0] not in kicad_4}
    always, changed = spans(models)
    content["models"] = {"steady": by_library(always), "changed": changed}
    content["models"]["kicad_4"] = sorted(kicad_4)
    print("models", len(always), "in every release,", len(changed), "in some")
    for kind in KINDS:
        found = parts_by_release(kind, clones, releases)
        if kind == "footprints":
            content["models"]["named"] = by_library(named.difference(*found))
        versions: dict[Part, list[str]] = {}
        for parts in found:
            for part, fingerprint in parts.items():
                known = versions.setdefault(part, [])
                if fingerprint not in known:
                    known.append(fingerprint)
        always, changed = spans(found)
        first: dict[str, str] = {}
        for library, name in always:
            first[library] = first.get(library, "") + versions[library, name].pop(0)
        others = {":".join(part): "".join(known) for part, known in versions.items() if known}
        content[kind] = {
            "steady": by_library(always),
            "changed": changed,
            "fingerprints": first,
            "other_fingerprints": others,
        }
        print(kind, len(always), "in every release,", len(changed), "in some,", end=" ")
        print(len(others.keys() - changed.keys()), "with other pins or pads in some")
    major = releases[-1].partition(".")[0]
    write(f"kicad-{major}.json.gz", content)


if __name__ == "__main__":
    if sys.argv[2:] == ["older"]:
        write_older(Path(sys.argv[1]))
    elif sys.argv[2:3] == ["pins"]:
        write_pins(Path(sys.argv[1]), sys.argv[3])
    else:
        main(Path(sys.argv[1]), sys.argv[2:])

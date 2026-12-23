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
KiCad doesn't ship, but that its footprints ask for or that KiCad 4 to 9 had. After a change in
``core/fingerprints.py`` all lists have to be written again.
"""

import gzip
import json
import re
import subprocess
import sys
from collections.abc import Collection, Sequence
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from itertools import repeat
from pathlib import Path
from typing import Any

from kicad_terrarium.core.extract import extends_closure, symbol_blocks
from kicad_terrarium.core.fingerprints import footprint_fingerprint, symbol_fingerprint

Part = tuple[str, str]

DATA = Path(__file__).resolve().parents[1] / "src/kicad_terrarium/data"
MODELS = "kicad-packages3D.git"
MODEL = re.compile(r"([^/]+)\.3dshapes/([^/]+)\.step")
EARLIER = ("5.1.12", "6.0.11", "7.0.11", "8.0.9", "9.0.9")
KICAD_4_MODELS = "kicad-library.git"
ASKED = re.compile(r'([^/"\s]+)\.3dshapes/([^/"]+?)\.(?:step|stp|wrl)\b')
EARLIER_NAMES = (
    re.compile(r"(?:.+/)?([^/]+)\.3dshapes/([^/]+)\.(?:step|wrl)"),
    re.compile(r"([^/]+)\.pretty/([^/]+)\.kicad_mod"),
)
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
    blocks = {name: block for text in files.values() for name, block in symbol_blocks(text).items()}
    return {
        name: symbol_fingerprint(blocks[item] for item in extends_closure({name}, blocks)[0])
        for name in blocks
    }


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


def names_of(repository: Path, release: str) -> set[Part]:
    """Every model or footprint that a repository had, whatever the folders around it."""
    paths = git(repository, "ls-tree", "-rz", "--name-only", release).decode().split("\0")
    found = (pattern.fullmatch(path) for path in paths for pattern in EARLIER_NAMES)
    return {(match[1], match[2]) for match in found if match}


def named_models(clones: Path, releases: list[str]) -> set[Part]:
    """Models that KiCad's footprints ask for, and names that KiCad 4 to 9 used."""
    footprints, suffix, _part_suffix = KINDS["footprints"]
    repository = clones / footprints
    folders = {
        folder for release in releases for folder in listing(repository, release, suffix).values()
    }
    with ProcessPoolExecutor() as pool:
        found = set().union(*pool.map(asked_models, repeat(repository), sorted(folders)))
    for release in EARLIER:
        found |= names_of(repository, release) | names_of(clones / MODELS, release)
    return found | names_of(clones / KICAD_4_MODELS, "HEAD")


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
    named = named_models(clones, releases).difference(*models)
    always, changed = spans(models)
    content["models"] = {"steady": by_library(always), "changed": changed}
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
    text = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    target = DATA / f"kicad-{major}.json.gz"
    target.write_bytes(gzip.compress(text.encode(), mtime=0))
    print(target.name, target.stat().st_size, "bytes")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])

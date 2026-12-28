"""Shared identity and provenance rules for Terrarium-managed libraries."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Iterator
from contextlib import suppress
from pathlib import Path

from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.models import LibraryEntry
from kicad_terrarium.core.portable import existing_spelling
from kicad_terrarium.core.project import own_entries
from kicad_terrarium.core.tables import (
    MANAGED_DESCRIPTION,
    parse_library_entries,
    validate_library_nickname,
)

TERRARIUM_LIBRARY_DIRECTORY = Path("library/terrarium")
USUAL_NAME = "Terrarium"
_JOINT = "__"
USUAL_PREFIX = USUAL_NAME + _JOINT
_LIBRARIES = {".kicad_sym", ".pretty"}
_PLAIN_NAME = r"[^\W_]+(?:[-_][^\W_]+)*"


def prefix_for(name: str) -> str:
    """What the copies' libraries begin with if a project calls them ``name``.

    KiCad allows more in a name, but an apostrophe would end it in a design rule, and the joint
    ends it everywhere.
    """
    if re.fullmatch(_PLAIN_NAME, name) is None:
        raise ValueError(
            f"{name!r} can't be the name; take letters and digits, with single - or _ between them"
        )
    return name + _JOINT


def name_of(prefix: str) -> str:
    """The name that somebody has given to the copies."""
    return prefix.removesuffix(_JOINT)


def kicads_name(prefix: str, library: str) -> str:
    """The name in KiCad for a copy of one of its own libraries, here or in another project.

    Nothing says what another project calls its copies, so only the usual name counts there.
    """
    return library.removeprefix(prefix).removeprefix(USUAL_PREFIX)


def terrarium_library_nickname(prefix: str, source_nickname: str, *group: str) -> str:
    """The deterministic project-local identity for one external source."""
    components = (*group, source_nickname)
    for component in components:
        validate_library_nickname(component)
    return validate_library_nickname(prefix + _JOINT.join(components))


def _rows(project_dir: Path) -> Iterator[LibraryEntry]:
    """What the project's library tables have, as far as kt can read them."""
    for table_name in ("sym-lib-table", "fp-lib-table"):
        with suppress(OSError, ValueError):
            yield from parse_library_entries(read_utf8(project_dir / table_name), table_name)


def _names_in_files(project_dir: Path, others: Collection[str]) -> Counter[str]:
    """The names in front of the libraries that lie in the folder of the copies, where files say it.

    ``others`` are libraries that aren't from kt. The copies name each other, and only if they
    don't, the sheets and the board count: they can have parts of another project, with its name.
    """
    copies = existing_spelling(project_dir, project_dir / TERRARIUM_LIBRARY_DIRECTORY)
    inside = list(copies.rglob("*"))
    libraries = {file.stem for file in inside if file.suffix in _LIBRARIES}
    if not libraries:
        return Counter()
    ends = "|".join(map(re.escape, sorted(libraries)))
    named = re.compile(rf"""["'/](({_PLAIN_NAME}){_JOINT}(?:[^"'/:]+{_JOINT})?(?:{ends}))["'/:]""")

    def names(files: Iterable[Path]) -> Iterator[str]:
        for file in files:
            if file.suffix.startswith(".kicad_"):
                with suppress(OSError, ValueError):
                    text = read_utf8(file)
                    yield from (name for full, name in named.findall(text) if full not in others)

    return Counter(names(inside)) or Counter(names(own_entries(project_dir)))


def own_prefix(project_dir: Path) -> str:
    """What the copies' libraries begin with in this project, or nothing if it has none yet.

    Its library tables say so. If somebody has renamed a few, the name of most of them counts. The
    tables can be lost, and a seal that was cut off hasn't written them yet. Then the files say so
    that name the copies.
    """
    ours: Counter[str] = Counter()
    others: set[str] = set()
    for entry in _rows(project_dir):
        name, joint, _source = entry.nickname.partition(_JOINT)
        if joint and is_terrarium_managed(entry):
            ours[name] += 1
        else:
            others.add(entry.nickname)
    found = ours or _names_in_files(project_dir, others)
    return max(found, key=found.__getitem__) + _JOINT if found else ""


def prefix_in(project_dir: Path) -> str:
    """What a library begins with that kt copies into this project."""
    return own_prefix(project_dir) or USUAL_PREFIX


def managed_description(mode: str, sources: set[str] | list[str]) -> str:
    """Stable table provenance for a Terrarium-owned library."""
    origin = ", ".join(sorted(sources))
    return f"{MANAGED_DESCRIPTION}; mode={mode}; source={origin}"


def first_name(name: str, entry: LibraryEntry | None) -> str:
    """What a library was called before kt copied it. ``name`` is that of the copy, without prefix.

    It also has the folders of the vault in it, and only the description of its row says where they
    end.
    """
    if entry is None or not is_terrarium_managed(entry):
        return name
    last = entry.description.partition("source=")[2].rpartition("/")[2]
    return last if last and name.endswith(f"{_JOINT}{last}") else name


def is_terrarium_managed(entry: LibraryEntry | None) -> bool:
    """Whether a table entry explicitly gives Terrarium ownership."""
    if entry is None:
        return False
    return entry.description.casefold().partition(";")[0] == MANAGED_DESCRIPTION.casefold()

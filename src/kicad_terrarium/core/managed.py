"""Shared identity and provenance rules for Terrarium-managed libraries."""

from __future__ import annotations

from collections import Counter
from contextlib import suppress
from pathlib import Path

from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.models import LibraryEntry
from kicad_terrarium.core.tables import (
    MANAGED_DESCRIPTION,
    parse_library_entries,
    validate_library_nickname,
)

TERRARIUM_LIBRARY_DIRECTORY = Path("library/terrarium")
USUAL_NAME = "Terrarium"
_JOINT = "__"
USUAL_PREFIX = USUAL_NAME + _JOINT


def prefix_for(name: str) -> str:
    """What the copies' libraries begin with if a project calls them ``name``.

    The joint ends the name, so it can't be in there.
    """
    if _JOINT in name or name.startswith("_") or name.endswith("_"):
        raise ValueError(
            f"the name {name!r} can't have two underscores in a row, or one at its start or end"
        )
    try:
        return validate_library_nickname(name) + _JOINT
    except ValueError:
        raise ValueError(
            f"no library can have the name {name!r}; take letters, digits, - and _"
        ) from None


def terrarium_library_nickname(prefix: str, source_nickname: str, *group: str) -> str:
    """The deterministic project-local identity for one external source."""
    components = (*group, source_nickname)
    for component in components:
        validate_library_nickname(component)
    return validate_library_nickname(prefix + _JOINT.join(components))


def own_prefix(project_dir: Path) -> str:
    """What the copies' libraries begin with in this project, or nothing if it has none yet.

    Its library tables say so. If somebody has renamed a few, the name of most of them counts.
    """
    found: Counter[str] = Counter()
    for table_name in ("sym-lib-table", "fp-lib-table"):
        with suppress(OSError, ValueError):
            for entry in parse_library_entries(read_utf8(project_dir / table_name), table_name):
                name, joint, _source = entry.nickname.partition(_JOINT)
                if joint and is_terrarium_managed(entry):
                    found[name + joint] += 1
    return max(found, key=found.__getitem__, default="")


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

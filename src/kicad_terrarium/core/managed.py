"""Shared identity and provenance rules for Terrarium-managed libraries."""

from __future__ import annotations

from pathlib import Path

from kicad_terrarium.core.models import LibraryEntry
from kicad_terrarium.core.tables import MANAGED_DESCRIPTION, validate_library_nickname

TERRARIUM_LIBRARY_PREFIX = "Terrarium__"
TERRARIUM_LIBRARY_DIRECTORY = Path("library/terrarium")
_OWNED = (MANAGED_DESCRIPTION.casefold(), "vendored by kicad-terrarium")


def terrarium_library_nickname(source_nickname: str, group: tuple[str, ...] = ()) -> str:
    """The deterministic project-local identity for one external source."""
    components = (*group, source_nickname)
    for component in components:
        validate_library_nickname(component)
    return validate_library_nickname(TERRARIUM_LIBRARY_PREFIX + "__".join(components))


def managed_description(mode: str, sources: set[str] | list[str]) -> str:
    """Stable table provenance for a Terrarium-owned library."""
    origin = ", ".join(sorted(sources))
    return f"{MANAGED_DESCRIPTION}; mode={mode}; source={origin}"


def first_name(nickname: str, entry: LibraryEntry | None) -> str:
    """What a library was called before kt copied it.

    A copy also has the folders of the vault in its name, and only the description of its row
    says where they end.
    """
    name = nickname.removeprefix(TERRARIUM_LIBRARY_PREFIX)
    if entry is None or not is_terrarium_managed(entry):
        return name
    last = entry.description.partition("source=")[2].rpartition("/")[2]
    return last if last and name.endswith(f"__{last}") else name


def is_terrarium_managed(entry: LibraryEntry | None) -> bool:
    """Whether a table entry explicitly gives Terrarium ownership."""
    return entry is not None and entry.description.casefold().partition(";")[0] in _OWNED

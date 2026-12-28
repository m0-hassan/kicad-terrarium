"""Which KiCad a project is used with: its settings, libraries and path variables.

Several KiCad versions can be installed side by side, each with its own settings
folder. Mixing them would seal a part from one version into a project of another,
so everything here comes from a single version, chosen once for each command.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import sys
from collections.abc import Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import NamedTuple

from kicad_terrarium.core.discover import read_schematic
from kicad_terrarium.core.io import content_digest, home_path, read_utf8
from kicad_terrarium.core.managed import USUAL_PREFIX, kicads_name, name_of, own_prefix
from kicad_terrarium.core.portable import fill_in
from kicad_terrarium.core.project import project_file_of, text_variables

if sys.platform == "win32":
    import winreg

VERSION_VARIABLE = "KICAD_TERRARIUM_KICAD"
SHARE_VARIABLE = "KICAD_TERRARIUM_SHARE"
OLDEST_SUPPORTED = 10

_UNRESOLVED = re.compile(r"\$[{(]([^})]*)[})]")
_LEGACY = re.compile(r"KICAD.*_(SYMBOL_DIR|FOOTPRINT_DIR|3DMODEL_DIR|3RD_PARTY)")
_NAMED = re.compile(r":(?P<name>[^:/\\]+):(?P<path>.+)", re.DOTALL)
_STOCK_VARIABLE = re.compile(r"\$\{KICAD(\d+)_SYMBOL_DIR\}")
_TABLES = ("sym-lib-table", "fp-lib-table")
_FOLDERS_OF_WINDOWS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
_FOLDERS = {
    "SYMBOL_DIR": "symbols",
    "FOOTPRINT_DIR": "footprints",
    "3DMODEL_DIR": "3dmodels",
    "TEMPLATE_DIR": "template",
    "DESIGN_BLOCK_DIR": "blocks",
}


class SetupError(ValueError):
    """The requested KiCad version isn't on this computer."""


class KicadVersion(NamedTuple):
    """A KiCad release as its settings folder is named, such as 10.0."""

    major: int
    minor: int = 0

    @classmethod
    def parse(cls, written: str) -> KicadVersion | None:
        match = re.fullmatch(r"(\d+)(?:\.(\d+))?(?:[.\-~+].*)?", written.strip())
        return cls(int(match[1]), int(match[2] or 0)) if match is not None else None

    @property
    def is_nightly(self) -> bool:
        return self.minor == 99

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}"


@dataclass(frozen=True)
class _Home:
    """Where one way of installing KiCad keeps a user's settings and own libraries."""

    settings: Path
    data: Path


@dataclass(frozen=True)
class _Saved:
    """The settings of one KiCad version."""

    version: KicadVersion
    home: _Home
    has_tables: bool


@dataclass(frozen=True)
class _Installation:
    """KiCad's own libraries. The version is unknown on some Linux systems."""

    share: Path
    version: KicadVersion | None


@dataclass(frozen=True)
class KicadSetup:
    """One KiCad version on this computer, as one project sees it.

    ``settings`` is None when no KiCad settings were found. ``notes`` are things
    the user should know before libraries are copied from this setup. ``own_prefix`` is what the
    libraries of the copies begin with that the project has already, or nothing. Then
    ``chosen_prefix`` counts, if the user has said one.
    """

    project_dir: Path
    version: KicadVersion
    settings: Path | None
    share: Path
    variables: Mapping[str, str] = field(default_factory=dict)
    text_variables: Mapping[str, str] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    inputs: Mapping[Path, str | None] = field(default_factory=dict)
    own_prefix: str = ""
    chosen_prefix: str = ""

    @property
    def prefix(self) -> str:
        """What a library begins with that kt copies into the project."""
        return self.own_prefix or self.chosen_prefix or USUAL_PREFIX

    @property
    def option(self) -> str:
        """What a command needs to give the copies the same name again, or nothing."""
        return "" if self.own_prefix else f" --name {name_of(self.prefix)}"

    def original(self, nickname: str) -> str:
        """What a library was called before kt copied it, apart from the folders of a vault."""
        return nickname.removeprefix(self.prefix)

    def kicads_name(self, nickname: str) -> str:
        """The name in KiCad that one of KiCad's own libraries has, if this is a copy of it.

        A part that was pasted from another project has the name of the copy there in front.
        """
        return kicads_name(self.prefix, nickname)

    def global_table(self, table_name: str) -> Path | None:
        """The user's own library table, if KiCad has made one."""
        table = self.settings / table_name if self.settings is not None else None
        return table if table is not None and table.is_file() else None

    def lookup(self, name: str) -> str | None:
        """A path variable's value, or None. The order is KiCad's own.

        A variable of the environment beats the one saved in KiCad's settings.
        The library folders of older versions stand for the current ones.
        """
        if name == "KIPRJMOD":
            return str(self.project_dir)
        for values in (self.text_variables, os.environ, self.variables):
            if name in values:
                return values[name]
        legacy = _LEGACY.fullmatch(name)
        base = legacy[1] if legacy is not None else "3DMODEL_DIR" if "KISYS3DMOD" in name else None
        current = f"KICAD{self.version.major}_{base}"
        return self.lookup(current) if base is not None and current != name else None

    def with_variable(self, written: str) -> str:
        """The path of a 3D model with ``${NAME}/`` in place of ``:NAME:``, as KiCad 7 wrote it.

        KiCad still follows this form, but only to the variables in its settings. So what comes out
        is true on this computer and says nothing about others.
        """
        match = _NAMED.fullmatch(written)
        if match is None or match["name"] not in self.variables:
            return written
        return f"${{{match['name']}}}/{match['path']}"

    def expand(self, written: str, base_dir: Path | None = None) -> Path:
        """A path from a table or footprint with its variables filled in.

        A relative path starts at ``base_dir``, by default the project folder. An
        unknown variable stays as it is written; ``unresolved_variables`` finds it.
        So does a path with a drive letter, which leads nowhere outside Windows.
        """
        text = fill_in(written, self.lookup)
        try:
            path = home_path(text)
        except ValueError:
            path = Path(text)
        there = path.is_absolute() or PureWindowsPath(text).is_absolute()
        if there or unresolved_variables(path):
            return path
        return (base_dir or self.project_dir) / path


def unresolved_variables(path: Path) -> list[str]:
    """Names of the variables that an expanded path still contains."""
    return _UNRESOLVED.findall(str(path))


def documents_folder() -> Path:
    """The user's folder Documents. On Windows it can be anywhere, and OneDrive moves it."""
    if sys.platform == "win32":
        with (
            suppress(OSError),
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, _FOLDERS_OF_WINDOWS) as folders,
        ):
            return Path(os.path.expandvars(winreg.QueryValueEx(folders, "Personal")[0]))
    return Path.home() / "Documents"


def _homes() -> list[_Home]:
    """Settings and data folders of every kind of installation, most usual first."""
    home = Path.home()
    if sys.platform == "darwin":
        found = [_Home(home / "Library/Preferences/kicad", documents_folder() / "KiCad")]
    elif sys.platform == "win32":
        roaming = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
        found = [_Home(roaming / "kicad", documents_folder() / "KiCad")]
    else:
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
        flatpak = home / ".var/app/org.kicad.KiCad"
        snap = home / "snap/kicad/current"
        found = [
            _Home(config / "kicad", data / "kicad"),
            _Home(flatpak / "config/kicad", flatpak / "data/kicad"),
            _Home(snap / ".config/kicad", snap / ".local/share/kicad"),
        ]
    chosen = os.environ.get("KICAD_CONFIG_HOME")
    if chosen:
        found = [_Home(home_path(chosen), found[0].data)]
    documents = os.environ.get("KICAD_DOCUMENTS_HOME")
    if documents:
        folder = home_path(documents) / found[0].data.name
        found = [_Home(item.settings, folder) for item in found]
    return found


def _saved_settings(homes: list[_Home]) -> list[_Saved]:
    """Every version with settings here, the best choice first.

    A folder without library tables comes last, because KiCad makes one as soon
    as it starts. Releases come before nightly builds.
    """
    found: list[_Saved] = []
    for home in homes:
        for folder in sorted(home.settings.iterdir()) if home.settings.is_dir() else []:
            version = KicadVersion.parse(folder.name)
            if version is None or str(version) != folder.name:
                continue
            has_tables = any((folder / name).is_file() for name in _TABLES)
            if has_tables or (folder / "kicad_common.json").is_file():
                found.append(_Saved(version, home, has_tables))
    return sorted(
        found,
        key=lambda item: (
            not item.has_tables,
            item.version.is_nightly,
            -item.version.major,
            -item.version.minor,
        ),
    )


def copy_settings(folder: Path) -> Path:
    """A copy of the user's settings in ``folder``, for one run of KiCad.

    KiCad writes its settings each time that it starts, also from the command line.
    """
    copy = folder / "settings"
    copy.mkdir()
    for saved in _saved_settings(_homes()):
        name = str(saved.version)
        for file in ("kicad_common.json", *_TABLES):
            source, target = saved.home.settings / name / file, copy / name / file
            if source.is_file() and not target.exists():
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(source.read_bytes())
    return copy


def _saved_by(root: Path) -> KicadVersion | None:
    """The KiCad version that last saved a schematic."""
    try:
        written = read_schematic(read_utf8(root)).value_of("generator_version")
    except (OSError, ValueError):
        return None
    return KicadVersion.parse(written) if written else None


def _choose_settings(root: Path, homes: list[_Home]) -> _Saved | None:
    """The version that was asked for, the project's own, or the newest release."""
    saved = _saved_settings(homes)
    asked = os.environ.get(VERSION_VARIABLE)
    if asked:
        wanted = KicadVersion.parse(asked)
        if wanted is None:
            raise SetupError(f"{VERSION_VARIABLE} should be a version such as 10.0, not {asked!r}")
        for item in saved:
            if item.version == wanted:
                return item
        names = ", ".join(str(item.version) for item in saved) or "none"
        raise SetupError(
            f"{VERSION_VARIABLE} asks for KiCad {wanted}, but this computer has no settings for "
            f"it (found: {names})"
        )
    supported = [item for item in saved if item.version.major >= OLDEST_SUPPORTED]
    project = _saved_by(root)
    for item in supported:
        if item.version == project and item.has_tables:
            return item
    return next(iter(supported or saved), None)


def _mac_installations() -> Iterator[_Installation]:
    for folder in (Path("/Applications"), Path.home() / "Applications"):
        bundles = [*folder.glob("KiCad*/KiCad.app"), *folder.glob("KiCad*.app")]
        for bundle in sorted(bundles):
            share = bundle / "Contents/SharedSupport"
            if not share.is_dir():
                continue
            try:
                with (bundle / "Contents/Info.plist").open("rb") as handle:
                    written = str(plistlib.load(handle).get("CFBundleShortVersionString", ""))
            except (OSError, ValueError):
                written = ""
            yield _Installation(share, KicadVersion.parse(written))


def _folder_installations(folders: list[Path]) -> Iterator[_Installation]:
    """Plain library folders, whose own table says which major version they are for."""
    for share in folders:
        if not share.is_dir():
            continue
        try:
            named = _STOCK_VARIABLE.search(read_utf8(share / "template/sym-lib-table"))
        except (OSError, ValueError):
            named = None
        yield _Installation(share, KicadVersion(int(named[1])) if named is not None else None)


def _installations() -> list[_Installation]:
    if sys.platform == "darwin":
        return list(_mac_installations())
    if sys.platform == "win32":
        programs = Path(os.environ.get("ProgramFiles") or "C:/Program Files") / "KiCad"
        return list(_folder_installations(sorted(programs.glob("*/share/kicad"))))
    return list(_folder_installations([Path("/usr/share/kicad"), Path("/usr/local/share/kicad")]))


def kicad_program() -> Path | None:
    """KiCad's command line program: the one that a terminal finds, or that of the newest KiCad."""
    if found := shutil.which("kicad-cli"):
        return Path(found)
    newest = sorted(
        _installations(), key=lambda item: item.version or KicadVersion(0), reverse=True
    )
    for share in (item.share for item in newest):
        for program in (
            share.parent / "MacOS/kicad-cli",
            share.parent.parent / "bin/kicad-cli.exe",
            share.parent.parent / "bin/kicad-cli",
        ):
            if program.is_file():
                return program
    return None


def _choose_share(version: KicadVersion) -> tuple[Path, tuple[str, ...]]:
    """KiCad's own libraries for one version, with a note when they don't match it."""
    asked = os.environ.get(SHARE_VARIABLE)
    if asked:
        return home_path(asked), ()
    installed = _installations()
    for matches in (
        [item for item in installed if item.version == version],
        [item for item in installed if item.version and item.version.major == version.major],
        [item for item in installed if item.version is None],
    ):
        if matches:
            return matches[0].share, ()
    if not installed:
        usual = Path(
            "/Applications/KiCad/KiCad.app/Contents/SharedSupport"
            if sys.platform == "darwin"
            else "/usr/share/kicad"
        )
        return usual, (
            f"KiCad's own libraries weren't found; set {SHARE_VARIABLE} to the folder that holds "
            "KiCad's symbols and footprints folders",
        )
    other = max(installed, key=lambda item: item.version or KicadVersion(0))
    return other.share, (
        f"the settings are for KiCad {version}, but the installed libraries are from KiCad "
        f"{other.version}, so sealed parts can differ from the ones the project was made with",
    )


def _saved_variables(settings: Path, inputs: dict[Path, str | None]) -> dict[str, str]:
    """Path variables from KiCad's Configure Paths dialog."""
    common = settings / "kicad_common.json"
    if not common.is_file():
        inputs[common.absolute()] = None
        return {}
    try:
        data = common.read_bytes()
        inputs[common.absolute()] = content_digest(data)
        values = json.loads(data.decode("utf-8"))["environment"]["vars"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(values, dict):
        return {}
    return {key.strip(): value.strip() for key, value in values.items() if isinstance(value, str)}


def find_setup(root: Path) -> KicadSetup:
    """The KiCad setup for a project's root sheet.

    By default this is the version that last saved the project. The variables
    ``KICAD_TERRARIUM_KICAD`` and ``KICAD_TERRARIUM_SHARE`` override the version
    and the folder with KiCad's own libraries; ``KICAD_CONFIG_HOME`` moves the
    settings, as it does for KiCad itself.
    """
    homes = _homes()
    saved = _choose_settings(root, homes)
    home = saved.home if saved is not None else homes[0]
    version = (
        saved.version if saved is not None else _saved_by(root) or KicadVersion(OLDEST_SUPPORTED)
    )
    settings = home.settings / str(version) if saved is not None else None
    share, notes = _choose_share(version)
    if settings is None:
        places = " or ".join(str(item.settings) for item in homes)
        notes = (f"no KiCad settings in {places}; start KiCad once to create them", *notes)
    elif version.major < OLDEST_SUPPORTED:
        notes = (
            f"the newest KiCad settings here are for KiCad {version}; kt supports KiCad 10 and 11",
            *notes,
        )
    data = home.data / str(version)
    prefix = f"KICAD{version.major}_"
    variables = {f"{prefix}{name}": str(share / folder) for name, folder in _FOLDERS.items()}
    variables[f"{prefix}3RD_PARTY"] = str(data / "3rdparty")
    variables["KICAD_USER_TEMPLATE_DIR"] = str(data / "template")
    inputs: dict[Path, str | None] = {}
    if settings is not None:
        variables.update(_saved_variables(settings, inputs))
    own = text_variables(project_file_of(root))
    prefix = own_prefix(root.parent)
    return KicadSetup(root.parent, version, settings, share, variables, own, notes, inputs, prefix)

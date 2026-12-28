"""Copy the 3D models that others don't have, into a project or beside a library of the vault."""

from __future__ import annotations

import hashlib
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from kicad_terrarium.core.downloads import Downloads
from kicad_terrarium.core.footprints import is_embedded_model_path, is_stock_model_path
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import KicadSetup, unresolved_variables
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_DIRECTORY
from kicad_terrarium.core.model_files import (
    ModelsByName,
    StockModel,
    StockModels,
    model_format,
    names_a_folder,
    step_files,
    waits_for_step,
)
from kicad_terrarium.core.portable import (
    PLACEHOLDER,
    PathError,
    ProjectFiles,
    are_twins,
    content_problem,
    existing_spelling,
    fill_in,
    named_after,
    repository_of,
)
from kicad_terrarium.core.sources import WorkflowError, project_uri
from kicad_terrarium.core.tables import PROJECT_PREFIX, validate_library_nickname

_FOLDER = TERRARIUM_LIBRARY_DIRECTORY / "models"
_UNSAFE_IN_A_NAME = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class Origin:
    """Where footprints come from. Their paths only have a meaning there.

    ``in_project`` is false for a library that lies in no project. Then ``setup`` is only the
    user's own.
    """

    setup: KicadSetup
    in_project: bool = True
    _known: dict[tuple[str, Path], list[Path]] = field(
        default_factory=dict, compare=False, repr=False
    )

    def places(self, written: str, beside: Path) -> list[Path]:
        """Where KiCad looks for a 3D model, the project folder before the footprint's library."""
        if (written, beside) not in self._known:
            folders = (self.setup.project_dir, beside) if self.in_project else (beside,)
            path = self.setup.with_variable(written.replace("\\", "/"))
            found = (self.setup.expand(path, folder).resolve() for folder in folders)
            self._known[written, beside] = list(dict.fromkeys(found))
        return self._known[written, beside]


class ModelCopies(ABC):
    """The 3D models of some footprints, each with a path that works at its new place.

    ``home`` is where they go. ``inside`` are the models that are there afterwards, and
    ``missing`` the paths that lead to no file here. Git LFS only has to download those of them
    that are ``undownloaded``. ``corrected`` has the new paths of models that were found although
    the written path leads nowhere.
    """

    plain_names = False

    def __init__(
        self, origin: Origin, plan: OperationPlan, kicad: int, home: Origin | None = None
    ) -> None:
        self.origin = origin
        self.home = home or origin
        self.plan = plan
        self.stock = StockModels(origin.setup, kicad)
        self.inside: set[Path] = set()
        self.missing: set[str] = set()
        self.undownloaded: set[str] = set()
        self.corrected: dict[str, str] = {}
        self._copies: dict[Path, bytes] = {}

    @abstractmethod
    def _stays(self, model: Path) -> bool:
        """Whether a model is at the new place already."""

    @abstractmethod
    def _folder(self, group: str) -> Path:
        """Where the copies for one library go."""

    @abstractmethod
    def _written(self, model: Path) -> str:
        """The path to a model at the new place, as a footprint there has it."""

    def portable_path(self, written: str, *, beside: Path, group: str) -> str:
        """The path that a footprint should have for its model instead of the written one.

        ``beside`` is the folder of the footprint's library, and ``group`` names the folder
        that a copy goes into.
        """
        if is_embedded_model_path(written):
            return written
        validate_library_nickname(group)
        kicads = self.kicads_own(written, beside)
        if kicads is not None:
            if self.stock.meant_by(written) == kicads:
                self.corrected[written] = kicads
            return kicads
        found = self._find(written, beside)
        model = self._instead_of(found, written) or found
        waiting = self._until_downloaded(written, beside, model)
        if model is None and waiting is None:
            model = self._from_downloads(written)
        if model is None or waiting is not None:
            path = waiting or written
            self.missing.add(path)
            self.undownloaded |= {path} if waiting else set()
            return path
        if not self._stays(model):
            model = self._copy(model, group)
        if found is None:
            self.corrected[written] = self._written(model)
        self.inside.add(model.resolve())
        return self._written(model)

    def is_lost(self, written: str, beside: Path) -> bool:
        """Whether a path leads to no file here, and KiCad doesn't bring the model either."""
        return (
            not is_embedded_model_path(written)
            and self.kicads_own(written, beside) is None
            and self._find(written, beside) is None
        )

    def kicads_own(self, written: str, beside: Path) -> str | None:
        """The path of a model that everybody has with KiCad, or None for any other.

        A lost path can lead to a folder of the project that looks like KiCad's, so the project's
        own file comes first. KiCad tries its own folder last of all for a relative path.
        """
        path = fill_in(self.stock.for_everybody(written), self.origin.setup.text_variables.get)
        if is_stock_model_path(path):
            return path if self.stock.classify(path) is not StockModel.CUSTOM else None
        meant = self.stock.meant_by(written)
        if meant is not None and names_a_folder(written):
            return meant
        if any(place.is_file() for place in self.origin.places(path, beside)):
            return None
        if meant is not None:
            return meant if self._find_by_name(written) is None else None
        path = path.replace("\\", "/")
        if path.startswith(("/", "$", "~")):
            return None
        path = self.stock.below(path.removeprefix("./"))
        known = {StockModel.SHIPPED, StockModel.NAMED}
        return path if self.stock.classify(path) in known else None

    def content_at_source(self, written: str, beside: Path) -> bytes | None:
        """The model behind a path of the original footprint, unless it is lost or KiCad's own."""
        if self.kicads_own(written, beside) is not None:
            return None
        model = self._find(written, beside)
        return self.plan.read_bytes(model) if model is not None else None

    def content_at_home(self, written: str, beside: Path) -> bytes | None:
        """The model that a path leads to at the new place, once the copies are there."""
        copies = {place.resolve(): content for place, content in self._copies.items()}
        for place in self.home.places(written, beside):
            if place in copies:
                return copies[place]
            if self._is_model(place):
                return self.plan.read_bytes(place)
        return None

    def still_missing(self) -> set[str]:
        """The paths to missing models that no copy fills."""
        copies = {place.resolve() for place in self._copies}
        folder = self.home.setup.project_dir
        return {path for path in self.missing if copies.isdisjoint(self.home.places(path, folder))}

    def _is_model(self, place: Path) -> bool:
        """Whether there is a file that KiCad reads as a 3D model, or one that is where it stays.

        Nothing else is copied. A stranger's footprint could name a private file.
        """
        return place.is_file() and (model_format(place.name) != "" or self._stays(place))

    def comes_with_kicad(self, path: str) -> bool:
        """Whether everybody who has KiCad has the model at this path below KiCad's folder."""
        return self.stock.classify(path) is StockModel.SHIPPED

    def write(self) -> int:
        """Plan the copies. Returns how many files that changes."""
        before = len(self.plan.changes)
        for place, content in sorted(self._copies.items()):
            self.plan.write(place, content, "copy a 3D model")
        return len(self.plan.changes) - before

    def _find(self, written: str, beside: Path) -> Path | None:
        """The file KiCad loads for a model path, or None when there is none.

        KiCad looks for a relative path in the project folder first and in the
        footprint's own library second. When both hold a different file, the
        footprint's author and this board disagree about which one is meant. A file with nothing
        in it, such as one that Git LFS hasn't downloaded, is as good as none.
        """
        places = self.origin.places(written, beside)
        if unresolved_variables(places[0]):
            return None
        found = [
            place for place in places if self._is_model(place) and content_problem(place) is None
        ]
        for place in places:
            if place not in found:
                self.plan.guard(place)
        if len(found) == 2 and self.plan.read_bytes(found[0]) != self.plan.read_bytes(found[1]):
            raise WorkflowError(
                f"3D model {written} could be either of two different files: {found[0]}, which "
                f"KiCad uses, or {found[1]}, beside the footprint. Rename or remove one of them"
            )
        return next(iter(found), None)

    def _placeholder(self, written: str, beside: Path) -> Path | None:
        """What Git LFS leaves in the place of a file, if a path leads to that."""
        for place in self.origin.places(written, beside):
            if self._is_model(place) and content_problem(place) == PLACEHOLDER:
                return place
        return None

    def _until_downloaded(self, written: str, beside: Path, model: Path | None) -> str | None:
        """The path to keep for a model that Git LFS has yet to download, or None for any other."""
        return written if model is None and self._placeholder(written, beside) else None

    def _find_by_name(self, written: str) -> Path | None:
        """The file that a path without one can mean."""
        return None

    def _instead_of(self, model: Path | None, written: str) -> Path | None:
        """The file to take for a path that leads nowhere, or to one that can't be copied yet."""
        return self._find_by_name(written) if model is None else None

    def _from_downloads(self, written: str) -> Path | None:
        """The file for a path that means nothing in the project either."""
        return None

    def _copy(self, model: Path, group: str) -> Path:
        """Where the copy of a model goes. A name with a digest says what is in the file."""
        written = model_format(model.name)
        contents = {written.casefold(): self.plan.read_bytes(model)}
        for twin in step_files(model):
            if content_problem(twin) is None:
                contents[twin.suffix] = self.plan.read_bytes(twin)
        digest = hashlib.sha256()
        for suffix, content in contents.items():
            digest.update(suffix.encode("ascii", errors="ignore") + b"\0" + content)
        ending = f"-{digest.hexdigest()[:12]}"
        name = model.name.removesuffix(written).removesuffix(ending)
        name = _UNSAFE_IN_A_NAME.sub("_", name).strip("._-") or "model"
        folder = self._folder(group)
        places = {folder / f"{name}{suffix}": content for suffix, content in contents.items()}
        if not self.plain_names or self._taken(places):
            places = {folder / f"{name}{ending}{suffix}": contents[suffix] for suffix in contents}
        for place, content in places.items():
            if self._copies.setdefault(place, content) != content:
                raise WorkflowError(f"3D model destination collision: {place}")
        return next(iter(places))

    def _taken(self, places: Mapping[Path, bytes]) -> bool:
        """Whether another model has one of these names, or one that only differs in case."""
        there = self.plan.list_folder(next(iter(places)).parent, "[!.]*")
        return any(
            are_twins(other.name, place.name)
            or (other == place and self._content(other) != content)
            for other in (*there, *self._copies)
            for place, content in places.items()
        )

    def _content(self, place: Path) -> bytes:
        return self._copies[place] if place in self._copies else self.plan.read_bytes(place)


class SealedModels(ModelCopies):
    """The 3D models of a project. What is in one is in its name, so a copy never changes.

    In a seal they come from there as well, and a lost one is looked for there by its name. If the
    project has none of that name, the ``downloads`` come next, and ``downloaded`` has the file for
    each path that was found there.
    """

    def __init__(
        self,
        origin: Origin,
        plan: OperationPlan,
        kicad: int,
        home: Origin | None = None,
        downloads: Downloads | None = None,
    ) -> None:
        super().__init__(origin, plan, kicad, home)
        self.project_dir = self.home.setup.project_dir
        self.files = ProjectFiles(self.project_dir, self.home.setup.text_variables)
        self.downloaded: dict[str, Path] = {}
        self._downloads = downloads
        self._named = ModelsByName(self.project_dir) if home is None else None

    def kept_path(self, written: str, *, beside: Path, group: str) -> str:
        """The path for a footprint that stays in its library.

        That is the written one, if others find the same model with it.
        """
        path = self.portable_path(written, beside=beside, group=group)
        if is_stock_model_path(path):
            return self.corrected.get(written, written)
        folder = beside.resolve()
        try:
            self.files.find_model(
                written, folder if folder.is_relative_to(self.project_dir) else None
            )
        except PathError:
            return path
        return written

    def _find_by_name(self, written: str) -> Path | None:
        return self._named.find(written) if self._named is not None else None

    def _from_downloads(self, written: str) -> Path | None:
        is_here = self._named is not None and self._named.has(written)
        if self._downloads is None or is_here:
            return None
        model = self._downloads.model(written)
        if model is not None:
            self.downloaded[written] = model
        return model

    def _stays(self, model: Path) -> bool:
        return model.is_relative_to(self.project_dir)

    def _waits(self, model: Path) -> bool:
        """Whether a VRML model can't be copied yet, because the STEP file beside it isn't there.

        The next seal wouldn't bring that along.
        """
        return self._named is not None and not self._stays(model) and waits_for_step(model)

    def _instead_of(self, model: Path | None, written: str) -> Path | None:
        """The same, and the project's own copy of a model that waits for its STEP file."""
        if model is None or not self._waits(model):
            return super()._instead_of(model, written)
        own = self._find_by_name(written)
        if own is not None and self.plan.read_bytes(own) != self.plan.read_bytes(model):
            return None
        return own

    def _until_downloaded(self, written: str, beside: Path, model: Path | None) -> str | None:
        """The same in a seal, where the path has to lead there from another library too."""
        if self._named is None:
            return super()._until_downloaded(written, beside, model)
        place = self._placeholder(written, beside) if model is None else None
        if model is None and place is None:
            return written if self._named.is_undownloaded(written) else None
        if model is not None and self._waits(model):
            place = model
        if place is None or place == self.origin.places(written, beside)[0]:
            return written if place is not None else None
        top = repository_of(self.project_dir) or self.project_dir
        if not place.is_relative_to(top):
            return place.as_posix()
        return f"{PROJECT_PREFIX}{Path(os.path.relpath(place, self.project_dir)).as_posix()}"

    def _folder(self, group: str) -> Path:
        return existing_spelling(self.project_dir, self.project_dir / _FOLDER / named_after(group))

    def _written(self, model: Path) -> str:
        return project_uri(self.project_dir, model)


class VaultModels(ModelCopies):
    """The 3D models beside one library of the vault, with the names that they had before.

    KiCad looks for a relative path beside the footprint's library, so the vault can be moved.
    """

    plain_names = True

    def __init__(
        self, library: Path, origin: Origin, plan: OperationPlan, kicad: int, home: Origin
    ) -> None:
        super().__init__(origin, plan, kicad, home)
        self.folder = library.with_suffix(".3dshapes")

    def _stays(self, model: Path) -> bool:
        return model.parent == self.folder.resolve()

    def _folder(self, group: str) -> Path:
        return self.folder

    def _written(self, model: Path) -> str:
        return f"../{self.folder.name}/{model.name}"

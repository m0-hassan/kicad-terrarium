"""Where a 3D model really comes from, and whether it will be there for others."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from enum import Enum
from functools import cached_property
from itertools import islice
from pathlib import Path, PurePosixPath

from kicad_terrarium.core.footprints import (
    EMBEDDED_PREFIX,
    is_embedded_model_path,
    is_stock_model_path,
    stock_model_tail,
)
from kicad_terrarium.core.io import content_digest
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.portable import (
    PLACEHOLDER,
    PathError,
    ProjectFiles,
    content_problem,
    fill_in,
)
from kicad_terrarium.core.project import has_everything, own_entries
from kicad_terrarium.core.stock import stock_libraries

MODELS = "3D models"
_FORMAT = re.compile(
    r"\.(?:(?:step|stp)(?:\.gz)?|stpz|iges|igs|wrl|wrz|x3d|idf|emn)\Z", re.ASCII | re.IGNORECASE
)
_DIGEST = re.compile(r"-[0-9a-f]{12}$")
_NAMED_FOLDER = re.compile(r"^:[^:/]+:")
_KICAD_7 = re.compile(r":(?:KICAD\w*_3DMODEL_DIR|KISYS3DMOD):(.+)", re.DOTALL)
_KICAD_ELSEWHERE = re.compile(
    r"(?:[A-Za-z]:)?/.*/(?:3dmodels|packages3d)/([^/]+\.3dshapes/[^/]+)", re.DOTALL
)
_NOT_FOR_OTHERS = {"external-model", "missing-model", "nonportable-model"}
MOST_ENTRIES = 100_000


def model_format(path: str) -> str:
    """The ending that tells KiCad how to read a 3D model, or nothing for any other file."""
    ending = _FORMAT.search(path)
    return ending[0] if ending is not None else ""


def names_a_folder(path: str) -> bool:
    """Whether a path starts with the name of one of KiCad's folders, in the form of KiCad 7."""
    return _NAMED_FOLDER.match(path) is not None


def step_files(model: Path) -> list[Path]:
    """The STEP files beside a VRML model. KiCad draws that one, and exports these."""
    if model_format(model.name).casefold() != ".wrl":
        return []
    return [twin for suffix in (".step", ".stp") if (twin := model.with_suffix(suffix)).is_file()]


def waits_for_step(model: Path) -> bool:
    """Whether Git LFS has yet to download the STEP file beside a VRML model."""
    return PLACEHOLDER in map(content_problem, step_files(model))


def model_name(path: str) -> str:
    """The name of a 3D model without its folder, its format, and the digest that a copy has."""
    name = PurePosixPath(_NAMED_FOLDER.sub("", path.replace("\\", "/"))).name
    return _DIGEST.sub("", name.removesuffix(model_format(name)))


class ModelsByName:
    """The files of a folder by their names, for the 3D models whose path leads nowhere.

    A footprint often has the path of the computer that it was made on, while the file itself is
    in the project. The search ends after a second or so, however large the folder is. ``entries``
    says what is in it, for a folder that is no project.
    """

    def __init__(
        self, folder: Path, entries: Callable[[Path], Iterable[Path]] = own_entries
    ) -> None:
        self.folder = folder
        self._below = entries

    @staticmethod
    def _key(path: str) -> tuple[str, str]:
        return model_name(path).casefold(), model_format(path).casefold()

    @cached_property
    def _entries(self) -> dict[tuple[str, str], list[Path]]:
        found: dict[tuple[str, str], list[Path]] = defaultdict(list)
        if not has_everything(self.folder):
            for path in islice(self._below(self.folder), MOST_ENTRIES):
                if model_format(path.name):
                    found[self._key(path.name)].append(path)
        return found

    def _files(self, path: str, problem: str | None) -> list[Path]:
        """The files with a model's name, those that have this problem or none."""
        entries = self._entries.get(self._key(path), ())
        files = (entry for entry in entries if entry.is_file() and not entry.is_symlink())
        return [file for file in files if content_problem(file) == problem]

    def has(self, path: str) -> bool:
        """Whether something here has the name of this model, even if kt can't take it."""
        return self._key(path) in self._entries

    def is_undownloaded(self, path: str) -> bool:
        """Whether Git LFS has yet to download a file with the name of this model."""
        return bool(self._files(path, PLACEHOLDER))

    def find(self, path: str) -> Path | None:
        """The file that a lost path means, or None if several different ones have its name."""
        files = self._files(path, None)
        if len(files) > 1 and len({content_digest(file.read_bytes()) for file in files}) > 1:
            return None
        return min(files, key=lambda file: (len(file.parts), file), default=None)


class StockModel(Enum):
    """What a path below KiCad's own model folder turns out to be."""

    SHIPPED = "part of KiCad's own model library"
    NAMED = "a model that KiCad's own parts ask for, although KiCad doesn't come with it"
    CUSTOM = "somebody's own, whether or not this computer has it"
    UNKNOWN = "impossible to tell, because kt has no list for this version of KiCad"


class StockModels:
    """KiCad's own 3D models, to tell them from custom ones behind the same variable."""

    def __init__(self, setup: KicadSetup, kicad: int) -> None:
        self.setup = setup
        self.kicad = kicad
        self.stock = stock_libraries(kicad)

    def below(self, path: str) -> str:
        """The full form of a path that is relative to KiCad's own model folder."""
        return f"${{KICAD{self.kicad}_3DMODEL_DIR}}/{path}"

    def classify(self, written: str) -> StockModel:
        if self.stock is None:
            return StockModel.UNKNOWN
        model = stock_model_tail(written)
        if self.stock.has_model(model):
            return StockModel.SHIPPED
        if self.stock.knows_model(model) and not self.setup.expand(written).is_file():
            return StockModel.NAMED
        return StockModel.CUSTOM

    def for_everybody(self, written: str) -> str:
        """The path as every KiCad of this version reads it, whatever is in its settings.

        The form ``:NAME:`` is from KiCad 7. Without settings it only works for the folder that
        belongs to the running version.
        """
        current = f":KICAD{self.kicad}_3DMODEL_DIR:"
        return self.below(written.removeprefix(current)) if written.startswith(current) else written

    def meant_by(self, written: str) -> str | None:
        """The path to KiCad's own model that a path means which others can't follow, or None.

        That is ``:KICAD7_3DMODEL_DIR:`` or a path to where KiCad is installed on somebody's
        computer. The result is a STEP file, because KiCad has no others. Its 3D view replaces the
        name of a VRML file by itself, but its STEP export doesn't.
        """
        path = self.for_everybody(written.replace("\\", "/"))
        path = fill_in(path, self.setup.text_variables.get)
        match = _KICAD_7.fullmatch(path) or _KICAD_ELSEWHERE.fullmatch(path)
        if match is None or self.stock is None or not self.stock.has_model(match[1]):
            return None
        return self.below(match[1].removesuffix(model_format(match[1])) + ".step")


class ModelChecker:
    """Checks every 3D model reference of one project and remembers what it saw."""

    def __init__(self, files: ProjectFiles, setup: KicadSetup, kicad: int) -> None:
        self.files = files
        self.stock = StockModels(setup, kicad)
        self.named = ModelsByName(files.folder)
        self.found: set[Path] = set()
        self.unknown: set[str] = set()
        self.undrawn: set[str] = set()

    def _stock_problem(self, written: str) -> tuple[str, str] | None:
        state = self.stock.classify(written)
        if state is StockModel.CUSTOM:
            return "nonportable-model", (
                f"3D model doesn't come with KiCad, so others don't have it: {written}"
            )
        if state is StockModel.UNKNOWN:
            self.unknown.add(written)
        if state is StockModel.NAMED:
            self.undrawn.add(model_name(written))
        return None

    def _embedded_problem(
        self, written: str, embedded: Mapping[str, bool]
    ) -> tuple[str, str] | None:
        name = written.removeprefix(EMBEDDED_PREFIX)
        if name not in embedded:
            return "unstored-model", f"embedded 3D model isn't stored in the file: {name}"
        if not embedded[name]:
            return "unstored-model", f"embedded 3D model has no usable data: {name}"
        return None

    def _path_problem(self, written: str, error: PathError) -> tuple[str, str] | None:
        """What a path means that leads to no file of the project.

        KiCad also looks for a relative one in the folder with its own models.
        """
        if error.code in {"nonportable-path", "absolute-path"}:
            return "nonportable-model", (f"3D model has a path that others can't follow: {written}")
        if error.code == "wrong-spelling":
            return error.code, f"3D model {error}"
        if not written.startswith("$"):
            stock = self.stock.below(written)
            if self.stock.classify(stock) is not StockModel.CUSTOM:
                return self._stock_problem(stock)
            return "nonportable-model", f"3D model isn't in the project: {written}"
        if error.code == "external-path":
            return "external-model", f"3D model escapes the project: {error}"
        return "missing-model", f"3D model does not exist: {written}"

    def _file_problem(self, written: str, beside: Path | None) -> tuple[str, str] | None:
        try:
            path = self.files.find_model(written, beside)
        except PathError as error:
            return self._path_problem(written, error)
        if not path.is_file():
            return "missing-model", f"3D model is not a file: {written}"
        problem = content_problem(path)
        if problem is not None:
            return "missing-model", f"3D model {written} {problem}"
        self.found.add(path)
        return None

    def _here(self, written: str, beside: Path | None) -> set[str | None]:
        """What is wrong with each file that the path leads to on this computer, wherever it is."""
        return {content_problem(file) for file in self._files(written, beside)}

    def _files(self, written: str, beside: Path | None) -> list[Path]:
        path = self.stock.setup.with_variable(written.replace("\\", "/"))
        expand = self.stock.setup.expand
        places = [expand(path, folder) for folder in (self.files.folder, beside) if folder]
        places.append(expand(self.stock.below(path)))
        return [place for place in places if place.is_file() and model_format(place.name)]

    def _lost(
        self, written: str, problem: tuple[str, str], here: set[str | None]
    ) -> tuple[str, str]:
        """The problem of a model that KiCad can't show on this computer either."""
        file = self.named.find(written)
        if self.stock.meant_by(written) is not None and (file is None or names_a_folder(written)):
            return "misplaced-model", (
                f"3D model comes with KiCad, but has a path that leads nowhere: {written}"
            )
        if file is not None:
            there = file.relative_to(self.files.folder).as_posix()
            return "misplaced-model", (
                f"3D model has a path that leads nowhere, but the project has {there}: {written}"
            )
        if PLACEHOLDER in here or self.named.is_undownloaded(written):
            return "undownloaded-model", f"3D model {written} {PLACEHOLDER}"
        if problem[0] == "missing-model":
            return problem
        if not model_format(written):
            return "unreadable-model", f"3D model has a format that KiCad can't read: {written}"
        return (
            "missing-model",
            f"3D model is neither in the project nor on this computer: {written}",
        )

    def check(
        self,
        written: str,
        owner: Path,
        embedded: Mapping[str, bool],
        beside: Path | None = None,
    ) -> Diagnostic | None:
        """What is wrong with one reference, or None when it will work for others.

        ``beside`` is the folder of the footprint's library, if that is in the project.
        """
        path = fill_in(self.stock.for_everybody(written), self.files.variables.get)
        if is_embedded_model_path(written):
            problem = self._embedded_problem(written, embedded)
        elif is_stock_model_path(path):
            problem = self._stock_problem(path)
        else:
            problem = self._file_problem(written, beside)
        if problem is None:
            return None
        if problem[0] in _NOT_FOR_OTHERS:
            here = self._here(written, beside)
            if None not in here:
                problem = self._lost(written, problem, here)
            elif any(map(waits_for_step, self._files(written, beside))):
                what = f"3D model {written} has a STEP file beside it that {PLACEHOLDER}"
                problem = "undownloaded-model", what
        code, message = problem
        name = model_name(written)
        return Diagnostic("error", f"{owner.name}: {message}", owner, code, MODELS, name)

    def notes(self, project_file: Path) -> list[Diagnostic]:
        """One line for all the models that kt couldn't judge."""
        if not self.unknown:
            return []
        message = (
            f"{len(self.unknown)} of KiCad's own 3D models were not checked, because this "
            f"version of kt has no list for KiCad {self.stock.kicad}"
        )
        return [Diagnostic("warning", message, project_file, "unchecked-models")]

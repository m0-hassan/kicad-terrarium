"""Where a 3D model really comes from, and whether it will be there for others."""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from pathlib import Path, PurePosixPath

from kicad_terrarium.core.footprints import (
    EMBEDDED_PREFIX,
    is_embedded_model_path,
    is_stock_model_path,
    stock_model_tail,
)
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.portable import PathError, ProjectFiles, content_problem, fill_in
from kicad_terrarium.core.stock import stock_libraries

MODELS = "3D models"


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


class ModelChecker:
    """Checks every 3D model reference of one project and remembers what it saw."""

    def __init__(self, files: ProjectFiles, setup: KicadSetup, kicad: int) -> None:
        self.files = files
        self.stock = StockModels(setup, kicad)
        self.found: set[Path] = set()
        self.unknown: set[str] = set()

    def _stock_problem(self, written: str) -> tuple[str, str] | None:
        state = self.stock.classify(written)
        if state is StockModel.CUSTOM:
            return "nonportable-model", (
                f"3D model doesn't come with KiCad, so others don't have it: {written}"
            )
        if state is StockModel.UNKNOWN:
            self.unknown.add(written)
        return None

    def _embedded_problem(
        self, written: str, embedded: Mapping[str, bool]
    ) -> tuple[str, str] | None:
        name = written.removeprefix(EMBEDDED_PREFIX)
        if name not in embedded:
            return "missing-model", f"embedded 3D model isn't stored in the file: {name}"
        if not embedded[name]:
            return "missing-model", f"embedded 3D model has no usable data: {name}"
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
        path = fill_in(written, self.files.variables.get)
        if is_embedded_model_path(written):
            problem = self._embedded_problem(written, embedded)
        elif is_stock_model_path(path):
            problem = self._stock_problem(path)
        else:
            problem = self._file_problem(written, beside)
        if problem is None:
            return None
        code, message = problem
        name = PurePosixPath(written.replace("\\", "/")).stem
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

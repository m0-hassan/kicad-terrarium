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
from kicad_terrarium.core.portable import (
    PathError,
    ProjectFiles,
    content_problem,
    path_in_project,
)

_MODEL_SUFFIXES = (".step", ".stp", ".wrl", ".stpz", ".step.gz", ".wrz")


class StockModel(Enum):
    """What a path below KiCad's own model folder turns out to be."""

    SHIPPED = "part of KiCad's own model library"
    CUSTOM = "somewhere else, because the folder variable was changed here"
    ABSENT = "neither shipped with KiCad nor found on this computer"
    UNKNOWN = "impossible to tell, because KiCad's models aren't installed here"


class StockModels:
    """KiCad's own 3D models, to tell them from custom ones behind the same variable."""

    def __init__(self, setup: KicadSetup) -> None:
        self.setup = setup
        self.catalog = ProjectFiles((setup.share / "3dmodels").resolve())

    def _is_shipped(self, tail: str) -> bool:
        """KiCad also accepts a model it ships in another format under the same name."""
        path = PurePosixPath(tail)
        for name in (path.name, *(path.stem + suffix for suffix in _MODEL_SUFFIXES)):
            try:
                self.catalog.find(str(path.with_name(name)))
            except (PathError, ValueError):
                continue
            return True
        return False

    def classify(self, written: str) -> StockModel:
        tail = stock_model_tail(written)
        if not self.catalog.folder.is_dir():
            return StockModel.UNKNOWN
        if tail and self._is_shipped(tail):
            return StockModel.SHIPPED
        place = self.setup.expand(written)
        return StockModel.CUSTOM if place.is_file() else StockModel.ABSENT


class ModelChecker:
    """Checks every 3D model reference of one project and remembers what it saw."""

    def __init__(self, files: ProjectFiles, setup: KicadSetup) -> None:
        self.files = files
        self.stock = StockModels(setup)
        self.found: set[Path] = set()
        self.unknown: set[str] = set()
        self.absent: set[str] = set()

    def _stock_problem(self, written: str) -> tuple[str, str] | None:
        state = self.stock.classify(written)
        if state is StockModel.CUSTOM:
            return "nonportable-model", (
                f"3D model isn't one of KiCad's own, it only exists on this computer: {written}"
            )
        if state is StockModel.UNKNOWN:
            self.unknown.add(written)
        elif state is StockModel.ABSENT:
            self.absent.add(written)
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

    def _file_problem(self, written: str) -> tuple[str, str] | None:
        try:
            tail = path_in_project(written)
        except PathError:
            return "nonportable-model", f"3D model has a non-portable path: {written}"
        try:
            path = self.files.find(tail)
        except PathError as error:
            if error.code == "external-path":
                return "external-model", f"3D model escapes the project: {error}"
            if error.code == "missing-path":
                return "missing-model", f"3D model does not exist: {written}"
            return error.code, f"3D model {error}"
        if not path.is_file():
            return "missing-model", f"3D model is not a file: {written}"
        problem = content_problem(path)
        if problem is not None:
            return "missing-model", f"3D model {written} {problem}"
        self.found.add(path)
        return None

    def check(self, written: str, owner: Path, embedded: Mapping[str, bool]) -> Diagnostic | None:
        """What is wrong with one reference, or None when it will work for others."""
        if is_embedded_model_path(written):
            problem = self._embedded_problem(written, embedded)
        elif is_stock_model_path(written):
            problem = self._stock_problem(written)
        else:
            problem = self._file_problem(written)
        if problem is None:
            return None
        code, message = problem
        return Diagnostic("error", f"{owner.name}: {message}", owner, code)

    def notes(self, project_file: Path) -> list[Diagnostic]:
        """One line each for models that kt couldn't judge or that nobody will see."""
        notes: list[Diagnostic] = []
        if self.unknown:
            notes.append(
                Diagnostic(
                    "warning",
                    f"{len(self.unknown)} of KiCad's own 3D models were not checked, because "
                    "KiCad's model library isn't installed here",
                    project_file,
                    "unchecked-models",
                )
            )
        if self.absent:
            names = sorted(PurePosixPath(stock_model_tail(item)).name for item in self.absent)
            more = f" and {len(names) - 3} more" if len(names) > 3 else ""
            notes.append(
                Diagnostic(
                    "warning",
                    f"{len(names)} 3D model(s) are not in KiCad's own library or on this "
                    f"computer: {', '.join(names[:3])}{more}",
                    project_file,
                    "absent-models",
                )
            )
        return notes

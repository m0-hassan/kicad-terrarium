"""Copy the 3D models into a project that others don't have."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from kicad_terrarium.core.footprints import is_embedded_model_path, is_stock_model_path
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import KicadSetup, unresolved_variables
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_DIRECTORY
from kicad_terrarium.core.model_files import StockModel, StockModels
from kicad_terrarium.core.portable import content_problem, existing_spelling
from kicad_terrarium.core.sources import WorkflowError, project_uri
from kicad_terrarium.core.tables import validate_library_nickname

_FOLDER = TERRARIUM_LIBRARY_DIRECTORY / "models"
_UNSAFE_IN_A_NAME = re.compile(r"[^A-Za-z0-9._-]+")


class SealedModels:
    """The 3D models of a project's footprints, each with a path that works for everybody.

    ``inside`` are the models that are in the project afterwards, and ``missing`` the paths
    that lead to no file here.
    """

    def __init__(self, setup: KicadSetup, plan: OperationPlan, kicad: int) -> None:
        self.setup = setup
        self.project_dir = setup.project_dir
        self.plan = plan
        self.stock = StockModels(setup, kicad)
        self.inside: set[Path] = set()
        self.missing: set[str] = set()
        self._copies: dict[Path, bytes] = {}

    def portable_path(self, written: str, *, beside: Path, group: str) -> str:
        """The path that a footprint should have for its model instead of the written one.

        ``beside`` is the folder of the footprint's library, and ``group`` names the folder
        that a copy goes into.
        """
        if is_embedded_model_path(written) or (
            is_stock_model_path(written) and self.stock.classify(written) is not StockModel.CUSTOM
        ):
            return written
        validate_library_nickname(group)
        kicads = self._kicads_own(written, beside)
        if kicads is not None:
            return kicads
        model = self._find(written, beside)
        if model is None:
            self.missing.add(written)
            return written
        if not model.is_relative_to(self.project_dir):
            model = self._copy(model, group)
        self.inside.add(model.resolve())
        return project_uri(self.project_dir, model)

    def write(self) -> int:
        """Plan the copies. Returns how many files that changes."""
        before = len(self.plan.changes)
        for place, content in sorted(self._copies.items()):
            self.plan.write(place, content, "seal custom 3D model")
        return len(self.plan.changes) - before

    def _kicads_own(self, written: str, beside: Path) -> str | None:
        """KiCad's own model behind a relative path, which KiCad tries last of all."""
        if written.startswith(("/", "$", "~")) or "\\" in written:
            return None
        if any((folder / written).is_file() for folder in (self.project_dir, beside)):
            return None
        path = f"${{KICAD{self.stock.kicad}_3DMODEL_DIR}}/{written}"
        known = {StockModel.SHIPPED, StockModel.NAMED}
        return path if self.stock.classify(path) in known else None

    def _find(self, written: str, beside: Path) -> Path | None:
        """The file KiCad loads for a model path, or None when there is none.

        KiCad looks for a relative path in the project folder first and in the
        footprint's own library second. When both hold a different file, the
        footprint's author and this board disagree about which one is meant.
        """
        folders = (self.project_dir, beside)
        places = [self.setup.expand(written, folder).resolve() for folder in folders]
        places = list(dict.fromkeys(places))
        if unresolved_variables(places[0]):
            return None
        found = [place for place in places if place.is_file()]
        for place in places:
            if place not in found:
                self.plan.guard(place)
        if not found:
            return None
        if len(found) == 2 and self.plan.read_bytes(found[0]) != self.plan.read_bytes(found[1]):
            raise WorkflowError(
                f"3D model {written} could be either of two different files: {found[0]}, which "
                f"KiCad uses, or {found[1]}, beside the footprint. Rename or remove one of them"
            )
        problem = content_problem(found[0])
        if problem is not None:
            raise WorkflowError(f"3D model {found[0]} {problem}")
        return found[0]

    def _copy(self, model: Path, group: str) -> Path:
        """Where the copy of a model goes. The name says what is in it, so it never changes.

        KiCad draws a VRML file and exports the STEP file beside it, so that comes along.
        """
        contents = {model.suffix.casefold(): self.plan.read_bytes(model)}
        if model.suffix.casefold() == ".wrl":
            for suffix in (".step", ".stp"):
                twin = model.with_suffix(suffix)
                if twin.is_file():
                    contents[suffix] = self.plan.read_bytes(twin)
        digest = hashlib.sha256()
        for suffix, content in contents.items():
            digest.update(suffix.encode("ascii", errors="ignore") + b"\0" + content)
        name = _UNSAFE_IN_A_NAME.sub("_", model.stem).strip("._-") or "model"
        folder = existing_spelling(self.project_dir, self.project_dir / _FOLDER / group)
        places = [folder / f"{name}-{digest.hexdigest()[:12]}{suffix}" for suffix in contents]
        for place, content in zip(places, contents.values(), strict=True):
            if self._copies.setdefault(place, content) != content:
                raise WorkflowError(f"3D model destination collision: {place}")
        return places[0]

"""The commands that only read a project: scan, circuit, audit, and verify."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import typer

from kicad_terrarium.commands.common import (
    JSON_OPTION,
    PROJECT_ARGUMENT,
    console,
    emit,
    fail_on_error,
    on_project,
    project_name,
    resolve_root,
)
from kicad_terrarium.commands.findings import (
    ELSEWHERE,
    NOWHERE,
    ONCE_THERE,
    WITHOUT_MODELS,
    only_lacks_models,
    show_findings,
    show_gone_sheets,
    show_questions,
    show_updates,
    title_of,
)
from kicad_terrarium.commands.layout import INDENT, Layout
from kicad_terrarium.commands.overview import Explained
from kicad_terrarium.core import report
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.circuit import describe_circuit
from kicad_terrarium.core.matching import number_order, shortened
from kicad_terrarium.core.model_files import MODELS
from kicad_terrarium.core.models import DEFAULT_LEVEL, Diagnostic, Level
from kicad_terrarium.core.project import ProjectError, require_own_root
from kicad_terrarium.core.scan import scan_project
from kicad_terrarium.core.verify import VerificationReport, verify_project
from kicad_terrarium.presentation import ATTENTION, GOOD, counted

LEVEL_OPTION = typer.Option(
    DEFAULT_LEVEL,
    "--level",
    help="portable: KiCad's own libraries may stay out. sealed: every source is in the project.",
)
PRECISE_OPTION = typer.Option(False, "--precise", help="Show every finding in full.")
_BAR = 48


def scan(
    path: Path | None = PROJECT_ARGUMENT,
    precise: bool = typer.Option(
        False,
        "--precise",
        help="Name the symbols of each library too.",
    ),
    as_json: bool = JSON_OPTION,
) -> None:
    """Show the libraries and symbols that a project uses."""
    root = resolve_root(path)
    with fail_on_error("scan project"):
        result = scan_project(root)
    page = Layout(console())
    sheets, symbols = counted(len(result.sheets), "sheet"), counted(result.placements, "symbol")
    page.headline(project_name(root), f" {sheets}, {symbols}", "dim")
    show_findings(page, result.problems)
    page.gap()
    most = max((used.placements for used in result.libraries.values()), default=1)
    names = {library: library or "no library" for library in result.libraries}
    widest = max(map(len, names.values()), default=0)
    stroke = "-" if page.console.options.ascii_only else "─"
    for library, used in result.libraries.items():
        bar = stroke * max(1, round(_BAR * used.placements / most))
        page.bar(names[library], used.placements, bar, widest)
        if precise:
            page.text(", ".join(sorted(used.names)), "dim", 2)
    show_gone_sheets(page, result.gone_sheets)
    page.show()
    emit(report.scan_data(result))


def circuit(
    path: Path | None = PROJECT_ARGUMENT,
    parts: list[str] | None = typer.Argument(
        None,
        metavar="PARTS...",
        help="Show only these parts or nets, such as U3 +3V3.",
        show_default=False,
    ),
    as_json: bool = JSON_OPTION,
) -> None:
    """Show every part, and what each of its pins leads to."""
    root = resolve_root(path)
    with fail_on_error("read the circuit"):
        result = describe_circuit(root, parts or ())
    page = Layout(console())
    page.headline(project_name(root), result.facts[0] if result.facts else "", "dim")
    for fact in result.facts[1:]:
        page.text(fact.strip(), indent=INDENT * fact.startswith(" "))
    for block in result.blocks:
        page.title(block.title, block.note)
        for line in block.lines:
            page.entry(line)
    page.show()
    emit(report.circuit_data(result))


def audit(
    root: Path | None = PROJECT_ARGUMENT,
    precise: bool = PRECISE_OPTION,
    as_json: bool = JSON_OPTION,
) -> None:
    """Check that symbols, footprints, datasheets and connections fit together."""
    project = resolve_root(root)
    with fail_on_error("audit project"):
        result = audit_project(project)
    failed = any(finding.level == "error" for finding in result.findings)
    verdict = "fix" if failed else "check" if result.findings else "look up"
    page = Layout(console())
    if result.findings or result.questions:
        page.headline(project_name(project), f"has something to {verdict}", ATTENTION)
    else:
        page.headline(project_name(project), "has nothing to fix", GOOD)
    cut = show_findings(page, result.findings, precise=precise)
    cut |= show_questions(page, result.questions, precise=precise)
    cut |= show_updates(page, result.updates, precise=precise)
    page.gap()
    checked = f"{counted(result.symbols, 'part')} checked"
    if result.symbols:
        checked += f", {result.datasheet_parts or 'none'} of them against a datasheet"
    page.text(f"{checked}.", "dim")
    if result.symbols and not result.datasheet_parts:
        page.text("To find swapped pins, let your agent read the datasheets first.", "dim")
    if result.symbols:
        page.text("Run KiCad's own checks too, ERC and DRC.", "dim")
    if waiting := sorted(set(result.without_footprint), key=number_order):
        need = f"{shortened(waiting)} still {'needs' if len(waiting) == 1 else 'need'} a footprint"
        page.text(f"Most parts aren't on the board yet, and {need}.", "dim")
    if result.unconnected:
        page.text(f"Their connections weren't checked: {result.unconnected}.", "dim")
    show_gone_sheets(page, result.gone_sheets)
    bare = result.without_footprint
    _show_steps(page, root, result.findings, "kt audit", DEFAULT_LEVEL, cut, bare)
    page.show()
    emit(report.audit_data(project, result), ok=not failed)
    if failed:
        raise typer.Exit(code=1)


def verify(
    root: Path | None = PROJECT_ARGUMENT,
    precise: bool = PRECISE_OPTION,
    level: Level = LEVEL_OPTION,
    as_json: bool = JSON_OPTION,
) -> None:
    """Check that every used part is in the project or comes with KiCad."""
    project = resolve_root(root)
    result = verify_project(project, level)
    page = Layout(console())
    if result.stopped is not None:
        page.headline(project_name(project), "can't be checked", ATTENTION)
    elif result.ok:
        page.headline(project_name(project), "is complete", GOOD)
        show_counts(page, result)
    else:
        lacks = only_lacks_models(result.diagnostics)
        what = f"only lacks {lacks}" if lacks else "isn't complete"
        page.headline(project_name(project), what, ATTENTION)
    cut = show_findings(page, result.diagnostics, precise=precise, parts_first=False)
    if only_lacks_models(result.diagnostics):
        page.gap()
        page.text(WITHOUT_MODELS, "dim")
    show_gone_sheets(page, result.gone_sheets)
    _show_steps(page, root, result.diagnostics, "kt verify", level, cut)
    page.show()
    emit(report.verify_data(project, result), ok=result.ok)
    if not result.ok:
        raise typer.Exit(code=1 if result.stopped is None else 2)


def show_counts(page: Layout, result: VerificationReport) -> None:
    """What a complete project is made of."""
    rows = {"symbols": str(result.symbols), "footprints": str(result.footprints)}
    if result.model_files:
        rows[MODELS] = f"{result.model_files}, besides KiCad's own"
    page.rows(rows, label="dim")
    page.gap()
    libraries = result.libraries + result.footprint_libraries
    if result.level is Level.SEALED and libraries:
        page.text("Every library is in the project.", "dim")
    elif result.stock_release is not None:
        stock = f"{result.stock_libraries} of the {counted(libraries, 'library')}"
        come = "comes" if result.stock_libraries == 1 else "come"
        page.text(f"{stock} {come} with KiCad {result.stock_release.partition('.')[0]}.", "dim")
    if undrawn := result.undrawn_models:
        models = "3D model" if len(undrawn) == 1 else "3D models"
        page.text(f"KiCad itself lacks the {models} {shortened(undrawn)}.", "dim")


def _show_steps(
    page: Layout,
    root: Path | None,
    findings: Iterable[Diagnostic],
    command: str,
    level: Level,
    cut: bool,
    without_footprint: Iterable[str] = (),
) -> None:
    """The commands that help with what was found. Sealing takes a whole project."""
    seal = on_project("kt seal", root, level)
    titles = {title_of(finding) for finding in findings}
    codes = {finding.code for finding in findings if finding.level == "error"}
    steps = {}
    if ELSEWHERE in titles:
        others = "what it finds" if NOWHERE in titles else "what is missing"
        what = "them" if len(titles) == 1 else others
        steps[seal] = f"copies {what} into the project"
    elif codes & {"missing-library", "missing-symbol", "missing-footprint"}:
        steps[seal] = "looks for lost parts in the sheets, on the board and in Downloads"
    elif "misplaced-model" in codes:
        steps[seal] = "links what is there"
    elif "unlisted-library" in codes:
        steps[seal] = "adds what is there to the table"
    elif "missing-model" in codes:
        steps[seal] = f"links 3D models {ONCE_THERE}"
    if steps:
        try:
            require_own_root(resolve_root(root))
        except ProjectError as error:
            steps.clear()
            page.text(f"kt seal can't work here: {error}.", "dim")
    bare = [item.name for item in findings if item.code == "unassigned-footprint"]
    if any(name.rstrip("0123456789") in {"R", "C"} for name in [*bare, *without_footprint]):
        steps[on_project("kt fit", root)] = "gives resistors and capacitors a footprint"
    if cut:
        steps[f"{on_project(command, root, level)} --precise"] = "shows everything"
    page.steps(steps)


def register(app: typer.Typer) -> None:
    app.command(cls=Explained)(scan)
    app.command(cls=Explained)(circuit)
    app.command(cls=Explained)(audit)
    app.command(cls=Explained)(verify)

"""The links in the documents, and the workflow, run the way GitHub Actions would run it."""

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import textwrap
from pathlib import Path

import pytest
from typer.main import get_command

from kicad_terrarium import __version__
from kicad_terrarium.cli import app
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.datasheets import read_datasheets

REPO = Path(__file__).parents[1]
DOCUMENTS = [
    *(REPO / f"{name}.md" for name in ("README", "CONTRIBUTING", "DEVELOPMENT")),
    *sorted((REPO / "docs").glob("*.md")),
]
SKILL = REPO / "skills/kicad-terrarium/SKILL.md"
ON_GITHUB = (
    "https://github.com/m0-hassan/kicad-terrarium/blob/main/",
    "https://raw.githubusercontent.com/m0-hassan/kicad-terrarium/main/",
)


def _text(document):
    """A document without its code blocks."""
    text = document.read_text(encoding="utf-8")
    return re.sub(r"^ *```.*?^ *```", "", text, flags=re.DOTALL | re.MULTILINE)


def _anchors(document):
    """The names GitHub gives to the headings."""
    titles = re.findall(r"^#+ (.+)$", _text(document), re.MULTILINE)
    return {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in titles}


def test_the_table_of_the_code_has_every_module_of_the_core():
    [table] = re.findall(r"\| Job in `core/`.*?\n\n", _text(REPO / "DEVELOPMENT.md"), re.DOTALL)
    modules = {file.stem for file in (REPO / "src/kicad_terrarium/core").glob("[!_]*.py")}
    named = re.findall(r"`(\w+)`", table)
    assert sorted(named) == sorted(name for name in modules if not name.startswith("sketch_"))


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda document: document.name)
def test_every_link_into_this_repository_leads_somewhere(document):
    """The source package comes without the pictures, so there only the text is checked."""
    text = _text(document)
    links = re.findall(r"\]\(([^)\s]+)\)", text)
    if any((REPO / "docs").glob("*.webp")):
        links += re.findall(r'src(?:set)?="([^"]+)"', text)
    for link in links:
        base = next((base for base in ON_GITHUB if link.startswith(base)), None)
        if base is None and link.startswith("http"):
            continue
        path, _hash, anchor = link.removeprefix(base or "").partition("#")
        target = (REPO if base else document.parent) / path if path else document
        assert target.is_file(), link
        assert not anchor or anchor in _anchors(target), link
        only_here = base is None and path != ""
        assert not (only_here and document.name == "README.md"), f"PyPI can't follow {link}"


def test_the_skill_keeps_to_the_limits_of_its_format():
    """They are in the specification at agentskills.io."""
    _start, head, page = SKILL.read_text(encoding="utf-8").split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in head.splitlines())
    assert fields["name"] == SKILL.parent.name
    assert 0 < len(fields["description"]) <= 1024
    assert 0 < len(fields["compatibility"]) <= 500
    assert len(page.splitlines()) < 500


def test_the_skill_names_commands_and_options_that_exist():
    page = SKILL.read_text(encoding="utf-8")
    commands = get_command(app).commands
    lines = re.findall(r"^kt [^\n#|>]+|`kt [^`|>]+", page, re.MULTILINE)
    assert len(lines) > 6
    for line in lines:
        _kt, command, *words = line.strip("`").split()
        options = {option for parameter in commands[command].params for option in parameter.opts}
        assert {word for word in words if word.startswith("--")} <= options, line
    assert "--name" in page and "--name" in {o for p in commands["seal"].params for o in p.opts}


def test_kt_reads_the_note_in_the_skill(tmp_path):
    [note] = re.findall(r"```json\n(.*?)```", SKILL.read_text(encoding="utf-8"), re.DOTALL)
    (tmp_path / "datasheets").mkdir()
    (tmp_path / "datasheets/OPA320AIDBVR.json").write_text(note, encoding="utf-8")
    found, problems = read_datasheets(tmp_path, parts={"OPA320AIDBVR"})
    assert problems == [] and found["opa320aidbvr"].pins == json.loads(note)["pins"]


def _scripts():
    """The scripts of the guide in order: the check itself, then KiCad's footprints."""
    guide = (REPO / "docs/ci.md").read_text(encoding="utf-8")
    found = re.findall(r"^ +run: \|\n(.*?)^```", guide, re.DOTALL | re.MULTILINE)
    return [textwrap.dedent(script) for script in found]


@pytest.fixture
def check(tmp_path):
    """Run the workflow's script on a copy of the sample, in a repository's folder."""
    if os.name == "nt" or shutil.which("jq") is None or shutil.which("bash") is None:
        pytest.skip("the workflow needs bash and jq")
    [script, _footprints] = _scripts()
    shutil.copytree(REPO / "examples/borrowed-parts", tmp_path / "hardware")
    tools = tmp_path / "bin"
    tools.mkdir()
    program = "from kicad_terrarium.cli import app; app()"
    (tools / "kt").write_text(f'#!/bin/sh\nexec "{sys.executable}" -c "{program}" "$@"\n')
    (tools / "kt").chmod(0o755)

    def run(project: str, folder: str = ".", options: str = "") -> subprocess.CompletedProcess[str]:
        path = f"{tools}{os.pathsep}{os.environ['PATH']}"
        command = script.replace('kt verify "$PROJECT"', f'kt verify "$PROJECT" {options}')
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", command],
            cwd=tmp_path / folder,
            env={**os.environ, "PATH": path, "PROJECT": project},
            capture_output=True,
            text=True,
            check=False,
        )

    return run


def test_the_workflow_puts_each_problem_on_its_file(check):
    result = check("hardware/project/board.kicad_sch")
    assert result.returncode == 1 and not result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("::error file=hardware/project/sym-lib-table::Parts: ")
    assert lines[1].startswith("::error file=hardware/project/fp-lib-table::Parts: ")


def test_the_workflow_works_for_a_project_at_the_top_of_a_repository(check):
    result = check("board.kicad_sch", folder="hardware/project")
    assert result.stdout.startswith("::error file=sym-lib-table::Parts: ")


def test_the_workflow_passes_a_sealed_project(check, tmp_path):
    kt = tmp_path / "bin/kt"
    project = tmp_path / "hardware/project"
    subprocess.run([kt, "seal", project], check=True, capture_output=True)
    for options in ("", "--level sealed"):
        result = check("hardware/project/board.kicad_sch", options=options)
        assert (result.returncode, result.stderr) == (0, "")
        assert result.stdout == "every used library travels or comes with KiCad\n"


def test_the_level_in_the_workflow_makes_a_difference(check, workspace):
    workspace.sheet("Device:R")
    assert check(str(workspace.root)).returncode == 0
    assert check(str(workspace.root), options="--level sealed").returncode == 1


def test_the_workflow_says_when_it_could_not_check(check):
    result = check("hardware/missing.kicad_sch")
    assert result.returncode == 2
    assert result.stdout.startswith("::error::")


def test_the_step_for_kicads_footprints_puts_them_where_kt_looks(workspace, monkeypatch, tmp_path):
    if os.name == "nt" or shutil.which("bash") is None:
        pytest.skip("the workflow needs bash")
    [_check, footprints] = _scripts()
    name = "R_0603_1608Metric"
    release = tmp_path / "kicad-footprints-10.0.9"
    workspace.footprint(release / "Resistor_SMD.pretty", name, '(pad "1" smd)')
    with tarfile.open(tmp_path / "release.tar.gz", "w:gz") as archive:
        archive.add(release, release.name)
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "curl").write_text(f'#!/bin/sh\ncat "{tmp_path}/release.tar.gz"\n')
    (tools / "curl").chmod(0o755)
    workspace.sheet("Device:R", footprint=f"Resistor_SMD:{name}")
    assert [i.code for i in audit_project(workspace.root).findings] == ["unchecked-footprints"]

    settings = tmp_path / "github-env"
    path = f"{tools}{os.pathsep}{os.environ['PATH']}"
    places = {"RUNNER_TEMP": str(tmp_path / "runner"), "GITHUB_ENV": str(settings)}
    subprocess.run(
        ["bash", "-ec", footprints], env={**os.environ, "PATH": path, **places}, check=True
    )
    [(variable, folder)] = [line.split("=") for line in settings.read_text().splitlines()]
    monkeypatch.setenv(variable, folder)
    assert audit_project(workspace.root).findings == []


@pytest.mark.parametrize(
    "document, words",
    [
        ("pyproject.toml", f'\nversion = "{__version__}"\n'),
        ("docs/ci.md", f"pip install kicad-terrarium=={__version__}\n"),
        (".github/ISSUE_TEMPLATE/problem.yml", f" kicad-terrarium {__version__}, KiCad "),
    ],
)
def test_every_place_names_this_version(document, words):
    assert words in (REPO / document).read_text(encoding="utf-8")


def test_the_changelog_begins_with_this_version():
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    newest = re.search(r"^## (.+) — ", changelog, re.MULTILINE)
    assert newest and newest[1] == __version__.replace("b", " beta ")

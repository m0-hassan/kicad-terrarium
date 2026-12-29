import getpass
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kicad_terrarium.core import io, locks
from kicad_terrarium.core.io import MutationError, OperationPlan
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_seal


def test_operation_plan_writes_atomically_and_keeps_unique_backups(tmp_path):
    target = tmp_path / "project" / "file.txt"
    target.parent.mkdir()
    target.write_text("before")
    target.chmod(0o640)
    mode = target.stat().st_mode
    plan = OperationPlan(tmp_path / "project")
    plan.write(target, "after", "update")
    assert plan.apply() == [target.resolve()]
    assert target.read_text() == "after"
    assert target.stat().st_mode == mode
    assert target.with_name("file.txt.bak").read_text() == "before"

    second = OperationPlan(tmp_path / "project")
    second.write(target, "again", "update again")
    second.apply()
    assert target.with_name("file.txt.1.bak").read_text() == "after"


def test_operation_plan_detects_a_stale_file(tmp_path):
    target = tmp_path / "project" / "file.txt"
    target.parent.mkdir()
    target.write_text("planned")
    plan = OperationPlan(target.parent)
    plan.write(target, "new", "update")
    target.write_text("changed elsewhere")
    with pytest.raises(MutationError, match="changed while"):
        plan.apply()
    assert target.read_text() == "changed elsewhere"


def test_operation_plan_rejects_path_escape(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    plan = OperationPlan(root)
    with pytest.raises(MutationError, match="outside"):
        plan.write(tmp_path / "outside.txt", "x", "escape")


def test_operation_plan_detects_an_ancestor_replaced_by_a_symlink(tmp_path):
    root = tmp_path / "project"
    library = root / "library"
    library.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = library / "part.kicad_sym"
    plan = OperationPlan(root)
    plan.write(target, "x", "write part")
    library.rename(root / "original-library")
    library.symlink_to(outside, target_is_directory=True)

    with pytest.raises(MutationError, match="escaped"):
        plan.apply()
    assert not (outside / target.name).exists()


def test_operation_plan_rejects_a_directory_destination(tmp_path):
    root = tmp_path / "project"
    target = root / "library.kicad_sym"
    target.mkdir(parents=True)
    plan = OperationPlan(root)
    with pytest.raises(MutationError, match="not a regular file"):
        plan.write(target, "x", "replace directory")


def test_operation_plan_creates_an_explicit_directory(tmp_path):
    directory = tmp_path / "nested/vault"
    plan = OperationPlan(tmp_path)
    plan.mkdir(directory, "create vault")
    assert plan.apply() == [directory.resolve()]
    assert directory.is_dir()


def test_operation_plan_respects_kicad_lock(tmp_path):
    root = tmp_path / "project.kicad_sch"
    root.write_text("x")
    lock = tmp_path / "~project.kicad_sch.lck"
    lock.write_text("locked")
    plan = OperationPlan(tmp_path, protected_projects=(root,))
    plan.write(tmp_path / "library.kicad_sym", "x", "write")
    with pytest.raises(MutationError, match="open"):
        plan.apply()


@pytest.mark.parametrize(
    ("programs", "weeks", "ours", "goes_on"),
    [
        ("/usr/libexec/dock\nkicad-cli\nkicad-terrarium", 0, True, True),
        ("/usr/libexec/dock", 0, False, False),
        ("/usr/libexec/dock", 2, False, True),
        ("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad", 2, True, False),
        ('"System","4"\n"pcbnew.exe","812"', 2, True, False),
        (None, 2, True, False),
    ],
)
def test_a_lock_that_kicad_left_behind_stops_nothing(
    tmp_path, monkeypatch, programs, weeks, ours, goes_on
):
    """KiCad itself goes on after a crash if the lock is its user's and no other KiCad runs."""

    def listed(*_arguments, **_options):
        if programs is None:
            raise FileNotFoundError
        return subprocess.CompletedProcess([], 0, programs)

    monkeypatch.setattr(locks.subprocess, "run", listed)
    monkeypatch.setattr(locks.platform, "release", lambda: "24.5.0")
    lock = tmp_path / "~board.kicad_sch.lck"
    owner = {"username": getpass.getuser(), "hostname": socket.gethostname() if ours else "lab"}
    lock.write_text(json.dumps(owner))
    then = time.time() - weeks * 7 * 24 * 3600 - 60
    os.utime(lock, (then, then))
    plan = OperationPlan(tmp_path)
    plan.write(tmp_path / "board.kicad_sch", "new", "write")
    if goes_on:
        assert plan.apply() and lock.is_file()
    else:
        with pytest.raises(MutationError, match="KiCad appears to have board.kicad_sch open"):
            plan.apply()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs Git")
@pytest.mark.parametrize(
    "place",
    ["here", "submodule", "not added", "opened since", "opened since, as Git knows", "new branch"],
)
def test_a_lock_that_somebody_committed_stops_nothing(tmp_path, monkeypatch, place):
    """In a fresh clone it looks new, although nobody has the project open.

    ``git status`` takes the time of a lock that says the same as the committed one, so that alone
    is no sign that Git has written it. A new branch is in Git's log, but writes no files.
    """
    none = subprocess.CompletedProcess([], 0, "/usr/libexec/dock")
    real = subprocess.run
    monkeypatch.setattr(locks.platform, "release", lambda: "24.5.0")
    monkeypatch.setattr(
        locks.subprocess, "run", lambda run, **more: real(run, **more) if run[0] == "git" else none
    )
    first, clone = tmp_path / "first", tmp_path / "clone"
    (first / "with space").mkdir(parents=True)
    (first / "with space/a").write_text("")
    name = "with space/~board.kicad_sch.lck"
    (first / name).write_text('{"username": "somebody", "hostname": "lab"}')

    def git(folder, *words):
        who = ("-c", "user.name=somebody", "-c", "user.email=")
        subprocess.run(["git", *who, *words], cwd=folder, check=True, capture_output=True)

    git(first, "init")
    git(first, "add", "with space/a" if place == "not added" else ".")
    git(first, "commit", "-m", "x")
    apart = [f"--separate-git-dir={tmp_path / 'apart'}"] if place == "submodule" else []
    git(tmp_path, "clone", *apart, "first", "clone")
    project, lock = clone / "with space", clone / name
    if place == "not added":
        lock.write_text((first / name).read_text())
    if place.startswith("opened since"):
        os.utime(lock, (time.time() + 60, time.time() + 60))
    if place == "new branch":
        git(clone, "checkout", "-b", "new")
        os.utime(lock, (time.time() + 2, time.time() + 2))
        git(clone, "status")
        log = clone / ".git/logs/HEAD"
        log.write_text("".join(log.read_text().splitlines(keepends=True)[1:]))
    if place.endswith("as Git knows"):
        git(clone, "status")
        git(clone, "commit", "--allow-empty", "-m", "y")
    plan = OperationPlan(project)
    plan.write(project / "board.kicad_sch", "new", "write")
    if place in ("here", "submodule"):
        assert plan.apply()
    else:
        with pytest.raises(MutationError, match="KiCad appears to have board.kicad_sch open"):
            plan.apply()


def test_operation_plan_respects_a_symbol_library_lock(tmp_path):
    target = tmp_path / "vault.kicad_sym"
    target.write_text("old")
    (tmp_path / "~vault.kicad_sym.lck").write_text("locked")
    plan = OperationPlan(tmp_path)
    plan.write(target, "new", "update vault")
    with pytest.raises(MutationError, match="open"):
        plan.apply()


def test_operation_plan_rolls_back_a_partial_commit(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    first, second = root / "a", root / "b"
    first.write_text("a0")
    second.write_text("b0")
    plan = OperationPlan(root)
    plan.write(first, "a1", "first")
    plan.write(second, "b1", "second")

    def fail_sync(_path: Path) -> None:
        raise OSError("simulated disk failure")

    monkeypatch.setattr(OperationPlan, "_sync_directory", staticmethod(fail_sync))
    with pytest.raises(MutationError, match="rolled back"):
        plan.apply()
    assert first.read_text() == "a0"
    assert second.read_text() == "b0"


def test_operation_plan_rolls_back_a_created_directory(tmp_path, monkeypatch):
    directory = tmp_path / "vault"
    target = tmp_path / "config.json"
    target.write_text("before")
    plan = OperationPlan(tmp_path)
    plan.mkdir(directory, "create vault")
    plan.write(target, "after", "write config")

    def fail_replace(_source: Path, _destination: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("kicad_terrarium.core.io.os.replace", fail_replace)
    with pytest.raises(MutationError, match="rolled back"):
        plan.apply()
    assert not directory.exists()
    assert target.read_text() == "before"


def _files(root: Path) -> dict[str, str]:
    """Every regular file below ``root`` with its text; links show their target."""
    return {
        str(path.relative_to(root)): (
            f"-> {path.readlink()}" if path.is_symlink() else path.read_text()
        )
        for path in sorted(root.rglob("*"))
        if path.is_symlink() or path.is_file()
    }


def _two_writes(root: Path) -> OperationPlan:
    root.mkdir()
    (root / "a").write_text("a0")
    (root / "b").write_text("b0")
    plan = OperationPlan(root)
    plan.write(root / "a", "a1", "first")
    plan.write(root / "b", "b1", "second")
    return plan


@pytest.mark.parametrize("operation", ["write", "delete"])
@pytest.mark.parametrize("linked", ["file", "folder"])
def test_operation_plan_never_follows_a_link_inside_its_root(tmp_path, operation, linked):
    root = tmp_path / "project"
    original = root / "original"
    original.mkdir(parents=True)
    (original / "part").write_text("keep me")
    if linked == "file":
        (root / "managed").mkdir()
        (root / "managed/part").symlink_to("../original/part")
    else:
        (root / "managed").symlink_to("original")
    before = _files(root)

    plan = OperationPlan(root)
    with pytest.raises(MutationError, match="is a link to"):
        if operation == "write":
            plan.write(root / "managed/part", "new", "write")
        else:
            plan.delete(root / "managed/part", "delete")

    assert plan.apply() == []
    assert _files(root) == before


def test_operation_plan_accepts_a_project_reached_through_a_link(tmp_path):
    (tmp_path / "real").mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to("real")
    plan = OperationPlan(alias)
    plan.write(alias / "file", "x", "write")
    plan.apply()
    assert (tmp_path / "real/file").read_text() == "x"


def test_operation_plan_rejects_paths_that_differ_only_in_case(tmp_path):
    plan = OperationPlan(tmp_path)
    plan.write(tmp_path / "Parts.kicad_sym", "x", "first")
    with pytest.raises(MutationError, match="upper and lower case|the same path twice"):
        plan.write(tmp_path / "parts.kicad_sym", "y", "second")


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit, OSError])
@pytest.mark.parametrize("where", ["after the first file", "between backups and files"])
def test_a_stopped_operation_leaves_no_trace(tmp_path, monkeypatch, stop, where):
    root = tmp_path / "project"
    plan = _two_writes(root)
    plan.write(root / "new/folder/c", "c1", "third")
    before = _files(root)

    def interrupted(*_args: object) -> None:
        raise stop("stopped")

    if where == "after the first file":
        monkeypatch.setattr(OperationPlan, "_sync_directory", staticmethod(interrupted))
    else:
        monkeypatch.setattr("kicad_terrarium.core.io.os.replace", interrupted)

    with pytest.raises(MutationError if stop is OSError else stop):
        plan.apply()

    assert _files(root) == before
    assert not (root / "new").exists()


@pytest.mark.parametrize("mode", [0o644, 0o444])
def test_a_failed_replace_leaves_no_temporary_file(tmp_path, monkeypatch, mode):
    """The copies are as read-only as the original, and Windows protects them then."""
    root = tmp_path / "project"
    plan = _two_writes(root)
    before = _files(root)
    for name in before:
        (root / name).chmod(mode)
    real_replace = os.replace
    calls: list[Path] = []

    def fail_second(source: Path, destination: Path) -> None:
        calls.append(destination)
        if len(calls) == 2:
            raise OSError("simulated")
        real_replace(source, destination)

    monkeypatch.setattr("kicad_terrarium.core.io.os.replace", fail_second)
    with pytest.raises(MutationError, match="rolled back"):
        plan.apply()
    assert _files(root) == before


@pytest.mark.parametrize(("refusals", "works"), [(2, True), (3, False)])
def test_a_file_that_another_program_has_open_is_tried_again(
    tmp_path, monkeypatch, refusals, works
):
    """Windows doesn't replace such a file. A virus scanner is through with it in a moment."""
    root = tmp_path / "project"
    plan = _two_writes(root)
    real_replace, tries = os.replace, []

    def refuse(source: Path, destination: Path) -> None:
        tries.append(destination)
        if len(tries) <= refusals:
            raise PermissionError("in use")
        real_replace(source, destination)

    monkeypatch.setattr("kicad_terrarium.core.io.os.replace", refuse)
    monkeypatch.setattr("kicad_terrarium.core.io._PAUSES", (0, 0))
    if works:
        plan.apply()
        assert _files(root) == {"a": "a1", "a.bak": "a0", "b": "b1", "b.bak": "b0"}
    else:
        with pytest.raises(MutationError, match="rolled back: in use"):
            plan.apply()
        assert _files(root) == {"a": "a0", "b": "b0"}


def test_a_file_that_another_kt_is_just_replacing_is_read_again(tmp_path, monkeypatch):
    """Windows doesn't let anybody open it in that moment."""
    file, tries = tmp_path / "a", []
    file.write_text("a0")
    real_read = Path.read_bytes

    def refuse(path: Path) -> bytes:
        tries.append(path)
        if len(tries) <= 2:
            raise PermissionError("in use")
        return real_read(path)

    monkeypatch.setattr(Path, "read_bytes", refuse)
    monkeypatch.setattr("kicad_terrarium.core.io._PAUSES", (0, 0))
    assert io.read_bytes_if_exists(file) == b"a0"


def test_rollback_keeps_a_newer_edit_and_says_where_the_old_version_is(tmp_path, monkeypatch):
    root = tmp_path / "project"
    plan = _two_writes(root)

    def someone_else_writes(_path: Path) -> None:
        (root / "a").write_text("later edit")
        (root / "b").write_text("b changed")

    monkeypatch.setattr(OperationPlan, "_sync_directory", staticmethod(someone_else_writes))
    with pytest.raises(MutationError, match=r"kt left it alone; .* is in a\.bak"):
        plan.apply()

    assert _files(root) == {"a": "later edit", "a.bak": "a0", "b": "b changed"}


@pytest.mark.parametrize("change", ["edited", "deleted", "created", "listed"])
def test_a_plan_expires_when_a_file_it_read_changes(tmp_path, change):
    root = tmp_path / "project"
    root.mkdir()
    schematic, table = root / "board.kicad_sch", root / "sym-lib-table"
    schematic.write_text("uses R")
    plan = OperationPlan(root)
    assert plan.read_text(schematic) == "uses R"
    plan.guard(table)
    assert plan.list_folder(root, "*.kicad_mod") == []
    plan.write(root / "library.kicad_sym", "only R", "prune")

    if change == "edited":
        schematic.write_text("uses X")
    elif change == "deleted":
        schematic.unlink()
    elif change == "created":
        table.write_text("(sym_lib_table)")
    else:
        (root / "New.kicad_mod").write_text("(footprint)")

    with pytest.raises(MutationError, match="run the command again"):
        plan.apply()
    assert not (root / "library.kicad_sym").exists()


def test_a_plan_with_nothing_to_do_still_notices_a_changed_input(tmp_path):
    source = tmp_path / "input"
    source.write_text("before")
    plan = OperationPlan(tmp_path)
    plan.read_text(source)
    source.write_text("after")
    with pytest.raises(MutationError, match="changed while"):
        plan.apply()


def test_a_plan_with_nothing_to_do_ignores_kicad_locks(tmp_path):
    root = tmp_path / "board.kicad_sch"
    root.write_text("x")
    (tmp_path / "~board.kicad_sch.lck").write_text("locked")
    plan = OperationPlan(tmp_path, protected_projects=(root,))
    plan.write(root, "x", "already right")
    assert plan.apply() == []


HOLD_THE_LOCK = """
import sys, time
from pathlib import Path
from kicad_terrarium.core.io import _locked
with _locked([Path(sys.argv[1])]):
    print("locked", flush=True)
    time.sleep(60)
"""

SEAL_TOGETHER = """
import sys
from pathlib import Path
from kicad_terrarium.core import io
from kicad_terrarium.core.workflows import plan_seal
if sys.argv[2] == "without locks":
    io._lock_folder = lambda folder: None
plan = plan_seal(Path(sys.argv[1])).plan
print("planned", flush=True)
sys.stdin.readline()
try:
    plan.apply()
except io.MutationError as error:
    print(error)
else:
    print("sealed")
"""


def _start(script: str, *arguments: object) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", script, *map(str, arguments)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


@pytest.mark.skipif(os.name == "nt", reason="Windows can't lock a folder")
def test_only_one_kt_at_a_time_changes_a_folder(tmp_path):
    root = tmp_path / "project"
    plan = _two_writes(root)
    before = _files(root)
    with _start(HOLD_THE_LOCK, root) as other:
        assert other.stdout.readline() == "locked\n"
        with pytest.raises(MutationError, match="another kt is changing .*project right now"):
            plan.apply()
        assert _files(root) == before
        other.kill()
    plan.apply()
    assert _files(root) == {"a": "a1", "a.bak": "a0", "b": "b1", "b.bak": "b0"}


@pytest.mark.skipif(os.name == "nt", reason="Windows can't lock a folder")
def test_the_temporary_files_of_a_killed_kt_are_removed_by_the_next(tmp_path):
    root = tmp_path / "project"
    plan = _two_writes(root)
    left = root / ".a.0123abcd.tmp"
    others = [root / ".a.tmp", root / ".a.0123.tmp", root / "a.0123abcd.tmp", tmp_path / left.name]
    for path in (left, *others):
        path.write_text("text")
    plan.apply()
    assert [path.exists() for path in (left, *others)] == [False, True, True, True, True]


@pytest.mark.skipif(not hasattr(os, "chflags"), reason="only a Mac locks a file this way")
def test_undoing_a_write_leaves_no_backup_of_a_file_locked_in_the_finder(tmp_path):
    root = tmp_path / "project"
    plan = _two_writes(root)
    before = _files(root)
    os.chflags(root / "b", stat.UF_IMMUTABLE)
    try:
        with pytest.raises(MutationError):
            plan.apply()
        assert _files(root) == before
    finally:
        os.chflags(root / "b", 0)


@pytest.mark.parametrize("missing", ["module", "folder lock"])
def test_a_plan_works_where_folders_cannot_be_locked(tmp_path, monkeypatch, missing):
    def refused(*_args: object) -> None:
        raise OSError("not supported")

    if missing == "module":
        monkeypatch.delattr(io, "fcntl", raising=False)
        monkeypatch.setattr("kicad_terrarium.core.io.os.open", refused)
    elif hasattr(io, "fcntl"):
        monkeypatch.setattr(io.fcntl, "flock", refused)
    root = tmp_path / "project"
    plan = _two_writes(root)
    maybe_in_use = ".a.0123abcd.tmp"
    (root / maybe_in_use).write_text("")
    plan.apply()
    assert _files(root) == {"a": "a1", "a.bak": "a0", "b": "b1", "b.bak": "b0", maybe_in_use: ""}


def test_folders_that_are_the_same_are_locked_once(tmp_path):
    plan = OperationPlan(tmp_path, tmp_path / "not/there/yet", tmp_path)
    plan.write(tmp_path / "a", "a1", "write")
    plan.apply()
    assert (tmp_path / "a").read_text() == "a1"


@pytest.mark.parametrize("locks", ["with locks", "without locks"])
def test_two_seals_at_the_same_moment_leave_a_whole_project(workspace, locks):
    source = workspace.library(workspace.machine / "Mine.kicad_sym", "A", "B")
    workspace.table(("Mine", source, ""), where="machine")
    workspace.sheet("Mine:A", "Mine:B")
    before = workspace.snapshot()
    both = [_start(SEAL_TOGETHER, workspace.root, locks) for _ in range(2)]
    assert [run.stdout.readline() for run in both] == ["planned\n"] * 2
    for run in both:
        run.stdin.write("\n")
        run.stdin.flush()
    said = [run.communicate()[0].strip() for run in both]

    assert "sealed" in said
    assert all(x == "sealed" or "run the command again" in x for x in said), said
    assert verify_project(workspace.root).ok
    assert plan_seal(workspace.root).plan.changes == []
    after = workspace.snapshot()
    copies = [data for name, data in after.items() if name.startswith("board.kicad_sch.")]
    assert copies and set(copies) == {before["board.kicad_sch"]}
    assert not [name for name in after if name.endswith(".tmp")]

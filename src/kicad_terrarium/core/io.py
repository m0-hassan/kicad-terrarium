"""Transactional, containment-checked filesystem changes.

Commands build one plan first. Applying it keeps other kt processes out, checks that
no input has changed since kt read it, stages every write beside its destination, makes
backups, and puts everything back if a later step fails or the user presses Ctrl-C.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import signal
import stat
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import Literal, TypeVar

from kicad_terrarium.core.locks import is_left_behind, lock_of

with suppress(ImportError):
    import fcntl


class MutationError(RuntimeError):
    """A mutation was unsafe or could not be completed atomically."""


ChangeKind = Literal["write", "delete", "mkdir"]
_STAGED_NAME = re.compile(r"\..+\.[0-9a-f]{8}\.tmp")
_PAUSES = (0.01, 0.02, 0.05, 0.1, 0.2, 0.4) if os.name == "nt" else ()
_Result = TypeVar("_Result")


def home_path(value: str | Path) -> Path:
    """A path with ``~`` filled in; ``ValueError`` when there is no such user."""
    try:
        return Path(value).expanduser()
    except RuntimeError as error:
        raise ValueError(f"there is no home folder for {value}") from error


def content_digest(data: bytes | None) -> str | None:
    """A file's fingerprint, or None when there is no such file."""
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _when_free(action: Callable[[], _Result]) -> _Result:
    """Read, replace or delete a file. Windows can refuse that while another program has it open.

    A virus scanner, OneDrive or another kt only does for a moment, so it's worth another try.
    """
    for pause in _PAUSES:
        try:
            return action()
        except PermissionError:
            time.sleep(pause)
    return action()


def read_bytes_if_exists(path: Path) -> bytes | None:
    return _when_free(path.read_bytes) if path.is_file() else None


def _decoded(data: bytes, path: Path) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise UnicodeError(f"{path} isn't UTF-8 text; open it once in KiCad and save it") from error


def read_utf8(path: Path) -> str:
    """Decode UTF-8 without universal-newline normalization."""
    return _decoded(path.read_bytes(), path)


def linked_part(path: Path, root: Path) -> Path | None:
    """The first link on the way from ``root`` down to ``path``, or None.

    ``root`` must already be resolved. Links at or above it are fine, because a
    whole project may be reached through one. A link below it could carry a write
    into a library that kt was not asked to change.
    """
    absolute = path.absolute()
    inside = False
    for step in (*reversed(absolute.parents), absolute):
        if inside:
            if step.is_symlink():
                return step
        elif step.resolve() == root:
            inside = True
    return None


def refuse_link(path: Path, root: Path) -> None:
    """Raise when reaching ``path`` from ``root`` would follow a link."""
    link = linked_part(path, root)
    if link is not None:
        raise MutationError(
            f"{link} is a link to {link.resolve()}; kt doesn't change files through links"
        )


@dataclass(frozen=True)
class PlannedChange:
    kind: ChangeKind
    path: Path
    content: bytes | None
    expected_digest: str | None
    description: str

    def matches_expected(self) -> bool:
        """Whether the destination is still as it was when the change was planned."""
        if self.kind == "mkdir" or self.expected_digest is None:
            return not self.path.exists()
        return content_digest(read_bytes_if_exists(self.path)) == self.expected_digest

    def is_done(self) -> bool:
        """Whether another kt has done the same thing in the meantime."""
        if self.kind == "mkdir":
            return self.path.is_dir()
        return read_bytes_if_exists(self.path) == self.content

    @property
    def turn(self) -> int:
        """When the change is made, so that the next run can finish one that was cut off.

        A library comes before the table that names it, and both come before the sheets
        and the board that use it. What is no longer needed goes last.
        """
        if self.kind == "delete":
            return 3
        if self.path.suffix in {".kicad_sch", ".kicad_pcb"}:
            return 2
        return int(self.path.name.endswith("-lib-table"))


@contextmanager
def _signals_held(*names: str) -> Iterator[None]:
    """Deliver these signals after the block, so they can't stop it halfway."""
    if not hasattr(signal, "pthread_sigmask"):
        yield
        return
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {getattr(signal, name) for name in names})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def _lock_folder(folder: Path) -> int | None:
    """Keep other kt processes out of a folder until the returned descriptor is closed.

    The lock is on the folder itself, so it leaves no file behind and ends with the
    process. None means that there is no such lock here: Windows doesn't have one, and
    neither do some network drives.
    """
    try:
        descriptor = os.open(folder, os.O_RDONLY)
    except OSError:
        return None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        os.close(descriptor)
        raise MutationError(
            f"another kt is changing {folder} right now; run the command again when it is done"
        ) from error
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


@contextmanager
def _locked(folders: Iterable[Path]) -> Iterator[bool]:
    """Hold the lock of each folder, or of the nearest one above it that exists.

    The value says whether every lock is there, so that no other kt can be at work.
    """
    places: dict[tuple[int, int], Path] = {}
    for folder in folders:
        while not folder.exists():
            folder = folder.parent
        found = folder.stat()
        places[found.st_dev, found.st_ino] = folder
    held: list[int | None] = []
    try:
        for folder in places.values():
            held.append(_lock_folder(folder))
        yield None not in held
    finally:
        for descriptor in held:
            if descriptor is not None:
                os.close(descriptor)


def _remove(file: Path) -> None:
    """Delete a file that kt made. It may have been made read-only, which Windows protects."""
    with suppress(OSError):
        file.chmod(0o600)
        file.unlink()


class _Attempt:
    """One try at applying a plan, with enough memory to undo it.

    Every file and folder is remembered before it is created or replaced. An
    interrupt between the two steps can then never leave something untracked.
    """

    def __init__(self, changes: list[PlannedChange]) -> None:
        self.changes = changes
        self.originals = {change.path: read_bytes_if_exists(change.path) for change in changes}
        self.modes = {
            change.path: stat.S_IMODE(change.path.stat().st_mode)
            for change in changes
            if change.path.is_file()
        }
        self.staged: dict[Path, Path] = {}
        self.temporary: list[Path] = []
        self.backups: dict[Path, Path] = {}
        self.folders: list[Path] = []
        self.started: list[PlannedChange] = []

    def _make_folder(self, folder: Path) -> None:
        missing: list[Path] = []
        while not folder.exists():
            missing.append(folder)
            folder = folder.parent
        for path in reversed(missing):
            self.folders.append(path)
            path.mkdir(exist_ok=True)

    def _write_beside(self, path: Path, content: bytes) -> Path:
        self._make_folder(path.parent)
        staged = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        self.temporary.append(staged)
        with staged.open("xb") as handle:
            staged.chmod(self.modes.get(path, 0o644))
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        return staged

    def stage(self) -> None:
        for change in self.changes:
            if change.kind != "write":
                continue
            if change.content is None:
                raise MutationError(f"write has no staged content: {change.path}")
            self.staged[change.path] = self._write_beside(change.path, change.content)

    def _back_up(self, path: Path, content: bytes) -> None:
        """Save a file under the first free name, which no other process can take as well."""
        for number in count():
            backup = path.with_name(f"{path.name}.{number}.bak" if number else f"{path.name}.bak")
            with suppress(FileExistsError), _signals_held("SIGINT"), backup.open("xb") as handle:
                self.backups[path] = backup
                handle.write(content)
                break
        shutil.copymode(path, backup)
        saved = path.stat()
        os.utime(backup, ns=(saved.st_atime_ns, saved.st_mtime_ns))

    def back_up(self) -> None:
        for path, content in self.originals.items():
            if content is not None:
                self._back_up(path, content)

    def commit(self, change: PlannedChange) -> None:
        self.started.append(change)
        if change.kind == "write":
            _when_free(lambda: os.replace(self.staged[change.path], change.path))
        elif change.kind == "delete":
            _when_free(lambda: change.path.unlink(missing_ok=True))
        else:
            self._make_folder(change.path)

    def _restore(self, change: PlannedChange) -> None:
        """Put one file back, unless something else has written to it since."""
        original = self.originals[change.path]
        current = read_bytes_if_exists(change.path)
        if change.kind == "mkdir" or current == original:
            return
        if current != change.content:
            backup = self.backups.get(change.path)
            saved = f"; the version from before is in {backup.name}" if backup else ""
            raise MutationError(f"another program changed it, so kt left it alone{saved}")
        if original is None:
            _when_free(change.path.unlink)
        else:
            staged = self._write_beside(change.path, original)
            _when_free(lambda: os.replace(staged, change.path))

    def undo(self) -> list[str]:
        """Restore every file this attempt touched; report the ones it could not."""
        problems: list[str] = []
        for change in reversed(self.started):
            try:
                self._restore(change)
            except Exception as error:
                problems.append(f"{change.path}: {error}")
                self.backups.pop(change.path, None)
        for backup in self.backups.values():
            _remove(backup)
        self.clean_up()
        for folder in reversed(self.folders):
            with suppress(OSError):
                folder.rmdir()
        return problems

    def clean_up(self) -> None:
        for path in self.temporary:
            _remove(path)


class OperationPlan:
    """A batch of file/directory changes constrained to explicit roots."""

    def __init__(
        self,
        *allowed_roots: Path,
        protected_projects: tuple[Path, ...] = (),
    ) -> None:
        if not allowed_roots:
            raise ValueError("an operation plan needs at least one allowed root")
        self.allowed_roots = tuple(path.resolve() for path in allowed_roots)
        self.protected_projects = tuple(path.resolve() for path in protected_projects)
        self.changes: list[PlannedChange] = []
        self.inputs: dict[Path, str | None] = {}
        self.listings: dict[tuple[Path, str], tuple[str, ...]] = {}

    def protect(self, *files: Path) -> None:
        """Change nothing while KiCad has one of these files open."""
        self.protected_projects += tuple(path.resolve() for path in files)

    def expect(self, inputs: Mapping[Path, str | None]) -> None:
        """Depend on files that were read elsewhere, given their digests."""
        for path, digest in inputs.items():
            if self.inputs.setdefault(path.absolute(), digest) != digest:
                raise MutationError(self._stale_message(path))

    def guard(self, path: Path) -> None:
        """Depend on a file as it is now, or on it being absent."""
        self.expect({path: content_digest(read_bytes_if_exists(path))})

    def read_bytes(self, path: Path) -> bytes:
        """Read an input file and depend on its contents."""
        data = path.read_bytes()
        self.expect({path: content_digest(data)})
        return data

    def read_text(self, path: Path) -> str:
        """Like ``read_utf8``, and depend on the file's contents."""
        return _decoded(self.read_bytes(path), path)

    def list_folder(self, folder: Path, pattern: str) -> list[Path]:
        """List a folder's matching entries and depend on that list."""
        found = sorted(folder.glob(pattern))
        self.listings.setdefault((folder.absolute(), pattern), tuple(map(str, found)))
        return found

    def _contained_path(self, path: Path) -> Path:
        absolute = path.resolve()
        root = next((root for root in self.allowed_roots if absolute.is_relative_to(root)), None)
        if root is not None:
            refuse_link(path, root)
        else:
            for allowed in self.allowed_roots:
                refuse_link(path, allowed)
            raise MutationError(f"refusing to write outside the operation boundary: {path}")
        if absolute in self.allowed_roots:
            raise MutationError(f"refusing to replace an operation root: {path}")
        for change in self.changes:
            if change.path == absolute:
                raise MutationError(f"operation plans the same path twice: {path}")
            if str(change.path).casefold() == str(absolute).casefold():
                raise MutationError(
                    f"{change.path} and {absolute.name} differ only in upper and lower case; "
                    "most Mac and Windows disks can't hold both"
                )
        return absolute

    def _file_target(self, path: Path) -> Path:
        absolute = self._contained_path(path)
        if absolute.exists() and not absolute.is_file():
            raise MutationError(f"operation target is not a regular file: {path}")
        return absolute

    def write(self, path: Path, content: str | bytes, description: str) -> None:
        target = self._file_target(path)
        payload = content.encode("utf-8") if isinstance(content, str) else content
        before = read_bytes_if_exists(target)
        digest = content_digest(before)
        self.expect({target: digest})
        if before == payload:
            return
        self.changes.append(PlannedChange("write", target, payload, digest, description))

    def delete(self, path: Path, description: str) -> None:
        target = self._file_target(path)
        before = read_bytes_if_exists(target)
        if before is None:
            return
        digest = content_digest(before)
        self.expect({target: digest})
        self.changes.append(PlannedChange("delete", target, None, digest, description))

    def mkdir(self, path: Path, description: str) -> None:
        absolute = self._contained_path(path)
        if absolute.exists():
            if absolute.is_dir():
                return
            raise MutationError(f"directory target is an existing file: {path}")
        self.changes.append(PlannedChange("mkdir", absolute, None, None, description))

    def _assert_unlocked(self) -> None:
        candidates = {lock_of(change.path) for change in self.changes if change.kind != "mkdir"}
        for root in self.protected_projects:
            files = (root, root.with_suffix(".kicad_pro"), root.with_suffix(".kicad_sch"))
            candidates.update(map(lock_of, files))
        locks = (path for path in sorted(candidates) if path.exists())
        locked = next((path for path in locks if not is_left_behind(path)), None)
        if locked is not None:
            opened = locked.name.removeprefix("~").removesuffix(".lck")
            raise MutationError(
                f"KiCad appears to have {opened} open. Close it there and run the command again. "
                f"If it isn't open, something left {locked} behind, and you can delete that file"
            )

    @staticmethod
    def _stale_message(path: Path) -> str:
        return f"file changed while the operation was being planned: {path}; run the command again"

    def _assert_unchanged(self) -> None:
        for change in self.changes:
            if not change.matches_expected():
                raise MutationError(self._stale_message(change.path))
        for path, digest in self.inputs.items():
            if content_digest(read_bytes_if_exists(path)) != digest:
                raise MutationError(self._stale_message(path))
        for (folder, pattern), names in self.listings.items():
            if tuple(map(str, sorted(folder.glob(pattern)))) != names:
                raise MutationError(self._stale_message(folder))

    def _assert_contained(self) -> None:
        for change in self.changes:
            resolved = change.path.resolve()
            if resolved != change.path or not any(
                resolved.is_relative_to(root) for root in self.allowed_roots
            ):
                raise MutationError(f"operation path escaped its boundary: {change.path}")

    @staticmethod
    def _sync_directory(path: Path) -> None:
        try:
            descriptor = os.open(path, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def apply(self) -> list[Path]:
        """Apply the complete plan, or put every file back the way it was."""
        if not self.changes:
            self._assert_unchanged()
            return []
        with _locked(self.allowed_roots) as alone:
            if alone:
                self._remove_leftovers()
            self._carry_out()
        return [change.path for change in self.changes]

    def _remove_leftovers(self) -> None:
        """Delete the temporary files that a killed kt left beside the files of this plan."""
        folders = {path.parent for path in self.inputs} | {folder for folder, _ in self.listings}
        for folder in {folder.resolve() for folder in folders}:
            if any(folder.is_relative_to(root) for root in self.allowed_roots):
                for path in folder.glob(".*.tmp"):
                    if _STAGED_NAME.fullmatch(path.name):
                        with suppress(OSError):
                            path.unlink()

    def _carry_out(self) -> None:
        self._assert_contained()
        self._assert_unlocked()
        self._assert_unchanged()
        attempt = _Attempt(self.changes)
        try:
            with _signals_held("SIGTERM", "SIGHUP"):
                attempt.stage()
                attempt.back_up()
                self._assert_contained()
                self._assert_unlocked()
                self._assert_unchanged()
                for change in sorted(self.changes, key=lambda item: item.turn):
                    if change.matches_expected():
                        attempt.commit(change)
                        self._sync_directory(change.path.parent)
                    elif not change.is_done():
                        raise MutationError(f"file changed before commit: {change.path}")
        except BaseException as error:
            with _signals_held("SIGINT", "SIGTERM", "SIGHUP"):
                problems = attempt.undo()
            if problems:
                raise MutationError(
                    "the operation stopped and these files could not be put back: "
                    + "; ".join(problems)
                ) from error
            if isinstance(error, MutationError) or not isinstance(error, Exception):
                raise
            raise MutationError(f"operation failed and was rolled back: {error}") from error
        finally:
            attempt.clean_up()

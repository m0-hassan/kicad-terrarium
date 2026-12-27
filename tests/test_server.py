import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kicad_terrarium.cli import app
from kicad_terrarium.core.config import Config

mcp = pytest.importorskip("mcp")
server = pytest.importorskip("kicad_terrarium.server")

EXAMPLE = Path(__file__).parents[1] / "examples/borrowed-parts"


@pytest.fixture
def sample(tmp_path, monkeypatch):
    shutil.copytree(EXAMPLE, tmp_path / "sample")
    config = Config(vault=tmp_path / "sample/parts", project_roots=[tmp_path])
    monkeypatch.setattr(server, "load_config", lambda: config)
    return tmp_path / "sample/project"


def _files(folder):
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _call(name, target=None, mode="auto", **arguments):
    async def work():
        async with mcp.Client(target or server.build_server(), mode=mode) as client:
            return await client.call_tool(name, arguments)

    result = asyncio.run(work())
    text = "".join(block.text for block in result.content)
    return (text if result.is_error else result.structured_content), result.is_error


def test_every_tool_is_marked_read_only_and_describes_itself():
    async def work():
        async with mcp.Client(server.build_server()) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(work())
    assert {tool.name for tool in tools} == {
        "circuit",
        "verify",
        "prepare_audit",
        "audit",
        "scan",
        "list_projects",
        "list_symbols",
        "preview_seal",
        "preview_pluck",
        "preview_fit",
    }
    for tool in tools:
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is False
        assert tool.description and tool.title


def test_no_tool_changes_anything(sample):
    before = _files(sample.parent)
    project = str(sample)
    calls = [
        ("verify", {"project": project}),
        ("verify", {"project": project, "level": "portable"}),
        ("prepare_audit", {"project": project}),
        ("audit", {"project": project}),
        ("scan", {"project": project}),
        ("list_projects", {}),
        ("list_symbols", {}),
        ("preview_seal", {"project": project}),
        ("preview_pluck", {"symbol": "R", "project": project}),
        ("preview_fit", {"project": project}),
    ]
    for name, arguments in calls:
        data, failed = _call(name, **arguments)
        assert not failed, data
        assert data["format"] == 2
    assert _files(sample.parent) == before


@pytest.mark.parametrize(
    ("tool", "command", "ok"),
    [
        ("verify", ["verify"], False),
        ("audit", ["audit"], True),
        ("preview_seal", ["seal", "--dry-run"], True),
    ],
)
def test_a_tool_and_the_command_line_give_the_same_answer(sample, tool, command, ok):
    data, failed = _call(tool, project=str(sample))
    printed = CliRunner().invoke(app, [*command, str(sample), "--json"])
    assert not failed and data == json.loads(printed.stdout)
    assert data["ok"] is ok and data.get("level", "portable") == "portable"


def test_a_preview_names_the_changes(sample):
    data, _failed = _call("preview_seal", project=str(sample / "board.kicad_sch"))
    assert data["dry_run"] is True
    assert "library/terrarium/Parts.kicad_sym" in {item["path"] for item in data["changes"]}


@pytest.mark.parametrize(
    ("tool", "arguments", "reason"),
    [
        ("verify", {"project": "sample/project"}, "full path"),
        ("verify", {"project": "/no/such/folder"}, "no/such/folder"),
        ("preview_pluck", {"symbol": "Nothing"}, "was not found"),
        ("verify", {"project": "/tmp", "level": "loose"}, "sealed"),
    ],
)
def test_a_request_that_cannot_be_done_says_why(sample, tool, arguments, reason):
    text, failed = _call(tool, **{"project": str(sample), **arguments})
    assert failed and reason in text


def test_a_source_without_a_library_is_not_an_empty_answer(workspace):
    text, failed = _call("list_symbols", source=str(workspace.machine / "gone"))
    assert failed and "no readable symbol libraries found" in text


def test_a_check_with_too_many_problems_names_some_of_every_kind(sample, monkeypatch):
    """A pad without a pin must not get lost behind a hundred parts without a footprint."""
    complete, _failed = _call("verify", project=str(sample))
    assert complete["problems"] and "truncated" not in complete
    codes = ["one", "one", "two", "one", "three", "two"]
    levels = ["warning", "warning", "warning", "warning", "error", "warning"]
    problems = [
        {"code": code, "level": level, "message": str(index)}
        for index, (code, level) in enumerate(zip(codes, levels, strict=True))
    ]
    monkeypatch.setattr(server.report, "audit_data", lambda *_: {"problems": problems})
    for most, shown in ((6, "012345"), (4, "4021"), (3, "402")):
        monkeypatch.setattr(server, "MOST_PROBLEMS", most)
        data, _failed = _call("audit", project=str(sample))
        assert "".join(item["message"] for item in data["problems"]) == shown
        assert data.get("truncated", False) is (most < 6)
        assert data.get("problem_count", 6) == 6


def test_long_symbol_lists_are_cut_and_can_be_searched(tmp_path, workspace, monkeypatch):
    monkeypatch.setattr(server, "MOST_SYMBOLS", 3)
    library = workspace.library(tmp_path / "Big.kicad_sym", "A1", "A2", "B1", "B2")
    data, _failed = _call("list_symbols", source=str(library))
    assert data["truncated"] is True and len(data["libraries"][0]["symbols"]) == 3
    data, _failed = _call("list_symbols", source=str(library), search="b")
    assert data["truncated"] is False and data["libraries"][0]["symbols"] == ["B1", "B2"]


def test_a_symbol_list_that_is_full_reads_no_further(workspace, monkeypatch):
    monkeypatch.setattr(server, "MOST_SYMBOLS", 3)
    folder = workspace.machine / "many"
    workspace.library(folder / "A.kicad_sym", "A1", "A2", "A3")
    workspace.library(folder / "B.kicad_sym", "B1")
    (folder / "C.kicad_sym").write_text("unreadable")
    data, _failed = _call("list_symbols", source=str(folder))
    assert data["truncated"] is True and data["problems"] == []
    data, _failed = _call("list_symbols", source=str(folder), search="b")
    assert data["truncated"] is False and len(data["problems"]) == 1


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_the_installed_command_serves_old_and_new_clients(sample, mode):
    command = mcp.StdioServerParameters(
        command=sys.executable,
        args=["-c", "from kicad_terrarium.cli import app; app()", "mcp"],
        env={
            name: os.environ[name]
            for name in ("HOME", "KICAD_CONFIG_HOME", "KICAD_TERRARIUM_SHARE")
        },
    )
    data, failed = _call("verify", command, mode, project=str(sample))
    assert not failed and data["command"] == "verify" and data["ok"] is False


def test_somebody_who_starts_the_server_by_hand_learns_what_it_is_for(tmp_path, terminal):
    kt = terminal([shutil.which("kt", path=str(Path(sys.executable).parent)), "mcp"], tmp_path, {})
    kt.wait_for(b"docs/agents.md")
    assert b"for an AI agent" in kt.shown
    kt.type(b"\x04")
    kt.finish()


def test_ctrl_c_ends_a_server_that_waits_for_requests(tmp_path, terminal):
    kt = terminal([shutil.which("kt", path=str(Path(sys.executable).parent)), "mcp"], tmp_path, {})
    kt.wait_for(b"docs/agents.md")
    kt.type(b'{"jsonrpc": "2.0", "id": 1, "method": "ping"}\n')
    kt.wait_for(b'"result"')
    kt.type(b"\x03")
    assert kt.finish() == 130


@pytest.fixture
def start(tmp_path):
    """The server as an agent starts it, with a kicad-cli that never comes to an end."""
    program = tmp_path / "bin/kicad-cli"
    program.parent.mkdir()
    program.write_text(f'#!/bin/sh\necho $$ >> "{tmp_path}/started"\nexec sleep 60\n')
    program.chmod(0o755)
    (tmp_path / "files").mkdir()
    path = os.pathsep.join([str(program.parent), os.environ["PATH"]])
    running = []

    def begin(on_ctrl_c):
        kt = subprocess.Popen(
            [sys.executable, "-c", "from kicad_terrarium.cli import app; app()", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={**os.environ, "PATH": path, "TMPDIR": str(tmp_path / "files")},
            preexec_fn=lambda: signal.signal(signal.SIGINT, on_ctrl_c),
        )
        running.append(kt)
        about = {"protocolVersion": "2025-06-18", "capabilities": {}}
        about["clientInfo"] = {"name": "test", "version": "1"}
        _ask(kt, "initialize", about)
        kt.stdout.readline()
        return kt

    yield begin
    for kt in running:
        kt.kill()
        kt.communicate()


def _ask(kt, method, params=None):
    message = {"jsonrpc": "2.0", "id": method, "method": method, "params": params or {}}
    kt.stdin.write(json.dumps(message) + "\n")
    kt.stdin.flush()


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a program without asking it")
@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_a_server_that_is_stopped_in_the_middle_leaves_nothing(sample, tmp_path, start, number):
    """An agent can give up on a tool while KiCad is still at work for it."""
    kt = start(signal.SIG_DFL)
    _ask(kt, "tools/call", {"name": "circuit", "arguments": {"project": str(sample)}})
    started = tmp_path / "started"
    for _attempt in range(500):
        if started.is_file() and started.read_text().count("\n") == 2:
            break
        time.sleep(0.02)
    kt.send_signal(number)
    assert kt.wait(10) == 128 + number
    assert not any((tmp_path / "files").iterdir())
    for process in started.read_text().split():
        shown = subprocess.run(["ps", "-p", process, "-o", "comm="], capture_output=True, text=True)
        assert "sleep" not in shown.stdout


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a program without asking it")
def test_a_server_that_was_started_to_ignore_ctrl_c_goes_on(start):
    """The key goes to everything in the terminal, also to what an agent keeps in the background."""
    kt = start(signal.SIG_IGN)
    kt.send_signal(signal.SIGINT)
    _ask(kt, "ping")
    assert json.loads(kt.stdout.readline()) == {"jsonrpc": "2.0", "id": "ping", "result": {}}


def test_without_the_extra_package_the_command_says_what_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "kicad_terrarium.server", None)
    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.delitem(sys.modules, "kicad_terrarium.server")
    monkeypatch.setitem(sys.modules, "mcp.server", None)
    result = CliRunner().invoke(app, ["mcp"])
    assert result.exit_code == 2
    assert "kicad-terrarium[mcp]" in result.stderr

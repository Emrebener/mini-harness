import json
import sys
from pathlib import Path

import pytest
from fakes import running

from mini_harness import mcp
from mini_harness.mcp import McpError, McpServer, started_servers
from mini_harness.terminal import allow_all
from mini_harness.tools import Toolbox

FAKE = str(Path(__file__).with_name("fake_mcp_server.py"))


@pytest.fixture(params=["modern", "old", "silent"])
def server(request, monkeypatch):
    monkeypatch.setattr(mcp, "PROBE_TIMEOUT", 0.5)
    server = McpServer("fake", sys.executable, [FAKE, request.param], {})
    assert server.modern == (request.param == "modern")
    yield server
    server.stop()
    assert server.process.returncode == 0


def test_every_kind_of_server_can_be_used(server):
    toolbox = Toolbox(server.tools(), allow_all)
    assert list(toolbox.tools) == ["fake__say", "fake__fail_now", "fake__environment"]
    assert toolbox.run("fake__say", '{"text": "hi"}') == "hi\n[image left out]"
    assert toolbox.run("fake__fail_now", "{}") == "Error: McpError: it broke"


def test_model_sees_only_what_it_needs(server):
    definitions = [d["function"] for d in Toolbox(server.tools(), allow_all).definitions()]
    schema = {"type": "object", "properties": {}}
    assert definitions[0] == {"name": "fake__say", "description": "Repeat.", "parameters": schema}


def test_server_does_not_get_the_whole_environment(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    server = McpServer("fake", sys.executable, [FAKE, "modern"], {"FOR_IT": "yes"})
    environment = server.call("environment", {})
    server.stop()
    assert "secret" not in environment
    assert '"FOR_IT": "yes"' in environment


def test_a_server_that_dies_is_reported_with_its_error(tmp_path):
    config = tmp_path / "mcp.json"
    broken = {"command": sys.executable, "args": ["-c", "raise SystemExit('no such module')"]}
    config.write_text(json.dumps({"mcpServers": {"broken": broken}}))
    with pytest.raises(McpError, match="(?s)broken has ended.*no such module"):
        with started_servers(config):
            pass


# Answers everything with the same result. "wait" takes a while, "last" repeats the previous line.
SCRIPT = """
import json, sys, time
previous = ""
for line in sys.stdin:
    m = json.loads(line)
    name = m.get("params", {}).get("name")
    if name == "exit": sys.exit("bye")
    if name == "wait": time.sleep(0.5)
    text = previous if name == "last" else str(m.get("id"))
    r = {"supportedVersions": ["2026-07-28"], "content": [{"type": "text", "text": text}]}
    if name == "data": r |= {"content": [], "structuredContent": {"degrees": 22}}
    if name == "ask": r["resultType"] = "input_required"
    if "id" in m: print(json.dumps({"id": m["id"], "result": r}), flush=True)
    previous = line
"""


@pytest.fixture
def scripted():
    server = McpServer("scripted", sys.executable, ["-c", SCRIPT], {})
    yield server
    server.stop()


def test_a_slow_call_is_cancelled_and_the_server_stays_usable(scripted, monkeypatch):
    monkeypatch.setattr(mcp, "REQUEST_TIMEOUT", 0.3)
    with pytest.raises(TimeoutError, match="scripted didn't answer tools/call in time"):
        scripted.call("wait", {})
    monkeypatch.setattr(mcp, "REQUEST_TIMEOUT", 5)
    cancelled = json.loads(scripted.call("last", {}))  # and not the late answer to request 2
    assert cancelled["method"] == "notifications/cancelled"
    assert cancelled["params"] == {"requestId": 2}


def test_every_call_to_a_dead_server_fails_at_once(scripted):
    for _ in range(2):
        with pytest.raises(McpError, match="(?s)scripted has ended.*bye"):
            scripted.call("exit", {})


def test_results_without_text(scripted):
    assert scripted.call("data", {}) == '{"degrees": 22}'
    with pytest.raises(McpError, match="ask asked for more input"):
        scripted.call("ask", {})


@pytest.mark.parametrize("answer", ['{"id": 1, "result": {}}', '{"id": 1, "error": "what?"}'])
def test_an_odd_answer_to_the_probe_means_an_old_server(answer):
    code = f"""
import json, sys
first = json.loads(sys.stdin.readline())
if first["method"] == "initialize":
    print(json.dumps({{"id": first["id"], "result": {{"protocolVersion": "2024-11-05"}}}}), flush=True)
else:
    print({answer!r}, flush=True)
sys.stdin.read()
"""
    server = McpServer("odd", sys.executable, ["-c", code], {})
    server.stop()
    assert not server.modern


def test_nothing_is_left_when_a_server_ignores_the_end(tmp_path):
    # Like npx: the server is a child of the process we start. Neither cares about SIGTERM.
    pids = tmp_path / "pids"
    code = SCRIPT.replace(
        "import json",
        f"import os, signal, json; os.fork(); "
        f"signal.signal(15, signal.SIG_IGN); open({str(pids)!r}, 'a').write(f'{{os.getpid()}} '); import json",
        1,
    )
    server = McpServer("stubborn", sys.executable, ["-c", code + "\ntime.sleep(60)"], {})
    server.stop()
    assert pids.read_text().split()
    for pid in pids.read_text().split():
        assert not running(int(pid))


@pytest.mark.parametrize(
    "settings", [{"type": "http", "url": "https://example.com"}, {"command": "not-installed-xyz"}]
)
def test_a_server_that_cannot_be_started_is_named(tmp_path, settings):
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"wrong": settings}}))
    with pytest.raises(McpError, match="can't start wrong"):
        with started_servers(config):
            pass

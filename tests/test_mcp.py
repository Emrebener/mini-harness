import json
import sys
from pathlib import Path

import pytest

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


def test_a_slow_call_times_out_and_the_server_stays_usable(monkeypatch):
    code = (
        "import json, sys, time\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if m['method'] == 'tools/call': time.sleep(m['params']['arguments']['seconds'])\n"
        "    r = {'supportedVersions': ['2026-07-28'], 'content': [{'type': 'text', 'text': str(m.get('id'))}]}\n"
        "    if 'id' in m: print(json.dumps({'id': m['id'], 'result': r}), flush=True)\n"
    )
    server = McpServer("slow", sys.executable, ["-c", code], {})
    monkeypatch.setattr(mcp, "REQUEST_TIMEOUT", 0.3)
    with pytest.raises(TimeoutError, match="slow didn't answer tools/call in time"):
        server.call("wait", {"seconds": 0.5})
    monkeypatch.setattr(mcp, "REQUEST_TIMEOUT", 5)
    assert server.call("wait", {"seconds": 0}) == "3"  # not the late answer to request 2
    server.stop()

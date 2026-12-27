"""The same client over HTTP, against a server that is a function."""

import json

import httpx
import pytest

from mini_harness import mcp
from mini_harness.cli import system_prompt
from mini_harness.mcp import McpError, RemoteServer
from mini_harness.terminal import allow_all
from mini_harness.tools import Toolbox

URL = "https://example.com/mcp"


def as_events(*messages: dict) -> httpx.Response:
    """With what real streams have in them: a comment, an empty event, both kinds of line ends."""
    content = ": hello\n\nid: 0\ndata: \n\n"
    for message in messages:
        data = json.dumps(message, ensure_ascii=False)
        content += f"event: message\r\ndata: {data}\r\n\r\n"
    return httpx.Response(
        200, content=content.encode(), headers={"Content-Type": "text/event-stream; charset=utf-8"}
    )


class Remote:
    """A server of 2026-07-28, or with `old` one that needs the handshake and a session."""

    def __init__(self, old: bool = False, stream: bool = False):
        self.old, self.stream = old, stream
        self.received: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.received.append(request)
        if request.method == "DELETE":
            return httpx.Response(200)
        message = json.loads(request.content)
        method, params = message.get("method"), message.get("params", {})
        in_session = request.headers.get("Mcp-Session-Id") == "s1"
        if self.old and method != "initialize" and not in_session:
            return httpx.Response(400, text="no session", headers={"Mcp-Session-Id": "s0"})
        if "id" not in message or method is None:  # a notification, or an answer to a question
            return httpx.Response(202)
        if method == "server/discover":
            result = {"supportedVersions": ["2026-07-28"], "instructions": "Be nice."}
        elif method == "initialize":
            result = {"protocolVersion": "2025-06-18", "instructions": "Be nice."}
        elif method == "tools/list":
            result = {"tools": [{"name": "say", "inputSchema": {}}]}
        elif params["name"] == "say":
            result = {"content": [{"type": "text", "text": params["arguments"]["text"]}]}
        else:
            error = {"code": -32602, "message": "unknown tool"}
            return httpx.Response(400, json={"id": message["id"], "error": error})
        answer = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        if self.stream:
            progress = {"method": "notifications/progress", "params": {}}
            ping = {"id": message["id"], "method": "ping"}
            questions = [ping] if self.old and method == "tools/call" else []
            response = as_events(progress, *questions, answer)
        else:
            response = httpx.Response(200, json=answer)
        if method == "initialize":
            response.headers["Mcp-Session-Id"] = "s1"
        return response


def connect(answer, headers: dict | None = None) -> RemoteServer:
    return RemoteServer("remote", URL, headers or {}, transport=httpx.MockTransport(answer))


@pytest.mark.parametrize("stream", [False, True])
def test_a_current_server(stream):
    remote = Remote(stream=stream)
    server = connect(remote, {"Authorization": "Bearer secret"})
    toolbox = Toolbox(server.tools(), allow_all)
    assert toolbox.run("remote__say", '{"text": "a\\u2028b"}') == "a\u2028b"
    server.stop()

    methods = [json.loads(r.content)["method"] for r in remote.received]
    assert methods == ["server/discover", "tools/list", "tools/call"]
    for method, request in zip(methods, remote.received, strict=True):
        assert request.method == "POST"
        assert request.headers["Authorization"] == "Bearer secret"
        assert request.headers["MCP-Protocol-Version"] == "2026-07-28"
        assert request.headers["Mcp-Method"] == method
        assert request.headers.get("Mcp-Name") == ("say" if method == "tools/call" else None)
        assert "Mcp-Session-Id" not in request.headers


@pytest.mark.parametrize("stream", [False, True])
def test_an_old_server_gets_the_handshake_and_its_session(stream):
    remote = Remote(old=True, stream=stream)
    server = connect(remote)
    assert not server.modern
    assert Toolbox(server.tools(), allow_all).run("remote__say", '{"text": "hi"}') == "hi"
    server.stop()

    probe, start, *rest, end = remote.received
    assert json.loads(start.content)["method"] == "initialize"
    assert "MCP-Protocol-Version" not in start.headers
    sent = [json.loads(r.content) for r in rest]
    methods = [message["method"] for message in sent if "method" in message]
    assert methods == ["notifications/initialized", "tools/list", "tools/call"]
    pongs = [message for message in sent if "method" not in message]
    assert [pong["result"] for pong in pongs] == ([{}] if stream else [])
    for request in rest:
        assert request.headers["Mcp-Session-Id"] == "s1"
        assert request.headers["MCP-Protocol-Version"] == "2025-06-18"
        assert "Mcp-Method" not in request.headers
        assert "_meta" not in json.loads(request.content).get("params", {})
    assert end.method == "DELETE" and end.headers["Mcp-Session-Id"] == "s1"


def test_errors_say_what_happened():
    server = connect(Remote())
    with pytest.raises(McpError, match="unknown tool"):
        server.call("nope", {})

    def closed(request):
        return httpx.Response(401, json={"error": {"message": "log in first"}})

    with pytest.raises(McpError, match="remote: HTTP 401 for initialize"):
        connect(closed)

    def moved(request):  # not followed: the headers can hold a token
        return httpx.Response(307, headers={"Location": "https://elsewhere.example/mcp"})

    with pytest.raises(McpError, match="remote: HTTP 307 for initialize"):
        connect(moved)

    def unreachable(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(McpError, match="remote: ConnectError: refused"):
        connect(unreachable)


def test_a_stream_that_never_ends_is_given_up(monkeypatch):
    def endless():
        while True:
            yield b": still here\n\n"

    remote = Remote()

    def answer(request):
        if json.loads(request.content)["method"] != "tools/call":
            return remote(request)
        return httpx.Response(200, content=endless(), headers={"Content-Type": "text/event-stream"})

    server = connect(answer)
    monkeypatch.setattr(mcp, "REQUEST_TIMEOUT", 0.2)
    with pytest.raises(TimeoutError, match="remote didn't answer tools/call in time"):
        server.call("say", {"text": "hi"})


@pytest.mark.parametrize(
    "name, header",
    [
        ("get_task", "get_task"),
        ("two words", "two words"),
        ("görev", "=?base64?Z8O2cmV2?="),
        (" padded", "=?base64?IHBhZGRlZA==?="),
        ("a\r\nX-Evil: 1", "=?base64?YQ0KWC1FdmlsOiAx?="),
        ("=?base64?literal?=", "=?base64?PT9iYXNlNjQ/bGl0ZXJhbD89?="),
    ],
)
def test_names_that_a_header_cannot_hold(name, header):
    assert mcp.header_value(name) == header


def test_the_model_reads_the_instructions(tmp_path):
    prompt = system_prompt(tmp_path, [connect(Remote()), connect(Remote(old=True))])
    assert prompt.count("About the tools of the MCP server remote:\nBe nice.") == 2

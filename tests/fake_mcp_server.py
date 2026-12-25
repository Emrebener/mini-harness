"""A small MCP server with the behaviours real ones have. Usage: fake_mcp_server.py KIND

modern  answers requests that carry the 2026-07-28 envelope, and nothing else
old     needs the handshake, prints noise, and asks the client for things during a call
silent  like old, but the first unknown request breaks it without an answer
"""

import json
import os
import sys

kind = sys.argv[1]
ready = kind == "modern"
TOOLS = [
    {"name": "say", "description": "Repeat.", "inputSchema": {"type": "object"}, "icons": ["big"]},
    {"name": "fail.now", "inputSchema": {}},
    {"name": "environment", "inputSchema": {}},
]


def send(**message):
    if kind == "modern" and "result" in message:
        message["result"]["resultType"] = "complete"
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def ask_client(method):
    send(id=1, method=method)  # the same id the client uses for its own first request
    return json.loads(sys.stdin.readline())


def call(name, arguments):
    if kind == "old":
        print("debug: a stray print")
        send(method="notifications/progress", params={})
        assert ask_client("ping")["result"] == {}
        assert ask_client("roots/list")["error"]["code"] == -32601
    if name == "fail.now":
        return {"content": [{"type": "text", "text": "it broke"}], "isError": True}
    text = json.dumps(dict(os.environ)) if name == "environment" else arguments["text"]
    return {
        "content": [{"type": "text", "text": text}, {"type": "image", "data": "", "mimeType": ""}]
    }


for line in sys.stdin:
    message = json.loads(line)
    id, method, params = message.get("id"), message["method"], message.get("params", {})
    envelope = params.get("_meta", {})
    if kind == "modern" and not (
        envelope.get("io.modelcontextprotocol/protocolVersion") == "2026-07-28"
        and envelope.get("io.modelcontextprotocol/clientCapabilities") == {}
    ):
        send(id=id, error={"code": -32602, "message": "envelope missing"})
    elif kind == "modern" and method == "server/discover":
        send(id=id, result={"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}}})
    elif kind != "modern" and method == "initialize":
        send(id=id, result={"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}})
    elif kind != "modern" and method == "notifications/initialized":
        ready = True
    elif not ready:
        if kind == "silent":
            sys.stdin.readline()
            sys.exit(1)
        send(id=id, error={"code": -32602, "message": "Invalid request parameters"})
    elif method == "tools/list":
        # Two pages, and the cursor between them is an empty string.
        send(
            id=id,
            result={"tools": TOOLS[1:]}
            if "cursor" in params
            else {"tools": TOOLS[:1], "nextCursor": ""},
        )
    elif method == "tools/call":
        send(id=id, result=call(params["name"], params["arguments"]))

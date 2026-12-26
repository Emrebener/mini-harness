"""An MCP client over stdio: start a server, exchange one JSON object per line, get its tools.

MCP exists in two generations. Since the revision of 2026-07-28 a client just sends requests,
each with the protocol version in it. Before that, a connection had to start with a handshake.
Servers of both kinds are in use, so this client speaks both.
"""

import atexit
import json
import os
import queue
import re
import signal
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from mini_harness.processes import stop_session
from mini_harness.tools import Tool

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
CLIENT = {"name": "mini-harness", "version": "0.1.0"}

PROBE_TIMEOUT = 30  # seconds; npx and uvx may have to download the server first
REQUEST_TIMEOUT = 120

# A server is someone else's program. It gets these variables and the ones in its own
# configuration, so no other token in this terminal reaches it by accident.
INHERITED = ("HOME", "LANG", "LOGNAME", "PATH", "SHELL", "TERM", "USER")


class McpError(Exception):
    pass


class McpServer:
    def __init__(self, name: str, command: str, args: list[str], env: dict[str, str]):
        self.name = name
        self.command = [command, *args]
        self.env = {key: os.environ[key] for key in INHERITED if key in os.environ} | env
        self.modern = True
        self.last_id = 0
        self.start()
        try:
            self.connect()
        except BaseException:
            self.stop()
            raise

    # Connecting

    def connect(self) -> None:
        """Find out which generation the server is, by asking a question only new ones know.

        An old server may answer with some error or not at all, and some are broken by the
        question. A fresh process and the old handshake work in all of those cases. They also
        work for a current server that took too long to start, if it still accepts them.
        """
        try:
            found = self.request("server/discover", timeout=PROBE_TIMEOUT)
            if MODERN in found["supportedVersions"]:
                return
        except Exception:
            pass  # anything but a proper answer means an old server
        self.stop()
        self.start()
        self.modern = False
        self.handshake()

    def handshake(self) -> None:
        offer = {"protocolVersion": LEGACY[0], "capabilities": {}, "clientInfo": CLIENT}
        version = self.request("initialize", offer)["protocolVersion"]
        if version not in LEGACY:
            raise McpError(f"{self.name} speaks MCP {version}, which this client doesn't know")
        self.send({"method": "notifications/initialized"})

    # Tools

    def tools(self) -> list[Tool]:
        found, page = [], {}
        while True:
            result = self.request("tools/list", page)
            found += result["tools"]
            if result.get("nextCursor") is None:  # an empty string is a valid cursor
                return [self.tool(definition) for definition in found]
            page = {"cursor": result["nextCursor"]}

    def tool(self, definition: dict) -> Tool:
        name = definition["name"]
        return Tool(
            # Two servers can both have a "search". OpenRouter accepts these characters, up to 64.
            name=re.sub(r"[^a-zA-Z0-9_-]", "_", f"{self.name}__{name}")[:64],
            description=definition.get("description", ""),
            parameters={"type": "object", "properties": {}} | definition["inputSchema"],
            function=lambda **arguments: self.call(name, arguments),
        )

    def call(self, name: str, arguments: dict) -> str:
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        if result.get("resultType", "complete") != "complete":
            raise McpError(f"{name} asked for more input, which this client can't give")
        text = "\n".join(as_text(block) for block in result["content"])
        if not text and "structuredContent" in result:
            text = json.dumps(result["structuredContent"])
        if result.get("isError"):
            raise McpError(text)
        return text

    # Messages

    def request(
        self, method: str, params: dict | None = None, timeout: float | None = None
    ) -> dict:
        self.last_id += 1
        id = self.last_id
        params = dict(params or {})
        if self.modern:
            params["_meta"] = {
                "io.modelcontextprotocol/protocolVersion": MODERN,
                "io.modelcontextprotocol/clientCapabilities": {},
                "io.modelcontextprotocol/clientInfo": CLIENT,
            }
        self.send({"id": id, "method": method, "params": params})

        deadline = time.monotonic() + (timeout or REQUEST_TIMEOUT)
        while True:
            try:
                message = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                if method == "tools/call":
                    self.send({"method": "notifications/cancelled", "params": {"requestId": id}})
                raise TimeoutError(f"{self.name} didn't answer {method} in time") from None
            if message is None:
                self.inbox.put(None)  # for the next request
                raise McpError(f"{self.name} has ended. Its last words:\n{self.last_words()}")
            if "method" in message:
                self.answer(message)
            elif message.get("id") == id:
                if "error" in message:
                    raise McpError(f"{self.name}, {method}: {message['error'].get('message')}")
                return message["result"]
            # Anything else is a late answer to a request that already timed out.

    def answer(self, message: dict) -> None:
        """Old servers can ask the client something, and wait until they hear back.

        This only happens while a request is running, not in between.
        """
        if "id" not in message:
            return  # a notification, such as progress or a log line
        if message["method"] == "ping":
            self.send({"id": message["id"], "result": {}})
        else:
            error = {"code": -32601, "message": "Method not found"}
            self.send({"id": message["id"], "error": error})

    def send(self, message: dict) -> None:
        try:
            self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self.process.stdin.flush()
        except BrokenPipeError:
            pass  # the server has ended; reading the answer will find that out

    # The process

    def start(self) -> None:
        self.stderr = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            self.command,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr,
            encoding="utf-8",
            errors="replace",
            bufsize=0,  # nothing left to write in stop(), which could wait on a stuck server
            start_new_session=True,
        )
        atexit.register(self.kill)  # in case Ctrl-C comes a second time, during stop()
        self.inbox = queue.Queue()
        threading.Thread(target=listen, args=(self.process.stdout, self.inbox), daemon=True).start()

    def stop(self) -> None:
        """Closing its input tells a server to end. Only one that doesn't gets a signal."""
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        for next_step in (signal.SIGTERM, signal.SIGKILL):
            try:
                self.process.wait(2)
                break
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, next_step)
        self.kill()  # npx and uvx start the real server as a child of their own
        atexit.unregister(self.kill)

    def kill(self) -> None:
        stop_session(self.process)

    def last_words(self) -> str:
        self.stderr.seek(0)
        return self.stderr.read().decode(errors="replace")[-1000:].strip() or "(nothing)"


def listen(stdout, inbox: queue.Queue) -> None:
    """Runs in a thread, because waiting for a line has no time limit and waiting on a queue can."""
    for line in stdout:
        try:
            message = json.loads(line)
        except ValueError:
            continue  # a stray print() in the server
        if isinstance(message, dict):
            inbox.put(message)
    inbox.put(None)


def as_text(block: dict) -> str:
    if block["type"] == "text":
        return block["text"]
    if block["type"] == "resource_link":
        return f"{block['name']}: {block['uri']}"
    if "text" in block.get("resource", {}):
        return block["resource"]["text"]
    return f"[{block['type']} left out]"


@contextmanager
def started_servers(config: Path | None):
    """Start every server in a config file, in the "mcpServers" format most clients share."""
    servers = []
    try:
        if config:
            for name, settings in json.loads(config.read_text())["mcpServers"].items():
                try:
                    command, args = settings["command"], settings.get("args", [])
                    servers.append(McpServer(name, command, args, settings.get("env", {})))
                except (KeyError, OSError) as error:  # such as a remote server, or a typo
                    problem = f"{type(error).__name__}: {error}"
                    raise McpError(f"can't start {name}: {problem}") from None
        yield servers
    finally:
        for server in servers:
            server.stop()

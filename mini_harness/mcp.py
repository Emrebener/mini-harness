"""An MCP client: get the tools of a server, and call them.

A local server is a process that reads and writes one JSON object per line. A remote one takes
each message as an HTTP request. The messages are the same.

MCP exists in two generations. Since the revision of 2026-07-28 a client just sends requests,
each with the protocol version in it. Before that, a connection had to start with a handshake.
Servers of both kinds are in use, so this client speaks both.
"""

import atexit
import base64
import json
import os
import queue
import re
import signal
import subprocess
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

import httpx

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
    """What is said to a server. The two classes below know how it gets there and back."""

    def __init__(self, name: str):
        self.name = name
        self.instructions = ""  # how to use the tools, written for the model
        self.modern = True
        self.version = MODERN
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
                self.instructions = found.get("instructions") or ""
                return
        except Exception:
            pass  # anything but a proper answer means an old server
        self.stop()
        self.start()
        self.modern = False
        self.version = None  # nothing is agreed yet
        self.handshake()

    def handshake(self) -> None:
        offer = {"protocolVersion": LEGACY[0], "capabilities": {}, "clientInfo": CLIENT}
        result = self.request("initialize", offer)
        self.version = result["protocolVersion"]
        if self.version not in LEGACY:
            raise McpError(f"{self.name} speaks MCP {self.version}, which this client doesn't know")
        self.instructions = result.get("instructions") or ""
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
        request = {"id": id, "method": method, "params": params}
        deadline = time.monotonic() + (timeout or REQUEST_TIMEOUT)
        with closing(self.exchange(request, deadline)) as messages:
            for message in messages:
                if "method" in message:
                    self.answer(message)
                elif message.get("id") == id:
                    if "error" in message:
                        raise McpError(f"{self.name}, {method}: {message['error'].get('message')}")
                    return message["result"]
                # Anything else is a late answer to a request that already timed out.
        raise McpError(f"{self.name} didn't answer {method}")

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


class LocalServer(McpServer):
    """A server that we start, and talk to over its stdin and stdout."""

    def __init__(self, name: str, command: str, args: list[str], env: dict[str, str]):
        self.command = [command, *args]
        self.env = {key: os.environ[key] for key in INHERITED if key in os.environ} | env
        super().__init__(name)

    def exchange(self, request: dict, deadline: float):
        """Send a request, then yield whatever the server says until the caller has its answer."""
        self.send(request)
        while True:
            try:
                message = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                if request["method"] == "tools/call":
                    cancelled = {"requestId": request["id"]}
                    self.send({"method": "notifications/cancelled", "params": cancelled})
                raise TimeoutError(
                    f"{self.name} didn't answer {request['method']} in time"
                ) from None
            if message is None:
                self.inbox.put(None)  # for the next request
                raise McpError(f"{self.name} has ended. Its last words:\n{self.last_words()}")
            yield message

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


class RemoteServer(McpServer):
    """A server that is already running somewhere. Each message is an HTTP request of its own."""

    def __init__(
        self,
        name: str,
        url: str,
        headers: dict[str, str],
        transport: httpx.BaseTransport | None = None,
    ):
        self.url = url
        self.headers = headers  # from the configuration, such as a token
        self.transport = transport
        super().__init__(name)

    def exchange(self, request: dict, deadline: float):
        """Send a request, then yield what the response says. Closing it early is a cancellation."""
        method = request["method"]
        try:
            with self.post(request, deadline - time.monotonic()) as response:
                if method == "initialize":  # some servers also send one with an error
                    self.session = response.headers.get("Mcp-Session-Id")
                yield from messages_in(response, deadline)
                if not response.is_success:  # and there was no JSON-RPC error in it
                    raise McpError(f"{self.name}: HTTP {response.status_code} for {method}")
        except httpx.TimeoutException:
            raise TimeoutError(f"{self.name} didn't answer {method} in time") from None
        except httpx.HTTPError as error:
            raise McpError(f"{self.name}: {type(error).__name__}: {error}") from None

    def send(self, message: dict) -> None:
        """For messages that get no answer. Only the older protocol has any over HTTP."""
        with self.post(message, REQUEST_TIMEOUT):
            pass

    def post(self, message: dict, timeout: float):
        headers = {"Accept": "application/json, text/event-stream"} | self.headers
        if self.version:
            headers["MCP-Protocol-Version"] = self.version
        if self.modern:
            # The same as in the body, for proxies that don't want to read it.
            headers["Mcp-Method"] = message["method"]
            if message["method"] == "tools/call":
                headers["Mcp-Name"] = header_value(message["params"]["name"])
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        body = {"jsonrpc": "2.0", **message}
        return self.http.stream("POST", self.url, json=body, headers=headers, timeout=timeout)

    def start(self) -> None:
        self.session = None  # only older servers have sessions
        self.http = httpx.Client(transport=self.transport)

    def stop(self) -> None:
        if self.session:
            try:
                headers = self.headers | {"Mcp-Session-Id": self.session}
                self.http.delete(self.url, headers=headers, timeout=2)
            except httpx.HTTPError:
                pass  # it will forget the session by itself
        self.http.close()


def header_value(text: str) -> str:
    """A header holds plain ASCII. MCP wraps everything else in Base64."""
    plain = re.fullmatch(r"[!-~]([ -~]*[!-~])?", text)
    if plain and not (text.startswith("=?base64?") and text.endswith("?=")):
        return text
    return f"=?base64?{base64.b64encode(text.encode()).decode()}?="


def messages_in(response: httpx.Response, deadline: float):
    """The server decides how to answer: with one JSON object, or with a stream of events."""
    if not response.headers.get("Content-Type", "").startswith("text/event-stream"):
        if message := parsed(response.read()):
            yield message
        return
    data = []
    for line in lines(response, deadline):
        if line.startswith(b"data:"):
            data.append(line[5:])
        elif not line:  # the end of an event
            if message := parsed(b"\n".join(data)):
                yield message
            data = []


def lines(response: httpx.Response, deadline: float):
    """Like response.iter_lines(), which also breaks at U+2028. JSON may have that in a text."""
    rest = b""
    for chunk in response.iter_bytes():
        if time.monotonic() > deadline:  # httpx only limits the wait for each chunk
            raise httpx.ReadTimeout("the stream goes on")
        *complete, rest = (rest + chunk).split(b"\n")
        for line in complete:
            yield line.removesuffix(b"\r")


def parsed(text: str | bytes) -> dict | None:
    """None is a stray print() in a local server, or an event without a message in it."""
    try:
        message = json.loads(text)
    except ValueError:
        return None
    return message if isinstance(message, dict) else None


def listen(stdout, inbox: queue.Queue) -> None:
    """Runs in a thread, because waiting for a line has no time limit and waiting on a queue can."""
    for line in stdout:
        if message := parsed(line):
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
    """Connect to every server in a config file, in the "mcpServers" format most clients share."""
    servers = []
    try:
        if config:
            for name, settings in json.loads(config.read_text())["mcpServers"].items():
                try:
                    if "url" in settings:
                        headers = settings.get("headers", {})
                        servers.append(RemoteServer(name, settings["url"], headers))
                    else:
                        command, args = settings["command"], settings.get("args", [])
                        servers.append(LocalServer(name, command, args, settings.get("env", {})))
                except (KeyError, OSError, httpx.InvalidURL) as error:  # such as a typo
                    problem = f"{type(error).__name__}: {error}"
                    raise McpError(f"can't start {name}: {problem}") from None
        yield servers
    finally:
        for server in servers:
            server.stop()

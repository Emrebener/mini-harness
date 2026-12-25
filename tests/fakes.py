"""Helpers for the tests, above all a stand-in for OpenRouter that answers from a script."""

import json
import subprocess

import httpx

from mini_harness.model import Model


def text(content: str) -> dict:
    return {"role": "assistant", "content": content}


def call(name: str, arguments: str | dict, id: str = "call_1") -> dict:
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments)
    function = {"name": name, "arguments": arguments}
    tool_call = {"id": id, "type": "function", "function": function}
    return {"role": "assistant", "content": None, "tool_calls": [tool_call]}


def scripted_model(*replies: dict) -> tuple[Model, list[dict]]:
    """A Model that gives these replies in order, and the list of request bodies it received."""
    requests: list[dict] = []
    remaining = iter(replies)

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        usage = {"prompt_tokens": 100, "completion_tokens": 10, "cost": 0.001}
        body = {"choices": [{"message": next(remaining)}], "usage": usage}
        return httpx.Response(200, content=json.dumps(body))

    return Model("test/model", "key", transport=httpx.MockTransport(answer)), requests


def running(pid: int) -> bool:
    """Whether a process is alive. One that has ended but was not collected yet is not."""
    listing = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return listing.stdout.strip()[:1] not in ("", "Z")

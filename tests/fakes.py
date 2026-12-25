"""A stand-in for OpenRouter that answers from a script and records what it was sent."""

import json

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
        return httpx.Response(200, json={"choices": [{"message": next(remaining)}], "usage": usage})

    return Model("test/model", "key", transport=httpx.MockTransport(answer)), requests

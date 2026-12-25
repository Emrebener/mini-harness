"""The agent loop: ask the model, run the tools it asks for, send back the results, repeat."""

from mini_harness.model import Model
from mini_harness.terminal import show
from mini_harness.tools import Toolbox

MAX_STEPS = 40


class TooManySteps(Exception):
    pass


def run(model: Model, toolbox: Toolbox, messages: list[dict]) -> str:
    """Work on the last user message until the model answers without calling a tool.

    `messages` is the whole memory of the agent. It grows in place, so the caller can add
    another user message and call run() again.
    """
    for _ in range(MAX_STEPS):
        message = model.reply(messages, toolbox.definitions())
        messages.append(message)

        calls = message.get("tool_calls")
        if not calls:
            return message.get("content") or ""

        if message.get("content"):
            show(message["content"])
        for call in calls:
            name, arguments = call["function"]["name"], call["function"]["arguments"]
            show(f"-> {name} {arguments}")
            result = toolbox.run(name, arguments)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})

    raise TooManySteps(f"no answer after {MAX_STEPS} requests")

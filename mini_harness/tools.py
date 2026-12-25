"""A tool is a description for the model and a function for us, joined by a name."""

import json
from collections.abc import Callable
from dataclasses import dataclass

MAX_RESULT = 20_000  # characters


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON Schema of the arguments
    function: Callable[..., str]
    needs_approval: bool = True


class Toolbox:
    def __init__(self, tools: list[Tool], approve: Callable[[Tool, dict], bool]):
        self.tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self.tools:
                raise ValueError(f"two tools are called {tool.name}")
            self.tools[tool.name] = tool
        self.approve = approve

    def definitions(self) -> list[dict]:
        """What the model gets to see. The functions stay here."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in self.tools.values()
        ]

    def run(self, name: str, arguments: str) -> str:
        """Run one call. `arguments` is JSON that the model wrote, so anything can be in it.

        Every failure becomes text for the model, because the model is the one who can fix it.
        """
        tool = self.tools.get(name)
        if tool is None:
            return f"Error: there is no tool {name!r}. You have: {', '.join(self.tools)}"
        try:
            values = json.loads(arguments or "{}")
            if tool.needs_approval and not self.approve(tool, values):
                return "The user said no to this call. Don't repeat it; ask what they want instead."
            return shorten(tool.function(**values))
        except Exception as error:
            return shorten(f"Error: {type(error).__name__}: {error}")


def shorten(text: str) -> str:
    """Cut the middle out of a long result. A command's errors are usually at the end."""
    left_out = len(text) - MAX_RESULT
    if left_out <= 0:
        return text
    half = MAX_RESULT // 2
    return f"{text[:half]}\n[... {left_out} characters left out ...]\n{text[-half:]}"

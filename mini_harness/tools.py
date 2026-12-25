"""A tool is a description for the model and a function for us, joined by a name."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON Schema of the arguments
    function: Callable[..., str]


class Toolbox:
    def __init__(self, tools: list[Tool]):
        self.tools = {tool.name: tool for tool in tools}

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
        """Run one call. `arguments` is JSON that the model wrote."""
        return self.tools[name].function(**json.loads(arguments))


def read_file(path: str) -> str:
    return Path(path).read_text()


READ_FILE = Tool(
    name="read_file",
    description="Read a text file.",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    },
    function=read_file,
)

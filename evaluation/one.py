"""Run the harness once, inside the sandbox. The job comes in on stdin, the outcome goes out as JSON.

The API key comes in on stdin too. In an environment variable, a command that the model runs
could read it from /proc.
"""

import json
import sys
from pathlib import Path

from mini_harness.builtin import Workspace
from mini_harness.cli import SYSTEM
from mini_harness.loop import run
from mini_harness.mcp import started_servers
from mini_harness.model import Model
from mini_harness.terminal import allow_all
from mini_harness.tools import Toolbox

job = json.loads(sys.stdin.read())
model = Model(job["model"], job["key"], job["options"])
folder = Path.cwd()
messages = [
    {"role": "system", "content": SYSTEM.format(folder=folder)},
    {"role": "user", "content": job["prompt"]},
]
answer = error = None
try:
    with started_servers(Path(job["mcp"]) if job["mcp"] else None) as servers:
        tools = Workspace(folder).tools() + [tool for server in servers for tool in server.tools()]
        answer = run(model, Toolbox(tools, allow_all), messages)
except Exception as problem:
    error = f"{type(problem).__name__}: {problem}"

outcome = {
    "answer": answer,
    "error": error,
    "requests": model.requests,
    "prompt_tokens": model.prompt_tokens,
    "completion_tokens": model.completion_tokens,
    "cost": model.cost,
    "messages": messages,
}
print(json.dumps(outcome))

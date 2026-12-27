"""Command line: mini-harness "do something", or no argument for a conversation."""

import argparse
import os
import readline  # noqa: F401  not used by name: it gives input() arrow keys and long lines
import signal
import sys
from pathlib import Path

from mini_harness.builtin import Workspace
from mini_harness.loop import TooManySteps, run
from mini_harness.mcp import McpError, McpServer, started_servers
from mini_harness.model import Model, ModelError
from mini_harness.terminal import allow_all, ask, show, visible
from mini_harness.tools import Toolbox

DEFAULT_MODEL = "anthropic/claude-haiku-5.5"

SYSTEM = """You are a coding agent working in a terminal, in the folder {folder}.
Use the tools to look things up and to act. Don't guess what a file contains.
When you are done, say briefly what you did or found."""


def system_prompt(folder: Path, servers: list[McpServer]) -> str:
    """Servers can say how their tools are meant to be used. The model is who needs to know."""
    parts = [SYSTEM.format(folder=folder)]
    for server in servers:
        if server.instructions:
            parts.append(f"About the tools of the MCP server {server.name}:\n{server.instructions}")
    return "\n\n".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(prog="mini-harness", description=__doc__)
    parser.add_argument("prompt", nargs="?", help="what to do; leave it out to chat")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="any OpenRouter model with tools")
    parser.add_argument(
        "--yes", action="store_true", help="never ask; only for a folder and machine you can lose"
    )
    parser.add_argument("--effort", help="how much the model reasons first, such as low or high")
    parser.add_argument("--mcp", type=Path, metavar="FILE", help="JSON file with MCP servers")
    args = parser.parse_args()

    # Closing the terminal should also reach the cleanup of commands and MCP servers.
    for ending in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(ending, lambda *_: sys.exit(1))

    # Taken out of the environment, so the commands the model runs don't inherit it. That
    # prevents accidents, not theft: on Linux they can still read /proc/<our pid>/environ.
    api_key = os.environ.pop("OPENROUTER_API_KEY", None)
    if not api_key:
        sys.exit("OPENROUTER_API_KEY is not set. Create a key at https://openrouter.ai/keys")

    model = Model(
        args.model, api_key, {"reasoning": {"effort": args.effort}} if args.effort else {}
    )

    try:
        with started_servers(args.mcp) as servers:
            tools = Workspace(Path.cwd()).tools()
            for server in servers:
                tools += server.tools()
            toolbox = Toolbox(tools, approve=allow_all if args.yes else ask)
            messages = [{"role": "system", "content": system_prompt(Path.cwd(), servers)}]

            for prompt in [args.prompt] if args.prompt else typed_prompts():
                messages.append({"role": "user", "content": prompt})
                try:
                    print(visible(run(model, toolbox, messages)))
                except (ModelError, TooManySteps) as error:
                    if args.prompt:
                        raise
                    show(f"Stopped: {error}")  # the conversation is still good, so go on
    except (ModelError, McpError, TimeoutError, TooManySteps) as error:
        sys.exit(visible(f"Stopped: {error}"))
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
    finally:
        print(
            f"[{model.requests} requests, {model.prompt_tokens} tokens in, "
            f"{model.completion_tokens} out, ${model.cost:.4f}]",
            file=sys.stderr,
        )


def typed_prompts():
    while True:
        try:
            prompt = input("> ").strip()
        except EOFError:
            return
        if prompt:
            yield prompt

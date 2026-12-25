"""Command line: mini-harness "do something", or no argument for a conversation."""

import argparse
import os
import sys
from pathlib import Path

from mini_harness.loop import run
from mini_harness.model import Model
from mini_harness.tools import READ_FILE, Toolbox

DEFAULT_MODEL = "anthropic/claude-haiku-5.5"

SYSTEM = """You are a coding agent working in a terminal, in the folder {folder}.
Use the tools to look things up and to act. Don't guess what a file contains.
When you are done, say briefly what you did or found."""


def main() -> None:
    parser = argparse.ArgumentParser(prog="mini-harness", description=__doc__)
    parser.add_argument("prompt", nargs="?", help="what to do; leave it out to chat")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="any OpenRouter model with tools")
    args = parser.parse_args()

    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        sys.exit("OPENROUTER_API_KEY is not set. Create a key at https://openrouter.ai/keys")

    model = Model(args.model, api_key)
    toolbox = Toolbox([READ_FILE])
    messages = [{"role": "system", "content": SYSTEM.format(folder=Path.cwd())}]

    if args.prompt:
        messages.append({"role": "user", "content": args.prompt})
        print(run(model, toolbox, messages))
    else:
        chat(model, toolbox, messages)
    print(
        f"[{model.requests} requests, {model.prompt_tokens} tokens in, "
        f"{model.completion_tokens} out, ${model.cost:.4f}]",
        file=sys.stderr,
    )


def chat(model: Model, toolbox: Toolbox, messages: list[dict]) -> None:
    while True:
        try:
            prompt = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if prompt:
            messages.append({"role": "user", "content": prompt})
            print(run(model, toolbox, messages))

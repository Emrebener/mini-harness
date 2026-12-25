"""What the person at the keyboard sees, and the question before anything is changed."""

import sys

from mini_harness.tools import Tool


def visible(text: str) -> str:
    """Show control characters as escapes.

    The model writes this text. With a raw carriage return or escape code in it, a command
    could overwrite itself on the screen and look like a different one in the prompt.
    """
    return "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1] for c in text)


def show(text: str) -> None:
    print(visible(text), file=sys.stderr)


def ask(tool: Tool, values: dict) -> bool:
    """Show the whole call and wait for a yes. Anything else is a no."""
    show(f"\n{tool.name} wants to run with:")
    for name, value in values.items():
        show(f"  {name}: {value}")
    try:
        return input("Allow? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def allow_all(tool: Tool, values: dict) -> bool:
    return True

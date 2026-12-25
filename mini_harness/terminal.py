"""What the person at the keyboard sees, and the question before anything is changed."""

import sys
import termios
import unicodedata

from mini_harness.tools import Tool


def visible(text: str) -> str:
    """Show control characters as escapes.

    The model writes this text. With a raw carriage return or escape code in it, a command
    could overwrite itself on the screen and look like a different one in the prompt.
    """
    return "".join(c if is_harmless(c) else repr(c)[1:-1] for c in text)


def is_harmless(c: str) -> bool:
    # The last two are the spaces of other languages, and the joiner inside many emoji.
    return c.isprintable() or c in "\n\t" or unicodedata.category(c) == "Zs" or c == "\u200d"


def show(text: str) -> None:
    print(visible(text), file=sys.stderr)


def ask(tool: Tool, values: dict) -> bool:
    """Show the whole call and wait for a yes. Anything else is a no."""
    if not sys.stdin.isatty():
        return False
    show(f"\n{tool.name} wants to run with:")
    for name, value in values.items():
        # The mark in front of every further line keeps a value from imitating this prompt.
        show(f"  {name}: {value}".replace("\n", "\n  | "))
    size = sum(len(str(value)) for value in values.values())
    print(f"Allow {tool.name} ({size} characters)? [y/N] ", end="", file=sys.stderr, flush=True)
    # Forget what was typed before the question was there. It was not an answer to it.
    termios.tcflush(sys.stdin, termios.TCIFLUSH)
    try:
        return input().strip().lower() in ("y", "yes")
    except EOFError:
        return False


def allow_all(tool: Tool, values: dict) -> bool:
    return True

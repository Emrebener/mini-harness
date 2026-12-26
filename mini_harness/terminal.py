"""What the person at the keyboard sees, and the question before anything is changed."""

import shutil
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


def marked(text: str, width: int) -> str:
    """Break the text into lines that fit the screen, and mark all but the first.

    Otherwise a value could imitate the prompt: with line breaks, or with enough spaces to make
    the terminal start a new line.
    """
    lines = []
    for line in visible(text).expandtabs(4).split("\n"):
        part, used = "", 0
        for c in line:
            columns = 2 if unicodedata.east_asian_width(c) in "WF" else 1
            if used + columns > width - 5:
                lines.append(part)
                part, used = "", 0
            part += c
            used += columns
        lines.append(part)
    return "\n  | ".join(lines)


def show(text: str) -> None:
    print(visible(text), file=sys.stderr)


def ask(tool: Tool, values: dict) -> bool:
    """Show the whole call and wait for a yes. Anything else is a no."""
    if not sys.stdin.isatty():
        return False
    show(f"\n{tool.name} wants to run with:")
    for name, value in values.items():
        print(
            "  " + marked(f"{name}: {value}", shutil.get_terminal_size().columns), file=sys.stderr
        )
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

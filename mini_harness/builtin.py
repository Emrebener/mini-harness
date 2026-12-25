"""The five built-in tools. The first four only touch files inside the working folder."""

import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path

from mini_harness.tools import MAX_RESULT, Tool

COMMAND_TIMEOUT = 120  # seconds
MAX_MATCHES = 200
READ_LIMIT = MAX_RESULT - 100  # leaves room for the note at the end
SKIPPED_FOLDERS = {"node_modules", "__pycache__"}  # and everything that starts with a dot


class Workspace:
    def __init__(self, folder: Path):
        self.folder = folder.resolve()

    def inside(self, path: str) -> Path:
        """The real location of `path`, or an error if that is outside the folder.

        resolve() follows `..` and symbolic links first, so neither is a way out.
        """
        real = (self.folder / path).resolve()
        if not real.is_relative_to(self.folder):
            raise PermissionError(f"{path} is outside the working folder")
        return real

    def read_file(self, path: str, start_line: int = 1) -> str:
        lines = read(self.inside(path)).splitlines(keepends=True)
        size = 0
        for number, line in enumerate(lines[start_line - 1 :], start_line):
            size += len(line)
            if size > READ_LIMIT and number > start_line:
                part = "".join(lines[start_line - 1 : number - 1])
                return f"{part}[cut here; read on with start_line={number}, of {len(lines)} lines]"
        return "".join(lines[start_line - 1 :]) or "(empty)"

    def write_file(self, path: str, content: str) -> str:
        file = self.inside(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        write(file, content)
        return f"Wrote {len(content)} characters to {path}"

    def edit_file(self, path: str, old: str, new: str) -> str:
        file = self.inside(path)
        text = read(file)
        count = text.count(old)
        if count != 1:
            raise ValueError(f"`old` must appear exactly once in {path}, but appears {count} times")
        write(file, text.replace(old, new))
        return f"Edited {path}"

    def search(self, pattern: str = "", path: str = ".") -> str:
        expression = re.compile(pattern)
        found = []
        for file in self.files(self.inside(path)):
            name = file.relative_to(self.folder)
            if not pattern:
                found.append(str(name))
                continue
            try:
                lines = read(file).splitlines()
            except (UnicodeDecodeError, OSError):
                continue  # not a text file
            found += [
                f"{name}:{n}: {line}" for n, line in enumerate(lines, 1) if expression.search(line)
            ]
        if len(found) > MAX_MATCHES:
            found = [*found[:MAX_MATCHES], f"[{len(found) - MAX_MATCHES} more; narrow the search]"]
        return "\n".join(found) or "Nothing found"

    def files(self, start: Path):
        if start.is_file():
            yield start
        for folder, subfolders, names in os.walk(start):
            subfolders[:] = sorted(
                name for name in subfolders if name[0] != "." and name not in SKIPPED_FOLDERS
            )
            for name in sorted(names):
                file = Path(folder, name)
                if name[0] != "." and file.resolve().is_relative_to(self.folder):
                    yield file

    def run_command(self, command: str) -> str:
        # The output goes to a file and not a pipe. A pipe stays open as long as anything the
        # command started in the background is alive, so reading it to the end could take forever.
        with tempfile.TemporaryFile() as output:
            process = subprocess.Popen(
                command,
                shell=True,
                cwd=self.folder,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # its own process group, so all of it can be stopped
            )
            try:
                ending = f"exit code {process.wait(COMMAND_TIMEOUT)}"
            except subprocess.TimeoutExpired:
                ending = f"stopped after {COMMAND_TIMEOUT} seconds"
            finally:
                stop_group(process)
            output.seek(0)
            text = output.read().decode(errors="replace")
        return f"{text}\n[{ending}]"

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="read_file",
                description="Read a text file. A long file comes in parts; the end of each part "
                "says which start_line to go on with.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative to the working folder"},
                        "start_line": {"type": "integer", "minimum": 1},
                    },
                    "required": ["path"],
                },
                function=self.read_file,
                needs_approval=False,
            ),
            Tool(
                name="search",
                description="Find lines that match a regular expression, as path:line: text. "
                "Without a pattern, list the files. Hidden files are skipped.",
                parameters={
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string", "description": "Python regular expression"},
                        "path": {"type": "string", "description": "File or folder to search in"},
                    },
                },
                function=self.search,
                needs_approval=False,
            ),
            Tool(
                name="write_file",
                description="Create a file, or replace all of its content. "
                "To change part of a file, use edit_file.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative to the working folder"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
                function=self.write_file,
            ),
            Tool(
                name="edit_file",
                description="Replace one piece of text in a file. `old` must match the file "
                "exactly and appear once, so include enough of the lines around it.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative to the working folder"},
                        "old": {"type": "string"},
                        "new": {"type": "string"},
                    },
                    "required": ["path", "old", "new"],
                },
                function=self.edit_file,
            ),
            Tool(
                name="run_command",
                description="Run a shell command in the working folder and get its output and "
                f"exit code. It is stopped after {COMMAND_TIMEOUT} seconds, and so is anything "
                "it leaves running in the background.",
                parameters={
                    "type": "object",
                    "properties": {"command": {"type": "string"}},
                    "required": ["command"],
                },
                function=self.run_command,
            ),
        ]


# newline="" keeps Windows line endings as they are. Without it, editing one line would
# rewrite every line ending in the file.


def read(file: Path) -> str:
    with file.open(encoding="utf-8", newline="") as stream:
        return stream.read()


def write(file: Path, text: str) -> None:
    with file.open("w", encoding="utf-8", newline="") as stream:
        stream.write(text)


def stop_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # everything had already ended
    process.wait()

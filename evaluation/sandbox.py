"""Where the models' commands run, and afterwards the code they wrote."""

import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
RUNS = PROJECT / "runs"
ONE = PROJECT / "evaluation" / "one.py"
SERVERS = RUNS / "servers"  # a virtual environment with the MCP server of the "meeting" task


def sandbox(folder: Path) -> list[str]:
    command = ["bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--new-session"]
    readable = ["/usr", "/etc/ssl", "/etc/ca-certificates", "/etc/resolv.conf"]
    # The virtual environments link to a Python that uv may have installed in the home folder.
    python = Path(os.readlink(PROJECT / ".venv" / "bin" / "python")).parent.parent
    readable += [python, PROJECT / ".venv", PROJECT / "mini_harness", ONE, SERVERS]
    for path in readable:
        command += ["--ro-bind-try", str(path), str(path)]
    for name in ("bin", "sbin", "lib", "lib64"):
        command += ["--symlink", f"usr/{name}", f"/{name}"]
    command += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/tmp/home"]
    command += ["--bind", str(folder), "/work", "--chdir", "/work", "--clearenv"]
    command += ["--setenv", "HOME", "/tmp/home", "--setenv", "PATH", "/usr/bin:/bin"]
    command += ["--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
    return command

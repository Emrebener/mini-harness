import os
import signal
import subprocess
from pathlib import Path


def stop_session(process: subprocess.Popen) -> None:
    """End a process and everything in its session, if it was started with start_new_session.

    That is everything it started, except a program that opens a session of its own, as daemons
    do. Stopping the process group is not enough: `timeout 60 make` moves to a new group.
    """
    for pid in running():
        try:
            if os.getsid(pid) == process.pid:
                os.kill(pid, signal.SIGKILL)
        except OSError:
            pass  # it has just ended, or it belongs to someone else
    process.wait()


def running() -> list[int]:
    if Path("/proc/self").exists():
        return [int(entry.name) for entry in Path("/proc").iterdir() if entry.name.isdigit()]
    listing = subprocess.run(["ps", "-A", "-o", "pid="], capture_output=True, text=True, check=True)
    return [int(pid) for pid in listing.stdout.split()]

import os
import signal
import subprocess


def stop_group(process: subprocess.Popen) -> None:
    """End a process and everything it started, if it was started with start_new_session."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # everything had already ended
    process.wait()

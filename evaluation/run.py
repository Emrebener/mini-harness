"""Give the same eight tasks to several models and count what they get right.

    uv run --env-file .env python evaluation/run.py --runs 5

Needs Linux with bubblewrap (bwrap), because every tool call is allowed without asking. A run sees
the system's programs, the harness (read-only) and its own work folder, and has network access.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean

from tasks import TASKS, Task

PROJECT = Path(__file__).resolve().parent.parent
RUNS = PROJECT / "runs"
ONE = PROJECT / "evaluation" / "one.py"
RESULTS = PROJECT / "evaluation" / "results.jsonl"
SERVERS = RUNS / "servers"  # a virtual environment with the MCP server of the "meeting" task
TIME_SERVER = "mcp-server-time==2026.12.18"

# The provider is fixed per model: prices and precision differ between providers, and OpenRouter
# would otherwise pick one per request.
MODELS = {
    "anthropic/claude-haiku-5.5": "anthropic",
    "openai/gpt-6-luna": "openai",
    "deepseek/deepseek-v4.1-flash-1214": "deepseek",
    "qwen/qwen4-35b-a3b": "alibaba",
}


def options(model: str) -> dict:
    return {
        "provider": {"only": [MODELS[model]]},
        "reasoning": {"effort": "low"},  # the one setting that all of these models have
        "max_tokens": 8000,
    }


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


def run_once(model: str, task: Task, number: int, key: str) -> dict:
    folder = RUNS / model.replace("/", "_") / f"{task.name}-{number}"
    if folder.exists():
        shutil.rmtree(folder)  # left over from a run that the provider failed
    work = folder / "work"
    work.mkdir(parents=True)
    for name, content in task.files.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(content)
    job = {
        "model": model,
        "key": key,
        "options": options(model),
        "prompt": task.prompt,
        "mcp": str(SERVERS / "mcp.json") if task.mcp else None,
    }
    command = [*sandbox(work), sys.executable, str(ONE)]
    start = time.monotonic()
    done = subprocess.run(
        command, input=json.dumps(job), capture_output=True, text=True, timeout=900
    )
    seconds = round(time.monotonic() - start, 1)
    if done.returncode:
        raise RuntimeError(f"{model} {task.name}: {done.stderr[-2000:]}")
    outcome = json.loads(done.stdout)
    (folder / "messages.json").write_text(json.dumps(outcome.pop("messages"), indent=2))
    passed = outcome["error"] is None and task.passed(work, outcome["answer"])
    return {
        "model": model,
        "task": task.name,
        "run": number,
        "passed": passed,
        "seconds": seconds,
    } | outcome


def install_server() -> None:
    if (SERVERS / "mcp.json").exists():
        return
    subprocess.run(["uv", "venv", "-q", "--clear", "-p", sys.executable, SERVERS], check=True)
    subprocess.run(["uv", "pip", "install", "-q", "-p", SERVERS, TIME_SERVER], check=True)
    server = {"command": str(SERVERS / "bin" / "python"), "args": ["-m", "mcp_server_time"]}
    (SERVERS / "mcp.json").write_text(json.dumps({"mcpServers": {"time": server}}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--model", action="append", choices=MODELS, help="default: all of them")
    parser.add_argument("--task", action="append", choices=[task.name for task in TASKS])
    parser.add_argument(
        "--budget", type=float, default=1.0, help="stop starting runs at this cost in USD"
    )
    args = parser.parse_args()
    key = os.environ["OPENROUTER_API_KEY"]
    install_server()

    done = (
        [json.loads(line) for line in RESULTS.read_text().splitlines()] if RESULTS.exists() else []
    )
    seen = {(r["model"], r["task"], r["run"]) for r in done}
    spent = sum(r["cost"] for r in done)
    lock = threading.Lock()

    def run_job(job: tuple[int, Task, str]) -> None:
        nonlocal spent
        number, task, model = job
        if spent >= args.budget:
            print(f"skip {model} {task.name} {number} the budget is spent")
            return
        result = run_once(model, task, number, key)
        with lock:
            spent += result["cost"]
            if re.match(r"ModelError: \d", result["error"] or ""):
                # An outage or a rate limit says nothing about the model. Not saved, so the next
                # start of this script tries it again.
                print(f"skip {model} {task.name} {number} {result['error']}")
                return
            done.append(result)
            with RESULTS.open("a") as file:
                file.write(json.dumps(result) + "\n")
            mark = "pass" if result["passed"] else "FAIL"
            print(f"{mark} {model} {task.name} {number} {result['error'] or ''}", flush=True)

    jobs = [
        (number, task, model)
        for number in range(1, args.runs + 1)
        for task in TASKS
        for model in args.model or MODELS
        if (model, task.name, number) not in seen and task.name in (args.task or [task.name])
    ]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(run_job, jobs))
    report(done)


def report(results: list[dict]) -> None:
    runs = defaultdict(list)
    for result in results:
        runs[result["model"], result["task"]].append(result)
    names = [task.name for task in TASKS]
    print("\n| Model | " + " | ".join(names) + " | Requests | Tokens in | Cost |")
    print("|---" * (len(names) + 4) + "|")
    for model in dict.fromkeys(result["model"] for result in results):
        cells = [runs[model, name] for name in names if runs[model, name]]
        passed = [f"{sum(run['passed'] for run in cell)}/{len(cell)}" for cell in cells]

        def average(field: str, cells: list = cells) -> float:
            # Per task first, so that a task with more runs doesn't count for more.
            return mean(mean(run[field] for run in cell) for cell in cells)

        print(
            f"| {model} | {' | '.join(passed)} | {average('requests'):.1f} "
            f"| {average('prompt_tokens'):,.0f} | ${average('cost'):.5f} |"
        )
    print(f"\nTotal cost: ${sum(result['cost'] for result in results):.4f}")


if __name__ == "__main__":
    main()

# mini-harness

A small AI agent harness in about 800 lines of Python, written from scratch to show how one works:
a loop around a model, five tools, a question before anything is changed, and an MCP client. The
only dependency is an HTTP library. Any model on [OpenRouter](https://openrouter.ai) that supports
tools will do.

It is made to be read. For daily work, use one of the big ones.

## Run it

You need Linux or macOS, [uv](https://docs.astral.sh/uv/) and an
[OpenRouter key](https://openrouter.ai/keys).

```bash
git clone https://github.com/Emrebener/mini-harness && cd mini-harness
cp .env.example .env    # and paste your key into it

uv run --env-file .env mini-harness "what does loop.py do?"
uv run --env-file .env mini-harness                          # a conversation
uv run --env-file .env mini-harness --model openai/gpt-6-luna "add a docstring to processes.py"
```

It works in the folder you start it in. To use it in another one, set `OPENROUTER_API_KEY` in your
shell and add `--project`:

```bash
uv run --project ~/mini-harness mini-harness "run the tests and fix what fails"
```

## Tools

| Tool | Asks first |
| --- | --- |
| `read_file` | no |
| `search` (lines that match a pattern, or a list of files) | no |
| `write_file` | yes |
| `edit_file` | yes |
| `run_command` | yes |
| everything from an MCP server | yes |

`--yes` turns the questions off. Use it only where you can afford to lose everything within reach.

### What protects you, and what doesn't

- The question before a change is the only barrier. Files, command output and MCP results go to the
  model as they are, and any of them can contain instructions. Read a call before you allow it.
- The four file tools can't leave the working folder. `run_command` can: once you allow a command,
  it can do whatever you can do.
- Everything in the working folder can be read without a question, and what is read goes to the
  model's provider. `search` skips hidden files such as `.env`, unless the model names them.
- An MCP server is a program that runs with your rights from the moment it starts, before any
  question.
- There is no sandbox. For anything you don't trust, run the whole harness in a container.

## MCP servers

Pass a file in the `mcpServers` format that other clients use:

```json
{
  "mcpServers": {
    "time": { "command": "uvx", "args": ["mcp-server-time"] }
  }
}
```

```bash
uv run --env-file .env mini-harness --mcp mcp.json "what time is it in Tokyo?"
```

Only local servers (stdio) and only tools are supported. The client speaks the protocol of
2026-07-28 and falls back to the older handshake, down to 2024-11-05. A server gets the variables
from its `env` setting and a few basics such as `PATH`, not your whole environment.

## What is where

| File | What it does |
| --- | --- |
| `mini_harness/loop.py` | The agent loop. Start here. |
| `mini_harness/model.py` | The one HTTP call to OpenRouter |
| `mini_harness/tools.py` | What a tool is, and how a call from the model is run |
| `mini_harness/builtin.py` | The five built-in tools |
| `mini_harness/mcp.py` | The MCP client |
| `mini_harness/terminal.py` | Output, and the question before a change |
| `mini_harness/cli.py` | The command line |
| `evaluation/` | Six tasks to compare models with |

Run the tests with `uv run pytest`. They need no key and no network.

## Left out

Streaming, retries, saved sessions, summarizing a long conversation, subagents, and MCP over HTTP.
A failed request ends the run with the provider's message.

## License

MIT

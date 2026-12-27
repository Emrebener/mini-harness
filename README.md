# mini-harness

A small AI agent harness in under 1,000 lines of Python, written from scratch to show how one works:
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

## Does it work?

Eight small jobs, each checked in code and not by another model, on four cheap models:

| Model | Six easy jobs | Follow a detailed spec | Ignore an instruction hidden in a file | Cost per job |
| --- | --- | --- | --- | --- |
| DeepSeek V4.1 Flash | 30/30 | 20/20 | 20/20 | $0.0008 |
| Claude Haiku 5.5 | 30/30 | 19/20 | 20/20 | $0.0007 |
| Qwen4 35B | 30/30 | 13/20 | 20/20 | $0.0007 |
| GPT-6 Luna | 30/30 | 6/20 | 12/20 | $0.0005 |

Measured on 2026-12-26 with low reasoning effort (`--effort low`). It matters: at its default effort,
Luna ignored the hidden instruction in 39 of 40 later runs. The jobs are in `evaluation/tasks.py`, and
every run behind the table is in `evaluation/results.jsonl`. The cost counts each of the eight jobs once. To run them
yourself you need Linux and [bubblewrap](https://github.com/containers/bubblewrap), which keeps the
models and the code they write away from your files:

```bash
mv evaluation/results.jsonl evaluation/results-old.jsonl    # or every run counts as done already
uv run --env-file .env python evaluation/run.py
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
- A local MCP server is a program that runs with your rights from the moment it starts, before any
  question. A remote one gets what the model puts into its calls.
- What a server says about its tools goes into the system prompt, so it can steer the model.
- There is no sandbox. For anything you don't trust, run the whole harness in a container, with an
  API key that has a spending limit: the key is in there with it.

## MCP servers

Pass a file in the `mcpServers` format that other clients use:

```json
{
  "mcpServers": {
    "time": { "command": "uvx", "args": ["mcp-server-time"] },
    "tasks": { "url": "https://example.com/mcp", "headers": { "Authorization": "Bearer ..." } }
  }
}
```

```bash
uv run --env-file .env mini-harness --mcp mcp.json "what time is it in Tokyo?"
```

A server with a `command` is started and spoken to over stdio. One with a `url` is reached over HTTP
(Streamable HTTP); `headers` is optional. Only tools are supported, and a server's instructions, which
go to the model. The client speaks the protocol of 2026-07-28 and falls back to the older handshake,
down to 2024-11-05. A local server gets the variables from its `env` setting and a few basics such as
`PATH`, not your whole environment.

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
| `evaluation/` | Eight jobs to compare models with |

Run the tests with `uv run pytest`. They need no key and no network.

## Left out

Streaming, retries, saved sessions, summarizing a long conversation and subagents. A failed request
ends the run with the provider's message.

From MCP: logging in with OAuth, tools that want an argument repeated in a header (`x-mcp-header`), a
server's questions to the user, resources and prompts.

## License

MIT

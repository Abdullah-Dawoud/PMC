<div align="center">

# PMC: Project Memory Core

**Long-term memory for your software project, for you and your coding assistant.**

PMC remembers what was decided (and what was rejected), the lessons from problems you already solved,
why unusual code is the way it is, your project's conventions, and what you are working on right now.
It serves all of that to any coding assistant through the [Model Context Protocol](https://modelcontextprotocol.io),
and to you through a simple CLI.

[![CI](https://github.com/Abdullah-Dawoud/PMC/actions/workflows/ci.yml/badge.svg)](https://github.com/Abdullah-Dawoud/PMC/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue)](https://www.python.org)
[![MCP](https://img.shields.io/badge/MCP-server-7c3aed)](https://modelcontextprotocol.io)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-261230)](https://github.com/astral-sh/ruff)

[Why](#the-problem) ·
[Features](#features) ·
[Install](#install) ·
[Connect your assistant](#connect-it-to-your-assistant) ·
[Tools](#what-the-assistant-gets) ·
[CLI](#cli) ·
[How it works](#how-per-project-memory-works) ·
[FAQ](#faq)

</div>

---

## The problem

Every new chat with a coding assistant starts from zero. The assistant does not know that:

- you **already tried MongoDB and dropped it** because joins were painful, so it suggests MongoDB again;
- that odd `sleep(2)` in the payment code is **there on purpose** because the gateway rate-limits, so it "cleans it up";
- you spent an afternoon last month on **the same S3 403 error**, and you know exactly what fixes it;
- your project uses **snake_case, RFC 7807 errors and pytest in `tests/`**, so it writes something else;
- you are in the middle of **the refunds feature**, so it has to rediscover the context every time.

You end up repeating yourself, re-explaining old decisions, and reviewing changes that undo work you did on purpose.
Notes in a README or a long instructions file help a little, but they are not searchable, they go stale, and nothing
checks a new suggestion against them.

## The solution

PMC gives each project a small, structured, searchable memory that lives **inside the project folder** and that your
assistant reads and writes through MCP tools:

```text
You:        "Let's switch the database to MongoDB."
Assistant:  check_suggestion("switch the database to MongoDB")
PMC:        CONFLICT with D1 "Use PostgreSQL": MongoDB was rejected because joins were painful.
Assistant:  "We decided against MongoDB in D1 because of joins. Do you want to revisit that decision?"
```

At the start of a task the assistant calls `get_briefing` and gets one page with the goal, the current feature, the
active decisions, the conventions and the most useful lessons. At the end it stores what was learned. Next session,
nothing is lost.

## Features

| | What you get |
|---|---|
| **Decisions** | Record a decision with the options you rejected and why. `check_suggestion` catches a proposal that contradicts a decision. Decisions can be superseded, edited, retired and restored, and history is kept. |
| **Lessons** | Problem, solution, what worked, what failed, tags. Near-duplicates are flagged. Lessons that get applied often rank first. |
| **Why-notes** | Explain a piece of code, anchored to a symbol and/or a line range. Notes **follow the code** when lines move, and tell you when the code changed or disappeared (`ok`, `moved`, `changed`, `stale`, `file_missing`). |
| **Conventions** | `scan_project` detects languages, frameworks, domain, package manager, test and lint tools, and style (naming, quotes, indentation, semicolons, type hints, docstrings, line length, test layout, line endings) for Python, JS/TS and C-like languages. Conventions you set by hand always win over detected ones. |
| **Context** | Description, goal, current feature, key files, notes, domain and detected stack. |
| **Briefing** | One Markdown page with everything an assistant needs before it starts working. |
| **Search** | Full-text search (SQLite FTS5) across all memory. |
| **Sharing** | Export to JSON or Markdown, commit it, and teammates import it. Imports merge and skip duplicates. |

And the boring-but-important parts:

- **One SQLite file per project** (`<project>/.pmc/memory.db`). No server to run, no account, no cloud, nothing leaves your machine.
- **Projects never mix.** Each project has its own memory, even with one global MCP setup.
- **Standard-library core.** Only the MCP server needs the `mcp` package (the official Python SDK; 1.10+ and 2.x are both supported).
- Works with **any MCP client**: Claude Code, Claude Desktop, Cursor, VS Code, Windsurf and others.
- Linux, macOS and Windows, Python 3.10+.

## Install

PMC needs **Python 3.10 or newer**. Pick one of these.

**With [uv](https://docs.astral.sh/uv/) (recommended).** Installs the `pmc` and `pmc-mcp` commands in an isolated environment:

```bash
uv tool install git+https://github.com/Abdullah-Dawoud/PMC
```

**With pipx:**

```bash
pipx install git+https://github.com/Abdullah-Dawoud/PMC
```

**With pip:**

```bash
pip install git+https://github.com/Abdullah-Dawoud/PMC
```

**From a clone** (for development):

```bash
git clone https://github.com/Abdullah-Dawoud/PMC
cd PMC
pip install -e ".[dev]"
```

Check that it worked:

```bash
pmc --version
pmc-mcp --help
```

> **No install at all?** With uv you can run the server straight from GitHub:
> `uvx --from git+https://github.com/Abdullah-Dawoud/PMC pmc-mcp`

## Quick start

```bash
cd your-project
pmc init                                        # create .pmc/ and scan the codebase
pmc context --goal "Launch the beta" --feature "Refunds"
pmc decide "Use PostgreSQL" --what "PostgreSQL 16" --reason "Relational data, strong joins" \
    --rejected "MongoDB:joins were painful" --category architecture
pmc check "let's move to MongoDB"               # CONFLICT with D1 (exit code 2)
pmc brief                                       # what your assistant will see
```

```text
[CONFLICT] D1 'Use PostgreSQL' chose: PostgreSQL 16
           and rejected 'MongoDB': joins were painful
```

Then connect the MCP server to your assistant (next section) and ask it to *"start a session with project memory"*.

## Connect it to your assistant

PMC runs as a local MCP server over **stdio**. Your client starts it when needed; you never run it by hand.

The server works on **the project it is started in**: `PMC_PROJECT` if set, otherwise the nearest folder (going up
from the current directory) that has `.pmc/memory.db` or `.git`. Tools that start servers in your project folder
(Claude Code, Cursor, VS Code) need no extra settings. Desktop apps do not, so for those you set `PMC_PROJECT`.

### Claude Code

```bash
cd your-project

# Only this project
claude mcp add pmc -- pmc-mcp

# Every project on your machine (each project still gets its own memory)
claude mcp add --scope user pmc -- pmc-mcp

# Share the setup with your team through a committed .mcp.json
claude mcp add --scope project pmc -- pmc-mcp
```

Without installing anything first:

```bash
claude mcp add --scope user pmc -- uvx --from git+https://github.com/Abdullah-Dawoud/PMC pmc-mcp
```

Check it with `claude mcp list`, or `/mcp` inside a session.

### Claude Desktop

Open **Settings → Developer → Edit Config**, or edit the file directly:

| OS | Config file |
|---|---|
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |

Add PMC under `mcpServers`, then fully quit and reopen Claude Desktop:

```json
{
  "mcpServers": {
    "pmc": {
      "command": "pmc-mcp",
      "env": { "PMC_PROJECT": "/absolute/path/to/your-project" }
    }
  }
}
```

If the app cannot find `pmc-mcp`, use its full path (`which pmc-mcp` on macOS/Linux, `where pmc-mcp` on Windows),
or let uv fetch it:

```json
{
  "mcpServers": {
    "pmc": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Abdullah-Dawoud/PMC", "pmc-mcp"],
      "env": { "PMC_PROJECT": "/absolute/path/to/your-project" }
    }
  }
}
```

Memory for several projects in Claude Desktop? Add one entry per project (`pmc-shop`, `pmc-blog`, ...), each with
its own `PMC_PROJECT`.

### Cursor

Create `.cursor/mcp.json` in your project (or `~/.cursor/mcp.json` for all projects):

```json
{
  "mcpServers": {
    "pmc": { "command": "pmc-mcp" }
  }
}
```

### VS Code (Copilot agent mode)

Create `.vscode/mcp.json` in your project:

```json
{
  "servers": {
    "pmc": { "type": "stdio", "command": "pmc-mcp" }
  }
}
```

### Any other MCP client

Use `pmc-mcp` as the command (stdio). Set `PMC_PROJECT` if the client does not start servers in your project folder.

### Over HTTP

For clients that connect to a URL instead of starting a process:

```bash
pmc-mcp --transport streamable-http --host 127.0.0.1 --port 8765 --project /path/to/your-project
# endpoint: http://127.0.0.1:8765/mcp
```

Keep it on `127.0.0.1`: the HTTP transport has no authentication.

## What the assistant gets

The server also sends **instructions** that tell the assistant when to use each tool, so most clients start using
PMC without extra prompting.

### Tools

| Tool | Purpose | Read-only |
|---|---|:-:|
| `get_briefing` | Everything to know before working. Call it at the start of a task. | ✓ |
| `search_memory` | Full-text search across all memory | ✓ |
| `get_item` | Full detail of an item: `D3`, `L2`, `W5`, `C1` | ✓ |
| `record_decision` | Record a decision with rejected alternatives; `supersedes` replaces an old one | |
| `list_decisions` | List decisions by category or status | ✓ |
| `check_suggestion` | Does an idea contradict a decision, a convention or the domain? Also returns related lessons | ✓ |
| `record_lesson` | Save a problem and its solution, what worked and what failed | |
| `recall_lessons` | Find lessons by text or tags | ✓ |
| `mark_lesson_applied` | Count a lesson as used again (ranks it higher) | |
| `add_why_note` | Explain why a piece of code exists, anchored to a symbol and/or lines | |
| `explain_code` | Get the why-notes for a file, line or symbol | ✓ |
| `check_why_notes` | Find notes whose code moved, changed or vanished; `refresh` re-anchors them | |
| `add_convention` | Set a convention by hand (always wins over detected ones) | |
| `list_conventions` | List conventions | ✓ |
| `scan_project` | Detect stack, domain and code style | |
| `set_context` / `get_context` | Goal, current feature, key files, notes, domain | |
| `update_item` | Edit any item | |
| `retire_item` | Stop enforcing an item but keep it as history | |
| `forget_item` | Delete an item permanently | |

### Resources

`pmc://briefing`, `pmc://context`, `pmc://decisions`, `pmc://conventions`, `pmc://item/{id}`

### Prompts

- **`start_session`** loads the memory before a task (optionally with the task description).
- **`wrap_up_session`** asks the assistant to store the decisions, lessons and why-notes from the conversation.

## CLI

Everything the assistant can do, you can do from the terminal.

```bash
pmc init                                       # create memory + scan
pmc info                                       # where the memory lives and what is in it
pmc brief                                      # the briefing

# Context
pmc context                                    # show
pmc context --goal "Launch beta" --feature "Refunds"

# Decisions
pmc decide "Use PostgreSQL" --what "PostgreSQL 16" --reason "Relational data" \
    --rejected "MongoDB:joins were painful" "SQLite:no concurrent writers" --category architecture
pmc decisions
pmc check "let's move to mongo"                # exit code 2 on conflict, handy in scripts and git hooks

# Lessons
pmc learn --problem "S3 upload returns 403" --solution "Add the bucket policy" --tags aws,s3
pmc recall upload 403
pmc applied L1

# Why-notes
pmc why-add src/pay.py --symbol charge --why "Gateway rate-limits; keep the 2s back-off" --decision D1
pmc why src/pay.py --line 42
pmc why-check --refresh                        # re-anchor notes whose code moved

# Conventions
pmc scan                                       # detect stack and conventions
pmc convention api.errors "RFC 7807 problem+json"
pmc conventions

# Any item
pmc search postgres
pmc show D1
pmc edit D1 reasoning="Relational data and reporting"
pmc retire D1 --by D4                          # superseded by D4, kept as history
pmc restore D1
pmc forget D1                                  # permanent

# Sharing
pmc export                                     # .pmc/memory.json
pmc export --format markdown                   # .pmc/MEMORY.md
pmc import teammate-memory.json                # merge, duplicates skipped

# Server
pmc serve                                      # same as pmc-mcp
```

Every command accepts `--json` (machine-readable output) and `--project PATH`.

### Example: stop commits that contradict a decision

```bash
#!/bin/sh
# .git/hooks/commit-msg
pmc check "$(cat "$1")" || { echo "This commit contradicts a recorded decision (see above)."; exit 1; }
```

## How per-project memory works

```text
your-project/
├── .git/
├── .pmc/
│   ├── memory.db        all memory for this project (SQLite, ignored by git)
│   ├── .gitignore       created automatically, keeps the database out of git
│   └── memory.json      optional: output of `pmc export`, commit it to share
└── src/ ...
```

1. **Finding the project.** In this order: `--project` (or the `project` argument), the `PMC_PROJECT` environment
   variable, the nearest folder upwards with `.pmc/memory.db`, the nearest folder upwards with `.git`,
   `CLAUDE_PROJECT_DIR` (set by Claude Code), and finally the current directory.
2. **One database per project.** The memory is `<project>/.pmc/memory.db` (override with `PMC_DB`). One user-wide
   MCP setup still gives every project its own memory, because the server is started inside each project.
3. **Short ids.** Decisions are `D1, D2...`, lessons `L1...`, why-notes `W1...`, conventions `C1...`. Use them
   everywhere: `pmc show D3`, `get_item("W5")`, links between items.
4. **History, not deletion.** Superseding or retiring an item keeps it, marked inactive, so you can always see what
   changed and why. Only `forget` deletes.
5. **Why-notes that follow the code.** A note stores the symbol name, the line range and a fingerprint of the code.
   When lines move, PMC finds the code again. When the code itself changes or disappears, the note is reported
   instead of silently becoming wrong.
6. **Schema versioning.** The database carries a schema version and is migrated forward automatically.

## Configuration

| Variable | Meaning |
|---|---|
| `PMC_PROJECT` | Project root (overrides auto-detection) |
| `PMC_DB` | Database file (default `<project>/.pmc/memory.db`) |

`pmc-mcp` options: `--project`, `--db`, `--transport {stdio,streamable-http,sse}`, `--host`, `--port`.

## Use it from Python

```python
from pmc import Memory

m = Memory(project="path/to/project")
m.record_decision(
    "Use PostgreSQL",
    "PostgreSQL 16",
    reasoning="Relational data",
    alternatives=[{"option": "MongoDB", "why_rejected": "joins were painful"}],
)
print(m.check("move to mongodb")["conflicts"])
print(m.briefing())
```

## Upgrading from PMC 1.x

PMC 1.x kept a single global database at `~/.pmc/pmc.db`. Bring its content into the current project with:

```bash
pmc import --legacy
```

The 1.x command names (`search`, `validate`, `why-explain`, `detect`, `detect-domain`, `personality`, `dna`,
`show-context`) still work as aliases.

## Roadmap

- [ ] Publish to PyPI (`pip install project-memory-core`)
- [ ] Optional semantic search next to full-text search
- [ ] Deeper scanners for Go, Rust, Java/Kotlin and C#
- [ ] Ready-made hook recipes: briefing at session start, wrap-up at the end
- [ ] Shared team memory without going through export/import
- [ ] A small local web viewer to browse and edit memory
- [ ] Import from existing ADR folders (`docs/adr/*.md`)

Ideas and votes are welcome in the [issues](https://github.com/Abdullah-Dawoud/PMC/issues).

## FAQ

**Does my code or memory leave my machine?**
No. PMC is a local process that reads and writes one SQLite file in your project. It makes no network calls.

**Should I commit `.pmc/memory.db`?**
No. Binary databases merge badly, and `.pmc/.gitignore` keeps it out. Commit the `pmc export` output
(`.pmc/memory.json`) instead, and teammates run `pmc import .pmc/memory.json`.

**I use one global MCP setup. Will my projects mix?**
No. The server works on the project it is started in, so each project gets its own `.pmc/memory.db`.

**The assistant does not seem to use PMC.**
Check that the server is connected (`/mcp` in Claude Code, the tools menu in Claude Desktop). Then use the
`start_session` prompt, or simply say *"check the project memory first"*.

**Claude Desktop says the server failed to start.**
Usually `pmc-mcp` is not on the app's `PATH`. Use the full path to `pmc-mcp`, or the `uvx` config above. Logs are in
`~/Library/Logs/Claude/` (macOS) or `%APPDATA%\Claude\logs\` (Windows).

**How is this different from an instructions file like `CLAUDE.md` or `.cursorrules`?**
Those files are great for short, stable rules. PMC is for knowledge that grows: dozens of decisions with their
rejected options, lessons, notes tied to specific code. It is searchable and structured, it checks new suggestions
against what was decided, and it tells you when a note no longer matches the code. The two work well together.

**Can I edit or delete what the assistant saved?**
Yes: `pmc edit`, `pmc retire`, `pmc forget`, or the matching MCP tools.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, tests and style. In short:

```bash
pip install -e ".[dev]"
python -m pytest
ruff check . && ruff format --check .
```

| File | Role |
|---|---|
| `pmc/db.py` | SQLite storage, schema versioning, full-text search |
| `pmc/memory.py` | The memory engine: decisions, lessons, why-notes, conventions, context, briefing |
| `pmc/anchors.py` | Keeping why-notes attached to code that moves |
| `pmc/scanner.py` | Codebase scan: stack, domain, conventions |
| `pmc/server.py` | MCP server: tools, resources, prompts |
| `pmc/cli.py` | Command-line interface |
| `pmc/config.py` | Project and database discovery |

## License

[MIT](LICENSE) © Abdalla Dawoud

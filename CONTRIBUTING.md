# Contributing to PMC

Thanks for your interest in improving PMC! Bug reports, ideas, docs fixes and code are all welcome.

## Ground rules

- Open an issue before a large change, so we can agree on the approach first.
- Keep the core (`pmc/` minus `server.py`) on the Python standard library. New runtime dependencies need a good reason.
- Every behaviour change comes with a test.
- Memory belongs to the user: never add network calls or telemetry.

## Development setup

```bash
git clone https://github.com/Abdullah-Dawoud/PMC
cd PMC
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

## Checks

```bash
python -m pytest                     # the whole suite runs in a few seconds
ruff check .                         # lint
ruff format .                        # format
```

CI runs the tests on Linux, macOS and Windows, on Python 3.10 and 3.13, and against both major versions of the
`mcp` SDK.

## Trying the MCP server locally

```bash
pmc-mcp --project /path/to/some/project                       # stdio
npx @modelcontextprotocol/inspector pmc-mcp --project /path   # interactive inspector
```

## Pull requests

1. Fork the repo and create a branch from `main`.
2. Make your change, with tests.
3. Make sure `pytest` and `ruff` pass.
4. Add a line to `CHANGELOG.md` under **Unreleased**.
5. Open the pull request and describe what changed and why.

## Reporting bugs

Use the [bug report form](https://github.com/Abdullah-Dawoud/PMC/issues/new/choose) and include
`pmc --version`, your OS, your Python version and the MCP client you use.

# Changelog

All notable changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [2.0.0] - 2026-12-11

A full rewrite of PMC as an MCP server plus CLI.

### Added
- MCP server (`pmc-mcp`) with 20 tools, 5 resources and 2 prompts; stdio, streamable HTTP and SSE transports.
- Works with the official MCP Python SDK 1.10+ and 2.x.
- Per-project memory in `<project>/.pmc/memory.db`, with automatic project discovery.
- Full-text search (SQLite FTS5) across all memory.
- `check_suggestion` / `pmc check`: catch ideas that contradict recorded decisions or conventions.
- Why-notes anchored to symbols and lines that follow code when it moves, with `ok` / `moved` / `changed` /
  `stale` / `file_missing` status.
- Codebase scanner for stack, domain and style conventions (Python, JS/TS, C-like languages).
- Edit, retire, restore and forget for every item; superseded decisions keep their history.
- Duplicate detection for decisions and lessons.
- Export to JSON and Markdown, import with merge.
- `pmc import --legacy` to bring in a PMC 1.x database.
- Versioned database schema with forward migrations.

### Changed
- Memory is stored per project instead of in one global database.

## [1.0.0]

- First version: a command-line decision log, lessons, why-notes, personality and context on one global SQLite
  database.

[Unreleased]: https://github.com/Abdullah-Dawoud/PMC/compare/v2.0.0...HEAD
[2.0.0]: https://github.com/Abdullah-Dawoud/PMC/releases/tag/v2.0.0

"""PMC as an MCP server.

Run it with ``pmc-mcp`` (stdio, what Claude Code / Claude Desktop / Cursor expect) or
``pmc-mcp --transport streamable-http --port 8765`` to serve it over HTTP.

Works with the MCP Python SDK 2.x (``MCPServer``) and falls back to 1.x (``FastMCP``).
"""

from __future__ import annotations

import argparse
import functools
import json
import logging
import sys
from typing import Any, Literal

from typing_extensions import TypedDict

from . import __version__
from .memory import Memory, NotFound

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp_types import ToolAnnotations

    MCP_SDK2 = True
except ImportError:  # pragma: no cover - SDK 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore[no-redef]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[no-redef]
    from mcp.types import ToolAnnotations  # type: ignore[no-redef]

    MCP_SDK2 = False

log = logging.getLogger("pmc")

INSTRUCTIONS = """\
PMC (Project Memory Core) is this project's long-term memory: decisions and the
options that were rejected, lessons from past problems, why-notes attached to code,
coding conventions, and the current goal.

How to use it:
- At the start of a task call get_briefing once, and respect what it says.
- Before proposing a library, tool, pattern or architecture change, call
  check_suggestion. If it reports a conflict, tell the user about the earlier
  decision instead of silently going against it.
- Before editing a file, call explain_code for it (or the line/symbol you change).
- When the user settles a choice, call record_decision with the rejected
  alternatives and why. When a bug or problem gets solved, call record_lesson.
  When code looks odd on purpose, call add_why_note so nobody "fixes" it later.
- Use search_memory to answer "why did we...?" questions.
- Ids look like D3 (decision), L2 (lesson), W5 (why-note), C1 (convention).
- Prefer retire_item (keeps history) over forget_item (permanent).
"""

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
EDIT = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)
DELETE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)

Kind = Literal["decision", "lesson", "why", "convention"]


class Alternative(TypedDict):
    """An option that was considered and rejected."""

    option: str
    why_rejected: str


def _friendly_errors(fn):
    """Turn expected failures into tool errors the model can read and act on."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, NotFound, FileNotFoundError, KeyError) as exc:
            raise ToolError(str(exc).strip("'\"")) from exc

    return wrapper


def build_server(memory: Memory) -> Any:
    """Create the MCP server bound to one project's memory."""
    kwargs: dict[str, Any] = {"instructions": INSTRUCTIONS}
    if MCP_SDK2:
        kwargs.update(version=__version__, title="PMC - Project Memory Core")
    mcp = _Server("pmc", **kwargs)
    m = memory

    def tool(annotations: ToolAnnotations, title: str):
        def register(fn):
            mcp.tool(title=title, annotations=annotations)(_friendly_errors(fn))
            return fn

        return register

    # ------------------------------------------------------------- overview
    @tool(READ, "Project briefing")
    def get_briefing(max_items: int = 15) -> str:
        """Everything to know before working on this project, as Markdown: goal and context,
        active decisions with rejected options, conventions, top lessons and why-note hot spots.
        Call once at the start of a task."""
        return m.briefing(max_items=max_items or None)

    @tool(READ, "Search project memory")
    def search_memory(query: str, kinds: list[Kind] | None = None, include_inactive: bool = False, limit: int = 20) -> dict[str, Any]:
        """Full-text search across decisions, lessons, why-notes and conventions.
        Returns short summaries with ids; call get_item for full detail.
        include_inactive also returns superseded/retired items (history)."""
        results = m.search(query, kinds=kinds, include_inactive=include_inactive, limit=limit)
        return {"query": query, "count": len(results), "results": results}

    @tool(READ, "Get item")
    def get_item(id: str) -> dict[str, Any]:
        """Full detail of one item by id (D3, L2, W5, C1). Why-notes include where their code is now."""
        return m.get(id)

    # ------------------------------------------------------------ decisions
    @tool(WRITE, "Record decision")
    def record_decision(
        title: str,
        decision: str,
        reasoning: str = "",
        category: str = "general",
        alternatives: list[Alternative] | None = None,
        tags: list[str] | None = None,
        participants: list[str] | None = None,
        supersedes: str | None = None,
    ) -> dict[str, Any]:
        """Save a decision the user made, with the options that were rejected and why.
        category: e.g. architecture, library, api, data, ui, process, security.
        supersedes: id of an earlier decision this one replaces (it becomes 'superseded').
        The result may include warnings if this conflicts with or duplicates an earlier decision."""
        return m.record_decision(title, decision, reasoning, category, alternatives, tags, participants, supersedes)

    @tool(READ, "List decisions")
    def list_decisions(
        status: Literal["active", "superseded", "retired", "all"] = "active", category: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        """List decisions, newest first."""
        items = m.list_decisions(status=status, category=category, limit=limit)
        return {"count": len(items), "decisions": items}

    @tool(READ, "Check a suggestion")
    def check_suggestion(suggestion: str) -> dict[str, Any]:
        """Check a proposed change ("switch to MongoDB", "use camelCase", "npm install x") against
        rejected alternatives in past decisions, project conventions and the project domain.
        ok=false means it conflicts: explain the earlier decision to the user before going ahead.
        Also returns related lessons."""
        return m.check(suggestion)

    # -------------------------------------------------------------- lessons
    @tool(WRITE, "Record lesson")
    def record_lesson(
        problem: str,
        solution: str,
        what_worked: str = "",
        what_failed: str = "",
        tags: list[str] | None = None,
        allow_duplicate: bool = False,
    ) -> dict[str, Any]:
        """Save a lesson after solving a problem so it is not solved from scratch next time.
        If a near-identical lesson exists it is returned instead (duplicate=true)."""
        return m.record_lesson(problem, solution, what_worked, what_failed, tags, allow_duplicate)

    @tool(READ, "Recall lessons")
    def recall_lessons(query: str | None = None, tags: list[str] | None = None, limit: int = 10) -> dict[str, Any]:
        """Find lessons relevant to a problem (by text and/or tags). Without arguments,
        returns the most-applied lessons."""
        items = m.recall_lessons(query=query, tags=tags, limit=limit)
        return {"count": len(items), "lessons": items}

    @tool(WRITE, "Mark lesson applied")
    def mark_lesson_applied(id: str) -> dict[str, Any]:
        """Record that a lesson helped again (ranks it higher in future)."""
        return m.mark_lesson_applied(id)

    # ------------------------------------------------------------ why-notes
    @tool(WRITE, "Add why-note")
    def add_why_note(
        file_path: str,
        why: str,
        what: str = "",
        symbol: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        author: str = "",
        decision_id: str | None = None,
    ) -> dict[str, Any]:
        """Explain why a piece of code is the way it is. Anchor it with a symbol (function/class
        name) and/or a line range; the note follows the code when lines move.
        file_path is relative to the project root. decision_id links it to a decision (D3)."""
        return m.add_why(file_path, why, what, symbol, start_line, end_line, author, decision_id)

    @tool(READ, "Explain code")
    def explain_code(file_path: str, line: int | None = None, symbol: str | None = None) -> dict[str, Any]:
        """Why-notes for a file (optionally only for one line or symbol), with the linked decision
        and where the code is now. location.status: ok, moved, changed, stale, file_missing."""
        notes = m.explain(file_path, line=line, symbol=symbol)
        return {"file_path": file_path, "count": len(notes), "notes": notes}

    @tool(WRITE, "Check why-notes")
    def check_why_notes(file_path: str | None = None, refresh: bool = False) -> dict[str, Any]:
        """Find why-notes whose code moved, changed or disappeared. refresh=true updates the stored
        location of notes whose code moved or changed."""
        return m.check_why_notes(file_path, refresh)

    # ---------------------------------------------------------- conventions
    @tool(WRITE, "Add convention")
    def add_convention(key: str, value: str, category: str = "general", description: str = "", example: str = "") -> dict[str, Any]:
        """Set a project convention, e.g. key="python.function_naming" value="snake_case", or
        key="api.errors" value="RFC 7807 problem+json". Same key replaces the old value.
        Manual conventions are never overwritten by scan_project."""
        return m.add_convention(key, value, category, description, example)

    @tool(READ, "List conventions")
    def list_conventions(category: str | None = None) -> dict[str, Any]:
        """Active conventions (manual and detected)."""
        items = m.list_conventions(category=category)
        return {"count": len(items), "conventions": items}

    @tool(WRITE, "Scan project")
    def scan_project(path: str | None = None, save: bool = True) -> dict[str, Any]:
        """Scan the codebase: languages, frameworks, package manager, test and lint tools, domain,
        and coding conventions (naming, quotes, indentation, semicolons, type hints...).
        save=true stores conventions and the stack in memory. Safe to re-run."""
        return m.scan(path, save)

    # -------------------------------------------------------------- context
    @tool(WRITE, "Set context")
    def set_context(
        description: str | None = None,
        goal: str | None = None,
        current_feature: str | None = None,
        domain: str | None = None,
        related_files: list[str] | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Update what the project is and what is being worked on now. Only the fields you pass
        change; pass "" to clear one. domain overrides the detected one (web, api, game, data,
        ai, mobile, desktop, cli, library)."""
        return m.set_context(
            description=description, goal=goal, current_feature=current_feature, domain=domain, related_files=related_files, notes=notes
        )

    @tool(READ, "Get context")
    def get_context() -> dict[str, Any]:
        """The project's context: description, goal, current feature, domain and detected stack."""
        return m.get_context()

    # ----------------------------------------------------------- management
    @tool(EDIT, "Update item")
    def update_item(id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Edit fields of an item. Editable fields:
        decision: title, decision, reasoning, category, alternatives, tags, participants;
        lesson: problem, solution, what_worked, what_failed, tags;
        why-note: file_path, symbol, start_line, end_line, what, why, author, decision_id;
        convention: key, category, value, description, example."""
        return m.update(id, changes)

    @tool(EDIT, "Retire item")
    def retire_item(id: str, reason: str = "", superseded_by: str | None = None) -> dict[str, Any]:
        """Stop enforcing an item but keep it as history (searchable with include_inactive).
        For decisions, superseded_by marks which decision replaced it."""
        return m.retire(id, reason, superseded_by)

    @tool(DELETE, "Forget item")
    def forget_item(id: str) -> dict[str, Any]:
        """Permanently delete an item. Only when the user asks; prefer retire_item."""
        return m.forget(id)

    # ------------------------------------------------------------ resources
    @mcp.resource(
        "pmc://briefing",
        name="briefing",
        title="Project briefing",
        mime_type="text/markdown",
        description="Markdown summary of the project's memory",
    )
    def briefing_resource() -> str:
        return m.briefing()

    @mcp.resource("pmc://context", name="context", title="Project context", mime_type="application/json")
    def context_resource() -> str:
        return json.dumps(m.get_context(), ensure_ascii=False, indent=2)

    @mcp.resource("pmc://decisions", name="decisions", title="Active decisions", mime_type="application/json")
    def decisions_resource() -> str:
        return json.dumps(m.list_decisions(limit=None), ensure_ascii=False, indent=2)

    @mcp.resource("pmc://conventions", name="conventions", title="Conventions", mime_type="application/json")
    def conventions_resource() -> str:
        return json.dumps(m.list_conventions(), ensure_ascii=False, indent=2)

    @mcp.resource("pmc://item/{item_id}", name="item", title="Memory item", mime_type="application/json")
    def item_resource(item_id: str) -> str:
        return json.dumps(m.get(item_id), ensure_ascii=False, indent=2)

    # -------------------------------------------------------------- prompts
    @mcp.prompt(title="Start a session with project memory")
    def start_session(task: str = "") -> str:
        """Load the project's memory before starting work."""
        text = (
            "Here is this project's memory. Follow its decisions and conventions; if my request "
            "conflicts with one, point it out before changing anything.\n\n" + m.briefing()
        )
        if task:
            text += f"\n\nMy task: {task}\nCheck related lessons and why-notes for the files involved before you start."
        return text

    @mcp.prompt(title="Save what we learned this session")
    def wrap_up_session() -> str:
        """Ask the assistant to store decisions, lessons and why-notes from this conversation."""
        return (
            "Review this conversation and update the project memory with PMC tools:\n"
            "1. record_decision for each choice we settled (include the rejected options and why).\n"
            "2. record_lesson for each problem we solved (what worked, what failed).\n"
            "3. add_why_note for code that is unusual on purpose.\n"
            "4. set_context if the goal or current feature changed.\n"
            "5. check_why_notes with refresh=true if we moved code around.\n"
            "Skip anything already in memory (search_memory first). Then list what you saved."
        )

    return mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pmc-mcp", description="PMC - Project Memory Core MCP server")
    parser.add_argument("--project", help="project root (default: PMC_PROJECT, git root, or current dir)")
    parser.add_argument("--db", help="database file (default: <project>/.pmc/memory.db)")
    parser.add_argument("--transport", choices=["stdio", "streamable-http", "sse"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--version", action="version", version=f"pmc {__version__}")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="pmc: %(message)s")
    memory = Memory(project=args.project, db_path=args.db)
    log.info("project %s, database %s", memory.root, memory.db.path)
    server = build_server(memory)
    try:
        if args.transport == "stdio":
            server.run("stdio")
        elif MCP_SDK2:
            server.run(args.transport, host=args.host, port=args.port)
        else:  # pragma: no cover - SDK 1.x keeps host/port in settings
            server.settings.host, server.settings.port = args.host, args.port
            server.run(args.transport)
    except KeyboardInterrupt:
        pass
    finally:
        memory.close()


if __name__ == "__main__":
    main()

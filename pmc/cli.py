"""PMC command line. Run ``pmc --help`` (or ``python -m pmc --help``)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .memory import Memory, NotFound


# ---------------------------------------------------------------- printing
def _out(args: argparse.Namespace, data: Any, human) -> None:
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        human(data)


def _warn(item: dict) -> None:
    for w in item.get("warnings", []):
        print(f"  ! {w}")


def _print_decision(d: dict) -> None:
    status = (
        ""
        if d["status"] == "active"
        else f" [{d['status'].upper()}" + (f" by {d['superseded_by']}" if d.get("superseded_by") else "") + "]"
    )
    print(f"{d['id']}  {d['title']}  ({d['category']}, {d['created_at'][:10]}){status}")
    print(f"    Decision: {d['decision']}")
    if d["reasoning"]:
        print(f"    Why:      {d['reasoning']}")
    for a in d["alternatives"]:
        print(f"    Rejected: {a['option']}" + (f" - {a['why_rejected']}" if a["why_rejected"] else ""))
    if d.get("tags"):
        print(f"    Tags:     {', '.join(d['tags'])}")


def _print_lesson(l: dict) -> None:
    extra = f"  (applied {l['apply_count']}x)" if l["apply_count"] else ""
    status = "" if l["status"] == "active" else f" [{l['status'].upper()}]"
    print(f"{l['id']}  {l['problem']}{extra}{status}")
    print(f"    Solution: {l['solution']}")
    if l["what_worked"]:
        print(f"    Worked:   {l['what_worked']}")
    if l["what_failed"]:
        print(f"    Failed:   {l['what_failed']}")
    if l["tags"]:
        print(f"    Tags:     {', '.join(l['tags'])}")


def _print_note(n: dict) -> None:
    loc = n.get("location") or {}
    lines = ""
    if loc.get("start_line"):
        lines = (
            f" lines {loc['start_line']}-{loc['end_line']}" if loc.get("end_line") != loc["start_line"] else f" line {loc['start_line']}"
        )
    sym = f" {n['symbol']}" if n.get("symbol") else ""
    print(f"{n['id']}  {n['file_path']}{sym}{lines}  [{loc.get('status', '?')}]")
    if n["what"]:
        print(f"    What: {n['what']}")
    print(f"    Why:  {n['why']}")
    if n.get("author"):
        print(f"    Who:  {n['author']}")
    if n.get("decision"):
        print(f"    Decision: {n['decision']}" + (f" - {n['decision_summary']}" if n.get("decision_summary") else ""))


def _print_convention(c: dict) -> None:
    src = "" if c["source"] == "manual" else f"  (detected, {c['evidence']} samples)"
    print(f"{c['id']}  [{c['category']}] {c['key']} = {c['value']}{src}")
    if c["description"] and c["description"] != f"{c['key']}: {c['value']}":
        print(f"    {c['description']}")


def _print_item(item: dict) -> None:
    {"decision": _print_decision, "lesson": _print_lesson, "why": _print_note, "convention": _print_convention}[item["kind"]](item)


def _print_context(ctx: dict) -> None:
    print(f"Project: {ctx['project']}  ({ctx['root']})")
    for key, label in (("description", "About"), ("goal", "Goal"), ("current_feature", "Feature"), ("notes", "Notes")):
        if ctx.get(key):
            print(f"{label + ':':9}{ctx[key]}")
    print(f"Domain:  {ctx['domain']}" + (f" ({ctx['domain_source']})" if ctx.get("domain_source") else ""))
    if ctx.get("related_files"):
        print(f"Files:   {', '.join(ctx['related_files'])}")
    stack = ctx.get("stack") or {}
    if stack:
        print(
            f"Stack:   {', '.join(list(stack.get('languages') or {})[:5])}"
            + (f" | {', '.join(stack['frameworks'])}" if stack.get("frameworks") else "")
        )


# ---------------------------------------------------------------- commands
def cmd_init(m: Memory, a) -> None:
    result = m.scan(None, save=True)
    if a.json:
        _out(a, {"database": m.db.path, "scan": result}, None)
        return
    print(f"[OK] Memory ready at {m.db.path}")
    _print_scan(result)
    print('\nNext: pmc context --goal "..."   and add the MCP server to your assistant (see README).')


def _print_scan(r: dict) -> None:
    print(f"Scanned {r['files_scanned']} files" + (" (capped)" if r["truncated"] else ""))
    print(f"  Domain:     {r['domain']}")
    if r["languages"]:
        print(f"  Languages:  {', '.join(f'{k} ({v})' for k, v in list(r['languages'].items())[:6])}")
    for key, label in (
        ("frameworks", "Frameworks"),
        ("package_managers", "Packages"),
        ("test_frameworks", "Tests"),
        ("lint_and_format", "Tooling"),
        ("infrastructure", "Infra"),
    ):
        if r[key]:
            print(f"  {label + ':':11} {', '.join(r[key])}")
    if r["conventions"]:
        print("  Conventions:")
        for c in r["conventions"]:
            print(f"    - {c['description']}")
    if r.get("saved"):
        print(f"  Saved: {len(r['saved']['added'])} new, {len(r['saved']['updated'])} updated")


def cmd_brief(m: Memory, a) -> None:
    text = m.briefing(max_items=a.max or None)
    _out(a, {"briefing": text}, lambda d: print(d["briefing"], end=""))


def cmd_search(m: Memory, a) -> None:
    res = m.search(" ".join(a.query), kinds=a.kind, include_inactive=a.all, limit=a.limit)

    def human(rows):
        if not rows:
            print("Nothing found.")
        for r in rows:
            status = "" if r["status"] == "active" else f" [{r['status']}]"
            print(f"{r['id']:>5}  {r['summary']}{status}")

    _out(a, res, human)


def cmd_show(m: Memory, a) -> None:
    _out(a, m.get(a.id), _print_item)


def cmd_decide(m: Memory, a) -> None:
    d = m.record_decision(a.title, a.what, a.reason or "", a.category, a.rejected, a.tags, a.participants, a.supersedes)

    def human(d):
        print(f"[OK] Saved decision {d['id']}")
        _warn(d)

    _out(a, d, human)


def cmd_decisions(m: Memory, a) -> None:
    rows = m.list_decisions(status=a.status, category=a.category, limit=a.limit)

    def human(rows):
        if not rows:
            print("No decisions.")
        for d in rows:
            _print_decision(d)

    _out(a, rows, human)


def cmd_check(m: Memory, a) -> None:
    r = m.check(" ".join(a.suggestion))

    def human(r):
        if r["ok"]:
            print("[OK] No conflict with past decisions or conventions.")
        for c in r["conflicts"]:
            print(f"[CONFLICT] {c['decision']} '{c['title']}' chose: {c['chosen']}")
            print(f"           and rejected '{c['rejected_option']}'" + (f": {c['why_rejected']}" if c["why_rejected"] else ""))
        for c in r["convention_conflicts"]:
            print(f"[CONVENTION] {c['convention']} {c['key']} expects {c['expected']}, not {c['suggested']}")
        for n in r["notes"]:
            print(f"[NOTE] {n}")
        for l in r["related_lessons"]:
            print(f"[LESSON] {l['id']} {l['problem']} -> {l['solution']}")

    _out(a, r, human)
    if not r["ok"]:
        sys.exit(2)


def cmd_why_add(m: Memory, a) -> None:
    path = a.file_opt or a.file
    if not path:
        raise ValueError('give the file: pmc why-add path/to/file --why "..."')
    n = m.add_why(path, a.why, a.what or "", a.symbol, a.start, a.end, a.who or "", a.decision)

    def human(n):
        print(f"[OK] Saved why-note {n['id']}  [{n['location']['status']}]")

    _out(a, n, human)


def cmd_why(m: Memory, a) -> None:
    notes = m.explain(a.file, line=a.line, symbol=a.symbol, include_retired=a.all)

    def human(notes):
        if not notes:
            print(f"No why-notes for {a.file}" + (f" line {a.line}" if a.line else ""))
        for n in notes:
            _print_note(n)

    _out(a, notes, human)


def cmd_why_check(m: Memory, a) -> None:
    r = m.check_why_notes(a.file, refresh=a.refresh)

    def human(r):
        print("Why-notes: " + (", ".join(f"{v} {k}" for k, v in sorted(r["counts"].items())) or "none"))
        for p in r["needs_attention"]:
            print(f"  {p['id']} {p['file_path']} [{p['status']}] recorded {p['recorded_lines']} now {p['current_lines']}: {p['why']}")
        if r["refreshed"]:
            print(f"  Re-anchored: {', '.join(r['refreshed'])}")

    _out(a, r, human)


def cmd_learn(m: Memory, a) -> None:
    l = m.record_lesson(a.problem, a.solution, a.worked or "", a.failed or "", a.tags, allow_duplicate=a.force)

    def human(l):
        print(("[SKIPPED] " if l.get("duplicate") else "[OK] Saved lesson ") + l["id"])
        _warn(l)

    _out(a, l, human)


def cmd_recall(m: Memory, a) -> None:
    query = " ".join(a.query_words) or a.query
    rows = m.recall_lessons(query=query or None, tags=a.tags, limit=a.limit, include_retired=a.all)

    def human(rows):
        if not rows:
            print("No lessons found.")
        for l in rows:
            _print_lesson(l)

    _out(a, rows, human)


def cmd_applied(m: Memory, a) -> None:
    l = m.mark_lesson_applied(a.id)
    _out(a, l, lambda l: print(f"[OK] {l['id']} applied {l['apply_count']}x"))


def cmd_convention(m: Memory, a) -> None:
    c = m.add_convention(a.key, a.value, a.category, a.description or "", a.example or "")
    _out(a, c, lambda c: print(f"[OK] Saved convention {c['id']}: {c['key']} = {c['value']}"))


def cmd_conventions(m: Memory, a) -> None:
    rows = m.list_conventions(category=a.category, include_retired=a.all)

    def human(rows):
        if not rows:
            print("No conventions yet. Run: pmc scan")
        for c in rows:
            _print_convention(c)

    _out(a, rows, human)


def cmd_scan(m: Memory, a) -> None:
    r = m.scan(a.path, save=not a.dry_run)
    _out(a, r, _print_scan)


def cmd_context(m: Memory, a) -> None:
    fields = {
        "description": a.description,
        "goal": a.goal,
        "current_feature": a.feature,
        "domain": a.domain,
        "related_files": a.files,
        "notes": a.notes,
    }
    fields = {k: v for k, v in fields.items() if v is not None}
    ctx = m.set_context(**fields) if fields else m.get_context()
    _out(a, ctx, _print_context)


def cmd_edit(m: Memory, a) -> None:
    changes: dict[str, Any] = {}
    for pair in a.changes:
        key, sep, value = pair.partition("=")
        if not sep:
            raise ValueError(f"Use field=value, got {pair!r}")
        try:
            changes[key.strip()] = json.loads(value)
        except json.JSONDecodeError:
            changes[key.strip()] = value
    item = m.update(a.id, changes)
    _out(a, item, lambda i: (print(f"[OK] Updated {i['id']}"), _print_item(i)))


def cmd_retire(m: Memory, a) -> None:
    item = m.retire(a.id, a.reason or "", a.by)
    _out(a, item, lambda i: print(f"[OK] {i['id']} is now {i['status']}"))


def cmd_restore(m: Memory, a) -> None:
    item = m.restore(a.id)
    _out(a, item, lambda i: print(f"[OK] {i['id']} is active again"))


def cmd_forget(m: Memory, a) -> None:
    if not a.yes:
        item = m.get(a.id)
        _print_item(item)
        if input("Delete permanently? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return
    r = m.forget(a.id)
    _out(a, r, lambda r: print(f"[OK] Deleted {r['deleted']}"))


def cmd_export(m: Memory, a) -> None:
    if a.format == "markdown":
        text = m.briefing(max_items=None)
        default = m.root / ".pmc" / "MEMORY.md"
    else:
        text = json.dumps(m.export_data(), ensure_ascii=False, indent=2)
        default = m.root / ".pmc" / "memory.json"
    if a.output == "-":
        print(text)
        return
    path = Path(a.output) if a.output else default
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + ("\n" if not text.endswith("\n") else ""), encoding="utf-8")
    _out(a, {"written": str(path)}, lambda d: print(f"[OK] Exported to {d['written']}"))


def cmd_import(m: Memory, a) -> None:
    if a.legacy is not None or not a.file:
        r = m.import_legacy(a.legacy or None)
    else:
        r = m.import_data(json.loads(Path(a.file).read_text(encoding="utf-8")))

    def human(r):
        print("[OK] Imported " + ", ".join(f"{v} {k}s" for k, v in r["imported"].items()))
        skipped = sum(r["skipped_duplicates"].values())
        if skipped:
            print(f"     Skipped {skipped} duplicates")

    _out(a, r, human)


def cmd_info(m: Memory, a) -> None:
    data = {"version": __version__, "project": str(m.root), "database": m.db.path, "full_text_search": m.db.has_fts, "items": m.stats()}

    def human(d):
        print(f"PMC - Project Memory Core {d['version']}")
        print(f"Project:  {d['project']}")
        print(f"Database: {d['database']}")
        for kind, counts in d["items"].items():
            print(f"  {kind + 's:':13} " + (", ".join(f"{v} {k}" for k, v in counts.items()) or "0"))

    _out(a, data, human)


# ------------------------------------------------------------------ parser
def build_parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(add_help=False)
    top.add_argument("--project", "-p", help="project root (default: auto-detect)")
    top.add_argument("--json", action="store_true", help="print JSON instead of text")
    # Same flags after the sub-command; SUPPRESS keeps them from resetting values given before it.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", "-p", default=argparse.SUPPRESS, help="project root (default: auto-detect)")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON instead of text")

    parser = argparse.ArgumentParser(prog="pmc", description="PMC - Project Memory Core: long-term memory for your project.", parents=[top])
    parser.add_argument("--version", action="version", version=f"pmc {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add(name, func, help_, aliases=()):
        p = sub.add_parser(name, help=help_, aliases=list(aliases), parents=[common])
        p.set_defaults(func=func)
        return p

    add("init", cmd_init, "create the project memory and scan the codebase")
    add("info", cmd_info, "where the memory lives and what is in it")
    p = add("brief", cmd_brief, "summary of everything in memory", ["briefing"])
    p.add_argument("--max", type=int, default=15, help="items per section (0 = all)")

    p = add("search", cmd_search, "search all memory")
    p.add_argument("query", nargs="+")
    p.add_argument("--kind", action="append", choices=["decision", "lesson", "why", "convention"])
    p.add_argument("--all", action="store_true", help="include retired/superseded")
    p.add_argument("--limit", type=int, default=20)

    p = add("show", cmd_show, "show one item (D3, L2, W5, C1)", ["get"])
    p.add_argument("id")

    p = add("decide", cmd_decide, "record a decision")
    p.add_argument("title")
    p.add_argument("--what", required=True, help="what was decided")
    p.add_argument("--reason", "--why", dest="reason", help="why")
    p.add_argument("--category", default="general")
    p.add_argument("--rejected", nargs="*", metavar="OPTION:WHY", help='rejected options, e.g. "MongoDB:no joins"')
    p.add_argument("--tags", help="comma separated")
    p.add_argument("--participants", help="comma separated")
    p.add_argument("--supersedes", help="id of the decision this replaces")

    p = add("decisions", cmd_decisions, "list decisions")
    p.add_argument("--status", default="active", choices=["active", "superseded", "retired", "all"])
    p.add_argument("--category")
    p.add_argument("--limit", type=int, default=50)

    p = add("check", cmd_check, "check a suggestion against decisions and conventions (exit 2 on conflict)", ["validate"])
    p.add_argument("suggestion", nargs="+")

    p = add("why-add", cmd_why_add, "attach a why-note to code")
    p.add_argument("file", nargs="?")
    p.add_argument("--file", dest="file_opt", help=argparse.SUPPRESS)
    p.add_argument("--why", required=True)
    p.add_argument("--what")
    p.add_argument("--symbol", help="function/class the note is about")
    p.add_argument("--start", type=int, help="first line")
    p.add_argument("--end", type=int, help="last line")
    p.add_argument("--who")
    p.add_argument("--decision", "--decision-id", dest="decision", help="linked decision id")

    p = add("why", cmd_why, "explain why code exists", ["why-explain", "explain"])
    p.add_argument("file")
    p.add_argument("--line", type=int)
    p.add_argument("--symbol")
    p.add_argument("--all", action="store_true", help="include retired notes")

    p = add("why-check", cmd_why_check, "find why-notes whose code moved or vanished")
    p.add_argument("--file")
    p.add_argument("--refresh", action="store_true", help="re-anchor notes whose code moved")

    p = add("learn", cmd_learn, "record a lesson")
    p.add_argument("--problem", required=True)
    p.add_argument("--solution", required=True)
    p.add_argument("--worked")
    p.add_argument("--failed")
    p.add_argument("--tags", help="comma separated")
    p.add_argument("--force", action="store_true", help="save even if a similar lesson exists")

    p = add("recall", cmd_recall, "find lessons")
    p.add_argument("query_words", nargs="*", metavar="QUERY")
    p.add_argument("--query", help=argparse.SUPPRESS)
    p.add_argument("--tags", help="comma separated")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--all", action="store_true", help="include retired lessons")

    p = add("applied", cmd_applied, "mark a lesson as applied again")
    p.add_argument("id")

    p = add("convention", cmd_convention, "set a convention")
    p.add_argument("key", help="e.g. python.function_naming")
    p.add_argument("value", help="e.g. snake_case")
    p.add_argument("--category", default="general")
    p.add_argument("--description")
    p.add_argument("--example")

    p = add("conventions", cmd_conventions, "list conventions", ["personality"])
    p.add_argument("--category")
    p.add_argument("--all", action="store_true")

    p = add("scan", cmd_scan, "detect stack, domain and conventions", ["detect", "detect-domain"])
    p.add_argument("path", nargs="?")
    p.add_argument("--dry-run", action="store_true", help="show results without saving")

    p = add("context", cmd_context, "show or update the project context", ["show-context"])
    p.add_argument("--description")
    p.add_argument("--goal")
    p.add_argument("--feature")
    p.add_argument("--domain")
    p.add_argument("--files", help="comma separated key files")
    p.add_argument("--notes")

    p = add("edit", cmd_edit, 'edit an item: pmc edit D3 reasoning="..."')
    p.add_argument("id")
    p.add_argument("changes", nargs="+", metavar="FIELD=VALUE")

    p = add("retire", cmd_retire, "stop enforcing an item (kept as history)")
    p.add_argument("id")
    p.add_argument("--reason")
    p.add_argument("--by", help="decision that supersedes it")

    p = add("restore", cmd_restore, "make a retired item active again")
    p.add_argument("id")

    p = add("forget", cmd_forget, "delete an item permanently")
    p.add_argument("id")
    p.add_argument("--yes", "-y", action="store_true")

    p = add("export", cmd_export, "export memory to JSON or Markdown", ["dna"])
    p.add_argument("--format", choices=["json", "markdown"], default="json")
    p.add_argument("--output", "-o", help="file path, or - for stdout")

    p = add("import", cmd_import, "import a PMC export (or --legacy for PMC 1.x ~/.pmc/pmc.db)")
    p.add_argument("file", nargs="?")
    p.add_argument("--legacy", nargs="?", const="", help="import a PMC 1.x database")

    p = sub.add_parser("serve", help="run the MCP server", parents=[common])
    p.add_argument("--transport", choices=["stdio", "streamable-http", "sse"], default="stdio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--db")
    p.set_defaults(func=None)
    return parser


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return
    if args.command == "serve":
        try:
            from .server import main as serve
        except ImportError:
            sys.exit("The MCP server needs the 'mcp' package: pip install 'mcp>=1.10'")
        serve_args = ["--transport", args.transport, "--host", args.host, "--port", str(args.port)]
        if args.project:
            serve_args += ["--project", args.project]
        if args.db:
            serve_args += ["--db", args.db]
        serve(serve_args)
        return
    try:
        with Memory(project=args.project) as memory:
            args.func(memory, args)
    except (ValueError, NotFound, FileNotFoundError) as exc:
        sys.exit(f"error: {str(exc).strip(chr(39))}")


if __name__ == "__main__":
    main()

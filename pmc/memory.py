"""The PMC engine: one :class:`Memory` per project.

Everything the CLI and the MCP server can do goes through this class, so the two
always behave the same. Methods take and return plain ``dict``/``list``/``str``
values that serialise straight to JSON.

Item ids are short and typed: ``D12`` (decision), ``L3`` (lesson), ``W7`` (why-note),
``C2`` (convention).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from . import anchors, scanner
from .config import LEGACY_DB, database_path, find_project_root, prepare_data_dir
from .db import Database
from .text import (
    clean_list,
    fts_query,
    mentions,
    now,
    parse_ref,
    ref,
    similarity,
    tokens,
)

KINDS = ("decision", "lesson", "why", "convention")
TABLE = {"decision": "decisions", "lesson": "lessons", "why": "why_notes", "convention": "conventions"}
JSON_FIELDS = {"alternatives", "tags", "participants"}
EDITABLE = {
    "decision": {"title", "decision", "reasoning", "category", "alternatives", "tags", "participants"},
    "lesson": {"problem", "solution", "what_worked", "what_failed", "tags"},
    "why": {"file_path", "symbol", "start_line", "end_line", "what", "why", "author", "decision_id"},
    "convention": {"key", "category", "value", "description", "example"},
}
CONTEXT_FIELDS = ("description", "goal", "current_feature", "domain", "related_files", "notes")
DUPLICATE_THRESHOLD = 0.85

# Mutually exclusive choices: if a convention picks one, suggesting another is a conflict.
EXCLUSIVE_GROUPS = {
    "naming": ["snake_case", "camelCase", "PascalCase", "kebab-case"],
    "package_manager": ["npm", "yarn", "pnpm", "bun", "pip", "poetry", "uv", "pipenv", "pdm", "conda"],
    "test_framework": ["pytest", "unittest", "jest", "vitest", "mocha", "jasmine", "ava"],
    "quotes": ["single quotes", "double quotes"],
    "indent": ["tabs", "2 spaces", "4 spaces"],
}

# Gentle domain sanity checks (advice, never a hard conflict).
DOMAIN_HINTS = {
    "game": [("settimeout", "Timers like setTimeout drift; game logic usually belongs in the frame/update loop.")],
    "api": [
        ("time.sleep", "A blocking sleep inside a request handler stalls the server."),
        ("blocking io", "Blocking I/O in a request handler stalls the server."),
    ],
    "web": [
        ("document.write", "document.write is discouraged in modern web apps."),
        ("jquery", "Check the frontend framework first; mixing jQuery DOM edits with it causes bugs."),
    ],
    "data": [("iterrows", "Row-by-row pandas loops are slow; prefer vectorised operations.")],
    "mobile": [("synchronous network", "Network calls on the UI thread freeze the app.")],
}


class NotFound(LookupError):
    pass


def _loads(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _alternatives(values: Any) -> list[dict]:
    """Accept [{option, why_rejected}], ["Option: reason"], or "A: x; B: y"."""
    if not values:
        return []
    if isinstance(values, str):
        values = [v for v in values.split(";") if v.strip()]
    out = []
    for v in values:
        if isinstance(v, dict):
            option = str(v.get("option") or v.get("name") or "").strip()
            why = str(v.get("why_rejected") or v.get("reason") or v.get("why") or "").strip()
        else:
            option, _, why = str(v).partition(":")
            option, why = option.strip(), why.strip()
        if option:
            out.append({"option": option, "why_rejected": why})
    return out


class Memory:
    """Project memory backed by ``<project>/.pmc/memory.db``."""

    def __init__(self, project: str | Path | None = None, db_path: str | Path | None = None) -> None:
        self.root = find_project_root(project)
        path = Path(db_path) if db_path else database_path(self.root)
        if str(path) != ":memory:":
            prepare_data_dir(path)
        self.db = Database(path)

    @property
    def name(self) -> str:
        return self.root.name

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> Memory:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ================================================================ helpers
    def _row(self, kind: str, item_id: int) -> dict:
        row = self.db.query_one(f"SELECT * FROM {TABLE[kind]} WHERE id = ?", (item_id,))
        if not row:
            raise NotFound(f"{ref(kind, item_id)} does not exist")
        return row

    def _present(self, kind: str, row: dict) -> dict:
        out = {"id": ref(kind, row["id"]), "kind": kind}
        for key, value in row.items():
            if key == "id":
                continue
            if key in JSON_FIELDS:
                value = _loads(value)
            if key == "superseded_by" and value is not None:
                value = ref("decision", value)
            if key == "decision_id":
                key = "decision"
                value = ref("decision", value) if value is not None else None
            out[key] = value
        return out

    def _reindex(self, kind: str, row: dict) -> None:
        if kind == "decision":
            alts = " ".join(f"{a['option']} {a['why_rejected']}" for a in _loads(row["alternatives"]))
            self.db.index(
                kind,
                row["id"],
                row["title"],
                f"{row['decision']} {row['reasoning']} {alts} {row['category']}",
                " ".join(_loads(row["tags"])),
            )
        elif kind == "lesson":
            self.db.index(
                kind,
                row["id"],
                row["problem"],
                f"{row['solution']} {row['what_worked']} {row['what_failed']}",
                " ".join(_loads(row["tags"])),
            )
        elif kind == "why":
            self.db.index(kind, row["id"], f"{row['file_path']} {row['symbol'] or ''}", f"{row['what']} {row['why']}", "")
        elif kind == "convention":
            self.db.index(
                kind, row["id"], row["key"].replace(".", " "), f"{row['value']} {row['description']} {row['example']}", row["category"]
            )

    def _insert(self, kind: str, values: dict) -> dict:
        stamp = now()
        values = {**values, "created_at": values.get("created_at") or stamp, "updated_at": values.get("updated_at") or stamp}
        for key in JSON_FIELDS & values.keys():
            values[key] = json.dumps(values[key], ensure_ascii=False)
        cols = ", ".join(f'"{c}"' for c in values)
        marks = ", ".join("?" for _ in values)
        with self.db.transaction() as conn:
            cur = conn.execute(f"INSERT INTO {TABLE[kind]} ({cols}) VALUES ({marks})", tuple(values.values()))
            row = self._row(kind, cur.lastrowid)
            self._reindex(kind, row)
        return row

    def _update_row(self, kind: str, item_id: int, values: dict) -> dict:
        values = {**values, "updated_at": now()}
        for key in JSON_FIELDS & values.keys():
            values[key] = json.dumps(values[key], ensure_ascii=False)
        sets = ", ".join(f'"{c}" = ?' for c in values)
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE {TABLE[kind]} SET {sets} WHERE id = ?", (*values.values(), item_id))
            row = self._row(kind, item_id)
            self._reindex(kind, row)
        return row

    def _relpath(self, file_path: str) -> str:
        p = Path(file_path).expanduser()
        if not p.is_absolute():
            p = self.root / p
        p = p.resolve()
        try:
            return p.relative_to(self.root).as_posix()
        except ValueError:
            return p.as_posix()

    def _decision_id(self, value: Any) -> int | None:
        if value in (None, ""):
            return None
        _, item_id = parse_ref(value, "decision")
        self._row("decision", item_id)
        return item_id

    # ============================================================ generic ops
    def get(self, item: str | int, kind: str | None = None) -> dict:
        """Fetch any item by id (``D3``, ``L1``...). Why-notes include their current location."""
        kind, item_id = parse_ref(item, kind)
        out = self._present(kind, self._row(kind, item_id))
        if kind == "why":
            out["location"] = anchors.locate(self.root, out)
            out.pop("anchor_text", None)
        if kind == "decision":
            out["why_notes"] = [
                ref("why", r["id"])
                for r in self.db.query("SELECT id FROM why_notes WHERE decision_id = ? AND status = 'active'", (item_id,))
            ]
        return out

    def update(self, item: str | int, changes: dict, kind: str | None = None) -> dict:
        """Edit fields of an item. Only fields listed in ``EDITABLE[kind]`` can change."""
        kind, item_id = parse_ref(item, kind)
        row = self._row(kind, item_id)
        bad = set(changes) - EDITABLE[kind]
        if bad:
            raise ValueError(f"Cannot edit {sorted(bad)} on a {kind}. Editable: {sorted(EDITABLE[kind])}")
        values: dict[str, Any] = {}
        for key, value in changes.items():
            if key == "alternatives":
                value = _alternatives(value)
            elif key in ("tags", "participants"):
                value = clean_list(value)
            elif key == "file_path":
                value = self._relpath(value)
            elif key == "decision_id":
                value = self._decision_id(value)
            elif key in ("start_line", "end_line") and value is not None:
                value = int(value)
            elif isinstance(value, str):
                value = value.strip()
            values[key] = value
        if kind == "why" and ({"file_path", "start_line", "end_line"} & values.keys()):
            merged = {**row, **values}
            values["anchor_text"] = self._anchor_for(merged["file_path"], merged["start_line"], merged["end_line"])
        if kind == "convention" and "value" in values:
            values["source"] = "manual"  # a human edit wins over future scans
        return self._present(kind, self._update_row(kind, item_id, values))

    def retire(self, item: str | int, reason: str = "", superseded_by: str | int | None = None, kind: str | None = None) -> dict:
        """Soft-delete: the item stays searchable as history but stops being enforced."""
        kind, item_id = parse_ref(item, kind)
        self._row(kind, item_id)
        values: dict[str, Any] = {"status": "retired", "status_reason": reason.strip() or None}
        if superseded_by is not None:
            if kind != "decision":
                raise ValueError("Only decisions can be superseded")
            new_id = self._decision_id(superseded_by)
            if new_id == item_id:
                raise ValueError("A decision cannot supersede itself")
            values.update(status="superseded", superseded_by=new_id)
        return self._present(kind, self._update_row(kind, item_id, values))

    def restore(self, item: str | int, kind: str | None = None) -> dict:
        kind, item_id = parse_ref(item, kind)
        self._row(kind, item_id)
        values: dict[str, Any] = {"status": "active", "status_reason": None}
        if kind == "decision":
            values["superseded_by"] = None
        return self._present(kind, self._update_row(kind, item_id, values))

    def forget(self, item: str | int, kind: str | None = None) -> dict:
        """Permanently delete an item."""
        kind, item_id = parse_ref(item, kind)
        row = self._present(kind, self._row(kind, item_id))
        with self.db.transaction() as conn:
            conn.execute(f"DELETE FROM {TABLE[kind]} WHERE id = ?", (item_id,))
            self.db.unindex(kind, item_id)
        return {"deleted": row["id"], "item": row}

    # ============================================================== decisions
    def record_decision(
        self,
        title: str,
        decision: str,
        reasoning: str = "",
        category: str = "general",
        alternatives: Any = None,
        tags: Any = None,
        participants: Any = None,
        supersedes: str | int | None = None,
    ) -> dict:
        title, decision = title.strip(), decision.strip()
        if not title or not decision:
            raise ValueError("title and decision are required")
        alts = _alternatives(alternatives)
        old_id = self._decision_id(supersedes) if supersedes not in (None, "") else None
        warnings = []
        for d in self.list_decisions(status="active", limit=None):
            if old_id and d["id"] == ref("decision", old_id):
                continue
            for alt in d["alternatives"]:
                if mentions(alt["option"], f"{title} {decision}"):
                    warnings.append(
                        f"{d['id']} rejected '{alt['option']}'"
                        f"{': ' + alt['why_rejected'] if alt['why_rejected'] else ''}. "
                        f"If this replaces it, pass supersedes={d['id']}."
                    )
            if similarity(d["title"], title) >= DUPLICATE_THRESHOLD:
                warnings.append(f"Looks like a duplicate of {d['id']} ('{d['title']}').")
        with self.db.transaction():
            row = self._insert(
                "decision",
                {
                    "title": title,
                    "decision": decision,
                    "reasoning": reasoning.strip(),
                    "category": (category or "general").strip().lower(),
                    "alternatives": alts,
                    "tags": clean_list(tags),
                    "participants": clean_list(participants),
                },
            )
            if old_id:
                self._update_row(
                    "decision",
                    old_id,
                    {"status": "superseded", "superseded_by": row["id"], "status_reason": f"Superseded by {ref('decision', row['id'])}"},
                )
        out = self._present("decision", row)
        if warnings:
            out["warnings"] = warnings
        return out

    def list_decisions(self, status: str | None = "active", category: str | None = None, limit: int | None = 50) -> list[dict]:
        sql, params = "SELECT * FROM decisions WHERE 1=1", []
        if status and status != "all":
            sql += " AND status = ?"
            params.append(status)
        if category:
            sql += " AND category = ?"
            params.append(category.lower())
        sql += " ORDER BY id DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [self._present("decision", r) for r in self.db.query(sql, params)]

    def check(self, suggestion: str) -> dict:
        """Check a proposed change against rejected alternatives, conventions and the domain."""
        suggestion = suggestion.strip()
        conflicts = []
        for d in self.list_decisions(status="active", limit=None):
            for alt in d["alternatives"]:
                if mentions(alt["option"], suggestion):
                    conflicts.append(
                        {
                            "decision": d["id"],
                            "title": d["title"],
                            "chosen": d["decision"],
                            "rejected_option": alt["option"],
                            "why_rejected": alt["why_rejected"],
                        }
                    )
        convention_conflicts = []
        low = suggestion.lower()
        words = set(tokens(suggestion))
        for c in self.list_conventions():
            group = next((g for g, opts in EXCLUSIVE_GROUPS.items() if c["key"].endswith(g) or c["key"].split(".")[-1].startswith(g)), None)
            if not group:
                continue
            chosen = c["value"].lower()
            for option in EXCLUSIVE_GROUPS[group]:
                o = option.lower()
                if o == chosen or o in chosen.split(", "):
                    continue
                hit = o in low if " " in o or "_" in o or "-" in o or any(ch.isupper() for ch in option) else o in words
                if hit:
                    convention_conflicts.append(
                        {
                            "convention": c["id"],
                            "key": c["key"],
                            "expected": c["value"],
                            "suggested": option,
                            "description": c["description"],
                        }
                    )
        notes = []
        domain = self.get_context().get("domain")
        for needle, advice in DOMAIN_HINTS.get(domain or "", []):
            if needle in low:
                notes.append(f"[{domain}] {advice}")
        related = self.recall_lessons(query=suggestion, limit=3)
        return {
            "ok": not conflicts and not convention_conflicts,
            "conflicts": conflicts,
            "convention_conflicts": convention_conflicts,
            "notes": notes,
            "related_lessons": [{"id": l["id"], "problem": l["problem"], "solution": l["solution"]} for l in related],
        }

    # ================================================================ lessons
    def record_lesson(
        self, problem: str, solution: str, what_worked: str = "", what_failed: str = "", tags: Any = None, allow_duplicate: bool = False
    ) -> dict:
        problem, solution = problem.strip(), solution.strip()
        if not problem or not solution:
            raise ValueError("problem and solution are required")
        if not allow_duplicate:
            for row in self.db.query("SELECT * FROM lessons WHERE status = 'active'"):
                if similarity(row["problem"], problem) >= DUPLICATE_THRESHOLD:
                    out = self._present("lesson", row)
                    out["duplicate"] = True
                    out["warnings"] = [
                        f"Not saved: {out['id']} already covers this problem. Edit it with update, or pass allow_duplicate=true."
                    ]
                    return out
        row = self._insert(
            "lesson",
            {
                "problem": problem,
                "solution": solution,
                "what_worked": what_worked.strip(),
                "what_failed": what_failed.strip(),
                "tags": clean_list(tags),
            },
        )
        return self._present("lesson", row)

    def recall_lessons(self, query: str | None = None, tags: Any = None, limit: int = 10, include_retired: bool = False) -> list[dict]:
        tag_list = [t.lower() for t in clean_list(tags)]
        status_sql = "" if include_retired else " AND status = 'active'"
        if query:
            ids = [h["item_id"] for h in self._search_ids(query, ["lesson"], limit * 3)]
            rows = [self._row("lesson", i) for i in ids]
            rows = [r for r in rows if include_retired or r["status"] == "active"]
        else:
            rows = self.db.query(f"SELECT * FROM lessons WHERE 1=1{status_sql} ORDER BY apply_count DESC, id DESC")
        if tag_list:
            rows = [r for r in rows if {t.lower() for t in _loads(r["tags"])} & set(tag_list)]
        return [self._present("lesson", r) for r in rows[:limit]]

    def mark_lesson_applied(self, item: str | int) -> dict:
        _, item_id = parse_ref(item, "lesson")
        row = self._row("lesson", item_id)
        return self._present(
            "lesson", self._update_row("lesson", item_id, {"apply_count": row["apply_count"] + 1, "last_applied_at": now()})
        )

    # ============================================================= why-notes
    def _anchor_for(self, file_path: str, start: int | None, end: int | None) -> str | None:
        if not start:
            return None
        p = Path(file_path)
        lines = anchors.read_lines(p if p.is_absolute() else self.root / p)
        return anchors.capture(lines, start, end or start) if lines else None

    def add_why(
        self,
        file_path: str,
        why: str,
        what: str = "",
        symbol: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        author: str = "",
        decision: str | int | None = None,
    ) -> dict:
        why = why.strip()
        if not file_path or not why:
            raise ValueError("file_path and why are required")
        rel = self._relpath(file_path)
        symbol = (symbol or "").strip() or None
        start_line = int(start_line) if start_line else None
        end_line = int(end_line) if end_line else start_line
        if start_line and end_line and end_line < start_line:
            raise ValueError("end_line is before start_line")
        if symbol and not start_line:
            lines = anchors.read_lines(self.root / rel if not Path(rel).is_absolute() else Path(rel))
            found = anchors.find_symbol(lines, symbol) if lines else None
            if found:
                start_line, end_line = found, anchors.block_end(lines, found)
        row = self._insert(
            "why",
            {
                "file_path": rel,
                "symbol": symbol,
                "start_line": start_line,
                "end_line": end_line,
                "anchor_text": self._anchor_for(rel, start_line, end_line),
                "what": what.strip(),
                "why": why,
                "author": author.strip(),
                "decision_id": self._decision_id(decision),
            },
        )
        out = self._present("why", row)
        out["location"] = anchors.locate(self.root, out)
        out.pop("anchor_text", None)
        return out

    def explain(self, file_path: str, line: int | None = None, symbol: str | None = None, include_retired: bool = False) -> list[dict]:
        """Why-notes for a file, optionally only those covering *line* or about *symbol*."""
        rel = self._relpath(file_path)
        sql = "SELECT * FROM why_notes WHERE file_path = ?"
        if not include_retired:
            sql += " AND status = 'active'"
        out = []
        for row in self.db.query(sql + " ORDER BY start_line, id", (rel,)):
            note = self._present("why", row)
            loc = anchors.locate(self.root, note)
            note["location"] = loc
            note.pop("anchor_text", None)
            if symbol and (note["symbol"] or "").split(".")[-1] != symbol.split(".")[-1]:
                continue
            if line is not None:
                s, e = loc["start_line"], loc["end_line"]
                if s is not None and not (s <= line <= (e or s)):
                    continue
            if note["decision"]:
                d = self.db.query_one("SELECT title, decision FROM decisions WHERE id = ?", (parse_ref(note["decision"])[1],))
                if d:
                    note["decision_summary"] = f"{d['title']}: {d['decision']}"
            out.append(note)
        return out

    def check_why_notes(self, file_path: str | None = None, refresh: bool = False) -> dict:
        """Report notes whose code moved, changed or vanished. ``refresh`` re-anchors moved notes."""
        sql, params = "SELECT * FROM why_notes WHERE status = 'active'", []
        if file_path:
            sql += " AND file_path = ?"
            params.append(self._relpath(file_path))
        counts: dict[str, int] = {}
        problems, refreshed = [], []
        for row in self.db.query(sql, params):
            note = self._present("why", row)
            loc = anchors.locate(self.root, note)
            counts[loc["status"]] = counts.get(loc["status"], 0) + 1
            if loc["status"] in ("ok", "unanchored"):
                continue
            entry = {
                "id": note["id"],
                "file_path": note["file_path"],
                "symbol": note["symbol"],
                "status": loc["status"],
                "recorded_lines": [note["start_line"], note["end_line"]],
                "current_lines": [loc["start_line"], loc["end_line"]],
                "why": note["why"],
            }
            problems.append(entry)
            if refresh and loc["status"] in ("moved", "changed"):
                values = {"start_line": loc["start_line"], "end_line": loc["end_line"]}
                values["anchor_text"] = self._anchor_for(note["file_path"], loc["start_line"], loc["end_line"])
                self._update_row("why", row["id"], values)
                refreshed.append(note["id"])
        return {"counts": counts, "needs_attention": problems, "refreshed": refreshed}

    # ============================================================ conventions
    def add_convention(self, key: str, value: str, category: str = "general", description: str = "", example: str = "") -> dict:
        key = key.strip().lower().replace(" ", "_")
        if not key or not value.strip():
            raise ValueError("key and value are required")
        values = {
            "key": key,
            "value": value.strip(),
            "category": category.strip().lower() or "general",
            "description": description.strip() or f"{key}: {value.strip()}",
            "example": example.strip(),
            "source": "manual",
            "confidence": None,
            "evidence": 0,
            "status": "active",
            "status_reason": None,
        }
        existing = self.db.query_one("SELECT id FROM conventions WHERE key = ?", (key,))
        if existing:
            return self._present("convention", self._update_row("convention", existing["id"], values))
        return self._present("convention", self._insert("convention", values))

    def list_conventions(self, category: str | None = None, include_retired: bool = False) -> list[dict]:
        sql, params = "SELECT * FROM conventions WHERE 1=1", []
        if not include_retired:
            sql += " AND status = 'active'"
        if category:
            sql += " AND category = ?"
            params.append(category.lower())
        return [self._present("convention", r) for r in self.db.query(sql + " ORDER BY category, key", params)]

    def scan(self, path: str | None = None, save: bool = True) -> dict:
        """Scan the codebase; with ``save`` store conventions and stack in memory.

        Detected conventions never overwrite ones a person set by hand, and detected
        ones that no longer show up are retired.
        """
        target = Path(path).expanduser() if path else self.root
        if not target.is_absolute():
            target = self.root / target
        result = scanner.scan(target)
        if not save:
            return result
        stamp = now()
        seen, added, updated = set(), [], []
        with self.db.transaction():
            for c in result["conventions"]:
                seen.add(c["key"])
                existing = self.db.query_one("SELECT * FROM conventions WHERE key = ?", (c["key"],))
                values = {**c, "source": "detected", "status": "active", "status_reason": None}
                if existing is None:
                    added.append(ref("convention", self._insert("convention", values)["id"]))
                elif existing["source"] == "detected":
                    self._update_row("convention", existing["id"], values)
                    updated.append(ref("convention", existing["id"]))
            if target.resolve() == self.root:
                for row in self.db.query("SELECT id, key FROM conventions WHERE source = 'detected' AND status = 'active'"):
                    if row["key"] not in seen:
                        self._update_row(
                            "convention", row["id"], {"status": "retired", "status_reason": f"Not detected in scan on {stamp[:10]}"}
                        )
                stack = {
                    k: result[k]
                    for k in (
                        "primary_language",
                        "languages",
                        "frameworks",
                        "package_managers",
                        "test_frameworks",
                        "lint_and_format",
                        "infrastructure",
                    )
                }
                self._set_context_values({"stack": stack, "domain_detected": result["domain"], "last_scan": stamp})
        result["saved"] = {"added": added, "updated": updated}
        return result

    # ================================================================ context
    def _set_context_values(self, values: dict) -> None:
        stamp = now()
        with self.db.transaction() as conn:
            for key, value in values.items():
                if value is None:
                    conn.execute("DELETE FROM context WHERE key = ?", (key,))
                else:
                    conn.execute(
                        "INSERT INTO context (key, value, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                        (key, json.dumps(value, ensure_ascii=False), stamp),
                    )

    def set_context(self, **fields: Any) -> dict:
        """Update the parts of the project context given. Pass ``""`` to clear a field."""
        bad = set(fields) - set(CONTEXT_FIELDS)
        if bad:
            raise ValueError(f"Unknown context fields {sorted(bad)}. Allowed: {list(CONTEXT_FIELDS)}")
        values: dict[str, Any] = {}
        for key, value in fields.items():
            if value is None:
                continue
            if key == "related_files":
                value = [self._relpath(f) for f in clean_list(value)]
                values[key] = value or None
            elif key == "domain":
                values[key] = str(value).strip().lower() or None
            else:
                values[key] = str(value).strip() or None
        self._set_context_values(values)
        return self.get_context()

    def get_context(self) -> dict:
        raw = {r["key"]: _loads(r["value"]) for r in self.db.query("SELECT key, value FROM context")}
        manual = raw.pop("domain", None)
        detected = raw.pop("domain_detected", None)
        out = {"project": self.name, "root": str(self.root), **{k: raw.get(k) for k in CONTEXT_FIELDS if k != "domain"}}
        out["domain"] = manual or detected or "unknown"
        out["domain_source"] = "manual" if manual else ("detected" if detected else None)
        out["stack"] = raw.get("stack")
        out["last_scan"] = raw.get("last_scan")
        return out

    # ================================================================= search
    def _search_ids(self, query: str, kinds: Iterable[str], limit: int) -> list[dict]:
        kinds = [k for k in kinds if k in KINDS]
        hits: dict[tuple[str, int], float] = {}
        q = fts_query(query)
        if self.db.has_fts and q:
            marks = ", ".join("?" for _ in kinds)
            try:
                for r in self.db.query(
                    f"SELECT kind, item_id, bm25(search_index, 0, 0, 4.0, 1.0, 2.0) AS score FROM search_index "
                    f"WHERE search_index MATCH ? AND kind IN ({marks}) ORDER BY score LIMIT ?",
                    (q, *kinds, limit),
                ):
                    hits[(r["kind"], int(r["item_id"]))] = r["score"]
            except sqlite3.OperationalError:
                pass
        if len(hits) < limit:  # substring fallback (no FTS5, or words FTS can't split, e.g. some scripts)
            like = f"%{query.strip()}%"
            cols = {
                "decision": ("title", "decision", "reasoning", "alternatives"),
                "lesson": ("problem", "solution", "tags"),
                "why": ("file_path", "symbol", "what", "why"),
                "convention": ("key", "value", "description"),
            }
            for kind in kinds:
                where = " OR ".join(f'"{c}" LIKE ?' for c in cols[kind])
                for r in self.db.query(f"SELECT id FROM {TABLE[kind]} WHERE {where} LIMIT ?", (*([like] * len(cols[kind])), limit)):
                    hits.setdefault((kind, r["id"]), 0.0)
        ranked = sorted(hits.items(), key=lambda kv: kv[1])[:limit]
        return [{"kind": k, "item_id": i, "score": s} for (k, i), s in ranked]

    def search(self, query: str, kinds: Iterable[str] | None = None, include_inactive: bool = False, limit: int = 20) -> list[dict]:
        """Search everything (or only *kinds*). Returns short summaries; use :meth:`get` for detail."""
        kinds = list(kinds or KINDS)
        bad = set(kinds) - set(KINDS)
        if bad:
            raise ValueError(f"Unknown kinds {sorted(bad)}. Use: {list(KINDS)}")
        results = []
        for hit in self._search_ids(query, kinds, limit * 2):
            try:
                row = self._row(hit["kind"], hit["item_id"])
            except NotFound:
                continue
            if row["status"] != "active" and not include_inactive:
                continue
            results.append(
                {
                    "id": ref(hit["kind"], row["id"]),
                    "kind": hit["kind"],
                    "status": row["status"],
                    "summary": self._summary(hit["kind"], row),
                }
            )
            if len(results) >= limit:
                break
        return results

    @staticmethod
    def _summary(kind: str, row: dict) -> str:
        if kind == "decision":
            alts = ", ".join(a["option"] for a in _loads(row["alternatives"]))
            return f"{row['title']}: {row['decision']}" + (f" (rejected: {alts})" if alts else "")
        if kind == "lesson":
            return f"{row['problem']} -> {row['solution']}"
        if kind == "why":
            where = row["symbol"] or (
                f"L{row['start_line']}" + (f"-{row['end_line']}" if row["end_line"] and row["end_line"] != row["start_line"] else "")
                if row["start_line"]
                else ""
            )
            return f"{row['file_path']}{(':' + where) if where else ''}: {row['why']}"
        return row["description"] or f"{row['key']} = {row['value']}"

    # =============================================================== briefing
    def stats(self) -> dict:
        out = {}
        for kind in KINDS:
            rows = self.db.query(f"SELECT status, COUNT(*) AS n FROM {TABLE[kind]} GROUP BY status")
            out[kind] = {r["status"]: r["n"] for r in rows}
        return out

    def briefing(self, max_items: int | None = 15) -> str:
        """A compact Markdown summary of everything an assistant should know before working."""
        ctx = self.get_context()
        st = self.stats()
        n = {k: v.get("active", 0) for k, v in st.items()}
        lines = [
            f"# Project memory: {self.name}",
            "",
            f"_{n['decision']} decisions · {n['lesson']} lessons · {n['why']} why-notes · {n['convention']} conventions_",
            "",
        ]

        lines.append("## Context")
        ctx_lines = []
        if ctx.get("description"):
            ctx_lines.append(f"- About: {ctx['description']}")
        if ctx.get("goal"):
            ctx_lines.append(f"- Goal: {ctx['goal']}")
        if ctx.get("current_feature"):
            ctx_lines.append(f"- Working on: {ctx['current_feature']}")
        stack = ctx.get("stack") or {}
        dom = f"- Domain: {ctx['domain']}" + (f" ({ctx['domain_source']})" if ctx.get("domain_source") else "")
        ctx_lines.append(dom)
        if stack:
            bits = []
            langs = list((stack.get("languages") or {}).keys())[:4]
            if langs:
                bits.append("languages " + ", ".join(langs))
            for key, label in (
                ("frameworks", "frameworks"),
                ("package_managers", "package manager"),
                ("test_frameworks", "tests"),
                ("lint_and_format", "tooling"),
            ):
                if stack.get(key):
                    bits.append(f"{label} {', '.join(stack[key][:6])}")
            if bits:
                ctx_lines.append("- Stack: " + "; ".join(bits))
        if ctx.get("related_files"):
            ctx_lines.append("- Key files: " + ", ".join(ctx["related_files"][:10]))
        if ctx.get("notes"):
            ctx_lines.append(f"- Notes: {ctx['notes']}")
        if not ctx.get("goal") and not ctx.get("description"):
            ctx_lines.append("- (No goal recorded yet. Ask the user, then call set_context.)")
        lines += ctx_lines + [""]

        decisions = self.list_decisions(status="active", limit=None)
        lines.append("## Active decisions (do not contradict without asking)")
        if not decisions:
            lines.append("- none yet")
        for d in decisions[:max_items] if max_items else decisions:
            alts = "; ".join(f"{a['option']}" + (f" ({a['why_rejected']})" if a["why_rejected"] else "") for a in d["alternatives"])
            reason = f" Because: {d['reasoning'].rstrip('.')}." if d["reasoning"] else ""
            lines.append(
                f"- {d['id']} [{d['category']}] {d['title']}: {d['decision'].rstrip('.')}.{reason}"
                + (f" Rejected: {alts}." if alts else "")
            )
        if max_items and len(decisions) > max_items:
            lines.append(f"- ...and {len(decisions) - max_items} more (search_memory to find them)")
        lines.append("")

        conventions = self.list_conventions()
        if conventions:
            lines.append("## Conventions")
            for c in conventions[: (max_items * 2) if max_items else None]:
                tag = "" if c["source"] == "manual" else " (detected)"
                lines.append(f"- {c['id']} {c['description'] or c['key'] + ': ' + c['value']}{tag}")
            lines.append("")

        lessons = self.recall_lessons(limit=max_items or 10_000)
        if lessons:
            lines.append("## Lessons learned")
            for l in lessons:
                used = f" (applied {l['apply_count']}x)" if l["apply_count"] else ""
                tags = f" [{', '.join(l['tags'])}]" if l["tags"] else ""
                lines.append(f"- {l['id']} {l['problem']} -> {l['solution']}{tags}{used}")
            if max_items and n["lesson"] > max_items:
                lines.append(f"- ...and {n['lesson'] - max_items} more (recall_lessons with a query)")
            lines.append("")

        if n["why"]:
            files = self.db.query(
                "SELECT file_path, COUNT(*) AS c FROM why_notes WHERE status = 'active' GROUP BY file_path ORDER BY c DESC"
            )
            report = self.check_why_notes()
            lines.append("## Why-notes")
            lines.append(
                f"- {n['why']} notes on {len(files)} files: "
                + ", ".join(f"{f['file_path']} ({f['c']})" for f in files[:8])
                + (" ..." if len(files) > 8 else "")
            )
            lines.append("- Call explain_code before changing these files.")
            bad = [p for p in report["needs_attention"] if p["status"] in ("stale", "file_missing", "changed")]
            if bad:
                lines.append(
                    f"- {len(bad)} note(s) point at code that changed or vanished: "
                    + ", ".join(p["id"] for p in bad[:10])
                    + ". Review with check_why_notes."
                )
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    # ========================================================= import/export
    def export_data(self) -> dict:
        data: dict[str, Any] = {"format": "pmc-export", "version": 1, "exported_at": now(), "project": self.name}
        for kind in KINDS:
            rows = self.db.query(f"SELECT * FROM {TABLE[kind]} ORDER BY id")
            for r in rows:
                for key in JSON_FIELDS & r.keys():
                    r[key] = _loads(r[key])
            data[TABLE[kind]] = rows
        data["context"] = {r["key"]: _loads(r["value"]) for r in self.db.query("SELECT key, value FROM context")}
        return data

    def import_data(self, data: dict) -> dict:
        """Merge an export into this project. Duplicates are skipped, ids are remapped."""
        if data.get("format") != "pmc-export":
            raise ValueError("Not a PMC export file")
        counts = {k: 0 for k in KINDS}
        skipped = {k: 0 for k in KINDS}
        id_map: dict[int, int] = {}
        meta = {"status", "status_reason", "created_at", "updated_at"}
        with self.db.transaction():
            for row in data.get("decisions", []):
                dup = self.db.query_one("SELECT id FROM decisions WHERE title = ? AND decision = ?", (row["title"], row["decision"]))
                if dup:
                    id_map[row["id"]] = dup["id"]
                    skipped["decision"] += 1
                    continue
                values = {k: row.get(k) for k in EDITABLE["decision"] | meta if row.get(k) is not None}
                values["alternatives"] = _alternatives(values.get("alternatives"))
                id_map[row["id"]] = self._insert("decision", values)["id"]
                counts["decision"] += 1
            for row in data.get("decisions", []):
                if row.get("superseded_by") in id_map and row["id"] in id_map:
                    self.db._conn.execute(
                        "UPDATE decisions SET superseded_by = ? WHERE id = ?", (id_map[row["superseded_by"]], id_map[row["id"]])
                    )
            for row in data.get("lessons", []):
                if self.db.query_one("SELECT id FROM lessons WHERE problem = ? AND solution = ?", (row["problem"], row["solution"])):
                    skipped["lesson"] += 1
                    continue
                values = {k: row.get(k) for k in EDITABLE["lesson"] | meta | {"apply_count", "last_applied_at"} if row.get(k) is not None}
                self._insert("lesson", values)
                counts["lesson"] += 1
            for row in data.get("why_notes", []):
                if self.db.query_one("SELECT id FROM why_notes WHERE file_path = ? AND why = ?", (row["file_path"], row["why"])):
                    skipped["why"] += 1
                    continue
                values = {k: row.get(k) for k in EDITABLE["why"] | meta | {"anchor_text"} if row.get(k) is not None}
                if values.get("decision_id") is not None:
                    values["decision_id"] = id_map.get(values["decision_id"])
                self._insert("why", values)
                counts["why"] += 1
            for row in data.get("conventions", []):
                existing = self.db.query_one("SELECT id, source FROM conventions WHERE key = ?", (row["key"],))
                values = {
                    k: row.get(k) for k in EDITABLE["convention"] | meta | {"source", "confidence", "evidence"} if row.get(k) is not None
                }
                if existing:
                    if existing["source"] == "manual" and values.get("source") != "manual":
                        skipped["convention"] += 1
                        continue
                    self._update_row("convention", existing["id"], values)
                else:
                    self._insert("convention", values)
                counts["convention"] += 1
            ctx = data.get("context") or {}
            current = {r["key"] for r in self.db.query("SELECT key FROM context")}
            self._set_context_values({k: v for k, v in ctx.items() if k not in current})
        return {"imported": counts, "skipped_duplicates": skipped}

    def import_legacy(self, path: str | Path | None = None) -> dict:
        """Import a PMC 1.x database (default ``~/.pmc/pmc.db``)."""
        path = Path(path).expanduser() if path else LEGACY_DB
        if not path.is_file():
            raise FileNotFoundError(f"No legacy database at {path}")
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row

        def rows(table: str) -> list[dict]:
            try:
                return [dict(r) for r in src.execute(f"SELECT * FROM {table}")]
            except sqlite3.OperationalError:
                return []

        legacy_ids: dict[str, int] = {}
        data: dict[str, Any] = {
            "format": "pmc-export",
            "version": 1,
            "decisions": [],
            "lessons": [],
            "why_notes": [],
            "conventions": [],
            "context": {},
        }
        for i, r in enumerate(rows("decisions"), 1):
            legacy_ids[r["decision_id"]] = i
            data["decisions"].append(
                {
                    "id": i,
                    "title": r["title"],
                    "decision": r["decision"],
                    "reasoning": r["reasoning"],
                    "category": r["category"],
                    "alternatives": _loads(r["alternatives"]) or [],
                    "participants": _loads(r["participants"]) or [],
                    "status": r["status"] if r["status"] in ("active", "superseded") else "retired",
                    "created_at": r["decided_at"],
                    "updated_at": r["decided_at"],
                }
            )
        for r in rows("lessons"):
            data["lessons"].append(
                {
                    "problem": r["problem"],
                    "solution": r["solution"],
                    "what_worked": r["what_worked"] or "",
                    "what_failed": r["what_failed"] or "",
                    "tags": _loads(r["tags"]) or [],
                    "apply_count": r["apply_count"] or 0,
                    "status": "active" if r["status"] == "active" else "retired",
                    "created_at": r["learned_at"],
                    "updated_at": r["learned_at"],
                }
            )
        for r in rows("why_records"):
            data["why_notes"].append(
                {
                    "file_path": r["file_path"],
                    "start_line": r["start_line"],
                    "end_line": r["end_line"],
                    "what": r["what"],
                    "why": r["why"],
                    "author": r["who"] or "",
                    "decision_id": legacy_ids.get(r["decision_id"]),
                    "status": "active" if r["status"] == "active" else "retired",
                    "created_at": r["when"],
                    "updated_at": r["when"],
                }
            )
        for r in rows("conventions"):
            data["conventions"].append(
                {
                    "key": f"legacy.{r['category']}.{r['pattern']}".lower().replace(" ", "_"),
                    "category": r["category"],
                    "value": r["pattern"],
                    "description": r["name"],
                    "example": r["example"] or "",
                    "source": "manual",
                }
            )
        ctx = rows("project_context")
        if ctx:
            c = ctx[0]
            for old, new in (("description", "description"), ("current_goal", "goal"), ("current_feature", "current_feature")):
                if c.get(old):
                    data["context"][new] = c[old]
            if c.get("domain") and c["domain"] != "unknown":
                data["context"]["domain"] = c["domain"]
            if _loads(c.get("related_files")):
                data["context"]["related_files"] = _loads(c["related_files"])
        src.close()
        return self.import_data(data)

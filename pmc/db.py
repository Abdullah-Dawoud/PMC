"""SQLite storage: one database file per project, versioned schema, full-text search.

All writes go through :meth:`Database.transaction`, which serialises access with a
lock (so the MCP server can call it from worker threads) and wraps the work in an
``IMMEDIATE`` transaction (so a CLI and a server can share the file safely in WAL mode).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    decision      TEXT NOT NULL,
    reasoning     TEXT NOT NULL DEFAULT '',
    category      TEXT NOT NULL DEFAULT 'general',
    alternatives  TEXT NOT NULL DEFAULT '[]',
    tags          TEXT NOT NULL DEFAULT '[]',
    participants  TEXT NOT NULL DEFAULT '[]',
    status        TEXT NOT NULL DEFAULT 'active'
                  CHECK (status IN ('active', 'superseded', 'retired')),
    superseded_by INTEGER REFERENCES decisions(id) ON DELETE SET NULL,
    status_reason TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_status ON decisions(status, category);

CREATE TABLE IF NOT EXISTS lessons (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    problem         TEXT NOT NULL,
    solution        TEXT NOT NULL,
    what_worked     TEXT NOT NULL DEFAULT '',
    what_failed     TEXT NOT NULL DEFAULT '',
    tags            TEXT NOT NULL DEFAULT '[]',
    apply_count     INTEGER NOT NULL DEFAULT 0,
    last_applied_at TEXT,
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    status_reason   TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lessons_status ON lessons(status);

CREATE TABLE IF NOT EXISTS why_notes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path     TEXT NOT NULL,
    symbol        TEXT,
    start_line    INTEGER,
    end_line      INTEGER,
    anchor_text   TEXT,
    what          TEXT NOT NULL DEFAULT '',
    why           TEXT NOT NULL,
    author        TEXT NOT NULL DEFAULT '',
    decision_id   INTEGER REFERENCES decisions(id) ON DELETE SET NULL,
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    status_reason TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_why_file ON why_notes(file_path, status);

CREATE TABLE IF NOT EXISTS conventions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    key           TEXT NOT NULL UNIQUE,
    category      TEXT NOT NULL DEFAULT 'general',
    value         TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    example       TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'detected')),
    confidence    REAL,
    evidence      INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    status_reason TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS context (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
    kind UNINDEXED,
    item_id UNINDEXED,
    title,
    body,
    tags,
    tokenize = 'porter unicode61 remove_diacritics 2'
);
"""

_MIGRATIONS: dict[int, str] = {1: _SCHEMA_V1}


class Database:
    """A thin, thread-safe wrapper around one SQLite file."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: we issue BEGIN/COMMIT ourselves.
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._depth = 0
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 10000")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
        self._migrate()
        self.has_fts = self._ensure_fts()

    # ------------------------------------------------------------------ setup
    def _migrate(self) -> None:
        with self.transaction() as conn:
            current = conn.execute("PRAGMA user_version").fetchone()[0]
            if current > SCHEMA_VERSION:
                raise RuntimeError(f"Database {self.path} uses schema v{current}, newer than this PMC (v{SCHEMA_VERSION}). Upgrade PMC.")
            for version in range(current + 1, SCHEMA_VERSION + 1):
                for statement in _split_sql(_MIGRATIONS[version]):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {version}")

    def _ensure_fts(self) -> bool:
        try:
            with self.transaction() as conn:
                conn.execute(_FTS_SCHEMA)
            return True
        except sqlite3.OperationalError:
            return False  # SQLite built without FTS5: search falls back to LIKE.

    # ------------------------------------------------------------- execution
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a block atomically. Nested calls join the outer transaction."""
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield self._conn
                finally:
                    self._depth -= 1
                return
            self._conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            finally:
                self._depth = 0

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return row[0] if row else None

    # ---------------------------------------------------------- search index
    def index(self, kind: str, item_id: int, title: str, body: str, tags: str = "") -> None:
        if not self.has_fts:
            return
        with self.transaction() as conn:
            conn.execute("DELETE FROM search_index WHERE kind = ? AND item_id = ?", (kind, item_id))
            conn.execute(
                "INSERT INTO search_index (kind, item_id, title, body, tags) VALUES (?, ?, ?, ?, ?)",
                (kind, item_id, title, body, tags),
            )

    def unindex(self, kind: str, item_id: int) -> None:
        if not self.has_fts:
            return
        with self.transaction() as conn:
            conn.execute("DELETE FROM search_index WHERE kind = ? AND item_id = ?", (kind, item_id))

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _split_sql(script: str) -> list[str]:
    """Split a schema script into statements (our schema has no ';' inside literals)."""
    return [s.strip() for s in script.split(";") if s.strip()]

"""Find which project we are working on and where its memory lives.

Resolution order for the project root:

1. an explicit path (``--project`` on the CLI / ``project`` argument)
2. ``PMC_PROJECT`` environment variable
3. the nearest folder (from the current directory upwards) that has ``.pmc/memory.db``
4. the nearest folder that has ``.git``
5. ``CLAUDE_PROJECT_DIR`` if set (Claude Code exports it)
6. the current directory

The database is ``<root>/.pmc/memory.db`` unless ``PMC_DB`` points elsewhere.
"""

from __future__ import annotations

import os
from pathlib import Path

DB_DIRNAME = ".pmc"
DB_FILENAME = "memory.db"
LEGACY_DB = Path.home() / ".pmc" / "pmc.db"  # PMC 1.x kept one global database here

_GITIGNORE = "# PMC memory database (export with `pmc export` to share it through git)\n*.db\n*.db-wal\n*.db-shm\n"


def find_project_root(explicit: str | os.PathLike | None = None, cwd: str | os.PathLike | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("PMC_PROJECT")
    if env:
        return Path(env).expanduser().resolve()
    start = Path(cwd or os.getcwd()).resolve()
    chain = [start, *start.parents]
    for p in chain:
        if (p / DB_DIRNAME / DB_FILENAME).is_file():
            return p
    for p in chain:
        if (p / ".git").exists():
            return p
    claude_dir = os.environ.get("CLAUDE_PROJECT_DIR")
    if claude_dir and Path(claude_dir).is_dir():
        return Path(claude_dir).resolve()
    return start


def database_path(root: Path) -> Path:
    env = os.environ.get("PMC_DB")
    if env:
        return Path(env).expanduser().resolve()
    return root / DB_DIRNAME / DB_FILENAME


def prepare_data_dir(db_path: Path) -> None:
    """Create ``.pmc/`` with a .gitignore so the binary database is never committed by accident."""
    folder = db_path.parent
    folder.mkdir(parents=True, exist_ok=True)
    gitignore = folder / ".gitignore"
    if folder.name == DB_DIRNAME and not gitignore.exists():
        try:
            gitignore.write_text(_GITIGNORE, encoding="utf-8")
        except OSError:
            pass

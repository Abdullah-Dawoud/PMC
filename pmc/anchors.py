"""Keep why-notes attached to code even as line numbers drift.

A note stores the text of the lines it explains (``anchor_text``) and, optionally,
the symbol it is about. When it is read back, the anchor is looked up in the
current file so the note reports where that code lives *now*:

* ``ok``           - the code is still at the recorded lines
* ``moved``        - same code, different lines (line numbers are updated)
* ``changed``      - the code was edited, but the symbol is still there
* ``stale``        - neither the code nor the symbol can be found
* ``file_missing`` - the file is gone
* ``unanchored``   - no lines or symbol were recorded, the note covers the whole file
"""

from __future__ import annotations

import re
from pathlib import Path

MAX_ANCHOR_LINES = 80
MAX_FILE_BYTES = 4_000_000


def read_lines(path: Path) -> list[str] | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def capture(lines: list[str], start: int, end: int) -> str | None:
    """Return lines ``start..end`` (1-based, inclusive) as anchor text."""
    if start < 1 or end < start or start > len(lines):
        return None
    chunk = lines[start - 1 : min(end, len(lines), start - 1 + MAX_ANCHOR_LINES)]
    text = "\n".join(line.rstrip() for line in chunk)
    return text if text.strip() else None


def _definition_pattern(symbol: str) -> re.Pattern[str]:
    name = re.escape(symbol.split(".")[-1])
    return re.compile(
        rf"^\s*(?:export\s+)?(?:default\s+)?(?:pub(?:\([^)]*\))?\s+)?(?:public|private|protected|internal|static|async|abstract|final|override|virtual|\s)*"
        rf"(?:def|class|function\*?|func|fn|interface|struct|enum|trait|type|impl|module|const|let|var|val)\s+{name}\b"
        rf"|^\s*(?:export\s+)?(?:const|let|var)\s+{name}\s*[:=]"
        rf"|^\s*{name}\s*[:=]\s*(?:async\s*)?(?:function|\()"
        rf"|^\s*(?:public|private|protected|internal|static|async|override|virtual|\s)+[\w<>\[\],? ]+\s+{name}\s*\("
    )


def find_symbol(lines: list[str], symbol: str) -> int | None:
    """1-based line number of the definition of *symbol*, if any."""
    pattern = _definition_pattern(symbol)
    for i, line in enumerate(lines, 1):
        if pattern.search(line):
            return i
    return None


def block_end(lines: list[str], start: int) -> int:
    """Best-effort last line (1-based) of the block that starts at *start*.

    Indentation-based for ``def ...:``-style blocks, brace counting for C-like ones.
    """
    i = start - 1
    if i >= len(lines):
        return start
    head = lines[i]
    limit = min(len(lines), i + MAX_ANCHOR_LINES)
    if head.rstrip().endswith(":") or re.match(r"\s*(?:async\s+)?(?:def|class)\b", head):
        indent = len(head) - len(head.lstrip())
        end = i
        j = i + 1
        while j < len(lines) and not head.rstrip().endswith(":") and j < limit:  # multi-line signature
            end = j
            if lines[j].rstrip().endswith(":"):
                break
            j += 1
        for k in range(end + 1, limit):
            line = lines[k]
            if not line.strip():
                continue
            if len(line) - len(line.lstrip()) <= indent:
                break
            end = k
        return end + 1
    depth, seen = 0, False
    for k in range(i, limit):
        code = re.sub(r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|//.*$)", "", lines[k])
        depth += code.count("{") - code.count("}")
        seen = seen or "{" in code
        if seen and depth <= 0:
            return k + 1
        if not seen and k > i + 2:
            break
    return start


def _find_anchor(lines: list[str], anchor: str, hint: int | None) -> int | None:
    wanted = [line.strip() for line in anchor.splitlines()]
    # Skip leading blank lines for a cheaper first-line probe.
    first = next((i for i, w in enumerate(wanted) if w), None)
    if first is None:
        return None
    stripped = [line.strip() for line in lines]
    n = len(wanted)
    hits = []
    for i, line in enumerate(stripped):
        if line != wanted[first]:
            continue
        start = i - first
        if start < 0 or start + n > len(stripped):
            continue
        if stripped[start : start + n] == wanted:
            hits.append(start + 1)
    if not hits:
        return None
    if hint is None:
        return hits[0]
    return min(hits, key=lambda s: abs(s - hint))


def locate(root: Path, note: dict) -> dict:
    """Work out where a note's code is now. Returns status, start_line, end_line."""
    path = Path(note["file_path"])
    if not path.is_absolute():
        path = root / path
    start, end = note.get("start_line"), note.get("end_line")
    length = (end - start) if (start and end) else 0
    lines = read_lines(path)
    if lines is None:
        return {"status": "file_missing" if not path.exists() else "unreadable", "start_line": start, "end_line": end}

    anchor = note.get("anchor_text")
    symbol = note.get("symbol")
    if anchor:
        found = _find_anchor(lines, anchor, start)
        if found is not None:
            n = len(anchor.splitlines())
            return {"status": "ok" if found == start else "moved", "start_line": found, "end_line": found + n - 1}
    if symbol:
        found = find_symbol(lines, symbol)
        if found is not None:
            status = "changed" if anchor else ("ok" if (start in (None, found)) else "moved")
            return {"status": status, "start_line": found, "end_line": found + length}
    if anchor or symbol:
        return {"status": "stale", "start_line": start, "end_line": end}
    if start:
        return {"status": "ok" if start <= len(lines) else "stale", "start_line": start, "end_line": end}
    return {"status": "unanchored", "start_line": None, "end_line": None}

"""Small text helpers: tokenising, fuzzy matching, naming styles, ids."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from difflib import SequenceMatcher

_TOKEN = re.compile(r"[\w][\w+#]*(?:[.-][\w+#]+)*", re.UNICODE)

STOPWORDS = frozenset(
    """a an and are as at be but by can could do does for from had has have how i if in into is it its
    let lets maybe me might my no not of on or our should so some than that the their them then there
    these this those to try trying us use used using via want was we were what when where which while who
    why will with would you your instead switch switching move moving add adding""".split()
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text or "")]


def content_tokens(text: str) -> list[str]:
    return [t for t in tokens(text) if t not in STOPWORDS and (len(t) > 1 or not t.isascii())]


def similarity(a: str, b: str) -> float:
    a, b = " ".join(tokens(a)), " ".join(tokens(b))
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _token_match(needle: str, hay: str) -> bool:
    if needle == hay:
        return True
    short, long_ = sorted((needle, hay), key=len)
    if len(short) >= 4 and long_.startswith(short) and len(short) / len(long_) >= 0.7:
        return True  # mongo ~ mongodb, postgres ~ postgresql
    return len(short) >= 5 and SequenceMatcher(None, needle, hay).ratio() >= 0.88


def mentions(option: str, text: str) -> bool:
    """True when *text* talks about *option* (all of its meaningful words appear, fuzzily)."""
    wanted = content_tokens(option) or tokens(option)
    if not wanted:
        return False
    have = set(tokens(text))
    hits = sum(1 for w in wanted if any(_token_match(w, h) for h in have))
    needed = len(wanted) if len(wanted) <= 2 else max(2, round(len(wanted) * 2 / 3))
    return hits >= needed


def fts_query(text: str) -> str | None:
    """Turn free text into a safe FTS5 query: any word, prefix-matched."""
    words = content_tokens(text) or tokens(text)
    if not words:
        return None
    parts = []
    for w in dict.fromkeys(words):  # dedupe, keep order
        w = w.replace('"', "")
        parts.append(f'"{w}"*' if len(w) >= 3 else f'"{w}"')
    return " OR ".join(parts)


def naming_style(name: str) -> str | None:
    """Classify an identifier. Returns None when the name is ambiguous (e.g. ``main``)."""
    name = name.strip("_")
    if not name or name[0].isdigit():
        return None
    if re.fullmatch(r"[A-Z0-9]+(?:_[A-Z0-9]+)+", name) or (len(name) > 1 and re.fullmatch(r"[A-Z]+[0-9]*", name)):
        return "UPPER_CASE"
    if re.fullmatch(r"[a-z0-9]+(?:_[a-z0-9]+)+", name):
        return "snake_case"
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", name):
        return "kebab-case"
    if re.fullmatch(r"[A-Z][a-zA-Z0-9]*", name):
        return "PascalCase"
    if re.fullmatch(r"[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+", name):
        return "camelCase"
    return None


# --- ids ---------------------------------------------------------------------
PREFIX = {"decision": "D", "lesson": "L", "why": "W", "convention": "C"}
KIND_BY_PREFIX = {v: k for k, v in PREFIX.items()}


def ref(kind: str, item_id: int) -> str:
    return f"{PREFIX[kind]}{item_id}"


def parse_ref(value: str | int, kind: str | None = None) -> tuple[str, int]:
    """Parse ``"D12"`` / ``"12"`` / ``12`` into ``(kind, 12)``."""
    s = str(value).strip().upper()
    m = re.fullmatch(r"([DLWC])?-?(\d+)", s)
    if not m:
        raise ValueError(f"Not a valid id: {value!r} (expected something like D12, L3, W7, C2)")
    found = KIND_BY_PREFIX.get(m.group(1)) if m.group(1) else None
    if kind and found and found != kind:
        raise ValueError(f"{value!r} is a {found} id, expected a {kind} id")
    resolved = found or kind
    if not resolved:
        raise ValueError(f"Cannot tell what {value!r} refers to; use a prefix (D, L, W, C)")
    return resolved, int(m.group(2))


def clean_list(values) -> list[str]:
    """Normalise tags / participants: accept a list or a comma separated string."""
    if values is None:
        return []
    if isinstance(values, str):
        values = values.split(",")
    out: list[str] = []
    for v in values:
        v = str(v).strip()
        if v and v.lower() not in (x.lower() for x in out):
            out.append(v)
    return out

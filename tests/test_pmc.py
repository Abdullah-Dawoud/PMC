"""PMC test suite. Run: python -m pytest  (or python -m unittest discover tests)."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from pmc import Memory, NotFound
from pmc.text import mentions, naming_style, parse_ref

try:
    import mcp  # noqa: F401

    HAS_MCP = True
except ImportError:  # pragma: no cover
    HAS_MCP = False

from contextlib import asynccontextmanager


@asynccontextmanager
async def mcp_client(target):
    """Connect to an in-process server or StdioServerParameters with MCP SDK 2.x or 1.x."""
    try:
        from mcp import Client  # SDK 2.x

        async with Client(target) as client:
            yield client
        return
    except ImportError:
        pass
    from mcp import ClientSession, StdioServerParameters  # SDK 1.x

    if isinstance(target, StdioServerParameters):
        from mcp.client.stdio import stdio_client

        async with stdio_client(target) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            yield session
    else:
        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(target._mcp_server) as session:
            yield session


def is_error(result) -> bool:
    return bool(getattr(result, "is_error", None) if hasattr(result, "is_error") else result.isError)


def structured(result) -> dict:
    return result.structured_content if hasattr(result, "structured_content") else result.structuredContent


class ProjectCase(unittest.TestCase):
    """Every test gets a fresh, isolated project folder."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"
        self.root.mkdir()
        self.root = self.root.resolve()  # macOS /var -> /private/var, Windows 8.3 short names
        (self.root / ".git").mkdir()
        self._env = {k: os.environ.pop(k) for k in ("PMC_PROJECT", "PMC_DB") if k in os.environ}
        self.m = Memory(self.root)

    def tearDown(self) -> None:
        self.m.close()
        os.environ.update(self._env)
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text), encoding="utf-8")
        return p


class TestText(unittest.TestCase):
    def test_mentions(self):
        self.assertTrue(mentions("MongoDB", "let's use mongo for this"))
        self.assertTrue(mentions("PostgreSQL", "switch to postgres"))
        self.assertTrue(mentions("Redux Toolkit", "add redux toolkit"))
        self.assertFalse(mentions("Redux Toolkit", "add redux"))
        self.assertFalse(mentions("React", "make it reactive"))
        self.assertFalse(mentions("a", "anything at all"))

    def test_naming(self):
        self.assertEqual(naming_style("get_user"), "snake_case")
        self.assertEqual(naming_style("getUser"), "camelCase")
        self.assertEqual(naming_style("UserService"), "PascalCase")
        self.assertEqual(naming_style("MAX_SIZE"), "UPPER_CASE")
        self.assertIsNone(naming_style("main"))  # ambiguous: old PMC counted this as camelCase

    def test_ids(self):
        self.assertEqual(parse_ref("d12"), ("decision", 12))
        self.assertEqual(parse_ref("7", "lesson"), ("lesson", 7))
        with self.assertRaises(ValueError):
            parse_ref("L3", "decision")
        with self.assertRaises(ValueError):
            parse_ref("12")


class TestProjectResolution(ProjectCase):
    def test_db_lives_in_project(self):
        self.assertEqual(Path(self.m.db.path), self.root / ".pmc" / "memory.db")
        self.assertTrue((self.root / ".pmc" / ".gitignore").is_file())

    def test_subfolder_finds_project(self):
        from pmc.config import find_project_root

        sub = self.root / "src" / "deep"
        sub.mkdir(parents=True)
        self.assertEqual(find_project_root(cwd=sub), self.root.resolve())

    def test_projects_are_isolated(self):
        other = self.root.parent / "other"
        other.mkdir()
        self.m.record_decision("Use SQLite", "SQLite")
        with Memory(other) as m2:
            self.assertEqual(m2.list_decisions(), [])


class TestDecisions(ProjectCase):
    def test_record_search_check(self):
        d = self.m.record_decision(
            "Use PostgreSQL",
            "PostgreSQL 16",
            "Complex relations",
            "architecture",
            [{"option": "MongoDB", "why_rejected": "Joins were painful"}, "SQLite: no concurrency"],
        )
        self.assertEqual(d["id"], "D1")
        self.assertEqual(len(d["alternatives"]), 2)
        self.assertEqual(self.m.search("postgres")[0]["id"], "D1")
        r = self.m.check("we should switch to mongo")
        self.assertFalse(r["ok"])
        self.assertEqual(r["conflicts"][0]["rejected_option"], "MongoDB")
        self.assertTrue(self.m.check("add a Redis cache")["ok"])

    def test_warns_on_conflict_and_duplicate(self):
        self.m.record_decision("Use PostgreSQL", "PostgreSQL", alternatives=["MongoDB: no joins"])
        d = self.m.record_decision("Database", "Move to MongoDB")
        self.assertTrue(any("rejected 'MongoDB'" in w for w in d["warnings"]))
        d = self.m.record_decision("Use PostgreSQL!", "Postgres again")
        self.assertTrue(any("duplicate" in w for w in d["warnings"]))

    def test_supersede_and_history(self):
        old = self.m.record_decision("Use REST", "REST API", alternatives=["GraphQL: overkill"])
        new = self.m.record_decision("Use GraphQL", "GraphQL API", supersedes=old["id"])
        self.assertNotIn("warnings", new)
        self.assertEqual(self.m.get(old["id"])["status"], "superseded")
        self.assertEqual(self.m.get(old["id"])["superseded_by"], new["id"])
        self.assertTrue(self.m.check("use GraphQL")["ok"])  # the old rejection no longer applies
        self.assertEqual(self.m.search("REST"), [])
        self.assertEqual(self.m.search("REST", include_inactive=True)[0]["id"], old["id"])

    def test_update_retire_restore_forget(self):
        d = self.m.record_decision("Use tabs", "Tabs")
        self.assertEqual(self.m.update(d["id"], {"reasoning": "Accessibility"})["reasoning"], "Accessibility")
        with self.assertRaises(ValueError):
            self.m.update(d["id"], {"status": "active"})
        self.assertEqual(self.m.retire(d["id"], "team changed mind")["status"], "retired")
        self.assertEqual(self.m.restore(d["id"])["status"], "active")
        self.m.forget(d["id"])
        with self.assertRaises(NotFound):
            self.m.get(d["id"])
        self.assertEqual(self.m.search("tabs", include_inactive=True), [])


class TestLessons(ProjectCase):
    def test_lessons(self):
        l = self.m.record_lesson("S3 upload fails with 403", "Add bucket policy", tags="aws,S3")
        self.assertEqual(self.m.recall_lessons(tags=["s3"])[0]["id"], l["id"])
        self.assertEqual(self.m.recall_lessons(tags=["db"]), [])
        self.assertEqual(self.m.recall_lessons(query="upload 403")[0]["id"], l["id"])
        dup = self.m.record_lesson("S3 uploads fail with 403", "something else")
        self.assertTrue(dup["duplicate"])
        self.assertEqual(self.m.mark_lesson_applied(l["id"])["apply_count"], 1)
        self.assertEqual(len(self.m.recall_lessons()), 1)

    def test_check_returns_related_lessons(self):
        self.m.record_lesson("Webhook retries flood the queue", "Make handlers idempotent", tags=["webhook"])
        r = self.m.check("add a webhook endpoint for payments")
        self.assertEqual(r["related_lessons"][0]["id"], "L1")


class TestWhyNotes(ProjectCase):
    SRC = """\
    import time


    def charge(card):
        # retry three times
        for _ in range(3):
            time.sleep(2)
        return True
    """

    def test_note_follows_code(self):
        f = self.write("src/pay.py", self.SRC)
        n = self.m.add_why("src/pay.py", "Gateway is slow; 2s back-off avoids rate limits", what="Retry loop", start_line=6, end_line=7)
        self.assertEqual(n["location"]["status"], "ok")
        self.assertEqual(len(self.m.explain("src/pay.py", line=7)), 1)
        self.assertEqual(self.m.explain("src/pay.py", line=2), [])
        # Insert lines above: the note must move with the code.
        f.write_text("# header\n# more\n" + f.read_text(), encoding="utf-8")
        notes = self.m.explain(str(f), line=9)  # absolute path works too
        self.assertEqual(notes[0]["location"]["status"], "moved")
        self.assertEqual(notes[0]["location"]["start_line"], 8)
        report = self.m.check_why_notes(refresh=True)
        self.assertEqual(report["refreshed"], [n["id"]])
        self.assertEqual(self.m.get(n["id"])["location"]["status"], "ok")

    def test_symbol_anchor_and_stale(self):
        f = self.write("src/pay.py", self.SRC)
        n = self.m.add_why("src/pay.py", "Must stay synchronous for the legacy caller", symbol="charge")
        self.assertEqual(n["start_line"], 4)
        f.write_text("\n\n" + f.read_text().replace("range(3)", "range(5)"), encoding="utf-8")
        self.assertEqual(self.m.explain("src/pay.py", symbol="charge")[0]["location"]["status"], "changed")
        f.write_text("print('gone')\n", encoding="utf-8")
        self.assertEqual(self.m.explain("src/pay.py")[0]["location"]["status"], "stale")
        f.unlink()
        self.assertEqual(self.m.explain("src/pay.py")[0]["location"]["status"], "file_missing")

    def test_link_to_decision(self):
        self.write("a.py", "x = 1\n")
        d = self.m.record_decision("Globals ok here", "Keep module global")
        n = self.m.add_why("a.py", "See decision", start_line=1, decision=d["id"])
        self.assertEqual(n["decision"], d["id"])
        self.assertEqual(self.m.get(d["id"])["why_notes"], [n["id"]])
        with self.assertRaises(NotFound):
            self.m.add_why("a.py", "bad link", decision="D99")


class TestScanAndConventions(ProjectCase):
    def make_python_project(self):
        self.write(
            "pyproject.toml",
            """\
        [project]
        name = "demo"
        dependencies = ["fastapi>=0.110", "sqlalchemy"]
        [tool.ruff]
        line-length = 100
        """,
        )
        self.write("uv.lock", "")
        body = "".join(
            f'''
def handler_number_{i}(request: dict) -> dict:
    """Handle."""
    value = request.get("key_{i}")
    return {{"value": value}}

'''
            for i in range(8)
        )
        self.write("app/routes.py", body + "class UserService:\n    pass\n\nclass OrderRepo:\n    pass\n")
        self.write("tests/test_routes.py", "def test_ok():\n    assert True\n")

    def test_scan_detects_stack_and_conventions(self):
        self.make_python_project()
        r = self.m.scan()
        self.assertEqual(r["domain"], "api")
        self.assertIn("FastAPI", r["frameworks"])
        self.assertEqual(r["package_managers"][0], "uv")
        keys = {c["key"]: c["value"] for c in r["conventions"]}
        self.assertEqual(keys["python.function_naming"], "snake_case")
        self.assertEqual(keys["python.quotes"], "double")
        self.assertEqual(keys["tooling.package_manager"], "uv")
        self.assertIn("Ruff", keys["tooling.lint_format"])
        self.assertEqual(self.m.get_context()["domain"], "api")

    def test_rescan_does_not_duplicate_and_keeps_manual(self):
        self.make_python_project()
        self.m.scan()
        n1 = len(self.m.list_conventions())
        self.m.add_convention("python.quotes", "single", "style")
        self.m.scan()
        convs = {c["key"]: c for c in self.m.list_conventions()}
        self.assertEqual(len(convs), n1)
        self.assertEqual(convs["python.quotes"]["value"], "single")
        self.assertEqual(convs["python.quotes"]["source"], "manual")

    def test_convention_conflicts(self):
        self.make_python_project()
        self.m.scan()
        r = self.m.check("name it getUserData in camelCase and install with pip")
        found = {c["suggested"] for c in r["convention_conflicts"]}
        self.assertIn("camelCase", found)
        self.assertIn("pip", found)

    def test_js_project(self):
        self.write("package.json", json.dumps({"dependencies": {"react": "^18", "next": "14"}, "devDependencies": {"vitest": "1"}}))
        self.write("pnpm-lock.yaml", "")
        code = "".join(f"export function loadItem{i}(id) {{\n  const name = 'x{i}'\n  return fetchThing(id)\n}}\n\n" for i in range(12))
        self.write("src/items.js", code)
        r = self.m.scan(save=False)
        keys = {c["key"]: c["value"] for c in r["conventions"]}
        self.assertEqual(r["domain"], "web")
        self.assertEqual(keys["javascript.function_naming"], "camelCase")
        self.assertEqual(keys["javascript.quotes"], "single")
        self.assertEqual(keys["javascript.semicolons"], "no")
        self.assertEqual(keys["javascript.indent"], "2 spaces")
        self.assertEqual(keys["tooling.package_manager"], "pnpm")
        self.assertEqual(self.m.list_conventions(), [])  # save=False stored nothing


class TestContextBriefingExport(ProjectCase):
    def test_partial_context_update(self):
        self.m.set_context(goal="Launch beta", description="Payments app")
        ctx = self.m.set_context(current_feature="Refunds")
        self.assertEqual(ctx["goal"], "Launch beta")
        self.assertEqual(ctx["current_feature"], "Refunds")
        self.assertIsNone(self.m.set_context(goal="")["goal"])
        with self.assertRaises(ValueError):
            self.m.set_context(bogus="x")

    def test_domain_hint(self):
        self.m.set_context(domain="game")
        self.assertTrue(self.m.check("use setTimeout for the enemy spawn")["notes"])

    def test_briefing(self):
        self.m.set_context(goal="Launch beta")
        self.m.record_decision("Use Stripe", "Stripe", "Best docs", alternatives=["PayPal: fees"])
        self.m.record_lesson("Webhook signature fails", "Use raw body")
        text = self.m.briefing()
        for needle in ("Launch beta", "D1", "PayPal", "L1", "Webhook"):
            self.assertIn(needle, text)

    def test_export_import_roundtrip(self):
        self.write("a.py", "x = 1\n")
        d1 = self.m.record_decision("Use REST", "REST", alternatives=["SOAP: old"])
        self.m.record_decision("Use GraphQL", "GraphQL", supersedes=d1["id"])
        self.m.record_lesson("Slow tests", "Run in parallel", tags=["ci"])
        self.m.add_why("a.py", "global on purpose", start_line=1, decision="D2")
        self.m.add_convention("api.style", "GraphQL")
        self.m.set_context(goal="Ship")
        data = json.loads(json.dumps(self.m.export_data()))
        other = self.root.parent / "copy"
        other.mkdir()
        with Memory(other) as m2:
            r = m2.import_data(data)
            self.assertEqual(r["imported"], {"decision": 2, "lesson": 1, "why": 1, "convention": 1})
            self.assertEqual(m2.get("D1")["superseded_by"], "D2")
            self.assertEqual(m2.get("W1")["decision"], "D2")
            self.assertEqual(m2.get_context()["goal"], "Ship")
            again = m2.import_data(data)
            self.assertEqual(again["imported"]["decision"], 0)

    def test_import_legacy_v1_database(self):
        legacy = self.root.parent / "legacy.db"
        con = sqlite3.connect(legacy)
        con.executescript("""
            CREATE TABLE decisions (decision_id TEXT, title TEXT, category TEXT, decision TEXT, reasoning TEXT,
              decided_at TEXT, participants TEXT, alternatives TEXT, status TEXT);
            CREATE TABLE lessons (lesson_id TEXT, problem TEXT, solution TEXT, what_worked TEXT, what_failed TEXT,
              tags TEXT, learned_at TEXT, apply_count INTEGER, status TEXT);
            CREATE TABLE why_records (record_id TEXT, file_path TEXT, start_line INT, end_line INT, what TEXT, why TEXT,
              "when" TEXT, who TEXT, decision_id TEXT, status TEXT);
            CREATE TABLE conventions (convention_id TEXT, name TEXT, category TEXT, pattern TEXT, example TEXT, detected_count INT);
            CREATE TABLE project_context (id INT, domain TEXT, description TEXT, current_feature TEXT, current_goal TEXT, related_files TEXT);
            INSERT INTO decisions VALUES ('ab12', 'Use PostgreSQL', 'architecture', 'PostgreSQL', 'Relations',
              '2026-01-01T00:00:00', '[]', '[{"option": "MongoDB", "why_rejected": "Failed"}]', 'active');
            INSERT INTO lessons VALUES ('cd34', 'S3 fail', 'Add policy', '', '', '["S3"]', '2026-01-02T00:00:00', 2, 'active');
            INSERT INTO why_records VALUES ('ef56', 'src/pay.cs', 42, 45, 'Timeout', 'API slow', '2026-01-03', 'Ana', 'ab12', 'active');
            INSERT INTO conventions VALUES ('gh78', 'Function naming: snake_case', 'naming', 'snake_case', '', 10);
            INSERT INTO project_context VALUES (1, 'web', 'Shop', '', 'Launch', '[]');
        """)
        con.commit()
        con.close()
        r = self.m.import_legacy(legacy)
        self.assertEqual(r["imported"], {"decision": 1, "lesson": 1, "why": 1, "convention": 1})
        self.assertFalse(self.m.check("use MongoDB")["ok"])
        self.assertEqual(self.m.get("W1")["decision"], "D1")
        self.assertEqual(self.m.get_context()["goal"], "Launch")


class TestCLI(ProjectCase):
    def run_cli(self, *args: str, code: int = 0) -> str:
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
        p = subprocess.run(
            [sys.executable, "-m", "pmc", "--project", str(self.root), *args], capture_output=True, text=True, env=env, timeout=60
        )
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p.stdout

    def test_cli_flow(self):
        self.assertIn(
            "D1", self.run_cli("decide", "Use SQLite", "--what", "SQLite", "--reason", "simple", "--rejected", "MongoDB:overkill")
        )
        self.assertIn("CONFLICT", self.run_cli("check", "move", "to", "MongoDB", code=2))
        out = json.loads(self.run_cli("--json", "search", "sqlite"))
        self.assertEqual(out[0]["id"], "D1")
        out = json.loads(self.run_cli("search", "sqlite", "--json"))  # flag after the command too
        self.assertEqual(out[0]["id"], "D1")
        self.run_cli("edit", "D1", 'tags=["db"]')
        self.assertIn("db", self.run_cli("show", "D1"))
        self.assertIn("Project memory", self.run_cli("brief"))
        self.run_cli("export", "--format", "markdown")
        self.assertTrue((self.root / ".pmc" / "MEMORY.md").is_file())
        self.assertIn(
            "error:",
            subprocess.run(
                [sys.executable, "-m", "pmc", "--project", str(self.root), "show", "D99"],
                capture_output=True,
                text=True,
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
            ).stderr,
        )


@unittest.skipUnless(HAS_MCP, "mcp not installed")
class TestMCPServer(ProjectCase):
    def test_tools_resources_prompts(self):
        from pmc.server import build_server

        server = build_server(self.m)
        self.write("svc.py", "def slow():\n    return 1\n")

        async def scenario():
            async with mcp_client(server) as c:
                names = {t.name for t in (await c.list_tools()).tools}
                self.assertTrue(
                    {"get_briefing", "record_decision", "check_suggestion", "explain_code", "scan_project", "forget_item"} <= names
                )
                r = await c.call_tool(
                    "record_decision",
                    {"title": "Use SQLite", "decision": "SQLite", "alternatives": [{"option": "MongoDB", "why_rejected": "No need"}]},
                )
                self.assertFalse(is_error(r))
                self.assertEqual(structured(r)["id"], "D1")
                r = await c.call_tool("check_suggestion", {"suggestion": "switch to mongodb"})
                self.assertFalse(structured(r)["ok"])
                r = await c.call_tool("add_why_note", {"file_path": "svc.py", "why": "intentionally tiny", "symbol": "slow"})
                self.assertEqual(structured(r)["location"]["status"], "ok")
                r = await c.call_tool("explain_code", {"file_path": "svc.py", "line": 1})
                self.assertEqual(structured(r)["count"], 1)
                r = await c.call_tool("get_item", {"id": "D42"})  # friendly error, not a crash
                self.assertTrue(is_error(r))
                self.assertIn("D42 does not exist", r.content[0].text)
                r = await c.call_tool("get_briefing", {})
                self.assertIn("Use SQLite", r.content[0].text)
                res = await c.read_resource("pmc://briefing")
                self.assertIn("Use SQLite", res.contents[0].text)
                res = await c.read_resource("pmc://item/D1")
                self.assertEqual(json.loads(res.contents[0].text)["title"], "Use SQLite")
                prompts = {p.name for p in (await c.list_prompts()).prompts}
                self.assertEqual(prompts, {"start_session", "wrap_up_session"})
                p = await c.get_prompt("start_session", {"task": "add caching"})
                self.assertIn("add caching", p.messages[0].content.text)

        asyncio.run(scenario())

    def test_stdio_subprocess(self):
        """Launch the real server over stdio, the way Claude Code / Desktop do."""
        from mcp import StdioServerParameters

        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "PMC_PROJECT": str(self.root)}
        params = StdioServerParameters(command=sys.executable, args=["-m", "pmc.server"], env=env)

        async def scenario():
            async with mcp_client(params) as c:
                r = await c.call_tool("record_lesson", {"problem": "p", "solution": "s"})
                self.assertEqual(structured(r)["id"], "L1")

        asyncio.run(scenario())
        self.assertEqual(self.m.recall_lessons()[0]["problem"], "p")  # same database file


if __name__ == "__main__":
    unittest.main()

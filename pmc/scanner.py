"""Scan a codebase: languages, frameworks, tooling, domain and coding conventions.

Pure stdlib, read-only, bounded (file count and bytes are capped) so it stays fast
on large repositories.
"""

from __future__ import annotations

import ast
import io
import json
import os
import re
import tokenize
from collections import Counter
from pathlib import Path

from .text import naming_style

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    tomllib = None

IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".pmc",
    "node_modules",
    "bower_components",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".tox",
    ".nox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    "out",
    "target",
    ".next",
    ".nuxt",
    ".svelte-kit",
    ".output",
    ".turbo",
    ".cache",
    "coverage",
    "htmlcov",
    "vendor",
    "bin",
    "obj",
    ".idea",
    ".vscode",
    ".gradle",
    ".dart_tool",
    "Pods",
    "DerivedData",
    "Library",
    "Temp",
    "Logs",
    ".godot",
    "site-packages",
    ".eggs",
    "migrations",
}

LANGUAGES = {
    ".py": "Python",
    ".pyi": "Python",
    ".ipynb": "Jupyter",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".mts": "TypeScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".cs": "C#",
    ".c": "C",
    ".h": "C/C++",
    ".cpp": "C++",
    ".cc": "C++",
    ".hpp": "C++",
    ".rb": "Ruby",
    ".php": "PHP",
    ".swift": "Swift",
    ".m": "Objective-C",
    ".dart": "Dart",
    ".gd": "GDScript",
    ".lua": "Lua",
    ".scala": "Scala",
    ".ex": "Elixir",
    ".exs": "Elixir",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".sql": "SQL",
    ".sh": "Shell",
    ".ps1": "PowerShell",
    ".r": "R",
    ".jl": "Julia",
    ".zig": "Zig",
}
CODE_LANGUAGES = set(LANGUAGES.values()) - {"HTML", "CSS", "SCSS", "SQL", "Jupyter"}

# dependency name -> (label, domain or None)
FRAMEWORKS: dict[str, tuple[str, str | None]] = {
    # web front-end
    "react": ("React", "web"),
    "react-dom": ("React", "web"),
    "next": ("Next.js", "web"),
    "vue": ("Vue", "web"),
    "nuxt": ("Nuxt", "web"),
    "svelte": ("Svelte", "web"),
    "@sveltejs/kit": ("SvelteKit", "web"),
    "@angular/core": ("Angular", "web"),
    "astro": ("Astro", "web"),
    "@remix-run/react": ("Remix", "web"),
    "solid-js": ("Solid", "web"),
    "vite": ("Vite", "web"),
    "tailwindcss": ("Tailwind CSS", None),
    "streamlit": ("Streamlit", "data"),
    "gradio": ("Gradio", "ai"),
    # backends / APIs
    "express": ("Express", "api"),
    "fastify": ("Fastify", "api"),
    "koa": ("Koa", "api"),
    "@nestjs/core": ("NestJS", "api"),
    "hono": ("Hono", "api"),
    "flask": ("Flask", "api"),
    "django": ("Django", "api"),
    "fastapi": ("FastAPI", "api"),
    "starlette": ("Starlette", "api"),
    "aiohttp": ("aiohttp", "api"),
    "github.com/gin-gonic/gin": ("Gin", "api"),
    "github.com/labstack/echo/v4": ("Echo", "api"),
    "github.com/gofiber/fiber/v2": ("Fiber", "api"),
    "actix-web": ("Actix Web", "api"),
    "axum": ("Axum", "api"),
    "rocket": ("Rocket", "api"),
    "spring-boot-starter-web": ("Spring Boot", "api"),
    "rails": ("Rails", "api"),
    "laravel/framework": ("Laravel", "api"),
    "sqlalchemy": ("SQLAlchemy", None),
    "prisma": ("Prisma", None),
    "@prisma/client": ("Prisma", None),
    "drizzle-orm": ("Drizzle", None),
    "mongoose": ("Mongoose", None),
    # data / ML
    "pandas": ("pandas", "data"),
    "polars": ("Polars", "data"),
    "numpy": ("NumPy", "data"),
    "scikit-learn": ("scikit-learn", "data"),
    "pyspark": ("PySpark", "data"),
    "dbt-core": ("dbt", "data"),
    "apache-airflow": ("Airflow", "data"),
    "jupyter": ("Jupyter", "data"),
    "matplotlib": ("Matplotlib", "data"),
    "torch": ("PyTorch", "ai"),
    "tensorflow": ("TensorFlow", "ai"),
    "jax": ("JAX", "ai"),
    "transformers": ("Transformers", "ai"),
    # LLM / agents
    "anthropic": ("Anthropic SDK", "ai"),
    "@anthropic-ai/sdk": ("Anthropic SDK", "ai"),
    "openai": ("OpenAI SDK", "ai"),
    "langchain": ("LangChain", "ai"),
    "llama-index": ("LlamaIndex", "ai"),
    "mcp": ("MCP", "ai"),
    "@modelcontextprotocol/sdk": ("MCP", "ai"),
    "claude-agent-sdk": ("Claude Agent SDK", "ai"),
    # mobile
    "react-native": ("React Native", "mobile"),
    "expo": ("Expo", "mobile"),
    "flutter": ("Flutter", "mobile"),
    "@capacitor/core": ("Capacitor", "mobile"),
    "@ionic/core": ("Ionic", "mobile"),
    # desktop
    "electron": ("Electron", "desktop"),
    "@tauri-apps/api": ("Tauri", "desktop"),
    "tauri": ("Tauri", "desktop"),
    "pyqt5": ("PyQt", "desktop"),
    "pyqt6": ("PyQt", "desktop"),
    "pyside6": ("PySide", "desktop"),
    "wxpython": ("wxPython", "desktop"),
    "github.com/wailsapp/wails/v2": ("Wails", "desktop"),
    "avalonia": ("Avalonia", "desktop"),
    # games
    "pygame": ("Pygame", "game"),
    "arcade": ("Arcade", "game"),
    "phaser": ("Phaser", "game"),
    "bevy": ("Bevy", "game"),
    "monogame.framework.desktopgl": ("MonoGame", "game"),
    "pixi.js": ("PixiJS", "game"),
    "three": ("three.js", None),
    "babylonjs": ("Babylon.js", "game"),
    # CLIs
    "click": ("Click", "cli"),
    "typer": ("Typer", "cli"),
    "rich": ("Rich", None),
    "clap": ("clap", "cli"),
    "github.com/spf13/cobra": ("Cobra", "cli"),
    "commander": ("Commander", "cli"),
    "yargs": ("yargs", "cli"),
    "ink": ("Ink", "cli"),
}

TEST_FRAMEWORKS = {
    "pytest": "pytest",
    "jest": "Jest",
    "vitest": "Vitest",
    "mocha": "Mocha",
    "@playwright/test": "Playwright",
    "cypress": "Cypress",
    "rspec": "RSpec",
    "phpunit/phpunit": "PHPUnit",
    "xunit": "xUnit",
    "nunit": "NUnit",
    "junit": "JUnit",
    "hypothesis": "Hypothesis",
}
LINTERS = {
    "ruff": "Ruff",
    "black": "Black",
    "flake8": "Flake8",
    "pylint": "Pylint",
    "mypy": "mypy",
    "pyright": "Pyright",
    "isort": "isort",
    "eslint": "ESLint",
    "prettier": "Prettier",
    "@biomejs/biome": "Biome",
    "typescript": "TypeScript",
}

LOCKFILES = [
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "yarn"),
    ("bun.lockb", "bun"),
    ("bun.lock", "bun"),
    ("package-lock.json", "npm"),
    ("uv.lock", "uv"),
    ("poetry.lock", "poetry"),
    ("Pipfile.lock", "pipenv"),
    ("pdm.lock", "pdm"),
    ("Cargo.lock", "cargo"),
    ("go.sum", "go modules"),
    ("Gemfile.lock", "bundler"),
    ("composer.lock", "composer"),
    ("pubspec.lock", "pub"),
]
CONFIG_TOOLS = [
    ("ruff.toml", "Ruff"),
    (".ruff.toml", "Ruff"),
    (".flake8", "Flake8"),
    ("mypy.ini", "mypy"),
    ("pyrightconfig.json", "Pyright"),
    (".prettierrc", "Prettier"),
    (".prettierrc.json", "Prettier"),
    (".prettierrc.js", "Prettier"),
    ("prettier.config.js", "Prettier"),
    (".eslintrc", "ESLint"),
    (".eslintrc.js", "ESLint"),
    (".eslintrc.json", "ESLint"),
    (".eslintrc.cjs", "ESLint"),
    ("eslint.config.js", "ESLint"),
    ("eslint.config.mjs", "ESLint"),
    ("biome.json", "Biome"),
    (".editorconfig", "EditorConfig"),
    ("rustfmt.toml", "rustfmt"),
    (".golangci.yml", "golangci-lint"),
    (".pre-commit-config.yaml", "pre-commit"),
    ("tsconfig.json", "TypeScript"),
]

MAX_FILES = 20_000
MAX_SAMPLE_FILES = 400
MAX_SAMPLE_BYTES = 256_000
MIN_EVIDENCE = 5
MIN_CONFIDENCE = 0.6


# ============================================================================ walk
def _walk(root: Path):
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and not d.endswith(".egg-info"))
        for name in sorted(filenames):
            yield Path(dirpath) / name
            count += 1
            if count >= MAX_FILES:
                return


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_SAMPLE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def _dep_name(spec: str) -> str:
    return re.split(r"[\s<>=!~;\[(@,]", spec.strip(), maxsplit=1)[0].lower()


# ===================================================================== manifests
def _toml_deps_fallback(text: str) -> set[str]:
    """Rough pyproject parsing for Python 3.10 (no tomllib)."""
    deps: set[str] = set()
    for section in re.split(r"^(?=\[)", text, flags=re.M):
        header = section.split("]", 1)[0].lstrip("[").strip()
        body = section.split("]", 1)[1] if "]" in section else ""
        if header.startswith("tool."):
            deps.add(header.split(".")[1])
        if header == "project":
            for array in re.findall(r"^\s*dependencies\s*=\s*\[(.*?)\]", body, re.S | re.M):
                deps.update(_dep_name(q) for q in re.findall(r"[\"']([^\"']+)[\"']", array))
        elif "dependencies" in header:
            deps.update(_dep_name(q) for q in re.findall(r"[\"']([^\"']+)[\"']", body))
            deps.update(k.lower() for k in re.findall(r"^\s*([A-Za-z0-9_.\-]+)\s*=", body, re.M))
    return deps


def _python_deps(root: Path) -> set[str]:
    deps: set[str] = set()
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        text = _read(pyproject) or ""
        data = None
        if tomllib:
            try:
                data = tomllib.loads(text)
            except Exception:
                data = None
        if data:
            project = data.get("project", {})
            for spec in project.get("dependencies", []):
                deps.add(_dep_name(spec))
            for group in project.get("optional-dependencies", {}).values():
                deps.update(_dep_name(s) for s in group)
            for group in data.get("dependency-groups", {}).values():
                deps.update(_dep_name(s) for s in group if isinstance(s, str))
            poetry = data.get("tool", {}).get("poetry", {})
            deps.update(k.lower() for k in poetry.get("dependencies", {}))
            for group in poetry.get("group", {}).values():
                deps.update(k.lower() for k in group.get("dependencies", {}))
            for tool in data.get("tool", {}):
                deps.add(tool.lower())  # [tool.ruff], [tool.pytest...] etc. signal tooling
        else:
            deps.update(_toml_deps_fallback(text))
    for req in list(root.glob("requirements*.txt")) + list(root.glob("requirements/*.txt")):
        for line in (_read(req) or "").splitlines():
            line = line.strip()
            if line and not line.startswith(("#", "-")):
                deps.add(_dep_name(line))
    return {d.replace("_", "-") for d in deps if d}


def _node_manifest(root: Path) -> tuple[set[str], dict]:
    pkg = root / "package.json"
    if not pkg.is_file():
        return set(), {}
    try:
        data = json.loads(_read(pkg) or "{}")
    except json.JSONDecodeError:
        return set(), {}
    deps: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        deps.update(k.lower() for k in (data.get(key) or {}))
    return deps, data


def _other_deps(root: Path) -> set[str]:
    deps: set[str] = set()
    cargo = root / "Cargo.toml"
    if cargo.is_file():
        text = _read(cargo) or ""
        if tomllib:
            try:
                data = tomllib.loads(text)
                for key in ("dependencies", "dev-dependencies"):
                    deps.update(k.lower() for k in data.get(key, {}))
            except Exception:
                pass
    gomod = root / "go.mod"
    if gomod.is_file():
        deps.update(m.lower() for m in re.findall(r"^\s*(?:require\s+)?([\w.\-]+/[\w.\-/]+)\s+v", _read(gomod) or "", re.M))
    pubspec = root / "pubspec.yaml"
    if pubspec.is_file():
        text = _read(pubspec) or ""
        if re.search(r"^\s*flutter\s*:", text, re.M):
            deps.add("flutter")
    gemfile = root / "Gemfile"
    if gemfile.is_file():
        deps.update(m.lower() for m in re.findall(r"""^\s*gem\s+['"]([\w\-]+)""", _read(gemfile) or "", re.M))
    composer = root / "composer.json"
    if composer.is_file():
        try:
            data = json.loads(_read(composer) or "{}")
            deps.update(k.lower() for k in {**data.get("require", {}), **data.get("require-dev", {})})
        except json.JSONDecodeError:
            pass
    for csproj in list(root.glob("*.csproj")) + list(root.glob("*/*.csproj")):
        text = _read(csproj) or ""
        deps.update(m.lower() for m in re.findall(r'PackageReference\s+Include="([^"]+)"', text))
        if "<UseWPF>true" in text:
            deps.add("wpf")
        if "<UseWindowsForms>true" in text:
            deps.add("winforms")
    for gradle in ("build.gradle", "build.gradle.kts", "app/build.gradle", "app/build.gradle.kts", "pom.xml"):
        text = _read(root / gradle) or ""
        if "com.android" in text:
            deps.add("android")
        if "spring-boot" in text:
            deps.add("spring-boot-starter-web")
    return deps


# ======================================================================== styles
def _indent_style(texts: list[str]) -> tuple[str, int] | None:
    tabs = spaces = two = 0
    for text in texts:
        for line in text.splitlines():
            if not line.strip():
                continue
            if line.startswith("\t"):
                tabs += 1
            elif line.startswith(" "):
                width = len(line) - len(line.lstrip(" "))
                if width % 2:
                    continue  # alignment / continuation, not indentation
                spaces += 1
                if width % 4 == 2:
                    two += 1
    total = tabs + spaces
    if total < MIN_EVIDENCE * 4:
        return None
    if tabs > spaces:
        return "tabs", tabs
    return ("2 spaces" if two / max(spaces, 1) >= 0.15 else "4 spaces"), spaces


def _dominant(counter: Counter) -> tuple[str, int, int] | None:
    total = sum(counter.values())
    if total < MIN_EVIDENCE:
        return None
    value, count = counter.most_common(1)[0]
    if count / total < MIN_CONFIDENCE:
        return None
    return value, count, total


def _python_style(texts: list[str]) -> dict[str, Counter]:
    out = {k: Counter() for k in ("function_naming", "class_naming", "quotes", "type_hints", "docstrings")}
    lengths: list[int] = []
    for text in texts:
        lengths.extend(len(line) for line in text.splitlines() if line.strip())
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not (node.name.startswith("__") and node.name.endswith("__")):
                    style = naming_style(node.name)
                    if style:
                        out["function_naming"][style] += 1
                    args = [a for a in node.args.args + node.args.kwonlyargs if a.arg not in ("self", "cls")]
                    annotated = node.returns is not None or any(a.annotation is not None for a in args)
                    out["type_hints"]["annotated" if annotated else "unannotated"] += 1
                    if not node.name.startswith("_"):
                        out["docstrings"]["yes" if ast.get_docstring(node) else "no"] += 1
            elif isinstance(node, ast.ClassDef):
                style = naming_style(node.name)
                if style:
                    out["class_naming"][style] += 1
        try:
            for tok in tokenize.generate_tokens(io.StringIO(text).readline):
                if tok.type == tokenize.STRING:
                    body = tok.string.lstrip("rbuRBUfF")
                    if body.startswith(('"""', "'''")):
                        continue
                    if body[:1] in ("'", '"') and ("'" in body[1:-1] or '"' in body[1:-1]):
                        continue  # quote choice forced by content
                    out["quotes"]["double" if body.startswith('"') else "single"] += 1
        except (tokenize.TokenError, IndentationError, SyntaxError):
            pass
    if len(lengths) >= 50:
        lengths.sort()
        out["line_length_p95"] = Counter({str(lengths[int(len(lengths) * 0.95)]): len(lengths)})
    return out


_JS_FUNC = re.compile(
    r"\bfunction\s*\*?\s*([A-Za-z_$][\w$]*)|\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
)
_JS_CLASS = re.compile(r"\bclass\s+([A-Za-z_$][\w$]*)")
_JS_STRING = re.compile(r"""(?<![\w\\])(['"])(?:\\.|(?!\1)[^\\\n])*\1""")


def _js_style(texts: list[str]) -> dict[str, Counter]:
    out = {k: Counter() for k in ("function_naming", "class_naming", "quotes", "semicolons")}
    for text in texts:
        for m in _JS_FUNC.finditer(text):
            style = naming_style(m.group(1) or m.group(2))
            if style and style != "UPPER_CASE":
                out["function_naming"][style] += 1
        for m in _JS_CLASS.finditer(text):
            style = naming_style(m.group(1))
            if style:
                out["class_naming"][style] += 1
        for m in _JS_STRING.finditer(text):
            out["quotes"]["double" if m.group(1) == '"' else "single"] += 1
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith(("//", "/*", "*", "import ", "export {", "}", "{", "<", "@")):
                continue
            if s.endswith((",", "{", "(", "[", "=>", "&&", "||", "?", ":", "+", ">", "*/", "`")):
                continue
            out["semicolons"]["yes" if s.endswith(";") else "no"] += 1
    return out


def _brace_style(texts: list[str]) -> Counter:
    c: Counter = Counter()
    for text in texts:
        for line in text.splitlines():
            s = line.strip()
            if s == "{":
                c["next line (Allman)"] += 1
            elif s.endswith("{") and len(s) > 1 and not s.startswith(("//", "*")):
                c["same line (K&R)"] += 1
    return c


def _file_naming(paths: list[Path]) -> Counter:
    c: Counter = Counter()
    for p in paths:
        stem = p.name.split(".")[0]
        if stem in ("index", "main", "app", "__init__", "setup", "mod", "lib", "conftest"):
            continue
        style = naming_style(stem)
        if style:
            c[style] += 1
    return c


# ========================================================================= scan
def scan(root: str | Path) -> dict:
    """Scan *root* and return languages, frameworks, tooling, domain and conventions."""
    root = Path(root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Not a directory: {root}")

    lang_files: dict[str, list[Path]] = {}
    names: set[str] = set()
    rel_dirs: set[str] = set()
    crlf = Counter()
    test_layout = Counter()
    truncated = False
    n = 0
    for path in _walk(root):
        n += 1
        rel = path.relative_to(root)
        names.add(path.name)
        if len(rel.parts) > 1:
            rel_dirs.add(rel.parts[0])
        lang = LANGUAGES.get(path.suffix.lower())
        if lang:
            lang_files.setdefault(lang, []).append(path)
            low = path.name.lower()
            if lang in CODE_LANGUAGES and (
                low.startswith("test_") or ".test." in low or ".spec." in low or low.endswith("_test.go") or low.endswith("_test.py")
            ):
                in_dir = any(part in ("tests", "test", "__tests__", "spec") for part in rel.parts[:-1])
                test_layout["separate tests/ folder" if in_dir else "next to the code"] += 1
    truncated = n >= MAX_FILES

    languages = {k: len(v) for k, v in sorted(lang_files.items(), key=lambda kv: -len(kv[1]))}
    primary = next((lang for lang in languages if lang in CODE_LANGUAGES), None)

    py_deps = _python_deps(root)
    node_deps, package_json = _node_manifest(root)
    deps = py_deps | node_deps | _other_deps(root)

    frameworks: list[str] = []
    domain_scores: Counter = Counter()
    for dep in sorted(deps):
        if dep in FRAMEWORKS:
            label, domain = FRAMEWORKS[dep]
            if label not in frameworks:
                frameworks.append(label)
                if domain:
                    domain_scores[domain] += 2
    # Marker files and folders
    if "project.godot" in names:
        frameworks.append("Godot")
        domain_scores["game"] += 10
    if {"Assets", "ProjectSettings"} <= rel_dirs:
        frameworks.append("Unity")
        domain_scores["game"] += 10
    if "android" in deps or "AndroidManifest.xml" in names:
        domain_scores["mobile"] += 4
    if any(n.endswith(".xcodeproj") for n in rel_dirs | names):
        domain_scores["mobile"] += 2
    if "wpf" in deps or "winforms" in deps:
        frameworks.append("WPF" if "wpf" in deps else "WinForms")
        domain_scores["desktop"] += 5
    if languages.get("Jupyter"):
        domain_scores["data"] += min(languages["Jupyter"], 5)
    if "openapi.yaml" in names or "openapi.json" in names:
        domain_scores["api"] += 2
    if domain_scores:
        domain = domain_scores.most_common(1)[0][0]
    elif (root / "pyproject.toml").is_file() or package_json:
        has_cli = bool(package_json.get("bin")) or "[project.scripts]" in (_read(root / "pyproject.toml") or "")
        domain = "cli" if has_cli else "library"
    else:
        domain = "unknown"

    # Tooling
    package_managers = [pm for f, pm in LOCKFILES if f in names and (root / f).exists()]
    pm_field = str(package_json.get("packageManager", ""))
    if pm_field:
        package_managers.insert(0, pm_field.split("@")[0])
    if not package_managers and py_deps and (root / "requirements.txt").is_file():
        package_managers.append("pip")
    package_managers = list(dict.fromkeys(package_managers))
    tests = sorted({label for dep, label in TEST_FRAMEWORKS.items() if dep in deps})
    if "pytest" not in tests and ({"conftest.py", "pytest.ini"} & names):
        tests.insert(0, "pytest")
    if primary == "Python" and not tests and test_layout:
        tests.append("unittest")
    if primary == "Go" and test_layout:
        tests.append("go test")
    if primary == "Rust":
        tests.append("cargo test")
    linters = sorted(
        {label for dep, label in LINTERS.items() if dep in deps}
        | {label for f, label in CONFIG_TOOLS if f in names and (root / f).exists()}
    )
    extras = []
    if (root / ".github" / "workflows").is_dir():
        extras.append("GitHub Actions")
    if ".gitlab-ci.yml" in names:
        extras.append("GitLab CI")
    if names & {"Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yaml"}:
        extras.append("Docker")

    # Conventions
    conventions: list[dict] = []

    def add(key: str, category: str, counter: Counter | None, describe, example: str = "") -> None:
        if not counter:
            return
        dom = _dominant(counter)
        if not dom:
            return
        value, count, total = dom
        conventions.append(
            {
                "key": key,
                "category": category,
                "value": value,
                "description": describe(value, count, total),
                "example": example,
                "confidence": round(count / total, 2),
                "evidence": total,
            }
        )

    def pct(count: int, total: int) -> str:
        return f"{round(100 * count / total)}% of {total}"

    sample_cache: dict[str, list[str]] = {}

    def sample(lang: str) -> list[str]:
        if lang not in sample_cache:
            files = lang_files.get(lang, [])[:MAX_SAMPLE_FILES]
            sample_cache[lang] = [t for t in (_read(p) for p in files) if t]
            for t in sample_cache[lang]:
                crlf["CRLF" if "\r\n" in t else "LF"] += 1
        return sample_cache[lang]

    if "Python" in lang_files:
        texts = sample("Python")
        st = _python_style(texts)
        add("python.function_naming", "naming", st["function_naming"], lambda v, c, t: f"Python functions use {v} ({pct(c, t)})")
        add("python.class_naming", "naming", st["class_naming"], lambda v, c, t: f"Python classes use {v} ({pct(c, t)})")
        add("python.quotes", "style", st["quotes"], lambda v, c, t: f"Python strings use {v} quotes ({pct(c, t)})")
        add(
            "python.type_hints",
            "style",
            st["type_hints"],
            lambda v, c, t: f"Python functions are {'type-annotated' if v == 'annotated' else 'mostly not type-annotated'} ({pct(c, t)})",
        )
        add(
            "python.docstrings",
            "docs",
            st["docstrings"],
            lambda v, c, t: f"Public Python functions {'have' if v == 'yes' else 'usually skip'} docstrings ({pct(c, t)})",
        )
        ind = _indent_style(texts)
        if ind:
            conventions.append(
                {
                    "key": "python.indent",
                    "category": "style",
                    "value": ind[0],
                    "description": f"Python indented with {ind[0]}",
                    "example": "",
                    "confidence": None,
                    "evidence": ind[1],
                }
            )
        if "line_length_p95" in st:
            p95 = next(iter(st["line_length_p95"]))
            conventions.append(
                {
                    "key": "python.line_length",
                    "category": "style",
                    "value": f"<= {p95}",
                    "description": f"95% of Python lines are {p95} characters or shorter",
                    "example": "",
                    "confidence": 0.95,
                    "evidence": st["line_length_p95"][p95],
                }
            )

    for lang in ("TypeScript", "JavaScript"):
        if lang in lang_files:
            texts = sample(lang)
            key = lang.lower()
            st = _js_style(texts)
            add(
                f"{key}.function_naming",
                "naming",
                st["function_naming"],
                lambda v, c, t, lang=lang: f"{lang} functions use {v} ({pct(c, t)})",
            )
            add(f"{key}.class_naming", "naming", st["class_naming"], lambda v, c, t, lang=lang: f"{lang} classes use {v} ({pct(c, t)})")
            add(f"{key}.quotes", "style", st["quotes"], lambda v, c, t, lang=lang: f"{lang} strings use {v} quotes ({pct(c, t)})")
            add(
                f"{key}.semicolons",
                "style",
                st["semicolons"],
                lambda v, c, t, lang=lang: f"{lang} statements {'end with' if v == 'yes' else 'omit'} semicolons ({pct(c, t)})",
            )
            add(
                f"{key}.file_naming",
                "naming",
                _file_naming(lang_files[lang]),
                lambda v, c, t, lang=lang: f"{lang} file names use {v} ({pct(c, t)})",
            )
            ind = _indent_style(texts)
            if ind:
                conventions.append(
                    {
                        "key": f"{key}.indent",
                        "category": "style",
                        "value": ind[0],
                        "description": f"{lang} indented with {ind[0]}",
                        "example": "",
                        "confidence": None,
                        "evidence": ind[1],
                    }
                )

    for lang in ("C#", "Java", "C++", "C", "Kotlin", "PHP", "Dart", "Swift"):
        if lang in lang_files:
            texts = sample(lang)
            key = lang.lower().replace("#", "sharp").replace("++", "pp")
            add(
                f"{key}.braces",
                "style",
                _brace_style(texts),
                lambda v, c, t, lang=lang: f"{lang} opening braces go on the {v} ({pct(c, t)})",
            )
            ind = _indent_style(texts)
            if ind:
                conventions.append(
                    {
                        "key": f"{key}.indent",
                        "category": "style",
                        "value": ind[0],
                        "description": f"{lang} indented with {ind[0]}",
                        "example": "",
                        "confidence": None,
                        "evidence": ind[1],
                    }
                )

    if test_layout:
        add(
            "tests.layout",
            "testing",
            test_layout,
            lambda v, c, t: f"Test files live in a {v}" if v.startswith("separate") else f"Test files live {v} ({pct(c, t)})",
        )
    if len(crlf) and sum(crlf.values()) >= MIN_EVIDENCE:
        add("files.line_endings", "style", crlf, lambda v, c, t: f"Files use {v} line endings ({pct(c, t)})")
    if package_managers:
        conventions.append(
            {
                "key": "tooling.package_manager",
                "category": "tooling",
                "value": package_managers[0],
                "description": f"Use {package_managers[0]} to manage dependencies",
                "example": "",
                "confidence": 1.0,
                "evidence": 1,
            }
        )
    if tests:
        conventions.append(
            {
                "key": "tooling.test_framework",
                "category": "testing",
                "value": tests[0],
                "description": f"Tests run with {', '.join(tests)}",
                "example": "",
                "confidence": 1.0,
                "evidence": 1,
            }
        )
    if linters:
        conventions.append(
            {
                "key": "tooling.lint_format",
                "category": "tooling",
                "value": ", ".join(linters),
                "description": f"Lint/format/type tools in use: {', '.join(linters)}",
                "example": "",
                "confidence": 1.0,
                "evidence": 1,
            }
        )

    return {
        "root": str(root),
        "files_scanned": n,
        "truncated": truncated,
        "languages": languages,
        "primary_language": primary,
        "frameworks": frameworks,
        "domain": domain,
        "domain_scores": dict(domain_scores),
        "package_managers": package_managers,
        "test_frameworks": tests,
        "lint_and_format": linters,
        "infrastructure": extras,
        "conventions": conventions,
    }

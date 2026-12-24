"""Static endpoint discovery used when the user does not provide an API list.

The scanner is deliberately conservative and explainable: it covers the common
routing idioms of Python, JavaScript/TypeScript, Go and Java/Spring, records a
confidence level and source location for every candidate, and leaves framework
specific or dynamic registrations to the api-scope-analyst.
"""

from __future__ import annotations

import ast
import fnmatch
import os
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Iterable

from .apilist import apply_risk_metadata, normalize_method, normalize_path
from .config import Repo, ReviewConfig

MAX_FILE_BYTES = 1_000_000
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "vendor", "dist", "build", "target",
    "coverage", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache",
    ".security-review", ".idea", ".vscode", ".next", ".nuxt", "out", "bin",
    "obj", ".gradle", ".tox", "site-packages",
}
TEXT_EXTENSIONS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".java", ".kt"}
TEST_DIR_RE = re.compile(r"(^|/)(tests?|__tests__|specs?)(/|$)")
TEST_FILE_RE = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+_test\.(py|go)|[^/]+\.(test|spec)\.[cm]?[jt]sx?)$", re.I)
JS_ROUTE_RE = re.compile(
    r"(?P<recv>\b[A-Za-z_$][\w$]*)\s*\.\s*(?P<verb>get|post|put|patch|delete|options|head|all)\s*\(\s*"
    r"(?P<q>['\"`])(?P<path>[^'\"`]+)(?P=q)",
    re.I,
)
JS_MOUNT_RE = re.compile(
    r"\b(?P<parent>[A-Za-z_$][\w$]*)\s*\.\s*use\s*\(\s*(?P<q>['\"`])(?P<prefix>/[^'\"`]*)(?P=q)\s*,\s*(?P<child>[A-Za-z_$][\w$]*)\s*\)"
)
JS_ROUTER_DECL_RE = re.compile(r"\b(?:const|let|var)\s+(?P<name>[A-Za-z_$][\w$]*)\s*=\s*(?:express\s*\.\s*)?(?:Router|fastify)\s*\(", re.I)
JS_ROUTE_OBJECT_RE = re.compile(r"\.route\s*\(\s*\{(?P<body>[\s\S]{0,800}?)\}\s*\)", re.M)
ALLOWED_JS_RECEIVERS = {"app", "router", "server", "api", "routes", "route", "r", "fastify", "express", "group", "v1", "v2"}

GO_METHOD_RE = re.compile(
    r"\b(?P<recv>[A-Za-z_]\w*)\s*\.\s*(?P<verb>GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD|Any|HandleFunc)\s*\(\s*\"(?P<path>[^\"]+)\"(?P<rest>[^\n]*)"
)
GO_HTTP_METHOD_RE = re.compile(
    r"\bhttp\s*\.\s*HandleFunc\s*\(\s*\"(?P<path>[^\"]+)\"\s*,\s*(?P<handler>[\w.]+)"
)
JAVA_CLASS_PREFIX_RE = re.compile(r"^\s*@RequestMapping\s*\(\s*(?:value\s*=\s*)?[\"']([^\"']*)[\"']")
JAVA_MAPPING_RE = re.compile(
    r"@(?P<verb>Get|Post|Put|Patch|Delete)Mapping\b(?:\s*\((?P<args>[^)]*)\))?"
)
JAVA_REQUEST_MAPPING_RE = re.compile(
    r"@RequestMapping\s*\((?P<args>[^)]*)\)"
)


@dataclass
class Hit:
    repo: str
    method: str
    path: str
    file: str
    line: int
    end_line: int
    handler: str
    framework: str
    confidence: str
    snippet: str
    notes: str = ""
    evidence: list[dict[str, Any]] | None = None

    def to_record(self) -> dict[str, Any]:
        d = asdict(self)
        d["evidence"] = d.get("evidence") or [{"file": self.file, "line": self.line, "quote": self.snippet}]
        return apply_risk_metadata(d)


def _should_skip_dir(name: str, rel: str, cfg: ReviewConfig) -> bool:
    if name in SKIP_DIRS:
        return True
    rel_slash = rel.rstrip("/") + "/"
    for pat in cfg.exclude:
        if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel_slash, pat):
            return True
        stripped = pat[3:] if pat.startswith("**/") else pat
        if fnmatch.fnmatch(rel, stripped) or fnmatch.fnmatch(rel_slash, stripped):
            return True
    return False


def _is_excluded_file(rel: str, cfg: ReviewConfig) -> bool:
    for pat in cfg.exclude:
        if fnmatch.fnmatch(rel, pat):
            return True
        stripped = pat[3:] if pat.startswith("**/") else pat
        if fnmatch.fnmatch(rel, stripped):
            return True
    if not cfg.include_tests:
        if TEST_DIR_RE.search(rel) or TEST_FILE_RE.search(rel):
            return True
    return False


def iter_source_files(repo: Repo, cfg: ReviewConfig) -> Iterable[Path]:
    base = repo.abs_path
    for dirpath, dirnames, filenames in os.walk(base):
        rel_dir = Path(dirpath).relative_to(base).as_posix()
        if rel_dir == ".":
            rel_dir = ""
        pruned = []
        for d in sorted(dirnames):
            rel = f"{rel_dir}/{d}" if rel_dir else d
            if not _should_skip_dir(d, rel, cfg):
                pruned.append(d)
        dirnames[:] = pruned
        for filename in sorted(filenames):
            p = Path(dirpath) / filename
            if p.suffix.lower() not in TEXT_EXTENSIONS:
                continue
            rel = f"{rel_dir}/{filename}" if rel_dir else filename
            if _is_excluded_file(rel, cfg):
                continue
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield p


def _line_of_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _snippet(lines: list[str], line: int, limit: int = 1) -> str:
    if line < 1 or line > len(lines):
        return ""
    return " ".join(x.strip() for x in lines[line - 1 : line - 1 + limit] if x.strip())[:500]


def _python_prefixes(tree: ast.AST) -> dict[str, str]:
    prefixes: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            func = node.value.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name in ("APIRouter", "Blueprint"):
                for kw in node.value.keywords:
                    if kw.arg in ("prefix", "url_prefix") and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                prefixes[target.id] = normalize_path(kw.value.value)
    # include_router(router, prefix="/api") adds another prefix layer
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "include_router":
            if node.args and isinstance(node.args[0], ast.Name):
                prefix = ""
                for kw in node.keywords:
                    if kw.arg == "prefix" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        prefix = kw.value.value
                if prefix:
                    name = node.args[0].id
                    prefixes[name] = _join_paths(prefix, prefixes.get(name, ""))
    return prefixes


def _join_paths(prefix: str, path: str) -> str:
    if not prefix or prefix == "/":
        return normalize_path(path)
    if not path or path == "/":
        return normalize_path(prefix)
    p = normalize_path(prefix).rstrip("/")
    q = normalize_path(path)
    if q == p or q.startswith(p + "/"):
        return q
    return normalize_path(p + "/" + q.lstrip("/"))


def _methods_from_ast(node: ast.AST) -> list[str]:
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        out = []
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                out.append(elt.value.upper())
        return out or ["GET"]
    return ["GET"]


def scan_python(text: str, rel: str, repo: str, lines: list[str]) -> list[Hit]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _scan_python_regex(text, rel, repo, lines)

    prefixes = _python_prefixes(tree)
    hits: list[Hit] = []

    def add(method: str, path: str, line: int, end_line: int, handler: str, deco: str) -> None:
        try:
            method = normalize_method(method)
        except Exception:
            return
        hits.append(
            Hit(
                repo=repo,
                method=method,
                path=normalize_path(path),
                file=rel,
                line=line,
                end_line=end_line,
                handler=handler,
                framework="python",
                confidence="high",
                snippet=_snippet(lines, line),
                notes=f"decorator {deco}",
            )
        )

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                continue
            attr = dec.func.attr.lower()
            if attr not in ("get", "post", "put", "patch", "delete", "head", "options", "route", "api_route"):
                continue
            if not dec.args or not isinstance(dec.args[0], ast.Constant) or not isinstance(dec.args[0].value, str):
                continue
            receiver = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
            route_path = _join_paths(prefixes.get(receiver, ""), dec.args[0].value)
            if attr in ("route", "api_route"):
                methods = ["GET"]
                for kw in dec.keywords:
                    if kw.arg == "methods":
                        methods = _methods_from_ast(kw.value)
                for method in methods:
                    add(method, route_path, dec.lineno, node.end_lineno or node.lineno, node.name, f"@{receiver}.{attr}")
            else:
                add(attr, route_path, dec.lineno, node.end_lineno or node.lineno, node.name, f"@{receiver}.{attr}")
        # app.add_url_rule/add_api_route inside function bodies is rare; handle at module Expr level below.

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        attr = node.func.attr
        if attr not in ("add_url_rule", "add_api_route"):
            continue
        if not node.args:
            continue
        route_arg = None
        if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            route_arg = node.args[0].value
        handler_name = ""
        methods = ["GET"]
        for kw in node.keywords:
            if kw.arg in ("rule", "path") and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                route_arg = kw.value.value
            if kw.arg == "endpoint" and isinstance(kw.value, ast.Name):
                handler_name = kw.value.id
            if kw.arg == "methods":
                methods = _methods_from_ast(kw.value)
        if route_arg:
            for method in methods:
                add(method, route_arg, node.lineno, node.end_lineno or node.lineno, handler_name, f".{attr}")
    return hits


PY_DECO_RE = re.compile(
    r"^\s*@(?P<recv>\w+)\.(?P<verb>get|post|put|patch|delete|head|options|route|api_route)\s*\(\s*[\"'](?P<path>[^\"']+)[\"']",
    re.I,
)
PY_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+(?P<name>\w+)\s*\(")


def _scan_python_regex(text: str, rel: str, repo: str, lines: list[str]) -> list[Hit]:
    hits: list[Hit] = []
    for i, line in enumerate(lines):
        m = PY_DECO_RE.match(line)
        if not m:
            continue
        handler = ""
        end_line = i + 1
        for j in range(i + 1, min(i + 6, len(lines))):
            dm = PY_DEF_RE.match(lines[j])
            if dm:
                handler = dm.group("name")
                end_line = j + 1
                break
        verb = m.group("verb").upper()
        method = "GET" if verb in ("ROUTE", "API_ROUTE") else verb
        try:
            hits.append(
                Hit(
                    repo=repo,
                    method=normalize_method(method),
                    path=normalize_path(m.group("path")),
                    file=rel,
                    line=i + 1,
                    end_line=end_line,
                    handler=handler,
                    framework="python",
                    confidence="medium",
                    snippet=_snippet(lines, i + 1),
                    notes="regex fallback (file did not parse as Python AST)",
                )
            )
        except Exception:
            continue
    return hits


def scan_js(text: str, rel: str, repo: str, lines: list[str]) -> list[Hit]:
    hits: list[Hit] = []
    mount_prefix: dict[str, str] = {}
    for m in JS_MOUNT_RE.finditer(text):
        parent = m.group("parent")
        if parent not in ALLOWED_JS_RECEIVERS and parent not in mount_prefix:
            continue
        prefix = normalize_path(m.group("prefix"))
        child = m.group("child")
        base = _join_paths(mount_prefix.get(parent, ""), prefix)
        mount_prefix[child] = base
    router_vars = {m.group("name") for m in JS_ROUTER_DECL_RE.finditer(text)}
    seen: set[tuple[str, str, int]] = set()

    for m in JS_ROUTE_RE.finditer(text):
        recv = m.group("recv")
        raw_path = m.group("path")
        if not raw_path.startswith("/") and recv not in mount_prefix:
            continue
        if recv not in ALLOWED_JS_RECEIVERS and recv not in mount_prefix and recv not in router_vars:
            continue
        if recv in ("axios", "http", "request", "client", "config", "cache", "map", "headers", "params", "query"):
            continue
        verb = m.group("verb").lower()
        method = "ANY" if verb == "all" else verb.upper()
        path = _join_paths(mount_prefix.get(recv, ""), raw_path)
        line = _line_of_offset(text, m.start())
        key = (method, path, line)
        if key in seen:
            continue
        seen.add(key)
        tail = lines[line - 1] if line <= len(lines) else ""
        handler = ""
        after = tail[m.end() - (text.rfind("\n", 0, m.start()) + 1) :] if line <= len(lines) else ""
        names = re.findall(r",\s*(?:async\s*)?(?:function\s*)?([A-Za-z_$][\w$]*)\s*(?=[,)])", after)
        middleware_names = {"requireAuth", "auth", "authenticate", "requireAdmin", "authorize", "validate", "upload", "next", "req", "res"}
        names = [n for n in names if n not in middleware_names]
        if names:
            handler = names[-1]
        elif "=>" in after:
            handler = "<inline>"
        notes = f"mounted under {mount_prefix[recv]}" if recv in mount_prefix else ""
        if "`" in m.group(0) and "${" in raw_path:
            notes = (notes + "; dynamic template path" if notes else "dynamic template path")
        hits.append(
            Hit(
                repo=repo,
                method=normalize_method(method),
                path=path,
                file=rel,
                line=line,
                end_line=line,
                handler=handler,
                framework="express/fastify",
                confidence="high" if recv in ALLOWED_JS_RECEIVERS or recv in router_vars or recv in mount_prefix else "medium",
                snippet=_snippet(lines, line),
                notes=notes,
            )
        )

    for m in JS_ROUTE_OBJECT_RE.finditer(text):
        body = m.group("body")
        url_m = re.search(r"\burl\s*:\s*['\"`]([^'\"`]+)['\"`]", body)
        if not url_m:
            continue
        method_m = re.search(r"\bmethod\s*:\s*(?:\[([^\]]+)\]|['\"`]([^'\"`]+)['\"`])", body)
        methods: list[str] = []
        if method_m:
            raw_methods = method_m.group(1) or method_m.group(2) or ""
            methods = re.findall(r"[A-Za-z]+", raw_methods)
        if not methods:
            methods = ["GET"]
        line = _line_of_offset(text, m.start())
        for method in methods:
            try:
                hits.append(
                    Hit(
                        repo=repo,
                        method=normalize_method(method),
                        path=normalize_path(url_m.group(1)),
                        file=rel,
                        line=line,
                        end_line=_line_of_offset(text, m.end()),
                        handler="",
                        framework="fastify",
                        confidence="high",
                        snippet=_snippet(lines, line, 2),
                        notes="fastify.route object",
                    )
                )
            except Exception:
                continue
    return hits


def scan_go(text: str, rel: str, repo: str, lines: list[str]) -> list[Hit]:
    hits: list[Hit] = []
    for m in GO_METHOD_RE.finditer(text):
        recv = m.group("recv")
        verb = m.group("verb")
        raw_path = m.group("path").strip()
        rest = m.group("rest")
        path_method = None
        if verb == "HandleFunc":
            pm = re.match(r"^(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+(/.*)$", raw_path, re.I)
            if pm:
                path_method, raw_path = pm.group(1), pm.group(2)
            else:
                hm = re.search(r"\.Methods\(\s*([^)]*)\)", rest)
                if hm:
                    methods = re.findall(r"\"([A-Za-z]+)\"", hm.group(1)) or ["ANY"]
                else:
                    methods = ["ANY"]
                for method in methods:
                    hits.append(_go_hit(repo, rel, lines, text, m.start(), method, raw_path, recv, rest))
                continue
        methods = [path_method or ("ANY" if verb == "Any" else verb)]
        for method in methods:
            hits.append(_go_hit(repo, rel, lines, text, m.start(), method, raw_path, recv, rest))
    for m in GO_HTTP_METHOD_RE.finditer(text):
        raw_path = m.group("path").strip()
        pm = re.match(r"^(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+(/.*)$", raw_path, re.I)
        method, path = (pm.group(1), pm.group(2)) if pm else ("ANY", raw_path)
        line = _line_of_offset(text, m.start())
        hits.append(
            Hit(
                repo=repo,
                method=normalize_method(method),
                path=normalize_path(path),
                file=rel,
                line=line,
                end_line=line,
                handler=m.group("handler"),
                framework="net/http",
                confidence="high",
                snippet=_snippet(lines, line),
            )
        )
    return hits


def _go_hit(
    repo: str, rel: str, lines: list[str], text: str, offset: int, method: str, raw_path: str, recv: str, rest: str
) -> Hit:
    line = _line_of_offset(text, offset)
    handler_m = re.match(r"\s*,\s*(?:func\s*\([^)]*\)\s*)?([A-Za-z_][\w.]*)?", rest)
    handler = handler_m.group(1) if handler_m and handler_m.group(1) else ""
    return Hit(
        repo=repo,
        method=normalize_method(method),
        path=normalize_path(raw_path),
        file=rel,
        line=line,
        end_line=line,
        handler=handler,
        framework="go",
        confidence="high" if recv not in ("client", "httpClient", "c") else "low",
        snippet=_snippet(lines, line),
        notes=f"receiver {recv}",
    )


def _find_java_handler(lines: list[str], start_idx: int) -> tuple[str, int]:
    sig_re = re.compile(r"(?:public|protected|private)?\s*(?:static\s+)?[\w<>\[\], ?.]+\s+(\w+)\s*\(")
    for j in range(start_idx + 1, min(start_idx + 5, len(lines))):
        stripped = lines[j].strip()
        if not stripped or stripped.startswith("@") or stripped.startswith("//"):
            continue
        if "class " in stripped or "interface " in stripped:
            return "", j + 1
        m = sig_re.search(stripped)
        if m:
            name = m.group(1)
            if name not in ("if", "for", "while", "switch", "catch"):
                return name, j + 1
    return "", start_idx + 1


def scan_java(text: str, rel: str, repo: str, lines: list[str]) -> list[Hit]:
    hits: list[Hit] = []
    class_prefix = ""
    pending_class_prefix = ""
    for idx, line in enumerate(lines):
        cm = JAVA_CLASS_PREFIX_RE.match(line)
        if cm and idx < len(lines) - 1:
            lookahead = " ".join(lines[idx + 1 : idx + 4])
            if re.search(r"\b(class|interface|record)\b", lookahead):
                pending_class_prefix = normalize_path(cm.group(1) or "/").rstrip("/")
                continue
        if re.search(r"\bclass\s+\w+", line):
            if pending_class_prefix:
                class_prefix = "" if pending_class_prefix == "/" else pending_class_prefix
                pending_class_prefix = ""
            continue
        if re.search(r"@(?:Rest)?Controller\b", line) and "class" not in line:
            class_prefix = ""
            continue

        mm = JAVA_MAPPING_RE.search(line)
        if mm:
            args = mm.group("args") or ""
            pm = re.search(r"(?:(?:value|path)\s*=\s*)?[\"']([^\"']*)[\"']", args)
            raw_path = pm.group(1) if pm else ""
            path = _join_paths(class_prefix, raw_path or "/")
            handler, sig_line = _find_java_handler(lines, idx)
            hits.append(
                Hit(
                    repo=repo,
                    method=normalize_method(mm.group("verb").upper()),
                    path=path,
                    file=rel,
                    line=idx + 1,
                    end_line=sig_line,
                    handler=handler,
                    framework="spring",
                    confidence="high" if handler else "medium",
                    snippet=_snippet(lines, idx + 1),
                    notes="Spring mapping annotation",
                )
            )
            continue

        rm = JAVA_REQUEST_MAPPING_RE.search(line)
        if rm:
            lookahead = " ".join(lines[idx + 1 : idx + 4])
            if re.search(r"\b(class|interface|record)\b", lookahead):
                # class-level mapping: handled via pending_class_prefix lookahead above
                pm = re.search(r"[\"']([^\"']*)[\"']", rm.group("args"))
                if pm:
                    pending_class_prefix = normalize_path(pm.group(1) or "/").rstrip("/")
                continue
            args = rm.group("args")
            pm = re.search(r"(?:value\s*=\s*)?[\"']([^\"']*)[\"']", args)
            raw_path = pm.group(1) if pm else ""
            methods = re.findall(r"RequestMethod\.(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)", args)
            if not methods:
                methods = ["ANY"]
            handler, sig_line = _find_java_handler(lines, idx)
            for method in methods:
                hits.append(
                    Hit(
                        repo=repo,
                        method=normalize_method(method),
                        path=_join_paths(class_prefix, raw_path or "/"),
                        file=rel,
                        line=idx + 1,
                        end_line=sig_line,
                        handler=handler,
                        framework="spring",
                        confidence="high" if handler else "medium",
                        snippet=_snippet(lines, idx + 1),
                        notes="Spring @RequestMapping",
                    )
                )
    return hits


def scan_file(path: Path, rel: str, repo: str) -> list[Hit]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    if "\x00" in text[:2048]:
        return []
    lines = text.splitlines()
    ext = path.suffix.lower()
    if ext == ".py":
        hits = scan_python(text, rel, repo, lines)
    elif ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
        hits = scan_js(text, rel, repo, lines)
    elif ext == ".go":
        hits = scan_go(text, rel, repo, lines)
    elif ext in (".java", ".kt"):
        hits = scan_java(text, rel, repo, lines)
    else:
        hits = []
    # Guard: never emit a root-less or nonsense path.
    valid: list[Hit] = []
    for h in hits:
        if not h.path.startswith("/") or " " in h.path and "{" not in h.path:
            # Spaces are legal only inside path params in rare frameworks; keep slash-only paths.
            if not h.path.startswith("/"):
                continue
        valid.append(h)
    return valid


def scan_workspace(cfg: ReviewConfig) -> tuple[list[dict[str, Any]], list[str]]:
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    for repo in cfg.repos:
        if not repo.abs_path.is_dir():
            warnings.append(
                f"Repository {repo.name} is not cloned yet ({repo.path}); skipped scanning. "
                "Have api-scope-analyst clone it from security-review/repo-list.yaml, then re-run prepare."
            )
            continue
        file_count = 0
        hit_count = 0
        for path in iter_source_files(repo, cfg):
            file_count += 1
            rel = path.relative_to(repo.abs_path).as_posix()
            for hit in scan_file(path, rel, repo.name):
                records.append(hit.to_record())
                hit_count += 1
        if hit_count == 0:
            warnings.append(
                f"No endpoint candidates found in repository {repo.name}; if it really has HTTP routes, api-scope-analyst should manually check the route registration files."
            )
        warnings.append(f"Repository {repo.name}: scanned {file_count} source files, found {hit_count} endpoint candidates")
    # De-duplicate identical (repo, method, path, file, line)
    dedup: dict[tuple[str, str, str, str, int], dict[str, Any]] = {}
    for rec in records:
        key = (rec["repo"], rec["method"], rec["path"], rec["file"], rec["line"])
        dedup.setdefault(key, rec)
    return list(dedup.values()), warnings

"""API list loading, normalization, parsing and rendering."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

from .config import ReviewConfig
from .constants import HTTP_METHODS
from .util import ReviewError, display_path, read_json, read_yaml, sha1_short, utc_now

RECORD_LIST_KEYS = ("endpoints", "apis", "api_list", "routes", "items")
METHOD_ALIASES = ("method", "http_method", "verb", "httpMethod")
PATH_ALIASES = ("path", "url", "uri", "route", "endpoint")
REPO_ALIASES = (
    "repo",
    "repository",
    "service",
    "project",
    "repo_name",
    "repoName",
    "repo_path",
    "repoPath",
    "repo_folder",
)
RISK_KEYWORDS = {
    "admin": 25,
    "internal": 22,
    "debug": 20,
    "actuator": 18,
    "refund": 18,
    "payment": 18,
    "transfer": 18,
    "withdraw": 18,
    "export": 15,
    "report": 10,
    "upload": 12,
    "import": 12,
    "token": 12,
    "login": 12,
    "auth": 10,
    "webhook": 12,
    "proxy": 14,
    "callback": 12,
    "receipt": 8,
    "search": 8,
    "graphql": 12,
    "password": 14,
    "reset": 12,
    "user": 5,
}


def normalize_method(value: Any) -> str:
    method = str(value or "").strip().upper()
    if method in ("*", "ALL"):
        method = "ANY"
    if method not in HTTP_METHODS:
        raise ReviewError(f"unsupported HTTP method: {value!r}")
    return method


def normalize_path(value: Any) -> str:
    raw = str(value or "").strip().strip("`'\"")
    if not raw:
        raise ReviewError("API path must not be empty")
    if raw.startswith(("http://", "https://")):
        raw = urlparse(raw).path or "/"
    raw = raw.split("#", 1)[0].split("?", 1)[0]
    if not raw.startswith("/"):
        raw = "/" + raw
    raw = re.sub(r"/{2,}", "/", raw)
    # Flask / Django converters: <int:id>, <path:name>, <id>
    raw = re.sub(r"<(?:(?:[A-Za-z_]+):)?([A-Za-z_][A-Za-z0-9_]*)>", r"{\1}", raw)
    # FastAPI / OpenAPI typed params: {id:int}, {path:path}
    # (must run before the Express :param rule, which would otherwise rewrite the colon inside braces)
    raw = re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*):[^}]+\}", r"{\1}", raw)
    # Express: :id, :id?, :id(\d+)
    raw = re.sub(r"(?<!\{):([A-Za-z_][A-Za-z0-9_]*)(?:\([^)]*\))?\??", r"{\1}", raw)
    # ASP.NET: [id] (but not [controller] literal markers handled earlier)
    raw = re.sub(r"\[([A-Za-z_][A-Za-z0-9_]*)\]", r"{\1}", raw)
    if raw != "/":
        raw = raw.rstrip("/") or "/"
    return raw


def endpoint_id(repo: str, method: str, path: str) -> str:
    return "ep-" + sha1_short(repo, method, path, length=10)


def risk_score(endpoint: dict[str, Any]) -> int:
    method = endpoint["method"]
    path = endpoint["path"].lower()
    score = {"GET": 10, "HEAD": 6, "OPTIONS": 4, "POST": 16, "PUT": 20, "PATCH": 20, "DELETE": 24}.get(method, 12)
    score += 10 * path.count("{")
    for keyword, weight in RISK_KEYWORDS.items():
        if keyword in path:
            score += weight
    if re.search(r"/v[0-9]+/", path):
        score += 2
    return score


def priority_for(score: int) -> str:
    if score >= 38:
        return "high"
    if score >= 20:
        return "medium"
    return "low"


def apply_risk_metadata(endpoint: dict[str, Any]) -> dict[str, Any]:
    score = endpoint.get("risk_score")
    if not isinstance(score, int):
        score = risk_score(endpoint)
        endpoint["risk_score"] = score
    if endpoint.get("priority") not in ("high", "medium", "low"):
        endpoint["priority"] = priority_for(score)
    return endpoint


def _resolve_repo(value: Any, cfg: ReviewConfig) -> str:
    """Map an API-list repo value to a configured repo name.

    Missing repo returns "" in a multi-repo workspace: prepare keeps the entry
    as a draft and api-scope-analyst resolves it against the configured repo folders.
    """
    if value is None or str(value).strip() == "":
        if len(cfg.repos) == 1:
            return cfg.repos[0].name
        return ""
    raw = str(value).strip().replace("\\", "/").rstrip("/")
    raw_name = Path(raw).name
    for repo in cfg.repos:
        if raw == repo.name or raw == repo.path or raw.endswith("/" + repo.name) or raw_name == repo.name:
            return repo.name
    # Workspace-relative or absolute path that resolves to a configured repo directory.
    try:
        candidate = (cfg.root / raw).resolve()
        for repo in cfg.repos:
            if candidate == repo.abs_path.resolve():
                return repo.name
    except OSError:
        pass
    names = ", ".join(r.name for r in cfg.repos)
    raise ReviewError(f"repo {value!r} in the API list is not configured in config.yaml. Available repositories: {names}")


def _split_method_path(text: str) -> tuple[str | None, str]:
    m = re.match(r"^\s*(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD|ANY)\s+(.+?)\s*$", text, re.I)
    if m:
        return m.group(1).upper(), m.group(2)
    return None, text.strip()


def _clean_cell(value: Any) -> str:
    text = str(value or "").strip()
    text = text.strip("`").strip()
    if text.startswith("**") and text.endswith("**"):
        text = text[2:-2].strip()
    return text.strip("`").strip()


def _first(record: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in record and record[key] not in (None, ""):
            return record[key]
    lower = {str(k).strip().lower(): v for k, v in record.items()}
    for key in keys:
        v = lower.get(key.lower())
        if v not in (None, ""):
            return v
    return None


def _canonicalize_record(record: Any, cfg: ReviewConfig, origin: str, seq: int = 1) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    if isinstance(record, str):
        method, path = _split_method_path(record)
        record = {"method": method or "ANY", "path": path, "notes": "No method given in the API list; treating as ANY"}
    if not isinstance(record, dict):
        raise ReviewError(f"API list entries must be objects or strings, got {type(record).__name__}")

    repo = _resolve_repo(_first(record, REPO_ALIASES), cfg)
    raw_path = _first(record, PATH_ALIASES)
    method_value = _first(record, METHOD_ALIASES)
    if raw_path is None:
        raise ReviewError("API list entry is missing a path/url/route field")
    if method_value is None:
        parsed_method, raw_path = _split_method_path(str(raw_path))
        method_value = parsed_method or "ANY"
        if parsed_method is None:
            warnings.append(f"Endpoint {raw_path} has no method; treating as ANY")
    method = normalize_method(method_value)
    path = normalize_path(raw_path)
    if not repo:
        warnings.append(
            f"Endpoint {method} {path} is not matched to a repository (repo left empty); api-scope-analyst must confirm the matching repo under the workspace repository directories"
        )

    ep: dict[str, Any] = {"repo": repo, "method": method, "path": path}
    explicit_id = record.get("id")
    if explicit_id:
        explicit_id = str(explicit_id).strip()
        if not re.match(r"^ep-[a-z0-9]{8,16}$", explicit_id):
            raise ReviewError(f"invalid endpoint id format: {explicit_id!r} (expected e.g. ep-0123456789)")
        ep["id"] = explicit_id
    elif repo:
        ep["id"] = endpoint_id(repo, method, path)
    else:
        # Draft id for repo-less entries; stays stable after api-scope-analyst fills repo.
        ep["id"] = "ep-" + sha1_short("__unresolved__", method, path, str(seq), length=10)

    handler = record.get("handler") or record.get("operation_id") or record.get("operationId") or record.get("function")
    if handler:
        ep["handler"] = str(handler).strip()
    file_value = record.get("file") or record.get("source_file") or record.get("sourceFile")
    if file_value:
        f = str(file_value).strip().replace("\\", "/")
        if f.startswith("/") or ".." in Path(f).parts:
            raise ReviewError(f"file for endpoint {ep['id']} must be a repo-relative path: {file_value!r}")
        ep["file"] = f[2:] if f.startswith("./") else f
    for key in ("line", "end_line"):
        if record.get(key) not in (None, ""):
            try:
                num = int(record[key])
            except (TypeError, ValueError) as exc:
                raise ReviewError(f"{key} for endpoint {ep['id']} must be a positive integer") from exc
            if num < 1:
                raise ReviewError(f"{key} for endpoint {ep['id']} must be >= 1")
            ep[key] = num
    for key in ("framework", "notes"):
        if record.get(key):
            ep[key] = str(record[key]).strip()
    if record.get("confidence") in ("high", "medium", "low"):
        ep["confidence"] = record["confidence"]
    if record.get("priority") in ("high", "medium", "low"):
        ep["priority"] = record["priority"]
    if isinstance(record.get("risk_score"), int):
        ep["risk_score"] = record["risk_score"]
    auth = record.get("auth") or record.get("authentication") or record.get("auth_hint")
    if auth:
        ep["auth_hint"] = auth if isinstance(auth, str) else json.dumps(auth, ensure_ascii=False)
    tags = record.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if isinstance(tags, list) and tags:
        ep["tags"] = [str(t) for t in tags]
    evidence = record.get("evidence")
    if isinstance(evidence, list):
        clean_ev = []
        for item in evidence:
            if isinstance(item, dict) and item.get("file") and item.get("line"):
                clean_ev.append(
                    {
                        "file": str(item["file"]).replace("\\", "/"),
                        "line": int(item["line"]),
                        **({"quote": str(item["quote"])} if item.get("quote") else {}),
                    }
                )
        if clean_ev:
            ep["evidence"] = clean_ev
    apply_risk_metadata(ep)
    return ep, warnings


def _records_from_obj(obj: Any) -> list[Any]:
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for key in RECORD_LIST_KEYS:
            if key in obj and isinstance(obj[key], list):
                return obj[key]
        if any(k in obj for k in PATH_ALIASES):
            return [obj]
    raise ReviewError("API list top level must be a list, or an object containing an endpoints/apis/api_list/routes list")


def _parse_csv(path: Path) -> list[Any]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ReviewError("CSV API list has no header row")
    rows = []
    for row in reader:
        clean = {str(k or "").strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}
        if any(str(v or "").strip() for v in clean.values()):
            rows.append(clean)
    return rows


def _parse_markdown_table(path: Path) -> list[Any]:
    lines = path.read_text(encoding="utf-8").splitlines()
    table_lines = [ln.strip() for ln in lines if ln.strip().startswith("|") and ln.strip().endswith("|")]
    if len(table_lines) < 2:
        raise ReviewError("No table found in the Markdown API list (a header row, separator row and at least one data row are required)")

    def cells(line: str) -> list[str]:
        return [_clean_cell(c) for c in line.strip().strip("|").split("|")]

    header = cells(table_lines[0])
    rows: list[Any] = []
    for line in table_lines[1:]:
        vals = cells(line)
        if all(re.fullmatch(r":?-{2,}:?", v.replace(" ", "")) for v in vals if v):
            continue
        if len(vals) < len(header):
            vals += [""] * (len(header) - len(vals))
        rows.append({header[i]: vals[i] for i in range(len(header)) if header[i]})
    if not rows:
        raise ReviewError("Markdown API list table has no data rows")
    return rows


def parse_api_list_file(path: Path) -> Any:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return read_json(path)
    if suffix in (".yaml", ".yml"):
        return read_yaml(path)
    if suffix == ".csv":
        return _parse_csv(path)
    if suffix in (".md", ".markdown"):
        return _parse_markdown_table(path)
    raise ReviewError(f"unsupported API list file format: {path.suffix or '(no extension)'} (supports .yaml/.yml/.json/.csv/.md)")


def _record_has_repo(record: Any) -> bool:
    if isinstance(record, dict):
        value = _first(record, REPO_ALIASES)
        return bool(value is not None and str(value).strip())
    return False


def _record_method_path(record: Any) -> tuple[str | None, str | None]:
    if isinstance(record, str):
        method, raw_path = _split_method_path(record)
        try:
            return method or "ANY", normalize_path(raw_path)
        except ReviewError:
            return None, None
    if not isinstance(record, dict):
        return None, None
    raw_path = _first(record, PATH_ALIASES)
    if raw_path is None:
        return None, None
    method_value = _first(record, METHOD_ALIASES)
    if method_value is None:
        parsed, raw_path = _split_method_path(str(raw_path))
        method_value = parsed or "ANY"
    try:
        return normalize_method(method_value), normalize_path(raw_path)
    except ReviewError:
        return None, None


def _file_repos(cfg: ReviewConfig, file_value: Any) -> set[str]:
    rel = str(file_value).strip().replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return set()
    found: set[str] = set()
    for repo in cfg.repos:
        target = (repo.abs_path / rel).resolve()
        try:
            target.relative_to(repo.abs_path.resolve())
        except ValueError:
            continue
        if target.is_file():
            found.add(repo.name)
    return found


def _route_repos(
    by_route: dict[tuple[str, str], set[str]],
    by_path: dict[str, set[str]],
    method: str,
    path: str,
) -> set[str]:
    cands: set[str] = set()
    if method == "ANY":
        for (m, p), repos in by_route.items():
            if p == path:
                cands |= repos
    else:
        cands |= by_route.get((method, path), set())
        cands |= by_route.get(("ANY", path), set())
    if not cands:
        cands = set(by_path.get(path, set()))
    return cands


def resolve_missing_repos(records: list[Any], cfg: ReviewConfig) -> tuple[list[Any], list[str]]:
    """Try to match API-list entries without repo against configured repo folders.

    Unique matches (by file location and/or scanned route method+path) are filled in.
    Ambiguous or missing matches are kept repo-less for api-scope-analyst to resolve.
    """
    warnings: list[str] = []
    if len(cfg.repos) <= 1 or not records:
        return records, warnings
    missing_idx = [i for i, record in enumerate(records) if not _record_has_repo(record)]
    if not missing_idx:
        return records, warnings

    from .scanner import scan_workspace  # local import: scanner imports apilist helpers

    hits, _ = scan_workspace(cfg)
    by_route: dict[tuple[str, str], set[str]] = {}
    by_path: dict[str, set[str]] = {}
    for hit in hits:
        by_route.setdefault((hit["method"], hit["path"]), set()).add(hit["repo"])
        by_path.setdefault(hit["path"], set()).add(hit["repo"])

    out = list(records)
    for idx in missing_idx:
        record = out[idx]
        method, path = _record_method_path(record)
        if not path:
            warnings.append(f"API list entry #{idx + 1} has no repo and its endpoint path cannot be parsed; left for api-scope-analyst to confirm")
            continue
        route_cands = _route_repos(by_route, by_path, method or "ANY", path)
        file_value = None
        if isinstance(record, dict):
            file_value = record.get("file") or record.get("source_file") or record.get("sourceFile")
        file_cands = _file_repos(cfg, file_value) if file_value else set()

        if len(file_cands) == 1:
            cands = set(file_cands)
        elif len(route_cands) == 1:
            only = next(iter(route_cands))
            cands = route_cands if (not file_cands or only in file_cands) else set()
        elif file_cands and route_cands:
            both = file_cands & route_cands
            cands = both if len(both) == 1 else set()
        else:
            cands = set()

        if len(cands) == 1:
            repo_name = next(iter(cands))
            if isinstance(record, dict):
                new_record = dict(record)
                for key in list(new_record.keys()):
                    if key.lower() in {a.lower() for a in REPO_ALIASES}:
                        new_record.pop(key, None)
                new_record["repo"] = repo_name
                out[idx] = new_record
            else:
                out[idx] = {
                    "repo": repo_name,
                    "method": method or "ANY",
                    "path": path,
                    "notes": f"Parsed from string entry: {record}",
                }
            warnings.append(
                f"API list entry #{idx + 1} {method} {path} has no repo; auto-matched to `{repo_name}` by repository directories (api-scope-analyst must verify)"
            )
        else:
            reason = "multiple repository directories may contain this endpoint" if cands or route_cands or len(file_cands) > 1 else "no matching route or file found in the repository directories"
            warnings.append(
                f"API list entry #{idx + 1} {method} {path} has no repo and auto-matching is inconclusive ({reason}); "
                "repo left empty for api-scope-analyst to fill in after checking the repository directories"
            )
    return out, warnings


def normalize_endpoints(records: list[Any], cfg: ReviewConfig, origin: str) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    explicit_ids: dict[str, str] = {}
    for idx, record in enumerate(records, start=1):
        try:
            ep, warns = _canonicalize_record(record, cfg, origin, seq=idx)
        except ReviewError as exc:
            raise ReviewError(f"API list entry #{idx} is invalid: {exc}") from exc
        warnings.extend(warns)
        key = (
            f"{ep['repo']}|{ep['method']}|{ep['path']}"
            if ep["repo"]
            else f"__unresolved__{idx}|{ep['method']}|{ep['path']}"
        )
        if key in merged:
            existing = merged[key]
            dup_note = f"duplicate definition merged (entry #{idx})"
            existing["notes"] = ((existing.get("notes") or "") + "；" + dup_note).strip("；")
            for field in ("handler", "file", "line", "end_line", "framework", "auth_hint"):
                if not existing.get(field) and ep.get(field):
                    existing[field] = ep[field]
            if ep.get("tags"):
                existing["tags"] = sorted(set(existing.get("tags", [])) | set(ep["tags"]))
            warnings.append(f"duplicate endpoint merged: {ep['repo']} {ep['method']} {ep['path']}")
            continue
        if "id" in record if isinstance(record, dict) else False:
            if ep["id"] in explicit_ids and explicit_ids[ep["id"]] != key:
                raise ReviewError(f"duplicate explicit endpoint id: {ep['id']}")
            explicit_ids[ep["id"]] = key
        merged[key] = ep
        order.append(key)

    repo_order = {r.name: i for i, r in enumerate(cfg.repos)}
    method_order = {m: i for i, m in enumerate(HTTP_METHODS)}
    endpoints = sorted(
        merged.values(),
        key=lambda e: (repo_order.get(e["repo"], 99), e["path"], method_order.get(e["method"], 99), e["id"]),
    )
    # Guard against accidental id collisions for different endpoints.
    seen_ids: dict[str, str] = {}
    for ep in endpoints:
        if ep["id"] in seen_ids:
            raise ReviewError(
                f"endpoint id collision: {ep['id']} maps to both {seen_ids[ep['id']]} and {ep['method']} {ep['path']}"
            )
        seen_ids[ep["id"]] = f"{ep['method']} {ep['path']}"
    return endpoints, warnings


def canonical_api_list(
    records: list[Any],
    cfg: ReviewConfig,
    source: str,
    source_file: str | None,
    notes: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    if source not in ("provided", "generated"):
        raise ReviewError(f"invalid API list source: {source}")
    records, resolve_warnings = resolve_missing_repos(records, cfg)
    endpoints, warnings = normalize_endpoints(records, cfg, source)
    if not endpoints:
        raise ReviewError("API list contains no usable endpoints")
    warnings = resolve_warnings + warnings
    data: dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": utc_now(),
        "source": source,
        "endpoints": endpoints,
    }
    if source_file:
        data["source_file"] = source_file
    if notes:
        data["notes"] = notes
    return data, warnings


def find_api_list_input(cfg: ReviewConfig, cli_path: str | None = None) -> tuple[Path | None, str]:
    """Locate the user-provided API list. Returns (path|None, origin_note)."""
    if cli_path:
        p = Path(cli_path)
        target = p if p.is_absolute() else (cfg.root / p)
        target = target.resolve()
        try:
            target.relative_to(cfg.root)
        except ValueError as exc:
            raise ReviewError("the file given to --api-list must be inside the workspace") from exc
        if not target.exists():
            raise ReviewError(f"file given to --api-list does not exist: {cli_path}")
        return target, "--api-list"

    if cfg.api_list_path and cfg.api_list_path.exists():
        return cfg.api_list_path, "config"

    if not cfg.api_list_auto_detect:
        return None, "auto_detect=false"

    candidates: list[Path] = []
    for ext in ("yaml", "yml", "json", "csv", "md"):
        candidates.append(cfg.root / "security-review" / f"api-list.{ext}")
    for ext in ("yaml", "yml", "json", "csv", "md"):
        candidates.append(cfg.root / f"api-list.{ext}")
    for cand in candidates:
        if cand.exists():
            return cand.resolve(), "auto-detect"

    configured = f"{display_path(cfg.api_list_path, cfg.root)} " if cfg.api_list_path else ""
    return None, f"no api list found ({configured}does not exist, and auto-detection found nothing)"


def api_list_from_obj(
    obj: Any,
    cfg: ReviewConfig,
    source_file: str,
    notes: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    records = _records_from_obj(obj)
    return canonical_api_list(records, cfg, "provided", source_file, notes)


def api_list_source_for_display(data: dict[str, Any]) -> str:
    if data.get("source") == "generated":
        return "Generated by code scanning (verified by api-scope-analyst)"
    sf = data.get("source_file")
    return f"User-provided{(' (' + sf + ')') if sf else ''}"


def render_api_list_markdown(data: dict[str, Any]) -> str:
    eps = data.get("endpoints", [])
    lines = [
        "# API Review List (repo name + endpoint)",
        "",
        f"- source: `{data.get('source', '')}`",
        f"- source_file: `{data.get('source_file', '')}`",
        f"- endpoints: **{len(eps)}**",
        f"- generated_at: `{data.get('generated_at', '')}`",
        "",
        "> This file is the API Review List for this run: every endpoint lists the repo name and endpoint (method / path / location details) for the lead to dispatch to endpoint-reviewer.",
        "> Authorization review requirements are written in the \"Project Authorization Notes (filled in by user)\" section of `.opencode/agents/endpoint-reviewer.md` and are not repeated per endpoint.",
        "> If an authorization dimension is judged protected (pass), it must cite code evidence (repo/file:line + verbatim quote); without code evidence it must not be marked pass.",
        "> For machine consumption use `current-api-list.yaml` in the same directory.",
        "",
        "| ID | Repository | Method | Path | Handler | Code location | Priority |",
        "|---|---|---|---|---|---|---|",
    ]
    for ep in eps:
        loc = ""
        if ep.get("file"):
            loc = ep["file"] + (f":{ep['line']}" if ep.get("line") else "")
        handler = ep.get("handler", "") or "—"
        repo_label = ep.get("repo") or "(unmatched repository)"
        lines.append(
            f"| `{ep['id']}` | {repo_label} | `{ep['method']}` | `{ep['path']}` | {handler} | {loc or 'TBD'} | "
            f"{ep.get('priority', '')} |"
        )

    grouped: dict[str, list[dict[str, Any]]] = {}
    for ep in eps:
        grouped.setdefault(ep.get("repo") or "(unmatched repository)", []).append(ep)
    if grouped:
        lines += ["", "## Review List (by repository)"]
        for repo_name, items in grouped.items():
            lines += ["", f"### `{repo_name}`"]
            for ep in items:
                loc = ""
                if ep.get("file"):
                    loc = f"`{ep['file']}`" + (f":{ep['line']}" if ep.get("line") else "")
                handler = ep.get("handler") or "—"
                lines += [
                    "",
                    f"#### `{ep['id']}` · `{ep['method']} {ep['path']}`",
                    "",
                    f"- repo: `{repo_name}`",
                    f"- handler: `{handler}`" + (f" · file: {loc}" if loc else ""),
                ]
    if data.get("notes"):
        lines += ["", "## Notes", "", str(data["notes"])]
    return "\n".join(lines) + "\n"


def repo_endpoint_counts(data: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ep in data.get("endpoints", []):
        counts[ep["repo"]] = counts.get(ep["repo"], 0) + 1
    return counts

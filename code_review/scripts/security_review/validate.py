"""Schema + ontology invariant validation for scope assessments and task results."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from .apilist import normalize_endpoints
from .config import ReviewConfig
from .constants import (
    ALL_CATEGORY_IDS,
    API_CATEGORY_IDS,
    AUTH_DIMENSIONS,
    WEB_CATEGORY_IDS,
)
from .util import (
    ReviewError,
    normalize_ws,
    parse_iso,
    read_json,
    read_yaml,
    safe_relpath,
    utc_now,
)
from .planner import get_task, load_plan, plan_path, save_plan, task_counts

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "ontology" / "schemas"


def _error(path: str, message: str) -> dict[str, str]:
    return {"path": path, "message": message}


@lru_cache(maxsize=8)
def _validator(schema_name: str) -> Draft202012Validator:
    schema_path = SCHEMA_DIR / schema_name
    if not schema_path.exists():
        raise ReviewError(f"JSON Schema not found: {schema_path}")
    with schema_path.open("r", encoding="utf-8") as fh:
        schema = json.load(fh)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def schema_errors(schema_name: str, data: Any) -> list[dict[str, str]]:
    errors = []
    for err in sorted(_validator(schema_name).iter_errors(data), key=lambda e: list(e.absolute_path)):
        loc = "$"
        for part in err.absolute_path:
            loc += f"[{part}]" if isinstance(part, int) else f".{part}"
        errors.append(_error(loc, err.message))
    return errors


def current_api_path(cfg: ReviewConfig) -> Path:
    return cfg.output_dir / "scope" / "current-api-list.yaml"


def load_current_api(cfg: ReviewConfig) -> dict[str, Any]:
    path = current_api_path(cfg)
    if not path.exists():
        raise ReviewError("Normalized API list not found; run prepare first")
    data = read_yaml(path)
    if not isinstance(data, dict):
        raise ReviewError("current-api-list.yaml has an invalid format")
    errs = schema_errors("api-list.schema.json", data)
    if errs:
        raise ReviewError("current-api-list.yaml failed Schema validation: " + "; ".join(e["message"] for e in errs[:3]))
    return data


def validate_api_data(cfg: ReviewConfig, data: dict[str, Any]) -> dict[str, Any]:
    errors = schema_errors("api-list.schema.json", data)
    warnings: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    if isinstance(data, dict):
        for idx, ep in enumerate(data.get("endpoints", [])):
            if not isinstance(ep, dict):
                continue
            eid = ep.get("id")
            if eid in seen_ids:
                errors.append(_error(f"$.endpoints[{idx}].id", f"duplicate endpoint id: {eid}"))
            seen_ids.add(eid)
            if not ep.get("repo"):
                errors.append(_error(f"$.endpoints[{idx}].repo", "Endpoint is not matched to a repository yet (empty repo); api-scope-analyst must fill it in"))
            elif not cfg.repo_by_name(ep["repo"]):
                errors.append(_error(f"$.endpoints[{idx}].repo", f"Repository is not configured: {ep['repo']}"))
            if ep.get("file") and ep.get("repo") and cfg.repo_by_name(ep["repo"]):
                if not _repo_file_exists(cfg, ep["repo"], ep["file"]):
                    warnings.append(
                        _error(f"$.endpoints[{idx}].file", f"File does not exist: {ep['repo']}/{ep['file']} (the API list may be stale)")
                    )
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def validate_scope_data(cfg: ReviewConfig, data: Any, api_data: dict[str, Any]) -> dict[str, Any]:
    errors = schema_errors("scope-assessment.schema.json", data)
    warnings: list[dict[str, str]] = []
    if not isinstance(data, dict):
        return {"valid": False, "errors": errors, "warnings": warnings}
    if data.get("api_list_source") != api_data.get("source"):
        errors.append(_error("$.api_list_source", f"expected {api_data.get('source')!r}, which does not match source in current-api-list.yaml"))
    eps = api_data.get("endpoints", [])
    if data.get("endpoints_in_scope") != len(eps):
        errors.append(
            _error("$.endpoints_in_scope", f"value is {data.get('endpoints_in_scope')}, but the API list actually has {len(eps)} endpoints")
        )
    configured = [r.name for r in cfg.repos]
    unresolved_repo = [str(ep.get("id") or idx) for idx, ep in enumerate(eps) if isinstance(ep, dict) and not ep.get("repo")]
    if unresolved_repo:
        errors.append(
            _error(
                "$.current_api_list",
                "Endpoints not yet matched to a repository (empty repo): "
                + ", ".join(unresolved_repo[:8])
                + ("…" if len(unresolved_repo) > 8 else "")
                + "; fill in repo for each repository directory in current-api-list.yaml",
            )
        )
    unknown_repo = sorted({ep["repo"] for ep in eps if isinstance(ep, dict) and ep.get("repo") and ep["repo"] not in configured})
    if unknown_repo:
        errors.append(_error("$.current_api_list", f"endpoints reference unconfigured repositories: {', '.join(unknown_repo)}"))
    reviewed = data.get("repos_reviewed", [])
    missing = [r for r in configured if r not in reviewed]
    unknown = [r for r in reviewed if r not in configured]
    if missing:
        errors.append(_error("$.repos_reviewed", f"missing repositories: {', '.join(missing)}"))
    if unknown:
        errors.append(_error("$.repos_reviewed", f"contains unconfigured repositories: {', '.join(unknown)}"))
    if len(set(reviewed)) != len(reviewed):
        errors.append(_error("$.repos_reviewed", "duplicate repositories"))
    changes = data.get("changes", {}) if isinstance(data.get("changes"), dict) else {}
    if data.get("api_list_source") == "provided":
        if changes.get("added"):
            errors.append(_error("$.changes.added", "User-provided API lists must not add endpoints; only annotations such as file/handler may be filled in"))
        if changes.get("removed"):
            errors.append(_error("$.changes.removed", "User-provided API lists must not remove endpoints"))
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def _repo_file_exists(cfg: ReviewConfig, repo_name: str, rel_file: str) -> bool:
    repo = cfg.repo_by_name(repo_name)
    if not repo:
        return False
    try:
        rel = safe_relpath(rel_file, "file")
    except ReviewError:
        return False
    target = (repo.abs_path / rel).resolve()
    try:
        target.relative_to(repo.abs_path.resolve())
    except ValueError:
        return False
    return target.is_file()


def _read_repo_lines(cfg: ReviewConfig, repo_name: str, rel_file: str) -> list[str] | None:
    repo = cfg.repo_by_name(repo_name)
    if not repo:
        return None
    try:
        rel = safe_relpath(rel_file, "file")
    except ReviewError:
        return None
    target = (repo.abs_path / rel).resolve()
    try:
        target.relative_to(repo.abs_path.resolve())
    except ValueError:
        return None
    if not target.is_file():
        return None
    try:
        return target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def _valid_evidence_location(cfg: ReviewConfig, repo: str, file: str, start: int, end: int, quote: str) -> str | None:
    if repo not in [r.name for r in cfg.repos]:
        return f"Evidence repository is not configured: {repo}"
    if re.match(r"^\.env($|\.)|\.(pem|key|p12|pfx)$", Path(file).name, re.I):
        return f"Evidence must not cite a likely secret file: {file}"
    lines = _read_repo_lines(cfg, repo, file)
    if lines is None:
        return f"Evidence file does not exist or is unreadable: {repo}/{file}"
    if start < 1 or end < start:
        return f"Invalid evidence line range: {start}..{end}"
    if end > len(lines):
        return f"Evidence line range out of bounds: {file} has only {len(lines)} lines, citing {start}..{end}"
    if end - start > 250:
        return f"Evidence line range is too large ({end - start + 1} lines); narrow it to the minimal proving snippet"
    region = "\n".join(lines[start - 1 : end])
    if normalize_ws(quote) not in normalize_ws(region):
        preview = normalize_ws(region)[:180]
        return f"quote does not appear in {repo}/{file}:{start}-{end}. Actual content in that range: {preview!r}"
    return None


def _validate_evidence_item(cfg: ReviewConfig, ev: Any, path: str, errors: list[dict[str, str]]) -> None:
    if not isinstance(ev, dict):
        errors.append(_error(path, "Invalid evidence field type"))
        return
    try:
        start = int(ev.get("line_start", 0))
        end = int(ev.get("line_end", 0))
        repo = str(ev.get("repo", ""))
        file = str(ev.get("file", ""))
        quote = str(ev.get("quote", ""))
    except (TypeError, ValueError):
        errors.append(_error(path, "Invalid evidence field type"))
        return
    problem = _valid_evidence_location(cfg, repo, file, start, end, quote)
    if problem:
        errors.append(_error(path, problem))


def validate_result_data(cfg: ReviewConfig, plan: dict[str, Any], task: dict[str, Any], data: Any, api_data: dict[str, Any] | None = None) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    errors.extend(schema_errors("task-result.schema.json", data))
    if not isinstance(data, dict):
        return {"valid": False, "errors": errors, "warnings": warnings}

    api_data = api_data or load_current_api(cfg)
    ep_map = {e["id"]: e for e in api_data.get("endpoints", [])}
    task_eids = list(task.get("endpoint_ids", []))

    if data.get("run_id") != plan.get("run_id"):
        errors.append(_error("$.run_id", f"does not match the current plan (plan has {plan.get('run_id')!r})"))
    if data.get("task_id") != task.get("task_id"):
        errors.append(_error("$.task_id", f"expected {task.get('task_id')!r}"))

    # ---- Scope / assessments -------------------------------------------------
    scope = data.get("scope") if isinstance(data.get("scope"), dict) else {}
    assessments = scope.get("assessments") if isinstance(scope.get("assessments"), list) else []
    seen_eids: set[str] = set()
    assessment_by_eid: dict[str, dict[str, Any]] = {}
    for idx, a in enumerate(assessments):
        if not isinstance(a, dict):
            continue
        eid = a.get("endpoint_id")
        p = f"$.scope.assessments[{idx}]"
        if eid in seen_eids:
            errors.append(_error(p + ".endpoint_id", f"duplicate endpoint assessment: {eid}"))
        seen_eids.add(eid)
        assessment_by_eid[eid] = a
        if eid not in task_eids:
            errors.append(_error(p + ".endpoint_id", f"endpoint {eid} is not in this task's scope"))
            continue
        ep = ep_map.get(eid)
        if not ep:
            errors.append(_error(p + ".endpoint_id", f"endpoint {eid} is not in the current API list"))
            continue
        for field in ("repo", "method", "path"):
            if a.get(field) != ep.get(field):
                errors.append(_error(f"{p}.{field}", f"expected {ep.get(field)!r}, got {a.get(field)!r}"))
        status = a.get("review_status")
        entry = a.get("entry") if isinstance(a.get("entry"), dict) else {}
        if status in ("reviewed", "partial") and entry.get("file"):
            if not _repo_file_exists(cfg, ep["repo"], entry["file"]):
                errors.append(_error(p + ".entry.file", f"Entry file does not exist: {ep['repo']}/{entry['file']}"))
            else:
                lines = _read_repo_lines(cfg, ep["repo"], entry["file"]) or []
                if entry.get("line") and entry["line"] > len(lines):
                    errors.append(_error(p + ".entry.line", f"Entry line out of bounds: {entry['line']} > {len(lines)}"))
        # files_examined: warn if none of the repos contain the path
        for f_i, fe in enumerate(a.get("files_examined") or []):
            if not isinstance(fe, dict) or not fe.get("path"):
                continue
            path_str = str(fe["path"])
            found = any(_repo_file_exists(cfg, r.name, path_str) for r in cfg.repos)
            if not found:
                warnings.append(_error(f"{p}.files_examined[{f_i}].path", f"Path not found in any repository: {path_str}"))

        coverage_values: list[tuple[str, str]] = []
        auth = a.get("authorization") if isinstance(a.get("authorization"), dict) else {}
        for dim in AUTH_DIMENSIONS:
            d = auth.get(dim) if isinstance(auth.get(dim), dict) else {}
            coverage_values.append((f"authorization.{dim}", str(d.get("status", ""))))
        api_cov = a.get("owasp_api") if isinstance(a.get("owasp_api"), dict) else {}
        web_cov = a.get("owasp_web") if isinstance(a.get("owasp_web"), dict) else {}
        for cid in API_CATEGORY_IDS:
            coverage_values.append((f"owasp_api.{cid}", str(api_cov.get(cid, ""))))
        for cid in WEB_CATEGORY_IDS:
            coverage_values.append((f"owasp_web.{cid}", str(web_cov.get(cid, ""))))

        if status == "reviewed":
            not_assessed = [k for k, v in coverage_values if v == "not_assessed"]
            if not_assessed:
                errors.append(
                    _error(
                        p,
                        "review_status=reviewed but some coverage items are not_assessed ("
                        + ", ".join(not_assessed[:5])
                        + ("…" if len(not_assessed) > 5 else "")
                        + "); use partial or complete the checks",
                    )
                )
        has_na = any(v == "not_applicable" for _, v in coverage_values)
        if has_na and not a.get("coverage_notes"):
            errors.append(_error(p + ".coverage_notes", "When any not_applicable item exists, at least one rationale must be written to coverage_notes"))

    missing_eids = [e for e in task_eids if e not in seen_eids]
    extra_eids = [e for e in seen_eids if e not in task_eids]
    if missing_eids:
        errors.append(_error("$.scope.assessments", f"missing endpoint assessments: {', '.join(missing_eids)}"))

    # ---- Findings ------------------------------------------------------------
    findings = data.get("findings") if isinstance(data.get("findings"), list) else []
    local_ids: set[str] = set()
    found_pairs: set[tuple[str, str]] = set()  # (endpoint_id, category)
    endpoints_with_finding: set[str] = set()
    for idx, f in enumerate(findings):
        if not isinstance(f, dict):
            continue
        p = f"$.findings[{idx}]"
        lid = f.get("local_id")
        if lid in local_ids:
            errors.append(_error(p + ".local_id", f"duplicate local_id: {lid}"))
        local_ids.add(lid)
        f_eids = f.get("endpoint_ids") if isinstance(f.get("endpoint_ids"), list) else []
        for eid in f_eids:
            if eid not in task_eids:
                errors.append(_error(p + ".endpoint_ids", f"finding references endpoint {eid}, which is not in this task's scope"))
            endpoints_with_finding.add(eid)
        f_cats = f.get("categories") if isinstance(f.get("categories"), list) else []
        for cat in f_cats:
            for eid in f_eids:
                if eid in assessment_by_eid:
                    found_pairs.add((eid, cat))
        for e_i, ev in enumerate(f.get("evidence") or []):
            _validate_evidence_item(cfg, ev, f"{p}.evidence[{e_i}]", errors)

    for eid, a in assessment_by_eid.items():
        if eid not in task_eids:
            continue
        auth = a.get("authorization") if isinstance(a.get("authorization"), dict) else {}
        api_cov = a.get("owasp_api") if isinstance(a.get("owasp_api"), dict) else {}
        web_cov = a.get("owasp_web") if isinstance(a.get("owasp_web"), dict) else {}
        reported: set[str] = set()
        for cid, cov in list(api_cov.items()) + list(web_cov.items()):
            if cov == "issue_found":
                reported.add(cid)
                if (eid, cid) not in found_pairs:
                    errors.append(
                        _error(
                            f"$.scope.assessments[{assessments.index(a)}].owasp",
                            f"endpoint {eid} category {cid} is marked issue_found, but no finding in findings matches that category and endpoint",
                        )
                    )
        for (feid, cat) in found_pairs:
            if feid == eid and cat not in reported:
                errors.append(
                    _error(
                        "$.scope.assessments",
                        f"finding cites {cat} / {eid}, but that endpoint's coverage mapping is not marked issue_found",
                    )
                )
        a_idx = assessments.index(a)
        for dim in AUTH_DIMENSIONS:
            d = auth.get(dim) if isinstance(auth.get(dim), dict) else {}
            d_path = f"$.scope.assessments[{a_idx}].authorization.{dim}"
            if d.get("status") == "fail" and eid not in endpoints_with_finding:
                errors.append(
                    _error(
                        "$.scope.assessments",
                        f"authorization dimension {dim} of endpoint {eid} is marked fail, but no finding references that endpoint",
                    )
                )
            if d.get("status") == "pass":
                evs = d.get("evidence") if isinstance(d.get("evidence"), list) else []
                if not evs:
                    errors.append(
                        _error(
                            f"{d_path}.evidence",
                            f"authorization dimension {dim} of endpoint {eid} is marked pass but provides no code evidence; "
                            "evidence must provide repo/file/line_start/line_end/quote/explanation explaining how the protection is implemented, otherwise change it to fail/not_assessed",
                        )
                    )
                for ev_i, ev in enumerate(evs):
                    _validate_evidence_item(cfg, ev, f"{d_path}.evidence[{ev_i}]", errors)
        # reviewed endpoints must not have issue_found without findings is covered above;
        # a not_reviewed endpoint must not claim pass / checked_no_issue.
        if a.get("review_status") == "not_reviewed":
            claimed = [
                k
                for k, v in list(auth.items()) + list(api_cov.items()) + list(web_cov.items())
                if isinstance(v, dict) and v.get("status") in ("pass", "fail")
            ] + [k for k, v in list(api_cov.items()) + list(web_cov.items()) if v in ("checked_no_issue", "issue_found")]
            if claimed:
                errors.append(
                    _error(
                        "$.scope.assessments",
                        f"endpoint {eid} is marked not_reviewed but contains assessed conclusions ({', '.join(claimed[:4])}…) ",
                    )
                )

    # ---- Limitations ---------------------------------------------------------
    if not scope.get("limitations"):
        warnings.append(_error("$.scope.limitations", "limitations is empty; confirm that every uncovered chain is explained"))
    if not data.get("notes"):
        pass

    return {"valid": not errors, "errors": errors, "warnings": warnings}


def validate_result_file(cfg: ReviewConfig, plan: dict[str, Any], task: dict[str, Any], path: Path, api_data: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        data = read_json(path)
    except ReviewError as exc:
        return {"valid": False, "errors": [_error("$", str(exc))], "warnings": []}
    return validate_result_data(cfg, plan, task, data, api_data=api_data)


def resolve_task_path(cfg: ReviewConfig, value: str) -> Path:
    p = Path(value)
    if not p.is_absolute():
        p = cfg.root / p
    p = p.resolve()
    try:
        p.relative_to(cfg.root)
    except ValueError as exc:
        raise ReviewError("Result path must be inside the workspace") from exc
    return p


def sync_plan(cfg: ReviewConfig, quiet: bool = False) -> tuple[dict[str, Any], list[str]]:
    """Validate every existing result file and update task states. Returns (plan, changes)."""
    plan = load_plan(cfg)
    api_data = load_current_api(cfg)
    changes: list[str] = []
    for task in plan["tasks"]:
        rp = resolve_task_path(cfg, task["result_path"])
        state = task["state"]
        if not rp.exists():
            if state == "done":
                task["state"] = "pending"
                task["completed_at"] = None
                task["validation"] = None
                changes.append(f"{task['task_id']}: done -> pending (result file missing)")
            elif state == "needs_fix":
                task["state"] = "pending"
                task["dispatched_at"] = None
                changes.append(f"{task['task_id']}: needs_fix -> pending (result file missing)")
            continue
        outcome = validate_result_file(cfg, plan, task, rp, api_data)
        if outcome["valid"]:
            if state != "done":
                task["state"] = "done"
                task["completed_at"] = utc_now()
                task["last_validation_errors"] = []
                task["completed_at"] = task.get("completed_at") or utc_now()
                changes.append(f"{task['task_id']}: {state} -> done")
            else:
                task["completed_at"] = task.get("completed_at") or utc_now()
            task["validation"] = {"valid": True, "errors": [], "warnings": outcome.get("warnings", []), "checked_at": utc_now()}
        else:
            task["validation"] = {"valid": False, "errors": outcome["errors"], "warnings": outcome.get("warnings", []), "checked_at": utc_now()}
            task["last_validation_errors"] = outcome["errors"]
            attempts = int(task.get("attempts", 0))
            new_state = "needs_fix" if attempts < cfg.max_task_attempts else "failed"
            if state != new_state:
                changes.append(f"{task['task_id']}: {state} -> {new_state} (validation failed)")
            task["state"] = new_state
            task["completed_at"] = None
    plan["counts"] = task_counts(plan)
    save_plan(cfg, plan)
    if changes and not quiet:
        for line in changes:
            print(f"[sync] {line}")
    return plan, changes

"""Task planning, claiming, releasing and state synchronisation."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .apilist import repo_endpoint_counts
from .config import ReviewConfig
from .constants import (
    API_CATEGORY_IDS,
    AUTH_DIMENSIONS,
    ONTOLOGY_VERSION,
    SCHEMA_VERSION,
    WEB_CATEGORY_IDS,
)
from .util import ReviewError, display_path, parse_iso, read_json, sha256_text, utc_now, write_json, write_text


def work_dir(cfg: ReviewConfig) -> Path:
    return cfg.output_dir / "work"


def plan_path(cfg: ReviewConfig) -> Path:
    return work_dir(cfg) / "plan.json"


def task_file_path(cfg: ReviewConfig, task_id: str) -> Path:
    return work_dir(cfg) / "tasks" / f"{task_id}.md"


def result_file_path(cfg: ReviewConfig, task_id: str) -> Path:
    return work_dir(cfg) / "results" / f"{task_id}.json"


def task_counts(plan: dict[str, Any]) -> dict[str, int]:
    counts = {"total": len(plan.get("tasks", [])), "pending": 0, "dispatched": 0, "needs_fix": 0, "failed": 0, "done": 0}
    for task in plan.get("tasks", []):
        state = task.get("state", "pending")
        counts[state] = counts.get(state, 0) + 1
    return counts


def _api_fingerprint(api_data: dict[str, Any]) -> str:
    import json

    slim = [
        {
            "id": e["id"],
            "repo": e["repo"],
            "method": e["method"],
            "path": e["path"],
        }
        for e in api_data.get("endpoints", [])
    ]
    return sha256_text(json.dumps(slim, ensure_ascii=False, sort_keys=True))


def build_plan(
    cfg: ReviewConfig,
    api_data: dict[str, Any],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    run_id = manifest.get("run_id")
    if not run_id:
        raise ReviewError("manifest is missing run_id; run prepare first")
    endpoints = api_data.get("endpoints", [])
    if not endpoints:
        raise ReviewError("API list is empty; cannot generate tasks")
    unresolved = [str(ep.get("id")) for ep in endpoints if not ep.get("repo") or not cfg.repo_by_name(ep["repo"])]
    if unresolved:
        raise ReviewError(
            "Some endpoints in the API list are still not matched to a repository (repo empty or not configured): "
            + ", ".join(unresolved[:8])
            + ("…" if len(unresolved) > 8 else "")
            + ". Have api-scope-analyst confirm the repo under the repository directories and update current-api-list.yaml"
        )

    by_repo: dict[str, list[dict[str, Any]]] = {}
    for ep in endpoints:
        by_repo.setdefault(ep["repo"], []).append(ep)
    repo_order = {r.name: i for i, r in enumerate(cfg.repos)}

    chunks: list[tuple[str, list[dict[str, Any]]]] = []
    for repo in sorted(by_repo, key=lambda n: repo_order.get(n, 99)):
        eps = sorted(by_repo[repo], key=lambda e: (-int(e.get("risk_score", 0)), e["path"], e["method"]))
        size = cfg.endpoints_per_task
        for i in range(0, len(eps), size):
            chunks.append((repo, eps[i : i + size]))

    tasks: list[dict[str, Any]] = []
    for idx, (repo, eps) in enumerate(chunks, start=1):
        task_id = f"task-{idx:03d}"
        tasks.append(
            {
                "task_id": task_id,
                "title": f"{repo} · {len(eps)} endpoints",
                "repo": repo,
                "endpoint_ids": [e["id"] for e in eps],
                "endpoint_count": len(eps),
                "risk_score": sum(int(e.get("risk_score", 0)) for e in eps),
                "prompt_path": f"{cfg.output_rel}/work/tasks/{task_id}.md",
                "result_path": f"{cfg.output_rel}/work/results/{task_id}.json",
                "state": "pending",
                "attempts": 0,
                "dispatched_at": None,
                "completed_at": None,
                "validation": None,
                "last_validation_errors": [],
                "last_error": None,
            }
        )

    plan = {
        "schema_version": SCHEMA_VERSION,
        "ontology_version": ONTOLOGY_VERSION,
        "run_id": run_id,
        "generated_at": utc_now(),
        "api_list_fingerprint": _api_fingerprint(api_data),
        "max_concurrent_reviewers": cfg.max_concurrent_reviewers,
        "max_task_attempts": cfg.max_task_attempts,
        "tasks": tasks,
        "counts": {},
    }
    plan["counts"] = task_counts(plan)
    return plan


def _category_lines(catalog: dict[str, Any]) -> str:
    lines: list[str] = []
    for tax_key, label in (("owasp_api_2023", "OWASP API Security Top 10 2023"), ("owasp_top10_2025", "OWASP Top 10 2025")):
        cats = catalog.get("taxonomies", {}).get(tax_key, {}).get("categories", {})
        lines.append(f"- **{label}**")
        for cid in (API_CATEGORY_IDS if tax_key == "owasp_api_2023" else WEB_CATEGORY_IDS):
            info = cats.get(cid, {})
            lines.append(f"  - `{cid}` — {info.get('name', '')}")
    return "\n".join(lines)


def render_task_prompt(
    cfg: ReviewConfig,
    plan: dict[str, Any],
    task: dict[str, Any],
    api_data: dict[str, Any],
    catalog: dict[str, Any],
    retry_errors: list[dict[str, Any]] | None = None,
) -> str:
    ep_map = {e["id"]: e for e in api_data.get("endpoints", [])}
    eps = [ep_map[eid] for eid in task["endpoint_ids"] if eid in ep_map]
    repo = cfg.repo_by_name(task["repo"])
    repo_path = repo.path if repo else task["repo"]

    rows = [
        "| endpoint_id | repo (repo name) | method | path (endpoint) | handler | Code location |",
        "|---|---|---|---|---|---|",
    ]
    for ep in eps:
        loc = (ep.get("file") or "") + (f":{ep['line']}" if ep.get("line") else "")
        rows.append(
            f"| `{ep['id']}` | `{ep.get('repo', '')}` | `{ep['method']}` | `{ep['path']}` | {ep.get('handler', '') or '—'} | {loc or 'TBD'} |"
        )

    retry_block = ""
    if retry_errors:
        import json as _json

        retry_block = (
            "\n## Previous Submission Failed Validation\n\n"
            "This is a retry. First read the previous result file (if present), fix the issues below, then rewrite the complete JSON:\n\n"
            "```json\n"
            + _json.dumps(retry_errors, ensure_ascii=False, indent=2)[:4000]
            + "\n```\n"
        )

    return f"""# Review Task {task['task_id']}

- run_id: `{plan['run_id']}`
- Task: {task['title']}
- Repository: `{task['repo']}` (workspace-relative path `{repo_path}`)
- Endpoint count: {task['endpoint_count']}
- Result file (the only file you may write): `{task['result_path']}`
- Ontology version: `{ONTOLOGY_VERSION}`

## 1. Endpoints to review

{chr(10).join(rows)}

Review boundary: only assess and report findings for these endpoints. You may follow the call chain through shared middleware, auth dependencies, policy layers, serializers, data access and outbound clients, and list them in `files_examined`; when a shared root cause is found, link all affected **endpoints in this task** in one finding. Do not modify any repository source or configuration.

## 2. Required reading before you start

1. The "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md`: **authorization review requirements shared by all endpoints in this task** (read the latest content from disk before each review; if not filled in, judge from repository code only).
2. `ontology/vocabulary.md`: terms, controlled statuses and invariants.
3. `ontology/owasp-catalog.yaml`: review questions, code signals and `not_applicable` conditions for each category.
4. `ontology/schemas/task-result.schema.json`: strict structure of the output JSON.
5. `{task['prompt_path']}`: this task file (i.e. this document).

## 3. Authorization review and code evidence

The project no longer uses `authorization-rules.yaml`, and there are no per-endpoint instructions. Authorization review requirements come from the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` (the user's description of how this project implements authorization) and from repository code:

- **Read the latest content of that section first**: if filled in, verify for each endpoint whether the code really implements the stated controls (authentication, object-level, function-level, property-level); when the notes conflict with the code, the code wins — record missing, bypassable or inconsistent controls as `fail` / a finding and explain in `reason`.
- **If not filled in** (only the placeholder comment or blank): judge from repository code only, do not assume out-of-repo protections, and state this in `limitations`; when protection depends on an out-of-repo gateway and no code evidence can be given, do not disguise it as `pass`, use `not_assessed` (with `partial` status) and explain.
- **If you consider an authorization protection implemented (`pass`), you must justify it with code evidence**:

- `pass`: server-side control is implemented. You must also provide at least one code evidence item in `authorization.<dimension>.evidence[]` (`repo`, repo-relative `file`, `line_start`, `line_end`, `quote`, `explanation`); `validate` checks that the file exists, line numbers are valid and `quote` is contiguous verbatim text within those lines. **A pass without evidence is invalid**.
- `fail`: code evidence shows the control is missing, bypassable or fail-open; `findings` in this task must contain a finding for that endpoint.
- `not_applicable`: the dimension genuinely does not apply to this endpoint; explain in `reason` (and record in `coverage_notes`).
- `not_assessed`: relevant code was not read; not allowed when `review_status=reviewed`, and under `partial` it fails the authorization quality gate.

Example (`pass` must include `evidence`):

```json
"authentication": {{
  "status": "pass",
  "reason": "The route enforces JWT signature and expiry verification via Depends(get_current_user).",
  "evidence": [
    {{
      "repo": "orders-api",
      "file": "app/auth.py",
      "line_start": 9,
      "line_end": 14,
      "quote": "<contiguous verbatim text within these lines>",
      "explanation": "jwt.decode verifies the signature with default options and checks exp; raises 401 on failure."
    }}
  ]
}}
```

If the project authorization notes claim a protection that cannot be found in repository code or only applies to some routes, the code is authoritative; record the discrepancy in `reason` or `coverage_notes` — do not fabricate.

## 4. Review method (per endpoint)

Read along the request lifecycle and record evidence:

1. Route declaration and handler: confirm method/path, entry file and line number, request parameter sources (path/query/header/body).
2. Authentication chain: route-level/global middleware, dependency injection, decorators, server-side checks behind the gateway.
3. Authorization chain: ownership/tenant isolation, function roles/permissions, field-level readability/writability, deny-by-default.
4. Data access: whether ORM/queries are parameterized, whether they filter by principal scope, whether bulk/export access is unbounded.
5. Input and output: whether whole models are bound, whether internal fields are returned, whether user input reaches SQL/commands/templates/URLs/file paths.
6. Outbound calls and third-party data: whether URLs/hosts are controllable, TLS, authentication, response validation, timeouts.
7. Exceptions and logging: whether errors fail open, whether stack traces leak, whether sensitive actions are audited.

For every endpoint you must provide:

- `review_status`: `reviewed` / `partial` / `not_reviewed`; do not write `reviewed` without reading the handler.
- `files_examined`: at least one entry, stating file and purpose.
- The 4 `authorization` dimensions, each with a `status` and a specific `reason`; `pass` must include `evidence` (see section 3).
- All 10 `owasp_api` categories + all 10 `owasp_web` categories, each with one status:
  - `checked_no_issue`: relevant code read and no issue of that category found;
  - `issue_found`: `findings` in this result must contain a finding for the same category and endpoint;
  - `not_applicable`: the endpoint truly has no attack surface for that category (explain in `coverage_notes`);
  - `needs_context`: requires deployment/gateway/runtime information outside the repository;
  - `not_assessed`: not checked (mark honestly, never disguise as passing).

OWASP category list (full review questions in the catalog):

{_category_lines(catalog)}

## 5. How to write findings

Report only findings backed by code evidence; avoid speculation. Every finding must include:

- `title`: one sentence stating the issue and its location, e.g. "Missing ownership check in order lookup leads to BOLA".
- `severity`: `critical|high|medium|low|info`; guidance: pre-auth RCE / large-scale data breach / admin takeover are critical; direct unauthorized read/write of others' sensitive data, SQLi, SSRF to metadata, hardcoded production secrets are high.
- `confidence`: `high|medium|low`; lower the confidence when uncertain or switch to `needs_context`; do not overclaim.
- `categories`: at least one OWASP ID (multiple allowed, e.g. `["API1:2023","A01:2025"]`).
- `cwe`: e.g. `["CWE-639"]`; an empty array if uncertain.
- `endpoint_ids`: affected **in-task** endpoint IDs.
- `description`, `impact`, optional `preconditions`: root cause, attack path and impact.
- `evidence`: at least one entry with `repo`, repo-relative `file`, `line_start`, `line_end`, `quote`, `explanation`.
  - Line numbers must come from the actual file, and `quote` must be contiguous verbatim text within those lines (no ellipses, no rewriting).
  - Do not cite `.env`, keys or unrelated files; cite only the minimal code that proves the issue.
- `recommendation`: `summary`, actionable `steps`, optional `code_example`, `verification` (concrete test or assertion).

Avoid false positives: first confirm whether there is an upstream global guard, framework default validation, ORM parameterization, DTO allowlist or gateway restriction. If a control may exist outside the repository and no code evidence can be given, do not write pass (mark the authorization dimension `not_assessed`/`fail` depending on evidence), and use `needs_context` for the OWASP category.

## 6. Limitations

- `scope.limitations`: list unread code, uncovered chains, out-of-repo configuration and runtime behavior that cannot be judged statically. Use an empty array if none.

## 7. Output and validation

Write the **complete JSON** to `{task['result_path']}`; the top level must contain:

```json
{{
  "@type": "srr:EndpointReviewTaskResult",
  "schema_version": "1.0",
  "ontology_version": "1.0.0",
  "run_id": "{plan['run_id']}",
  "task_id": "{task['task_id']}",
  "reviewer": {{"agent": "endpoint-reviewer"}},
  "generated_at": "...",
  "scope": {{"assessments": ["one item per endpoint, count matching the task"], "limitations": []}},
  "findings": []
}}
```

Field details follow `ontology/schemas/task-result.schema.json` (`additionalProperties: false`; do not add undefined fields).

After writing, run validation and fix until it passes:

```bash
python3 scripts/reviewctl.py validate --file {task['result_path']} --task-id {task['task_id']}
```

You may only write `{task['result_path']}`. Do not modify source code, configuration, the ontology or other task files. Finish with at most 15 lines: task_id, review_status per endpoint, finding counts by severity, whether every `pass` authorization dimension has code evidence, whether validation passed, main limitations.
{retry_block}"""


def write_plan_files(
    cfg: ReviewConfig,
    plan: dict[str, Any],
    api_data: dict[str, Any],
    catalog: dict[str, Any],
) -> None:
    for task in plan["tasks"]:
        retry = task.get("last_validation_errors") or None
        text = render_task_prompt(cfg, plan, task, api_data, catalog, retry_errors=retry)
        write_text(task_file_path(cfg, task["task_id"]), text)
    write_json(plan_path(cfg), plan)


def load_plan(cfg: ReviewConfig) -> dict[str, Any]:
    path = plan_path(cfg)
    if not path.exists():
        raise ReviewError("no review plan yet; run prepare and plan first")
    plan = read_json(path)
    if plan.get("schema_version") != SCHEMA_VERSION:
        raise ReviewError(f"unsupported plan.json schema version: {plan.get('schema_version')!r}")
    return plan


def save_plan(cfg: ReviewConfig, plan: dict[str, Any]) -> None:
    plan["counts"] = task_counts(plan)
    write_json(plan_path(cfg), plan)


def get_task(plan: dict[str, Any], task_id: str) -> dict[str, Any]:
    for task in plan.get("tasks", []):
        if task["task_id"] == task_id:
            return task
    raise ReviewError(f"unknown task: {task_id}")


def claim_tasks(
    cfg: ReviewConfig,
    limit: int | None = None,
    *,
    reclaim_stale: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from .validate import sync_plan

    plan, _ = sync_plan(cfg, quiet=True)
    now = datetime.now(timezone.utc)
    reclaimed: list[str] = []
    if reclaim_stale:
        for task in plan["tasks"]:
            if task["state"] == "dispatched":
                dispatched = parse_iso(task.get("dispatched_at") or "")
                if dispatched and (now - dispatched).total_seconds() >= cfg.stale_task_minutes * 60:
                    task["state"] = "pending"
                    task["dispatched_at"] = None
                    task["last_error"] = f"reclaimed after {cfg.stale_task_minutes} minutes"
                    reclaimed.append(task["task_id"])

    cap = cfg.max_concurrent_reviewers
    n = cap if limit is None else max(1, min(int(limit), cap))
    pending = [t for t in plan["tasks"] if t["state"] == "pending"]
    retry = [
        t
        for t in plan["tasks"]
        if t["state"] == "needs_fix" and t.get("attempts", 0) < cfg.max_task_attempts
    ]
    chosen = (pending + retry)[:n]
    for task in chosen:
        task["state"] = "dispatched"
        task["attempts"] = int(task.get("attempts", 0)) + 1
        task["dispatched_at"] = utc_now()
        task["completed_at"] = None
        task["last_error"] = None
    if reclaimed or chosen:
        save_plan(cfg, plan)
    return chosen, plan


def release_task(cfg: ReviewConfig, task_id: str, reason: str = "") -> dict[str, Any]:
    plan = load_plan(cfg)
    task = get_task(plan, task_id)
    if task["state"] not in ("dispatched", "needs_fix", "failed"):
        raise ReviewError(f"task {task_id} is in state {task['state']}; nothing to release")
    was_dispatched = task["state"] == "dispatched"
    task["state"] = "pending"
    task["dispatched_at"] = None
    task["completed_at"] = None
    task["last_error"] = reason or "released by orchestrator"
    if was_dispatched:
        task["attempts"] = max(0, int(task.get("attempts", 0)) - 1)
    save_plan(cfg, plan)
    return task


def print_task_line(task: dict[str, Any]) -> str:
    return (
        f"{task['task_id']} | repo={task['repo']} | endpoints={task['endpoint_count']} | "
        f"attempt={task.get('attempts', 0)} | prompt={task['prompt_path']} | result={task['result_path']}"
    )


def relative_to_root(cfg: ReviewConfig, path: Path) -> str:
    return display_path(path, cfg.root)


def repo_counts(api_data: dict[str, Any]) -> dict[str, int]:
    return repo_endpoint_counts(api_data)

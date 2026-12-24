#!/usr/bin/env python3
"""reviewctl — deterministic control plane for the ontology-driven API security review agents."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Allow running as `python3 scripts/reviewctl.py` from any working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from security_review.config import load_config  # noqa: E402
from security_review.constants import (  # noqa: E402
    ALL_CATEGORY_IDS,
    API_CATEGORY_IDS,
    AUTH_DIMENSIONS,
    COVERAGE_STATUSES,
    ONTOLOGY_VERSION,
    SCHEMA_VERSION,
    SEVERITY_RANK,
    TOOL_VERSION,
    WEB_CATEGORY_IDS,
)
from security_review.planner import claim_tasks, get_task, load_plan, plan_path, release_task, task_counts  # noqa: E402
from security_review.repos import format_sync_results, sync_repositories  # noqa: E402
from security_review.apilist import render_api_list_markdown  # noqa: E402
from security_review.util import ReviewError, display_path, read_json, read_yaml, write_text  # noqa: E402
from security_review.validate import (  # noqa: E402
    load_current_api,
    sync_plan,
    validate_result_file,
    validate_scope_data,
)
from security_review.workflow import (  # noqa: E402
    doctor,
    finalize,
    load_manifest,
    manifest_path,
    plan,
    prepare,
    scope_assessment_path,
    scope_dir,
)


def _print_errors(label: str, errors: list[dict[str, str]]) -> None:
    for err in errors:
        print(f"  {label} {err.get('path', '$')}: {err.get('message', '')}", file=sys.stderr)


def cmd_prepare(args: argparse.Namespace, cfg: Any) -> int:
    prepare(cfg, api_list_arg=args.api_list)
    return 0


def cmd_plan(args: argparse.Namespace, cfg: Any) -> int:
    plan(cfg, allow_missing_scope=args.allow_missing_scope)
    return 0


def cmd_sync_repos(args: argparse.Namespace, cfg: Any) -> int:
    results = sync_repositories(cfg, names=args.repo or None)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(format_sync_results(cfg, results))
    failed = [r for r in results if r["status"] == "failed"]
    return 1 if failed else 0


def cmd_claim(args: argparse.Namespace, cfg: Any) -> int:
    tasks, plan_data = claim_tasks(cfg, limit=args.limit, reclaim_stale=args.reclaim_stale)
    counts = task_counts(plan_data)
    ep_map: dict[str, dict[str, Any]] = {}
    if tasks:
        try:
            api_data = load_current_api(cfg)
            ep_map = {e["id"]: e for e in api_data.get("endpoints", [])}
        except ReviewError:
            ep_map = {}

    def _task_endpoints(task: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for eid in task.get("endpoint_ids", []):
            ep = ep_map.get(eid)
            if ep:
                rows.append(
                    {
                        "id": ep.get("id"),
                        "repo": ep.get("repo"),
                        "method": ep.get("method"),
                        "path": ep.get("path"),
                        "handler": ep.get("handler", ""),
                    }
                )
        return rows

    if args.json:
        payload = {
            "run_id": plan_data.get("run_id"),
            "counts": counts,
            "tasks": [
                {
                    **t,
                    "needs_fix": t["state"] == "dispatched" and t.get("attempts", 0) > 1,
                    "validation_errors": t.get("last_validation_errors", []),
                    "endpoints": _task_endpoints(t),
                }
                for t in tasks
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if not tasks:
        print(f"NO TASKS TO CLAIM | counts: " + " ".join(f"{k}={v}" for k, v in counts.items()))
        return 0
    print(f"CLAIMED {len(tasks)} task(s) | max_concurrent={cfg.max_concurrent_reviewers} | counts: " + " ".join(f"{k}={v}" for k, v in counts.items()))
    for t in tasks:
        retry = " [RETRY - fix validation errors]" if int(t.get("attempts", 0)) > 1 else ""
        print(f"- {t['task_id']} | repo={t['repo']} | endpoints={t['endpoint_count']} | attempt={t['attempts']}{retry}")
        for ep in _task_endpoints(t):
            print(f"    endpoint: {ep['id']} | {ep['repo']} | {ep['method']} {ep['path']}")
        print(f"    prompt: {t['prompt_path']}")
        print(f"    result: {t['result_path']}")
        if int(t.get("attempts", 0)) > 1 and t.get("last_validation_errors"):
            for err in t["last_validation_errors"][:6]:
                print(f"    prev-error: {err.get('path')}: {err.get('message')}")
    print("Launch endpoint-reviewer for each task in parallel (never exceed 10 in flight). After results return: reviewctl sync")
    return 0


def cmd_release(args: argparse.Namespace, cfg: Any) -> int:
    task = release_task(cfg, args.task_id, args.reason or "")
    print(f"RELEASED {task['task_id']} -> {task['state']} (attempts={task['attempts']})")
    return 0


def cmd_sync(args: argparse.Namespace, cfg: Any) -> int:
    plan_data, changes = sync_plan(cfg, quiet=args.json)
    counts = task_counts(plan_data)
    if args.json:
        print(json.dumps({"run_id": plan_data.get("run_id"), "counts": counts, "changes": changes, "tasks": plan_data["tasks"]}, ensure_ascii=False, indent=2))
        return 0
    print("SYNC counts: " + " ".join(f"{k}={v}" for k, v in counts.items()))
    for task in plan_data["tasks"]:
        if task["state"] in ("needs_fix", "failed"):
            print(f"- {task['task_id']}: {task['state']} (attempts={task['attempts']})")
            for err in (task.get("last_validation_errors") or [])[:8]:
                print(f"    {err.get('path')}: {err.get('message')}")
    return 0


def cmd_validate(args: argparse.Namespace, cfg: Any) -> int:
    plan_data = load_plan(cfg)
    target = Path(args.file)
    if not target.is_absolute():
        target = (cfg.root / target).resolve()
    task_id = args.task_id or target.stem
    try:
        task = get_task(plan_data, task_id)
    except ReviewError as exc:
        raise ReviewError(f"{exc} (specify with --task-id; the result file should be at {cfg.output_rel}/work/results/<task_id>.json)") from exc
    api_data = load_current_api(cfg)
    outcome = validate_result_file(cfg, plan_data, task, target, api_data)
    if args.json:
        print(json.dumps({"valid": outcome["valid"], "task_id": task_id, "errors": outcome["errors"], "warnings": outcome["warnings"]}, ensure_ascii=False, indent=2))
    elif outcome["valid"]:
        print(f"VALID {task_id}: {len(outcome['warnings'])} warning(s)")
        for w in outcome["warnings"]:
            print(f"  warning {w['path']}: {w['message']}")
    else:
        print(f"INVALID {task_id}: {len(outcome['errors'])} error(s)", file=sys.stderr)
        _print_errors("error", outcome["errors"])
        for w in outcome["warnings"]:
            print(f"  warning {w['path']}: {w['message']}", file=sys.stderr)
    return 0 if outcome["valid"] else 1


def cmd_validate_scope(args: argparse.Namespace, cfg: Any) -> int:
    target = Path(args.file)
    if not target.is_absolute():
        target = (cfg.root / target).resolve()
    api_data = load_current_api(cfg)
    data = read_json(target)
    outcome = validate_scope_data(cfg, data, api_data)
    if outcome["valid"]:
        # Keep the human-readable API Review List (repo name + endpoint) in sync with the YAML.
        write_text(scope_dir(cfg) / "api-list.md", render_api_list_markdown(api_data))
    if args.json:
        print(json.dumps({"valid": outcome["valid"], "errors": outcome["errors"], "warnings": outcome["warnings"]}, ensure_ascii=False, indent=2))
    elif outcome["valid"]:
        print(f"VALID scope assessment ({data.get('endpoints_in_scope')} endpoints); refreshed .security-review/scope/api-list.md")
    else:
        print(f"INVALID scope assessment: {len(outcome['errors'])} error(s)", file=sys.stderr)
        _print_errors("error", outcome["errors"])
    return 0 if outcome["valid"] else 1


def cmd_finalize(args: argparse.Namespace, cfg: Any) -> int:
    report = finalize(cfg)
    if args.strict and report["summary"]["status"] != "complete":
        print("STRICT: report status is not 'complete'", file=sys.stderr)
        return 1
    if args.fail_on:
        threshold = SEVERITY_RANK[args.fail_on]
        hit = [f for f in report["findings"] if SEVERITY_RANK.get(f.get("severity"), 0) >= threshold]
        if hit:
            print(f"FAIL-ON {args.fail_on}: {len(hit)} finding(s) at or above threshold", file=sys.stderr)
            return 3
    return 0


def cmd_status(args: argparse.Namespace, cfg: Any) -> int:
    payload: dict[str, Any] = {"config": display_path(cfg.config_path, cfg.root)}
    try:
        manifest = load_manifest(cfg)
        payload["run_id"] = manifest.get("run_id")
        payload["api_list"] = {
            "source": manifest.get("api_list", {}).get("source"),
            "count": manifest.get("api_list", {}).get("count"),
            "canonical": manifest.get("api_list", {}).get("canonical_file"),
        }
        payload["scope_assessed"] = scope_assessment_path(cfg).exists()
        payload["has_plan"] = plan_path(cfg).exists()
        if plan_path(cfg).exists():
            plan_data = load_plan(cfg)
            payload["counts"] = task_counts(plan_data)
            payload["max_concurrent_reviewers"] = plan_data.get("max_concurrent_reviewers")
            payload["tasks"] = [
                {
                    "task_id": t["task_id"],
                    "repo": t["repo"],
                    "state": t["state"],
                    "attempts": t["attempts"],
                    "endpoints": t["endpoint_count"],
                    "result_path": t["result_path"],
                }
                for t in plan_data["tasks"]
            ]
    except ReviewError as exc:
        payload["error"] = str(exc)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"config: {payload['config']}")
    if "run_id" in payload:
        print(f"run_id: {payload['run_id']} | api_list: {payload['api_list']['source']} ({payload['api_list']['count']})")
        print(f"scope_assessed: {payload['scope_assessed']} | has_plan: {payload['has_plan']}")
        if payload.get("has_plan"):
            print("tasks: " + " ".join(f"{k}={v}" for k, v in payload["counts"].items()))
            for t in payload["tasks"]:
                print(f"- {t['task_id']} | {t['repo']} | {t['state']} | attempts={t['attempts']} | endpoints={t['endpoints']}")
    elif "error" in payload:
        print(f"state: not prepared ({payload['error']})")
    return 0


def cmd_doctor(args: argparse.Namespace, cfg: Any) -> int:
    ok, checks = doctor(cfg)
    if args.json:
        print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=2))
    else:
        for c in checks:
            print(f"[{c['status'].upper():4}] {c['check']}: {c['detail']}")
        print("doctor:", "OK" if ok else "FAILED")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reviewctl",
        description="Deterministic control plane: API list normalization, task sharding, claiming, validation and report generation.",
    )
    parser.add_argument("--root", default=".", help="Workspace root directory (defaults to the current directory)")
    parser.add_argument("--config", default=None, help="Config file path relative to the workspace root (defaults to security-review/config.yaml)")
    parser.add_argument("--version", action="version", version=f"reviewctl {TOOL_VERSION} (ontology {ONTOLOGY_VERSION}, schema {SCHEMA_VERSION})")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("prepare", help="Read config/the API list or scan code for a candidate list, and create a run")
    p.add_argument("--api-list", default=None, help="User-provided API list file (inside the workspace)")
    p.set_defaults(func=cmd_prepare)

    p = sub.add_parser("plan", help="Generate task shards and prompt files from the reviewed scope")
    p.add_argument("--allow-missing-scope", action="store_true", help="Debugging: allow a missing scope-assessment.json")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser(
        "sync-repos",
        help="Clone repositories from security-review/repo-list.yaml into their workspace paths (configured branch if set, otherwise the default branch)",
    )
    p.add_argument("--repo", action="append", default=None, help="Limit to the named repository (repeatable)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_sync_repos)

    p = sub.add_parser("claim", help="Claim up to N pending/needs-fix tasks (N is capped at review.max_concurrent_reviewers in security-review/config.yaml; omit --limit to use the full cap)")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--reclaim-stale", action="store_true", help="Reclaim dispatched tasks that have been unfinished for longer than stale_task_minutes")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_claim)

    p = sub.add_parser("release", help="Release tasks that could not be launched after claiming")
    p.add_argument("task_id")
    p.add_argument("--reason", default="")
    p.set_defaults(func=cmd_release)

    p = sub.add_parser("sync", help="Validate written result files and update task states")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("validate", help="Validate one task result against the Schema and ontology invariants")
    p.add_argument("--file", required=True)
    p.add_argument("--task-id", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("validate-scope", help="Validate scope-assessment.json")
    p.add_argument("--file", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_validate_scope)

    p = sub.add_parser("finalize", help="Aggregate valid results and generate JSON/Markdown/CSV/HTML reports")
    p.add_argument("--strict", action="store_true", help="Exit with code 1 when report status is not complete")
    p.add_argument("--fail-on", choices=["critical", "high", "medium", "low"], default=None, help="Exit with code 3 when any finding is at or above this severity")
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("status", help="Show the current run, scope and task states")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("doctor", help="Check config, ontology, Schemas, review notes, agent files and the current run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve()
    try:
        cfg = load_config(root, args.config)
    except ReviewError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        return int(args.func(args, cfg) or 0)
    except ReviewError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

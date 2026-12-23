"""Aggregate validated task results into report.json / report.md / CSV / HTML."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from .apilist import api_list_source_for_display, repo_endpoint_counts
from .config import ReviewConfig
from .constants import (
    ALL_CATEGORY_IDS,
    API_CATEGORY_IDS,
    AUTH_DIMENSION_LABELS,
    AUTH_DIMENSIONS,
    AUTH_STATUSES,
    CATEGORY_NAMES,
    COVERAGE_STATUSES,
    ONTOLOGY_VERSION,
    SCHEMA_VERSION,
    SEVERITIES,
    SEVERITY_RANK,
    WEB_CATEGORY_IDS,
)
from .util import ReviewError, display_path, read_json, read_yaml, sha256_text, utc_now, write_json, write_text
from .validate import load_current_api, validate_result_file

OUT_JSON = "report.json"
OUT_MD = "report.md"
OUT_HTML = "report.html"
OUT_FINDINGS_CSV = "findings.csv"
OUT_COVERAGE_CSV = "coverage.csv"


def _load_context(root: Path) -> dict[str, Any]:
    ctx_path = root / "ontology" / "context.jsonld"
    if ctx_path.exists():
        try:
            return read_json(ctx_path).get("@context", {})
        except ReviewError:
            pass
    return {"srr": "urn:srr:"}


def _load_catalog(root: Path) -> dict[str, Any]:
    path = root / "ontology" / "owasp-catalog.yaml"
    if not path.exists():
        return {}
    try:
        return read_yaml(path) or {}
    except ReviewError:
        return {}


def _status_bucket(status: str) -> str:
    return status if status in COVERAGE_STATUSES else "not_assessed"


def _max_severity(a: str, b: str) -> str:
    return a if SEVERITY_RANK.get(a, 0) >= SEVERITY_RANK.get(b, 0) else b


def _max_confidence(a: str, b: str) -> str:
    rank = {"high": 3, "medium": 2, "low": 1}
    return a if rank.get(a, 0) >= rank.get(b, 0) else b


def _dedupe_findings(raw_findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    order: list[tuple[Any, ...]] = []
    for item in raw_findings:
        ev = item.get("evidence") or []
        primary = ev[0] if ev else {}
        anchor = tuple(sorted(item.get("cwe") or [])) or tuple(sorted(item.get("categories") or [])[:1])
        key = (
            str(primary.get("repo", "")),
            str(primary.get("file", "")),
            int(primary.get("line_start", 0) or 0),
            int(primary.get("line_end", 0) or 0),
            anchor,
        )
        if key not in merged:
            merged[key] = {
                **item,
                "@type": "srr:Finding",
                "categories": list(item.get("categories") or []),
                "endpoint_ids": list(item.get("endpoint_ids") or []),
                "evidence": [dict(e) for e in ev],
                "sources": [{"task_id": item["_task_id"], "local_id": item["local_id"]}],
            }
            order.append(key)
            continue
        cur = merged[key]
        cur["severity"] = _max_severity(cur.get("severity", "info"), item.get("severity", "info"))
        cur["confidence"] = _max_confidence(cur.get("confidence", "low"), item.get("confidence", "low"))
        cur["categories"] = sorted(set(cur["categories"]) | set(item.get("categories", [])), key=lambda c: ALL_CATEGORY_IDS.index(c) if c in ALL_CATEGORY_IDS else 99)
        cur["endpoint_ids"] = sorted(set(cur["endpoint_ids"]) | set(item.get("endpoint_ids", [])))
        cur["cwe"] = sorted(set(cur.get("cwe") or []) | set(item.get("cwe") or []))
        cur["preconditions"] = sorted(set(cur.get("preconditions") or []) | set(item.get("preconditions") or []))
        seen_ev = {(e.get("repo"), e.get("file"), e.get("line_start"), e.get("line_end"), e.get("quote")) for e in cur["evidence"]}
        for e in ev:
            k = (e.get("repo"), e.get("file"), e.get("line_start"), e.get("line_end"), e.get("quote"))
            if k not in seen_ev:
                cur["evidence"].append(dict(e))
                seen_ev.add(k)
        cur["sources"].append({"task_id": item["_task_id"], "local_id": item["local_id"]})
        # Prefer the richer recommendation; merge distinct steps while preserving order.
        old_rec = cur.get("recommendation") or {}
        new_rec = item.get("recommendation") or {}
        old_len = len(old_rec.get("summary", "")) + sum(len(s) for s in old_rec.get("steps", []))
        new_len = len(new_rec.get("summary", "")) + sum(len(s) for s in new_rec.get("steps", []))
        if new_len > old_len:
            cur["recommendation"] = new_rec
        if new_rec.get("code_example") and not (cur.get("recommendation") or {}).get("code_example"):
            cur["recommendation"]["code_example"] = new_rec["code_example"]
        cur["references"] = sorted(set(cur.get("references") or []) | set(item.get("references") or []))

    findings: list[dict[str, Any]] = []
    for key in order:
        f = merged[key]
        findings.append(f)
    findings.sort(
        key=lambda f: (
            -SEVERITY_RANK.get(f.get("severity", "info"), 0),
            (f.get("evidence") or [{}])[0].get("repo", ""),
            (f.get("evidence") or [{}])[0].get("file", ""),
            (f.get("evidence") or [{}])[0].get("line_start", 0),
            f.get("title", ""),
        )
    )
    for idx, f in enumerate(findings, start=1):
        f["id"] = f"SR-{idx:03d}"
        fingerprint_src = json.dumps(
            {
                "title": f.get("title"),
                "evidence": [
                    (e.get("repo"), e.get("file"), e.get("line_start"), e.get("line_end"))
                    for e in f.get("evidence", [])
                ],
                "categories": f.get("categories"),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        f["fingerprint"] = "sha256:" + sha256_text(fingerprint_src)[:16]
    return findings


def build_report(
    cfg: ReviewConfig,
    plan: dict[str, Any],
    api_data: dict[str, Any],
    manifest: dict[str, Any],
    catalog: dict[str, Any] | None = None,
    scope_assessment: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    catalog = catalog if catalog is not None else _load_catalog(cfg.root)
    ep_map = {e["id"]: e for e in api_data.get("endpoints", [])}
    task_by_id = {t["task_id"]: t for t in plan.get("tasks", [])}

    endpoint_assessments: dict[str, dict[str, Any]] = {}
    raw_findings: list[dict[str, Any]] = []
    result_limitations: list[str] = []
    task_states: list[dict[str, Any]] = []
    files_by_task: dict[str, list[dict[str, str]]] = {}

    for task in plan.get("tasks", []):
        entry = {
            "task_id": task["task_id"],
            "repo": task["repo"],
            "endpoint_ids": task["endpoint_ids"],
            "state": task["state"],
            "attempts": task.get("attempts", 0),
            "result_path": task.get("result_path"),
            "validation_valid": bool((task.get("validation") or {}).get("valid")),
        }
        task_states.append(entry)
        if task["state"] != "done":
            continue
        rp = cfg.root / task["result_path"]
        try:
            data = read_json(rp)
        except ReviewError:
            continue
        for a in data.get("scope", {}).get("assessments", []):
            eid = a["endpoint_id"]
            enriched = {
                "@type": "srr:EndpointAssessment",
                **a,
                "task_id": task["task_id"],
                "files_examined": [
                    {"repo": a.get("repo", task["repo"]), **fe} for fe in a.get("files_examined", [])
                ],
            }
            endpoint_assessments[eid] = enriched
        for f in data.get("findings", []):
            raw_findings.append({**f, "_task_id": task["task_id"]})
        for lim in data.get("scope", {}).get("limitations", []):
            result_limitations.append(f"{task['task_id']} ({task['repo']}): {lim}" if task else lim)

    # Synthetic assessments for endpoints without a valid completed task.
    not_reviewed_defaults = {
        "review_status": "not_reviewed",
        "entry": {"file": "UNKNOWN"},
        "summary": "Not reviewed: no validated task result was available.",
        "files_examined": [],
        "authorization": {
            dim: {"status": "not_assessed", "reason": "No valid review result available"}
            for dim in AUTH_DIMENSIONS
        },
        "owasp_api": {cid: "not_assessed" for cid in API_CATEGORY_IDS},
        "owasp_web": {cid: "not_assessed" for cid in WEB_CATEGORY_IDS},
        "coverage_notes": ["No valid review result available"],
    }
    ordered_assessments: list[dict[str, Any]] = []
    for ep in api_data.get("endpoints", []):
        eid = ep["id"]
        if eid in endpoint_assessments:
            ordered_assessments.append(endpoint_assessments[eid])
        else:
            base = {
                "@type": "srr:EndpointAssessment",
                "endpoint_id": eid,
                "repo": ep["repo"],
                "method": ep["method"],
                "path": ep["path"],
                "task_id": None,
                **not_reviewed_defaults,
                "entry": {"file": ep.get("file") or "UNKNOWN", **({"line": ep["line"]} if ep.get("line") else {})},
            }
            ordered_assessments.append(base)

    findings = _dedupe_findings(raw_findings)

    # ---- Authorization protection evidence -----------------------------------
    authorization_evidence: list[dict[str, Any]] = []
    auth_evidence_missing: list[tuple[str, str]] = []
    for a in ordered_assessments:
        dims_out: dict[str, Any] = {}
        auth_map = a.get("authorization") if isinstance(a.get("authorization"), dict) else {}
        for dim in AUTH_DIMENSIONS:
            d = auth_map.get(dim) if isinstance(auth_map.get(dim), dict) else {}
            st = str(d.get("status", "not_assessed"))
            evs = d.get("evidence") if isinstance(d.get("evidence"), list) else []
            dims_out[dim] = {"status": st, "reason": str(d.get("reason", "")), "evidence": evs}
            if st == "pass" and not evs:
                auth_evidence_missing.append((a["endpoint_id"], dim))
        authorization_evidence.append(
            {
                "endpoint_id": a["endpoint_id"],
                "repo": a["repo"],
                "method": a["method"],
                "path": a["path"],
                "dimensions": dims_out,
            }
        )

    # ---- Coverage aggregation ------------------------------------------------
    def zero_counts() -> dict[str, int]:
        return {s: 0 for s in COVERAGE_STATUSES}

    def zero_auth_counts() -> dict[str, int]:
        return {s: 0 for s in AUTH_STATUSES}

    auth_counts = {dim: zero_auth_counts() for dim in AUTH_DIMENSIONS}
    api_counts = {cid: zero_counts() for cid in API_CATEGORY_IDS}
    web_counts = {cid: zero_counts() for cid in WEB_CATEGORY_IDS}
    endpoint_coverage_rows: list[dict[str, Any]] = []

    for a in ordered_assessments:
        auth_row: dict[str, str] = {}
        for dim in AUTH_DIMENSIONS:
            st = str((a.get("authorization") or {}).get(dim, {}).get("status", "not_assessed"))
            if st not in auth_counts[dim]:
                st = "not_assessed"
            auth_counts[dim][st] += 1
            auth_row[dim] = st
        api_row: dict[str, str] = {}
        for cid in API_CATEGORY_IDS:
            st = _status_bucket(str((a.get("owasp_api") or {}).get(cid, "not_assessed")))
            api_counts[cid][st] += 1
            api_row[cid] = st
        web_row: dict[str, str] = {}
        for cid in WEB_CATEGORY_IDS:
            st = _status_bucket(str((a.get("owasp_web") or {}).get(cid, "not_assessed")))
            web_counts[cid][st] += 1
            web_row[cid] = st
        endpoint_coverage_rows.append(
            {
                "endpoint_id": a["endpoint_id"],
                "repo": a["repo"],
                "method": a["method"],
                "path": a["path"],
                "review_status": a["review_status"],
                "task_id": a.get("task_id"),
                "authorization": auth_row,
                "owasp_api": api_row,
                "owasp_web": web_row,
            }
        )

    def summarize_counts(counts: dict[str, int]) -> dict[str, Any]:
        total = sum(counts.values())
        applicable = total - counts["not_applicable"]
        checked = counts["checked_no_issue"] + counts["issue_found"]
        return {
            **counts,
            "total": total,
            "applicable": applicable,
            "checked": checked,
            "coverage_percent": round(100.0 * checked / applicable, 1) if applicable else 100.0,
        }

    api_categories: dict[str, Any] = {}
    for cid in API_CATEGORY_IDS:
        s = summarize_counts(api_counts[cid])
        info = catalog.get("taxonomies", {}).get("owasp_api_2023", {}).get("categories", {}).get(cid, {})
        api_categories[cid] = {
            "name": info.get("name", CATEGORY_NAMES.get(cid, cid)),
            **s,
        }
    web_categories: dict[str, Any] = {}
    for cid in WEB_CATEGORY_IDS:
        s = summarize_counts(web_counts[cid])
        info = catalog.get("taxonomies", {}).get("owasp_top10_2025", {}).get("categories", {}).get(cid, {})
        web_categories[cid] = {
            "name": info.get("name", CATEGORY_NAMES.get(cid, cid)),
            **s,
        }

    def combine_summaries(cat_map: dict[str, Any]) -> dict[str, Any]:
        totals = zero_counts()
        for c in cat_map.values():
            for st in COVERAGE_STATUSES:
                totals[st] += int(c.get(st, 0))
        return summarize_counts(totals)

    api_totals = combine_summaries(api_categories)
    web_totals = combine_summaries(web_categories)
    owasp_totals = summarize_counts({st: api_totals[st] + web_totals[st] for st in COVERAGE_STATUSES})

    def auth_summary(dim: str) -> dict[str, Any]:
        counts = auth_counts[dim]
        total = sum(counts.values())
        decided = counts["pass"] + counts["fail"]
        applicable = total - counts["not_applicable"]
        return {
            **counts,
            "total": total,
            "applicable": applicable,
            "decided": decided,
            "decided_percent": round(100.0 * decided / applicable, 1) if applicable else 100.0,
        }

    auth_by_dim = {dim: auth_summary(dim) for dim in AUTH_DIMENSIONS}
    auth_totals_raw = {st: sum(auth_counts[d][st] for d in AUTH_DIMENSIONS) for st in auth_counts["authentication"]}
    auth_total = {
        **auth_totals_raw,
        "total": sum(auth_totals_raw.values()),
        "applicable": sum(auth_totals_raw.values()) - auth_totals_raw["not_applicable"],
        "decided": auth_totals_raw["pass"] + auth_totals_raw["fail"],
    }
    auth_total["decided_percent"] = (
        round(100.0 * auth_total["decided"] / auth_total["applicable"], 1) if auth_total["applicable"] else 100.0
    )

    # ---- Limitations ---------------------------------------------------------
    limitations: list[str] = []
    for item in result_limitations:
        if item and item not in limitations:
            limitations.append(item)
    if scope_assessment:
        for item in list(scope_assessment.get("limitations") or []) + list(scope_assessment.get("coverage_notes") or []):
            if item and item not in limitations:
                limitations.append(item)
    failed_tasks = [t["task_id"] for t in task_states if t["state"] in ("failed", "needs_fix")]
    unfinished_tasks = [t["task_id"] for t in task_states if t["state"] not in ("done", "failed", "needs_fix")]
    if failed_tasks:
        limitations.append("The following tasks failed validation and were marked failed/needs_fix: " + ", ".join(failed_tasks))
    if unfinished_tasks:
        limitations.append("The following tasks are not complete: " + ", ".join(unfinished_tasks))
    static_note = "This is a static code review: the application was not executed, and no dynamic testing or runtime verification was performed; conclusions are bounded by the code read and its code evidence."
    if static_note not in limitations:
        limitations.append(static_note)

    # ---- Summary / quality gates --------------------------------------------
    sev_counts = {s: 0 for s in SEVERITIES}
    for f in findings:
        sev_counts[f.get("severity", "info")] = sev_counts.get(f.get("severity", "info"), 0) + 1
    total_eps = len(ordered_assessments)
    reviewed_n = sum(1 for a in ordered_assessments if a["review_status"] == "reviewed")
    partial_n = sum(1 for a in ordered_assessments if a["review_status"] == "partial")
    notreviewed_n = sum(1 for a in ordered_assessments if a["review_status"] == "not_reviewed")
    tasks_total = len(task_states)
    tasks_done = sum(1 for t in task_states if t["state"] == "done")
    tasks_failed = sum(1 for t in task_states if t["state"] == "failed")
    tasks_open = tasks_total - tasks_done - tasks_failed

    gates: list[dict[str, Any]] = []

    def gate(gid: str, ok: bool, message: str, warn_only: bool = False) -> None:
        gates.append({"id": gid, "status": "pass" if ok else ("warn" if warn_only else "fail"), "message": message})

    gate(
        "scope_assessed",
        bool(scope_assessment) and scope_assessment.get("endpoints_in_scope") == len(api_data.get("endpoints", [])),
        "API scope reviewed by api-scope-analyst" if scope_assessment else "Scope assessment missing; the scope may not have been reviewed",
        warn_only=True,
    )
    gate(
        "all_tasks_valid",
        tasks_total > 0 and tasks_done == tasks_total,
        f"Valid tasks {tasks_done}/{tasks_total} (failed {tasks_failed}, open {tasks_open})",
    )
    gate(
        "all_endpoints_reviewed",
        total_eps > 0 and (reviewed_n + partial_n) == total_eps and notreviewed_n == 0,
        f"Endpoints reviewed/partially reviewed {reviewed_n + partial_n}/{total_eps}; fully reviewed {reviewed_n}, not reviewed {notreviewed_n}",
    )
    gate(
        "owasp_coverage",
        owasp_totals["coverage_percent"] >= 100.0 and owasp_totals["needs_context"] == 0 and owasp_totals["not_assessed"] == 0,
        f"OWASP 20-category coverage {owasp_totals['coverage_percent']}%: checked={owasp_totals['checked']}, needs_context={owasp_totals['needs_context']}, not_assessed={owasp_totals['not_assessed']}, not_applicable={owasp_totals['not_applicable']}",
    )
    auth_pass_with_evidence = auth_total["pass"] - len(auth_evidence_missing)
    gate(
        "authorization_decided",
        auth_total["decided_percent"] >= 100.0 and not auth_evidence_missing,
        f"Authorization dimensions decided {auth_total['decided_percent']}%: pass={auth_total['pass']} (with code evidence {auth_pass_with_evidence}), "
        f"fail={auth_total['fail']}, not_assessed={auth_total['not_assessed']}, pass missing evidence={len(auth_evidence_missing)}",
    )

    gate_passed = all(g["status"] == "pass" for g in gates)
    core_complete = tasks_total > 0 and tasks_done == tasks_total and total_eps > 0 and (reviewed_n + partial_n) == total_eps
    if core_complete and gate_passed:
        overall_status = "complete"
    elif core_complete:
        overall_status = "complete_with_limitations"
    else:
        overall_status = "incomplete"

    # ---- Report object -------------------------------------------------------
    context = _load_context(cfg.root)
    report: dict[str, Any] = {
        "@context": context,
        "@type": "srr:ReviewReport",
        "schema_version": SCHEMA_VERSION,
        "ontology_version": ONTOLOGY_VERSION,
        "run_id": plan["run_id"],
        "generated_at": utc_now(),
        "workspace": {"root": ".", "output_dir": cfg.output_rel},
        "repositories": manifest.get("repos", []),
        "scope": {
            "api_list_source": api_data.get("source"),
            "api_list_file": api_data.get("source_file"),
            "api_list_description": api_list_source_for_display(api_data),
            "total_endpoints": total_eps,
            "endpoints_by_repo": repo_endpoint_counts(api_data),
            "scope_assessment": scope_assessment,
        },
        "summary": {
            "status": overall_status,
            "endpoints_total": total_eps,
            "endpoints_reviewed": reviewed_n,
            "endpoints_partial": partial_n,
            "endpoints_not_reviewed": notreviewed_n,
            "findings_total": len(findings),
            "findings_by_severity": sev_counts,
            "tasks_total": tasks_total,
            "tasks_done": tasks_done,
            "tasks_failed": tasks_failed,
            "tasks_open": tasks_open,
            "owasp_coverage_percent": owasp_totals["coverage_percent"],
            "authorization_decided_percent": auth_total["decided_percent"],
            "authorization_pass_total": auth_total["pass"],
            "authorization_pass_with_evidence": auth_pass_with_evidence,
        },
        "review": {
            "tasks": task_states,
            "endpoints": ordered_assessments,
        },
        "coverage": {
            "overall": {
                "owasp": owasp_totals,
                "api": api_totals,
                "web": web_totals,
                "authorization": auth_total,
            },
            "authorization": {
                "dimensions": auth_by_dim,
                "by_endpoint": [
                    {
                        "endpoint_id": r["endpoint_id"],
                        "repo": r["repo"],
                        "method": r["method"],
                        "path": r["path"],
                        **r["authorization"],
                    }
                    for r in endpoint_coverage_rows
                ],
            },
            "owasp": {
                "api": {
                    "taxonomy": "owasp_api_2023",
                    "title": "OWASP API Security Top 10 2023",
                    "categories": api_categories,
                    "totals": api_totals,
                    "order": API_CATEGORY_IDS,
                },
                "web": {
                    "taxonomy": "owasp_top10_2025",
                    "title": "OWASP Top 10 2025",
                    "categories": web_categories,
                    "totals": web_totals,
                    "order": WEB_CATEGORY_IDS,
                },
                "by_endpoint": endpoint_coverage_rows,
            },
        },
        "findings": findings,
        "authorization_evidence": authorization_evidence,
        "limitations": limitations,
        "quality_gates": gates,
        "artifacts": {
            "report_json": f"{cfg.output_rel}/out/{OUT_JSON}",
            "report_md": f"{cfg.output_rel}/out/{OUT_MD}",
            "report_html": f"{cfg.output_rel}/out/{OUT_HTML}",
            "findings_csv": f"{cfg.output_rel}/out/{OUT_FINDINGS_CSV}",
            "coverage_csv": f"{cfg.output_rel}/out/{OUT_COVERAGE_CSV}",
        },
    }
    return report, endpoint_coverage_rows


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    cov = report["coverage"]
    scope = report["scope"]
    lines: list[str] = []
    lines.append(f"# API Security Code Review Report · {report['run_id']}")
    lines.append("")
    lines.append(
        f"> Static, endpoint-centric security review driven by the `srr` ontology v{report['ontology_version']}."
        f" Generated at: `{report['generated_at']}`."
    )
    lines.append("")
    status_label = {
        "complete": "Complete",
        "complete_with_limitations": "Complete (with limitations)",
        "incomplete": "Incomplete",
    }.get(s["status"], s["status"])
    lines.append(f"**Overall status: {status_label}** (`{s['status']}`)")
    lines.append("")
    lines.append("## 1. Executive Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| Repositories | {len(report.get('repositories', []))} |")
    lines.append(f"| Total endpoints | {s['endpoints_total']} |")
    lines.append(f"| Reviewed / partial / not reviewed | {s['endpoints_reviewed']} / {s['endpoints_partial']} / {s['endpoints_not_reviewed']} |")
    lines.append(f"| Tasks completed | {s['tasks_done']} / {s['tasks_total']} (failed {s['tasks_failed']}, open {s['tasks_open']}) |")
    lines.append(
        f"| Total findings | **{s['findings_total']}** (critical {s['findings_by_severity']['critical']} · high {s['findings_by_severity']['high']} · medium {s['findings_by_severity']['medium']} · low {s['findings_by_severity']['low']} · info {s['findings_by_severity']['info']}) |"
    )
    lines.append(f"| OWASP 20-category coverage | {s['owasp_coverage_percent']}% |")
    lines.append(f"| Authorization dimensions decided | {s['authorization_decided_percent']}% |")
    lines.append(
        f"| Authorization passes with code evidence | {s.get('authorization_pass_with_evidence', 0)} / {s.get('authorization_pass_total', 0)} |"
    )
    lines.append(f"| API list source | {scope['api_list_description']} |")
    lines.append("")
    lines.append("### Quality Gates")
    lines.append("")
    lines.append("| Gate | Status | Message |")
    lines.append("|---|---|---|")
    for g in report["quality_gates"]:
        icon = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}.get(g["status"], g["status"])
        lines.append(f"| `{g['id']}` | **{icon}** | {g['message']} |")
    lines.append("")

    lines.append("## 2. What Was Reviewed (Scope and Targets)")
    lines.append("")
    lines.append("### 2.1 Repositories")
    lines.append("")
    lines.append("| Repository | Workspace path | Branch | Commit | Endpoints |")
    lines.append("|---|---|---|---|---|")
    for r in report.get("repositories", []):
        lines.append(
            f"| `{r.get('name', '')}` | `{r.get('path', '')}` | {r.get('branch', '') or '—'} | `{str(r.get('commit', '') or '')[:12] or '—'}` | {scope['endpoints_by_repo'].get(r.get('name', ''), 0)} |"
        )
    lines.append("")
    lines.append(f"API list: {scope['api_list_description']}, **{scope['total_endpoints']}** endpoints in total.")
    if scope.get("scope_assessment"):
        sa = scope["scope_assessment"]
        lines.append("")
        lines.append(
            f"Scope review: added {len(sa.get('changes', {}).get('added', []))}, removed {len(sa.get('changes', {}).get('removed', []))}, "
            f"corrected {len(sa.get('changes', {}).get('corrected', []))}, excluded {len(sa.get('excluded', []))}."
        )
        for note in sa.get("coverage_notes", []):
            lines.append(f"- {note}")
    lines.append("")
    lines.append("### 2.2 Review Tasks")
    lines.append("")
    lines.append("| Task | Repository | Endpoints | State | Attempts | Result |")
    lines.append("|---|---|---|---|---|---|")
    for t in report["review"]["tasks"]:
        lines.append(
            f"| `{t['task_id']}` | {t['repo']} | {len(t['endpoint_ids'])} | {t['state']} | {t['attempts']} | `{t['result_path']}` |"
        )
    lines.append("")
    lines.append("### 2.3 What Was Reviewed: Per-Endpoint Records")
    lines.append("")
    for a in report["review"]["endpoints"]:
        lines.append(f"#### `{a['method']} {a['path']}` · {a['repo']}")
        lines.append("")
        lines.append(
            f"- **Endpoint ID**: `{a['endpoint_id']}` · **Review status**: `{a['review_status']}` · **Task**: `{a.get('task_id') or '—'}`"
        )
        entry = a.get("entry") or {}
        entry_loc = entry.get("file", "UNKNOWN") + (f":{entry['line']}" if entry.get("line") else "")
        lines.append(f"- **Entry point**: `{a['repo']}/{entry_loc}`{(' · `' + entry['symbol'] + '`') if entry.get('symbol') else ''}")
        lines.append(f"- **Summary**: {a['summary']}")
        if a.get("files_examined"):
            fe_bits = []
            for fe in a["files_examined"]:
                loc = f"{fe.get('repo', a['repo'])}/{fe['path']}"
                if fe.get("lines"):
                    loc += f" ({fe['lines']})"
                fe_bits.append(f"`{loc}` — {fe.get('purpose', '')}")
            lines.append("- **Files examined**: " + "; ".join(fe_bits))
        auth_bits = []
        for dim in AUTH_DIMENSIONS:
            st = (a.get("authorization") or {}).get(dim, {}).get("status", "not_assessed")
            auth_bits.append(f"{AUTH_DIMENSION_LABELS[dim]}: `{st}`")
        lines.append("- **Authorization dimensions**: " + " · ".join(auth_bits))
        if a.get("coverage_notes"):
            lines.append("- **Coverage notes**: " + "; ".join(a["coverage_notes"]))
        lines.append("")

    lines.append("## 3. What Was Covered (Coverage)")
    lines.append("")
    lines.append("### 3.1 Overall")
    lines.append("")
    ow = cov["overall"]["owasp"]
    au = cov["overall"]["authorization"]
    lines.append(
        f"- **OWASP coverage**: applicable units {ow['applicable']}, checked / issue found {ow['checked']} ({ow['coverage_percent']}%), "
        f"`needs_context` {ow['needs_context']}，`not_assessed` {ow['not_assessed']}，`not_applicable` {ow['not_applicable']}。"
    )
    lines.append(
        f"- **Authorization coverage**: applicable units {au['applicable']}, decided {au['decided']} ({au['decided_percent']}%: pass {au['pass']}, fail {au['fail']}), "
        f"`not_assessed` {au['not_assessed']}，`not_applicable` {au['not_applicable']}。"
    )
    lines.append("")
    lines.append("### 3.2 OWASP API Security Top 10 2023")
    lines.append("")
    lines.append("| Category | Name | issue_found | checked_no_issue | needs_context | not_assessed | not_applicable | Coverage |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
    for cid in API_CATEGORY_IDS:
        c = cov["owasp"]["api"]["categories"][cid]
        lines.append(
            f"| `{cid}` | {c['name']} | {c['issue_found']} | {c['checked_no_issue']} | {c['needs_context']} | {c['not_assessed']} | {c['not_applicable']} | {c['coverage_percent']}% |"
        )
    lines.append("")
    lines.append("### 3.3 OWASP Top 10 2025")
    lines.append("")
    lines.append("| Category | Name | issue_found | checked_no_issue | needs_context | not_assessed | not_applicable | Coverage |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
    for cid in WEB_CATEGORY_IDS:
        c = cov["owasp"]["web"]["categories"][cid]
        lines.append(
            f"| `{cid}` | {c['name']} | {c['issue_found']} | {c['checked_no_issue']} | {c['needs_context']} | {c['not_assessed']} | {c['not_applicable']} | {c['coverage_percent']}% |"
        )
    lines.append("")
    lines.append("### 3.4 Authorization Dimensions")
    lines.append("")
    lines.append("| Dimension | pass | fail | not_assessed | not_applicable | Decided |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for dim in AUTH_DIMENSIONS:
        d = cov["authorization"]["dimensions"][dim]
        lines.append(
            f"| {AUTH_DIMENSION_LABELS[dim]} | {d['pass']} | {d['fail']} | {d['not_assessed']} | {d['not_applicable']} | {d['decided_percent']}% |"
        )
    lines.append("")
    lines.append("> Coverage definition: `applicable = total - not_applicable`; `checked = checked_no_issue + issue_found`. "
                 "`needs_context` and `not_assessed` count as uncovered; for authorization dimensions only pass/fail count as decided, and pass must include code evidence.")
    lines.append("")

    lines.append("## 4. Authorization Protections and Code Evidence")
    lines.append("")
    lines.append(
        "Authorization review requirements are written in the \"Project Authorization Notes (filled in by user)\" section of `.opencode/agents/endpoint-reviewer.md` and judged against repository code "
        "(no `authorization-rules.yaml`, no per-endpoint instructions). "
        "`pass` means protection is implemented in code and must cite repository, file, line numbers and verbatim evidence; `fail` means protection is missing and must be supported by a finding; "
        "`not_applicable` means the dimension does not apply."
    )
    lines.append("")
    for entry in report.get("authorization_evidence", []):
        lines.append(f"### `{entry['method']} {entry['path']}` · {entry['repo']}")
        lines.append("")
        lines.append("| Dimension | Status | Rationale | Code evidence |")
        lines.append("|---|---|---|---|")
        for dim in AUTH_DIMENSIONS:
            d = (entry.get("dimensions") or {}).get(dim, {})
            st = d.get("status", "not_assessed")
            reason = str(d.get("reason", "")).replace("|", "\\|").replace("\n", " ")
            evs = d.get("evidence") if isinstance(d.get("evidence"), list) else []
            if evs:
                ev_txt = "; ".join(
                    f"`{e.get('repo', '')}/{e.get('file', '')}:{e.get('line_start', '')}-{e.get('line_end', '')}` — "
                    + str(e.get("explanation", "")).replace("|", "\\|").replace("\n", " ")
                    for e in evs
                )
            else:
                ev_txt = "—"
            lines.append(f"| {AUTH_DIMENSION_LABELS[dim]} | `{st}` | {reason} | {ev_txt} |")
        lines.append("")
        for dim in AUTH_DIMENSIONS:
            d = (entry.get("dimensions") or {}).get(dim, {})
            if d.get("status") != "pass":
                continue
            for ev in d.get("evidence") or []:
                lines.append(
                    f"- **{AUTH_DIMENSION_LABELS[dim]} protection evidence** `{ev.get('repo', '')}/{ev.get('file', '')}:{ev.get('line_start', '')}-{ev.get('line_end', '')}`: {ev.get('explanation', '')}"
                )
                lines.append("")
                lines.append("```text")
                lines.append(str(ev.get("quote", "")))
                lines.append("```")
                lines.append("")

    lines.append("## 5. Findings")
    lines.append("")
    if not report["findings"]:
        lines.append("No reportable findings were identified. Interpret this conclusion together with the quality gates and limitations.")
        lines.append("")
    else:
        lines.append("| ID | Severity | Confidence | Title | Categories | Affected endpoints | Primary evidence |")
        lines.append("|---|---|---|---|---|---|---|")
        for f in report["findings"]:
            ev = (f.get("evidence") or [{}])[0]
            ev_loc = f"{ev.get('repo', '')}/{ev.get('file', '')}:{ev.get('line_start', '')}-{ev.get('line_end', '')}"
            lines.append(
                f"| `{f['id']}` | **{f['severity']}** | {f['confidence']} | {f['title']} | {', '.join(f['categories'])} | {', '.join(f['endpoint_ids'])} | `{ev_loc}` |"
            )
        lines.append("")
        for f in report["findings"]:
            lines.append(f"### {f['id']} · {f['title']}")
            lines.append("")
            lines.append(
                f"**Severity**: `{f['severity']}` · **Confidence**: `{f['confidence']}` · **Categories**: {', '.join('`' + c + '`' for c in f['categories'])}"
                + (f" · **CWE**: {', '.join(f['cwe'])}" if f.get("cwe") else "")
            )
            if len(f.get("sources", [])) > 1:
                lines.append(f" · **Merged from**: {', '.join(s['task_id'] + '/' + s['local_id'] for s in f['sources'])}")
            lines.append("")
            lines.append(f"**What the issue is**: {f['description']}")
            lines.append("")
            lines.append(f"**Impact**: {f['impact']}")
            lines.append("")
            if f.get("preconditions"):
                lines.append("**Preconditions**: " + "; ".join(f["preconditions"]))
                lines.append("")
            lines.append("**Vulnerable code**:")
            lines.append("")
            for ev in f["evidence"]:
                lines.append(
                    f"- `{ev['repo']}/{ev['file']}:{ev['line_start']}-{ev['line_end']}`"
                    + (f" · `{ev['symbol']}`" if ev.get("symbol") else "")
                    + f" — {ev['explanation']}"
                )
                lines.append("")
                lines.append("```text")
                lines.append(ev["quote"])
                lines.append("```")
                lines.append("")
            rec = f["recommendation"]
            lines.append("**Remediation**:")
            lines.append("")
            lines.append(rec["summary"])
            lines.append("")
            for i, step in enumerate(rec["steps"], start=1):
                lines.append(f"{i}. {step}")
            lines.append("")
            if rec.get("code_example"):
                lines.append("```text")
                lines.append(rec["code_example"])
                lines.append("```")
                lines.append("")
            lines.append(f"**Verification**: {rec['verification']}")
            lines.append("")
            if f.get("references"):
                lines.append("**References**: " + "; ".join(f["references"]))
                lines.append("")

    lines.append("## 6. Limitations and Gaps")
    lines.append("")
    for lim in report["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    lines.append("## 7. Artifacts")
    lines.append("")
    for name, path in report["artifacts"].items():
        lines.append(f"- `{name}`: `{path}`")
    lines.append("")
    return "\n".join(lines)


def render_findings_csv(report: dict[str, Any]) -> str:
    buf = io.StringIO()
    fields = [
        "id", "severity", "confidence", "title", "categories", "cwe",
        "endpoint_ids", "repo", "file", "line_start", "line_end",
        "description", "impact", "recommendation_summary",
        "recommendation_steps", "verification", "task_sources",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for f in report["findings"]:
        ev = (f.get("evidence") or [{}])[0]
        rec = f.get("recommendation") or {}
        writer.writerow(
            {
                "id": f["id"],
                "severity": f["severity"],
                "confidence": f["confidence"],
                "title": f["title"],
                "categories": ";".join(f["categories"]),
                "cwe": ";".join(f.get("cwe") or []),
                "endpoint_ids": ";".join(f["endpoint_ids"]),
                "repo": ev.get("repo", ""),
                "file": ev.get("file", ""),
                "line_start": ev.get("line_start", ""),
                "line_end": ev.get("line_end", ""),
                "description": f["description"],
                "impact": f.get("impact", ""),
                "recommendation_summary": rec.get("summary", ""),
                "recommendation_steps": " | ".join(rec.get("steps", [])),
                "verification": rec.get("verification", ""),
                "task_sources": ";".join(s["task_id"] + "/" + s["local_id"] for s in f.get("sources", [])),
            }
        )
    return buf.getvalue()


def render_coverage_csv(report: dict[str, Any], coverage_rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    fields = ["endpoint_id", "repo", "method", "path", "review_status", "task_id"] + AUTH_DIMENSIONS + API_CATEGORY_IDS + WEB_CATEGORY_IDS
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for row in coverage_rows:
        out = {
            "endpoint_id": row["endpoint_id"],
            "repo": row["repo"],
            "method": row["method"],
            "path": row["path"],
            "review_status": row["review_status"],
            "task_id": row.get("task_id") or "",
        }
        for dim in AUTH_DIMENSIONS:
            out[dim] = row["authorization"][dim]
        out.update(row["owasp_api"])
        out.update(row["owasp_web"])
        writer.writerow(out)
    return buf.getvalue()


def write_report(
    cfg: ReviewConfig,
    plan: dict[str, Any],
    api_data: dict[str, Any],
    manifest: dict[str, Any],
    catalog: dict[str, Any] | None = None,
    scope_assessment: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Path]]:
    report, rows = build_report(cfg, plan, api_data, manifest, catalog, scope_assessment)
    out_dir = cfg.output_dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": out_dir / OUT_JSON,
        "md": out_dir / OUT_MD,
        "html": out_dir / OUT_HTML,
        "findings_csv": out_dir / OUT_FINDINGS_CSV,
        "coverage_csv": out_dir / OUT_COVERAGE_CSV,
    }
    write_json(paths["json"], report)
    write_text(paths["md"], render_markdown(report))
    write_text(paths["findings_csv"], render_findings_csv(report))
    write_text(paths["coverage_csv"], render_coverage_csv(report, rows))
    # HTML is optional if its module is unavailable, but ships with this project.
    try:
        from .html_report import render_html

        write_text(paths["html"], render_html(report, rows))
    except Exception as exc:  # pragma: no cover - defensive
        write_text(paths["html"], f"<html><body><h1>Failed to generate report HTML</h1><pre>{exc}</pre><p>See report.md.</p></body></html>")
    return report, paths

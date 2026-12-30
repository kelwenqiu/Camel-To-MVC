#!/usr/bin/env python3
"""fixreviewctl — standalone fix-review control plane (not part of the review flow).

Verifies an issue list in which the user (or the fixing workflow) marks each issue as
`fixed` or `invalid` (with a reason), re-checks every issue against the current code, and
produces a fresh verification report. State lives in `.security-fix-review/state.json`;
the report is written to `.security-fix-review/out/report.json` and `report.md`.

Claimed statuses and allowed verdicts:
  fixed   -> verified_fixed | partially_fixed | not_fixed
  invalid -> invalid_confirmed | invalid_rejected
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# Allow running as `python3 scripts/fixreviewctl.py` from any working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from security_review.util import (  # noqa: E402
    ReviewError,
    display_path,
    read_json,
    read_yaml,
    utc_now,
    write_json,
    write_text,
)

STATE_DIR = ".security-fix-review"
STATE_FILE = "state.json"
OUT_JSON = "report.json"
OUT_MD = "report.md"
STATE_SCHEMA_VERSION = "1.0"
ISSUE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")

CLAIMED_ALIASES = {
    "fixed": "fixed",
    "fix": "fixed",
    "resolved": "fixed",
    "invalid": "invalid",
    "false_positive": "invalid",
    "false-positive": "invalid",
    "not_valid": "invalid",
    "not_an_issue": "invalid",
}
VERDICTS_BY_CLAIM = {
    "fixed": ("verified_fixed", "partially_fixed", "not_fixed"),
    "invalid": ("invalid_confirmed", "invalid_rejected"),
}
ALL_VERDICTS = tuple(v for values in VERDICTS_BY_CLAIM.values() for v in values)


def state_path(root: Path) -> Path:
    return root / STATE_DIR / STATE_FILE


def report_paths(root: Path) -> tuple[Path, Path]:
    out = root / STATE_DIR / "out"
    return out / OUT_JSON, out / OUT_MD


def default_report_path(root: Path) -> Path:
    """Locate the aggregated review report: <output.dir>/out/report.json from config.yaml."""
    rel = ".security-review/out/report.json"
    cfg_path = root / "security-review" / "config.yaml"
    if cfg_path.exists():
        try:
            raw = read_yaml(cfg_path) or {}
            out = raw.get("output") if isinstance(raw, dict) else None
            if isinstance(out, dict) and out.get("dir"):
                rel = f"{str(out['dir']).rstrip('/')}/out/report.json"
        except ReviewError:
            pass
    return (root / rel).resolve()


def _has_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def _render(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)


def _counts(state: dict[str, Any]) -> dict[str, int]:
    counts = {
        "pending": 0,
        "reviewed": 0,
        "claimed_fixed": 0,
        "claimed_invalid": 0,
        "verified_fixed": 0,
        "partially_fixed": 0,
        "not_fixed": 0,
        "invalid_confirmed": 0,
        "invalid_rejected": 0,
    }
    for issue in state.get("issues", []):
        counts["reviewed" if issue.get("review_status") == "reviewed" else "pending"] += 1
        claimed = issue.get("claimed_status")
        if claimed == "fixed":
            counts["claimed_fixed"] += 1
        elif claimed == "invalid":
            counts["claimed_invalid"] += 1
        verdict = issue.get("verdict")
        if verdict in counts:
            counts[verdict] += 1
    return counts


def _find_issue(state: dict[str, Any], issue_id: str) -> dict[str, Any]:
    for issue in state["issues"]:
        if issue["id"] == issue_id:
            return issue
    raise ReviewError(f"issue {issue_id!r} is not in the fix-review queue")


def _load_state(root: Path) -> tuple[dict[str, Any], Path]:
    path = state_path(root)
    if not path.exists():
        raise ReviewError("no fix-review state found; run `fixreviewctl.py init --list PATH` first")
    state = read_json(path)
    if not isinstance(state, dict) or not isinstance(state.get("issues"), list):
        raise ReviewError(f"corrupt fix-review state: {display_path(path, root)}")
    return state, path


def _save_state(root: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = utc_now()
    write_json(state_path(root), state)


def _load_data(path: Path) -> Any:
    if not path.exists():
        raise ReviewError(f"input file does not exist: {path}")
    suffix = path.suffix.lower()
    if suffix == ".json":
        return read_json(path)
    if suffix in (".yaml", ".yml"):
        return read_yaml(path)
    raise ReviewError(f"unsupported input format: {path.suffix or '(no extension)'} (supports .yaml/.yml/.json)")


# --------------------------------------------------------------------------- enrichment


def _load_report_findings(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = _load_data(path)
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        return []
    return [item for item in data["findings"] if isinstance(item, dict)]


def _match_finding(findings: list[dict[str, Any]], issue_id: str) -> dict[str, Any] | None:
    for finding in findings:
        if str(finding.get("id") or "").strip() == issue_id:
            return finding
    by_local = [f for f in findings if str(f.get("local_id") or "").strip() == issue_id]
    if len(by_local) == 1:
        return by_local[0]
    if len(by_local) > 1:
        ids = ", ".join(str(f.get("id") or "?") for f in by_local)
        raise ReviewError(
            f"issue id {issue_id!r} is ambiguous in the report (matches {ids}); "
            "use the unique report id (e.g. SR-001) or provide the issue detail inline"
        )
    return None


def _load_fix_state_issues(root: Path) -> list[dict[str, Any]]:
    path = root / ".security-fix" / "state.json"
    if not path.exists():
        return []
    try:
        data = read_json(path)
    except ReviewError:
        return []
    issues = data.get("issues") if isinstance(data, dict) else None
    return [item for item in issues if isinstance(item, dict)] if isinstance(issues, list) else []


def _enrich(issue_id: str, findings: list[dict[str, Any]], fix_issues: list[dict[str, Any]]) -> dict[str, Any]:
    finding = _match_finding(findings, issue_id)
    if finding:
        return finding
    for item in fix_issues:
        if str(item.get("id") or "").strip() == issue_id:
            return item
    return {}


# --------------------------------------------------------------------------- init


def _normalize_claimed(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value not in CLAIMED_ALIASES:
        raise ReviewError(f"invalid status {raw!r}; use 'fixed' or 'invalid'")
    return CLAIMED_ALIASES[value]


def _normalize_issue(
    raw: Any,
    index: int,
    findings: list[dict[str, Any]],
    fix_issues: list[dict[str, Any]],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ReviewError(f"issue #{index} must be an object")
    issue_id = str(raw.get("id") or raw.get("local_id") or "").strip()
    if not issue_id:
        raise ReviewError(f"issue #{index} is missing id")
    if not ISSUE_ID_RE.match(issue_id):
        raise ReviewError(
            f"issue #{index} has invalid id {issue_id!r} (use letters, digits, '.', '_', ':', '-')"
        )

    claimed = _normalize_claimed(raw.get("status") or raw.get("claim") or raw.get("result"))
    reason_raw = raw.get("reason") if _has_value(raw.get("reason")) else raw.get("invalid_reason")
    if reason_raw is None:
        reason_raw = raw.get("note") or raw.get("comment")
    reason = str(reason_raw).strip() if reason_raw is not None else ""
    if claimed == "invalid" and not reason:
        raise ReviewError(f"issue {issue_id} is marked invalid but has no reason")

    source = _enrich(issue_id, findings, fix_issues)
    detail = raw.get("description") if _has_value(raw.get("description")) else raw.get("detail")
    if not _has_value(detail):
        detail = source.get("description") if _has_value(source.get("description")) else source.get("detail")
    if not _has_value(detail):
        raise ReviewError(
            f"issue {issue_id} is missing detail (description/detail) and was not found in the source report "
            "or .security-fix/state.json; add its detail inline or pass --report"
        )

    title = str(raw.get("title") or source.get("title") or issue_id).strip()
    record: dict[str, Any] = {
        "id": issue_id,
        "report_id": str(source.get("id") or "").strip() or None,
        "title": title,
        "severity": str(raw.get("severity") or source.get("severity") or "unknown").strip(),
        "description": detail.strip() if isinstance(detail, str) else detail,
        "claimed_status": claimed,
        "reason": reason or None,
        "review_status": "pending",
        "verdict": None,
        "summary": None,
        "review_evidence": [],
        "files": [],
        "verification": None,
        "reviewed_at": None,
    }
    for key in ("impact", "categories", "cwe", "endpoint_ids", "evidence", "remediation", "recommendation", "repo", "file", "line"):
        value = raw.get(key) if _has_value(raw.get(key)) else source.get(key)
        if _has_value(value):
            record[key] = value
    if not record.get("remediation") and record.get("recommendation"):
        record["remediation"] = record["recommendation"]
    return record


def cmd_init(args: argparse.Namespace, root: Path) -> int:
    path = state_path(root)
    if path.exists() and not args.reset:
        raise ReviewError(
            f"fix-review state already exists at {display_path(path, root)}; use `--reset` to replace it"
        )
    list_path = Path(args.list)
    if not list_path.is_absolute():
        list_path = (root / list_path).resolve()
    data = _load_data(list_path)
    if isinstance(data, dict):
        if not isinstance(data.get("issues"), list):
            raise ReviewError("fix-review list object must contain an issues array")
        raw_issues = data["issues"]
    elif isinstance(data, list):
        raw_issues = data
    else:
        raise ReviewError("fix-review list must be a list or an object with an issues array")

    report_path: Path | None = None
    raw_report = args.report or ""
    if raw_report:
        report_path = Path(raw_report)
        if not report_path.is_absolute():
            report_path = (root / report_path).resolve()
    else:
        candidate = default_report_path(root)
        if candidate.exists():
            report_path = candidate
    if report_path is not None and not report_path.exists():
        raise ReviewError(f"source report does not exist: {display_path(report_path, root)}")
    findings = _load_report_findings(report_path) if report_path else []
    fix_issues = _load_fix_state_issues(root)

    issues: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_issues, start=1):
        issue = _normalize_issue(raw, index, findings, fix_issues)
        if issue["id"] in seen:
            raise ReviewError(f"duplicate issue id in input: {issue['id']}")
        seen.add(issue["id"])
        issues.append(issue)
    if not issues:
        raise ReviewError("no issues in the fix-review list")

    now = utc_now()
    state = {
        "schema_version": STATE_SCHEMA_VERSION,
        "created_at": now,
        "updated_at": now,
        "source": display_path(list_path, root) if list_path.is_relative_to(root) else str(list_path),
        "source_report": (
            display_path(report_path, root) if report_path and report_path.is_relative_to(root) else (str(report_path) if report_path else None)
        ),
        "issues": issues,
    }
    _save_state(root, state)
    if args.json:
        print(json.dumps(state, ensure_ascii=False, indent=2))
    else:
        print(f"FIX-REVIEW QUEUE INITIALIZED: {len(issues)} issue(s) from {state['source']}")
        print(f"source report: {state['source_report'] or '-'}")
        for issue in issues:
            print(f"- {issue['id']} | claimed={issue['claimed_status']} | severity={issue['severity']} | {issue['title']}")
        print("Run `next` to get the first issue to re-check.")
    return 0


# --------------------------------------------------------------------------- status / next


def cmd_status(args: argparse.Namespace, root: Path) -> int:
    state, path = _load_state(root)
    counts = _counts(state)
    if args.json:
        print(
            json.dumps(
                {"state_file": display_path(path, root), "counts": counts, "state": state},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    print(f"state: {display_path(path, root)} | source: {state.get('source')} | report: {state.get('source_report') or '-'}")
    print(" ".join(f"{k}={v}" for k, v in counts.items()))
    for issue in state["issues"]:
        verdict = issue.get("verdict") or "-"
        print(
            f"- [{issue['review_status']}] {issue['id']} | claimed={issue['claimed_status']} | "
            f"verdict={verdict} | {issue['title']}"
        )
    return 0


def _emit_issue(issue: dict[str, Any], args: argparse.Namespace) -> None:
    if args.json:
        print(json.dumps({"issue": issue}, ensure_ascii=False, indent=2))
        return
    print(f"ISSUE {issue['id']} [{issue['review_status']}] | claimed={issue['claimed_status']} | severity={issue['severity']}")
    print(f"title: {issue['title']}")
    print(f"detail: {_render(issue['description'])}")
    if issue.get("reason"):
        label = "claim reason" if issue["claimed_status"] == "invalid" else "claim note"
        print(f"{label}: {issue['reason']}")
    if issue.get("impact"):
        print(f"impact: {_render(issue['impact'])}")
    if issue.get("evidence"):
        print("original evidence:")
        print(_render(issue["evidence"]))
    if issue.get("remediation") or issue.get("recommendation"):
        print("remediation:")
        print(_render(issue.get("remediation") or issue.get("recommendation")))
    allowed = " | ".join(VERDICTS_BY_CLAIM[issue["claimed_status"]])
    print(f"allowed verdicts: {allowed}")


def cmd_next(args: argparse.Namespace, root: Path) -> int:
    state, _ = _load_state(root)
    for issue in state["issues"]:
        if issue["review_status"] == "pending":
            _emit_issue(issue, args)
            return 0
    if args.json:
        print(json.dumps({"issue": None, "done": True, "counts": _counts(state)}, ensure_ascii=False, indent=2))
    else:
        print("ALL ISSUES REVIEWED | " + " ".join(f"{k}={v}" for k, v in _counts(state).items()))
    return 0


# --------------------------------------------------------------------------- record


def _load_evidence(value: str | None, root: Path) -> list[dict[str, Any]]:
    if not value:
        raise ReviewError("--evidence FILE or --evidence-json JSON is required (at least one code citation)")
    if value.lstrip().startswith(("[", "{")):
        try:
            data = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ReviewError(f"--evidence-json is not valid JSON: {exc.msg}") from exc
    else:
        path = Path(value)
        if not path.is_absolute():
            path = (root / path).resolve()
        data = _load_data(path)
    if isinstance(data, dict):
        data = data.get("evidence")
    if not isinstance(data, list) or not data:
        raise ReviewError("evidence must be a non-empty list of {repo, file, line_start, line_end, quote} items")
    items: list[dict[str, Any]] = []
    for index, raw in enumerate(data, start=1):
        if not isinstance(raw, dict):
            raise ReviewError(f"evidence item #{index} must be an object")
        try:
            start = int(raw.get("line_start", 0))
            end = int(raw.get("line_end", 0))
        except (TypeError, ValueError) as exc:
            raise ReviewError(f"evidence item #{index} has non-integer line numbers") from exc
        item = {
            "repo": str(raw.get("repo", "")).strip(),
            "file": str(raw.get("file", "")).strip(),
            "line_start": start,
            "line_end": end,
            "quote": str(raw.get("quote", "")),
        }
        if raw.get("explanation"):
            item["explanation"] = str(raw["explanation"])
        if not item["repo"] or not item["file"] or not item["quote"].strip():
            raise ReviewError(f"evidence item #{index} must include repo, file and quote")
        items.append(item)
    return items


def _validate_evidence(evidence: list[dict[str, Any]], root: Path) -> None:
    from security_review.config import load_config
    from security_review.validate import _valid_evidence_location

    if not (root / "security-review" / "config.yaml").exists():
        return  # no repo configuration in this workspace; structural checks only
    cfg = load_config(root)
    for index, ev in enumerate(evidence, start=1):
        problem = _valid_evidence_location(
            cfg, ev["repo"], ev["file"], ev["line_start"], ev["line_end"], ev["quote"]
        )
        if problem:
            raise ReviewError(f"evidence item #{index}: {problem}")


def cmd_record(args: argparse.Namespace, root: Path) -> int:
    state, _ = _load_state(root)
    issue = _find_issue(state, args.id)
    if issue["review_status"] == "reviewed" and not args.force:
        raise ReviewError(f"issue {args.id} is already reviewed as {issue['verdict']}; use `--force` to replace it")
    if args.verdict not in ALL_VERDICTS:
        raise ReviewError(f"unknown verdict {args.verdict!r}; use one of: {', '.join(ALL_VERDICTS)}")
    allowed = VERDICTS_BY_CLAIM[issue["claimed_status"]]
    if args.verdict not in allowed:
        raise ReviewError(
            f"verdict {args.verdict!r} does not match claimed status {issue['claimed_status']!r}; "
            f"allowed: {', '.join(allowed)}"
        )
    summary = (args.summary or "").strip()
    if not summary:
        raise ReviewError("--summary must describe what was re-checked and why the verdict was reached")
    evidence = _load_evidence(args.evidence, root)
    _validate_evidence(evidence, root)
    files = [item.strip() for item in (args.files or "").split(",") if item.strip()]
    issue["review_status"] = "reviewed"
    issue["verdict"] = args.verdict
    issue["summary"] = summary
    issue["review_evidence"] = evidence
    issue["files"] = files
    issue["verification"] = (args.verification or "").strip() or None
    issue["reviewed_at"] = utc_now()
    _save_state(root, state)
    counts = _counts(state)
    remaining = counts["pending"]
    if args.json:
        print(json.dumps({"issue": issue, "remaining": remaining, "counts": counts}, ensure_ascii=False, indent=2))
    else:
        print(f"RECORDED {issue['id']} -> {issue['verdict']} | remaining={remaining}")
    return 0


# --------------------------------------------------------------------------- finalize


def _build_report(state: dict[str, Any]) -> dict[str, Any]:
    counts = _counts(state)
    issues: list[dict[str, Any]] = []
    for issue in state["issues"]:
        issues.append(
            {
                "id": issue["id"],
                "report_id": issue.get("report_id"),
                "title": issue["title"],
                "severity": issue.get("severity", "unknown"),
                "claimed_status": issue["claimed_status"],
                "claimed_reason": issue.get("reason"),
                "detail": issue["description"],
                "verdict": issue["verdict"],
                "verification_summary": issue["summary"],
                "review_evidence": issue.get("review_evidence", []),
                "files": issue.get("files", []),
                "verification": issue.get("verification"),
                "reviewed_at": issue.get("reviewed_at"),
                "original_evidence": issue.get("evidence", []),
                "remediation": issue.get("remediation") or issue.get("recommendation"),
            }
        )
    return {
        "@type": "srr:FixReviewReport",
        "schema_version": "1.0",
        "generated_at": utc_now(),
        "source": state.get("source"),
        "source_report": state.get("source_report"),
        "summary": {
            "total": len(issues),
            "claimed_fixed": counts["claimed_fixed"],
            "claimed_invalid": counts["claimed_invalid"],
            "verified_fixed": counts["verified_fixed"],
            "partially_fixed": counts["partially_fixed"],
            "not_fixed": counts["not_fixed"],
            "invalid_confirmed": counts["invalid_confirmed"],
            "invalid_rejected": counts["invalid_rejected"],
            "fixed_claims_still_open": counts["partially_fixed"] + counts["not_fixed"],
            "invalid_claims_rejected": counts["invalid_rejected"],
        },
        "issues": issues,
    }


def _render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Fix Review Report",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Issue list: {report.get('source') or '-'}",
        f"- Source report: {report.get('source_report') or '-'}",
        "",
        "## Summary",
        "",
        "| Metric | Count |",
        "|---|---|",
        f"| Total issues | {summary['total']} |",
        f"| Claimed fixed | {summary['claimed_fixed']} |",
        f"| Claimed invalid | {summary['claimed_invalid']} |",
        f"| Verified fixed | {summary['verified_fixed']} |",
        f"| Partially fixed | {summary['partially_fixed']} |",
        f"| Not fixed | {summary['not_fixed']} |",
        f"| Fixed claims still open | {summary['fixed_claims_still_open']} |",
        f"| Invalid claims confirmed | {summary['invalid_confirmed']} |",
        f"| Invalid claims rejected | {summary['invalid_claims_rejected']} |",
        "",
        "## Verdicts",
        "",
        "| Issue | Claimed | Verdict | Title |",
        "|---|---|---|---|",
    ]
    for issue in report["issues"]:
        title = str(issue["title"]).replace("|", "\\|")
        lines.append(
            f"| {issue['id']} | {issue['claimed_status']} | **{issue['verdict']}** | {title} |"
        )
    lines.extend(["", "## Details", ""])
    for issue in report["issues"]:
        lines.append(f"### {issue['id']} — {issue['title']}")
        lines.append("")
        lines.append(f"- Severity: {issue['severity']}")
        lines.append(f"- Claimed: **{issue['claimed_status']}**" + (f" — {issue['claimed_reason']}" if issue.get("claimed_reason") else ""))
        lines.append(f"- Verdict: **{issue['verdict']}**")
        lines.append(f"- Re-check summary: {issue['verification_summary']}")
        if issue.get("files"):
            lines.append(f"- Files checked: {', '.join(issue['files'])}")
        if issue.get("verification"):
            lines.append(f"- Verification: {issue['verification']}")
        lines.append(f"- Detail: {issue['detail']}")
        if issue.get("review_evidence"):
            lines.append("- Evidence:")
            for ev in issue["review_evidence"]:
                quote = ev.get("quote", "").replace("\n", " ")
                if len(quote) > 240:
                    quote = quote[:240] + "…"
                lines.append(f"  - `{ev['repo']}/{ev['file']}:{ev['line_start']}-{ev['line_end']}` — `{quote}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def cmd_finalize(args: argparse.Namespace, root: Path) -> int:
    state, _ = _load_state(root)
    pending = [issue["id"] for issue in state["issues"] if issue["review_status"] != "reviewed"]
    if pending:
        raise ReviewError(f"cannot finalize: issues not reviewed yet: {', '.join(pending)}")
    report = _build_report(state)
    json_path, md_path = report_paths(root)
    write_json(json_path, report)
    write_text(md_path, _render_markdown(report))
    state["finalized_at"] = report["generated_at"]
    _save_state(root, state)
    if args.json:
        print(json.dumps({"report_json": display_path(json_path, root), "report_md": display_path(md_path, root), "summary": report["summary"]}, ensure_ascii=False, indent=2))
    else:
        summary = report["summary"]
        print(f"FIX-REVIEW REPORT: {display_path(json_path, root)} and {display_path(md_path, root)}")
        print(" ".join(f"{k}={v}" for k, v in summary.items()))
    return 0


# --------------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fixreviewctl",
        description=(
            "Standalone fix-review control plane: re-check issues claimed as fixed or invalid "
            "against current code and produce a fresh verification report."
        ),
    )
    parser.add_argument("--root", default=".", help="Workspace root directory (defaults to the current directory)")
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", parents=[parent], help="Create the fix-review queue from an issue status list")
    p.add_argument("--list", required=True, metavar="PATH", help="Issue list YAML/JSON with id + status (fixed|invalid) [+ reason]")
    p.add_argument("--report", default=None, metavar="PATH", help="Source review report for missing detail/evidence (default: <output.dir>/out/report.json)")
    p.add_argument("--reset", action="store_true", help="Replace an existing .security-fix-review/state.json")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("status", parents=[parent], help="Show the queue and verdict counts")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("next", parents=[parent], help="Print the next pending issue to re-check")
    p.set_defaults(func=cmd_next)

    p = sub.add_parser("record", parents=[parent], help="Record the verification verdict for an issue")
    p.add_argument("--id", required=True, help="Issue ID from the list")
    p.add_argument("--verdict", required=True, help=f"One of: {', '.join(ALL_VERDICTS)}")
    p.add_argument("--summary", required=True, help="What was re-checked and why this verdict")
    p.add_argument("--evidence", default=None, metavar="FILE", help="YAML/JSON file with a non-empty list of code citations")
    p.add_argument("--evidence-json", dest="evidence", metavar="JSON", help="Inline JSON evidence list (alternative to --evidence)")
    p.add_argument("--files", default="", help="Comma-separated files inspected")
    p.add_argument("--verification", default="", help="Commands run and their results")
    p.add_argument("--force", action="store_true", help="Replace an existing verdict")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("finalize", parents=[parent], help="Write report.json and report.md under .security-fix-review/out/")
    p.set_defaults(func=cmd_finalize)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: workspace root does not exist: {root}", file=sys.stderr)
        return 1
    try:
        return int(args.func(args, root))
    except ReviewError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

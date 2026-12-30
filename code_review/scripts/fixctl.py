#!/usr/bin/env python3
"""fixctl — standalone issue-fixing control plane (not part of the review flow).

Tracks a user-confirmed fix queue in `.security-fix/state.json` and enforces a strict
one-issue-at-a-time workflow: after a fix is submitted, the next issue cannot be started
until the user explicitly confirms (or requests changes to) the current one.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# Allow running as `python3 scripts/fixctl.py` from any working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from security_review.util import ReviewError, display_path, read_json, read_yaml, utc_now, write_json  # noqa: E402

STATE_DIR = ".security-fix"
STATE_FILE = "state.json"
STATE_SCHEMA_VERSION = "1.0"
ISSUE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


def state_path(root: Path) -> Path:
    return root / STATE_DIR / STATE_FILE


def _counts(state: dict[str, Any]) -> dict[str, int]:
    counts = {"queued": 0, "in_progress": 0, "awaiting_confirmation": 0, "confirmed": 0, "skipped": 0}
    for issue in state.get("issues", []):
        status = issue.get("status", "queued")
        counts[status] = counts.get(status, 0) + 1
    return counts


def _find_issue(state: dict[str, Any], issue_id: str) -> dict[str, Any]:
    for issue in state["issues"]:
        if issue["id"] == issue_id:
            return issue
    raise ReviewError(f"issue {issue_id!r} is not in the fix queue")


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


def _split_ids(value: str | None) -> list[str] | None:
    if value is None:
        return None
    ids = [part.strip() for part in value.split(",")]
    if any(not item for item in ids):
        raise ReviewError("--issues must be a comma-separated list of non-empty issue IDs")
    if len(set(ids)) != len(ids):
        raise ReviewError("--issues contains duplicate issue IDs")
    return ids


def _normalize_issue(raw: Any, kind: str, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ReviewError(f"{kind} issue #{index} must be an object")
    issue_id = str(raw.get("id") or raw.get("local_id") or "").strip()
    if not issue_id:
        raise ReviewError(f"{kind} issue #{index} is missing id")
    if not ISSUE_ID_RE.match(issue_id):
        raise ReviewError(
            f"{kind} issue #{index} has invalid id {issue_id!r} (use letters, digits, '.', '_', ':', '-')"
        )
    title = str(raw.get("title") or "").strip()
    if not title:
        raise ReviewError(f"issue {issue_id} is missing a title")
    detail = raw.get("description") or raw.get("detail")
    if not _has_value(detail):
        raise ReviewError(f"issue {issue_id} is missing detail (description/detail)")
    remediation = raw.get("remediation") or raw.get("recommendation")
    if not _has_value(remediation):
        raise ReviewError(f"issue {issue_id} is missing remediation advice (remediation/recommendation)")

    record: dict[str, Any] = {
        "id": issue_id,
        "title": title,
        "severity": str(raw.get("severity") or "unknown").strip(),
        "description": detail.strip() if isinstance(detail, str) else detail,
        "remediation": remediation.strip() if isinstance(remediation, str) else remediation,
        "status": "queued",
        "revision": 0,
        "started_at": None,
        "submitted_at": None,
        "confirmed_at": None,
        "skipped_at": None,
        "skip_reason": None,
        "submissions": [],
        "feedback": [],
    }
    for key in ("impact", "categories", "cwe", "endpoint_ids", "evidence", "repo", "file", "line"):
        value = raw.get(key)
        if _has_value(value):
            record[key] = value
    return record


def _load_source(path: Path, root: Path) -> Any:
    if not path.exists():
        raise ReviewError(f"input file does not exist: {path}")
    suffix = path.suffix.lower()
    if suffix == ".json":
        return read_json(path)
    if suffix in (".yaml", ".yml"):
        return read_yaml(path)
    raise ReviewError(f"unsupported input format: {path.suffix or '(no extension)'} (supports .yaml/.yml/.json)")


def load_issues_from_source(source: str, path: Path, issues_arg: str | None, root: Path) -> list[dict[str, Any]]:
    data = _load_source(path, root)
    selected_ids = _split_ids(issues_arg)
    records: list[Any]
    if source == "report":
        if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
            raise ReviewError("report must be a JSON/YAML object with a findings array")
        if selected_ids is None:
            raise ReviewError("--issues is required with --report: list the user-confirmed issue IDs (comma-separated)")
        by_id: dict[str, Any] = {}
        for index, finding in enumerate(data["findings"], start=1):
            if isinstance(finding, dict):
                fid = str(finding.get("local_id") or finding.get("id") or "").strip()
                if fid:
                    by_id[fid] = finding
        missing = [item for item in selected_ids if item not in by_id]
        if missing:
            available = ", ".join(by_id) or "(none)"
            raise ReviewError(f"issue IDs not found in report: {', '.join(missing)}. Available: {available}")
        records = [by_id[item] for item in selected_ids]
    else:
        if isinstance(data, dict):
            if not isinstance(data.get("issues"), list):
                raise ReviewError("fix list object must contain an issues array")
            records = data["issues"]
        elif isinstance(data, list):
            records = data
        else:
            raise ReviewError("fix list must be a list or an object with an issues array")
        if selected_ids is not None:
            by_id = {}
            for index, item in enumerate(records, start=1):
                if not isinstance(item, dict):
                    raise ReviewError(f"fix list issue #{index} must be an object")
                iid = str(item.get("id") or item.get("local_id") or "").strip()
                if iid:
                    by_id[iid] = item
            missing = [item for item in selected_ids if item not in by_id]
            if missing:
                available = ", ".join(by_id) or "(none)"
                raise ReviewError(f"issue IDs not found in fix list: {', '.join(missing)}. Available: {available}")
            records = [by_id[item] for item in selected_ids]

    issues: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(records, start=1):
        issue = _normalize_issue(raw, "fix list" if source == "list" else "report", index)
        if issue["id"] in seen:
            raise ReviewError(f"duplicate issue id in input: {issue['id']}")
        seen.add(issue["id"])
        issues.append(issue)
    if not issues:
        raise ReviewError("no issues selected; provide at least one user-confirmed issue")
    return issues


def _load_state(root: Path) -> tuple[dict[str, Any], Path]:
    path = state_path(root)
    if not path.exists():
        raise ReviewError("no fix queue state found; run `fixctl init` first")
    state = read_json(path)
    if not isinstance(state, dict) or not isinstance(state.get("issues"), list):
        raise ReviewError(f"corrupt fix queue state: {display_path(path, root)}")
    return state, path


def _save_state(root: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = utc_now()
    write_json(state_path(root), state)


def _emit(payload: dict[str, Any], args: argparse.Namespace) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def _emit_issue(issue: dict[str, Any], args: argparse.Namespace, *, resumed: bool = False) -> None:
    if getattr(args, "json", False):
        print(
            json.dumps(
                {"issue": issue, "resumed": resumed, "active_issue": issue["id"]},
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    prefix = "RESUMED" if resumed else "ISSUE"
    print(f"{prefix} {issue['id']} [{issue['status']}] | severity={issue['severity']} | revision={issue['revision']}")
    print(f"title: {issue['title']}")
    print(f"detail: {_render(issue['description'])}")
    if issue.get("impact"):
        print(f"impact: {_render(issue['impact'])}")
    print("remediation:")
    print(_render(issue["remediation"]))
    if issue.get("evidence"):
        print("evidence:")
        print(_render(issue["evidence"]))
    if issue.get("endpoint_ids"):
        print("endpoint_ids: " + ", ".join(str(e) for e in issue["endpoint_ids"]))
    if issue.get("feedback"):
        print("feedback:")
        for item in issue["feedback"]:
            print(f"- {item.get('at')}: {item.get('reason')}")
    if resumed:
        print("(This issue is already in progress; continue working on it.)")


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


def cmd_init(args: argparse.Namespace, root: Path) -> int:
    path = state_path(root)
    if path.exists() and not args.reset:
        raise ReviewError(
            f"fix queue state already exists at {display_path(path, root)}; use `--reset` to replace it"
        )
    if args.report:
        source = "report"
        input_path = Path(args.report)
    elif args.list:
        source = "list"
        input_path = Path(args.list)
    elif args.issues:
        source = "report"
        input_path = default_report_path(root)
        if not input_path.exists():
            expected = display_path(input_path, root) if input_path.is_relative_to(root) else str(input_path)
            raise ReviewError(
                f"only --issues was given, but the default report was not found at {expected}; "
                "run reviewctl finalize first or pass --report PATH"
            )
    else:
        raise ReviewError(
            "nothing to load: give --issues IDS (reads the default report), "
            "--report PATH --issues IDS, or --list PATH"
        )
    if not input_path.is_absolute():
        input_path = (root / input_path).resolve()
    issues = load_issues_from_source(source, input_path, args.issues, root)
    now = utc_now()
    state = {
        "schema_version": STATE_SCHEMA_VERSION,
        "created_at": now,
        "updated_at": now,
        "source": display_path(input_path, root) if input_path.is_relative_to(root) else str(input_path),
        "active_issue": None,
        "issues": issues,
    }
    _save_state(root, state)
    if args.json:
        print(json.dumps(state, ensure_ascii=False, indent=2))
    else:
        print(f"QUEUE INITIALIZED: {len(issues)} issue(s) from {state['source']}")
        for issue in issues:
            print(f"- {issue['id']} | severity={issue['severity']} | {issue['title']}")
        print("Run `start` to begin the first issue.")
    return 0


def cmd_status(args: argparse.Namespace, root: Path) -> int:
    state, path = _load_state(root)
    counts = _counts(state)
    active = state.get("active_issue")
    if args.json:
        print(
            json.dumps(
                {"state_file": display_path(path, root), "active_issue": active, "counts": counts, "state": state},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    print(f"state: {display_path(path, root)} | source: {state.get('source')}")
    print(f"active: {active or '-'} | " + " ".join(f"{k}={v}" for k, v in counts.items()))
    for issue in state["issues"]:
        marker = "*" if issue["id"] == active else " "
        print(
            f"{marker} [{issue['status']}] {issue['id']} | severity={issue['severity']} | "
            f"revision={issue['revision']} | {issue['title']}"
        )
    return 0


def cmd_start(args: argparse.Namespace, root: Path) -> int:
    state, _ = _load_state(root)
    active_id = state.get("active_issue")
    if active_id:
        active = _find_issue(state, active_id)
        if active["status"] == "awaiting_confirmation":
            message = (
                f"{active_id} is awaiting user confirmation; ask the user to confirm or request changes "
                "before starting the next issue"
            )
            if args.json:
                print(
                    json.dumps(
                        {"blocked": True, "reason": "awaiting_confirmation", "issue": active},
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print(f"BLOCKED: {message}")
            return 2
        if active["status"] == "in_progress":
            _emit_issue(active, args, resumed=True)
            return 0
        state["active_issue"] = None

    for issue in state["issues"]:
        if issue["status"] == "queued":
            issue["status"] = "in_progress"
            issue["started_at"] = utc_now()
            issue["submitted_at"] = None
            state["active_issue"] = issue["id"]
            _save_state(root, state)
            _emit_issue(issue, args)
            return 0

    if args.json:
        print(json.dumps({"issue": None, "done": True, "counts": _counts(state)}, ensure_ascii=False, indent=2))
    else:
        print("NO QUEUED ISSUES | " + " ".join(f"{k}={v}" for k, v in _counts(state).items()))
    return 0


def cmd_submit(args: argparse.Namespace, root: Path) -> int:
    state, _ = _load_state(root)
    active_id = state.get("active_issue")
    if not active_id:
        raise ReviewError("no active issue; run `start` first")
    issue = _find_issue(state, active_id)
    if issue["status"] != "in_progress":
        raise ReviewError(f"issue {active_id} is {issue['status']}; only an in-progress issue can be submitted")
    summary = (args.summary or "").strip()
    if not summary:
        raise ReviewError("--summary must describe what was changed")
    files = [item.strip() for item in (args.files or "").split(",") if item.strip()]
    now = utc_now()
    issue["submissions"].append(
        {
            "at": now,
            "revision": len(issue["submissions"]) + 1,
            "summary": summary,
            "files": files,
            "verification": (args.verification or "").strip(),
        }
    )
    issue["revision"] = len(issue["submissions"])
    issue["status"] = "awaiting_confirmation"
    issue["submitted_at"] = now
    _save_state(root, state)
    if args.json:
        print(json.dumps({"issue": issue, "awaiting_confirmation": True}, ensure_ascii=False, indent=2))
    else:
        print(f"SUBMITTED {issue['id']} (revision {issue['revision']}).")
        print("Status is now awaiting_confirmation: report the fix to the user and wait for explicit confirmation.")
        print("Do not start the next issue until the user confirms.")
    return 0


def cmd_confirm(args: argparse.Namespace, root: Path) -> int:
    state, _ = _load_state(root)
    active_id = state.get("active_issue")
    if not active_id:
        raise ReviewError("no active issue to confirm")
    issue = _find_issue(state, active_id)
    if issue["status"] != "awaiting_confirmation":
        raise ReviewError(
            f"issue {active_id} is {issue['status']}; only an issue awaiting user confirmation can be confirmed"
        )
    issue["status"] = "confirmed"
    issue["confirmed_at"] = utc_now()
    state["active_issue"] = None
    _save_state(root, state)
    next_id = next((item["id"] for item in state["issues"] if item["status"] == "queued"), None)
    if args.json:
        print(
            json.dumps(
                {"confirmed": active_id, "next": next_id, "counts": _counts(state)},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"CONFIRMED {active_id}.")
        print(f"next: {next_id or 'none'} | " + " ".join(f"{k}={v}" for k, v in _counts(state).items()))
    return 0


def cmd_reject(args: argparse.Namespace, root: Path) -> int:
    state, _ = _load_state(root)
    active_id = state.get("active_issue")
    if not active_id:
        raise ReviewError("no active issue to send back")
    issue = _find_issue(state, active_id)
    if issue["status"] != "awaiting_confirmation":
        raise ReviewError(
            f"issue {active_id} is {issue['status']}; only an issue awaiting user confirmation can be rejected"
        )
    reason = (args.reason or "").strip()
    if not reason:
        raise ReviewError("--reason must describe the requested changes")
    issue["feedback"].append({"at": utc_now(), "reason": reason})
    issue["status"] = "in_progress"
    issue["submitted_at"] = None
    _save_state(root, state)
    if args.json:
        print(json.dumps({"issue": issue, "changes_requested": True}, ensure_ascii=False, indent=2))
    else:
        print(f"CHANGES REQUESTED {issue['id']}: issue stays active (in_progress). Revise it and submit again.")
    return 0


def cmd_skip(args: argparse.Namespace, root: Path) -> int:
    state, _ = _load_state(root)
    target_id = args.issue or state.get("active_issue")
    if not target_id:
        raise ReviewError("no active issue to skip; pass --issue ID to skip a queued issue")
    issue = _find_issue(state, target_id)
    if issue["status"] == "confirmed":
        raise ReviewError(f"issue {target_id} is already confirmed and cannot be skipped")
    if issue["status"] == "skipped":
        raise ReviewError(f"issue {target_id} is already skipped")
    reason = (args.reason or "").strip()
    if not reason:
        raise ReviewError("--reason must explain why the issue is skipped")
    issue["status"] = "skipped"
    issue["skipped_at"] = utc_now()
    issue["skip_reason"] = reason
    if state.get("active_issue") == target_id:
        state["active_issue"] = None
    _save_state(root, state)
    next_id = next((item["id"] for item in state["issues"] if item["status"] == "queued"), None)
    if args.json:
        print(
            json.dumps(
                {"skipped": target_id, "next": next_id, "counts": _counts(state)},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"SKIPPED {target_id}: {reason}")
        print(f"next: {next_id or 'none'} | " + " ".join(f"{k}={v}" for k, v in _counts(state).items()))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fixctl",
        description=(
            "Standalone issue-fixing control plane: one confirmed issue at a time, "
            "next issue blocked until the user confirms the submitted fix."
        ),
    )
    parser.add_argument("--root", default=".", help="Workspace root directory (defaults to the current directory)")
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", parents=[parent], help="Create the fix queue from user-confirmed issues")
    group = p.add_mutually_exclusive_group(required=False)
    group.add_argument("--report", metavar="PATH", help="Review report JSON/YAML with a findings array (requires --issues)")
    group.add_argument("--list", metavar="PATH", help="Fix list YAML/JSON (list or {issues: [...]})")
    p.add_argument(
        "--issues",
        default=None,
        help="Comma-separated issue IDs to include (required with --report; without --report/--list, reads <output.dir>/out/report.json)",
    )
    p.add_argument("--reset", action="store_true", help="Replace an existing .security-fix/state.json")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("status", parents=[parent], help="Show the fix queue and issue states")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("start", parents=[parent], help="Start (or resume) the next issue; blocked while awaiting confirmation")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("submit", parents=[parent], help="Submit the current fix and wait for user confirmation")
    p.add_argument("--summary", required=True, help="What was changed and why")
    p.add_argument("--files", default="", help="Comma-separated changed files")
    p.add_argument("--verification", default="", help="Verification commands and results")
    p.set_defaults(func=cmd_submit)

    p = sub.add_parser("confirm", parents=[parent], help="Record explicit user confirmation of the current fix")
    p.set_defaults(func=cmd_confirm)

    p = sub.add_parser("reject", parents=[parent], help="Send the current fix back for changes")
    p.add_argument("--reason", required=True, help="Requested changes from the user")
    p.set_defaults(func=cmd_reject)

    p = sub.add_parser("skip", parents=[parent], help="Skip the active issue or a queued issue by ID")
    p.add_argument("--issue", default=None, help="Issue ID to skip (defaults to the active issue)")
    p.add_argument("--reason", required=True, help="Why the issue is skipped")
    p.set_defaults(func=cmd_skip)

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

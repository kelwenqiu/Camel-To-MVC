"""Tests for the standalone fix-review control plane (scripts/fixreviewctl.py)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from conftest import ROOT  # noqa: F401  (ensures scripts/ is on sys.path)


def run_cli(ws: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "fixreviewctl.py"), "--root", str(ws), *args],
        capture_output=True,
        text=True,
    )


def _workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "security-review").mkdir(parents=True)
    (ws / "security-review" / "config.yaml").write_text(
        "version: 1\nrepos:\n  - name: svc\n    path: repos/svc\n", encoding="utf-8"
    )
    repo = ws / "repos" / "svc"
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "server.py").write_text(
        "from auth import require_admin\n"
        "\n"
        "\n"
        "@app.get('/admin/users')\n"
        "@require_admin\n"
        "def list_users():\n"
        "    return [to_dto(u) for u in users]\n",
        encoding="utf-8",
    )
    out = ws / ".security-review" / "out"
    out.mkdir(parents=True)
    report = {
        "findings": [
            {
                "id": "SR-001",
                "local_id": "F2",
                "title": "Admin user list returns passwordHash without admin check",
                "severity": "critical",
                "description": "The admin list route mounts only requireAuth and returns raw user records with passwordHash.",
                "evidence": [
                    {"repo": "svc", "file": "app/server.py", "line_start": 1, "line_end": 2, "quote": "from auth import require_admin"}
                ],
                "recommendation": {"summary": "Mount requireAdmin and return an explicit DTO.", "steps": ["Add requireAdmin."]},
            },
            {
                "id": "SR-002",
                "local_id": "F6",
                "title": "PATCH admin user accepts whole-object writes",
                "severity": "critical",
                "description": "The update endpoint merges req.body directly into the stored user.",
                "recommendation": "Allowlist writable fields and respond with a DTO.",
            },
        ]
    }
    (out / "report.json").write_text(json.dumps(report), encoding="utf-8")
    return ws


def _list(ws: Path, body: str, name: str = "status.yaml") -> Path:
    path = ws / name
    path.write_text(body, encoding="utf-8")
    return path


DEFAULT_LIST = (
    "issues:\n"
    "  - id: SR-001\n    status: fixed\n    note: Added requireAdmin\n"
    "  - id: SR-002\n    status: invalid\n    reason: Not reachable from the public gateway\n"
)

GOOD_EVIDENCE = json.dumps(
    [
        {
            "repo": "svc",
            "file": "app/server.py",
            "line_start": 4,
            "line_end": 7,
            "quote": "@app.get('/admin/users')\n@require_admin\ndef list_users():\n    return [to_dto(u) for u in users]",
            "explanation": "Admin check is mounted and the handler returns DTOs",
        }
    ]
)


def _state(ws: Path) -> dict:
    return json.loads((ws / ".security-fix-review" / "state.json").read_text(encoding="utf-8"))


def test_init_enriches_from_default_report_and_validates_status(tmp_path: Path):
    ws = _workspace(tmp_path)
    path = _list(ws, DEFAULT_LIST)
    cp = run_cli(ws, "init", "--list", str(path))
    assert cp.returncode == 0, cp.stdout + cp.stderr
    state = _state(ws)
    first, second = state["issues"]
    assert first["claimed_status"] == "fixed" and first["reason"] == "Added requireAdmin"
    assert first["description"].startswith("The admin list route")
    assert first["remediation"]["summary"] == "Mount requireAdmin and return an explicit DTO."
    assert first["report_id"] == "SR-001"
    assert second["claimed_status"] == "invalid"
    assert second["description"] == "The update endpoint merges req.body directly into the stored user."
    assert second["reason"] == "Not reachable from the public gateway"
    assert all(i["review_status"] == "pending" for i in state["issues"])


def test_init_requires_reason_for_invalid_and_known_status(tmp_path: Path):
    ws = _workspace(tmp_path)
    no_reason = _list(ws, "issues:\n  - id: SR-001\n    status: invalid\n", "no-reason.yaml")
    cp = run_cli(ws, "init", "--list", str(no_reason))
    assert cp.returncode == 1
    assert "marked invalid but has no reason" in cp.stderr

    bad_status = _list(ws, "issues:\n  - id: SR-001\n    status: maybe\n", "bad-status.yaml")
    cp = run_cli(ws, "init", "--list", str(bad_status))
    assert cp.returncode == 1
    assert "invalid status" in cp.stderr

    unknown = _list(ws, "issues:\n  - id: NOPE-1\n    status: fixed\n", "unknown.yaml")
    cp = run_cli(ws, "init", "--list", str(unknown))
    assert cp.returncode == 1
    assert "missing detail" in cp.stderr

    dup = _list(
        ws,
        "issues:\n"
        "  - id: SR-001\n    status: fixed\n"
        "  - id: SR-001\n    status: invalid\n    reason: dup\n",
        "dup.yaml",
    )
    cp = run_cli(ws, "init", "--list", str(dup))
    assert cp.returncode == 1
    assert "duplicate issue id" in cp.stderr


def test_inline_details_work_without_report(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "security-review").mkdir(parents=True)
    (ws / "security-review" / "config.yaml").write_text("version: 1\n", encoding="utf-8")
    path = _list(
        ws,
        "issues:\n"
        "  - id: A1\n    status: fixed\n    title: T\n    detail: Something was wrong\n"
        "  - id: A2\n    status: invalid\n    reason: by design\n    description: Not a bug\n",
    )
    cp = run_cli(ws, "init", "--list", str(path))
    assert cp.returncode == 0, cp.stderr
    state = _state(ws)
    assert state["source_report"] is None
    assert state["issues"][0]["description"] == "Something was wrong"
    assert state["issues"][1]["description"] == "Not a bug"


def test_next_record_validation_and_finalize(tmp_path: Path):
    ws = _workspace(tmp_path)
    path = _list(ws, DEFAULT_LIST)
    assert run_cli(ws, "init", "--list", str(path)).returncode == 0

    cp = run_cli(ws, "next")
    assert cp.returncode == 0 and "ISSUE SR-001" in cp.stdout
    assert "allowed verdicts: verified_fixed | partially_fixed | not_fixed" in cp.stdout

    # Verdict must match the claimed status.
    cp = run_cli(ws, "record", "--id", "SR-001", "--verdict", "invalid_confirmed", "--summary", "x", "--evidence-json", GOOD_EVIDENCE)
    assert cp.returncode == 1
    assert "does not match claimed status" in cp.stderr

    # Evidence quote must exist in the cited line range.
    bad_quote = json.dumps([{"repo": "svc", "file": "app/server.py", "line_start": 1, "line_end": 2, "quote": "requireAdmin"}])
    cp = run_cli(ws, "record", "--id", "SR-001", "--verdict", "verified_fixed", "--summary", "x", "--evidence-json", bad_quote)
    assert cp.returncode == 1
    assert "quote does not appear" in cp.stderr

    # Evidence is mandatory.
    cp = run_cli(ws, "record", "--id", "SR-001", "--verdict", "verified_fixed", "--summary", "x")
    assert cp.returncode == 1
    assert "evidence" in cp.stderr.lower()

    cp = run_cli(
        ws,
        "record",
        "--id",
        "SR-001",
        "--verdict",
        "verified_fixed",
        "--summary",
        "requireAdmin is mounted and the handler maps users to DTOs",
        "--evidence-json",
        GOOD_EVIDENCE,
        "--files",
        "repos/svc/app/server.py",
        "--verification",
        "pytest -q (3 passed)",
    )
    assert cp.returncode == 0, cp.stderr
    assert "RECORDED SR-001 -> verified_fixed | remaining=1" in cp.stdout

    # Already reviewed unless --force.
    cp = run_cli(ws, "record", "--id", "SR-001", "--verdict", "not_fixed", "--summary", "x", "--evidence-json", GOOD_EVIDENCE)
    assert cp.returncode == 1
    assert "--force" in cp.stderr

    # Finalize refuses while an issue is still pending.
    cp = run_cli(ws, "finalize")
    assert cp.returncode == 1
    assert "SR-002" in cp.stderr

    cp = run_cli(ws, "next")
    assert cp.returncode == 0 and "ISSUE SR-002" in cp.stdout
    assert "allowed verdicts: invalid_confirmed | invalid_rejected" in cp.stdout
    cp = run_cli(
        ws,
        "record",
        "--id",
        "SR-002",
        "--verdict",
        "invalid_confirmed",
        "--summary",
        "Gateway config exposes only /api/public; the admin PATCH route is internal-only",
        "--evidence-json",
        GOOD_EVIDENCE,
    )
    assert cp.returncode == 0, cp.stderr

    cp = run_cli(ws, "next")
    assert cp.returncode == 0 and "ALL ISSUES REVIEWED" in cp.stdout

    cp = run_cli(ws, "finalize")
    assert cp.returncode == 0, cp.stderr
    assert "FIX-REVIEW REPORT" in cp.stdout

    report_json = ws / ".security-fix-review" / "out" / "report.json"
    report_md = ws / ".security-fix-review" / "out" / "report.md"
    assert report_json.exists() and report_md.exists()
    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["@type"] == "srr:FixReviewReport"
    summary = report["summary"]
    assert summary["total"] == 2
    assert summary["claimed_fixed"] == 1 and summary["claimed_invalid"] == 1
    assert summary["verified_fixed"] == 1 and summary["invalid_confirmed"] == 1
    assert summary["fixed_claims_still_open"] == 0 and summary["invalid_claims_rejected"] == 0
    verdicts = {i["id"]: i["verdict"] for i in report["issues"]}
    assert verdicts == {"SR-001": "verified_fixed", "SR-002": "invalid_confirmed"}
    assert report["issues"][0]["review_evidence"][0]["explanation"]
    md = report_md.read_text(encoding="utf-8")
    assert "Fix Review Report" in md and "verified_fixed" in md and "SR-002" in md


def test_force_and_existing_state_reset(tmp_path: Path):
    ws = _workspace(tmp_path)
    path = _list(ws, DEFAULT_LIST)
    assert run_cli(ws, "init", "--list", str(path)).returncode == 0
    cp = run_cli(ws, "init", "--list", str(path))
    assert cp.returncode == 1 and "--reset" in cp.stderr
    assert run_cli(ws, "init", "--list", str(path), "--reset").returncode == 0

    assert run_cli(ws, "record", "--id", "SR-001", "--verdict", "verified_fixed", "--summary", "ok", "--evidence-json", GOOD_EVIDENCE).returncode == 0
    cp = run_cli(
        ws, "record", "--id", "SR-001", "--verdict", "partially_fixed", "--summary", "one path still open", "--evidence-json", GOOD_EVIDENCE, "--force"
    )
    assert cp.returncode == 0, cp.stderr
    assert _state(ws)["issues"][0]["verdict"] == "partially_fixed"


def test_evidence_file_input(tmp_path: Path):
    ws = _workspace(tmp_path)
    path = _list(ws, "issues:\n  - id: SR-001\n    status: fixed\n")
    assert run_cli(ws, "init", "--list", str(path)).returncode == 0
    ev_file = ws / "ev.json"
    ev_file.write_text(GOOD_EVIDENCE, encoding="utf-8")
    cp = run_cli(ws, "record", "--id", "SR-001", "--verdict", "not_fixed", "--summary", "still missing check", "--evidence", "ev.json")
    assert cp.returncode == 0, cp.stderr
    assert _state(ws)["issues"][0]["verdict"] == "not_fixed"

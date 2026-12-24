"""Tests for the standalone issue-fixer control plane (scripts/fixctl.py)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from conftest import ROOT  # noqa: F401  (ensures scripts/ is on sys.path)


def run_fixctl(ws: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "fixctl.py"), "--root", str(ws), *args],
        capture_output=True,
        text=True,
    )


def _report(ws: Path) -> Path:
    report = {
        "findings": [
            {
                "local_id": "F1",
                "title": "Auth bypass via verify_signature disabled",
                "severity": "critical",
                "description": "JWT decode disables signature verification.",
                "impact": "Anyone can forge tokens.",
                "evidence": [{"repo": "orders-api", "file": "app/auth.py", "line_start": 9, "line_end": 10, "quote": "x"}],
                "endpoint_ids": ["ep-1111111111"],
                "recommendation": {"summary": "Enable signature verification.", "steps": ["Remove verify_signature: False."]},
            },
            {
                "local_id": "F2",
                "title": "Password hash leak",
                "severity": "high",
                "description": "List endpoint returns passwordHash.",
                "recommendation": "Return an explicit DTO without passwordHash.",
            },
            {
                "local_id": "F3",
                "title": "Missing admin check",
                "severity": "high",
                "description": "Admin route only requires auth.",
                "recommendation": {"summary": "Mount requireAdmin.", "steps": ["Add requireAdmin middleware."]},
            },
        ]
    }
    path = ws / "report.json"
    path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    return path


def _state(ws: Path) -> dict:
    return json.loads((ws / ".security-fix" / "state.json").read_text(encoding="utf-8"))


def test_init_from_report_selects_confirmed_ids_in_order(tmp_path: Path):
    report = _report(tmp_path)
    cp = run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F3,F1")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    assert "QUEUE INITIALIZED: 2 issue(s)" in cp.stdout
    state = _state(tmp_path)
    assert [i["id"] for i in state["issues"]] == ["F3", "F1"]
    assert state["issues"][0]["remediation"]["summary"] == "Mount requireAdmin."
    assert state["issues"][1]["description"] == "JWT decode disables signature verification."
    assert state["issues"][1]["evidence"][0]["repo"] == "orders-api"
    assert all(i["status"] == "queued" for i in state["issues"])
    assert state["active_issue"] is None


def test_init_from_report_requires_confirmed_ids_and_known_ids(tmp_path: Path):
    report = _report(tmp_path)
    cp = run_fixctl(tmp_path, "init", "--report", str(report))
    assert cp.returncode == 1
    assert "--issues is required" in cp.stderr
    cp = run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F9")
    assert cp.returncode == 1
    assert "not found in report: F9" in cp.stderr


def test_init_from_fix_list_validates_detail_and_remediation(tmp_path: Path):
    good = tmp_path / "fix-list.yaml"
    good.write_text(
        "issues:\n"
        "  - id: A1\n    title: Fix A\n    description: Something is wrong\n    remediation: Do the right thing\n",
        encoding="utf-8",
    )
    cp = run_fixctl(tmp_path, "init", "--list", str(good))
    assert cp.returncode == 0, cp.stderr
    state = _state(tmp_path)
    assert state["issues"][0]["id"] == "A1"
    assert state["issues"][0]["remediation"] == "Do the right thing"

    bad = tmp_path / "bad-list.yaml"
    bad.write_text("issues:\n  - id: A2\n    title: Missing remediation\n    description: Detail\n", encoding="utf-8")
    cp = run_fixctl(tmp_path, "init", "--list", str(bad), "--reset")
    assert cp.returncode == 1
    assert "missing remediation advice" in cp.stderr

    no_detail = tmp_path / "no-detail.yaml"
    no_detail.write_text("issues:\n  - id: A3\n    title: T\n    remediation: R\n", encoding="utf-8")
    cp = run_fixctl(tmp_path, "init", "--list", str(no_detail), "--reset")
    assert cp.returncode == 1
    assert "missing detail" in cp.stderr


def test_one_issue_at_a_time_and_confirmation_gate(tmp_path: Path):
    report = _report(tmp_path)
    assert run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F1,F2").returncode == 0

    cp = run_fixctl(tmp_path, "start")
    assert cp.returncode == 0
    assert "ISSUE F1 [in_progress]" in cp.stdout
    # Starting again resumes the same issue instead of moving to F2.
    cp = run_fixctl(tmp_path, "start")
    assert cp.returncode == 0
    assert "RESUMED F1" in cp.stdout

    cp = run_fixctl(tmp_path, "submit", "--summary", "Enable signature check", "--files", "repos/a/auth.py")
    assert cp.returncode == 0
    assert "SUBMITTED F1 (revision 1)" in cp.stdout

    # While awaiting confirmation, the next issue cannot start.
    cp = run_fixctl(tmp_path, "start")
    assert cp.returncode == 2
    assert "BLOCKED" in cp.stdout
    cp_json = run_fixctl(tmp_path, "start", "--json")
    assert cp_json.returncode == 2
    blocked = json.loads(cp_json.stdout)
    assert blocked["blocked"] is True and blocked["reason"] == "awaiting_confirmation"
    assert blocked["issue"]["id"] == "F1"

    cp = run_fixctl(tmp_path, "confirm")
    assert cp.returncode == 0
    assert "CONFIRMED F1" in cp.stdout
    assert "next: F2" in cp.stdout

    cp = run_fixctl(tmp_path, "start")
    assert cp.returncode == 0
    assert "ISSUE F2 [in_progress]" in cp.stdout

    assert run_fixctl(tmp_path, "submit", "--summary", "DTO", "--files", "repos/b/server.js").returncode == 0
    assert run_fixctl(tmp_path, "confirm").returncode == 0
    cp = run_fixctl(tmp_path, "start")
    assert cp.returncode == 0
    assert "NO QUEUED ISSUES" in cp.stdout
    status = _state(tmp_path)
    assert [i["status"] for i in status["issues"]] == ["confirmed", "confirmed"]
    assert status["active_issue"] is None


def test_reject_keeps_same_issue_active_and_revision_increments(tmp_path: Path):
    report = _report(tmp_path)
    assert run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F1,F3").returncode == 0
    assert run_fixctl(tmp_path, "start").returncode == 0
    assert run_fixctl(tmp_path, "submit", "--summary", "First attempt").returncode == 0
    cp = run_fixctl(tmp_path, "reject", "--reason", "Also cover refresh tokens")
    assert cp.returncode == 0
    assert "CHANGES REQUESTED F1" in cp.stdout
    state = _state(tmp_path)
    issue = state["issues"][0]
    assert issue["status"] == "in_progress"
    assert state["active_issue"] == "F1"
    assert issue["feedback"][-1]["reason"] == "Also cover refresh tokens"
    # Cannot confirm or submit again until re-submitted; cannot jump to F3.
    assert run_fixctl(tmp_path, "confirm").returncode == 1
    cp = run_fixctl(tmp_path, "start")
    assert cp.returncode == 0 and "RESUMED F1" in cp.stdout
    assert run_fixctl(tmp_path, "submit", "--summary", "Second attempt", "--verification", "pytest (5 passed)").returncode == 0
    state = _state(tmp_path)
    issue = state["issues"][0]
    assert issue["revision"] == 2
    assert [s["revision"] for s in issue["submissions"]] == [1, 2]
    assert issue["submissions"][1]["verification"] == "pytest (5 passed)"


def test_skip_active_and_queued_issue(tmp_path: Path):
    report = _report(tmp_path)
    assert run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F1,F2,F3").returncode == 0
    assert run_fixctl(tmp_path, "start").returncode == 0
    assert run_fixctl(tmp_path, "submit", "--summary", "Fix").returncode == 0
    cp = run_fixctl(tmp_path, "skip", "--reason", "Already mitigated by gateway")
    assert cp.returncode == 0
    assert "SKIPPED F1" in cp.stdout
    state = _state(tmp_path)
    assert state["issues"][0]["status"] == "skipped"
    assert state["active_issue"] is None

    cp = run_fixctl(tmp_path, "skip", "--issue", "F3", "--reason", "Not exploitable in this deployment")
    assert cp.returncode == 0
    state = _state(tmp_path)
    assert state["issues"][2]["status"] == "skipped"
    cp = run_fixctl(tmp_path, "start")
    assert cp.returncode == 0 and "ISSUE F2 [in_progress]" in cp.stdout
    # A confirmed issue cannot be skipped.
    assert run_fixctl(tmp_path, "submit", "--summary", "Fix").returncode == 0
    assert run_fixctl(tmp_path, "confirm").returncode == 0
    cp = run_fixctl(tmp_path, "skip", "--issue", "F2", "--reason", "x")
    assert cp.returncode == 1
    assert "already confirmed" in cp.stderr


def test_existing_state_requires_reset(tmp_path: Path):
    report = _report(tmp_path)
    assert run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F1").returncode == 0
    cp = run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F2")
    assert cp.returncode == 1
    assert "already exists" in cp.stderr and "--reset" in cp.stderr
    cp = run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F2", "--reset")
    assert cp.returncode == 0
    state = _state(tmp_path)
    assert [i["id"] for i in state["issues"]] == ["F2"]


def test_fix_list_can_be_filtered_by_ids_and_rejects_duplicates(tmp_path: Path):
    fix_list = tmp_path / "list.yaml"
    fix_list.write_text(
        "issues:\n"
        "  - id: A1\n    title: A\n    description: DA\n    remediation: RA\n"
        "  - id: A2\n    title: B\n    description: DB\n    remediation: RB\n",
        encoding="utf-8",
    )
    cp = run_fixctl(tmp_path, "init", "--list", str(fix_list), "--issues", "A2")
    assert cp.returncode == 0, cp.stderr
    assert [i["id"] for i in _state(tmp_path)["issues"]] == ["A2"]

    dup = tmp_path / "dup.yaml"
    dup.write_text(
        "issues:\n  - id: A1\n    title: A\n    description: D\n    remediation: R\n"
        "  - id: A1\n    title: B\n    description: D\n    remediation: R\n",
        encoding="utf-8",
    )
    cp = run_fixctl(tmp_path, "init", "--list", str(dup), "--reset")
    assert cp.returncode == 1
    assert "duplicate issue id" in cp.stderr


def test_status_json_reports_counts(tmp_path: Path):
    report = _report(tmp_path)
    assert run_fixctl(tmp_path, "init", "--report", str(report), "--issues", "F1,F2").returncode == 0
    assert run_fixctl(tmp_path, "start").returncode == 0
    cp = run_fixctl(tmp_path, "status", "--json")
    assert cp.returncode == 0
    payload = json.loads(cp.stdout)
    assert payload["active_issue"] == "F1"
    assert payload["counts"]["in_progress"] == 1
    assert payload["counts"]["queued"] == 1


def test_init_with_only_ids_reads_default_report(tmp_path: Path):
    report = _report(tmp_path)
    default = tmp_path / ".security-review" / "out" / "report.json"
    default.parent.mkdir(parents=True)
    default.write_text(report.read_text(encoding="utf-8"), encoding="utf-8")
    report.unlink()

    cp = run_fixctl(tmp_path, "init", "--issues", "F2,F1")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    state = _state(tmp_path)
    assert [i["id"] for i in state["issues"]] == ["F2", "F1"]
    assert state["issues"][0]["description"] == "List endpoint returns passwordHash."
    assert state["issues"][0]["remediation"] == "Return an explicit DTO without passwordHash."
    assert state["issues"][1]["remediation"]["steps"] == ["Remove verify_signature: False."]
    assert state["source"] == ".security-review/out/report.json"


def test_init_with_only_ids_reports_missing_default_report(tmp_path: Path):
    cp = run_fixctl(tmp_path, "init", "--issues", "F1")
    assert cp.returncode == 1
    assert "default report was not found at .security-review/out/report.json" in cp.stderr
    assert "finalize" in cp.stderr


def test_init_requires_some_source(tmp_path: Path):
    cp = run_fixctl(tmp_path, "init")
    assert cp.returncode == 1
    assert "nothing to load" in cp.stderr

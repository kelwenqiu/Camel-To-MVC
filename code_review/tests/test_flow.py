"""End-to-end workflow tests: prepare -> plan -> claim -> sync -> finalize (via reviewctl CLI)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

import conftest
from conftest import (
    line_text,
    load_plan_file,
    make_finding,
    make_result,
    prepare_and_plan,
    read_lines,
    run_cli,
    scope_payload,
    write_result,
)

from security_review.config import load_config
from security_review.util import read_json, read_yaml, write_json, write_yaml


def _plan(ws: Path) -> dict[str, Any]:
    return load_plan_file(ws)


def _task(plan: dict[str, Any], task_id: str) -> dict[str, Any]:
    return next(t for t in plan["tasks"] if t["task_id"] == task_id)


def _with_finding(ws: Path, doc: dict[str, Any], *, line: int = 21) -> dict[str, Any]:
    a = doc["scope"]["assessments"][0]
    if a["repo"] == "service-a":
        repo, file = "service-a", "app/main.py"
    else:
        repo, file = "service-b", "src/server.js"
    quote = line_text(ws, f"repos/{repo}/{file}", line)
    doc["findings"].append(
        make_finding(a, repo=repo, file=file, line=line, quote=quote, category="API1:2023", cwe=("CWE-639",))
    )
    a["authorization"]["object_level"] = {"status": "fail", "reason": "fixture: missing ownership check"}
    return doc


# ---------------------------------------------------------------------------
# prepare / plan
# ---------------------------------------------------------------------------


def test_prepare_generates_run_files(workspace: Path):
    cp = run_cli(workspace, "prepare")
    assert cp.returncode == 0, cp.stderr
    assert "API list: generated (6 endpoints)" in cp.stdout
    assert "authorization entry: .opencode/agents/endpoint-reviewer.md" in cp.stdout
    out = workspace / ".security-review"
    manifest = read_json(out / "manifest.json")
    assert manifest["api_list"]["source"] == "generated"
    assert manifest["api_list"]["count"] == 6
    assert manifest["authorization_entry"]["file"] == ".opencode/agents/endpoint-reviewer.md"
    assert manifest["authorization_entry"]["filled"] is False
    assert manifest["archived_previous_run"] is None
    assert [r["name"] for r in manifest["repos"]] == ["service-a", "service-b"]
    canonical = read_yaml(out / "scope" / "current-api-list.yaml")
    assert canonical["source"] == "generated"
    assert len(canonical["endpoints"]) == 6
    assert all(e["risk_score"] is not None and e["priority"] in ("high", "medium", "low") for e in canonical["endpoints"])
    for ep in canonical["endpoints"]:
        assert "instructions" not in ep
    md = (out / "scope" / "api-list.md").read_text(encoding="utf-8")
    assert "API Review List" in md
    assert "instruction:" not in md
    assert "repo: `service-a`" in md
    assert "without code evidence it must not be marked pass" in md


def test_prepare_archives_previous_run(workspace: Path):
    prepare_and_plan(workspace)
    old_run = read_json(workspace / ".security-review" / "manifest.json")["run_id"]
    cp = run_cli(workspace, "prepare")
    assert cp.returncode == 0, cp.stderr
    manifest = read_json(workspace / ".security-review" / "manifest.json")
    assert manifest["run_id"] != old_run
    assert manifest["archived_previous_run"] == f".security-review/archive/{old_run}"
    archive = workspace / ".security-review" / "archive" / old_run
    assert (archive / "manifest.json").exists()
    assert (archive / "work" / "plan.json").exists()
    assert (archive / "scope" / "current-api-list.yaml").exists()
    assert not (workspace / ".security-review" / "work" / "plan.json").exists(), "the old plan should be moved into the archive"


def test_plan_requires_scope_assessment(workspace: Path):
    cp = run_cli(workspace, "prepare")
    assert cp.returncode == 0, cp.stderr
    cp = run_cli(workspace, "plan")
    assert cp.returncode == 2
    assert "Scope assessment missing" in cp.stderr
    cp = run_cli(workspace, "plan", "--allow-missing-scope")
    assert cp.returncode == 0, cp.stderr
    plan = _plan(workspace)
    assert len(plan["tasks"]) == 3
    assert all(t["state"] == "pending" for t in plan["tasks"])
    assert all(t["endpoint_count"] == 2 for t in plan["tasks"])
    assert all((workspace / t["prompt_path"]).exists() for t in plan["tasks"])
    assert all((workspace / t["result_path"]).parent.is_dir() for t in plan["tasks"])


def test_plan_rejects_invalid_scope(workspace: Path):
    cp = run_cli(workspace, "prepare")
    assert cp.returncode == 0
    cfg = load_config(workspace)
    api = read_yaml(workspace / ".security-review" / "scope" / "current-api-list.yaml")
    write_json(
        workspace / ".security-review" / "scope" / "scope-assessment.json",
        scope_payload(cfg, api, endpoints_in_scope=99),
    )
    cp = run_cli(workspace, "plan")
    assert cp.returncode == 2
    assert "Scope assessment failed validation" in cp.stderr


def test_plan_task_prompt_contains_authorization_entry_reference_and_evidence_rule(workspace: Path):
    prepare_and_plan(workspace)
    plan = _plan(workspace)
    prompt = (workspace / plan["tasks"][0]["prompt_path"]).read_text(encoding="utf-8")
    task = plan["tasks"][0]
    assert task["task_id"] in prompt
    assert plan["run_id"] in prompt
    for eid in task["endpoint_ids"]:
        assert eid in prompt
    assert ".opencode/agents/endpoint-reviewer.md" in prompt
    assert "Project Authorization Notes (filled in by user)" in prompt
    assert "### Review instructions" not in prompt
    assert "A pass without evidence is invalid" in prompt
    assert "validate --file" in prompt


def test_prepare_with_provided_api_list(workspace: Path):
    (workspace / "examples").mkdir()
    (workspace / "examples" / "api.yaml").write_text(
        "- repo: service-b\n  method: GET\n  path: /api/users\n  handler: listUsers\n"
        "- repo: service-a\n  method: GET\n  path: /health\n"
        "- repo: service-a\n  method: GET\n  path: /v1/items/search\n",
        encoding="utf-8",
    )
    cp = run_cli(workspace, "prepare", "--api-list", "examples/api.yaml")
    assert cp.returncode == 0, cp.stderr
    assert "API list: provided (3 endpoints)" in cp.stdout
    manifest = read_json(workspace / ".security-review" / "manifest.json")
    assert manifest["api_list"]["source"] == "provided"
    assert manifest["api_list"]["input_file"] == "examples/api.yaml"
    cfg = load_config(workspace)
    api = read_yaml(workspace / ".security-review" / "scope" / "current-api-list.yaml")
    assert api["source"] == "provided"
    assert len(api["endpoints"]) == 3
    write_json(
        workspace / ".security-review" / "scope" / "scope-assessment.json",
        scope_payload(cfg, api, source="provided"),
    )
    cp = run_cli(workspace, "plan")
    assert cp.returncode == 0, cp.stderr
    plan = _plan(workspace)
    assert len(plan["tasks"]) == 2
    assert all(t["repo"] in ("service-a", "service-b") for t in plan["tasks"])


def test_prepare_rejects_api_list_outside_workspace(workspace: Path):
    cp = run_cli(workspace, "prepare", "--api-list", "../outside.yaml")
    assert cp.returncode == 2
    assert "must be inside the workspace" in cp.stderr


def test_repo_less_api_list_generates_review_list_and_claim_tasks(workspace: Path):
    (workspace / "incoming.yaml").write_text(
        "- method: GET\n  path: /api/users\n  handler: listUsers\n"
        "- method: GET\n  path: /health\n  handler: health\n",
        encoding="utf-8",
    )
    cp = run_cli(workspace, "prepare", "--api-list", "incoming.yaml")
    assert cp.returncode == 0, cp.stderr
    api = read_yaml(workspace / ".security-review" / "scope" / "current-api-list.yaml")
    assert {ep["path"]: ep["repo"] for ep in api["endpoints"]} == {
        "/api/users": "service-b",
        "/health": "service-a",
    }
    md = (workspace / ".security-review" / "scope" / "api-list.md").read_text(encoding="utf-8")
    assert "## Review List (by repository)" in md
    assert "repo: `service-b`" in md
    assert "instruction" not in md
    cfg = load_config(workspace)
    write_json(
        workspace / ".security-review" / "scope" / "scope-assessment.json",
        scope_payload(cfg, api, source="provided"),
    )
    cp = run_cli(workspace, "plan")
    assert cp.returncode == 0, cp.stderr
    plan = _plan(workspace)
    assert {t["repo"] for t in plan["tasks"]} == {"service-a", "service-b"}
    for task in plan["tasks"]:
        prompt = (workspace / task["prompt_path"]).read_text(encoding="utf-8")
        assert "repo (repo name)" in prompt
        assert task["repo"] in prompt
        for eid in task["endpoint_ids"]:
            assert eid in prompt

    cp = run_cli(workspace, "claim", "--limit", "10", "--json")
    assert cp.returncode == 0, cp.stderr
    payload = json.loads(cp.stdout)
    assert payload["tasks"]
    for task in payload["tasks"]:
        assert task["endpoints"], "claim output should include the repo + endpoint details from the review list"
        assert all(ep["repo"] in ("service-a", "service-b") for ep in task["endpoints"])
        assert all(ep["method"] and ep["path"] for ep in task["endpoints"])

    cp = run_cli(workspace, "claim", "--limit", "10")
    assert cp.returncode == 0


def test_unresolved_repo_blocks_plan_until_scope_resolves(workspace: Path):
    (workspace / "incoming.yaml").write_text("- method: GET\n  path: /not/in/any/repo\n", encoding="utf-8")
    cp = run_cli(workspace, "prepare", "--api-list", "incoming.yaml")
    assert cp.returncode == 0, cp.stderr
    api = read_yaml(workspace / ".security-review" / "scope" / "current-api-list.yaml")
    assert api["endpoints"][0]["repo"] == ""
    manifest = read_json(workspace / ".security-review" / "manifest.json")
    assert any("api-scope-analyst" in w for w in manifest["api_list"]["warnings"])
    cp = run_cli(workspace, "plan", "--allow-missing-scope")
    assert cp.returncode == 2
    assert "not matched to a repository" in cp.stderr


# ---------------------------------------------------------------------------
# claim / release / stale reclaim
# ---------------------------------------------------------------------------


def test_claim_respects_limit_and_cap(workspace: Path):
    prepare_and_plan(workspace)
    cp = run_cli(workspace, "claim", "--limit", "10", "--json")
    assert cp.returncode == 0, cp.stderr
    payload = json.loads(cp.stdout)
    assert len(payload["tasks"]) == 3, "concurrency cap is 3, so claiming 10 yields only 3 tasks"
    assert all(t["state"] == "dispatched" and t["attempts"] == 1 for t in payload["tasks"])
    assert payload["counts"]["dispatched"] == 3

    cp = run_cli(workspace, "claim", "--limit", "10")
    assert cp.returncode == 0
    assert "NO TASKS TO CLAIM" in cp.stdout


def test_claim_partial_batches(workspace: Path):
    prepare_and_plan(workspace)
    cp = run_cli(workspace, "claim", "--limit", "2")
    assert cp.returncode == 0, cp.stderr
    assert cp.stdout.count("- task-") == 2
    cp = run_cli(workspace, "claim", "--limit", "10")
    assert cp.returncode == 0
    assert cp.stdout.count("- task-") == 1
    plan = _plan(workspace)
    assert plan["counts"]["dispatched"] == 3


def test_claim_minimum_one_task(workspace: Path):
    prepare_and_plan(workspace)
    cp = run_cli(workspace, "claim", "--limit", "0")
    assert cp.returncode == 0
    assert cp.stdout.count("- task-") == 1


def test_release_task(workspace: Path):
    prepare_and_plan(workspace)
    run_cli(workspace, "claim", "--limit", "1")
    cp = run_cli(workspace, "release", "task-001", "--reason", "launch failed")
    assert cp.returncode == 0, cp.stderr
    assert "RELEASED task-001 -> pending (attempts=0)" in cp.stdout
    task = _task(_plan(workspace), "task-001")
    assert task["state"] == "pending"
    assert task["attempts"] == 0
    assert task["last_error"] == "launch failed"

    cp = run_cli(workspace, "release", "task-001")
    assert cp.returncode == 2
    assert "nothing to release" in cp.stderr
    cp = run_cli(workspace, "release", "task-999")
    assert cp.returncode == 2
    assert "unknown task" in cp.stderr


def test_reclaim_stale_tasks(workspace: Path):
    prepare_and_plan(workspace)
    run_cli(workspace, "claim", "--limit", "1")
    plan_path = workspace / ".security-review" / "work" / "plan.json"
    plan = read_json(plan_path)
    _task(plan, "task-001")["dispatched_at"] = "2020-01-01T00:00:00Z"
    write_json(plan_path, plan)

    # Without --reclaim-stale, the stale dispatched task stays locked.
    cp = run_cli(workspace, "claim", "--limit", "10")
    assert cp.returncode == 0
    assert cp.stdout.count("- task-") == 2
    assert _task(_plan(workspace), "task-001")["state"] == "dispatched"

    # With --reclaim-stale it returns to pending and is picked again.
    cp = run_cli(workspace, "claim", "--reclaim-stale", "--limit", "10")
    assert cp.returncode == 0
    assert cp.stdout.count("- task-") == 1
    task = _task(_plan(workspace), "task-001")
    assert task["state"] == "dispatched"
    assert task["attempts"] == 2


# ---------------------------------------------------------------------------
# sync / retry / failed
# ---------------------------------------------------------------------------


def test_sync_invalid_then_retry_then_done(workspace: Path):
    prepare_and_plan(workspace)
    run_cli(workspace, "claim", "--limit", "1")
    doc = make_result(workspace, "task-001")
    doc["run_id"] = "run-wrong"
    write_result(workspace, "task-001", doc)

    cp = run_cli(workspace, "sync")
    assert cp.returncode == 0
    task = _task(_plan(workspace), "task-001")
    assert task["state"] == "needs_fix"
    assert task["attempts"] == 1
    assert task["validation"]["valid"] is False
    assert task["last_validation_errors"]

    # Claiming again re-dispatches the needs_fix task for a second attempt
    # (pending tasks are chosen first, then retries, within the concurrency cap).
    cp = run_cli(workspace, "claim", "--limit", "10", "--json")
    assert cp.returncode == 0, cp.stderr
    payload = json.loads(cp.stdout)
    picked = next(t for t in payload["tasks"] if t["task_id"] == "task-001")
    assert picked["attempts"] == 2
    assert picked["needs_fix"] is True
    assert picked["validation_errors"]

    write_result(workspace, "task-001", make_result(workspace, "task-001"))
    cp = run_cli(workspace, "sync", "--json")
    assert cp.returncode == 0, cp.stderr
    payload = json.loads(cp.stdout)
    task = _task(_plan(workspace), "task-001")
    assert task["state"] == "done"
    assert task["validation"]["valid"] is True
    assert any("task-001" in c and "done" in c for c in payload["changes"])


def test_sync_marks_failed_after_max_attempts(workspace: Path):
    prepare_and_plan(workspace)
    run_cli(workspace, "claim", "--limit", "1")
    bad = make_result(workspace, "task-001")
    bad["task_id"] = "wrong"
    write_result(workspace, "task-001", bad)

    run_cli(workspace, "sync")
    assert _task(_plan(workspace), "task-001")["state"] == "needs_fix"
    cp = run_cli(workspace, "claim", "--limit", "10", "--json")
    assert cp.returncode == 0, cp.stderr
    picked = {t["task_id"]: t for t in json.loads(cp.stdout)["tasks"]}
    assert picked["task-001"]["attempts"] == 2 and picked["task-001"]["needs_fix"] is True

    cp = run_cli(workspace, "sync")
    assert cp.returncode == 0
    assert "task-001: failed" in cp.stdout
    task = _task(_plan(workspace), "task-001")
    assert task["state"] == "failed"
    assert task["validation"]["valid"] is False


# ---------------------------------------------------------------------------
# finalize / report / CLI exit codes
# ---------------------------------------------------------------------------


def test_finalize_generates_all_artifacts(workspace: Path):
    prepare_and_plan(workspace)
    write_result(workspace, "task-001", make_result(workspace, "task-001"))
    write_result(workspace, "task-002", make_result(workspace, "task-002"))
    cp = run_cli(workspace, "finalize")
    assert cp.returncode == 0, cp.stderr
    out = workspace / ".security-review" / "out"
    for name in ("report.json", "report.md", "report.html", "findings.csv", "coverage.csv"):
        assert (out / name).exists(), name
    report = read_json(out / "report.json")
    summary = report["summary"]
    assert summary["endpoints_total"] == 6
    assert summary["endpoints_reviewed"] == 4
    assert summary["endpoints_not_reviewed"] == 2
    assert summary["tasks_done"] == 2
    assert summary["findings_total"] == 0
    assert summary["status"] in ("complete_with_limitations", "incomplete")
    gate_ids = {g["id"]: g["status"] for g in report["quality_gates"]}
    assert gate_ids["all_tasks_valid"] == "fail"
    assert gate_ids["all_endpoints_reviewed"] == "fail"
    assert gate_ids["owasp_coverage"] == "fail", "the coverage gate should fail while endpoints remain unreviewed"
    assert gate_ids["authorization_decided"] == "fail"
    assert "policy_complete" not in gate_ids
    assert "policy_gaps" not in report
    assert len(report["authorization_evidence"]) == 6
    reviewed_entries = [e for e in report["authorization_evidence"] if any(d["status"] == "pass" for d in e["dimensions"].values())]
    assert reviewed_entries
    for entry in reviewed_entries:
        for d in entry["dimensions"].values():
            if d["status"] == "pass":
                assert d["evidence"], "a pass must include code evidence"
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "API Security Code Review Report" in md
    assert "What Was Reviewed" in md
    assert "What Was Covered" in md
    assert "Authorization Protections and Code Evidence" in md
    assert "Findings" in md
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "<html" in html.lower() and "sr-" not in html.split("<style")[0].lower()

    cp = run_cli(workspace, "finalize", "--strict")
    assert cp.returncode == 1
    assert "STRICT" in cp.stderr


def test_finalize_reports_findings_and_fail_on(workspace: Path):
    prepare_and_plan(workspace)
    for task_id in ("task-001", "task-002", "task-003"):
        doc = make_result(workspace, task_id)
        if task_id == "task-001":
            doc = _with_finding(workspace, doc)
        write_result(workspace, task_id, doc)
    cp = run_cli(workspace, "finalize")
    assert cp.returncode == 0, cp.stderr
    report = read_json(workspace / ".security-review" / "out" / "report.json")
    assert report["summary"]["findings_total"] == 1
    finding = report["findings"][0]
    assert finding["id"] == "SR-001"
    assert finding["severity"] == "high"
    assert "API1:2023" in finding["categories"]
    assert finding["fingerprint"].startswith("sha256:")
    assert finding["evidence"][0]["quote"]
    assert finding["sources"] == [{"task_id": "task-001", "local_id": "F1"}]

    cp = run_cli(workspace, "finalize", "--fail-on", "high")
    assert cp.returncode == 3
    assert "FAIL-ON high" in cp.stderr
    cp = run_cli(workspace, "finalize", "--fail-on", "critical")
    assert cp.returncode == 0, cp.stderr


def test_findings_are_deduplicated_across_tasks(tmp_path: Path):
    ws = conftest.build_workspace(tmp_path)
    cfg_path = ws / "security-review" / "config.yaml"
    cfg_path.write_text(cfg_path.read_text(encoding="utf-8").replace("endpoints_per_task: 2", "endpoints_per_task: 1"), encoding="utf-8")
    prepare_and_plan(ws)
    plan = _plan(ws)
    assert len(plan["tasks"]) == 6

    doc1 = _with_finding(ws, make_result(ws, "task-001"))
    # Same root cause / same evidence across two tasks -> one merged report finding.
    doc2 = make_result(ws, "task-002")
    a2 = doc2["scope"]["assessments"][0]
    doc2["findings"].append(
        make_finding(
            a2,
            repo="service-a",
            file="app/main.py",
            line=21,
            quote=line_text(ws, "repos/service-a/app/main.py", 21),
            category="API1:2023",
            cwe=("CWE-639",),
            local_id="F1",
        )
    )
    a2["authorization"]["object_level"] = {"status": "fail", "reason": "fixture"}
    write_result(ws, "task-001", doc1)
    write_result(ws, "task-002", doc2)
    cp = run_cli(ws, "finalize")
    assert cp.returncode == 0, cp.stderr
    report = read_json(ws / ".security-review" / "out" / "report.json")
    assert report["summary"]["findings_total"] == 1
    merged = report["findings"][0]
    eids = {t["endpoint_ids"][0] for t in plan["tasks"][:2]}
    assert set(merged["endpoint_ids"]) == eids
    assert {s["task_id"] for s in merged["sources"]} == {"task-001", "task-002"}


def test_validate_cli_exit_codes(workspace: Path):
    prepare_and_plan(workspace)
    result_path = workspace / ".security-review" / "work" / "results" / "task-001.json"
    write_result(workspace, "task-001", make_result(workspace, "task-001"))
    cp = run_cli(workspace, "validate", "--file", str(result_path.relative_to(workspace)), "--task-id", "task-001")
    assert cp.returncode == 0, cp.stderr
    assert "VALID task-001" in cp.stdout

    bad = make_result(workspace, "task-001")
    bad["findings"] = []
    bad["scope"]["assessments"][0]["owasp_api"]["API4:2023"] = "issue_found"
    write_result(workspace, "task-001", bad)
    cp = run_cli(workspace, "validate", "--file", str(result_path.relative_to(workspace)), "--task-id", "task-001", "--json")
    assert cp.returncode == 1
    payload = json.loads(cp.stdout)
    assert payload["valid"] is False
    assert payload["errors"]

    cp = run_cli(workspace, "validate", "--file", str(result_path.relative_to(workspace)), "--task-id", "task-404")
    assert cp.returncode == 2
    assert "unknown task" in cp.stderr


def test_validate_scope_cli(workspace: Path):
    cp = run_cli(workspace, "prepare")
    assert cp.returncode == 0
    cfg = load_config(workspace)
    api = read_yaml(workspace / ".security-review" / "scope" / "current-api-list.yaml")
    scope_path = workspace / ".security-review" / "scope" / "scope-assessment.json"
    write_json(scope_path, scope_payload(cfg, api))
    cp = run_cli(workspace, "validate-scope", "--file", str(scope_path.relative_to(workspace)))
    assert cp.returncode == 0, cp.stderr
    assert "VALID scope assessment (6 endpoints)" in cp.stdout
    write_json(scope_path, scope_payload(cfg, api, endpoints_in_scope=1))
    cp = run_cli(workspace, "validate-scope", "--file", str(scope_path.relative_to(workspace)))
    assert cp.returncode == 1
    assert "INVALID scope assessment" in cp.stderr


def test_status_json(workspace: Path):
    prepare_and_plan(workspace)
    cp = run_cli(workspace, "status", "--json")
    assert cp.returncode == 0, cp.stderr
    payload = json.loads(cp.stdout)
    assert payload["api_list"]["source"] == "generated"
    assert payload["api_list"]["count"] == 6
    assert "policy" not in payload
    assert payload["scope_assessed"] is True
    assert payload["has_plan"] is True
    assert payload["counts"]["pending"] == 3
    assert len(payload["tasks"]) == 3


def test_doctor_on_fixture_workspace(workspace: Path):
    cp = run_cli(workspace, "doctor", "--json")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    payload = json.loads(cp.stdout)
    assert payload["ok"] is True
    statuses = {c["check"]: c["status"] for c in payload["checks"]}
    assert statuses["ontology"] == "pass"
    assert statuses["shacl"] == "pass"
    assert statuses["owasp_catalog"] == "pass"
    assert statuses["schema_vocab_sync"] == "pass"
    assert statuses["prepared_run"] == "warn"
    assert statuses["authorization_entry"] == "warn"
    assert "authorization_rules" not in statuses
    assert "review_instructions" not in statuses

    prepare_and_plan(workspace)
    cp = run_cli(workspace, "doctor")
    assert cp.returncode == 0
    statuses = {c["check"]: c["status"] for c in json.loads(run_cli(workspace, "doctor", "--json").stdout)["checks"]}
    assert statuses["prepared_run"] == "pass"
    assert statuses["scope_assessment"] == "pass"
    assert statuses["authorization_entry"] == "warn"


def test_filled_authorization_entry_is_reported_by_doctor_and_prepare(workspace: Path):
    reviewer = workspace / ".opencode" / "agents" / "endpoint-reviewer.md"
    text = reviewer.read_text(encoding="utf-8")
    assert "<!-- AUTHORIZATION:BEGIN -->" in text and "<!-- AUTHORIZATION:END -->" in text
    filled = text.replace(
        "<!-- Not filled in: describe this project's authorization implementation here (authentication / object-level / function-level / property-level / out-of-repo controls). -->",
        "Authentication: all /api routes validate JWT via requireAuth; function-level: /api/admin/** is role=admin only; object-level: resources are checked against user_id ownership.",
    )
    reviewer.write_text(filled, encoding="utf-8")

    payload = json.loads(run_cli(workspace, "doctor", "--json").stdout)
    statuses = {c["check"]: c["status"] for c in payload["checks"]}
    assert statuses["authorization_entry"] == "pass"

    cp = run_cli(workspace, "prepare")
    assert cp.returncode == 0, cp.stderr
    assert "authorization entry: .opencode/agents/endpoint-reviewer.md (filled in," in cp.stdout
    manifest = read_json(workspace / ".security-review" / "manifest.json")
    assert manifest["authorization_entry"]["filled"] is True
    assert manifest["authorization_entry"]["chars"] > 10

"""Tests for scope-assessment and task-result validation (schema + ontology invariants)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

import conftest
from conftest import line_text, make_finding, make_result, read_lines, scope_payload

from security_review.config import load_config
from security_review.planner import get_task
from security_review.util import read_json, read_yaml
from security_review.validate import validate_result_data, validate_scope_data


@pytest.fixture
def prepared(workspace: Path) -> Path:
    conftest.prepare_and_plan(workspace)
    return workspace


def _validate(ws: Path, task_id: str, doc: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config(ws)
    plan = conftest.load_plan_file(ws)
    task = get_task(plan, task_id)
    api = read_yaml(ws / ".security-review" / "scope" / "current-api-list.yaml")
    return validate_result_data(cfg, plan, task, doc, api_data=api)


def _messages(outcome: dict[str, Any]) -> str:
    return " | ".join(f"{e['path']}: {e['message']}" for e in outcome["errors"])


def _with_finding(ws: Path, doc: dict[str, Any]) -> dict[str, Any]:
    """Attach one valid finding (API1:2023 on the first assessment's repo)."""
    a = doc["scope"]["assessments"][0]
    if a["repo"] == "service-a":
        repo, file, line = "service-a", "app/main.py", 21
    else:
        repo, file, line = "service-b", "src/server.js", 13
    quote = line_text(ws, f"repos/{repo}/{file}", line)
    finding = make_finding(
        a,
        repo=repo,
        file=file,
        line=line,
        quote=quote,
        category="API1:2023",
        cwe=("CWE-639",),
    )
    doc["findings"].append(finding)
    a["authorization"]["object_level"] = {"status": "fail", "reason": "missing ownership check"}
    return doc


# ---------------------------------------------------------------------------
# Baseline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("task_id", ["task-001", "task-002", "task-003"])
def test_minimal_result_is_valid(prepared: Path, task_id: str):
    doc = make_result(prepared, task_id)
    outcome = _validate(prepared, task_id, doc)
    assert outcome["valid"], outcome["errors"]
    assert outcome["warnings"] == []


def test_result_with_finding_is_valid(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    outcome = _validate(prepared, "task-001", doc)
    assert outcome["valid"], outcome["errors"]


# ---------------------------------------------------------------------------
# Structural / schema errors
# ---------------------------------------------------------------------------


def test_run_id_mismatch(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["run_id"] = "run-other"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "run_id" in _messages(outcome)


def test_task_id_mismatch(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["task_id"] = "task-002"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "task_id" in _messages(outcome)


def test_unknown_schema_version(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["schema_version"] = "2.0"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]


def test_extra_top_level_property_rejected(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["extra"] = "not allowed"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert any(e["path"] == "$" for e in outcome["errors"])


def test_reviewer_agent_must_be_endpoint_reviewer(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["reviewer"]["agent"] = "someone-else"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]


def test_missing_owasp_category_key(prepared: Path):
    doc = make_result(prepared, "task-001")
    del doc["scope"]["assessments"][0]["owasp_web"]["A10:2025"]
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert any("A10:2025" in e["message"] or "A10:2025" in e["path"] for e in outcome["errors"])


def test_invalid_finding_severity(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    doc["findings"][0]["severity"] = "urgent"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]


# ---------------------------------------------------------------------------
# Assessment coverage invariants
# ---------------------------------------------------------------------------


def test_missing_endpoint_assessment(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["assessments"].pop()
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "missing endpoint assessments" in _messages(outcome)


def test_duplicate_endpoint_assessment(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["assessments"].append(copy.deepcopy(doc["scope"]["assessments"][0]))
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "duplicate endpoint assessment" in _messages(outcome)


def test_assessment_endpoint_outside_task(prepared: Path):
    doc = make_result(prepared, "task-001")
    other = make_result(prepared, "task-002")["scope"]["assessments"][0]
    doc["scope"]["assessments"].append(other)
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "not in this task's scope" in _messages(outcome)


def test_assessment_method_path_mismatch(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["assessments"][0]["path"] = "/v1/items/other"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "expected" in _messages(outcome)


def test_reviewed_with_not_assessed_coverage(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["assessments"][0]["owasp_api"]["API4:2023"] = "not_assessed"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "not_assessed" in _messages(outcome)


def test_reviewed_with_not_assessed_auth_dimension(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["assessments"][0]["authorization"]["property_level"]["status"] = "not_assessed"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "not_assessed" in _messages(outcome)


def test_not_applicable_requires_coverage_notes(prepared: Path):
    doc = make_result(prepared, "task-001")
    a = doc["scope"]["assessments"][0]
    a["owasp_api"]["API7:2023"] = "not_applicable"
    a["coverage_notes"] = []
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "coverage_notes" in _messages(outcome)


def test_not_reviewed_cannot_claim_results(prepared: Path):
    doc = make_result(prepared, "task-001")
    a = doc["scope"]["assessments"][0]
    a["review_status"] = "not_reviewed"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "contains assessed conclusions" in _messages(outcome)


def test_partial_allows_checked_items(prepared: Path):
    doc = make_result(prepared, "task-001")
    a = doc["scope"]["assessments"][0]
    a["review_status"] = "partial"
    a["owasp_api"]["API4:2023"] = "not_assessed"
    a["authorization"]["property_level"] = {"status": "not_assessed", "reason": "relevant code not read"}
    outcome = _validate(prepared, "task-001", doc)
    assert outcome["valid"], outcome["errors"]


# ---------------------------------------------------------------------------
# Finding <-> coverage consistency
# ---------------------------------------------------------------------------


def test_issue_found_without_finding(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["assessments"][0]["owasp_api"]["API4:2023"] = "issue_found"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "no finding in findings matches that category and endpoint" in _messages(outcome)


def test_finding_category_not_marked_issue_found(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    doc["scope"]["assessments"][0]["owasp_api"]["API1:2023"] = "checked_no_issue"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "not marked issue_found" in _messages(outcome)


def test_auth_fail_without_finding(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["assessments"][0]["authorization"]["object_level"] = {"status": "fail", "reason": "privilege escalation"}
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "no finding references that endpoint" in _messages(outcome)


def test_auth_pass_without_evidence_rejected(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["assessments"][0]["authorization"]["authentication"] = {
        "status": "pass",
        "reason": "claims auth middleware but gives no evidence",
    }
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "provides no code evidence" in _messages(outcome)


def test_auth_pass_with_invalid_evidence_rejected(prepared: Path):
    doc = make_result(prepared, "task-001")
    dim = doc["scope"]["assessments"][0]["authorization"]["object_level"]
    dim["evidence"][0]["quote"] = "this quote does not exist"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "quote does not appear" in _messages(outcome)


def test_auth_pass_with_valid_evidence_accepted(prepared: Path):
    doc = make_result(prepared, "task-001")
    outcome = _validate(prepared, "task-001", doc)
    assert outcome["valid"], outcome["errors"]


def test_duplicate_local_id(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    dup = copy.deepcopy(doc["findings"][0])
    doc["findings"].append(dup)
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "duplicate local_id" in _messages(outcome)


def test_finding_endpoint_outside_task(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    doc["findings"][0]["endpoint_ids"] = ["ep-not-in-task"]
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "not in this task's scope" in _messages(outcome)


# ---------------------------------------------------------------------------
# Evidence verification
# ---------------------------------------------------------------------------


def test_evidence_quote_mismatch(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    doc["findings"][0]["evidence"][0]["quote"] = "this line does not exist in the file"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "quote does not appear" in _messages(outcome)


def test_evidence_line_out_of_range(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    ev = doc["findings"][0]["evidence"][0]
    ev["line_start"] = 999
    ev["line_end"] = 999
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "Evidence line range out of bounds" in _messages(outcome)


def test_evidence_rejects_secret_files(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    ev = doc["findings"][0]["evidence"][0]
    (prepared / "repos" / "service-a" / ".env").write_text("SECRET_TOKEN=abc\n", encoding="utf-8")
    ev["file"] = ".env"
    ev["line_start"] = 1
    ev["line_end"] = 1
    ev["quote"] = "SECRET_TOKEN=abc"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "likely secret file" in _messages(outcome)


def test_evidence_missing_file(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    doc["findings"][0]["evidence"][0]["file"] = "app/nope.py"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "Evidence file does not exist or is unreadable" in _messages(outcome)


def test_evidence_unknown_repo(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    doc["findings"][0]["evidence"][0]["repo"] = "unknown-repo"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "Evidence repository is not configured" in _messages(outcome)


def test_evidence_range_too_large(prepared: Path):
    big = prepared / "repos" / "service-a" / "app" / "big.py"
    lines = [f"line_{i} = {i}" for i in range(1, 261)]
    big.write_text("\n".join(lines) + "\n", encoding="utf-8")
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    ev = doc["findings"][0]["evidence"][0]
    ev["file"] = "app/big.py"
    ev["line_start"] = 1
    ev["line_end"] = 252
    ev["quote"] = "line_1 = 1"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]
    assert "line range is too large" in _messages(outcome)


def test_evidence_traversal_path_rejected(prepared: Path):
    doc = _with_finding(prepared, make_result(prepared, "task-001"))
    ev = doc["findings"][0]["evidence"][0]
    ev["file"] = "../service-b/src/server.js"
    ev["quote"] = "x"
    outcome = _validate(prepared, "task-001", doc)
    assert not outcome["valid"]


# ---------------------------------------------------------------------------
# Warnings
# ---------------------------------------------------------------------------


def test_empty_limitations_warn(prepared: Path):
    doc = make_result(prepared, "task-001")
    doc["scope"]["limitations"] = []
    outcome = _validate(prepared, "task-001", doc)
    assert outcome["valid"]
    warn_paths = {w["path"] for w in outcome["warnings"]}
    assert "$.scope.limitations" in warn_paths


# ---------------------------------------------------------------------------
# Scope assessment validation
# ---------------------------------------------------------------------------


def _scope_check(ws: Path, doc: dict[str, Any], api_override: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = load_config(ws)
    api = api_override or read_yaml(ws / ".security-review" / "scope" / "current-api-list.yaml")
    return validate_scope_data(cfg, doc, api)


def test_scope_valid(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    outcome = _scope_check(prepared, scope_payload(cfg, api))
    assert outcome["valid"], outcome["errors"]


def test_scope_source_mismatch(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    outcome = _scope_check(prepared, scope_payload(cfg, api, source="provided"))
    assert not outcome["valid"]
    assert "api_list_source" in _messages(outcome)


def test_scope_endpoint_count_mismatch(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    outcome = _scope_check(prepared, scope_payload(cfg, api, endpoints_in_scope=99))
    assert not outcome["valid"]
    assert "endpoints_in_scope" in _messages(outcome)


def test_scope_missing_configured_repo(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    outcome = _scope_check(prepared, scope_payload(cfg, api, repos_reviewed=["service-a"]))
    assert not outcome["valid"]
    assert "missing repositories" in _messages(outcome)


def test_scope_rejects_unresolved_endpoint_repo(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    api["endpoints"][0]["repo"] = ""
    outcome = _scope_check(prepared, scope_payload(cfg, api), api)
    assert not outcome["valid"]
    assert "not yet matched to a repository" in _messages(outcome)


def test_scope_unknown_repo(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    outcome = _scope_check(prepared, scope_payload(cfg, api, repos_reviewed=["service-a", "service-b", "ghost"]))
    assert not outcome["valid"]
    assert "unconfigured repositories" in _messages(outcome)


def test_scope_duplicate_repo(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    outcome = _scope_check(prepared, scope_payload(cfg, api, repos_reviewed=["service-a", "service-a", "service-b"]))
    assert not outcome["valid"]
    assert "duplicate repositories" in _messages(outcome)


def test_scope_generated_may_add_and_remove(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    changes = {
        "added": [{"repo": "service-a", "method": "GET", "path": "/new", "reason": "added by scanner"}],
        "removed": [{"repo": "service-a", "method": "GET", "path": "/gone", "reason": "false positive"}],
        "corrected": [],
    }
    outcome = _scope_check(prepared, scope_payload(cfg, api, changes=changes))
    assert outcome["valid"], outcome["errors"]


def test_scope_provided_forbids_add_and_remove(prepared: Path):
    cfg = load_config(prepared)
    api = read_yaml(prepared / ".security-review" / "scope" / "current-api-list.yaml")
    base = {"added": [], "removed": [], "corrected": []}
    added = {**base, "added": [{"repo": "service-a", "method": "GET", "path": "/new", "reason": "added"}]}
    provided_api = {**api, "source": "provided"}
    outcome = _scope_check(prepared, scope_payload(cfg, provided_api, source="provided", changes=added), provided_api)
    assert not outcome["valid"]
    assert "must not add endpoints" in _messages(outcome)

    removed = {**base, "removed": [{"repo": "service-a", "method": "GET", "path": "/health", "reason": "removed"}]}
    outcome = _scope_check(prepared, scope_payload(cfg, provided_api, source="provided", changes=removed), provided_api)
    assert not outcome["valid"]
    assert "must not remove endpoints" in _messages(outcome)

    corrected = {
        **base,
        "corrected": [
            {
                "repo": "service-a",
                "method": "GET",
                "path": "/health",
                "field": "handler",
                "from": "",
                "to": "health",
                "reason": "add location details",
            }
        ],
    }
    outcome = _scope_check(prepared, scope_payload(cfg, provided_api, source="provided", changes=corrected), provided_api)
    assert outcome["valid"], outcome["errors"]

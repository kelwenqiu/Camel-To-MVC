"""Ontology / catalog / schema consistency tests and shipped demo-report checks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from conftest import ROOT

from security_review.constants import ALL_CATEGORY_IDS, API_CATEGORY_IDS, AUTH_DIMENSIONS, WEB_CATEGORY_IDS
from security_review.util import read_json, read_yaml
from security_review.validate import schema_errors

REQUIRED_CATALOG_FIELDS = (
    "name",
    "focus",
    "endpoint_questions",
    "code_signals",
    "review_evidence",
    "not_applicable_when",
)
OPTIONAL_MAPPING_FIELDS = ("maps_to",)


def test_owasp_catalog_has_twenty_complete_categories():
    catalog = read_yaml(ROOT / "ontology" / "owasp-catalog.yaml")
    api = catalog["taxonomies"]["owasp_api_2023"]["categories"]
    web = catalog["taxonomies"]["owasp_top10_2025"]["categories"]
    assert list(api.keys()) == API_CATEGORY_IDS
    assert list(web.keys()) == WEB_CATEGORY_IDS
    for section in (api, web):
        for cid, entry in section.items():
            for field in REQUIRED_CATALOG_FIELDS:
                assert field in entry, f"{cid} missing {field}"
                value = entry[field]
                assert value not in (None, "", [], {}), f"{cid}.{field} is empty"
            for field in OPTIONAL_MAPPING_FIELDS:
                assert field in entry, f"{cid} missing {field}"
                assert isinstance(entry[field], list), f"{cid}.{field} must be a list (may be empty)"
                assert set(entry[field]) <= set(ALL_CATEGORY_IDS), f"{cid}.{field} contains unknown categories"
    # The two taxonomies should have cross-mappings (a few Web categories may have no API Top 10 2023 counterpart).
    assert sum(1 for section in (api, web) for entry in section.values() if entry["maps_to"]) >= 15


def test_ontology_ttl_parses_and_declares_core_classes():
    rdflib = pytest.importorskip("rdflib")
    g = rdflib.Graph()
    g.parse(ROOT / "ontology" / "review-ontology.ttl", format="turtle")
    assert len(g) > 300
    srr = rdflib.Namespace("urn:srr:")
    for cls in (
        "Workspace",
        "Repository",
        "Endpoint",
        "CodeLocation",
        "AuthorizationDimension",
        "OWASPCategory",
        "ReviewRun",
        "ScopeAssessment",
        "ReviewTask",
        "TaskResult",
        "EndpointAssessment",
        "CoverageClaim",
        "Finding",
        "Evidence",
        "Recommendation",
        "Limitation",
        "ReviewReport",
    ):
        assert (srr[cls], None, None) in g, f"ontology is missing class {cls}"


def test_shacl_shapes_parse():
    rdflib = pytest.importorskip("rdflib")
    g = rdflib.Graph()
    g.parse(ROOT / "ontology" / "review-shapes.ttl", format="turtle")
    assert len(g) > 50


def test_jsonld_context_maps_core_terms():
    ctx = read_json(ROOT / "ontology" / "context.jsonld")["@context"]
    assert ctx["srr"] == "urn:srr:"
    for key in ("report_id", "findings", "evidence", "recommendation", "categories", "endpoint_ids", "severity", "confidence"):
        assert key in ctx, f"context is missing {key}"


def test_task_result_schema_matches_controlled_vocab():
    schema = read_json(ROOT / "ontology" / "schemas" / "task-result.schema.json")
    api_enum = schema["$defs"]["finding"]["properties"]["categories"]["items"]["enum"]
    assert set(api_enum) == set(ALL_CATEGORY_IDS)
    assert set(schema["$defs"]["owaspApi"]["required"]) == set(API_CATEGORY_IDS)
    assert set(schema["$defs"]["owaspWeb"]["required"]) == set(WEB_CATEGORY_IDS)
    auth_required = schema["$defs"]["authorization"]["required"]
    assert auth_required == AUTH_DIMENSIONS
    assert set(schema["$defs"]["finding"]["required"]) >= {
        "local_id", "title", "severity", "confidence", "categories", "cwe",
        "endpoint_ids", "description", "impact", "evidence", "recommendation",
    }
    assert set(schema["$defs"]["evidence"]["required"]) == {
        "repo", "file", "line_start", "line_end", "quote", "explanation",
    }
    assert set(schema["$defs"]["recommendation"]["required"]) == {"summary", "steps", "verification"}
    assert schema["$defs"]["authStatus"]["enum"] == ["pass", "fail", "not_applicable", "not_assessed"]
    assert "evidence" in schema["$defs"]["authDimension"]["properties"]
    assert "policy_gaps" not in schema["required"]
    assert "policyGap" not in schema["$defs"]
    api_schema = read_json(ROOT / "ontology" / "schemas" / "api-list.schema.json")
    assert "instructions" not in api_schema["$defs"]["endpoint"]["properties"]


def test_endpoint_reviewer_has_project_authorization_entry():
    text = (ROOT / ".opencode" / "agents" / "endpoint-reviewer.md").read_text(encoding="utf-8")
    assert "## Project Authorization Notes (filled in by user)" in text
    assert "<!-- AUTHORIZATION:BEGIN -->" in text and "<!-- AUTHORIZATION:END -->" in text
    assert "A `pass` without `evidence` is invalid" in text
    assert "if the notes conflict with the code, the code wins" in text


def test_shipped_demo_report_is_schema_valid_and_complete():
    report_path = ROOT / "examples" / "demo-report" / "report.json"
    assert report_path.exists(), "sample report missing: examples/demo-report/report.json"
    report = read_json(report_path)
    assert schema_errors("report.schema.json", report) == []
    s = report["summary"]
    assert s["endpoints_total"] == 10
    assert s["endpoints_reviewed"] == 10
    assert s["tasks_done"] == 5
    assert s["findings_total"] == len(report["findings"]) >= 10
    assert s["findings_by_severity"]["critical"] >= 1
    assert "policy_status" not in s and "policy_gaps" not in report
    assert report["authorization_evidence"], "the sample report must list authorization conclusions and code evidence per endpoint"
    assert s["authorization_pass_with_evidence"] == s["authorization_pass_total"]
    assert report["scope"]["api_list_source"] == "generated"

    # Every finding carries what the user asked for: what, where, how to fix.
    for f in report["findings"]:
        assert f["id"].startswith("SR-")
        assert f["title"] and f["description"] and f["impact"]
        assert f["evidence"] and all(e["quote"] and e["file"] for e in f["evidence"])
        assert f["recommendation"]["steps"]
        assert f["fingerprint"].startswith("sha256:")

    # Evidence quotes in the merged report must still exist in the shipped repos.
    def _quote_in_repo(ev: dict) -> bool:
        repo_dir = ROOT / "repos" / ev["repo"]
        lines = (repo_dir / ev["file"]).read_text(encoding="utf-8").splitlines()
        region = "\n".join(lines[ev["line_start"] - 1 : ev["line_end"]])
        return " ".join(ev["quote"].split()) in " ".join(region.split())

    for f in report["findings"]:
        for e in f["evidence"]:
            assert _quote_in_repo(e), (f["id"], e["file"])
    for entry in report["authorization_evidence"]:
        for dim, d in entry["dimensions"].items():
            if d["status"] == "pass":
                assert d["evidence"], (entry["endpoint_id"], dim)
            for ev in d.get("evidence") or []:
                assert _quote_in_repo(ev), (entry["endpoint_id"], dim, ev["file"])

    for name in ("report.md", "report.html", "findings.csv", "coverage.csv"):
        p = ROOT / "examples" / "demo-report" / name
        assert p.exists() and p.stat().st_size > 0, name
    md = (ROOT / "examples" / "demo-report" / "report.md").read_text(encoding="utf-8")
    for heading in ("## 1. Executive Summary", "## 2. What Was Reviewed", "## 3. What Was Covered", "## 4. Authorization Protections and Code Evidence", "## 5. Findings"):
        assert heading in md
    html = (ROOT / "examples" / "demo-report" / "report.html").read_text(encoding="utf-8")
    assert "API Security Code Review Report" in html and "<style>" in html


def test_demo_api_list_examples_match_config():
    cfg = yaml.safe_load((ROOT / "security-review" / "config.yaml").read_text(encoding="utf-8"))
    names = {r["name"] for r in cfg["repos"]}
    yaml_list = yaml.safe_load((ROOT / "examples" / "api-list" / "orders-api.yaml").read_text(encoding="utf-8"))
    assert isinstance(yaml_list, list) and len(yaml_list) == 6
    assert {item["repo"] for item in yaml_list} == {"orders-api"}
    assert {"orders-api", "admin-bff"} <= names

    csv_text = (ROOT / "examples" / "api-list" / "all-apis.csv").read_text(encoding="utf-8")
    header = csv_text.splitlines()[0].split(",")
    assert header == ["repo", "method", "path", "handler", "file", "auth_hint"]
    assert len(csv_text.strip().splitlines()) == 11

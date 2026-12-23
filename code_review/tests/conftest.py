"""Shared fixtures and helpers for the ontology security-review test-suite."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from security_review.config import load_config  # noqa: E402
from security_review.constants import API_CATEGORY_IDS, AUTH_DIMENSIONS, WEB_CATEGORY_IDS  # noqa: E402
from security_review.planner import get_task  # noqa: E402
from security_review.util import read_json, read_yaml, write_json  # noqa: E402

SERVICE_A_MAIN = '''"""Fixture service A."""
from fastapi import Depends, FastAPI

app = FastAPI()


def get_current_user():
    return {"id": "u1"}


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/v1/items/{item_id}")
def get_item(item_id: str, user: dict = Depends(get_current_user)):
    return {"id": item_id}


@app.post("/v1/items/{item_id}/buy")
def buy_item(item_id: str, user: dict = Depends(get_current_user)):
    return {"bought": item_id}


@app.get("/v1/items/search")
def search_items(q: str):
    return {"q": q}
'''

SERVICE_B_SERVER = '''// Fixture service B.
const express = require("express");
const { exec } = require("child_process");
const { requireAuth, requireAdmin } = require("./auth");

const app = express();
app.use(express.json());

app.get("/api/users", requireAuth, (req, res) => {
  res.json([]);
});

app.post("/api/admin/export", requireAuth, (req, res) => {
  const format = req.body.format || "csv";
  exec(`echo ${format}`, () => {});
  res.json({ ok: true });
});

app.listen(3000);
'''

CONFIG_YAML = """version: 1
repos:
  - name: service-a
    path: repos/service-a
    description: Fixture Python service
  - name: service-b
    path: repos/service-b
    description: Fixture Node service
review:
  max_concurrent_reviewers: 3
  endpoints_per_task: 2
  max_task_attempts: 2
  stale_task_minutes: 30
  exclude:
    - "**/node_modules/**"
output:
  dir: .security-review
"""


def _copy_support_files(ws: Path) -> None:
    """Copy ontology / agents / plugin so that doctor and planner can run inside tmp workspaces."""
    for name in ("ontology", ".opencode", "plugins"):
        shutil.copytree(ROOT / name, ws / name)


def build_workspace(base: Path) -> Path:
    ws = base / "ws"
    ws.mkdir(parents=True)
    (ws / "security-review").mkdir()
    (ws / "security-review" / "config.yaml").write_text(CONFIG_YAML, encoding="utf-8")

    a = ws / "repos" / "service-a"
    (a / "app").mkdir(parents=True)
    (a / "app" / "__init__.py").write_text("", encoding="utf-8")
    (a / "app" / "main.py").write_text(SERVICE_A_MAIN, encoding="utf-8")
    (a / "app" / "test_main.py").write_text(
        "from fastapi.testclient import TestClient\n\n@app.get('/test-only')\ndef only_test():\n    return {}\n",
        encoding="utf-8",
    )
    (a / ".env").write_text("SECRET_TOKEN=do-not-read\n", encoding="utf-8")
    (a / "requirements.txt").write_text("fastapi==0.115.6\n", encoding="utf-8")
    (a / "node_modules" / "pkg").mkdir(parents=True)
    (a / "node_modules" / "pkg" / "index.js").write_text(
        "app.get('/should-not-appear', (req, res) => res.send('x'));\n", encoding="utf-8"
    )

    b = ws / "repos" / "service-b"
    (b / "src").mkdir(parents=True)
    (b / "src" / "server.js").write_text(SERVICE_B_SERVER, encoding="utf-8")
    (b / "src" / "auth.js").write_text(
        "function requireAuth(req, res, next) { next(); }\nfunction requireAdmin(req, res, next) { next(); }\nmodule.exports = { requireAuth, requireAdmin };\n",
        encoding="utf-8",
    )
    (b / "package.json").write_text('{"name": "service-b", "private": true}\n', encoding="utf-8")

    _copy_support_files(ws)
    return ws


def run_cli(ws: Path, *args: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(SCRIPTS / "reviewctl.py"), "--root", str(ws), *args]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(ws))


def scope_payload(cfg: Any, api: dict[str, Any], *, source: str | None = None, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "@type": "srr:ScopeAssessment",
        "schema_version": "1.0",
        "ontology_version": "1.0.0",
        "api_list_source": source or api.get("source"),
        "repos_reviewed": [r.name for r in cfg.repos],
        "endpoints_in_scope": len(api.get("endpoints", [])),
        "changes": {"added": [], "removed": [], "corrected": []},
        "excluded": [],
        "unresolved": [],
        "coverage_notes": ["fixture scope review"],
        "limitations": ["fixture limitation"],
    }
    data.update(overrides)
    return data


def prepare_and_plan(ws: Path, *, api_list: str | None = None, write_scope: bool = True) -> dict[str, Any]:
    args = ["prepare"]
    if api_list:
        args += ["--api-list", api_list]
    cp = run_cli(ws, *args)
    assert cp.returncode == 0, cp.stderr + cp.stdout
    cfg = load_config(ws)
    api = read_yaml(ws / ".security-review" / "scope" / "current-api-list.yaml")
    if write_scope:
        write_json(ws / ".security-review" / "scope" / "scope-assessment.json", scope_payload(cfg, api))
        cp = run_cli(ws, "plan")
        assert cp.returncode == 0, cp.stderr + cp.stdout
    return api


def load_plan_file(ws: Path) -> dict[str, Any]:
    return read_json(ws / ".security-review" / "work" / "plan.json")


def read_lines(ws: Path, rel_to_ws: str) -> list[str]:
    return (ws / rel_to_ws).read_text(encoding="utf-8").splitlines()


def line_text(ws: Path, rel_to_ws: str, line: int) -> str:
    return read_lines(ws, rel_to_ws)[line - 1]


def fixture_evidence(ws: Path, repo: str) -> dict[str, Any]:
    """A valid code-evidence object pointing into the fixture repo, used for authorization pass."""
    if repo == "service-a":
        file, line, explanation = "app/main.py", 7, "fixture auth dependency"
    else:
        file, line, explanation = "src/server.js", 2, "fixture express app"
    rel = f"repos/{repo}/{file}"
    return {
        "repo": repo,
        "file": file,
        "line_start": line,
        "line_end": line,
        "quote": line_text(ws, rel, line),
        "explanation": explanation,
    }


def make_result(ws: Path, task_id: str) -> dict[str, Any]:
    """Minimal result that satisfies schema + ontology invariants (no findings)."""
    plan = load_plan_file(ws)
    task = get_task(plan, task_id)
    api = read_yaml(ws / ".security-review" / "scope" / "current-api-list.yaml")
    ep_map = {e["id"]: e for e in api["endpoints"]}
    assessments = []
    for eid in task["endpoint_ids"]:
        ep = ep_map[eid]
        entry_file = ep.get("file") or ("app/main.py" if ep["repo"] == "service-a" else "src/server.js")
        evidence = fixture_evidence(ws, ep["repo"])
        assessments.append(
            {
                "endpoint_id": eid,
                "repo": ep["repo"],
                "method": ep["method"],
                "path": ep["path"],
                "review_status": "reviewed",
                "entry": {"file": entry_file, "line": ep.get("line") or 1},
                "summary": "Fixture endpoint reviewed.",
                "files_examined": [{"path": entry_file, "purpose": "entry file"}],
                "authorization": {
                    d: {
                        "status": "pass",
                        "reason": "fixture: control implemented",
                        "evidence": [evidence],
                    }
                    for d in AUTH_DIMENSIONS
                },
                "owasp_api": {c: "checked_no_issue" for c in API_CATEGORY_IDS},
                "owasp_web": {c: "checked_no_issue" for c in WEB_CATEGORY_IDS},
                "coverage_notes": ["All categories checked; nothing found in fixture."],
            }
        )
    return {
        "@type": "srr:EndpointReviewTaskResult",
        "schema_version": "1.0",
        "ontology_version": "1.0.0",
        "run_id": plan["run_id"],
        "task_id": task_id,
        "reviewer": {"agent": "endpoint-reviewer"},
        "generated_at": "2026-12-22T12:00:00Z",
        "scope": {
            "assessments": assessments,
            "excluded": [],
            "limitations": ["static review fixture"],
        },
        "findings": [],
    }


def make_finding(
    assessment: dict[str, Any],
    *,
    repo: str,
    file: str,
    line: int,
    quote: str,
    category: str = "A05:2025",
    severity: str = "high",
    cwe: tuple[str, ...] = ("CWE-77",),
    local_id: str = "F1",
    title: str = "fixture finding",
    line_end: int | None = None,
) -> dict[str, Any]:
    if category.startswith("API"):
        assessment["owasp_api"][category] = "issue_found"
    else:
        assessment["owasp_web"][category] = "issue_found"
    end = line_end or line
    return {
        "local_id": local_id,
        "title": title,
        "severity": severity,
        "confidence": "high",
        "categories": [category],
        "cwe": list(cwe),
        "endpoint_ids": [assessment["endpoint_id"]],
        "description": "fixture description",
        "impact": "fixture impact",
        "evidence": [
            {
                "repo": repo,
                "file": file,
                "line_start": line,
                "line_end": end,
                "quote": quote,
                "explanation": "fixture evidence",
            }
        ],
        "recommendation": {
            "summary": "fixture fix",
            "steps": ["Modify the fixture code"],
            "verification": "fixture verification",
        },
    }


def write_result(ws: Path, task_id: str, doc: dict[str, Any]) -> Path:
    path = ws / ".security-review" / "work" / "results" / f"{task_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return build_workspace(tmp_path)


@pytest.fixture
def cli() -> Callable[..., subprocess.CompletedProcess]:
    return run_cli

"""Tests for API-list normalization/parsing and static endpoint scanning."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import line_text, read_lines  # noqa: F401

from security_review.apilist import (
    api_list_from_obj,
    canonical_api_list,
    endpoint_id,
    find_api_list_input,
    normalize_endpoints,
    normalize_method,
    normalize_path,
    parse_api_list_file,
    priority_for,
    render_api_list_markdown,
    risk_score,
)
from security_review.config import load_config
from security_review.scanner import scan_go, scan_java, scan_js, scan_python, scan_workspace
from security_review.util import ReviewError


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("/v1/orders/<int:id>/", "/v1/orders/{id}"),
        ("/v1/orders/<path:name>", "/v1/orders/{name}"),
        ("/api/users/:id", "/api/users/{id}"),
        (r"/api/users/:id(\d+)?", "/api/users/{id}"),
        ("/api/users/[id]/avatar", "/api/users/{id}/avatar"),
        ("/api/items/{item_id:int}", "/api/items/{item_id}"),
        ("https://example.test/v1/a?x=1#frag", "/v1/a"),
        ("//v1//orders//", "/v1/orders"),
        ("v1/plain", "/v1/plain"),
        ("`/quoted/path`", "/quoted/path"),
    ],
)
def test_normalize_path(raw: str, expected: str):
    assert normalize_path(raw) == expected


def test_normalize_path_empty_rejected():
    with pytest.raises(ReviewError):
        normalize_path("   ")


def test_normalize_method():
    assert normalize_method("*") == "ANY"
    assert normalize_method("all") == "ANY"
    assert normalize_method(" post ") == "POST"
    with pytest.raises(ReviewError, match="unsupported HTTP method"):
        normalize_method("FETCH")


def test_endpoint_id_stable_and_deterministic():
    a = endpoint_id("orders-api", "GET", "/v1/orders/{id}")
    b = endpoint_id("orders-api", "GET", "/v1/orders/{id}")
    c = endpoint_id("orders-api", "POST", "/v1/orders/{id}")
    assert a == b
    assert a != c
    assert a.startswith("ep-")
    assert len(a) == 3 + 10


def test_risk_score_and_priority():
    high = {"method": "POST", "path": "/v1/orders/{id}/refund"}
    low = {"method": "GET", "path": "/health"}
    assert risk_score(high) > risk_score(low)
    assert priority_for(risk_score(high)) == "high"
    assert priority_for(risk_score(low)) == "low"
    assert priority_for(20) == "medium"
    assert priority_for(38) == "high"
    assert priority_for(19) == "low"


def _sample_records():
    return [
        {"method": "GET", "path": "/health", "repo": "service-a", "handler": "health"},
        {"method": "GET", "path": "/v1/items/<int:item_id>", "repo": "service-a", "file": "app/main.py"},
        {"method": "POST", "path": "/api/admin/export", "repo": "service-b", "file": "./src/server.js"},
        {"method": "GET", "path": "/v1/items/search", "repository": "service-a", "file": "app/main.py"},
        {"method": "GET", "path": "/v1/items/search", "repo": "service-a", "handler": "search_items"},
    ]


def test_normalize_endpoints_dedupes_and_sets_metadata(workspace: Path):
    cfg = load_config(workspace)
    eps, warnings = normalize_endpoints(_sample_records(), cfg, "provided")
    assert len(eps) == 4, "duplicate service-a GET /v1/items/search should be merged"
    assert any("duplicate endpoint merged" in w for w in warnings)
    search = next(e for e in eps if e["path"] == "/v1/items/search")
    assert search["handler"] == "search_items"
    assert all("risk_score" in e and e["priority"] in ("high", "medium", "low") for e in eps)
    item = next(e for e in eps if e["path"] == "/v1/items/{item_id}")
    assert item["file"] == "app/main.py"
    export = next(e for e in eps if e["path"] == "/api/admin/export")
    assert export["file"] == "src/server.js"


def test_render_api_list_markdown_lists_repo_and_endpoint(workspace: Path):
    cfg = load_config(workspace)
    eps, _ = normalize_endpoints(
        [{"repo": "service-b", "method": "POST", "path": "/api/admin/export", "handler": "exportAll", "file": "src/server.js"}],
        cfg,
        "provided",
    )
    assert "instructions" not in eps[0]
    md = render_api_list_markdown({"source": "provided", "endpoints": eps})
    assert "API Review List (repo name + endpoint)" in md
    assert "repo: `service-b`" in md
    assert "POST /api/admin/export" in md
    assert "instruction" not in md
    assert "endpoint-reviewer.md" in md


def test_normalize_endpoints_rejects_unknown_repo(workspace: Path):
    cfg = load_config(workspace)
    with pytest.raises(ReviewError, match="not configured in config.yaml"):
        normalize_endpoints([{"repo": "nope", "method": "GET", "path": "/x"}], cfg, "provided")


def test_missing_repo_is_auto_matched_from_repo_folders(workspace: Path):
    cfg = load_config(workspace)
    data, warnings = api_list_from_obj(
        [
            {"method": "GET", "path": "/api/users"},
            {"method": "GET", "path": "/health", "handler": "health"},
        ],
        cfg,
        "incoming.yaml",
    )
    by_path = {ep["path"]: ep for ep in data["endpoints"]}
    assert by_path["/api/users"]["repo"] == "service-b"
    assert by_path["/api/users"]["id"] == endpoint_id("service-b", "GET", "/api/users")
    assert by_path["/health"]["repo"] == "service-a"
    assert any("auto-matched" in w for w in warnings)


def test_unmatched_repo_stays_empty_for_scope_analyst(workspace: Path):
    cfg = load_config(workspace)
    data, warnings = api_list_from_obj([{"method": "GET", "path": "/no/such/route"}], cfg, "incoming.yaml")
    ep = data["endpoints"][0]
    assert ep["repo"] == ""
    assert ep["id"].startswith("ep-")
    assert any("left for api-scope-analyst" in w or "api-scope-analyst" in w for w in warnings)


def test_ambiguous_missing_repo_stays_empty(workspace: Path):
    (workspace / "repos" / "service-a" / "app" / "main.py").write_text(
        (workspace / "repos" / "service-a" / "app" / "main.py").read_text(encoding="utf-8")
        + '\n\n@app.get("/shared/ping")\ndef shared_ping():\n    return {"ok": True}\n',
        encoding="utf-8",
    )
    (workspace / "repos" / "service-b" / "src" / "server.js").write_text(
        (workspace / "repos" / "service-b" / "src" / "server.js").read_text(encoding="utf-8")
        + '\napp.get("/shared/ping", (req, res) => res.json({ ok: true }));\n',
        encoding="utf-8",
    )
    cfg = load_config(workspace)
    data, warnings = api_list_from_obj([{"method": "GET", "path": "/shared/ping"}], cfg, "incoming.yaml")
    assert data["endpoints"][0]["repo"] == ""
    assert any("inconclusive" in w for w in warnings)


def test_normalize_endpoints_rejects_escaping_file(workspace: Path):
    cfg = load_config(workspace)
    with pytest.raises(ReviewError, match="repo-relative path"):
        normalize_endpoints([{"repo": "service-a", "method": "GET", "path": "/x", "file": "../service-b/src/server.js"}], cfg, "provided")


def test_normalize_endpoints_rejects_explicit_id_collision(workspace: Path):
    cfg = load_config(workspace)
    records = [
        {"id": "ep-abcdef1234", "repo": "service-a", "method": "GET", "path": "/a"},
        {"id": "ep-abcdef1234", "repo": "service-a", "method": "GET", "path": "/b"},
    ]
    with pytest.raises(ReviewError, match="duplicate explicit endpoint id"):
        normalize_endpoints(records, cfg, "provided")


def test_normalize_endpoints_rejects_invalid_explicit_id(workspace: Path):
    cfg = load_config(workspace)
    with pytest.raises(ReviewError, match="invalid endpoint id format"):
        normalize_endpoints([{"id": "bad-id", "repo": "service-a", "method": "GET", "path": "/a"}], cfg, "provided")


def test_parse_yaml_csv_md(workspace: Path, tmp_path: Path):
    cfg = load_config(workspace)
    yaml_file = workspace / "api.yaml"
    yaml_file.write_text(
        "- repo: service-a\n  method: GET\n  path: /health\n- repo: service-b\n  method: POST\n  path: /api/admin/export\n",
        encoding="utf-8",
    )
    data, warnings = api_list_from_obj(parse_api_list_file(yaml_file), cfg, "api.yaml")
    assert data["source"] == "provided"
    assert len(data["endpoints"]) == 2
    assert data["source_file"] == "api.yaml"

    csv_file = workspace / "api.csv"
    csv_file.write_text(
        "repo,method,path,handler,file\nservice-a,GET,/v1/items/{item_id},get_item,app/main.py\n",
        encoding="utf-8",
    )
    data, _ = api_list_from_obj(parse_api_list_file(csv_file), cfg, "api.csv")
    assert data["endpoints"][0]["handler"] == "get_item"
    assert data["endpoints"][0]["file"] == "app/main.py"

    md_file = workspace / "api.md"
    md_file.write_text(
        "# list\n\n| repo | method | path | handler |\n|---|---|---|---|\n| service-b | GET | /api/users | listUsers |\n",
        encoding="utf-8",
    )
    data, _ = api_list_from_obj(parse_api_list_file(md_file), cfg, "api.md")
    assert data["endpoints"][0]["path"] == "/api/users"
    assert data["endpoints"][0]["handler"] == "listUsers"

    rendered = render_api_list_markdown(data)
    assert "| service-b | `GET` | `/api/users` | listUsers |" in rendered


def test_parse_unsupported_extension(workspace: Path):
    p = workspace / "api.txt"
    p.write_text("x", encoding="utf-8")
    with pytest.raises(ReviewError, match="unsupported API list file format"):
        parse_api_list_file(p)


def test_find_api_list_input_priority(workspace: Path):
    cfg = load_config(workspace)
    path, origin = find_api_list_input(cfg)
    assert path is None and origin.startswith("no api list found")

    auto = workspace / "api-list.yaml"
    auto.write_text("- repo: service-a\n  method: GET\n  path: /health\n", encoding="utf-8")
    path, origin = find_api_list_input(cfg)
    assert origin == "auto-detect" and path == auto.resolve()

    explicit = workspace / "security-review" / "api-list.yaml"
    explicit.write_text("- repo: service-a\n  method: GET\n  path: /v1/items/search\n", encoding="utf-8")
    path, origin = find_api_list_input(cfg)
    assert origin == "auto-detect" and path == explicit.resolve()

    cli = workspace / "examples" / "cli-list.yaml"
    cli.parent.mkdir()
    cli.write_text("- repo: service-a\n  method: GET\n  path: /health\n", encoding="utf-8")
    path, origin = find_api_list_input(cfg, "examples/cli-list.yaml")
    assert origin == "--api-list" and path == cli.resolve()

    with pytest.raises(ReviewError, match="does not exist"):
        find_api_list_input(cfg, "examples/missing.yaml")


def test_canonical_api_list_rejects_empty():
    class _Cfg:
        repos: list = []
    with pytest.raises(ReviewError, match="contains no usable endpoints"):
        canonical_api_list([], _Cfg(), "generated", None)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Scanner (unit level)
# ---------------------------------------------------------------------------


def test_scan_python_fastapi_and_router_prefix():
    code = '''from fastapi import APIRouter, FastAPI

app = FastAPI()
router = APIRouter(prefix="/v1/billing")

@router.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: str):
    return {}

@router.post("/invoices/{invoice_id}/pay")
def pay_invoice(invoice_id: str):
    return {}

app.include_router(router, prefix="/api")
'''
    hits = scan_python(code, "app/billing.py", "svc", code.splitlines())
    paths = {(h.method, h.path) for h in hits}
    assert ("GET", "/api/v1/billing/invoices/{invoice_id}") in paths
    assert ("POST", "/api/v1/billing/invoices/{invoice_id}/pay") in paths


def test_scan_python_flask_methods_and_fallback():
    code = '''@app.route("/upload", methods=["POST", "PUT"])
def upload():
    return "ok"

@app.get("/health")
def health():
    return "ok"
'''
    hits = scan_python(code, "app/web.py", "svc", code.splitlines())
    got = {(h.method, h.path, h.handler) for h in hits}
    assert ("POST", "/upload", "upload") in got
    assert ("PUT", "/upload", "upload") in got
    assert ("GET", "/health", "health") in got


def test_scan_js_express_with_mount_and_inline_handler():
    code = '''const express = require("express");
const app = express();
const router = express.Router();

router.get("/:id", (req, res) => {
  res.json({});
});

router.post("/:id/refund", requireAuth, (req, res) => {
  res.json({});
});

app.use("/api/v1", router);

app.delete("/admin/cache", requireAdmin, (req, res) => res.send("ok"));
'''
    hits = scan_js(code, "src/server.js", "svc", code.splitlines())
    got = {(h.method, h.path) for h in hits}
    assert ("GET", "/api/v1/{id}") in got
    assert ("POST", "/api/v1/{id}/refund") in got
    assert ("DELETE", "/admin/cache") in got
    refund = next(h for h in hits if h.path == "/api/v1/{id}/refund")
    assert refund.handler == "<inline>"


def test_scan_js_fastify_route_object():
    code = '''fastify.route({
  method: "PATCH",
  url: "/v1/profile/:userId",
  handler: updateProfile
});
'''
    hits = scan_js(code, "src/routes.ts", "svc", code.splitlines())
    assert any(h.method == "PATCH" and h.path == "/v1/profile/{userId}" for h in hits)


def test_scan_go_gin_and_stdlib():
    code = '''package main

func main() {
    r := gin.Default()
    r.GET("/api/v1/orders/:id", getOrder)
    r.POST("/api/v1/orders/:id/refund", refundOrder)
    http.HandleFunc("/healthz", health)
}
'''
    hits = scan_go(code, "main.go", "svc", code.splitlines())
    got = {(h.method, h.path) for h in hits}
    assert ("GET", "/api/v1/orders/{id}") in got
    assert ("POST", "/api/v1/orders/{id}/refund") in got
    assert ("ANY", "/healthz") in got


def test_scan_java_spring_annotations():
    code = '''@RestController
@RequestMapping("/api/v1/users")
public class UserController {
    @GetMapping("/{id}")
    public User get(@PathVariable Long id) { return null; }

    @PostMapping
    public User create() { return null; }

    @PutMapping(path = "/{id}/profile")
    public User update() { return null; }

    @RequestMapping(value = "/bulk", method = RequestMethod.DELETE)
    public void bulk() {}
}
'''
    hits = scan_java(code, "UserController.java", "svc", code.splitlines())
    got = {(h.method, h.path) for h in hits}
    assert ("GET", "/api/v1/users/{id}") in got
    assert ("POST", "/api/v1/users") in got
    assert ("PUT", "/api/v1/users/{id}/profile") in got
    assert ("DELETE", "/api/v1/users/bulk") in got


def test_scan_workspace_skips_node_modules_and_tests(workspace: Path):
    cfg = load_config(workspace)
    records, warnings = scan_workspace(cfg)
    paths = {r["path"] for r in records}
    assert "/should-not-appear" not in paths
    assert "/test-only" not in paths
    assert len(records) == 6
    assert any("service-a" in w for w in warnings)
    assert any("service-b" in w for w in warnings)


def test_scan_workspace_include_tests(workspace: Path):
    raw = (workspace / "security-review" / "config.yaml").read_text(encoding="utf-8")
    raw = raw.replace("  exclude:\n", "  include_tests: true\n  exclude:\n")
    (workspace / "security-review" / "config.yaml").write_text(raw, encoding="utf-8")
    cfg = load_config(workspace)
    records, _ = scan_workspace(cfg)
    assert "/test-only" in {r["path"] for r in records}

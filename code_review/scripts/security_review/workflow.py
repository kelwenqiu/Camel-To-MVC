"""High-level prepare / plan / finalize / doctor workflows."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .apilist import (
    api_list_from_obj,
    canonical_api_list,
    find_api_list_input,
    parse_api_list_file,
    render_api_list_markdown,
)
from .config import ReviewConfig
from .constants import (
    ALL_CATEGORY_IDS,
    API_CATEGORY_IDS,
    AUTH_DIMENSIONS,
    ONTOLOGY_VERSION,
    SCHEMA_VERSION,
    TOOL_VERSION,
    WEB_CATEGORY_IDS,
)
from .planner import build_plan, load_plan, plan_path, print_task_line, write_plan_files
from .report import write_report
from .scanner import scan_workspace
from .util import (
    ReviewError,
    display_path,
    read_json,
    read_yaml,
    sha1_short,
    utc_now,
    write_json,
    write_text,
    write_yaml,
)
from .validate import (
    schema_errors,
    sync_plan,
    validate_scope_data,
)


def scope_dir(cfg: ReviewConfig) -> Path:
    return cfg.output_dir / "scope"


def scope_assessment_path(cfg: ReviewConfig) -> Path:
    return scope_dir(cfg) / "scope-assessment.json"


def manifest_path(cfg: ReviewConfig) -> Path:
    return cfg.output_dir / "manifest.json"


def load_manifest(cfg: ReviewConfig) -> dict[str, Any]:
    path = manifest_path(cfg)
    if not path.exists():
        raise ReviewError("prepare has not been run: manifest.json not found")
    return read_json(path)


AUTH_ENTRY_REL = ".opencode/agents/endpoint-reviewer.md"
AUTH_ENTRY_BEGIN = "<!-- AUTHORIZATION:BEGIN -->"
AUTH_ENTRY_END = "<!-- AUTHORIZATION:END -->"
_AUTH_ENTRY_RE = re.compile(
    r"^[ \t]*<!--\s*AUTHORIZATION:BEGIN\s*-->[ \t]*\r?\n(.*?)^[ \t]*<!--\s*AUTHORIZATION:END\s*-->[ \t]*$",
    re.DOTALL | re.MULTILINE,
)


def authorization_entry_status(cfg: ReviewConfig) -> dict[str, Any]:
    """Read the project-level authorization description users fill in endpoint-reviewer.md."""
    path = cfg.root / AUTH_ENTRY_REL
    if not path.exists():
        return {"status": "fail", "filled": False, "chars": 0, "message": f"Missing {AUTH_ENTRY_REL}"}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return {"status": "fail", "filled": False, "chars": 0, "message": f"Failed to read: {exc}"}
    m = _AUTH_ENTRY_RE.search(text)
    if not m:
        return {
            "status": "fail",
            "filled": False,
            "chars": 0,
            "message": f"{AUTH_ENTRY_REL} is missing the Project Authorization Notes markers ({AUTH_ENTRY_BEGIN} / {AUTH_ENTRY_END})",
        }
    body = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.DOTALL).strip()
    if not body:
        return {
            "status": "warn",
            "filled": False,
            "chars": 0,
            "message": (
                f"The Project Authorization Notes section of {AUTH_ENTRY_REL} is not filled in: reviewers will judge from repository code only; "
                f"describe this project's authorization implementation between {AUTH_ENTRY_BEGIN} and {AUTH_ENTRY_END}"
            ),
        }
    return {
        "status": "pass",
        "filled": True,
        "chars": len(body),
        "message": f"{AUTH_ENTRY_REL} has project authorization notes filled in ({len(body)} characters)",
    }


def _git_info(repo_path: Path) -> dict[str, str]:
    info = {"branch": "", "commit": ""}
    for key, args in (("branch", ["rev-parse", "--abbrev-ref", "HEAD"]), ("commit", ["rev-parse", "HEAD"])):
        try:
            out = subprocess.run(
                ["git", "-C", str(repo_path), *args],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if out.returncode == 0:
                info[key] = out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return info


def _repo_metadata(cfg: ReviewConfig) -> list[dict[str, Any]]:
    repos = []
    for repo in cfg.repos:
        git = _git_info(repo.abs_path)
        repos.append(
            {
                "name": repo.name,
                "path": repo.path,
                "description": repo.description,
                "source": repo.source,
                "url": repo.url,
                "configured_branch": repo.branch,
                "cloned": repo.cloned,
                "branch": git["branch"],
                "commit": git["commit"],
            }
        )
    return repos


def _new_run_id(cfg: ReviewConfig) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    nonce = sha1_short(str(datetime.now(timezone.utc).timestamp()), os.urandom(8).hex(), length=4)
    return f"run-{stamp}-{nonce}"


def _archive_previous_run(cfg: ReviewConfig) -> str | None:
    out = cfg.output_dir
    if not out.exists():
        return None
    prior_id = "unknown"
    mp = manifest_path(cfg)
    if mp.exists():
        try:
            prior_id = str(read_json(mp).get("run_id") or "unknown")
        except ReviewError:
            prior_id = "unknown"
    movable = [p for p in (mp, out / "scope", out / "work", out / "out") if p.exists()]
    if not movable:
        return None
    archive_root = out / "archive" / prior_id
    if archive_root.exists():
        archive_root = out / "archive" / f"{prior_id}-{datetime.now(timezone.utc).strftime('%H%M%S')}"
    archive_root.mkdir(parents=True, exist_ok=True)
    for p in movable:
        shutil.move(str(p), str(archive_root / p.name))
    return display_path(archive_root, cfg.root)


def prepare(cfg: ReviewConfig, api_list_arg: str | None = None) -> dict[str, Any]:
    archived = _archive_previous_run(cfg)
    for d in (scope_dir(cfg), cfg.output_dir / "work" / "tasks", cfg.output_dir / "work" / "results", cfg.output_dir / "out"):
        d.mkdir(parents=True, exist_ok=True)

    repos_meta = _repo_metadata(cfg)
    warnings: list[str] = []
    pending_repos = [repo for repo in cfg.repos if not repo.cloned]
    for repo in pending_repos:
        warnings.append(
            f"Repository {repo.name} ({repo.path}) is not cloned yet; api-scope-analyst must clone it first "
            "(python3 scripts/reviewctl.py sync-repos) using security-review/repo-list.yaml (or .yml/.csv)"
        )

    input_path, origin = find_api_list_input(cfg, api_list_arg)
    if cfg.api_list_path and not cfg.api_list_path.exists() and origin != "config":
        if origin in ("auto-detect", "--api-list"):
            warnings.append(
                f"the api_list path configured in config ({display_path(cfg.api_list_path, cfg.root)}) does not exist; "
                f"using {display_path(input_path, cfg.root) if input_path else 'code generation'} for this run"
            )
    if input_path:
        obj = parse_api_list_file(input_path)
        rel_input = display_path(input_path, cfg.root)
        api_data, norm_warnings = api_list_from_obj(obj, cfg, rel_input, notes=f"Normalized from {rel_input} (origin={origin})")
        warnings.extend(norm_warnings)
        api_source = "provided"
    else:
        scanned, scan_warnings = scan_workspace(cfg)
        warnings.extend(scan_warnings)
        if not scanned:
            if pending_repos:
                pending = ", ".join(f"{repo.name} -> {repo.path}" for repo in pending_repos)
                raise ReviewError(
                    "No API list file found and these repositories are not cloned yet: "
                    f"{pending}. Have api-scope-analyst clone them from security-review/repo-list.yaml "
                    "(or .yml/.csv) with python3 scripts/reviewctl.py sync-repos, then re-run prepare."
                )
            raise ReviewError(
                "No API list file found and code scanning found no endpoint candidates. "
                "Provide an API list via api_list.path in config.yaml, or place a file at security-review/api-list.yaml."
            )
        api_data, norm_warnings = canonical_api_list(
            scanned,
            cfg,
            source="generated",
            source_file=None,
            notes="No API list was found in the repositories; this list was generated by rule-based scanning and must be verified by api-scope-analyst against route registration code.",
        )
        warnings.extend(norm_warnings)
        api_source = "generated"

    canonical_path = scope_dir(cfg) / "current-api-list.yaml"
    header = (
        "# Canonical API review list for this run (generated by reviewctl prepare).\n"
        f"# source: {api_source}; generated_at: {api_data.get('generated_at')}\n"
        "# - source=provided: do not add/remove endpoints; api-scope-analyst may annotate file/handler.\n"
        "# - source=generated: api-scope-analyst must verify against routing code and may correct this file.\n"
    )
    write_yaml(canonical_path, api_data, header=header)
    write_text(scope_dir(cfg) / "api-list.md", render_api_list_markdown(api_data))

    run_id = _new_run_id(cfg)
    now = utc_now()
    auth_entry = authorization_entry_status(cfg)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "ontology_version": ONTOLOGY_VERSION,
        "tool_version": TOOL_VERSION,
        "run_id": run_id,
        "created_at": now,
        "updated_at": now,
        "workspace_root": cfg.root.name,
        "config": {
            "path": display_path(cfg.config_path, cfg.root),
            "max_concurrent_reviewers": cfg.max_concurrent_reviewers,
            "endpoints_per_task": cfg.endpoints_per_task,
            "max_task_attempts": cfg.max_task_attempts,
        },
        "repos": repos_meta,
        "api_list": {
            "source": api_source,
            "origin": origin,
            "input_file": api_data.get("source_file"),
            "canonical_file": f"{cfg.output_rel}/scope/current-api-list.yaml",
            "markdown_file": f"{cfg.output_rel}/scope/api-list.md",
            "count": len(api_data.get("endpoints", [])),
            "warnings": warnings,
        },
        "authorization_entry": {
            "file": AUTH_ENTRY_REL,
            "filled": auth_entry["filled"],
            "chars": auth_entry["chars"],
        },
        "scope_assessment_path": f"{cfg.output_rel}/scope/scope-assessment.json",
        "archived_previous_run": archived,
    }
    write_json(manifest_path(cfg), manifest)

    print(f"run_id: {run_id}")
    print(f"API list: {api_source} ({len(api_data['endpoints'])} endpoints)")
    if api_data.get("source_file"):
        print(f"  input: {api_data['source_file']}")
    print(f"  canonical: {display_path(canonical_path, cfg.root)}")
    print(f"  markdown: {display_path(scope_dir(cfg) / 'api-list.md', cfg.root)}")
    print(
        "authorization entry: "
        + AUTH_ENTRY_REL
        + (" (filled in, %d characters)" % auth_entry["chars"] if auth_entry["filled"] else " (not filled in; reviewers will judge from repository code only)")
    )
    for repo in repos_meta:
        state = "cloned" if repo["cloned"] else "NOT CLONED"
        print(
            f"repo: {repo['name']} | {repo['path']} | {state} | branch={repo['branch'] or '-'} "
            f"| commit={repo['commit'][:10] or '-'}"
        )
    for w in warnings:
        print(f"warning: {w}")
    if archived:
        print(f"archived previous run: {archived}")
    print("next: api-scope-analyst reviews the scope, writes scope-assessment.json; then run: reviewctl plan")
    return manifest


def read_scope_assessment(cfg: ReviewConfig, api_data: dict[str, Any], required: bool = True) -> dict[str, Any] | None:
    path = scope_assessment_path(cfg)
    if not path.exists():
        if required:
            raise ReviewError(
                f"Scope assessment missing: {display_path(path, cfg.root)}. "
                "Have the api-scope-analyst subagent complete the scope review and write that file first (use --allow-missing-scope for debugging)."
            )
        return None
    data = read_json(path)
    outcome = validate_scope_data(cfg, data, api_data)
    if not outcome["valid"]:
        details = "; ".join(f"{err['path']}: {err['message']}" for err in outcome["errors"][:8])
        raise ReviewError(f"Scope assessment failed validation: {details}")
    return data


def plan(cfg: ReviewConfig, allow_missing_scope: bool = False) -> dict[str, Any]:
    manifest = load_manifest(cfg)
    if not (scope_dir(cfg) / "current-api-list.yaml").exists():
        raise ReviewError("current-api-list.yaml is missing; run prepare first")
    api_data = read_yaml(scope_dir(cfg) / "current-api-list.yaml")
    if not isinstance(api_data, dict):
        raise ReviewError("current-api-list.yaml has an invalid format")
    api_errors = schema_errors("api-list.schema.json", api_data)
    if api_errors:
        raise ReviewError(
            "current-api-list.yaml failed Schema validation: "
            + "; ".join(f"{e['path']}: {e['message']}" for e in api_errors[:6])
        )
    scope_assessment = read_scope_assessment(cfg, api_data, required=not allow_missing_scope)
    catalog = read_yaml(cfg.root / "ontology" / "owasp-catalog.yaml") if (cfg.root / "ontology" / "owasp-catalog.yaml").exists() else {}

    plan_data = build_plan(cfg, api_data, manifest)
    write_plan_files(cfg, plan_data, api_data, catalog)
    manifest["scope_assessed"] = bool(scope_assessment)
    manifest["updated_at"] = utc_now()
    write_json(manifest_path(cfg), manifest)

    print(f"plan: {len(plan_data['tasks'])} task(s), {len(api_data['endpoints'])} endpoint(s)")
    print(f"max_concurrent_reviewers: {cfg.max_concurrent_reviewers}")
    print(f"plan file: {display_path(plan_path(cfg), cfg.root)}")
    for task in plan_data["tasks"]:
        print("  " + print_task_line(task))
    return plan_data


def finalize(cfg: ReviewConfig) -> dict[str, Any]:
    manifest = load_manifest(cfg)
    sync_plan(cfg, quiet=False)
    plan_data = load_plan(cfg)
    if not (scope_dir(cfg) / "current-api-list.yaml").exists():
        raise ReviewError("current-api-list.yaml is missing; run prepare first")
    api_data = read_yaml(scope_dir(cfg) / "current-api-list.yaml")
    catalog = read_yaml(cfg.root / "ontology" / "owasp-catalog.yaml") if (cfg.root / "ontology" / "owasp-catalog.yaml").exists() else {}
    scope_assessment = read_scope_assessment(cfg, api_data, required=False)

    report, paths = write_report(cfg, plan_data, api_data, manifest, catalog, scope_assessment)
    plan_data["counts"] = plan_data.get("counts", {})
    manifest["updated_at"] = utc_now()
    write_json(manifest_path(cfg), manifest)

    s = report["summary"]
    print("")
    print(f"report status: {s['status']}")
    print(
        f"endpoints: total={s['endpoints_total']} reviewed={s['endpoints_reviewed']} "
        f"partial={s['endpoints_partial']} not_reviewed={s['endpoints_not_reviewed']}"
    )
    print(f"tasks: done={s['tasks_done']}/{s['tasks_total']} failed={s['tasks_failed']} open={s['tasks_open']}")
    print(
        "findings: total={} (critical {}, high {}, medium {}, low {}, info {})".format(
            s["findings_total"],
            s["findings_by_severity"]["critical"],
            s["findings_by_severity"]["high"],
            s["findings_by_severity"]["medium"],
            s["findings_by_severity"]["low"],
            s["findings_by_severity"]["info"],
        )
    )
    print(f"owasp coverage: {s['owasp_coverage_percent']}% | authorization decided: {s['authorization_decided_percent']}%")
    for key, path in paths.items():
        print(f"{key}: {display_path(path, cfg.root)}")
    return report


def _check_ttl(path: Path, required_classes: list[str] | None = None) -> tuple[bool, str]:
    try:
        from rdflib import Graph, Namespace  # type: ignore

        g = Graph()
        g.parse(path, format="turtle")
        msg = f"{path.name}: {len(g)} triples"
        if required_classes:
            SRR = Namespace("urn:srr:")
            missing = [c for c in required_classes if (SRR[c], None, None) not in g]
            if missing:
                return False, f"{path.name}: missing classes {', '.join(missing)}"
        return True, msg
    except ImportError:
        return True, f"{path.name}: skipping RDF parsing (rdflib not installed)"
    except Exception as exc:  # noqa: BLE001 - diagnostic output
        return False, f"{path.name}: parse failed: {exc}"


def doctor(cfg: ReviewConfig) -> tuple[bool, list[dict[str, str]]]:
    checks: list[dict[str, str]] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"check": name, "status": status, "detail": detail})

    add("config", "pass", display_path(cfg.config_path, cfg.root))
    repo_list_names = [
        name
        for name in ("repo-list.yaml", "repo-list.yml", "repo-list.csv")
        if (cfg.root / "security-review" / name).exists()
    ]
    if repo_list_names:
        remote = [r for r in cfg.repos if r.source.startswith("security-review/repo-list.")]
        files = ", ".join(f"security-review/{name}" for name in repo_list_names)
        add("repo_list", "pass", f"{files} ({len(remote)} repositories)")
    else:
        add("repo_list", "pass", "no security-review/repo-list.yaml/.yml/.csv; repos come from config.yaml")
    for repo in cfg.repos:
        if repo.cloned:
            add(f"repo:{repo.name}", "pass", repo.path)
        else:
            add(
                f"repo:{repo.name}",
                "warn",
                f"{repo.path} (declared in {repo.source}, not cloned yet; "
                "api-scope-analyst clones it with `python3 scripts/reviewctl.py sync-repos`)",
            )
    add("repos_count", "pass" if cfg.repos else "fail", f"{len(cfg.repos)} repositories")

    ontology = cfg.root / "ontology" / "review-ontology.ttl"
    shapes = cfg.root / "ontology" / "review-shapes.ttl"
    if ontology.exists():
        ok, msg = _check_ttl(
            ontology,
            ["Workspace", "Repository", "Endpoint", "Finding", "Evidence", "Recommendation", "ReviewTask", "TaskResult"],
        )
        add("ontology", "pass" if ok else "fail", msg)
    else:
        add("ontology", "fail", "missing ontology/review-ontology.ttl")
    if shapes.exists():
        ok, msg = _check_ttl(shapes)
        add("shacl", "pass" if ok else "fail", msg)
    else:
        add("shacl", "fail", "missing ontology/review-shapes.ttl")

    catalog_path = cfg.root / "ontology" / "owasp-catalog.yaml"
    if catalog_path.exists():
        try:
            cat = read_yaml(catalog_path)
            api_ids = list(cat["taxonomies"]["owasp_api_2023"]["categories"])
            web_ids = list(cat["taxonomies"]["owasp_top10_2025"]["categories"])
            ok = api_ids == API_CATEGORY_IDS and web_ids == WEB_CATEGORY_IDS
            add("owasp_catalog", "pass" if ok else "fail", f"API {len(api_ids)} categories, Web {len(web_ids)} categories")
        except Exception as exc:  # noqa: BLE001
            add("owasp_catalog", "fail", f"parse failed: {exc}")
    else:
        add("owasp_catalog", "fail", "missing ontology/owasp-catalog.yaml")

    schema_dir = cfg.root / "ontology" / "schemas"
    for schema_name in ("api-list.schema.json", "task-result.schema.json", "scope-assessment.schema.json", "report.schema.json"):
        p = schema_dir / schema_name
        if not p.exists():
            add(f"schema:{schema_name}", "fail", "missing")
            continue
        try:
            data = read_json(p)
            ok = isinstance(data, dict)
            add(f"schema:{schema_name}", "pass" if ok else "fail", "loadable")
        except ReviewError as exc:
            add(f"schema:{schema_name}", "fail", str(exc))
    tr_path = schema_dir / "task-result.schema.json"
    if tr_path.exists():
        try:
            tr = read_json(tr_path)
            api_enum = set(tr["$defs"]["finding"]["properties"]["categories"]["items"]["enum"])
            web_enum = set(tr["$defs"]["owaspWeb"]["properties"].keys())
            missing_web = [c for c in WEB_CATEGORY_IDS if c not in web_enum]
            ok = api_enum == set(ALL_CATEGORY_IDS) and not missing_web
            add("schema_vocab_sync", "pass" if ok else "fail", "task-result enums match constants" if ok else "task-result enums do not match constants")
        except Exception as exc:  # noqa: BLE001
            add("schema_vocab_sync", "fail", f"read failed: {exc}")

    auth_entry = authorization_entry_status(cfg)
    add("authorization_entry", auth_entry["status"], auth_entry["message"])

    try:
        input_path, origin = find_api_list_input(cfg)
        if input_path:
            add("api_list", "pass", f"{display_path(input_path, cfg.root)} (origin={origin})")
        else:
            add("api_list", "warn", "No API list found; prepare will scan code to generate a candidate list")
    except ReviewError as exc:
        add("api_list", "fail", str(exc))

    if manifest_path(cfg).exists():
        add("prepared_run", "pass", "manifest.json exists")
        scope_path = scope_assessment_path(cfg)
        if scope_path.exists():
            try:
                api = read_yaml(scope_dir(cfg) / "current-api-list.yaml")
                outcome = validate_scope_data(cfg, read_json(scope_path), api)
                add("scope_assessment", "pass" if outcome["valid"] else "fail", "generated" if outcome["valid"] else outcome["errors"][0]["message"])
            except Exception as exc:  # noqa: BLE001
                add("scope_assessment", "fail", str(exc))
        else:
            add("scope_assessment", "warn", "not yet generated by api-scope-analyst")
    else:
        add("prepared_run", "warn", "prepare has not been run")

    for rel in (".opencode/agents/security-review-lead.md", ".opencode/agents/api-scope-analyst.md", ".opencode/agents/endpoint-reviewer.md", ".opencode/agents/issue-fixer.md", ".opencode/agents/fix-reviewer.md", "plugins/review-governor/index.ts"):
        add(f"file:{rel}", "pass" if (cfg.root / rel).exists() else "fail", "present" if (cfg.root / rel).exists() else "missing")

    ok = all(c["status"] != "fail" for c in checks)
    return ok, checks

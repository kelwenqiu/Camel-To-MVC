"""Tests for security-review/repo-list.yaml cloning behavior."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT  # noqa: F401  (ensures scripts/ is on sys.path)
from security_review.config import load_config
from security_review.repos import sync_repositories
from security_review.workflow import doctor


def _git(cwd: Path, *args: str) -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr


def _make_remote(tmp_path: Path) -> Path:
    """Create a bare repo with default branch `main` and extra branch `feature/x`."""
    work = tmp_path / "origin"
    work.mkdir()
    _git(work, "init", "-b", "main")
    (work / "hello.txt").write_text("main\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "main commit")
    _git(work, "checkout", "-b", "feature/x")
    (work / "feature.txt").write_text("feature\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "feature commit")
    _git(work, "checkout", "main")
    bare = tmp_path / "remote.git"
    _git(tmp_path, "clone", "--bare", str(work), str(bare))
    return bare


def _workspace(tmp_path: Path, repo_list: str) -> Path:
    ws = tmp_path / "ws"
    (ws / "security-review").mkdir(parents=True)
    (ws / "security-review" / "config.yaml").write_text("version: 1\nreview:\n  max_concurrent_reviewers: 3\n", encoding="utf-8")
    (ws / "security-review" / "repo-list.yaml").write_text(repo_list, encoding="utf-8")
    return ws


def _head_branch(path: Path) -> str:
    proc = subprocess.run(["git", "-C", str(path), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def test_sync_repos_uses_configured_branch(tmp_path: Path):
    bare = _make_remote(tmp_path)
    ws = _workspace(
        tmp_path,
        f"version: 1\nrepos:\n  - name: svc-feature\n    url: {bare.as_uri()}\n    branch: feature/x\n",
    )
    cfg = load_config(ws)
    results = sync_repositories(cfg)
    assert results[0]["status"] == "cloned"
    checkout = ws / "repos" / "svc-feature"
    assert (checkout / "feature.txt").read_text(encoding="utf-8") == "feature\n"
    assert _head_branch(checkout) == "feature/x"
    # service branch checkout must not include main-only file? Actually branches diverge from main; feature has both files.
    assert (checkout / "hello.txt").exists()


def test_sync_repos_without_branch_clones_default_branch(tmp_path: Path):
    bare = _make_remote(tmp_path)
    ws = _workspace(tmp_path, f"version: 1\nrepos:\n  - name: svc-default\n    url: {bare.as_uri()}\n")
    cfg = load_config(ws)
    results = sync_repositories(cfg)
    assert results[0]["status"] == "cloned"
    checkout = ws / "repos" / "svc-default"
    assert _head_branch(checkout) == "main"
    assert (checkout / "hello.txt").read_text(encoding="utf-8") == "main\n"
    assert not (checkout / "feature.txt").exists()


def test_sync_repos_leaves_existing_checkout_untouched(tmp_path: Path):
    bare = _make_remote(tmp_path)
    ws = _workspace(tmp_path, f"version: 1\nrepos:\n  - name: svc\n    url: {bare.as_uri()}\n")
    cfg = load_config(ws)
    assert sync_repositories(cfg)[0]["status"] == "cloned"
    marker = ws / "repos" / "svc" / "local.txt"
    marker.write_text("keep me\n", encoding="utf-8")
    results = sync_repositories(load_config(ws))
    assert results[0]["status"] == "present"
    assert marker.read_text(encoding="utf-8") == "keep me\n"


def test_sync_repos_reports_failure_and_returns_nonzero(tmp_path: Path):
    ws = _workspace(tmp_path, "version: 1\nrepos:\n  - name: missing\n    url: file:///definitely/not/here.git\n")
    cfg = load_config(ws)
    results = sync_repositories(cfg)
    assert results[0]["status"] == "failed"
    assert not (ws / "repos" / "missing").exists()
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "reviewctl.py"), "--root", str(ws), "sync-repos"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "[FAILED] missing" in proc.stdout


def test_doctor_warns_for_uncloned_repo_list_entry(tmp_path: Path):
    ws = _workspace(tmp_path, "version: 1\nrepos:\n  - name: pending-svc\n    url: https://example.invalid/pending.git\n")
    ok, checks = doctor(load_config(ws))
    repo_check = next(c for c in checks if c["check"] == "repo:pending-svc")
    assert repo_check["status"] == "warn"
    assert "not cloned yet" in repo_check["detail"]
    repo_list_check = next(c for c in checks if c["check"] == "repo_list")
    assert repo_list_check["status"] == "pass"


def _workspace_csv(tmp_path: Path, csv_text: str, name: str = "repo-list.csv") -> Path:
    ws = tmp_path / "ws"
    (ws / "security-review").mkdir(parents=True)
    (ws / "security-review" / "config.yaml").write_text(
        "version: 1\nreview:\n  max_concurrent_reviewers: 3\n", encoding="utf-8"
    )
    (ws / "security-review" / name).write_text(csv_text, encoding="utf-8")
    return ws


def test_csv_repo_list_clones_configured_branch_and_default(tmp_path: Path):
    bare = _make_remote(tmp_path)
    ws = _workspace_csv(
        tmp_path,
        "# repo list with header\n"
        "name,url,branch\n"
        f"svc-feature,{bare.as_uri()},feature/x\n"
        f"svc-default,{bare.as_uri()},\n",
    )
    cfg = load_config(ws)
    assert [r.name for r in cfg.repos] == ["svc-feature", "svc-default"]
    assert cfg.repos[0].branch == "feature/x" and cfg.repos[0].path == "repos/svc-feature"
    assert cfg.repos[1].branch == "" and cfg.repos[1].path == "repos/svc-default"
    assert cfg.repos[0].source.endswith("repo-list.csv")

    results = {r["name"]: r for r in sync_repositories(cfg)}
    assert results["svc-feature"]["status"] == "cloned"
    assert results["svc-default"]["status"] == "cloned"
    assert _head_branch(ws / "repos" / "svc-feature") == "feature/x"
    assert _head_branch(ws / "repos" / "svc-default") == "main"
    assert (ws / "repos" / "svc-default" / "hello.txt").exists()


def test_csv_repo_list_accepts_repo_url_column_and_aliases(tmp_path: Path):
    bare = _make_remote(tmp_path)
    ws = _workspace_csv(
        tmp_path,
        f"repo,branch,notes\n{bare.as_uri()},feature/x,from repo url column\n",
    )
    cfg = load_config(ws)
    assert [r.name for r in cfg.repos] == ["remote"]
    assert cfg.repos[0].branch == "feature/x"
    assert sync_repositories(cfg)[0]["status"] == "cloned"
    assert _head_branch(ws / "repos" / "remote") == "feature/x"


def test_csv_repo_list_headerless_url_and_branch(tmp_path: Path):
    bare = _make_remote(tmp_path)
    ws = _workspace_csv(tmp_path, f"{bare.as_uri()},feature/x\n")
    cfg = load_config(ws)
    assert [r.name for r in cfg.repos] == ["remote"]
    assert cfg.repos[0].branch == "feature/x"
    assert sync_repositories(cfg)[0]["status"] == "cloned"
    assert _head_branch(ws / "repos" / "remote") == "feature/x"

    # Two headerless rows from the same URL derive the same name -> rejected.
    from security_review.util import ReviewError

    dup_ws = tmp_path / "dup"
    (dup_ws / "security-review").mkdir(parents=True)
    (dup_ws / "security-review" / "config.yaml").write_text("version: 1\n", encoding="utf-8")
    (dup_ws / "security-review" / "repo-list.csv").write_text(
        f"{bare.as_uri()}\n{bare.as_uri()},main\n", encoding="utf-8"
    )
    try:
        load_config(dup_ws)
    except ReviewError as exc:
        assert "duplicate repository name" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected duplicate repository name error")


def test_csv_repo_list_duplicate_across_yaml_and_csv(tmp_path: Path):
    bare = _make_remote(tmp_path)
    ws = _workspace_csv(tmp_path, f"name,url,branch\nsame,{bare.as_uri()},main\n")
    (ws / "security-review" / "repo-list.yaml").write_text(
        f"version: 1\nrepos:\n  - name: same\n    url: {bare.as_uri()}\n", encoding="utf-8"
    )
    from security_review.util import ReviewError

    try:
        load_config(ws)
    except ReviewError as exc:
        assert "duplicate repository name" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected duplicate repository name error")


def test_csv_repo_list_requires_url_and_reports_filename(tmp_path: Path):
    ws = _workspace_csv(tmp_path, "name,branch\nbroken,main\n")
    from security_review.util import ReviewError

    try:
        load_config(ws)
    except ReviewError as exc:
        message = str(exc)
        assert "security-review/repo-list.csv" in message and "missing url" in message
    else:  # pragma: no cover
        raise AssertionError("expected missing url error")


def test_doctor_reports_csv_repo_list_and_uncloned_entry(tmp_path: Path):
    ws = _workspace_csv(
        tmp_path,
        "name,url\npending-csv,https://example.invalid/pending.git\n",
    )
    ok, checks = doctor(load_config(ws))
    repo_list_check = next(c for c in checks if c["check"] == "repo_list")
    assert repo_list_check["status"] == "pass"
    assert "security-review/repo-list.csv" in repo_list_check["detail"]
    repo_check = next(c for c in checks if c["check"] == "repo:pending-csv")
    assert repo_check["status"] == "warn"

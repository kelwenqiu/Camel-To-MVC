"""Tests for config loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import ROOT  # noqa: F401  (ensures scripts/ is on sys.path)

from security_review.config import config_summary, load_config
from security_review.util import ReviewError, read_yaml, write_yaml


def test_load_config_valid(workspace: Path):
    cfg = load_config(workspace)
    assert [r.name for r in cfg.repos] == ["service-a", "service-b"]
    assert cfg.max_concurrent_reviewers == 3
    assert cfg.endpoints_per_task == 2
    assert cfg.max_task_attempts == 2
    assert cfg.stale_task_minutes == 30
    assert cfg.output_rel == ".security-review"
    summary = config_summary(cfg)
    assert summary["max_concurrent_reviewers"] == 3
    assert summary["output_dir"] == ".security-review"
    assert [r["name"] for r in summary["repos"]] == ["service-a", "service-b"]


def test_load_config_missing_file(tmp_path: Path):
    with pytest.raises(ReviewError, match="Config file not found"):
        load_config(tmp_path)


def test_load_config_repo_outside_root(workspace: Path, tmp_path: Path):
    outside = tmp_path / "outside-repo"
    outside.mkdir()
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["repos"].append({"name": "outside", "path": "../outside-repo"})
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    with pytest.raises(ReviewError, match="must be inside the workspace root"):
        load_config(workspace)


def test_load_config_repo_missing_dir(workspace: Path):
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["repos"].append({"name": "ghost", "path": "repos/does-not-exist"})
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    with pytest.raises(ReviewError, match="Repository directory does not exist"):
        load_config(workspace)


def test_load_config_duplicate_repo_names(workspace: Path):
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["repos"].append({"name": "service-a", "path": "repos/service-b"})
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    with pytest.raises(ReviewError, match="duplicate repository name"):
        load_config(workspace)


@pytest.mark.parametrize("value", [0, -1, -10])
def test_load_config_concurrency_must_be_positive(workspace: Path, value: int):
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["review"]["max_concurrent_reviewers"] = value
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    with pytest.raises(ReviewError, match="positive integer"):
        load_config(workspace)


@pytest.mark.parametrize("value", [1, 11, 20, 64])
def test_load_config_concurrency_has_no_hard_cap(workspace: Path, value: int):
    """max_concurrent_reviewers in config.yaml is the single source of truth: any value >= 1 is accepted."""
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["review"]["max_concurrent_reviewers"] = value
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    assert load_config(workspace).max_concurrent_reviewers == value


def test_load_config_endpoints_per_task_bounds(workspace: Path):
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["review"]["endpoints_per_task"] = 9
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    with pytest.raises(ReviewError, match="between 1 and 8"):
        load_config(workspace)


def test_load_config_output_dir_overlaps_repo(workspace: Path):
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["output"]["dir"] = "repos/service-a/out"
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    with pytest.raises(ReviewError, match="must not overlap a repository directory"):
        load_config(workspace)


def test_load_config_string_repo_entry(workspace: Path):
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["repos"] = ["repos/service-a"]
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    cfg = load_config(workspace)
    assert len(cfg.repos) == 1
    assert cfg.repos[0].name == "service-a"


def test_config_rejects_removed_authorization_block(workspace: Path):
    raw = read_yaml(workspace / "security-review" / "config.yaml")
    raw["authorization"] = {"rules_path": "security-review/authorization-rules.yaml"}
    write_yaml(workspace / "security-review" / "config.yaml", raw)
    with pytest.raises(ReviewError, match="no longer supports the authorization block"):
        load_config(workspace)

"""Load and validate security-review/config.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .constants import DEFAULT_EXCLUDES
from .repos import REPO_LIST_REL, load_repo_list
from .util import ReviewError, display_path, is_within, read_yaml

DEFAULT_CONFIG = Path("security-review/config.yaml")


@dataclass
class Repo:
    name: str
    path: str
    abs_path: Path
    description: str = ""
    url: str = ""
    branch: str = ""
    source: str = "config.yaml"

    @property
    def cloned(self) -> bool:
        return self.abs_path.is_dir()


@dataclass
class ReviewConfig:
    root: Path
    config_path: Path
    repos: list[Repo]
    api_list_path: Path | None
    api_list_auto_detect: bool
    max_concurrent_reviewers: int
    endpoints_per_task: int
    max_task_attempts: int
    include_tests: bool
    exclude: list[str]
    output_dir: Path
    stale_task_minutes: int
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def output_rel(self) -> str:
        return self.output_dir.relative_to(self.root).as_posix()

    def repo_by_name(self, name: str) -> Repo | None:
        for repo in self.repos:
            if repo.name == name:
                return repo
        return None


def _inside_root(root: Path, value: str, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ReviewError(f"{label} must be a non-empty string")
    p = Path(value)
    target = p if p.is_absolute() else (root / p)
    target = target.resolve()
    if not is_within(target, root):
        raise ReviewError(f"{label} must be inside the workspace root: {value}")
    return target


def load_config(root: Path, config_rel: str | None = None) -> ReviewConfig:
    root = root.resolve()
    config_path = (root / (config_rel or DEFAULT_CONFIG)).resolve()
    if not is_within(config_path, root):
        raise ReviewError(f"config file must be inside the workspace: {config_rel}")
    if not config_path.exists():
        raise ReviewError(
            f"Config file not found: {display_path(config_path, root)}. "
            "Create security-review/config.yaml from the template and fill in repos."
        )
    raw = read_yaml(config_path) or {}
    if not isinstance(raw, dict):
        raise ReviewError("config.yaml top level must be a mapping")
    if int(raw.get("version", 1)) != 1:
        raise ReviewError(f"unsupported config version: {raw.get('version')!r} (expected 1)")

    repos: list[Repo] = []
    seen: set[str] = set()
    repo_list_names: set[str] = set()

    # 1) security-review/repo-list.{yaml,yml,csv} (Git repositories to clone; entries win over config.yaml repos)
    for entry in load_repo_list(root):
        abs_path = _inside_root(root, entry["path"], f"repo-list:{entry['name']}.path")
        try:
            rel_norm = abs_path.relative_to(root).as_posix()
        except ValueError as exc:  # already guarded by _inside_root
            raise ReviewError(f"repository path must be inside the workspace: {entry['path']}") from exc
        seen.add(entry["name"])
        repo_list_names.add(entry["name"])
        repos.append(
            Repo(
                name=entry["name"],
                path=rel_norm,
                abs_path=abs_path,
                description=entry["description"],
                url=entry["url"],
                branch=entry["branch"],
                source=entry.get("source") or REPO_LIST_REL.as_posix(),
            )
        )

    # 2) config.yaml repos: local repositories; directories must already exist.
    raw_repos = raw.get("repos")
    if raw_repos is None:
        raw_repos = []
    if not isinstance(raw_repos, list):
        raise ReviewError("repos in config.yaml must be a list")
    for idx, item in enumerate(raw_repos, start=1):
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            raise ReviewError(f"repos item {idx} must be a string or a {{name, path}} mapping")
        rel = item.get("path")
        if not rel:
            raise ReviewError(f"repos item {idx} is missing path")
        name = str(item.get("name") or Path(rel).name).strip()
        if not name:
            raise ReviewError(f"cannot determine name for repos item {idx}")
        if name in repo_list_names:
            # Same name declared in repo-list.yaml: the repo-list entry (url/branch/path) wins.
            continue
        if name in seen:
            raise ReviewError(f"duplicate repository name: {name}")
        abs_path = _inside_root(root, rel, f"repos[{idx}].path")
        if not abs_path.exists() or not abs_path.is_dir():
            raise ReviewError(
                f"Repository directory does not exist: {rel} (resolved to {abs_path}; paths are relative to the workspace root)"
            )
        seen.add(name)
        try:
            rel_norm = abs_path.relative_to(root).as_posix()
        except ValueError as exc:  # already guarded above
            raise ReviewError(f"repository path must be inside the workspace: {rel}") from exc
        repos.append(
            Repo(
                name=name,
                path=rel_norm,
                abs_path=abs_path,
                description=str(item.get("description") or ""),
                source="config.yaml",
            )
        )

    if not repos:
        raise ReviewError(
            "No repositories configured: add them to security-review/repo-list.yaml (name + url, cloned automatically by "
            "api-scope-analyst) or to repos in security-review/config.yaml"
        )

    review = raw.get("review") or {}
    if not isinstance(review, dict):
        raise ReviewError("review in config.yaml must be a mapping")

    # review.max_concurrent_reviewers in security-review/config.yaml is the single source of
    # truth for the reviewer concurrency cap (read by reviewctl and by the review-governor plugin).
    try:
        max_conc = int(review.get("max_concurrent_reviewers", 10))
    except (TypeError, ValueError):
        raise ReviewError("review.max_concurrent_reviewers must be a positive integer (>= 1)")
    if max_conc < 1:
        raise ReviewError("review.max_concurrent_reviewers must be a positive integer (>= 1)")
    per_task = int(review.get("endpoints_per_task", 3))
    if not 1 <= per_task <= 8:
        raise ReviewError("review.endpoints_per_task must be between 1 and 8")
    max_attempts = int(review.get("max_task_attempts", 2))
    if max_attempts < 1:
        raise ReviewError("review.max_task_attempts must be >= 1")
    stale_minutes = int(review.get("stale_task_minutes", 45))
    if stale_minutes < 1:
        raise ReviewError("review.stale_task_minutes must be >= 1")

    excludes = review.get("exclude")
    if excludes is None:
        excludes = list(DEFAULT_EXCLUDES)
    if not isinstance(excludes, list) or not all(isinstance(x, str) for x in excludes):
        raise ReviewError("review.exclude must be a list of strings")

    api_raw = raw.get("api_list")
    api_path: Path | None = None
    auto_detect = True
    if isinstance(api_raw, str):
        api_path = _inside_root(root, api_raw, "api_list")
    elif isinstance(api_raw, dict):
        auto_detect = bool(api_raw.get("auto_detect", True))
        if api_raw.get("path"):
            api_path = _inside_root(root, str(api_raw["path"]), "api_list.path")
    elif api_raw is not None:
        raise ReviewError("api_list in config.yaml must be a path string or a mapping")

    if raw.get("authorization") is not None:
        raise ReviewError(
            "config.yaml no longer supports the authorization block: authorization-rules.yaml has been removed. "
            "Remove that block; project authorization notes belong in the \"Project Authorization Notes (filled in by user)\" section of .opencode/agents/endpoint-reviewer.md."
        )

    output_raw = raw.get("output") or {}
    if not isinstance(output_raw, dict):
        raise ReviewError("output in config.yaml must be a mapping")
    output_value = str(output_raw.get("dir") or ".security-review")
    output_dir = _inside_root(root, output_value, "output.dir")
    if output_dir == root:
        raise ReviewError("output.dir must not be the workspace root")
    for repo in repos:
        if is_within(repo.abs_path, output_dir) or is_within(output_dir, repo.abs_path):
            raise ReviewError(f"output.dir ({output_value}) must not overlap a repository directory: {repo.path}")

    return ReviewConfig(
        root=root,
        config_path=config_path,
        repos=repos,
        api_list_path=api_path,
        api_list_auto_detect=auto_detect,
        max_concurrent_reviewers=max_conc,
        endpoints_per_task=per_task,
        max_task_attempts=max_attempts,
        include_tests=bool(review.get("include_tests", False)),
        exclude=excludes,
        output_dir=output_dir,
        stale_task_minutes=stale_minutes,
        raw=raw,
    )


def config_summary(cfg: ReviewConfig) -> dict[str, Any]:
    return {
        "config": display_path(cfg.config_path, cfg.root),
        "repos": [
            {"name": r.name, "path": r.path, "source": r.source, "branch": r.branch, "cloned": r.cloned}
            for r in cfg.repos
        ],
        "api_list": display_path(cfg.api_list_path, cfg.root) if cfg.api_list_path else None,
        "output_dir": cfg.output_rel,
        "max_concurrent_reviewers": cfg.max_concurrent_reviewers,
        "endpoints_per_task": cfg.endpoints_per_task,
    }

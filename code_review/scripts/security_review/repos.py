"""Repository declarations from security-review/repo-list.yaml and git checkout helpers."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .util import ReviewError, display_path, is_within, read_yaml

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids an import cycle with config.py
    from .config import Repo, ReviewConfig

REPO_LIST_REL = Path("security-review/repo-list.yaml")
DEFAULT_REPO_PATH_PREFIX = "repos"
_UNSAFE_VALUE_RE = re.compile(r"[\s\x00-\x1f]")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/@{}~^+-]+$")


def _clean(value: Any) -> str:
    return str(value or "").strip()


def load_repo_list(root: Path, rel: Path | None = None) -> list[dict[str, str]]:
    """Parse security-review/repo-list.yaml (optional file; returns [] when absent).

    Each entry declares a repository to clone into the workspace:
      name (optional, derived from the url when omitted), url (required),
      branch (optional; omitted means the remote default branch),
      path (optional; default repos/<name>), description (optional).
    """
    root = root.resolve()
    path = (root / (rel or REPO_LIST_REL)).resolve()
    if not is_within(path, root):
        raise ReviewError(f"repo-list file must be inside the workspace: {rel or REPO_LIST_REL}")
    if not path.exists():
        return []
    raw = read_yaml(path) or {}
    if not isinstance(raw, dict):
        raise ReviewError("repo-list.yaml top level must be a mapping")
    if int(raw.get("version", 1)) != 1:
        raise ReviewError(f"unsupported repo-list.yaml version: {raw.get('version')!r} (expected 1)")

    items = raw.get("repos")
    if items is None:
        return []
    if not isinstance(items, list):
        raise ReviewError("repos in repo-list.yaml must be a list")

    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ReviewError(f"repo-list.yaml repos item {idx} must be a mapping with at least name and url")
        url = _clean(item.get("url"))
        if not url:
            raise ReviewError(f"repo-list.yaml repos item {idx} is missing url")
        if url.startswith("-") or _UNSAFE_VALUE_RE.search(url):
            raise ReviewError(f"repo-list.yaml repos item {idx} has an invalid url: {url!r}")
        name = _clean(item.get("name"))
        if not name:
            name = url.rstrip("/").rsplit("/", 1)[-1]
            if name.endswith(".git"):
                name = name[: -len(".git")]
        if not name:
            raise ReviewError(f"repo-list.yaml repos item {idx} is missing name (and it cannot be derived from url)")
        if name in seen:
            raise ReviewError(f"duplicate repository name in repo-list.yaml: {name}")
        seen.add(name)

        branch = _clean(item.get("branch"))
        if branch and (branch.startswith("-") or not _BRANCH_RE.match(branch) or ".." in branch):
            raise ReviewError(f"repo-list.yaml repos item {idx} ({name}) has an invalid branch: {branch!r}")
        record = {
            "name": name,
            "url": url,
            "branch": branch,
            "path": _clean(item.get("path")) or f"{DEFAULT_REPO_PATH_PREFIX}/{name}",
            "description": _clean(item.get("description")),
        }
        entries.append(record)
    return entries


def clone_command(repo: "Repo") -> list[str]:
    """Build the git clone command: configured branch when set, otherwise the default branch."""
    cmd = ["git", "clone", "--depth", "1"]
    if repo.branch:
        cmd.extend(["--branch", repo.branch, "--single-branch"])
    cmd.extend([repo.url, str(repo.abs_path)])
    return cmd


def clone_repo(repo: "Repo") -> tuple[bool, str]:
    """Clone one repository into its workspace path. Returns (ok, message)."""
    if not repo.url:
        return False, "no url configured"
    if repo.abs_path.exists():
        if repo.abs_path.is_dir():
            return True, "already present"
        return False, f"checkout path exists and is not a directory: {repo.path}"
    repo.abs_path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(
            clone_command(repo),
            capture_output=True,
            text=True,
            timeout=900,
            env=env,
            check=False,
        )
    except FileNotFoundError:
        return False, "git executable not found"
    except subprocess.TimeoutExpired:
        shutil.rmtree(repo.abs_path, ignore_errors=True)
        return False, "git clone timed out after 900s"
    except OSError as exc:
        shutil.rmtree(repo.abs_path, ignore_errors=True)
        return False, f"git clone failed to start: {exc}"
    if proc.returncode != 0 or not repo.abs_path.is_dir():
        shutil.rmtree(repo.abs_path, ignore_errors=True)
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = detail[-1] if detail else f"git clone exited with {proc.returncode}"
        return False, msg
    target = f"branch {repo.branch}" if repo.branch else "default branch"
    return True, f"cloned ({target})"


def sync_repositories(cfg: "ReviewConfig", names: list[str] | None = None) -> list[dict[str, Any]]:
    """Clone every repo-list repository whose checkout directory is missing.

    Repositories without a url (local config.yaml entries) are reported as skipped.
    """
    wanted = set(names or [])
    if wanted:
        unknown = sorted(wanted - {r.name for r in cfg.repos})
        if unknown:
            raise ReviewError(
                "unknown repository name(s): " + ", ".join(unknown) + "; configured repositories: " + ", ".join(r.name for r in cfg.repos)
            )
    results: list[dict[str, Any]] = []
    for repo in cfg.repos:
        if wanted and repo.name not in wanted:
            continue
        entry: dict[str, Any] = {
            "name": repo.name,
            "path": repo.path,
            "url": repo.url,
            "configured_branch": repo.branch,
            "source": repo.source,
        }
        if not repo.url:
            entry.update({"status": "skipped", "detail": "local repository (no url configured)"})
        elif repo.abs_path.is_dir():
            entry.update({"status": "present", "detail": "checkout directory exists; left untouched"})
        else:
            ok, detail = clone_repo(repo)
            entry.update({"status": "cloned" if ok else "failed", "detail": detail})
        results.append(entry)
    return results


def format_sync_results(cfg: "ReviewConfig", results: list[dict[str, Any]]) -> str:
    counts = {"cloned": 0, "present": 0, "failed": 0, "skipped": 0}
    lines: list[str] = []
    for entry in results:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
        branch_note = f" branch={entry['configured_branch']}" if entry.get("configured_branch") else " branch=(default)"
        lines.append(
            f"[{entry['status'].upper()}] {entry['name']} | {entry['path']} | {entry.get('url') or '-'}{branch_note} | {entry['detail']}"
        )
    summary = (
        f"SYNC REPOS: cloned={counts['cloned']} present={counts['present']} "
        f"failed={counts['failed']} skipped={counts['skipped']} | config={display_path(cfg.config_path, cfg.root)}"
    )
    return "\n".join(lines + [summary])

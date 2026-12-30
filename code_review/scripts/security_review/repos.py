"""Repository declarations from security-review/repo-list.{yaml,yml,csv} and git checkout helpers."""

from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .util import ReviewError, display_path, is_within, read_yaml

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids an import cycle with config.py
    from .config import Repo, ReviewConfig

REPO_LIST_YAML_REL = Path("security-review/repo-list.yaml")
REPO_LIST_YML_REL = Path("security-review/repo-list.yml")
REPO_LIST_CSV_REL = Path("security-review/repo-list.csv")
REPO_LIST_REL = REPO_LIST_YAML_REL  # backwards-compatible alias
REPO_LIST_CANDIDATES = (REPO_LIST_YAML_REL, REPO_LIST_YML_REL, REPO_LIST_CSV_REL)
DEFAULT_REPO_PATH_PREFIX = "repos"
_UNSAFE_VALUE_RE = re.compile(r"[\s\x00-\x1f]")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/@{}~^+-]+$")

# CSV header aliases (lowercased; spaces/hyphens become underscores before lookup).
_CSV_HEADER_ALIASES = {
    "name": "name",
    "repository_name": "name",
    "repo_name": "name",
    "service": "name",
    "service_name": "name",
    "project": "name",
    "project_name": "name",
    "repo": "repo",
    "repository": "repo",
    "url": "url",
    "repo_url": "url",
    "repository_url": "url",
    "git_url": "url",
    "git": "url",
    "clone_url": "url",
    "remote": "url",
    "remote_url": "url",
    "branch": "branch",
    "ref": "branch",
    "git_branch": "branch",
    "target_branch": "branch",
    "path": "path",
    "dir": "path",
    "directory": "path",
    "checkout_path": "path",
    "local_path": "path",
    "target_path": "path",
    "description": "description",
    "desc": "description",
    "note": "description",
    "notes": "description",
}


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _looks_like_url(value: str) -> bool:
    value = value.strip()
    return "://" in value or value.startswith("git@") or value.endswith(".git")


def _normalize_header(value: str) -> str:
    text = value.strip().lstrip("\ufeff").lower()
    text = re.sub(r"[\s\-/]+", "_", text)
    return re.sub(r"_+", "_", text).strip("_")


def _entry(
    raw: dict[str, Any],
    origin: str,
    idx: int,
    seen: set[str],
) -> dict[str, str]:
    """Validate one repo-list entry (shared by YAML and CSV inputs)."""
    url = _clean(raw.get("url"))
    if not url:
        raise ReviewError(f"{origin} item {idx} is missing url")
    if url.startswith("-") or _UNSAFE_VALUE_RE.search(url):
        raise ReviewError(f"{origin} item {idx} has an invalid url: {url!r}")
    name = _clean(raw.get("name"))
    if not name:
        name = url.rstrip("/").rsplit("/", 1)[-1]
        if name.endswith(".git"):
            name = name[: -len(".git")]
    if not name:
        raise ReviewError(f"{origin} item {idx} is missing name (and it cannot be derived from url)")
    if name in seen:
        raise ReviewError(f"duplicate repository name in repo-list: {name}")
    seen.add(name)

    branch = _clean(raw.get("branch"))
    if branch and (branch.startswith("-") or not _BRANCH_RE.match(branch) or ".." in branch):
        raise ReviewError(f"{origin} item {idx} ({name}) has an invalid branch: {branch!r}")
    return {
        "name": name,
        "url": url,
        "branch": branch,
        "path": _clean(raw.get("path")) or f"{DEFAULT_REPO_PATH_PREFIX}/{name}",
        "description": _clean(raw.get("description")),
        "source": origin,
    }


def _parse_yaml_repo_list(path: Path, rel_display: str, seen: set[str]) -> list[dict[str, str]]:
    raw = read_yaml(path) or {}
    if not isinstance(raw, dict):
        raise ReviewError(f"{rel_display} top level must be a mapping")
    if int(raw.get("version", 1)) != 1:
        raise ReviewError(f"unsupported {rel_display} version: {raw.get('version')!r} (expected 1)")
    items = raw.get("repos")
    if items is None:
        return []
    if not isinstance(items, list):
        raise ReviewError(f"repos in {rel_display} must be a list")
    entries: list[dict[str, str]] = []
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ReviewError(f"{rel_display} repos item {idx} must be a mapping with at least name and url")
        entries.append(_entry(item, rel_display, idx, seen))
    return entries


def _parse_csv_repo_list(path: Path, rel_display: str, seen: set[str]) -> list[dict[str, str]]:
    """Parse a CSV repo list with an optional header row.

    Recognised columns (aliases in parentheses): name (repo, repository, service, ...),
    url (repo_url, git_url, clone_url, remote, ...), branch (ref), path (dir), description.
    `repo`/`repository` may hold the URL itself when there is no url column.
    Lines starting with # and blank lines are ignored. Without a header row, columns are
    interpreted as `url[,branch]`.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ReviewError(f"cannot read {rel_display}: {exc}") from exc
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return []
    rows = list(csv.reader(lines))
    header = [_normalize_header(cell) for cell in rows[0]]
    has_header = any(cell in _CSV_HEADER_ALIASES for cell in header)

    entries: list[dict[str, str]] = []
    if has_header:
        columns: dict[str, int] = {}
        for index, cell in enumerate(header):
            role = _CSV_HEADER_ALIASES.get(cell)
            if role and role not in columns:
                columns[role] = index
        for idx, row in enumerate(rows[1:], start=1):
            def cell(role: str) -> str:
                col = columns.get(role)
                return row[col].strip() if col is not None and col < len(row) else ""

            item = {
                "name": cell("name"),
                "url": cell("url"),
                "branch": cell("branch"),
                "path": cell("path"),
                "description": cell("description"),
            }
            repo_cell = cell("repo")
            if repo_cell:
                if not item["url"] and _looks_like_url(repo_cell):
                    item["url"] = repo_cell
                elif not item["name"]:
                    item["name"] = repo_cell
                elif not item["url"]:
                    item["url"] = repo_cell
            if not item["url"] and not item["name"]:
                continue  # skip rows with no meaningful data
            entries.append(_entry(item, rel_display, idx, seen))
        return entries

    # Headerless CSV: url[,branch]
    for idx, row in enumerate(rows, start=1):
        url = row[0].strip() if row else ""
        branch = row[1].strip() if len(row) > 1 else ""
        if not url and not branch:
            continue
        entries.append(_entry({"url": url, "branch": branch}, rel_display, idx, seen))
    return entries


def _parse_repo_list_file(root: Path, rel: Path, seen: set[str]) -> list[dict[str, str]]:
    root = root.resolve()
    path = (root / rel).resolve()
    if not is_within(path, root):
        raise ReviewError(f"repo-list file must be inside the workspace: {rel}")
    if not path.exists():
        return []
    rel_display = rel.as_posix()
    if path.suffix.lower() == ".csv":
        return _parse_csv_repo_list(path, rel_display, seen)
    if path.suffix.lower() in (".yaml", ".yml"):
        return _parse_yaml_repo_list(path, rel_display, seen)
    raise ReviewError(f"unsupported repo-list format: {path.name} (use .yaml, .yml or .csv)")


def load_repo_list(root: Path, rel: Path | None = None) -> list[dict[str, str]]:
    """Parse the repository list (YAML or CSV) under security-review/.

    When `rel` is omitted, every existing file among security-review/repo-list.yaml,
    repo-list.yml and repo-list.csv is read in that order and merged (duplicate names error).
    Each entry declares a repository to clone into the workspace:
      name (optional, derived from the url when omitted), url (required),
      branch (optional; omitted means the remote default branch),
      path (optional; default repos/<name>), description (optional), source (file read).
    """
    root = root.resolve()
    seen: set[str] = set()
    entries: list[dict[str, str]] = []
    if rel is not None:
        return _parse_repo_list_file(root, rel, seen)
    for candidate in REPO_LIST_CANDIDATES:
        entries.extend(_parse_repo_list_file(root, candidate, seen))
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

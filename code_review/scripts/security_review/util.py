"""Small shared helpers (paths, JSON/YAML IO, hashing, timestamps)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from .constants import SCHEMA_VERSION


class ReviewError(Exception):
    """User-facing error that should stop a reviewctl command."""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def sha1_short(*parts: str, length: int = 10) -> str:
    digest = hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()
    return digest[:length]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError as exc:
        raise ReviewError(f"JSON file does not exist: {display_path(path)}") from exc
    except json.JSONDecodeError as exc:
        raise ReviewError(
            f"JSON parse failed: {display_path(path)} line {exc.lineno} column {exc.colno}: {exc.msg}"
        ) from exc


def read_yaml(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    except FileNotFoundError as exc:
        raise ReviewError(f"YAML file does not exist: {display_path(path)}") from exc
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1} column {mark.column + 1}" if mark else ""
        raise ReviewError(f"YAML parse failed: {display_path(path)}{where}: {exc}") from exc


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def write_yaml(path: Path, data: Any, header: str | None = None) -> None:
    body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100)
    atomic_write_text(path, (header or "") + body)


def write_text(path: Path, text: str) -> None:
    atomic_write_text(path, text)


def display_path(path: Path, root: Path | None = None) -> str:
    try:
        if root is not None:
            return str(path.resolve().relative_to(root.resolve()))
        cwd = Path.cwd().resolve()
        return str(path.resolve().relative_to(cwd))
    except ValueError:
        return str(path)


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def safe_relpath(value: str, label: str = "path") -> Path:
    """Return a normalized relative path, rejecting absolute paths and traversal."""
    raw = str(value).strip().replace("\\", "/")
    if not raw:
        raise ReviewError(f"{label} must not be empty")
    p = Path(raw)
    if p.is_absolute() or re.match(r"^[A-Za-z]:/", raw):
        raise ReviewError(f"{label} must be a relative path: {value}")
    parts = [part for part in p.parts if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ReviewError(f"{label} must not contain '..': {value}")
    if not parts:
        raise ReviewError(f"invalid {label}: {value}")
    return Path(*parts)


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def compact_lines(text: str, limit: int = 6) -> str:
    lines = [line.rstrip() for line in text.splitlines()]
    return "\n".join(lines[:limit])


def check_schema_version(data: dict[str, Any], label: str) -> None:
    version = data.get("schema_version", data.get("version"))
    if version is not None and str(version) not in (SCHEMA_VERSION, "1.0.0"):
        raise ReviewError(f"unsupported {label} version: {version!r} (expected {SCHEMA_VERSION})")

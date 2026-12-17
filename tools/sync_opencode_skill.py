#!/usr/bin/env python3
"""Sync the agent's bundled tools / references / templates into the OpenCode skill directory.

Background: the same scripts and mapping table serve two entry points —
  - GitHub Copilot agent : `.github/agents/camel-to-spring-mvc.agent.md`
  - OpenCode skill       : `.opencode/skills/camel-to-spring-mvc/SKILL.md`
SKILL.md is maintained separately (different entry-point semantics); all other files are copies. Copies drift,
so this script provides one-way sync plus verification instead of relying on people to copy files by hand.

Usage:
  python3 tools/sync_opencode_skill.py           # sync from repo root into the skill directory
  python3 tools/sync_opencode_skill.py --check   # verify only; exit code 2 on mismatch

Exit codes: 0 in sync / synced successfully; 2 drift (--check) or missing SKILL.md.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / ".opencode" / "skills" / "camel-to-spring-mvc"

# (source dir, target subdir, filename pattern)
GROUPS = [
    (ROOT / "tools", "tools", "*.py"),
    (ROOT / "references", "references", "*"),
    (ROOT / "templates", "templates", "*.json"),
]

# Tools that exist only at the repo root and are not shipped in the skill (maintenance scripts, not needed at runtime)
EXCLUDE = {Path(__file__).name}


def collect() -> list[tuple[Path, Path]]:
    """Returns a list of (source file, target file) pairs."""
    pairs: list[tuple[Path, Path]] = []
    for src_dir, dst_name, pat in GROUPS:
        if not src_dir.is_dir():
            continue
        for src in sorted(src_dir.glob(pat)):
            if not src.is_file():
                continue
            if src.name in EXCLUDE:
                continue
            pairs.append((src, SKILL_DIR / dst_name / src.name))
    return pairs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="Verify only, do not write; exit code 2 on drift")
    args = ap.parse_args()

    skill_md = SKILL_DIR / "SKILL.md"
    if not skill_md.is_file():
        print(f"SKILL.md missing: {skill_md}", file=sys.stderr)
        return 2

    pairs = collect()
    stale: list[str] = []
    for src, dst in pairs:
        src_bytes = src.read_bytes()
        if not dst.is_file() or dst.read_bytes() != src_bytes:
            stale.append(dst.relative_to(SKILL_DIR).as_posix())

    if args.check:
        if stale:
            print(f"Skill copies differ from the repo root ({len(stale)} files):")
            for rel in stale:
                print(f"  - {rel}")
            print("Run: python3 tools/sync_opencode_skill.py", file=sys.stderr)
            return 2
        print(f"Skill sync check passed ({len(pairs)} files match)")
        return 0

    # Sync: write files that differ, and remove skill files whose source no longer exists so no stale scripts remain
    for src, dst in pairs:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.is_file() or dst.read_bytes() != src.read_bytes():
            shutil.copyfile(src, dst)

    expected = {dst.resolve() for _, dst in pairs}
    removed = 0
    for src_dir, dst_name, _pat in GROUPS:
        dst_dir = SKILL_DIR / dst_name
        if not dst_dir.is_dir():
            continue
        for existing in dst_dir.iterdir():
            if existing.is_file() and existing.resolve() not in expected:
                existing.unlink()
                removed += 1

    print(f"Synced {len(pairs)} files to {SKILL_DIR.relative_to(ROOT)}"
          + (f", removed {removed} stale files" if removed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

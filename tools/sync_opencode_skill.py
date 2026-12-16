#!/usr/bin/env python3
"""把 Agent 自带的 tools / references / templates 同步到 OpenCode skill 目录。

背景：同一套脚本与映射表要同时服务两个入口——
  - GitHub Copilot agent : `.github/agents/camel-to-spring-mvc.agent.md`
  - OpenCode skill       : `.opencode/skills/camel-to-spring-mvc/SKILL.md`
SKILL.md 是单独维护的（入口语义不同），其余文件是副本。副本会漂移，
所以用这个脚本单向同步 + 校验，而不是靠人记得手动复制。

用法：
  python3 tools/sync_opencode_skill.py           # 从仓库根同步到 skill 目录
  python3 tools/sync_opencode_skill.py --check   # 只校验，不一致退出码 2

退出码：0 一致/同步成功；2 漂移（--check）或 SKILL.md 缺失。
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / ".opencode" / "skills" / "camel-to-spring-mvc"

# (源目录, 目标子目录, 文件名匹配)
GROUPS = [
    (ROOT / "tools", "tools", "*.py"),
    (ROOT / "references", "references", "*"),
    (ROOT / "templates", "templates", "*.json"),
]

# 只存在于仓库根、不进 skill 的工具（维护脚本，运行时不需要）
EXCLUDE = {Path(__file__).name}


def collect() -> list[tuple[Path, Path]]:
    """返回 (源文件, 目标文件) 列表。"""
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
    ap.add_argument("--check", action="store_true", help="只校验，不写入；漂移则退出码 2")
    args = ap.parse_args()

    skill_md = SKILL_DIR / "SKILL.md"
    if not skill_md.is_file():
        print(f"SKILL.md 缺失: {skill_md}", file=sys.stderr)
        return 2

    pairs = collect()
    stale: list[str] = []
    for src, dst in pairs:
        src_bytes = src.read_bytes()
        if not dst.is_file() or dst.read_bytes() != src_bytes:
            stale.append(dst.relative_to(SKILL_DIR).as_posix())

    if args.check:
        if stale:
            print(f"skill 副本与仓库根不一致（{len(stale)} 个文件）：")
            for rel in stale:
                print(f"  - {rel}")
            print("请运行: python3 tools/sync_opencode_skill.py", file=sys.stderr)
            return 2
        print(f"skill 同步校验通过（{len(pairs)} 个文件一致）")
        return 0

    # 同步：写入有差异的文件；并清掉 skill 目录里已失去源的文件，避免残留旧脚本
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

    print(f"已同步 {len(pairs)} 个文件到 {SKILL_DIR.relative_to(ROOT)}"
          + (f"，清理 {removed} 个残留文件" if removed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

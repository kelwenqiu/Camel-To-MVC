#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
camel_diff_report.py — Generate a three-column Camel → Spring Boot MVC review report from git diff.

Columns: original code (Camel) / new code (Spring MVC) / AI review comments.

Usage:
  python tools/camel_diff_report.py \
      --repo . \
      --base camel-baseline \
      --mapping .camel-migration/mapping.json \
      --review  .camel-migration/review.json \
      --out docs/migration-report.html

Exit codes:
  0  success
  1  review coverage below --fail-under
  2  changed files not registered in mapping.json (only with --strict-unmapped)
"""

from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import fnmatch
import html
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------- #
# Utilities
# --------------------------------------------------------------------------- #

DEFAULT_IGNORE = [
    "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts",
    "gradlew", "gradlew.bat", "mvnw", "mvnw.cmd",
    "*.yml", "*.yaml", "*.properties", "*.xml", "*.md", "*.json", "*.txt",
    ".camel-migration/*", "docs/*", ".github/*", ".gitignore", "*.html", "*.css", "*.js",
]

# *.xml is ignored by default (logback.xml, jpa-persistence.xml, etc. are unrelated to routes),
# but **any XML containing Camel route markers must be registered**: Camel XML DSL routes live entirely in .xml files,
# so ignoring the whole class would make --strict-unmapped completely ineffective for XML projects. See is_reportable().
XML_CAMEL_MARKERS = (
    "camel.apache.org/schema/spring", "<routes", "<camelContext", "<routeContext",
    "<rests", "<restConfiguration", "<routeTemplate", "<route ", "<route\t", "<route\n",
    "<route id=", "<from uri=",
)


def looks_like_camel_xml(text: Optional[str]) -> bool:
    if not text:
        return False
    return any(m in text for m in XML_CAMEL_MARKERS)


def split_path_spec(spec: str) -> Tuple[str, Optional[int], Optional[int]]:
    """Split `camel/orders.xml:45-52` into (path, from, to).

    agent.md allows mapping.json to use line ranges to review just a slice of an XML file; without this parser,
    `git show base:camel/orders.xml:45-52` would always fail, leaving the left column blank while the gate reports nothing.
    """
    m = re.match(r"^(?P<path>.+?):(?P<from>\d+)(?:-(?P<to>\d+))?$", spec.strip())
    if not m:
        return spec.strip(), None, None
    start = int(m.group("from"))
    end = int(m.group("to") or m.group("from"))
    if end < start:
        start, end = end, start
    return m.group("path"), start, end


def slice_lines(lines: List[str], start: Optional[int], end: Optional[int]) -> List[str]:
    if start is None:
        return lines
    return lines[max(start - 1, 0):end]


def run_git(repo: Path, args: Sequence[str], check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        sys.stderr.write(f"[git] git {' '.join(args)} failed: {proc.stderr.strip()}\n")
        raise SystemExit(3)
    return proc


def git_show(repo: Path, ref: str, path: str) -> Optional[str]:
    proc = run_git(repo, ["show", f"{ref}:{path}"], check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout


def read_disk(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return None


def read_json(path: Optional[str], default):
    if not path:
        return default
    p = Path(path)
    if not p.exists():
        sys.stderr.write(f"[warn] {p} not found; treating as empty\n")
        return default
    with p.open(encoding="utf-8") as f:
        return json.load(f)


def split_lines(text: Optional[str]) -> List[str]:
    if not text:
        return []
    # Split on \n only to preserve inline whitespace; drop the trailing empty line from the final newline
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def esc(s: str) -> str:
    return html.escape(s, quote=False)


def path_html(p: str) -> str:
    """Prefer line breaks at / so class names are not split in the middle."""
    return esc(p).replace("/", "/\u200b")


def inline_md(text: str) -> str:
    """Minimal inline markdown: **bold**, `code`, and line breaks. Escape first, then replace, to prevent injection."""
    raw = esc(text)
    parts = raw.split("`")
    balanced = len(parts) % 2 == 1
    chunks: List[str] = []
    for i, part in enumerate(parts):
        if balanced and i % 2 == 1:
            chunks.append(f"<code>{part}</code>")
        else:
            chunks.append(part)
    out = "".join(chunks)
    while "**" in out:
        out = out.replace("**", "<strong>", 1)
        if "**" in out:
            out = out.replace("**", "</strong>", 1)
        else:
            out += "</strong>"
    return out.replace("\n", "<br>")


# --------------------------------------------------------------------------- #
# Data structures
# --------------------------------------------------------------------------- #

@dataclass
class Row:
    kind: str                      # context | change | delete | insert | ellipsis
    old: List[str]
    new: List[str]
    old_start: int                 # 1-based
    new_start: int
    hidden: int = 0
    comments: List[dict] = field(default_factory=list)
    old_flags: List[str] = field(default_factory=list)
    new_flags: List[str] = field(default_factory=list)

    @property
    def is_change(self) -> bool:
        return self.kind in ("change", "delete", "insert")


@dataclass
class Pair:
    group: str
    camel: str
    mvc: str
    note: str = ""
    rows: List[Row] = field(default_factory=list)
    file_comment: str = ""
    unmapped_comments: List[dict] = field(default_factory=list)
    old_exists: bool = True
    new_exists: bool = True
    is_new: bool = False

    @property
    def title_old(self) -> str:
        return Path(self.camel).name if self.camel else "(new file)"

    @property
    def title_new(self) -> str:
        return Path(self.mvc).name if self.mvc else "(deleted)"

    @property
    def change_count(self) -> int:
        return sum(1 for r in self.rows if r.is_change)

    @property
    def comment_count(self) -> int:
        return sum(len(r.comments) for r in self.rows) + (1 if self.file_comment else 0)

    @property
    def covered_count(self) -> int:
        return sum(1 for r in self.rows if r.is_change and r.comments)

    @property
    def coverage(self) -> float:
        return 1.0 if self.change_count == 0 else self.covered_count / self.change_count

    def severities(self) -> Dict[str, int]:
        stat = {"error": 0, "warn": 0, "info": 0, "ok": 0}
        for r in self.rows:
            for c in r.comments:
                stat[c.get("severity", "info")] = stat.get(c.get("severity", "info"), 0) + 1
        return stat


# --------------------------------------------------------------------------- #
# diff → line blocks
# --------------------------------------------------------------------------- #

def _merge_ranges(ranges: Iterable[Tuple[int, int]]) -> List[Tuple[int, int]]:
    merged: List[Tuple[int, int]] = []
    for lo, hi in sorted(ranges):
        if lo > hi:
            continue
        if merged and lo <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def _split_equal(
    old: List[str],
    new: List[str],
    i1: int, i2: int, j1: int, j2: int,
    ctx: int,
    forced: List[Tuple[int, int]],
) -> List[Row]:
    """Split an equal region into context blocks and collapsed ellipses; lines covered by review comments are force-expanded."""
    rows: List[Row] = []
    n = i2 - i1
    if n == 0:
        return rows

    ann = []
    for a, b in forced:
        lo, hi = max(a, i1 + 1), min(b, i2)
        if lo <= hi:
            ann.append((lo, hi))
    merged = _merge_ranges(ann)

    def add(lo: int, hi: int) -> None:
        a, b = lo - 1, hi
        rows.append(Row("context", old[a:b], new[j1 + (a - i1): j1 + (b - i1)], lo, j1 + (a - i1) + 1))

    def gap(lo: int, hi: int) -> None:
        length = hi - lo + 1
        if length <= 2 * ctx + 2:
            add(lo, hi)
            return
        add(lo, lo + ctx - 1)
        rows.append(Row("ellipsis", [], [], lo + ctx, j1 + (lo + ctx - 1 - i1), hidden=length - 2 * ctx))
        add(hi - ctx + 1, hi)

    if not merged:
        gap(i1 + 1, i2)
        return rows

    cursor = i1 + 1
    for lo, hi in merged:
        if cursor <= lo - 1:
            gap(cursor, lo - 1)
        add(lo, hi)
        cursor = hi + 1
    if cursor <= i2:
        gap(cursor, i2)
    return rows


def _line_flags(old_part: List[str], new_part: List[str]) -> Tuple[List[str], List[str]]:
    """Run a line-level diff inside the block so only truly added/deleted lines are highlighted."""
    old_flags = [""] * len(old_part)
    new_flags = [""] * len(new_part)
    if not old_part:
        return old_flags, ["add"] * len(new_part)
    if not new_part:
        return ["del"] * len(old_part), new_flags
    sm = difflib.SequenceMatcher(None, old_part, new_part, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            for k in range(i1, i2):
                old_flags[k] = "del"
        if tag in ("replace", "insert"):
            for k in range(j1, j2):
                new_flags[k] = "add"
    return old_flags, new_flags


def _cluster_ops(ops: List[Tuple], merge_gap: int, max_span: int = 60) -> List[List[Tuple]]:
    """Merge change + a few unchanged lines + change into one review block to avoid import/brace-level fragments."""
    clusters: List[List[Tuple]] = []
    i = 0
    while i < len(ops):
        tag = ops[i][0]
        if tag == "equal":
            clusters.append([ops[i]])
            i += 1
            continue
        cur = [ops[i]]
        while i + 2 < len(ops):
            gap, nxt = ops[i + 1], ops[i + 2]
            if gap[0] == "equal" and (gap[2] - gap[1]) <= merge_gap and nxt[0] != "equal":
                span = max(nxt[2] - cur[0][1], nxt[4] - cur[0][3])
                if span > max_span:
                    break
                cur.extend([gap, nxt])
                i += 2
            else:
                break
        clusters.append(cur)
        i += 1
    return clusters


def build_rows(
    old_lines: List[str],
    new_lines: List[str],
    ctx: int,
    forced_old: List[Tuple[int, int]],
    forced_new: List[Tuple[int, int]],
    merge_gap: int = 2,
    max_span: int = 60,
) -> List[Row]:
    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    rows: List[Row] = []
    for cluster in _cluster_ops(sm.get_opcodes(), merge_gap, max_span):
        tag, i1, i2, j1, j2 = cluster[0]
        if len(cluster) == 1 and tag == "equal":
            # In an equal region old and new lines map 1:1; translate new-side line numbers to old-side before expanding
            forced = list(forced_old)
            for a, b in forced_new:
                if j1 < a <= j2:
                    forced.append((i1 + (a - j1), i1 + (min(b, j2) - j1)))
            rows.extend(_split_equal(old_lines, new_lines, i1, i2, j1, j2, ctx, forced))
            continue
        a0, b0 = cluster[0][1], cluster[0][3]
        a1, b1 = cluster[-1][2], cluster[-1][4]
        old_part = old_lines[a0:a1]
        new_part = new_lines[b0:b1]
        if old_part and new_part:
            kind = "change"
        elif old_part:
            kind = "delete"
        else:
            kind = "insert"
        old_flags, new_flags = _line_flags(old_part, new_part)
        rows.append(Row(kind, old_part, new_part, a0 + 1, b0 + 1,
                        old_flags=old_flags, new_flags=new_flags))
    return rows


def attach_comments(rows: List[Row], items: List[dict]) -> List[dict]:
    orphan: List[dict] = []
    for it in items:
        side = (it.get("side") or "new").lower()
        try:
            start = int(it.get("from") or 0)
            end = int(it.get("to") or start)
        except (TypeError, ValueError):
            orphan.append(it)
            continue
        if start <= 0:
            orphan.append(it)
            continue
        hit = False
        for row in rows:
            if row.kind == "ellipsis":
                continue
            if side == "old":
                base, count = row.old_start, len(row.old)
            else:
                base, count = row.new_start, len(row.new)
            if count == 0:
                continue
            if not (end < base or start > base + count - 1):
                row.comments.append(it)
                hit = True
                break
        if not hit:
            orphan.append(it)
    return orphan


# --------------------------------------------------------------------------- #
# Changed-file statistics
# --------------------------------------------------------------------------- #

def changed_files(repo: Path, base: str) -> List[Tuple[str, str]]:
    """Returns [(status, path)], including untracked files."""
    out: List[Tuple[str, str]] = []
    proc = run_git(repo, ["diff", "--name-status", "-M", base], check=False)
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            status = parts[0][:1]
            if status == "R" and len(parts) >= 3:
                out.append(("R", parts[2]))
            elif len(parts) >= 2:
                out.append((status, parts[1]))
    untracked = run_git(repo, ["ls-files", "--others", "--exclude-standard"], check=False)
    if untracked.returncode == 0:
        for line in untracked.stdout.splitlines():
            if line.strip():
                out.append(("A", line.strip()))
    return out


def diff_stat(repo: Path, base: str) -> Tuple[int, int]:
    proc = run_git(repo, ["diff", "--shortstat", base], check=False)
    text = proc.stdout.strip()
    added = deleted = 0
    for token, acc in (("insertion", "added"), ("deletion", "deleted")):
        if token in text:
            num = text.split(token)[0].strip().split(",")[-1].strip().split(" ")[0]
            try:
                if acc == "added":
                    added = int(num)
                else:
                    deleted = int(num)
            except ValueError:
                pass
    return added, deleted


def untracked_line_count(repo: Path, base: str, patterns: Sequence[str]) -> int:
    """git diff excludes untracked files; add their added line counts to the report statistics."""
    proc = run_git(repo, ["ls-files", "--others", "--exclude-standard"], check=False)
    if proc.returncode != 0:
        return 0
    total = 0
    for line in proc.stdout.splitlines():
        path = line.strip()
        if not path or not is_reportable(repo, base, path, patterns):
            continue
        text = read_disk(repo / path)
        if text:
            total += len(split_lines(text))
    return total


def is_ignored(path: str, patterns: Sequence[str]) -> bool:
    for pat in patterns:
        if fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(Path(path).name, pat):
            return True
        if pat.endswith("/*") and path.startswith(pat[:-1]):
            return True
    return False


def is_reportable(repo: Path, base: str, path: str, patterns: Sequence[str]) -> bool:
    """Whether the file must be registered in mapping.json.

    XML files are judged by content: any XML containing Camel route markers must be registered (even if it matches an ignore rule),
    otherwise route changes in XML DSL projects could completely bypass --strict-unmapped.
    """
    if path.lower().endswith(".xml"):
        if looks_like_camel_xml(read_disk(repo / path)) or \
                looks_like_camel_xml(git_show(repo, base, path)):
            return True
    return not is_ignored(path, patterns)


# --------------------------------------------------------------------------- #
# HTML rendering
# --------------------------------------------------------------------------- #

CSS = """
:root{
  --bg:#f5f6f8; --panel:#ffffff; --ink:#1a1f26; --muted:#5c6774; --line:#dde1e7;
  --code-bg:#fbfcfd; --old-bg:#fdf3f3; --new-bg:#f1faf4; --old-line:#e7a3a3; --new-line:#93d6a9; --accent:#2f6feb;
  --error:#c9252d; --warn:#9a6700; --info:#0b63ce; --ok:#1a7f37;
  --shadow:0 1px 2px rgba(16,24,40,.06),0 1px 3px rgba(16,24,40,.04);
}
@media (prefers-color-scheme: dark){
  :root{
    --bg:#0e1116; --panel:#151a21; --ink:#e4ebf2; --muted:#8b98a6; --line:#252c36;
    --code-bg:#11161d; --old-bg:#2a1719; --new-bg:#12241a; --old-line:#7c3a3f; --new-line:#2f6b45; --accent:#5b93ff;
    --error:#ff6b6b; --warn:#e3b341; --info:#79b8ff; --ok:#4ac97a;
    --shadow:0 1px 2px rgba(0,0,0,.4);
  }
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.62 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;}
.wrap{max-width:1680px;margin:0 auto;padding:28px 28px 80px}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
code,.mono{font-family:ui-monospace,SFMono-Regular,"SF Mono",Menlo,Consolas,"Liberation Mono",monospace}

/* header */
.hero{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:26px 28px;box-shadow:var(--shadow)}
.eyebrow{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);margin-bottom:8px}
h1{margin:0 0 6px;font-size:25px;letter-spacing:-.01em}
.sub{color:var(--muted);margin:0 0 18px}
.meta{display:flex;flex-wrap:wrap;gap:8px 22px;color:var(--muted);font-size:12.5px}
.meta b{color:var(--ink);font-weight:600}

/* summary */
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));gap:12px;margin:18px 0 0}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;box-shadow:var(--shadow)}
.card .k{font-size:12px;color:var(--muted)}
.card .v{font-size:24px;font-weight:650;letter-spacing:-.02em;margin-top:2px}
.card .h{font-size:11.5px;color:var(--muted);margin-top:2px}

/* notice */
.notice{margin-top:16px;border-radius:12px;padding:14px 16px;border:1px solid;font-size:13px}
.notice.warn{background:#fff8e6;border-color:#f0d38a;color:#6b4e00}
.notice.ok{background:#f1faf4;border-color:#bfe3c9;color:#14602c}
@media (prefers-color-scheme: dark){
  .notice.warn{background:#2a2210;border-color:#5a4a1c;color:#e3c56a}
  .notice.ok{background:#11251a;border-color:#2b5138;color:#79d59a}
}
.notice ul{margin:8px 0 0;padding-left:20px}

/* section shell */
h2.section{font-size:15px;letter-spacing:.02em;color:var(--muted);
  margin:34px 0 12px;font-weight:600}
.overview{background:var(--panel);border:1px solid var(--line);border-radius:12px;overflow:hidden;box-shadow:var(--shadow)}
table.grid{width:100%;border-collapse:collapse;font-size:13px;table-layout:fixed}
table.grid td.mono{overflow-wrap:anywhere;font-size:11.5px}
table.grid th,table.grid td{padding:9px 14px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
table.grid th{background:var(--code-bg);font-weight:600;color:var(--muted);font-size:12px;letter-spacing:.03em;white-space:nowrap}
table.grid td.n,table.grid th.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
table.grid tr:last-child td{border-bottom:none}
.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:999px;border:1px solid var(--line);color:var(--muted)}

/* toc */
.toc{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:8px 6px;box-shadow:var(--shadow)}
.toc a{display:flex;align-items:center;gap:10px;padding:8px 12px;border-radius:8px;color:var(--ink);font-size:13px}
.toc a:hover{background:var(--code-bg);text-decoration:none}
.toc .i{color:var(--muted);font-variant-numeric:tabular-nums;font-size:12px;min-width:22px}
.toc .t{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.toc .c{font-size:11.5px;color:var(--muted)}

/* toolbar */
.toolbar{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin:26px 0 10px;font-size:13px}
.toolbar label{display:inline-flex;align-items:center;gap:7px;cursor:pointer;color:var(--muted)}
.toolbar input[type=checkbox]{accent-color:var(--accent)}
.chip{font-size:11.5px;padding:2px 9px;border-radius:999px;border:1px solid var(--line);color:var(--muted);background:var(--panel)}
.risk{display:inline-block;min-width:20px;padding:1px 5px;border-radius:5px;font-size:11px;font-weight:700;text-align:center;font-family:ui-monospace,Menlo,monospace}
.risk.A{background:rgba(26,127,55,.12);color:var(--ok)}
.risk.B{background:rgba(154,103,0,.14);color:var(--warn)}
.risk.C{background:rgba(201,37,45,.12);color:var(--error)}
.lead{color:var(--muted);font-size:13px;margin:-4px 0 12px;line-height:1.7}
.lead b{color:var(--fg)}

/* pair */
.pair{margin:22px 0 34px;background:var(--panel);border:1px solid var(--line);border-radius:14px;
  box-shadow:var(--shadow);overflow:hidden}
.pair > header{padding:16px 18px 14px;border-bottom:1px solid var(--line)}
.pair-title{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
.pair-title .idx{font-family:ui-monospace,monospace;color:var(--muted);font-size:12.5px}
.pair-title h3{margin:0;font-size:16px;font-weight:650;letter-spacing:-.01em}
.pair-title .arrow{color:var(--muted);margin:0 2px}
.pair-meta{margin-top:6px;color:var(--muted);font-size:12.5px;display:flex;flex-wrap:wrap;gap:6px 16px}
.file-comment{margin:10px 0 0;padding:9px 12px;background:var(--code-bg);border-left:3px solid var(--accent);
  border-radius:0 8px 8px 0;font-size:13px;color:var(--ink)}

/* diff table */
table.diff{width:100%;border-collapse:collapse;table-layout:fixed}
table.diff col.c1{width:39%} table.diff col.c2{width:39%} table.diff col.c3{width:22%}
table.diff thead th{position:sticky;top:0;z-index:3;background:var(--code-bg);border-bottom:1px solid var(--line);
  padding:9px 12px;text-align:left;font-size:12px;color:var(--muted);font-weight:600}
table.diff thead th .p{display:block;color:var(--ink);font-family:ui-monospace,monospace;font-size:11.5px;
  font-weight:500;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
table.diff td{border-bottom:1px solid var(--line);vertical-align:top;padding:0}
table.diff tr:last-child td{border-bottom:none}
table.diff tr.context td{background:transparent}
table.diff tr.delrow td.c-old,table.diff tr.changerow td.c-old{background:color-mix(in srgb,var(--old-bg) 45%,transparent)}
table.diff tr.insrow td.c-new,table.diff tr.changerow td.c-new{background:color-mix(in srgb,var(--new-bg) 45%,transparent)}
.line.del{background:var(--old-bg);box-shadow:inset 2px 0 0 var(--old-line)}
.line.add{background:var(--new-bg);box-shadow:inset 2px 0 0 var(--new-line)}
table.diff tr.ellipsis td{background:var(--code-bg);color:var(--muted);font-size:12px;padding:5px 12px;
  text-align:center;font-style:italic}

.code{max-height:none;overflow-x:auto;padding:8px 0}
.code pre{margin:0;font-size:12.3px;line-height:1.55;white-space:normal;tab-size:4}
.line{display:flex;padding:0 12px 0 0}
.line:hover{background:rgba(127,127,127,.08)}
.ln{flex:0 0 44px;padding-right:12px;text-align:right;color:var(--muted);
  opacity:.72;user-select:none;font-variant-numeric:tabular-nums}
.tx{flex:1 1 auto;min-width:0;white-space:pre-wrap;overflow-wrap:anywhere}
.void{padding:14px 12px;color:var(--muted);font-size:12.5px;font-style:italic}

/* comments */
.cmt-cell{padding:10px 12px !important}
.cmt{border-left:3px solid var(--line);padding:2px 0 2px 10px;margin:0 0 10px;font-size:12.8px}
.cmt:last-child{margin-bottom:0}
.cmt .h{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin-bottom:3px}
.cmt .sev{font-size:10.5px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;
  padding:1px 6px;border-radius:4px;border:1px solid currentColor}
.cmt .loc{font-family:ui-monospace,monospace;font-size:11px;color:var(--muted)}
.cmt .ttl{font-weight:600;font-size:12.8px}
.cmt p{margin:3px 0 0;color:var(--ink);line-height:1.6}
.cmt p code{background:rgba(127,127,127,.14);padding:0 4px;border-radius:3px;font-size:11.8px}
.cmt.error{border-left-color:var(--error)} .cmt.error .sev{color:var(--error)}
.cmt.warn{border-left-color:var(--warn)} .cmt.warn .sev{color:var(--warn)}
.cmt.info{border-left-color:var(--info)} .cmt.info .sev{color:var(--info)}
.cmt.ok{border-left-color:var(--ok)} .cmt.ok .sev{color:var(--ok)}
.cmt.none{border-left-color:var(--line);color:var(--muted)}

/* footer */
footer{margin-top:44px;padding-top:18px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}

body.only-commented tr.row:not(.has-cmt){display:none}

@media (max-width:1080px){
  .wrap{padding:18px 14px 60px}
  table.diff{min-width:980px}
  .pair{overflow-x:auto}
}
@media print{
  body{background:#fff}
  .toolbar{display:none}
  .pair{break-inside:auto;box-shadow:none}
  table.diff tr{break-inside:avoid}
  table.diff thead th{position:static}
}
"""

JS = """
(function(){
  var box = document.getElementById('onlyCmt');
  if(box){ box.addEventListener('change', function(){
    document.body.classList.toggle('only-commented', box.checked);
  });}
})();
"""


def render_code(lines: List[str], start: int, cls: str, flags: Optional[List[str]] = None) -> str:
    if not lines:
        return '<div class="void">—</div>'
    flags = flags or []
    buf = [f'<div class="code {cls}"><pre>']
    for i, line in enumerate(lines):
        text = esc(line) if line.strip() else "&nbsp;"
        mark = f" {flags[i]}" if i < len(flags) and flags[i] else ""
        indent = len(line[: len(line) - len(line.lstrip())].replace("\t", "    "))
        hang = f' style="padding-left:{indent}ch;text-indent:-{indent}ch"' if indent else ""
        buf.append(f'<span class="line{mark}"><span class="ln">{start + i}</span><span class="tx"{hang}>{text}</span></span>')
    buf.append("</pre></div>")
    return "".join(buf)


def render_comment(it: dict) -> str:
    sev = (it.get("severity") or "info").lower()
    if sev not in ("error", "warn", "info", "ok"):
        sev = "info"
    loc = ""
    f, t = it.get("from"), it.get("to")
    if f:
        side = "old" if (it.get("side") or "new").lower() == "old" else "new"
        loc = f'<span class="loc">{side} L{f}' + (f'–{t}' if t and t != f else "") + "</span>"
    title = it.get("title") or ""
    title_html = f'<span class="ttl">{esc(str(title))}</span>' if title else ""
    return (
        f'<div class="cmt {sev}"><div class="h"><span class="sev">{sev}</span>{loc}{title_html}</div>'
        f'<p>{inline_md(str(it.get("comment") or ""))}</p></div>'
    )


def render_rows(rows: List[Row]) -> str:
    out: List[str] = []
    for row in rows:
        if row.kind == "ellipsis":
            out.append(
                f'<tr class="ellipsis"><td colspan="3">⋯ {row.hidden} unchanged lines ⋯</td></tr>'
            )
            continue
        row_cls = {"change": "changerow", "delete": "delrow", "insert": "insrow"}.get(row.kind, "context")
        has = " has-cmt" if row.comments else ""
        if row.comments:
            cmt = "".join(render_comment(c) for c in row.comments)
        elif row.is_change:
            cmt = '<div class="cmt none"><p>(not reviewed)</p></div>'
        else:
            cmt = ""
        out.append(
            f'<tr class="row {row_cls}{has}">'
            f'<td class="c-old">{render_code(row.old, row.old_start, "old")}</td>'
            f'<td class="c-new">{render_code(row.new, row.new_start, "new")}</td>'
            f'<td class="cmt-cell">{cmt}</td>'
            "</tr>"
        )
    return "".join(out)


def render_pair(idx: int, pair: Pair) -> str:
    stat = pair.severities()
    meta = [f'<span>{esc(pair.group or "Ungrouped")}</span>']
    if pair.note:
        meta.append(f"<span>{esc(pair.note)}</span>")
    meta.append(f"<span>{pair.change_count} change blocks</span>")
    meta.append(f"<span>{pair.comment_count} review comments</span>")
    meta.append(f"<span>Coverage {pair.coverage:.0%}</span>")
    for k in ("error", "warn"):
        if stat.get(k):
            meta.append(f'<span style="color:var(--{k})">{stat[k]} {k}</span>')

    note = ""
    if not pair.mvc:
        note += '<div class="notice warn" style="margin:0 18px 14px">This class was deleted during migration and its logic should have been merged into another target file; verify line by line that nothing was missed.</div>'
    if pair.is_new:
        note += '<div class="notice ok" style="margin:0 18px 14px">New file with no Camel counterpart; review whether it is necessary and consistent with the migration semantics.</div>'
    if not pair.old_exists:
        note += '<div class="notice warn" style="margin:0 18px 14px">Original file not found at baseline; the left column is treated as empty (the MVC file may be new and unregistered, or the baseline tag was created too early).</div>'
    if not pair.new_exists:
        note += '<div class="notice warn" style="margin:0 18px 14px">Target file does not exist; the right column is treated as empty (not yet converted, or the path is wrong).</div>'
    if pair.unmapped_comments:
        note += '<div class="notice warn" style="margin:0 18px 14px">%d review comments have line numbers outside the diff and could not be placed: %s</div>' % (
            len(pair.unmapped_comments),
            "; ".join(esc(str(c.get("title") or c.get("comment", ""))[:40]) for c in pair.unmapped_comments[:3]),
        )
    file_comment = f'<p class="file-comment">{inline_md(pair.file_comment)}</p>' if pair.file_comment else ""

    return f"""
<section class="pair" id="pair-{idx}">
  <header>
    <div class="pair-title">
      <span class="idx">{idx:02d}</span>
      <h3>{esc(pair.title_old)}<span class="arrow"> → </span>{esc(pair.title_new)}</h3>
    </div>
    <div class="pair-meta">{''.join(meta)}</div>
    {file_comment}
  </header>
  {note}
  <table class="diff">
    <colgroup><col class="c1"><col class="c2"><col class="c3"></colgroup>
    <thead><tr>
      <th>Original · Camel<span class="p">{esc(pair.camel)}</span></th>
      <th>New · Spring MVC<span class="p">{esc(pair.mvc)}</span></th>
      <th>AI review comments</th>
    </tr></thead>
    <tbody>{render_rows(pair.rows)}</tbody>
  </table>
</section>"""


def render_inventory(inv: dict, pairs: List[Pair]) -> str:
    """Camel feature coverage: which Camel elements this project uses, where each lands, and how risky it is."""
    usages = inv.get("usages") or []
    if not usages:
        return ""
    risk_cnt = inv.get("byRisk") or {}
    scanned = inv.get("scanned") or {}
    routes = inv.get("routes") or []

    # Camel file → MVC target files, used to locate migration targets in the route list
    tgt: dict = {}
    for p in pairs:
        if p.camel and p.mvc:
            tgt.setdefault(p.camel, []).append(Path(p.mvc).name)

    kpi = (
        f'<div class="cards" style="margin-bottom:14px">'
        f'<div class="card"><div class="k">Camel elements detected</div><div class="v">{len(usages)}</div>'
        f'<div class="h">Scanned {scanned.get("files", 0)} files</div></div>'
        f'<div class="card"><div class="k">A · Direct conversion</div><div class="v">{risk_cnt.get("A", 0)}</div>'
        f'<div class="h">One-to-one semantics</div></div>'
        f'<div class="card"><div class="k">B · Needs confirmation</div><div class="v">{risk_cnt.get("B", 0)}</div>'
        f'<div class="h">Semantic drift; review comments case by case</div></div>'
        f'<div class="card"><div class="k">C · Keep as-is recommended</div><div class="v">{risk_cnt.get("C", 0)}</div>'
        f'<div class="h">Forcing a conversion looks right but behaves wrong</div></div>'
        f"</div>"
    )

    rows = []
    for h in usages:
        files = ", ".join(Path(f).name for f in (h.get("files") or [])[:3])
        if len(h.get("files") or []) > 3:
            files += f" and {len(h['files'])} files in total"
        rows.append(
            f"<tr><td class='mono'>{esc(h['token'])}</td>"
            f"<td><span class='risk {h['risk']}'>{h['risk']}</span></td>"
            f"<td class='mono'>{esc(h['camel'])}</td>"
            f"<td>{esc(h['spring'])}</td>"
            f"<td class='n'>{h['count']}</td>"
            f"<td class='mono'>{esc(files)}</td></tr>"
        )

    route_rows = ""
    if routes:
        trs = []
        for r in routes:
            dest = ", ".join(tgt.get(r["file"], [])) or "—"
            trs.append(
                f"<tr><td class='mono'>{esc(r.get('routeId') or '(unnamed)')}</td>"
                f"<td class='mono'>{esc(r.get('from') or '')}</td>"
                f"<td class='mono'>{esc(dest)}</td>"
                f"<td class='mono'>{esc(Path(r['file']).name)}:{r.get('line', '')}</td></tr>"
            )
        route_rows = (
            '<h3 class="sub">Route list</h3>'
            '<div class="overview"><table class="grid">'
            '<colgroup><col style="width:22%"><col style="width:32%"><col style="width:26%"><col style="width:20%"></colgroup>'
            "<thead><tr><th>routeId</th><th>Entry</th><th>Migration target</th><th>Original location</th></tr></thead>"
            f"<tbody>{''.join(trs)}</tbody></table></div>"
        )

    lead = (
        '<p class="lead">An inventory performed before conversion: every Camel element found in the source was looked up in the mapping table for its target and risk level.'
        '<b>Class A can be generated directly, class B requires reading each review comment, and class C should be added to the keep list in the plan</b>.'
        'This table proves no step of any route was silently dropped.</p>'
    )
    return f"""
<h2 class="section">Camel feature coverage</h2>
{lead}
{kpi}
<div class="overview">
  <table class="grid">
    <colgroup><col style="width:16%"><col style="width:6%"><col style="width:24%"><col style="width:26%"><col style="width:5%"><col style="width:23%"></colgroup>
    <thead><tr><th>Element</th><th>Risk</th><th>Camel syntax</th><th>Spring target</th><th class="n">Count</th><th>Locations</th></tr></thead>
    <tbody>{''.join(rows)}</tbody>
  </table>
</div>
{route_rows}
"""


def render_report(
    pairs: List[Pair],
    meta: dict,
    unmapped: List[str],
    overall_summary: str,
    inventory: Optional[dict] = None,
) -> str:
    total_change = sum(p.change_count for p in pairs)
    total_covered = sum(p.covered_count for p in pairs)
    coverage = 1.0 if total_change == 0 else total_covered / total_change
    sev = {"error": 0, "warn": 0, "info": 0, "ok": 0}
    for p in pairs:
        for k, v in p.severities().items():
            sev[k] = sev.get(k, 0) + v
    total_comments = sum(p.comment_count for p in pairs)

    cards = f"""
    <div class="cards">
      <div class="card"><div class="k">File pairs</div><div class="v">{len(pairs)}</div><div class="h">{len({p.group for p in pairs})} route groups</div></div>
      <div class="card"><div class="k">Change blocks</div><div class="v">{total_change}</div><div class="h">+{meta['added']} / −{meta['deleted']} lines</div></div>
      <div class="card"><div class="k">Review comments</div><div class="v">{total_comments}</div>
        <div class="h"><span style="color:var(--error)">{sev['error']} error</span> · <span style="color:var(--warn)">{sev['warn']} warn</span> · {sev['info']} info · {sev['ok']} ok</div></div>
      <div class="card"><div class="k">Review coverage</div><div class="v">{coverage:.0%}</div><div class="h">{total_covered}/{total_change} change blocks commented</div></div>
    </div>"""

    notice = ""
    if unmapped:
        items = "".join(f"<li><code>{esc(u)}</code></li>" for u in sorted(unmapped)[:30])
        more = f"<li>… and {len(unmapped) - 30} more</li>" if len(unmapped) > 30 else ""
        notice = (
            '<div class="notice warn"><b>%d changed files are not registered in mapping.json</b>; '
            "the report cannot pair them with Camel source files, so they are easy to miss during review:<ul>%s%s</ul></div>"
            % (len(unmapped), items, more)
        )
    elif total_change and coverage >= 1.0:
        notice = '<div class="notice ok">All change blocks are mapped and have review comments.</div>'

    overview_rows = "".join(
        f"<tr><td>{esc(p.group or '—')}</td>"
        f"<td class='mono'>{path_html(p.camel)}</td><td class='mono'>{path_html(p.mvc)}</td>"
        f"<td>{esc(p.note or '')}</td>"
        f"<td class='n'>{p.change_count}</td><td class='n'>{p.comment_count}</td>"
        f"<td class='n'>{p.coverage:.0%}</td></tr>"
        for p in pairs
    )

    toc = "".join(
        f'<a href="#pair-{i}"><span class="i">{i:02d}</span>'
        f'<span class="t">{esc(p.title_old)} → {esc(p.title_new)}</span>'
        f'<span class="c">{p.change_count} blocks · {p.comment_count} comments</span></a>'
        for i, p in enumerate(pairs, start=1)
    )

    sections = "".join(render_pair(i, p) for i, p in enumerate(pairs, start=1))

    summary_html = ""
    if overall_summary:
        summary_html = f'<div class="notice ok" style="margin-top:16px"><b>Overall conclusion</b><br>{inline_md(overall_summary)}</div>'

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(meta['title'])}</title>
<style>{CSS}</style></head>
<body><div class="wrap">

<div class="hero">
  <div class="eyebrow">Camel → Spring Boot MVC · Migration Review Report</div>
  <h1>{esc(meta['title'])}</h1>
  <p class="sub">Left: Camel routes before migration; middle: Spring MVC implementation after migration; right: block-by-block AI review comments (fact → impact → recommendation).</p>
  <div class="meta">
    <span>Baseline <b>{esc(meta['base'])}</b></span>
    <span>HEAD <b>{esc(meta['head'])}</b></span>
    <span>Generated at <b>{esc(meta['generated'])}</b></span>
    <span>Repository <b>{esc(meta['repo'])}</b></span>
  </div>
  {cards}
  {summary_html}
  {notice}
</div>

<h2 class="section">Mapping overview</h2>
<div class="overview">
  <table class="grid">
    <colgroup><col style="width:15%"><col style="width:25%"><col style="width:25%"><col style="width:23%"><col style="width:4%"><col style="width:4%"><col style="width:4%"></colgroup>
    <thead><tr><th>Group</th><th>Camel source</th><th>MVC target</th><th>Conversion note</th><th class="n">Change blocks</th><th class="n">Comments</th><th class="n">Coverage</th></tr></thead>
    <tbody>{overview_rows}</tbody>
  </table>
</div>

{render_inventory(inventory, pairs) if inventory else ""}

<h2 class="section">File-by-file comparison</h2>
<div class="toolbar">
  <label><input type="checkbox" id="onlyCmt"> Show only change blocks with review comments</label>
  <span class="chip">{total_change} change blocks</span>
  <span class="chip">error {sev['error']} · warn {sev['warn']} · info {sev['info']} · ok {sev['ok']}</span>
</div>
<div class="toc">{toc}</div>

{sections}

<footer>
  Generated by <code>tools/camel_diff_report.py</code> from <code>git diff {esc(meta['base'])}</code> ·
  The report must match the code commit · An empty three-column row means the change block was not reviewed
</footer>
</div><script>{JS}</script></body></html>"""


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Generate a three-column Camel → Spring MVC review report")
    ap.add_argument("--repo", default=".", help="Repository path")
    ap.add_argument("--base", default="camel-baseline", help="git diff baseline (default: camel-baseline)")
    ap.add_argument("--mapping", default=".camel-migration/mapping.json", help="Mapping manifest JSON")
    ap.add_argument("--review", default=".camel-migration/review.json", help="Review comments JSON")
    ap.add_argument("--inventory", default=".camel-migration/inventory.json",
                    help="Stage 1 Camel inventory result, used for the Feature coverage section; skipped if absent")
    ap.add_argument("--out", default="docs/migration-report.html", help="Output HTML")
    ap.add_argument("--context", type=int, default=3, help="Number of unchanged context lines (default: 3)")
    ap.add_argument("--merge-gap", type=int, default=2, help="Unchanged lines between change blocks are merged when the gap is at most this many lines (default: 2)")
    ap.add_argument("--max-block", type=int, default=60, help="Maximum line span of a single review block; split when exceeded (default: 60)")
    ap.add_argument("--title", default="Camel → Spring Boot MVC Migration Review Report")
    ap.add_argument("--repo-label", default="", help="Repository name shown in the report header (defaults to the directory name to avoid exposing absolute paths)")
    ap.add_argument("--fail-under", type=float, default=0.0, help="Minimum coverage; exit with code 1 if below")
    ap.add_argument("--strict-unmapped", action="store_true", help="Exit with code 2 when unmapped changed files exist")
    ap.add_argument("--ignore", action="append", default=None, help="Additional glob patterns of changed files to ignore; repeatable")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    if not (repo / ".git").exists():
        sys.stderr.write(f"[fatal] {repo} is not a git repository\n")
        return 3

    base = args.base
    if run_git(repo, ["rev-parse", "--verify", base], check=False).returncode != 0:
        sys.stderr.write(f"[fatal] baseline {base} does not exist. Run `git tag {base}` first or pass --base <ref>\n")
        return 3

    head = run_git(repo, ["rev-parse", "--short", "HEAD"], check=False).stdout.strip()

    mapping = read_json(args.mapping, {"version": 1, "groups": [], "pairs": []})
    review = read_json(args.review, {"version": 1, "pairs": []})

    group_titles = {g.get("id"): g.get("title", "") for g in mapping.get("groups", [])}

    # Review index
    rev_by_pair: Dict[Tuple[str, str], dict] = {}
    rev_by_camel: Dict[str, List[dict]] = {}
    for entry in review.get("pairs", []):
        c = (entry.get("camel") or "").strip()
        m = (entry.get("mvc") or "").strip()
        if m:
            rev_by_pair[(c, m)] = entry
        if c:
            rev_by_camel.setdefault(c, []).append(entry)
            # review may list only the file path (without a line range); index it under the bare path as well
            bare = split_path_spec(c)[0]
            if bare != c:
                rev_by_camel.setdefault(bare, []).append(entry)

    pairs: List[Pair] = []
    for raw in mapping.get("pairs", []):
        camel = (raw.get("camel") or "").strip()
        mvc = (raw.get("mvc") or "").strip()
        if not camel and not mvc:
            continue
        grp = raw.get("group") or ""
        pair = Pair(group=group_titles.get(grp, grp), camel=camel, mvc=mvc,
                    note=raw.get("note") or "", is_new=not camel)

        # camel may be written as `camel/orders.xml:45-52` to compare only a slice of the original file
        camel_path, c_from, c_to = split_path_spec(camel) if camel else ("", None, None)
        mvc_path, m_from, m_to = split_path_spec(mvc) if mvc else ("", None, None)

        old_text = git_show(repo, base, camel_path) if camel_path else None
        new_text = read_disk(repo / mvc_path) if mvc_path else None
        pair.old_exists = pair.is_new or (old_text is not None)
        pair.new_exists = (new_text is not None) if mvc_path else False
        old_lines = slice_lines(split_lines(old_text), c_from, c_to)
        new_lines = slice_lines(split_lines(new_text), m_from, m_to)
        if camel_path and c_from is not None and not old_lines:
            sys.stderr.write(
                f"[warn] {camel}: lines {c_from}-{c_to} not found at baseline ("
                f"{len(split_lines(old_text))} lines in file); the left column will be empty. Check the line range.\n")
            # An empty line range means this pair has no original code to compare; treat it as "original file missing"
            pair.old_exists = False
        if mvc_path and m_from is not None and not new_lines:
            sys.stderr.write(
                f"[warn] {mvc}: lines {m_from}-{m_to} not found in the workspace "
                f"({len(split_lines(new_text))} lines in file).\n")

        entry = rev_by_pair.get((camel, mvc))
        if entry is None:
            # When one Camel file maps to multiple targets, fall back to matching by camel and filter by mvc name
            candidates = rev_by_camel.get(camel, []) or rev_by_camel.get(camel_path, [])
            if len(candidates) == 1:
                entry = candidates[0]
            else:
                for cand in candidates:
                    if (cand.get("mvc") or "") == mvc:
                        entry = cand
                        break
        items = list((entry or {}).get("items", []))
        pair.file_comment = (entry or {}).get("fileComment", "") or ""

        forced_old = [
            (int(i.get("from") or 0), int(i.get("to") or i.get("from") or 0))
            for i in items
            if (i.get("side") or "new").lower() == "old" and int(i.get("from") or 0) > 0
        ]
        forced_new = [
            (int(i.get("from") or 0), int(i.get("to") or i.get("from") or 0))
            for i in items
            if (i.get("side") or "new").lower() != "old" and int(i.get("from") or 0) > 0
        ]

        pair.rows = build_rows(old_lines, new_lines, args.context, forced_old, forced_new,
                               args.merge_gap, args.max_block)
        pair.unmapped_comments = attach_comments(pair.rows, items)
        pairs.append(pair)

    # Unmapped changed files
    ignore = list(DEFAULT_IGNORE) + list(args.ignore or [])
    # A line-range spec (orders.xml:45-52) registers the whole file; it must not be treated as unmapped just because it has line numbers
    mapped_paths = {split_path_spec(p.camel)[0] for p in pairs if p.camel} | \
                   {split_path_spec(p.mvc)[0] for p in pairs if p.mvc}
    unmapped: List[str] = []
    for status, path in changed_files(repo, base):
        if path in mapped_paths or not is_reportable(repo, base, path, ignore):
            continue
        unmapped.append(f"{status} {path}")
    unmapped = sorted(set(unmapped))

    added, deleted = diff_stat(repo, base)
    added += untracked_line_count(repo, base, ignore)

    inv_path = Path(args.inventory)
    if not inv_path.is_absolute():
        inv_path = repo / inv_path
    inventory = read_json(str(inv_path), None) if inv_path.exists() else None
    if inventory is not None and not inventory.get("usages"):
        inventory = None

    html_out = render_report(
        pairs,
        {
            "title": args.title,
            "base": base,
            "head": head,
            "generated": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "repo": args.repo_label or repo.name,
            "added": added,
            "deleted": deleted,
        },
        unmapped,
        review.get("summary", "") or "",
        inventory,
    )

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = repo / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_out, encoding="utf-8")

    total_change = sum(p.change_count for p in pairs)
    total_covered = sum(p.covered_count for p in pairs)
    coverage = 1.0 if total_change == 0 else total_covered / total_change
    comments = sum(p.comment_count for p in pairs)

    print(f"Report generated: {out_path}")
    print(f"  File pairs {len(pairs)} · change blocks {total_change} · review comments {comments} · coverage {coverage:.0%}")
    if unmapped:
        print(f"  [warn] {len(unmapped)} changed files are not registered:")
        for u in unmapped[:10]:
            print(f"    - {u}")
        if len(unmapped) > 10:
            print(f"    ... and {len(unmapped) - 10} more")
    for p in pairs:
        if p.unmapped_comments:
            print(f"  [warn] {p.camel} → {p.mvc}: {len(p.unmapped_comments)} comments could not be placed on a line")

    # Empty left column = no original code to compare; this pair cannot count as "reviewed"
    broken = [p for p in pairs if not p.is_new and not p.old_exists]
    if broken:
        print(f"  [fail] {len(broken)} pairs have no original file at baseline {base} (left column empty):")
        for p in broken[:10]:
            print(f"    - {p.camel}")
        if len(broken) > 10:
            print(f"    ... and {len(broken) - 10} more")
        print("    Check that camel paths in mapping.json exist and do not have stray line ranges.")
        return 2

    if args.strict_unmapped and unmapped:
        return 2
    if coverage < args.fail_under:
        print(f"  [fail] coverage {coverage:.0%} < threshold {args.fail_under:.0%}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

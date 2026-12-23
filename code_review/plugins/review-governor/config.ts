/**
 * Locate and read the reviewer concurrency cap from `security-review/config.yaml`.
 *
 * `review.max_concurrent_reviewers` in that file is the single source of truth shared
 * with `reviewctl`; this module only falls back to the legacy `maxConcurrentReviewers`
 * option (then a built-in default) when the file cannot be found or parsed.
 */
import { readFileSync } from "node:fs"
import { dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

type JsonRecord = Record<string, unknown>

const DEFAULT_MAX = 10
const CONFIG_REL = join("security-review", "config.yaml")

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === "object" && value !== null
}

function configCandidates(ctx: unknown): string[] {
  const dirs: string[] = []
  if (isRecord(ctx)) {
    for (const key of ["directory", "cwd", "workspace", "worktree", "root"]) {
      const value = ctx[key]
      if (typeof value === "string" && value.trim()) dirs.push(value)
    }
  }
  dirs.push(process.cwd())
  try {
    dirs.push(resolve(dirname(fileURLToPath(import.meta.url)), "..", ".."))
  } catch {
    // import.meta.url unavailable: ignore
  }
  return dirs.map((dir) => resolve(dir, CONFIG_REL))
}

/**
 * Read `review.max_concurrent_reviewers` from YAML text without a YAML dependency.
 * Only the top-level `review:` block is inspected; returns null when absent or invalid.
 */
export function parseMaxConcurrentReviewers(text: string): number | null {
  let inReview = false
  let childIndent = -1
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(/\s+#.*$/, "")
    const trimmed = line.trim()
    if (!trimmed || trimmed.startsWith("#")) continue
    const indent = line.length - line.trimStart().length
    if (indent === 0) {
      inReview = trimmed === "review:"
      childIndent = -1
      continue
    }
    if (!inReview) continue
    if (childIndent < 0) childIndent = indent
    if (indent !== childIndent) continue
    const match = /^max_concurrent_reviewers:\s*['"]?(\d+)['"]?\s*$/.exec(trimmed)
    if (!match) continue
    const n = Number(match[1])
    return Number.isInteger(n) && n >= 1 ? n : null
  }
  return null
}

export function resolveMaxConcurrentReviewers(ctx: unknown, options: JsonRecord): { max: number; source: string } {
  for (const path of configCandidates(ctx)) {
    try {
      const parsed = parseMaxConcurrentReviewers(readFileSync(path, "utf8"))
      if (parsed !== null) return { max: parsed, source: path }
    } catch {
      // try the next candidate location
    }
  }
  const option = typeof options.maxConcurrentReviewers === "number"
    ? options.maxConcurrentReviewers
    : Number(options.maxConcurrentReviewers)
  if (Number.isInteger(option) && option >= 1) {
    return { max: option, source: "opencode.json plugin options (security-review/config.yaml not found)" }
  }
  return { max: DEFAULT_MAX, source: "built-in default (security-review/config.yaml not found)" }
}

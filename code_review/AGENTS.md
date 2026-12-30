# AGENTS.md — Project-level operating conventions

This workspace is an **OpenCode V2** project that uses an ontology to drive multiple agents through an endpoint-centric API security code review.

## Directory layout

- `.opencode/agents/`: orchestrator `security-review-lead`, scope reviewer `api-scope-analyst`, endpoint reviewer `endpoint-reviewer`, and the standalone `issue-fixer` and `fix-reviewer` (primary; outside the review orchestration)
- `.opencode/commands/`: `/security-review`, `/security-review-report`, `/fix-issues`, `/fix-review`
- `plugins/review-governor/`: concurrency gate for native `subagent` calls (cap read from `review.max_concurrent_reviewers` in `security-review/config.yaml`, the single source of truth)
- `ontology/`: OWL ontology, SHACL shapes, OWASP API 2023 + Top 10 2025 catalog, vocabulary notes, JSON Schemas
- `.opencode/agents/endpoint-reviewer.md`: contains the "Project Authorization Notes (filled in by user)" section — users describe how this project implements authorization there, for reviewers to check against when reviewing every endpoint
- `scripts/reviewctl.py`: deterministic control plane (prepare / plan / claim / release / sync / validate / finalize / doctor)
- `scripts/fixctl.py`: standalone fix-queue control plane for `issue-fixer` (init / status / start / submit / confirm / reject / skip); state lives in `.security-fix/state.json` and is not part of the review flow
- `scripts/fixreviewctl.py`: standalone fix-review control plane for `fix-reviewer` (init / status / next / record / finalize); state lives in `.security-fix-review/state.json`, new report in `.security-fix-review/out/`
- `examples/fix-list.yaml`: sample confirmed issue list (detail + remediation) for `issue-fixer`
- `examples/fix-review-list.yaml`: sample issue status list (`fixed` / `invalid` + reason) for `fix-reviewer`
- `security-review/repo-list.yaml` (or `.yml`) / `security-review/repo-list.csv`: remote repositories to clone (`name`/`repo` + `url` + optional `branch`; configured branch when present, otherwise the default branch; default checkout `repos/<name>`). `api-scope-analyst` clones missing ones via `python3 scripts/reviewctl.py sync-repos` before the scope review
- `repos/`: sample repositories (intentionally vulnerable; replace them when onboarding real projects; local repos can also be declared in `security-review/config.yaml`)
- `.security-review/`: runtime artifacts (scope / work / out / archive); do not edit by hand
- `.security-fix-review/`: fix-review runtime state and new verification report (gitignored)

## General rules (security review agents)

1. Business source code, `security-review/`, `ontology/`, `scripts/`, `.opencode/` and `plugins/` are read-only; the only writable location is `.security-review/`, and writes should go through `reviewctl` whenever possible.
2. Review conclusions must use `srr` ontology terms: `Endpoint`, `EndpointAssessment`, `CoverageClaim`, `Finding`, `Evidence`, `Recommendation`. Do not invent controlled statuses.
3. Every finding must include real code evidence (repo-relative path, line range, verbatim snippet, explanation) and an actionable remediation; do not report without evidence.
4. Authorization review relies on the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` and repository code (no per-endpoint instructions). If an authorization dimension is judged protected (`pass`), the dimension's `evidence` must provide repo/file/line/verbatim code evidence; without code evidence it must not be marked `pass`.
5. At most `review.max_concurrent_reviewers` (in `security-review/config.yaml`, default 10) `endpoint-reviewer` subagents run concurrently; one task goes to one reviewer; never claim the same task twice.
6. Do not fabricate review results, coverage statuses, line numbers or command output; report unfinished/failed work explicitly.
7. Reply to users in English.

## Control plane quick reference

```bash
python3 scripts/reviewctl.py doctor
# If repo-list repositories are not cloned yet: api-scope-analyst runs sync-repos
python3 scripts/reviewctl.py sync-repos
python3 scripts/reviewctl.py prepare [--api-list PATH]
# Call api-scope-analyst: write back current-api-list.yaml (repo/endpoint/location details),
# generate .security-review/scope/scope-assessment.json, and run validate-scope to refresh api-list.md
python3 scripts/reviewctl.py plan
python3 scripts/reviewctl.py claim
# Call endpoint-reviewer in parallel for each returned task
python3 scripts/reviewctl.py sync
python3 scripts/reviewctl.py finalize
```

## Standalone issue fixer (outside the review orchestration)

`issue-fixer` is a separate primary agent (`/fix-issues`) for applying fixes to a list of issues the user has explicitly confirmed as valid. It is not dispatched by `security-review-lead`, does not call the review agents or `reviewctl`, and does not run as part of `/security-review`.

- It fixes **one issue at a time** and waits for explicit user confirmation after every fix before starting the next; the queue and confirmation gate are enforced by `python3 scripts/fixctl.py` with state in `.security-fix/state.json`.
- Inputs: confirmed IDs alone (`fixctl init --issues F2,F6`, reads the default `<output.dir>/out/report.json`), a report plus confirmed IDs (`fixctl init --report <report> --issues F2,F6`), or a fix list with detail and remediation (`fixctl init --list <path>`, see `examples/fix-list.yaml`). Detail, evidence and remediation come from the report/fix list; issues without detail or remediation are rejected by `init`.
- It may edit repository source and tests (the only exception to rule 1), but never `.security-review/**`, `security-review/**`, `ontology/**`, `scripts/**`, `plugins/**`, `.opencode/**`, `.git/**`, `.env`/keys, or `.security-fix/state.json` directly.
- It does not commit or push unless the user explicitly asks.

```bash
python3 scripts/fixctl.py init --issues F2,F6                        # default report
python3 scripts/fixctl.py init --report .security-review/out/report.json --issues F2,F6
python3 scripts/fixctl.py start        # blocked (exit 2) while a fix awaits user confirmation
python3 scripts/fixctl.py submit --summary "..." --files "repos/..." --verification "pytest -q (12 passed)"
python3 scripts/fixctl.py confirm      # only after explicit user confirmation
python3 scripts/fixctl.py reject --reason "..."   # send the current fix back for changes
```

## Standalone fix reviewer (outside the review orchestration)

`fix-reviewer` is a separate **read-only** primary agent (`/fix-review`) that takes an issue status list marking each issue `fixed` or `invalid` (with a reason for invalid), re-checks each issue against current code from its detail, and writes a new verification report. It never calls the review agents, `reviewctl`, or `fixctl`, and never edits code or review artifacts.

- The list marks each issue as `fixed` or `invalid`; `invalid` requires a `reason` (see `examples/fix-review-list.yaml`). Detail/evidence/remediation are read from the source report (`<output.dir>/out/report.json`, normally `.security-review/out/report.json`) or `.security-fix/state.json` when not inline.
- Verdicts: `fixed` → `verified_fixed` / `partially_fixed` / `not_fixed`; `invalid` → `invalid_confirmed` / `invalid_rejected`. Every verdict needs current-code evidence whose `quote` matches the cited lines.
- Output: `.security-fix-review/out/report.json` and `report.md` with summary counts (verified fixed, partially fixed, not fixed, invalid confirmed/rejected) and per-issue verdicts; state lives in `.security-fix-review/state.json` and is managed only by `python3 scripts/fixreviewctl.py`.

```bash
python3 scripts/fixreviewctl.py init --list examples/fix-review-list.yaml
python3 scripts/fixreviewctl.py next
python3 scripts/fixreviewctl.py record --id SR-001 --verdict verified_fixed --summary "..." --evidence-json '[{"repo":"...","file":"...","line_start":1,"line_end":2,"quote":"..."}]'
python3 scripts/fixreviewctl.py finalize
```

For detailed semantics see `README.md` and `ontology/vocabulary.md`.

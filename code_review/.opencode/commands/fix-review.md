---
description: Re-check issues claimed as fixed or invalid against current code and produce a new verification report (standalone fix reviewer; read-only)
agent: fix-reviewer
---

Run the standalone fix-review workflow with the `fix-reviewer` agent. This is outside the API security review and issue-fixing flows: do not call `security-review-lead`, `api-scope-analyst`, `endpoint-reviewer`, `issue-fixer`, `reviewctl`, or `fixctl`.

User input (issue status list path, optional report path, plus notes): $ARGUMENTS

Follow `.opencode/agents/fix-reviewer.md` exactly:

1. Build or resume the review queue with `python3 scripts/fixreviewctl.py`:
   - `python3 scripts/fixreviewctl.py init --list <issue list path>` (add `--report <report path>` if the list lacks detail or the report is not at the default location).
   - The list marks each issue as `fixed` or `invalid`; `invalid` requires a reason. Detail/evidence/remediation are read from the list, the source report, or `.security-fix/state.json`.
   - If state already exists, show `status` and continue it; only use `--reset` with explicit user agreement. If the list is missing or an issue has no detail, ask for it.
2. Loop `python3 scripts/fixreviewctl.py next` for each pending issue: inspect the current code against the issue detail and claim, decide the allowed verdict honestly (`verified_fixed` / `partially_fixed` / `not_fixed` for fixed claims; `invalid_confirmed` / `invalid_rejected` for invalid claims), and record it with `record` plus current-code evidence (`--evidence-json` or `--evidence FILE`). Do not edit any code.
3. When `next` reports `ALL ISSUES REVIEWED`, run `python3 scripts/fixreviewctl.py finalize` and report the new report paths (`.security-fix-review/out/report.json`, `.security-fix-review/out/report.md`), summary counts, and the per-issue verdicts; call out fixes still open and rejected invalid claims.

Reply in English; never modify repository files, review artifacts, or state files directly; never commit or push.

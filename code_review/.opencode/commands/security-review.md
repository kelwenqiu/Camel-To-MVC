---
description: Run the ontology-driven multi-agent API security code review (multiple repositories, endpoint-centric, parallel reviewers up to the configured cap)
agent: security-review-lead
---

Run an end-to-end API security code review on the current workspace.

Additional user requirements (may be empty): $ARGUMENTS

Requirements:

1. Follow the `security-review-lead` workflow exactly: `doctor → (api-scope-analyst sync-repos when repos from repo-list.yaml are missing) → prepare → api-scope-analyst scope review → plan → claim/parallel endpoint-reviewer → sync → finalize`.
2. API list: if the additional requirements above provide a file path, pass it to `reviewctl.py prepare --api-list`; otherwise use the `security-review/config.yaml` configuration or auto-detection. When no API list file exists, generate a candidate list by code scanning and have `api-scope-analyst` verify it against the route code.
3. Authorization review requirements are written in the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` (no `authorization-rules.yaml`, and no per-endpoint instructions): users can describe how this project implements authentication/object-level/function-level/property-level authorization for reviewers to check against for every endpoint; if not filled in, reviewers judge from repository code only. If protection is judged to exist (`pass`), it must be justified with repo/file:line + verbatim code evidence; without evidence it must not be marked `pass`. `doctor` reports whether these notes are filled in.
4. Never run more parallel reviewers than `review.max_concurrent_reviewers` in `security-review/config.yaml` (default 10; the single source of truth for `claim` and `review-governor`); each task goes to exactly one `endpoint-reviewer`; only dispatch tasks returned by `claim`.
5. Repositories declared in `security-review/repo-list.yaml` are cloned by `api-scope-analyst` (`python3 scripts/reviewctl.py sync-repos`) before scope analysis: the configured `branch` is used when present, otherwise the remote default branch; existing checkouts are left untouched.
6. Final report in English: run ID, overall status, what was reviewed, what was covered, findings summary (including code locations for critical/high), code evidence status for authorization passes, report paths and limitations.

---
description: Do not re-review; only validate existing results and regenerate the report
agent: security-review-lead
---

Only perform the wrap-up; do not dispatch `endpoint-reviewer` again. Additional user requirements (may be empty): $ARGUMENTS

Run in order:

1. `python3 scripts/reviewctl.py doctor`
2. `python3 scripts/reviewctl.py sync`
3. If `sync` reports `needs_fix` tasks and you judge that the user wants them fixed, follow the `security-review-lead` workflow to `claim` and retry; otherwise go straight to:
4. `python3 scripts/reviewctl.py finalize`

Report in English: report status, task completion, coverage numbers, finding counts and report paths; honestly state any incomplete tasks or tasks that failed validation.

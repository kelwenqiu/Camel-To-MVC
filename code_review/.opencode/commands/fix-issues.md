---
description: Fix user-confirmed valid issues one at a time (standalone issue-fixer; waits for your confirmation after every fix)
agent: issue-fixer
---

Run the standalone issue-fixing workflow with the `issue-fixer` agent. This is outside the API security review orchestration: do not call `security-review-lead`, `api-scope-analyst`, `endpoint-reviewer` or `reviewctl`.

User input (confirmed issue IDs, an issue list, or report path + IDs, plus optional notes): $ARGUMENTS

Follow `.opencode/agents/issue-fixer.md` exactly:

1. Build or resume the queue with `python3 scripts/fixctl.py` using only the issues the user explicitly confirmed as valid:
   - IDs only: `python3 scripts/fixctl.py init --issues <ID,ID,...>` (reads the default report `<output.dir>/out/report.json`)
   - report + IDs: `python3 scripts/fixctl.py init --report <report path> --issues <ID,ID,...>`
   - fix list: `python3 scripts/fixctl.py init --list <fix list path>`
   - If the queue already exists, show `status` and continue it; only `--reset` when the user explicitly agrees.
   - If the user gave no confirmed issue list, ask for it (including each issue's detail and remediation advice) and do not edit code.
2. Run `python3 scripts/fixctl.py start`. If blocked because a fix is awaiting confirmation, present the pending fix and ask the user to confirm or request changes; do not edit code.
3. Fix **only the current issue**, following its detail and remediation; verify with the repository's tests/checks.
4. Submit with `python3 scripts/fixctl.py submit --summary ... --files ... --verification ...`, report the changes and verification, ask for explicit confirmation, and **stop**.
5. Proceed to the next issue only after the user explicitly confirms (`fixctl.py confirm`); handle change requests with `reject` and iterate on the same issue; `skip` only when the user asks or agrees.
6. Reply in English; do not commit, push, or modify protected paths (`security-review/`, `ontology/`, `scripts/`, `plugins/`, `.opencode/`, `.security-review/`, `.git/`, secrets). When the queue is exhausted, print the final summary.

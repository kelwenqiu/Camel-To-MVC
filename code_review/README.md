# Ontology-Driven API Security Code Review for OpenCode

Use an **OWL 2 ontology (`urn:srr:`) + SHACL + JSON Schema** to constrain a set of [OpenCode V2](https://opencode.ai/docs/) agents that perform static security review of **multiple repositories** in one workspace with **endpoints as the entry point**: one primary orchestrator, one subagent for **API review scope**, and up to `review.max_concurrent_reviewers` `endpoint-reviewer` subagents reviewing in parallel (default **10**, configured in one place: `security-review/config.yaml`). Coverage includes **authorization (authentication / object-level / function-level / property-level)** and **all 20 categories of OWASP API Security Top 10 2023 + OWASP Top 10 2025**, producing a structured report of what was reviewed, what was covered, what the issues are, where they appear in code, and how to fix them.

There is no separate authorization rules YAML, and no per-endpoint review instructions (there are many endpoints, so none are written per endpoint). Project-level authorization review requirements live in **one single entry point**: the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md`, where the user describes in a few sentences how this project implements authorization (authentication method and token verification location, object-level ownership/tenant fields, function-level roles/permissions and administrator role, property-level writable/sensitive field rules, out-of-repo control boundaries). Every `endpoint-reviewer` reads this section before reviewing any endpoint and checks whether the code really implements the stated controls; if the section is not filled in, the reviewer judges from repository code only and does not assume out-of-repo controls exist. Whether or not it is filled in, any authorization dimension judged **"protected" (`pass`)** must include **code evidence** in the result (`repo` / `file` / line number / verbatim `quote`) showing where the protection is implemented; **a `pass` without code evidence is rejected by validation**.

> ⚠️ `repos/orders-api` and `repos/admin-bff` are **deliberately vulnerable** demo repositories used only to demonstrate the review workflow and report output. **Do not deploy them.**

---

## Features

| Capability | Implementation |
|---|---|
| Ontology modeling | `ontology/review-ontology.ttl` (OWL) + `review-shapes.ttl` (SHACL) + `context.jsonld` (JSON-LD) + `schemas/*.schema.json` |
| Multi-agent collaboration | Primary `security-review-lead`, scope subagent `api-scope-analyst`, review subagent `endpoint-reviewer` |
| Standalone issue fixing (outside the review flow) | Primary `issue-fixer` agent + `scripts/fixctl.py` queue: fixes only user-confirmed issues from their detail + remediation, one at a time, and blocks the next issue until the user confirms the submitted fix (`reject` sends the same issue back for changes) |
| Standalone fix review (outside the review and fixing flows) | Read-only primary `fix-reviewer` agent + `scripts/fixreviewctl.py`: takes an issue list marking each issue `fixed` or `invalid` (with a reason), re-checks every issue against current code from its detail, and produces a new verification report (`.security-fix-review/out/report.json` / `report.md`) |
| Configurable parallelism cap | `review.max_concurrent_reviewers` in `security-review/config.yaml` (default 10); `reviewctl claim` and the `review-governor` plugin both read this single value, and the plugin blocks calls beyond it per session |
| Endpoint as entry point | Every task, assessment, coverage claim, finding and evidence hangs off an `Endpoint` (`ep-<hash>`) |
| Project authorization notes (single entry point) | Written in the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` (between `<!-- AUTHORIZATION:BEGIN -->` and `<!-- AUTHORIZATION:END -->`), shared by all endpoints, not repeated per endpoint; `doctor`/`prepare` report whether it is filled in, and when not filled in the reviewer judges from code only |
| Four authorization dimensions | `authentication` / `object_level` / `function_level` / `property_level`, statuses `pass｜fail｜not_applicable｜not_assessed` |
| Authorization pass requires code evidence | `pass` must include `authorization.<dimension>.evidence[]`; the validator checks each item for file existence, valid line numbers, and a `quote` that is contiguous verbatim text in the cited lines |
| Dual OWASP coverage | Every endpoint reports 20 controlled statuses: `API1:2023…API10:2023` and `A01:2025…A10:2025` |
| API list provided or generated | User-provided `.yaml/.json/.csv/.md`; when absent, static scanning of Python/JS/TS/Go/Java routes produces candidates for `api-scope-analyst` to verify |
| Multiple repositories in one workspace | `repos[]` in `security-review/repo-list.yaml`/`.yml` or `security-review/repo-list.csv` (Git URL + optional branch; cloned into `repos/` by `api-scope-analyst`) and/or `repos[]` in `security-review/config.yaml` (local checkouts); the repository name participates in endpoint ID hashing; tasks are sharded by repository |
| Structured reports | `report.json / report.md / report.html / findings.csv / coverage.csv`, with an authorization evidence section, quality gates and exit codes |
| Deterministic control plane | `scripts/reviewctl.py`: `prepare → plan → claim → sync → finalize`, with a retryable, reclaimable task state machine |

---

## Architecture and Workflow

```
User: /security-review [API list path]
        │
        ▼
security-review-lead (primary, sole orchestrator)
   │ 1. reviewctl doctor / prepare        ── config checks, API list normalization or scanning, write the API Review List (repo name + endpoint)
   ├─► api-scope-analyst (subagent ×1, serial) ── first clone missing repos from security-review/repo-list.yaml/.yml/.csv (configured branch, else default branch) into repos/, then locate repos from the API list, generate the review list (repo name + endpoint), write scope-assessment.json
   │ 2. reviewctl plan                    ── shard by repository + risk, generate task prompt files (pointing at the project authorization notes and evidence requirements)
   │ 3. Loop: reviewctl claim (returns up to review.max_concurrent_reviewers)
   ├─► endpoint-reviewer (subagent ×N, N ≤ cap, parallel in background) ── each task writes one result JSON (authorization pass with code evidence) and self-validates
   │ 4. reviewctl sync                    ── strict validation of results (Schema + ontology invariants + verbatim evidence checks), update states
   │ 5. reviewctl finalize                ── aggregate, deduplicate, coverage, quality gates, 5 report artifacts
   ▼
Final reply: status / what was reviewed / what was covered / finding summary / authorization protections and code evidence / report paths / limitations
```

> **Standalone issue fixing is separate.** The flow above only reviews and reports. Applying fixes for user-confirmed findings is handled by the independent primary agent `issue-fixer` (`/fix-issues`, state managed by `scripts/fixctl.py`); it is never dispatched by `security-review-lead` and does not run inside this orchestration. See [Standalone Issue Fixer](#standalone-issue-fixer-outside-the-review-flow).

**Why is the concurrency plugin needed?** OpenCode V2's `subagent` tool always runs in the background and returns a `sessionID` immediately, so "tool call returned" cannot be used to detect that concurrency has ended. `plugins/review-governor` uses a **permit transfer** model:

1. `execute.before` intercepts `subagent` calls initiated by the primary (`agent = endpoint-reviewer`) and asks `ReviewGate` for a permit; if none is available it waits (FIFO queue).
2. When the child session is actually created (`session.created`, with `parentID` belonging to the primary and `agent = endpoint-reviewer`), the `pending` permit is converted into an occupied slot for that `sessionID`.
3. When the child session ends (`session.execution.succeeded｜failed｜interrupted` or `session.deleted`), the slot is released and waiters are woken.
4. When `execute.after` reports `error`, `launchFailed()` returns the permit to avoid leaks when the child session was never created.

So even if the primary fires more `subagent` calls than the cap at once, the number of reviewers actually running at any moment never exceeds `review.max_concurrent_reviewers` (default 10). The plugin reads that value from `security-review/config.yaml`; the `maxConcurrentReviewers` option in `opencode.json` is only a fallback when the file cannot be read.

---

## Directory Layout

```text
.
├── opencode.json                     # OpenCode V2 config: default_agent, instructions, plugin and options
├── AGENTS.md                         # Project-level operating conventions (shared by primary and subagents)
├── .opencode/
│   ├── agents/
│   │   ├── security-review-lead.md   # primary orchestrator: 7-step workflow, least privilege
│   │   ├── api-scope-analyst.md      # subagent: clone repos from repo-list.yaml/.yml/.csv (configured branch or default), locate repos, generate review list and scope-assessment.json
│   │   ├── endpoint-reviewer.md      # subagent: contains Project Authorization Notes (filled in by user); reviews endpoints per task, writes only its own result file
│   │   ├── issue-fixer.md            # standalone primary (not part of review): fixes user-confirmed issues one at a time, waits for confirmation after each fix
│   │   └── fix-reviewer.md           # standalone read-only primary: re-checks issues claimed fixed/invalid and writes a new verification report
│   └── commands/
│       ├── security-review.md        # /security-review [API list path]
│       ├── security-review-report.md # /security-review-report: finalize and regenerate reports only
│       ├── fix-issues.md             # /fix-issues [confirmed issue IDs | report + IDs | fix list]
│       └── fix-review.md             # /fix-review [issue status list]
├── plugins/review-governor/
│   ├── gate.ts                       # pure TS concurrency gate (permit transfer, FIFO, integer >= 1 validation)
│   ├── config.ts                     # reads review.max_concurrent_reviewers from security-review/config.yaml
│   └── index.ts                      # OpenCode plugin: event subscriptions + tool hooks
├── ontology/
│   ├── review-ontology.ttl           # OWL 2 ontology (classes, properties, cardinality, disjointness, NamedIndividuals)
│   ├── review-shapes.ttl             # SHACL shapes
│   ├── context.jsonld                # JSON-LD @context
│   ├── vocabulary.md                 # terminology, controlled statuses, 7 invariants
│   ├── owasp-catalog.yaml            # 20 categories: review questions, code signals, evidence requirements, not-applicable conditions
│   └── schemas/
│       ├── api-list.schema.json      # normalized API list (repo name + endpoint + location)
│       ├── scope-assessment.schema.json
│       ├── task-result.schema.json   # endpoint-reviewer output (additionalProperties: false)
│       └── report.schema.json        # final report
├── security-review/
│   ├── config.yaml                   # local repos, concurrency, sharding, exclusions, output directory
│   ├── repo-list.yaml                # remote Git repos to clone (name, url, optional branch, optional path)
│   └── repo-list.csv                 # optional CSV alternative: name,url,branch,path,description (same behavior)
├── scripts/
│   ├── reviewctl.py                  # review control plane CLI entry point
│   ├── fixctl.py                     # standalone fix-queue control plane (init/start/submit/confirm/reject/skip)
│   ├── fixreviewctl.py               # standalone fix-review control plane (init/status/next/record/finalize)
│   └── security_review/              # config / apilist / scanner / planner / validate / report / html_report / workflow
├── repos/                            # demo repositories (orders-api: FastAPI; admin-bff: Express)
├── examples/
│   ├── api-list/                     # sample user API lists (YAML / CSV / Markdown)
│   ├── repo-list.csv                 # sample CSV repository list (name, url, optional branch) for api-scope-analyst
│   ├── fix-list.yaml                 # sample confirmed issue list (detail + remediation) for issue-fixer
│   ├── fix-review-list.yaml          # sample issue status list (fixed / invalid + reason) for fix-reviewer
│   └── demo-report/                  # full report generated from the demo repositories (JSON/MD/HTML/CSV)
├── tests/                            # pytest tests (165)
├── package.json / tsconfig.plugin.json
├── requirements.txt / pytest.ini
├── .security-review/                 # review runtime artifacts (scope / work / out / archive), rebuildable at any time via prepare
├── .security-fix/                    # issue-fixer runtime queue state (gitignored), managed by scripts/fixctl.py
└── .security-fix-review/             # fix-review runtime state and new verification report (gitignored), managed by scripts/fixreviewctl.py
```

---

## Quick Start

### 1. Environment

- [OpenCode V2](https://opencode.ai/docs/) (install the CLI per the official docs, e.g. `curl -fsSL https://opencode.ai/v2/install | bash` or `npm install -g @opencode/cli`)
- Python 3.11+
- Python dependencies: `pip install -r requirements.txt`
- (Optional) Node.js 22+ for plugin type checking: `npm install && npm run typecheck:plugin`

### 2. Run the Demo

```bash
# Option A: open this directory in OpenCode (opencode.json sets default_agent=security-review-lead)
opencode
# Then type the slash command:
#   /security-review
# Or specify an API list:
#   /security-review examples/api-list/orders-api.yaml

# Option B: use the deterministic control plane only (no LLM, useful for checking artifacts)
python3 scripts/reviewctl.py status
python3 scripts/reviewctl.py finalize
```

`.security-review/` currently holds the artifacts of one completed demo review run (all 5 tasks `done`), and `examples/demo-report/` is a copy of the same report:

```text
report status: complete_with_limitations
endpoints: total=10 reviewed=10 partial=0 not_reviewed=0
tasks: done=5/5 failed=0 open=0
findings: total=19 (critical 5, high 8, medium 3, low 3, info 0)
owasp coverage: 81.3% | authorization decided: 100.0% (pass 2, all with code evidence)
```

Coverage below 100% is the **honest result of static review**: `needs_context` (such as supply chain, out-of-repo gateway configuration, business policy) and `not_applicable` (such as a health check that involves no object/function authorization) are not forced into "checked / passed". Every authorization dimension has been decided (100.0%): `fail` is backed by findings, `not_applicable` is explained in `reason`, and the only 2 `pass` results (property-level filtering for search and refund) include real code evidence from the repository.

### 3. Adopt It for Real Repositories

1. Edit `security-review/repo-list.yaml` (or `repo-list.csv`; remote repositories: `name` + `url` + optional `branch`; when `branch` is omitted the remote default branch is cloned) and/or `security-review/config.yaml` (`repos[]` with local checkout paths already in the workspace), and adjust `max_concurrent_reviewers`, `endpoints_per_task`, `exclude`. Repositories from the repo list are cloned into `repos/` by `api-scope-analyst` (`python3 scripts/reviewctl.py sync-repos`) before the scope review.
2. (Recommended) Provide an API list: place it at `security-review/api-list.yaml` (or `.json/.csv/.md`), or point `api_list.path` in `config.yaml`, or run `prepare --api-list <path>`. If none is provided, `prepare` statically scans the code to generate a candidate list for `api-scope-analyst` to verify against route registrations.
3. (Recommended) Edit the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` and describe this project's authorization implementation in a few sentences (authentication method, object-level ownership fields, role/permission model, property-level rules, out-of-repo controls). This single description is shared by all endpoints; there is no need to write instructions in the API list or per endpoint. It can also be left blank (the reviewer judges from repository code only, and `doctor` warns that it is not filled in).
4. Run `/security-review` in OpenCode, or drive the `reviewctl` flow manually.
5. If old demo artifacts are not needed: delete `.security-review/` (or just run `prepare`, which archives the old run to `.security-review/archive/<run_id>/`).
6. To apply fixes for findings you have confirmed as valid, use the standalone fixer (not part of the review flow): `/fix-issues F2,F6` (reads `.security-review/out/report.json`), `/fix-issues <report path> F2,F6`, or `/fix-issues examples/fix-list.yaml` — it fixes one issue at a time and waits for your confirmation after each fix.
7. To re-verify issues marked `fixed` or `invalid` (with a reason), use the standalone read-only fix reviewer: `/fix-review examples/fix-review-list.yaml` — it re-checks each issue against current code from its detail and writes a new report to `.security-fix-review/out/report.json` and `report.md`.

---

## Roles and Permissions

OpenCode V2 agent files live at `.opencode/agents/<name>.md` and declare permissions in the frontmatter `permissions` block (the last matching rule wins; everything is allowed by default, so each agent explicitly narrows its permissions).

| Agent | mode | Writes | Shell execution | Network / subagent | Responsibility |
|---|---|---|---|---|---|
| `security-review-lead` | `primary` | Only `.security-review/**` | Only `reviewctl.py` commands `doctor/prepare/plan/claim/release/sync/status/finalize/validate-scope` | webfetch/websearch/execute forbidden; `subagent` limited to `api-scope-analyst`, `endpoint-reviewer` | Orchestration, claiming, dispatch, aggregation, reporting |
| `api-scope-analyst` | `subagent` | Only `.security-review/scope/**` | Only `reviewctl.py validate-scope*` and `reviewctl.py sync-repos*` | Forbidden | Clone missing repos from `repo-list.yaml`/`.yml`/`.csv` (`sync-repos`), locate repos from the API list, generate the review list (repo name + endpoint) and `scope-assessment.json` |
| `endpoint-reviewer` | `subagent` | Only `.security-review/work/results/**` | Only `reviewctl.py validate*` | Forbidden | Review endpoints one by one, write the result corresponding to `tasks/task-XXX.json` |
| `issue-fixer` | `primary` (standalone) | Repository source/tests for the active issue and `.security-fix/input.yaml`; `state.json` is written only by `fixctl`; protected paths denied | Any command needed to inspect/test the repository | Forbidden | Fix user-confirmed issues one at a time (detail + remediation); wait for explicit user confirmation after each fix before starting the next |
| `fix-reviewer` | `primary` (standalone, read-only) | None (all edits denied; state and report written only by `fixreviewctl`) | Any read-only command needed to inspect/verify the repository | Forbidden | Re-check issues claimed `fixed` or `invalid` against current code from their detail, record evidence-backed verdicts, and produce a new verification report |

All review agents are forbidden from reading or writing `.env`, `.env.*` (except `.env.example`), `*.pem`, `*.key`; review agents never modify business source code. The standalone `issue-fixer` (not part of the review flow) may edit repository code for the confirmed issue, but never `.security-review/**`, `.security-fix/state.json`, `security-review/**`, `ontology/**`, `scripts/**`, `plugins/**`, `.opencode/**`, `.git/**` or secrets. The standalone `fix-reviewer` is read-only and edits nothing.

---

## Ontology Layer (`ontology/`)

### Classes and Relations (`urn:srr:`)

- Scope: `Workspace → Repository → Endpoint` (with `CodeLocation`, `EntryPoint`), `EndpointGroup`
- Authorization: `AuthorizationDimension`; code evidence for authorization protections points from `CoverageClaim` to `Evidence` via the `protectionEvidence` relation
- Taxonomy: `OWASPCategory` (`catalogId`, `taxonomy`)
- Run: `ReviewRun`, `ScopeAssessment`, `ReviewTask` (`TaskState`), `TaskResult`
- Conclusions: `EndpointAssessment`, `CoverageClaim` (`protectionEvidence` points to code evidence for authorization `pass`), `Finding`, `Evidence`, `Recommendation`, `Limitation`, `ReviewReport`

### Controlled Statuses

| Dimension | Values |
|---|---|
| Authorization dimension status | `pass` · `fail` · `not_applicable` · `not_assessed` |
| OWASP coverage status | `checked_no_issue` · `issue_found` · `not_applicable` · `needs_context` · `not_assessed` |
| Endpoint review status | `reviewed` · `partial` · `not_reviewed` |
| Severity / confidence | `critical/high/medium/low/info` · `high/medium/low` |
| Task state | `pending → dispatched → done｜needs_fix｜failed` |

### 7 Invariants (hard-checked by `validate.py`, see `ontology/vocabulary.md`)

1. **Endpoint identity**: `endpoint_id = "ep-" + sha1(repo, METHOD, normalized_path)[:10]`, with method/path taken from the API list.
2. **Evidence first**: every `Finding` has at least one `Evidence`; `repo/file` exists, line numbers are within bounds, span ≤ 250 lines, and `quote` must appear inside the cited lines.
3. **Honest coverage**: endpoints marked `reviewed` must have no `not_assessed`; any `not_applicable` must state a reason in `coverage_notes`; `not_reviewed` must not claim any conclusions.
4. **Bidirectional consistency**: an endpoint category is `issue_found` ⇔ a finding for the same endpoint and category exists in `findings`; authorization dimension `fail` ⇒ at least one finding is associated with that endpoint.
5. **Task boundary**: `assessments` must cover exactly all endpoints in the task; findings may only reference endpoints in this task.
6. **Authorization conclusions require code evidence**: authorization dimension `pass` must provide at least one code evidence item in `authorization.<dimension>.evidence[]` (`repo`, `file`, `line_start/line_end`, contiguous verbatim `quote`, `explanation`), and the validator checks file, line numbers and text item by item; `not_applicable` must provide a `reason`. The project authorization notes (`.opencode/agents/endpoint-reviewer.md`) are review requirements, not a substitute for code evidence.
7. **Task-limited concurrency**: only tasks returned by `claim` may be dispatched, and concurrency must not exceed `max_concurrent_reviewers` (single source: `security-review/config.yaml`).

### OWASP Catalog (`owasp-catalog.yaml`)

- `owasp_api_2023`: API1–API10 (BOLA, Broken Auth, BOPLA, Resource Consumption, BFLA, Business Flows, SSRF, Misconfiguration, Inventory, Unsafe Consumption)
- `owasp_top10_2025`: A01–A10 (including A03 Software Supply Chain Failures, A09 Security Logging and Alerting Failures, A10 Mishandling of Exceptional Conditions, etc.)
- Each category contains: `name`, `focus`, `endpoint_questions`, `code_signals`, `review_evidence`, `not_applicable_when`, `maps_to`; `reviewctl prepare` renders a catalog summary into every task prompt file.

---

## Multi-Repository Workspaces

Remote repositories to clone are declared in `security-review/repo-list.yaml` (or `repo-list.yml`) or `security-review/repo-list.csv`:

```yaml
version: 1
repos:
  - name: orders-api
    url: https://github.com/your-org/orders-api.git
    branch: main            # optional; omit to clone the remote default branch
    path: repos/orders-api  # optional; default repos/<name>
    description: Python FastAPI order service
  - name: admin-bff
    url: git@github.com:your-org/admin-bff.git
    # no branch -> remote default branch
    description: Node.js Express admin backend BFF
```

The same list can be provided as CSV at `security-review/repo-list.csv` (all existing repo-list files are merged; duplicate names error):

```csv
name,url,branch,path,description
orders-api,https://github.com/your-org/orders-api.git,main,,Python FastAPI order service
admin-bff,git@github.com:your-org/admin-bff.git,,repos/admin-bff,Node.js admin BFF
```

- Header aliases: `name` (`repo`, `repository`, `service`, `project`), `url` (`repo_url`, `git_url`, `clone_url`, `remote`), `branch` (`ref`), `path` (`dir`), `description` (`notes`). With no `url` column, `repo`/`repository` may hold the URL itself.
- Empty `branch` (or no `branch` column) → remote default branch; empty `path` → `repos/<name>`; empty `name` → derived from the URL. Blank lines and `#` comments are ignored; headerless CSV is read as `url[,branch]`.

Local repositories that already exist in the workspace can still be declared in `security-review/config.yaml`:

```yaml
version: 1
repos:
  - name: orders-api
    path: repos/orders-api
    description: Python FastAPI order service
  - name: admin-bff
    path: repos/admin-bff
    description: Node.js Express admin backend BFF
api_list:
  path: security-review/api-list.yaml   # optional; auto-detect/scan when missing
  auto_detect: true
review:
  max_concurrent_reviewers: 10   # single source: reviewer concurrency cap (any integer >= 1)
  endpoints_per_task: 2          # 1..8
  max_task_attempts: 2           # max attempts before validation failure gives up
  stale_task_minutes: 45         # used with claim --reclaim-stale
  include_tests: false
  exclude: ["**/node_modules/**", "**/tests/**", ...]
output:
  dir: .security-review
```

- Repository paths must be inside the workspace root. `config.yaml` `repos` must exist on disk; repo-list entries may be cloned on demand (their checkout directory may be missing). Repo-list entries take precedence over `config.yaml` entries with the same name. `output.dir` must not overlap a repository directory.
- **Cloning**: `api-scope-analyst` runs `python3 scripts/reviewctl.py sync-repos` first. It clones every missing repo-list repository into `path` (default `repos/<name>`): with `--branch <branch> --single-branch` when `branch` is set, or the remote default branch when omitted (shallow clone, depth 1). Existing checkout directories are left untouched. `prepare`/`doctor` warn about repositories that are not cloned yet; an API list can still be normalized while they are pending, but the scope review cannot complete until they are cloned.
- Endpoint IDs include the repository name in the hash; tasks are grouped by repository and then sharded in descending `risk_score` order (`risk_score` combines method, number of path parameters and keyword weights: `>=38 high`, `>=20 medium`, otherwise `low`).
- Reports give endpoint counts, endpoint coverage and finding locations per repository (`repo/file:line`).
- The `authorization` config block is no longer supported; if `config.yaml` still contains an old `authorization:` section, `prepare`/`doctor` fail with a clear error telling you to remove it.

---

## API Review Scope: User-Provided or Generated from Code

### Lookup Order (`prepare`)

1. `--api-list <path>` (must be inside the workspace)
2. `api_list.path` in `config.yaml`
3. Auto-detect: `security-review/api-list.{yaml,yml,json,csv,md}` → workspace root `api-list.{yaml,yml,json,csv,md}`
4. If none exist → scan code to generate candidates (`source=generated`)

### Supported Formats

YAML / JSON (a list, or `{endpoints: [...]}` / `apis` / `api_list` / `routes` keys); CSV (with header); Markdown tables. Field aliases:

| Canonical field | Accepted aliases |
|---|---|
| `repo` | `repository` / `service` / `project` / `repo_name` / `repo_path` / `repo_folder` (value is a repository name from `repo-list.yaml` / `config.yaml`; optional for a single repository; for multiple repositories, missing values are resolved by the rules below) |
| `method` | `http_method` / `verb` (missing or `*` → `ANY`) |
| `path` | `url` / `uri` / `route` / `endpoint` (parameters are normalized: `<int:id>`, `:id`, `[id]`, `{id:int}` → `{id}`; query/hash/duplicate slashes/trailing slashes removed) |
| `handler` | `operation_id` / `operationId` / `function` |
| `file` | `source_file` / `sourceFile` (path relative to the repository) |
| `auth_hint` | `auth` / `authentication` |

### Project Authorization Notes (Single Entry Point, No Per-Endpoint Instructions)

The API list / review list describes scope only: `repo name` + endpoint (`method` / `path` / location details), with no per-endpoint instructions. There are many endpoints and none are written individually; project-level authorization implementation notes are kept in one place — the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` — and shared by all endpoints:

```markdown
<!-- AUTHORIZATION:BEGIN -->
- Authentication: all /api/** are validated by the API gateway using OIDC JWT (RS256); in the service, the auth middleware parses and verifies signature and expiry;
- Object-level: orders are checked with order.user_id == token.sub; admins may access across users;
- Function-level: /api/admin/** is role=admin only, enforced by the requireAdmin middleware;
- Property-level: PATCH allows writing only email/displayName; passwordHash must never be serialized in responses;
- Out-of-repo: TLS termination, WAF, rate limiting and audit logging are handled by the gateway and are not visible in repository code.
<!-- AUTHORIZATION:END -->
```

- `doctor` and `prepare` check this section: real content → `pass` (`prepare` prints the character count and writes `manifest.authorization_entry`); only the placeholder comment or blank → `warn` (runs are allowed; the reviewer judges from code only).
- Before each review, the reviewer reads the latest content of that file from disk (not a cached prompt). If the notes conflict with the code (claiming a protection that cannot be found, that applies to only some routes, or that is defined but unused), the code wins: record `fail` / a finding, or explain the discrepancy in `reason`.
- API list entries do not need and must not contain an `instructions` field; `api-scope-analyst` does not generate per-endpoint instructions and does not modify that agent file.

### Semantic Difference Between the Two Sources

| | `provided` (user-provided) | `generated` (scanned) |
|---|---|---|
| `api-scope-analyst` | **Must not add or remove endpoints**; must locate missing `repo` values under the repository folder and fill them in (recorded in `changes.corrected`), and complete `file`, `line`, `handler` and other location details | Must verify route registrations framework by framework; may add/remove/correct, recording in `changes.added/removed/corrected` respectively |
| Validation | `changes.added` / `changes.removed` must be empty (enforced by `validate-scope`) | No such restriction |
| Endpoint ID | Computed from normalized `repo/method/path` when not explicitly provided; an explicit `id` must match `^ep-[a-z0-9]{8,16}$` and must not conflict | Same |

`prepare` writes the normalized `.security-review/scope/current-api-list.yaml` (machine-readable) and `api-list.md` (API Review List: repo name + endpoint, grouped by repository). See `examples/api-list/` for samples (`orders-api.yaml`, `all-apis.csv`, `all-apis.md`).

### API List → Locate Repo → Review List → Task Dispatch

1. **Locate the repo**: the `repo` field of an API list entry can match a repository name in `repo-list.yaml` / `config.yaml`, a repository path (such as `repos/orders-api`), or the last path segment. With multiple repositories and an entry lacking `repo`, `prepare` tries to match automatically by scan results (method + path) or the `file` field; a unique match is filled in directly with a warning to verify.
2. **api-scope-analyst generates the review list**: `current-api-list.yaml` is the **review list** for this run; each entry contains `repo` (repo name) + endpoint (`method`, `path`) and location details. If `prepare` cannot match uniquely (nothing found / same route in multiple repositories), `repo` is left empty; `api-scope-analyst` searches repository directories declared in `repo-list.yaml` / `config.yaml` one by one for route registrations and handlers and fills `repo` with the matching repository name (recorded in `changes.corrected`). If it truly cannot be matched to any repository, leave it empty and write it to `unresolved`; `validate-scope` and `plan` then fail with a clear error rather than guessing or silently skipping. `api-list.md` also renders a per-repository view under `## Review List (by repository)` (each endpoint listing `repo`, `handler/file`). After `validate-scope` passes, `reviewctl` automatically re-renders `api-list.md` from `current-api-list.yaml`, so the two files do not need manual syncing.
3. **Dispatch as tasks**: `reviewctl plan` slices the review list into tasks by repository (`endpoints_per_task` controls endpoints per task; set it to `1` for one task per endpoint). The task file table lists `endpoint_id | repo (repo name) | method | path (endpoint) | handler | Code location` row by row, and section 2 requires the reviewer to read the project authorization notes first.
4. **Lead calls endpoint-reviewer**: `reviewctl claim` output (text and `--json`) lists `repo=` and `endpoint: <id> | <repo> | <METHOD> /path` details per task; the orchestrator must explicitly write the repo name and endpoint list into the `endpoint-reviewer` prompt, one task per reviewer, at most `max_concurrent_reviewers` in parallel. The reviewer's `repo` in evidence and endpoint assessments follow this list.

### Static Scanner Coverage (when `source=generated`)

- **Python** (AST, falling back to regex on failure): FastAPI/Flask decorators (`@app/@router/@bp.get/post/...`), `add_api_route`, `APIRouter`/`Blueprint` `prefix` and `include_router(prefix=)`, `route(..., methods=[...])`
- **JS/TS**: Express/Koa-style `app/router.get(...)`, `app.use('/api', router)` mount prefixes, `Router()` declarations, Fastify `route({method,url})`; inline handlers are recorded as `<inline>`
- **Go**: Gin/Echo/Fiber `.GET/.POST/...`, `http.HandleFunc("/path", h)`, `.Methods(...)`
- **Java/Kotlin**: Spring `@GetMapping/@PostMapping/...` (including path-less annotations), `@RequestMapping(method=RequestMethod.X)`, class-level prefixes
- Skips `node_modules`, `vendor`, `dist`, build directories and test files (`include_tests: true` includes them); skips files > 1MB; every result carries `confidence`, `line` and `snippet`, is conservative and explainable, and leaves dynamic registration to scope verification.

---

## Authorization Review: Project Authorization Notes + Code Evidence

### How the Project Authorization Notes Are Used

The project authorization notes are written in the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` and are **review requirements**, not "proof of passing". The reviewer re-reads that section from disk at the start of every task:

- **Filled in**: check for each endpoint whether the code really implements the stated controls. For example, if the notes say `/api/admin/**` is `role=admin` only and enforced by `requireAdmin`, check the routes and middleware that it is actually mounted and cannot be bypassed; if a claimed protection cannot be found in code, applies to only some routes, or is defined but unused, mark `fail`, raise a finding, and explain the conflict in `reason`. New discoveries outside the notes must still be reported.
- **Not filled in**: judge from repository code only; do not assume out-of-repo protections; state in `limitations` that the project authorization notes are not filled in. When protection depends on an out-of-repo gateway and no code evidence can be given, do not disguise it as `pass`; use `not_assessed` (`partial` status) and explain.
- The notes may lag behind the code: **when the notes and the code conflict, the code wins**. After editing the notes there is no need to rerun `prepare`; just run `plan` again and dispatch reviewers (they read the latest content). If tasks are already running, they must be re-dispatched for the new notes to take effect.

### Status Semantics

- `pass`: **server-side protection is implemented**. At least one code evidence item must also be provided in `authorization.<dimension>.evidence[]`; `validate` checks that `repo/file` exists, line numbers are valid and `quote` is contiguous verbatim text within those lines. **A `pass` without evidence is invalid**.
- `fail`: code evidence shows the control is missing, bypassable or fail-open; `findings` in this task must contain a finding for that endpoint (invariant 4).
- `not_applicable`: the dimension genuinely does not apply to this endpoint; state the reason in `reason` (and record it in `coverage_notes`).
- `not_assessed`: relevant code was not read; not allowed when `review_status=reviewed` (invariant 3), and under `partial` it fails the `authorization_decided` gate.

Authorization dimensions no longer have `needs_policy`, and there is no `policy_gaps` section. If whether protection is sufficient depends on out-of-repo information (such as gateway authentication, tenant model, business approval rules), describe the boundary in the project authorization notes; the reviewer can still only conclude based on the code read and code evidence, explain the boundary in `reason` or `limitations`, and must not fabricate.

### Code Evidence in Task Results (Required for `pass`)

```json
"authentication": {
  "status": "pass",
  "reason": "The route enforces JWT signature and expiry validation via Depends(get_current_user).",
  "evidence": [
    {
      "repo": "orders-api",
      "file": "app/auth.py",
      "line_start": 9,
      "line_end": 14,
      "quote": "jwt.decode(token, JWT_SECRET, algorithms=[\"HS256\"], options={\"verify_signature\": True})",
      "explanation": "jwt.decode verifies the signature with default options and checks exp; raises 401 on failure."
    }
  ]
}
```

Validation and aggregation chain:

- `validate` / `sync`: require non-empty `evidence` for every `pass` dimension and run evidence validation item by item (file exists, belongs to that repository, line numbers in bounds, `quote` is contiguous verbatim text, sensitive files rejected).
- `report.json`: top-level `authorization_evidence[]` aggregates authorization status and evidence per endpoint × dimension; `summary.authorization_pass_total` and `summary.authorization_pass_with_evidence` give total pass count and how many have evidence.
- Quality gate `authorization_decided`: requires 100% of authorization dimensions decided (no `not_assessed`) and `auth_evidence_missing == 0`; the message shows `pass=… (with code evidence …), fail=…, not_assessed=…, pass without evidence=…`.
- Report MD chapter 4 `## 4. Authorization Protections and Code Evidence` and the HTML `#auth-evidence` card area list the four dimension statuses, reasons and evidence text per endpoint.

---

## Deterministic Control Plane: `reviewctl`

```bash
python3 scripts/reviewctl.py [--root .] [--config security-review/config.yaml] <command>
```

| Command | Purpose |
|---|---|
| `doctor [--json]` | Check config, `repo_list` and repositories (warns when a repo-list repository is not cloned yet), TTL/SHACL, catalog consistency, Schema loadability, enum sync, whether project authorization notes are filled in (`authorization_entry`), API list, current run, and agent/plugin files |
| `sync-repos [--repo NAME] [--json]` | Clone missing repositories declared in `security-review/repo-list.yaml`/`.yml`/`.csv` into their `path` (default `repos/<name>`; configured `branch` when present, otherwise the remote default branch); existing checkouts are left untouched |
| `prepare [--api-list PATH]` | Archive old run → read/scan and normalize the API list → record `authorization_entry` status → write `manifest.json`, `scope/current-api-list.yaml`, `scope/api-list.md` (API Review List) |
| `plan [--allow-missing-scope]` | Validate `scope-assessment.json` → generate `work/plan.json`, `work/tasks/task-XXX.md` (referencing the project authorization notes and evidence requirements) |
| `claim [--limit N] [--reclaim-stale] [--json]` | Sync existing results first, then claim up to `min(N, max_concurrent_reviewers)` tasks (`pending` first, then `needs_fix` with `attempts < max_task_attempts`) |
| `release TASK_ID [--reason]` | Return a task to `pending` when launching fails (`dispatched` rolls back `attempts`) |
| `sync [--json]` | Validate all existing result files: valid → `done`; invalid → `needs_fix` (attempt limit reached → `failed`) |
| `validate --file F [--task-id ID] [--json]` | Schema + ontology invariant validation of a single result (evidence line numbers/quote checks, authorization pass evidence, bidirectional coverage consistency, etc.) |
| `validate-scope --file F [--json]` | Validate the scope assessment (source consistency, endpoint count, repository coverage, provided lists may not add/remove); refreshes `scope/api-list.md` when valid |
| `finalize [--strict] [--fail-on critical|high|medium|low]` | Validate and aggregate → generate 5 reports; `--strict` returns 1 when status is not `complete`; `--fail-on` returns 3 when findings meet the threshold |
| `status [--json]` | Current run, API list source, scope and task counts |

Exit codes: `0` success; `1` validation failure or `--strict`; `2` config/usage/state error; `3` `--fail-on` hit.

The task prompt file (`work/tasks/task-XXX.md`) contains: run_id, endpoint table, required reading (first item is the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md`), **authorization review and code evidence** (judge from project authorization notes and repository code; JSON example and rules showing `pass` must carry `evidence`), the 7-step review method, coverage matrix requirements, finding criteria, output JSON structure, and the validation command; on retry, the previous validation errors are appended automatically.

---

## Parallelism Control: One Config Value, Two Enforcement Points

The concurrency cap is configured **in one place**: `review.max_concurrent_reviewers` in `security-review/config.yaml` (any integer >= 1, default 10). Two independent mechanisms read the same value; either one alone enforces the cap:

1. **Control plane (`reviewctl`)**: `claim` (without `--limit`) returns at most `max_concurrent_reviewers` tasks per call and marks them `dispatched` immediately; they cannot be claimed again until finished; `--reclaim-stale` reclaims lost tasks older than `stale_task_minutes`. `claim --limit N` can only lower the batch size below the cap.
2. **Runtime plugin (`review-governor`)**:
   - Enabled in `opencode.json`: `plugins: [{ package: "./plugins/review-governor", options: { orchestratorAgent: "security-review-lead", reviewerAgent: "endpoint-reviewer" } }]`. The plugin reads `review.max_concurrent_reviewers` from `security-review/config.yaml` at startup (restart OpenCode after changing it); no concurrency number is duplicated in `opencode.json`.
   - Counts only `subagent` calls initiated by the orchestrator targeting `endpoint-reviewer`; permits transfer to the child session at `session.created` and are released when session execution ends or the session is deleted; `execute.before` waits for a permit, so calls beyond the cap block instead of failing.
   - `gate.ts` is a pure TypeScript state machine: `acquire / childCreated / childStarted / childFinished / childDeleted / launchFailed / stats / dispose`, and the constructor validates the concurrency value as an integer >= 1.

The orchestrator prompt also requires: only dispatch tasks returned by `claim` in each round, and never dispatch the same task twice in one round. Even if the model violates this, the plugin enforces it.

---

## Review Results and Reports

### Task Results (`work/results/task-XXX.json`)

`task-result.schema.json` top level: `@type: srr:EndpointReviewTaskResult`, `run_id`, `task_id`, `reviewer`, `scope.assessments[]` (one per endpoint), `scope.excluded[]`, `scope.limitations[]`, `findings[]`. Each endpoint assessment contains `endpoint_id`, `repo`, `method`, `path`, `review_status`, `entry` (entry file/line), `summary`, `files_examined`, `authorization` (four dimensions, each with `status`, `reason`, and `evidence[]` required for `pass`), `owasp_api`, `owasp_web`, `coverage_notes`.

Every finding must contain:

- **What the issue is**: `title`, `description`, `impact`, `preconditions`, `severity`, `confidence`, `categories` (OWASP IDs), `cwe`
- **Where the issue appears in code**: `evidence[]` (`repo`, `file`, `line_start/end`, contiguous verbatim `quote`, `explanation`)
- **Concrete remediation**: `recommendation.summary`, `steps[]`, `code_example` (defensive example), `verification` (executable verification steps)

### Final Reports (`.security-review/out/`, copy in `examples/demo-report/`)

| File | Contents |
|---|---|
| `report.json` | Complete `srr:ReviewReport` (with `@context`, endpoint assessments, coverage matrix, findings, `authorization_evidence`, limitations, quality gates) |
| `report.md` | English report: executive summary and gates; **what was reviewed** (repositories, tasks, per-endpoint records); **what was covered** (two OWASP tables for API/Web + four-dimension authorization table + coverage definitions); **authorization protections and code evidence**; **findings** (`SR-001…` summary table + details: issue, impact, preconditions, vulnerable code, remediation steps, code example, verification, references); limitations; artifacts |
| `report.html` | Self-contained single-file HTML (no external resources) with the `#auth-evidence` authorization evidence card area, suitable for sharing/archiving |
| `findings.csv` | Finding details (endpoint, categories, CWE, file and line range, fingerprint, source task) |
| `coverage.csv` | Per endpoint × authorization dimension / 20 OWASP categories coverage status |

Aggregation logic: findings with the same root cause across tasks (`repo/file/line_start/line_end` + CWE or first category match) are merged, keeping the highest severity and confidence and the union of endpoints/categories/evidence/source tasks; findings are ordered by severity and location and assigned `SR-xxx` and a `sha256` fingerprint. Endpoints not covered by completed tasks get a synthetic `not_reviewed` assessment rather than being silently ignored.

Quality gates: `scope_assessed` (warn), `all_tasks_valid`, `all_endpoints_reviewed`, `owasp_coverage`, `authorization_decided` (100% decided and no `pass` missing evidence). Overall status: all pass → `complete`; core complete but some gates fail → `complete_with_limitations`; tasks or endpoints uncovered → `incomplete`.

---

## Standalone Issue Fixer (Outside the Review Flow)

`issue-fixer` is a **separate primary agent** (`.opencode/agents/issue-fixer.md`) invoked via `/fix-issues` or by selecting the agent. It is not part of the multi-agent review orchestration: `security-review-lead` never dispatches it, it never calls the review agents or `reviewctl`, and it does not change review artifacts.

It takes a **user-confirmed valid issue list** (each issue with detail and remediation advice), fixes **one issue at a time**, verifies the change, and **waits for explicit user confirmation before starting the next issue**.

### Inputs

- **Confirmed IDs only** (default): `python3 scripts/fixctl.py init --issues F2,F6` — reads the aggregated report at `<output.dir>/out/report.json` (normally `.security-review/out/report.json`) and copies only those findings (detail, evidence, `recommendation`) into the queue, so the fixer works from the report without the user pasting details.
- **Explicit report + confirmed IDs**: `python3 scripts/fixctl.py init --report path/to/report.json --issues F2,F6` — same, for a report at another path.
- **Fix list file** (YAML/JSON list, or `{issues: [...]}`): `python3 scripts/fixctl.py init --list examples/fix-list.yaml`. Each entry requires `id`, `title`, `description`/`detail`, and `remediation`/`recommendation`; optional `severity`, `impact`, `evidence`, `endpoint_ids`.
- `init` rejects issues missing detail or remediation, duplicate IDs, and unknown IDs; it never treats a whole report as confirmed.

### Queue and confirmation gate

State lives in `.security-fix/state.json` (gitignored), managed only through `scripts/fixctl.py`:

```text
queued ──start──► in_progress ──submit──► awaiting_confirmation ──confirm──► confirmed
                      ▲                          │
                      └──────── reject ──────────┘   (same issue stays active for rework)
   any non-confirmed issue ──skip──► skipped
```

| Command | Effect |
|---|---|
| `fixctl.py init --issues IDS` / `init --report PATH --issues IDS` / `init --list PATH [--issues IDS]` | Build the queue from user-confirmed issues; `--issues` alone uses the default report (`--reset` replaces an existing queue) |
| `fixctl.py status [--json]` | Show queue state, active issue and counts |
| `fixctl.py start [--json]` | Start the next queued issue, or resume the active one; **exit 2 / `blocked` while an issue awaits confirmation** |
| `fixctl.py submit --summary TEXT [--files a,b] [--verification TEXT]` | Mark the active fix as awaiting user confirmation (records revision, files, verification) |
| `fixctl.py confirm` | Record the user's explicit confirmation; clears the active issue and prints the next queued ID |
| `fixctl.py reject --reason TEXT` | Send the current fix back (`in_progress`) with feedback; keeps the same issue active |
| `fixctl.py skip --reason TEXT [--issue ID]` | Skip the active or a queued issue |

The loop enforced by the prompt and `fixctl`:

1. `start` → read detail/evidence/remediation → inspect code (if the code does not match the issue, stop and ask).
2. Make a minimal fix in the target repository, add/adjust tests, run the relevant tests/checks; never weaken tests or security controls.
3. `submit` → report changed files, verification commands/results and risks → **ask the user to confirm and stop**.
4. Only on explicit confirmation: `confirm` → `start` next issue. On change requests: `reject` → revise the same issue → `submit` again. `start` refuses to advance while `awaiting_confirmation`, so the next issue cannot begin by accident.

`issue-fixer` may edit repository source/tests and write `.security-fix/input.yaml`, but cannot edit `.security-review/**`, `.security-fix/state.json`, `security-review/**`, `ontology/**`, `scripts/**`, `plugins/**`, `.opencode/**`, `.git/**`, or secrets; it does not commit or push unless explicitly asked.

---

## Standalone Fix Review (Outside the Review and Fixing Flows)

`fix-reviewer` is a **separate read-only primary agent** (`.opencode/agents/fix-reviewer.md`) invoked via `/fix-review` or by selecting the agent. It is not part of the multi-agent review flow or the issue-fixing flow: it never calls `reviewctl`/`fixctl` or other agents, and it never modifies repositories, review artifacts, or state files directly.

It takes an **issue status list** that marks each issue as `fixed` or `invalid` (invalid requires a reason), **re-checks every issue against current code** using the issue's detail, records a verdict with code evidence, and writes a **new verification report**.

### Input

YAML/JSON list with `issues: [...]` (see `examples/fix-review-list.yaml`):

| Field | Required | Notes |
|---|---|---|
| `id` | yes | Report ID (`SR-001`) or a unique `local_id`; a list-only ID must carry `detail` inline |
| `status` | yes | `fixed` or `invalid` (`resolved`, `false_positive` accepted as aliases) |
| `reason` | for `invalid` | Why the issue is invalid; a `note` is also accepted for `fixed` claims |
| `title`, `description`/`detail`, `severity`, `evidence`, `remediation`/`recommendation` | no | Read from the source report (default `<output.dir>/out/report.json`, normally `.security-review/out/report.json`) or `.security-fix/state.json` when omitted; inline values win |

### Verdicts

| Claim | Allowed verdicts | Meaning |
|---|---|---|
| `fixed` | `verified_fixed` / `partially_fixed` / `not_fixed` | Flaw is gone across the cited paths / some paths, fields, or tenants are still affected / flaw remains or the change is ineffective |
| `invalid` | `invalid_confirmed` / `invalid_rejected` | The stated reason holds against current code/config / the issue is real despite the claim |

Every verdict requires at least one current-code evidence item (`repo`, `file`, `line_start`, `line_end`, `quote`); `record` checks that the quote appears verbatim in the cited lines and rejects a verdict that does not match the claimed status.

### Queue and report

State lives in `.security-fix-review/state.json` (gitignored), managed only through `scripts/fixreviewctl.py`:

| Command | Effect |
|---|---|
| `fixreviewctl.py init --list PATH [--report PATH] [--reset]` | Build the review queue from the issue status list; rejects missing reasons on invalid issues, unknown statuses, duplicate IDs, and issues without detail |
| `fixreviewctl.py status [--json]` | Show claimed statuses, verdicts and counts |
| `fixreviewctl.py next [--json]` | Print the next pending issue (detail, claim, reason, allowed verdicts) or `ALL ISSUES REVIEWED` |
| `fixreviewctl.py record --id ID --verdict V --summary TEXT [--evidence FILE \| --evidence-json JSON] [--files ...] [--verification ...] [--force]` | Record an evidence-backed verdict (`--force` replaces an existing verdict) |
| `fixreviewctl.py finalize` | Require all issues reviewed, then write `.security-fix-review/out/report.json` and `report.md` |

The new report contains `summary` counts (`verified_fixed`, `partially_fixed`, `not_fixed`, `invalid_confirmed`, `invalid_rejected`, `fixed_claims_still_open`, `invalid_claims_rejected`) and, per issue, the claimed status/reason, the detail, the verdict, the re-check summary, current-code evidence, files checked, and verification commands/results.

---

## Ontology Layer (`ontology/`)

## Examples and Verification

### Demo Repositories (Deliberately Vulnerable)

| Repository | Endpoints | Typical issues (see demo report) |
|---|---|---|
| `orders-api` (FastAPI) | 6 | JWT `verify_signature: False` (complete authentication bypass), order detail BOLA, refund privilege escalation, search SQL injection (f-string), receipt SSRF + full order exfiltration, export of all orders (with email/card_last4), missing audit logs |
| `admin-bff` (Express) | 4 | Hardcoded JWT secret, `exec` command injection, `error.message` leakage, user list missing admin check and returning passwordHash, PATCH missing authorization + Mass Assignment self-escalation, avatar path traversal, `requireAdmin` defined but unused |

### Tests

```bash
python3 -m pytest -q          # 165 tests, about 3 minutes (many subprocess CLI end-to-end cases)
```

Coverage: config validation and boundaries (including rejection of the removed `authorization` block and YAML/CSV repo-list parsing, merging and clone branch selection); API list path normalization, aliases, deduplication, ID conflicts, CSV/MD/YAML parsing, lookup priority and API Review List rendering; placeholder/filled detection for project authorization notes (doctor and prepare); the four-language scanner and directory skipping; all result invariants (evidence line numbers/quote/sensitive files, authorization pass with valid evidence, bidirectional coverage consistency, status validity); scope validation (including provided lists forbidding additions/removals); `prepare→plan→claim→release→sync` retries and stale reclaim; finding deduplication and report gates; `finalize --strict` / `--fail-on` exit codes; ontology/SHACL/Schema consistency; demo report Schema and verbatim verification of all evidence (including authorization evidence); standalone fix queue (`fixctl`: report/fix-list intake, detail+remediation validation, one-issue-at-a-time gate, confirmation/reject/skip transitions).

> `pytest.ini` sets `addopts = -p no:pylama` to avoid a broken `pylama` pytest plugin in some environments (`ModuleNotFoundError: pkg_resources`). Remove that line if your environment is healthy.

### Plugin Type Checking

```bash
npm install
npm run typecheck:plugin
```

`plugins/review-governor` passes `tsc --strict` type checking (`@opencode/plugin@2.6.7`), and `gate.ts` has been exercised with Node to verify the permit-transfer state machine (with the default cap of 10, 12 concurrent requests → 10 get permits immediately, 2 queue; permits stay `pending` before child session creation; waiters are released automatically when child sessions end).

### `doctor` Output (Example)

```text
[PASS] config: security-review/config.yaml
[PASS] repo_list: security-review/repo-list.yaml (0 repositories)
[PASS] repo:orders-api: repos/orders-api
[PASS] repo:admin-bff: repos/admin-bff
[PASS] repos_count: 2 repositories
[PASS] ontology: review-ontology.ttl: 432 triples
[PASS] shacl: review-shapes.ttl: 150 triples
[PASS] owasp_catalog: API 10 categories, Web 10 categories
[PASS] schema:api-list.schema.json: loadable
[PASS] schema:task-result.schema.json: loadable
[PASS] schema:scope-assessment.schema.json: loadable
[PASS] schema:report.schema.json: loadable
[PASS] schema_vocab_sync: task-result enums match constants
[WARN] authorization_entry: The Project Authorization Notes section of .opencode/agents/endpoint-reviewer.md is not filled in: reviewers will judge from repository code only; describe this project's authorization implementation between <!-- AUTHORIZATION:BEGIN --> and <!-- AUTHORIZATION:END -->
[WARN] api_list: No API list found; prepare will scan code to generate a candidate list
[PASS] prepared_run: manifest.json exists
[PASS] scope_assessment: generated
[PASS] file:.opencode/agents/security-review-lead.md: present
[PASS] file:.opencode/agents/api-scope-analyst.md: present
[PASS] file:.opencode/agents/endpoint-reviewer.md: present
[PASS] file:.opencode/agents/issue-fixer.md: present
[PASS] file:plugins/review-governor/index.ts: present
doctor: OK
```

---

## Limitations and Notes

- **Static review only**: the application is not run, no dynamic penetration testing is performed, and no network access is made; runtime configuration (gateway, WAF, CORS, rate limiting, centralized logging) that is not visible is marked `needs_context` rather than assumed to exist or not.
- **Authorization conclusions are bounded by code evidence**: `pass` only means that protection was seen in the code read and evidence was provided; controls outside the repository (gateway, upstream services, business policy) cannot be proven with repository code, so the reviewer does not mark `pass` based on them and explains this in `reason` / `limitations`.
- **Project authorization notes are review requirements, not proof of passing**: they describe how the project "claims" authorization works; the reviewer still verifies code per endpoint and provides evidence, and when the notes conflict with code the code wins, with the discrepancy explained in `reason` or `coverage_notes`.
- **The scanner is conservative**: it only recognizes common route registration styles; dynamic registration, metaprogrammed routes and framework magic methods require `api-scope-analyst` or a user-provided API list.
- **Demo data is small**: `needs_context` is relatively high (supply chain, version management, business approval policy); in real projects, fill in the project authorization notes in `.opencode/agents/endpoint-reviewer.md` first, then rerun after extending the review scope according to `limitations`.
- **Remediation guidance is defensive**: `code_example` shows secure patterns and contains no runnable exploits.
- **Sensitive file protection**: agent permissions and the validator both reject `.env`, `*.pem`, `*.key` as evidence; evidence snippets must be contiguous verbatim text from real files.
- **Handler names in sample API lists**: user-provided lists are authoritative; when generated by scanning, inline handlers are recorded as `<inline>`.

## Troubleshooting

| Symptom | Resolution |
|---|---|
| `config.yaml` reports "no longer supports the authorization block" | Remove the `authorization:` section from `config.yaml`; project authorization notes belong in the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` |
| `validate` reports "authorization dimension ... is marked pass but provides no code evidence" | Add real code locations and verbatim `quote` to `authorization.<dimension>.evidence[]` in the result JSON, or change the status to `fail` (with a finding) or `not_applicable` (with a `reason`) |
| `validate` reports that the evidence `quote` is not within the line range / the file does not exist | Re-read the repository file and verify `file`, `line_start`, `line_end` and contiguous text; do not quote code from memory |
| `doctor` reports `authorization_entry` as warn | The "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` still contains only the placeholder comment; this is not an error (the reviewer judges from code only). Fill it in between `<!-- AUTHORIZATION:BEGIN -->` and `<!-- AUTHORIZATION:END -->` and it turns pass |
| The project authorization notes were edited, but the reviewer still uses the old notes | Notes are read at task start; after editing, run `plan` again (task files point to the latest notes) and re-dispatch reviewers — already running subagents do not reload the file |
| `plan` reports "Scope assessment missing" | Have `api-scope-analyst` generate `.security-review/scope/scope-assessment.json`; for debugging only, use `plan --allow-missing-scope` |
| `plan` reports that endpoints are not matched to a repository yet | `current-api-list.yaml` has entries with an empty `repo`: have `api-scope-analyst` locate the repo under the repository directories from `config.yaml` and fill it in (keeping `id`/`method`/`path`), then run `validate-scope` and `plan` again |
| A task is stuck in `needs_fix` / `failed` | Check the validation errors printed by `reviewctl sync` or `last_validation_errors` in `plan.json`; fix the result and run `sync`; a `failed` task can be `release`d and `claim`ed again |
| A task stays `dispatched` for a long time | Run `reviewctl claim --reclaim-stale` to reclaim tasks older than `stale_task_minutes` |
| More reviewers run in parallel than configured | Confirm `opencode.json` loads `./plugins/review-governor` and the agent names in options match the actual ones (defaults `security-review-lead` / `endpoint-reviewer`); the plugin logs `max concurrent reviewers = N (source: ...)` at startup — if the source is not `security-review/config.yaml`, check the file is readable and restart OpenCode |
| A subagent cannot write results | Check that `endpoint-reviewer` permissions allow only `.security-review/work/results/**`; result files must strictly match the Schema (`additionalProperties: false`) |
| Running `pytest` reports `pkg_resources` | Use the bundled `pytest.ini`, or run `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest -q` |
| `npm install` is blocked by a mirror | `npm install --registry=https://registry.npmjs.org` |

See `ontology/vocabulary.md` for more terminology and mappings, and `AGENTS.md` for project operating conventions.

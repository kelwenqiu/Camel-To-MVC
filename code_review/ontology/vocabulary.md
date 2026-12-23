# Ontology usage guide (required reading for agents)

This directory is the shared "semantic layer" of the whole review system. Agents do not use vague words such as `auth`, `finding` or `covered` by intuition; they map them to the classes, properties and controlled statuses below. Field names in JSON artifacts correspond one-to-one with ontology terms; `reviewctl` validates results against these constraints.

- Ontology: `ontology/review-ontology.ttl` (OWL 2, including authorization evidence relations such as `protectionEvidence`)
- Shape constraints: `ontology/review-shapes.ttl` (SHACL)
- JSON-LD context: `ontology/context.jsonld`
- OWASP review question catalog: `ontology/owasp-catalog.yaml`
- Executable JSON Schemas: `ontology/schemas/*.json`

Namespace: `srr: <urn:srr:>`, version `1.0.0`.

## 1. Core classes

| Class | Meaning | Key constraints |
|---|---|---|
| `srr:Workspace` | A workspace containing multiple repositories, configuration and runtime artifacts | `hasRepository` at least one repository |
| `srr:Repository` | A code repository | Identified uniquely by `name` in the configuration |
| `srr:Endpoint` | An HTTP API endpoint | Identity = `(repo, httpMethod, normalizedPath)`; exactly one `inRepository` |
| `srr:EntryPoint` | Location of a route declaration/handler | `filePath` is repo-relative |
| `srr:ReviewTask` | An endpoint shard assigned to one reviewer subagent | At least one `reviewsEndpoint`; an endpoint belongs to at most one active task at a time |
| `srr:TaskResult` | Complete structured output of one task | Corresponds to exactly one `ReviewTask`; valid only after passing Schema and `reviewctl` validation |
| `srr:EndpointAssessment` | "What was reviewed and what was covered" for a single endpoint | Assesses exactly one endpoint and must cover the 4 authorization dimensions and 20 OWASP categories |
| `srr:CoverageClaim` | An explicit coverage claim for a category or authorization dimension | Must take one of the controlled statuses |
| `srr:Finding` | An issue with evidence, impact and remediation | At least 1 endpoint, 1 OWASP category, 1 evidence item, exactly 1 recommendation |
| `srr:Evidence` | Code evidence supporting a finding or proving an authorization protection | Exactly 1 `CodeLocation`, including repository, file, start/end line, verbatim snippet, explanation |
| `srr:Recommendation` | Remediation advice | Summary, steps, verification; may include a code example |
| `srr:ReviewReport` | Aggregated report | Aggregates valid results and explicitly exposes uncovered endpoints and failed tasks |

## 2. Controlled statuses

**Authorization dimension status** (`authorizationStatus`):

| Status | When to use |
|---|---|
| `pass` | Authentication/object-level/function-level/property-level protection is implemented in code, **and that dimension's `evidence` must provide repo/file/line/quote code evidence**; without code evidence it must not be marked pass |
| `fail` | Concrete code evidence shows the authentication/object-level/function-level/property-level control is missing, bypassable or fail-open; findings must contain an issue for the endpoint |
| `not_applicable` | The dimension genuinely does not apply to this endpoint (e.g. authorization dimensions of a public health check); a reason must be given |
| `not_assessed` | Relevant code was not read or is out of scope; never disguise as passing, and it will fail the authorization quality gate |

**OWASP coverage status** (`coverageStatus`):

| Status | When to use |
|---|---|
| `checked_no_issue` | The relevant code path was read and no issue of this category was found; not "did not look but assumed fine" |
| `issue_found` | An issue of this category exists, and `findings` in the same result must contain an issue for the same category and endpoint |
| `not_applicable` | No attack surface for this category at this endpoint (must give a reason) |
| `needs_context` | Requires deployment, gateway, database or runtime information outside the repository |
| `not_assessed` | Not checked; counts as a coverage gap |

**Review status** (`reviewStatus`): `reviewed` (entry point, auth chain, data access, response/outbound/error handling all read), `partial` (only part of the chain covered), `not_reviewed`.

## 3. Invariants that must hold

1. **Endpoint identity**: `repo + method + normalizedPath` is unique; the same path in different repositories is two different endpoints.
2. **Evidence first**: a `Finding` cannot be created without a verifiable repo-relative path, line numbers and verbatim snippet. `reviewctl` checks that the file exists, line numbers are valid, and the snippet really appears within those lines.
3. **Honest coverage**: every endpoint must explicitly report the 4 authorization dimensions, 10 API categories and 10 Web categories. `issue_found` must be supported by a finding; `checked_no_issue` cannot be justified by empty phrases like "nothing found".
4. **Authorization conclusions must have code evidence**: `authorization-rules.yaml` is no longer used, and there are no per-endpoint instructions; project-level authorization notes live in the "Project Authorization Notes (filled in by user)" section of `.opencode/agents/endpoint-reviewer.md` for reviewers to check against for every endpoint. Whether or not the notes are filled in, if protection is judged to exist (`pass`), the dimension's `evidence` must provide repository, file, line numbers and verbatim snippet; `reviewctl validate` checks the code location and verbatim text. Without code evidence it must not be marked `pass`; if protection is missing, mark `fail` and raise a finding; only genuinely inapplicable dimensions may be `not_applicable` with a stated reason.
5. **Actionable remediation**: every recommendation must state where to change, how to change, and how to verify; never just "strengthen validation".
6. **Task boundary**: findings must reference endpoints within the task; a shared root cause (such as a global JWT validation flaw) may reference multiple endpoints within one task, and cross-task duplicates are merged by the aggregator by "evidence location + category" while preserving sources.
7. **Task-bounded concurrency**: at most `review.max_concurrent_reviewers` (in `security-review/config.yaml`, default 10) `endpoint-reviewer` subagents run concurrently, and one task goes to exactly one reviewer.

## 4. Dual OWASP coverage

- Primary catalog: **OWASP API Security Top 10 2023** (`owasp_api_2023`).
- Companion catalog: **OWASP Top 10 2025** (`owasp_top10_2025`).
- Every endpoint must report a status for all 20 categories; the two catalogs are not one-to-one, and `maps_to` in `owasp-catalog.yaml` is only a hint, not an equivalence.
- The 2025 edition folds SSRF into `A01:2025`, adds `A10:2025` (Mishandling of Exceptional Conditions), and expands supply chain into `A03:2025`. Do not reuse 2021 numbering.

## 5. Terms → JSON fields

| Ontology term | Task result field | Report field |
|---|---|---|
| `srr:EndpointAssessment` | `scope.assessments[]` | `review.endpoints[]` |
| `srr:reviewStatus` | `review_status` | `review_status` |
| `srr:authorizationStatus` | `authorization.<dimension>.status` | `coverage.authorization.by_endpoint` |
| `srr:coverageStatus` | `owasp_api.<id>` / `owasp_web.<id>` | `coverage.api.categories.<id>` |
| `srr:Finding` | `findings[]` | `findings[]` (assigned `SR-xxx` after merge/dedup) |
| `srr:Evidence` | `findings[].evidence[]` | `findings[].evidence[]` |
| `srr:Recommendation` | `findings[].recommendation` | same |
| `srr:protectionEvidence` | `authorization.<dimension>.evidence[]` | `authorization_evidence[].dimensions.<dimension>.evidence[]` |

## 6. References and evolution

- When changing the OWASP catalog or controlled statuses, update in sync: `review-ontology.ttl`, `review-shapes.ttl`, `ontology/schemas/task-result.schema.json`, `scripts/security_review/constants.py` and the tests.
- `doctor` checks that the ontology TTL parses, the Schemas load, and the category sets in the Schemas match `owasp-catalog.yaml`.

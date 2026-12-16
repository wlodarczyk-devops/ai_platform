# Learning progress

Migrated to `ai_platform` on 2026-12-13. Earlier entries record the original
`vllm_eks` paths and measurements; see [migration details](MIGRATION.md).
Current tracking: [W01 #1](https://github.com/wlodarczyk-devops/ai_platform/issues/1)
and [W02 #2](https://github.com/wlodarczyk-devops/ai_platform/issues/2).

## W01 — Professional Python

- Status: partial — implementation checks pass; understanding gate pending.
- Date: 2026-12-10.
- Hours spent: not recorded.
- Learning approach: Codex implements step by step; learner focuses on behavior,
  architecture and usage, as explicitly requested.
- Sources/version details: see [W01 evidence](W01.md); learner reading unknown.
- What learner can explain unaided: not yet demonstrated.
- Files changed: `platform/api/src/ai_platform_api/domain.py`,
  `platform/api/src/ai_platform_api/validation.py`,
  `platform/api/tests/test_domain.py`, `platform/api/.gitignore`, `GLOSSARY.md`,
  and these learning records. Existing learner-authored package metadata retained.
- Commands/results after simplification: pytest 52 passed in 0.08s; mypy clean for 3 source files;
  pip check clean; installed package import/policy/JSON smoke check passed outside
  the repository. Exact commands and environment are in W01.md.
- Evidence: [W01 review and walkthrough](W01.md); no PR created.
- GPU usage / paid infrastructure actions: none.
- Acceptance: automated criteria passed; unaided explanation pending.
- Known limitations: no fresh installation/wheel check, no transitive dependency
  lock, source-only type checking, no external data access or infrastructure
  integration; policy is a trusted local configuration fixture.
- Review feedback: negative GPU validation is correct; policy validation is a
  separate operation. Missing GPU now defaults to zero. Discriminated specs reject
  unknown types, and client-supplied permissions are rejected as extra fields.
- Simplification: Workload owns discriminated parsing; removed the standalone
  parsing adapter, replaced dense URI policy expressions with an explicit loop,
  and removed dynamic test fixture lookup. Behavior preserved by the same 52 cases.
- Next action: learner traces example validation and explains Protocol vs concrete
  class and context manager. Remain at the W01 gate.
- 2026-12-11: added purpose-focused code/configuration comments and a chat walkthrough.
  Comment-only verification: pytest 52 passed in 0.09s; mypy clean for 3 source
  files. Understanding gate remains pending.

- GitHub publication review (2026-12-13): linked W01 to #25; isolated W01
  checkout passed 52 tests in 0.05s and mypy for 3 source files. Understanding
  gate remains pending. Weekly issue index added; roadmap HTML kept local.

## W02 — Async Python and concurrency

- Status: partial — bounded I/O/retry checks pass; timeout/cancellation and understanding gate pending.
- Date: 2026-12-11.
- Hours spent: not recorded.
- Learning approach: learner requested Codex review and implement simply. Code
  implemented; learner still predicts each timeout/cancellation test before running.
- Prior gate: W01 understanding remains pending; W02 explicitly requested.
- Evidence: [W02 lab and acceptance record](W02.md).
- Files changed: package metadata, new poller, HTTP adapter, concurrency tests,
  timing example and learning records. Exact paths in W02.md.
- Commands/results from `platform/api`: selective pytest 70 passed, 4 deselected
  in 0.11s; mypy clean for 5 source files; pip check clean. Python 3.15.2;
  HTTPX 0.28.1 installed with approved network access after sandbox DNS failure.
- Timing: 12 simulated 50 ms calls; limit/peak 1 -> 0.6150s,
  limit/peak 4 -> 0.1540s. Synthetic I/O only.
- Acceptance: active-call limits and attempt-budget retries pass. Four timeout/
  cancellation tests are written but unrun pending learner predictions.
  Total retry deadline and unaided understanding remain unverified.
- GPU usage / paid infrastructure actions: none.
- Known limitation: finite batch creates one task per ID; active I/O is bounded,
  backlog memory is not. No live Kubernetes integration or thread executor.
- Next action: predict the slow/queued-call timeout test, then run it individually;
  continue prediction/run sequence and stop at the W02 acceptance gate.
- Simplification review: made retry flow explicit, replaced `partial` with named
  async functions, and reduced the timing example to its measurement purpose.
  Recheck: 70 passed, 4 deselected in 0.12s; mypy clean for 5 source files.
  Updated timing: limit 1 -> 0.6136s; limit 4 -> 0.1546s. Timeout/cancellation
  tests remain unrun pending predictions; understanding gate remains pending.
- GitHub publication review (2026-12-13): linked W02 to #26, dependent on W01.
  Isolated checkout: 70 passed, 4 deselected in 0.09s; mypy clean for 5 files;
  timing 0.6139s (limit 1), 0.1526s (limit 4). Acceptance remains partial.

## Repository split — 2026-12-13

- Application and learning work now live in private `wlodarczyk-devops/ai_platform`.
- Current layout: root `src/`, `tests/`, `examples/`, `pyproject.toml` and `docs/learning/`.
- All 28 weekly issues recreated as #1–#28; W01/W02 remain partial.
- Fresh editable installation succeeded; 70 tests passed, 4 deselected in 0.63s;
  mypy clean for 5 source files; pip check clean.
- Timing: twelve simulated 50 ms calls, limit 1 -> 0.6143s, limit 4 -> 0.1543s.
- Source/tests match the original package; no Terraform or AWS state imported.
- See [migration evidence](MIGRATION.md). Timeout/cancellation predictions and
  unaided explanations remain pending. W03 is not started.
- Split completion: private main pushed; old weekly issues/learning branches
  removed; infrastructure restored by `vllm_eks` commit `b4a582d`. Infrastructure
  issues/PRs preserved; merged PR history retained. Installed-package smoke check
  passed from outside the repository after removing the old package location.

## W03 — API/Kubernetes retained, database connection simplified

- Status: partial — local checks pass; live verification/understanding pending.
- Date: 2026-12-13.
- Tracking: [#3](https://github.com/wlodarczyk-devops/ai_platform/issues/3).
- Corrected scope: simplify only connection setup; restore API, Kubernetes adapter,
  idempotent submission, cancellation and recovery. Schema is preconfigured by
  another team; no migrations or runtime DDL. No live RDS/cluster connections.
- Fixed exact Pylance tuple/dict mismatch with Connection[DictRow].connect.
  Pyright 1.1.414 reproduced two errors before; zero errors afterward.
- Database connection reads three environment variables; table mappings are
  separate. Direct psycopg example and SQLAlchemy API use appropriate row formats.
- Checks: 130 passed, 4 deselected, 1 warning in 0.86s; mypy clean for 13 files;
  pip check clean; OpenAPI regenerated. SQLite API fixtures and mocked SDK/driver.
- Evidence: [W03](W03.md); guides: [service](../W03.md), [database](../database.md).
- Next: explain API flow and retry/recovery, then acceptance review. W02 prediction
  gates remain pending. No W04 work started or code pushed.
- 2026-12-14: fixed lifespan AsyncGenerator annotation; Pyright deprecation check
  changed from one warning to none. Selective suite: 130 passed, 4 deselected in
  0.98s (one separate TestClient warning); mypy clean for 13 files. Added operating
  commands, import/execution walkthrough and W04 analysis. No W04 implementation
  or live infrastructure execution.

- 2026-12-14 simplification: standard module-level FastAPI app and fastapi run CLI.
  Removed fake execution, backend selector, generic adapter Protocol and runtime
  factory. Service always builds configured PostgreSQL/Kubernetes clients. Plain
  policy variables replace JSON config; .env loads on startup.
- Latest verification: 132 passed, 4 deselected in 0.87s; mypy clean for 11 source
  files; targeted Pyright 0 errors/warnings; pip check clean; CLI dispatch tested
  with launch intercepted. Tests mock external calls; no live stack verification.

- 2026-12-14 quality pass (branch `claude/improv`): added `config.py` (one frozen
  Settings read from `.env`/environment; all missing names reported together;
  password hidden from repr). `database.py` now only builds the engine. Moved the
  raw psycopg lesson to `examples/database_walkthrough.py` and the W02 poller/HTTP
  adapter/timing/tests to `labs/w02_async/`. Kubernetes calls share one timeout +
  error translation path whose messages include the HTTP status. Service and API
  log state changes and failures; database errors are logged server-side. Log reads
  no longer take a row lock. ORM `spec` binds as JSONB on PostgreSQL; added
  `schema.sql` and a (tenant, created_at, id) index. Deep library/import comments
  added to every source file. W01 domain/policy logic unchanged.
- Verification: 136 passed, 4 deselected; mypy clean for 15 files (src, examples,
  labs). Timing: limit 1 -> 0.6125s, limit 4 -> 0.1537s. OpenAPI re-exported
  (descriptions only). No live PostgreSQL/Kubernetes run; W02 gated tests unrun.

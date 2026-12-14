# W03 review and proposed W04 plan

Reviewed 2026-12-14. This is analysis/proposal only; W04 is not implemented.

## W03 against the original roadmap and explicit overrides

| Requirement | Current result |
| --- | --- |
| FastAPI create/list/detail/cancel/log endpoints | Implemented; API tests mock Kubernetes calls |
| 202 + ID after persisted intent | Implemented/tested; external call follows SQL commit |
| Same tenant/key/payload returns same ID; changed valid payload -> 409 | Implemented/tested; depends on the existing SQL uniqueness constraint |
| Invalid specs -> 422; training dataset policy checked | Implemented/tested |
| Pagination/log limits and OpenAPI | Implemented/tested/exported |
| Safe cancellation and duplicate-safe Kubernetes naming | Implemented/mocked, with owner/digest/UID checks |
| Restart persistence | Tested with temporary file-backed SQLite, not actual PostgreSQL/RDS |
| PostgreSQL schema/migrations | Schema assumed to be provided externally; runtime maps it. Migration implementation excluded by learner |
| kind/live Kubernetes | Explicitly excluded; SDK code and mock tests only |
| Envoy Gateway, TLS/JWT ingress and authentication | Explicitly excluded |
| Live PostgreSQL compatibility/concurrency/locking | Unverified |
| Unaided explanation of idempotency and recovery | Pending learner demonstration |

Revised code scope is implemented. Full original W03 acceptance is not established.
The current Kubernetes workloads are CPU smoke containers, not real training or inference.
No database/cluster claim should be inferred from successful app startup or docs.

## What the current server does not do continuously

Uvicorn continuously accepts HTTP requests. It does not continuously reconcile
workloads. Background tasks are tied to the API process, and worker.py is a
bounded one-shot pass. Active state is refreshed on detail requests; list is a
stored snapshot. The current recovery query selects pending submission/cancel
intent, not every active workload.

The application always uses the configured Kubernetes cluster and PostgreSQL.
External objects survive the HTTP process. Tests mock external calls; there is no
simulated application backend or backend selector.

## Proposed implementation order for W04

1. Write `docs/adr/0001-control-plane.md`: PostgreSQL owns desired intent; execution
   backend owns observed execution; a controller owns observing/updating status.
   Decide how the API stops performing backend state updates itself. Keep one
   concrete Kubernetes execution path; use mocks only at test boundaries.
2. Add a separate, continuously running reconciler with graceful stop, bounded
   work per pass, backoff and fairness/pagination. Handle pending intent and active
   states, not only ACCEPTED rows. Reuse deterministic names and safe cancellation.
3. Keep a deliberate concurrency control mechanism: existing PostgreSQL row locks
   are a starting point. Verify simultaneous processing against a real test
   PostgreSQL database when explicitly available. Async conversion alone does not
   fix transaction ownership or long lock durations.
4. Add controlled failure drills: kill between create and status commit; restart
   converges to one logical resource; cancellation intent survives; API restart
   preserves SQL data. Use a test backend whose external state survives the
   controller process, and clearly distinguish simulation from Kubernetes proof.
5. Add health/readiness endpoints and structured logs with correlation/workload IDs.
   Liveness checks process health; readiness must include required SQL access.
   Keep sensitive connection/payload data out of logs.
6. Add Ruff and CI gates for lint/format/mypy/tests, including database integration
   where configured. Do not silently run the four W02 cases before predictions.
7. Write a phase-1 demo/runbook: submit, poll, view logs, cancel and demonstrate
   failure recovery through HTTP. Record observed results and unresolved limits.

## W04 acceptance and scope

The roadmap requires restart convergence without duplicates, persistent API state,
submit/cancel without kubectl, CI green and no production-readiness claim. Some
foundation is already present; the continuous controller, observability/health,
CI and crash/restart drills are still missing.

Native async clients are not an explicit W04 requirement. Keep synchronous I/O
with bounded workers unless measurements justify an async refactor. Do not
reintroduce Terraform, schema provisioning, live clusters or gateway/authentication
work merely because the unmodified roadmap mentions them. Existing exclusions
remain until the learner changes them.

Before starting W04 implementation, finish the W03 explanation/acceptance review
and explicitly record any still-deferred PostgreSQL/cluster validation.

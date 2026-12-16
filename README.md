# AI Platform

A learning and engineering project for a self-service AI/ML workload platform.
The platform is intended to let authorized users submit training runs, deploy
inference applications, follow workload status, and retrieve versioned artifacts.

## Current state

This repository contains the W01/W02 labs and the W03 management service:

- Typed inference/training specifications, workload identity and state, dataset
  references, and pure checks against trusted platform policy.
- W02 async labs (bounded poller, HTTPX retry adapter, timing example) in
  `labs/w02_async/`, outside the application package.
- A FastAPI management API with persistent idempotency, cancellation and recovery,
  backed by PostgreSQL (SQLAlchemy) and Kubernetes. The application always uses
  the configured PostgreSQL and Kubernetes stack; tests mock external calls. See
  the [W03 guide](docs/W03.md). A raw-psycopg SQL lesson lives in `examples/`.

W01 and W02 are **partial**: code checks pass, but the unaided explanations remain
pending. Four W02 timeout/cancellation tests are deliberately unrun until the
learner predicts their outcomes. See [progress](docs/learning/progress.md) for
commands, observations, and limitations.

For W03, assume another team provides the PostgreSQL database and table. Connection
details come from local environment variables. API behavior is tested with a
file-backed SQLite fixture and mocked Kubernetes calls. No live RDS or cluster connection has been verified.
`schema.sql` holds the table DDL to apply once; there are no migrations, authentication or gateway.
W03 remains partial pending live verification and an understanding review. This is not a
production-ready platform.

## Repository structure

```text
src/ai_platform_api/     The application: config, domain, policy, SQL, Kubernetes, service, API
tests/                  Application tests (SQLite fixture, mocked Kubernetes)
examples/               Raw psycopg SQL lesson and the OpenAPI export script
labs/w02_async/         W02 async labs and their tests (not used by the application)
schema.sql              PostgreSQL DDL for the workloads table
docs/learning/          Weekly issues, evidence, and progress
pyproject.toml          Package metadata, dependencies, and tool configuration
GLOSSARY.md             Shared workload language
AGENTS.md               Instructions for coding agents
```

## Local development

Configure `.env` from `.env.example`, then start the application:

```bash
.venv/bin/fastapi run --host 127.0.0.1 --port 8000
```

`.env` loads automatically. The configured database/schema, Kubernetes context,
namespace and image are used directly. There is no simulated execution mode.
FastAPI CLI uses Uvicorn internally; no separate server setup is required.

For the long-running API and HTTP examples, use [run_local.md](docs/run_local.md).
The [application walkthrough](docs/application_walkthrough.md) explains startup,
imports and request flow; the [W03/W04 review](docs/W04-plan.md) records next steps.

Use Python 3.15 or later. The W01/W02 labs and tests need no live cluster or GPU. Running the application
requires the configured PostgreSQL and Kubernetes credentials.

```bash
python3.15 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -q -k 'not timeout and not cancellation'
.venv/bin/python -m mypy
.venv/bin/python labs/w02_async/poll_timing.py
```

Before running the four excluded cases, follow the
[W02 prediction/run sequence](docs/learning/W02.md). Run each case only after its
prediction; then run the full suite. Recorded timing measurements use simulated
I/O and do not measure Kubernetes or GPU performance.

For W03 configuration, the assumed existing table and a chronological explanation
of every database operation, follow the [database walkthrough](docs/database.md). The example
runs only when invoked explicitly and deletes only its own demonstration row.

## Intended architecture

```text
SDK / CLI / model clients
└── Envoy Gateway: authentication, TLS, routing, request limits
    ├── Management → FastAPI + PostgreSQL + reconciler
    │   ├── Training → Flyte → RayJob → Kueue → Ray Train workers
    │   └── Deploy and observe inference applications
    └── Inference → llm-d + vLLM, or composed encoder + classifier serving

S3: versioned datasets, checkpoints, model artifacts, committed batch results
MLflow: experiment tracking, model registry, promotion and rollback
Prometheus / Grafana / DCGM: service and GPU measurements
Glue / Athena: analytics over committed prediction results
```

This is the target architecture, not the current implementation. Later weeks add
workload persistence and recovery, distributed training, admission and GPU
scheduling, workflows, tenant isolation, and an integrated MLOps demo.

AWS/EKS infrastructure remains in
[`vllm_eks`](https://github.com/wlodarczyk-devops/vllm_eks). This repository owns the
application code, adapters, and learning evidence; it does not duplicate those
Terraform stacks or their deployment state.

## Learning plan

All 28 weeks are tracked in the [weekly issue index](docs/learning/README.md).
Each issue defines scope, deliverables, and acceptance criteria. A week is verified
only after the criteria are demonstrated and its core concepts can be explained
unaided. The local `LEARNING_ROADMAP.html` is ignored; the issues are the published
plan. Historical W01/W02 evidence predates this repository; see
[the migration record](docs/learning/MIGRATION.md) for path and issue mapping.

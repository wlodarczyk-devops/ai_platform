# AI Platform

A learning and engineering project for a self-service AI/ML workload platform.
The platform is intended to let authorized users submit training runs, deploy
inference applications, follow workload status, and retrieve versioned artifacts.

## Current state

This repository contains the W01 and W02 local Python implementation:

- Typed inference/training specifications, workload identity and state, dataset
  references, and pure checks against trusted platform policy.
- An async workload poller with a concurrency limit and per-workload deadline.
- An HTTPX status adapter with bounded retries and backoff/jitter for transient
  failures, plus simulated-response tests and an I/O timing example.

W01 and W02 are **partial**: code checks pass, but the unaided explanations remain
pending. Four W02 timeout/cancellation tests are deliberately unrun until the
learner predicts their outcomes. See [progress](docs/learning/progress.md) for
commands, observations, and limitations.

There is no FastAPI server, database, reconciler, SDK/CLI, or live Kubernetes
adapter yet. W03 is the next implementation milestone after the remaining
learning checks. This is not a production-ready platform.

## Repository structure

```text
src/ai_platform_api/     Workload models, trusted policy checks, async adapters
tests/                  Domain and concurrency tests
examples/               Local experiments
docs/learning/          Weekly issues, evidence, and progress
pyproject.toml          Package metadata, dependencies, and tool configuration
GLOSSARY.md             Shared workload language
AGENTS.md               Instructions for coding agents
```

## Local development

Use Python 3.15 or later. These labs need no AWS credentials, cluster, or GPU.

```bash
python3.15 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -q -k 'not timeout and not cancellation'
.venv/bin/python -m mypy
.venv/bin/python examples/poll_timing.py
```

Before running the four excluded cases, follow the
[W02 prediction/run sequence](docs/learning/W02.md). Run each case only after its
prediction; then run the full suite. Recorded timing measurements use simulated
I/O and do not measure Kubernetes or GPU performance.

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

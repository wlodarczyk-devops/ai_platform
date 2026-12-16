# Run the application

The application uses PostgreSQL and Kubernetes directly. Both are assumed to be
configured by your team. There is one runtime path and no simulated execution mode.

## Configure once

```bash
cd /Users/koxu/Desktop/Learning/ML_path/ai_platform
.venv/bin/python -m pip install -e ".[dev]"
cp -n .env.example .env
```

Edit `.env` with the provided database endpoint, credentials, kubeconfig path,
context and container image. Also set the readable policy values: ALLOWED_MODELS,
WORKLOAD_NAMESPACE, DATASET_BUCKET and DATASET_PREFIX. `.env.example` lists every
setting. Existing exported environment values take precedence over `.env`.

The app loads `.env` automatically at startup. Remove the obsolete WORKLOAD_BACKEND
and WORKLOAD_POLICY_JSON settings from older local files; they are no longer used.
No database/table/namespace provisioning runs at startup. If the table does not
exist yet, apply the DDL once (safe to re-run; it never alters an existing table):

```bash
set -a; . ./.env; set +a
psql "$DATABASE_URL" -U "$DATABASE_USER" -f schema.sql
```

Otherwise confirm the preconfigured database matches [the table contract](W03.md).
If a setting is missing, startup stops with one error listing every missing name.

## Start the server

From the repository root:

```bash
.venv/bin/fastapi run --host 127.0.0.1 --port 8000
```

Leave the terminal open. Ctrl+C stops it. The entry point is configured in
pyproject.toml, so no module string or factory flag is needed. FastAPI CLI uses
Uvicorn internally; Uvicorn log messages are expected. The server stays running
and accepts requests until stopped. For code reload during development, use
`fastapi dev --host 127.0.0.1 --port 8000` instead.

Open http://127.0.0.1:8000/docs for interactive requests, or send them from a second
terminal. Startup/docs success does not verify database/cluster connectivity;
SQL and SDK operations connect when needed.

## Send requests

```bash
curl -i 'http://127.0.0.1:8000/v1/workloads?limit=1'
```

Create a workload matching the configured policy:

```bash
curl -i -X POST 'http://127.0.0.1:8000/v1/workloads'   -H 'Content-Type: application/json'   -H 'Idempotency-Key: demo-001'   -d '{"type":"inference","name":"demo","namespace":"ml","model":"demo-model"}'
```

This returns 202 after committing intent and schedules Kubernetes submission.
With a real configured stack, this creates a real CPU Deployment (training specs
create Jobs). The current W03 containers run smoke commands, not model serving or
training. Namespace, image and access must already be provided.

Copy the returned ID, then:

```bash
WORKLOAD_ID='paste-the-returned-id-here'
curl -i "http://127.0.0.1:8000/v1/workloads/$WORKLOAD_ID"
curl -i "http://127.0.0.1:8000/v1/workloads/$WORKLOAD_ID/logs?limit=20&offset=0"
curl -i -X DELETE "http://127.0.0.1:8000/v1/workloads/$WORKLOAD_ID"
curl -i "http://127.0.0.1:8000/v1/workloads/$WORKLOAD_ID"
```

DELETE records cancellation intent and schedules deletion of the owned Kubernetes
resource. It preserves the SQL record. Repeating POST with the same key/body returns
the same ID; changing a valid payload while reusing the key returns 409.

## Recovery and verification

If pending submission/cancellation needs another attempt:

```bash
.venv/bin/python -m ai_platform_api.worker
```

This uses the same real stack configuration, processes up to 100 pending intents
once and exits. Continuous reconciliation is still W04 work.

```bash
.venv/bin/python -m pytest -q -k 'not timeout and not cancellation'
.venv/bin/python -m mypy
```

Only tests mock external calls and use temporary local SQL fixtures. Those are
not application modes. No live RDS or Kubernetes operations were run during this
change. The four W02 cases remain excluded pending learner predictions.

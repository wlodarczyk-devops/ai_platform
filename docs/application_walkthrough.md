# Application walkthrough

## 1. Start FastAPI

`fastapi run` reads [tool.fastapi].entrypoint in pyproject.toml and imports
`ai_platform_api.api:app`. The module has a normal app = FastAPI(...) object and
module-level routes. There is no nested app factory or selectable backend.

FastAPI is the application framework. The CLI starts Uvicorn internally to listen
for HTTP and run the ASGI application. Using the CLI simplifies the command; it
does not replace the underlying HTTP server.

## 2. Build the real dependencies

FastAPI enters lifespan, which configures logging and calls WorkloadService.from_env.
That calls `config.Settings.from_env()`, which loads `.env`, checks every required
variable at once and returns one frozen Settings object. From it the service builds
trusted policy, the SQLAlchemy engine, and the configured Kubernetes client. The service is
stored on app.state. There are no calls to a simulated implementation.

Creating the SQL engine does not create tables or issue SQL. The database and
table must already exist (`schema.sql` is the DDL). Kubeconfig is loaded from the explicit path/context;
actual SDK operations contact the selected cluster when invoked.

## 3. Handle a request

FastAPI selects a module-level endpoint. Pydantic parses the workload using its
type discriminator. Header and Query annotations validate the idempotency key and
pagination. Depends(get_service) retrieves the process's service from app.state.
The handler calls the service, which applies trusted model/namespace/GPU/dataset
policy separately from input-shape validation.

## 4. Persist before execution

The service opens a per-operation session and inserts ACCEPTED intent. It commits
before scheduling execution. Unique tenant/key conflicts return the same ID for
the same normalized spec, or 409 for a different valid spec. No SQLAlchemy session
is shared across request threads.

The API returns 202 and schedules service.process as a background task. The task
locks the SQL row and calls the Kubernetes SDK. Existing-object conflicts require
matching workload identity and spec digest; retries do not adopt unrelated objects.
Observed state is written back. An interrupted update can be retried using the
same logical ID/name.

## 5. Read, cancel, or recover

List returns ordered stored snapshots. Detail refreshes active Kubernetes state.
Logs read a bounded tail. DELETE saves cancellation intent before requesting
foreground deletion with a UID precondition; CANCELLED is recorded after absence.

worker.py can process up to 100 pending intents once. It uses the same real stack
and closes its clients afterward. A continuous reconciler belongs to W04.

## 6. Shutdown

The lifespan's finally block closes the Kubernetes API client and disposes the
SQL pool. PostgreSQL records and Kubernetes objects remain independent of the
HTTP process. Native async conversion is optional; the current synchronous
handlers and background tasks run in FastAPI/Starlette's thread pool.

## Why the main imports are present

| Import | Use |
| --- | --- |
| AsyncGenerator / asynccontextmanager | Types and wraps startup/shutdown around yield |
| FastAPI / Request / Depends | Builds routes and retrieves the shared service |
| Annotated / Body / Header / Query | Combines types with validation/injection metadata |
| UUID / Pydantic models | Parses IDs and validates/serializes workload data |
| BackgroundTasks | Runs submission after the response, within the API process |
| JSONResponse / application error classes | Maps failures to HTTP responses |
| load_dotenv / os / dataclass (config.py) | Loads local configuration once into a frozen Settings object |
| logging | Server-side record of state changes and backend/database failures |
| SQLAlchemy Engine / Session / mappings | Manages pooled connections, transactions and existing rows |
| psycopg Connection / DictRow / Jsonb | Direct SQL lesson in `examples/` only, with explicit row and JSON conversion |
| Kubernetes SDK client / config | Builds typed requests and uses the configured cluster |
| hashlib / json | Computes deterministic spec digests for ownership checks |

Each source file's docstring and import comments explain these libraries in more
depth. There is one production execution path: FastAPI -> service -> PostgreSQL and
Kubernetes. Test mocks are confined to tests; they are not application adapters.
Run commands: [run_local.md](run_local.md). Schema/API contract: [W03.md](W03.md).

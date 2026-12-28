"""HTTP interface: translate HTTP requests into WorkloadService calls and back.

How a request travels through FastAPI
-------------------------------------
``fastapi run`` reads ``[tool.fastapi] entrypoint`` from pyproject.toml, imports
this module and hands ``app`` to **Uvicorn**, the ASGI server. Uvicorn accepts TCP
connections and parses HTTP. FastAPI, built on **Starlette**, then:

1. matches the method + path to one of the route functions below;
2. builds each parameter from the request: path ``{workload_id}`` -> UUID, query
   string -> ``Query``, headers -> ``Header``, JSON body -> Pydantic model;
3. resolves ``Depends(...)`` dependencies (here: the shared service);
4. on any validation failure, answers **422** with details, without calling us;
5. calls the route function. Ours are plain ``def`` (not ``async def``), so
   Starlette runs them on a worker thread (AnyIO's pool, 40 threads by default).
   That matters: SQLAlchemy and the Kubernetes client block while waiting on the
   network, and a blocking call inside ``async def`` would freeze every request;
6. serialises the return value through ``response_model`` into JSON;
7. runs any ``BackgroundTasks`` **after** the response is sent, in the same process.

Exceptions raised by the service are mapped to status codes by the
``@app.exception_handler`` functions; the service itself knows nothing about HTTP.
"""

# logging: record server-side details of failures that clients only see summarised.
import logging

# AsyncGenerator types the lifespan function. asynccontextmanager turns that
# generator into an async context manager: code before `yield` runs at startup,
# code after it at shutdown.
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

# Annotated[T, metadata] attaches FastAPI instructions (where a value comes from,
# its limits) to a normal type. cast() only informs mypy; it does nothing at runtime.
from typing import Annotated, cast
from uuid import UUID

# FastAPI        - the application object; routes are registered on it.
# BackgroundTasks- work to run after the response has been sent.
# Body/Header/Query - where a parameter comes from, plus validation limits.
# Depends        - dependency injection: "call this function, pass me its result".
# Request        - the raw request, used to reach app.state.
from fastapi import BackgroundTasks, Body, Depends, FastAPI, Header, Query, Request

# Build a JSON response directly inside the exception handlers.
from fastapi.responses import JSONResponse

# Response schemas for the paginated endpoints.
from pydantic import BaseModel

# Base class of every SQLAlchemy error (connection refused, missing table...).
from sqlalchemy.exc import SQLAlchemyError

from ai_platform_api.config import configure_logging
from ai_platform_api.domain import InferenceSpec, TrainingSpec
from ai_platform_api.kubernetes_adapter import KubernetesError
from ai_platform_api.service import Conflict, InvalidSpec, NotFound, WorkloadService, WorkloadView

logger = logging.getLogger(__name__)


class WorkloadPage(BaseModel):
    items: list[WorkloadView]
    next_offset: int | None  # Pass as ?offset= for the next page; None on the last page.


class LogPage(BaseModel):
    lines: list[str]
    next_offset: int | None


# ---------------------------------------------------------------- app lifetime

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Build one WorkloadService at startup; close it at shutdown.

    One service per process means one database pool and one Kubernetes client,
    shared by all requests. Missing settings raise ConfigError here, so the
    server refuses to start rather than failing on the first request.
    """
    configure_logging()
    service = WorkloadService.from_env()
    # app.state is Starlette's place for per-application objects.
    app.state.service = service
    try:
        yield  # The server handles requests while suspended here.
    finally:
        service.close()


app = FastAPI(
    title="AI Platform workload API",
    version="0.1.0",
    lifespan=lifespan,
    # Documented for every route in the generated OpenAPI schema.
    responses={503: {"description": "Database or execution backend unavailable"}},
)


def get_service(request: Request) -> WorkloadService:
    """Dependency: return the service created by lifespan."""
    return cast(WorkloadService, request.app.state.service)


# A reusable parameter type. Writing `service: Service` in a route tells FastAPI
# to call get_service(request) and pass the result in.
Service = Annotated[WorkloadService, Depends(get_service)]


# ---------------------------------------------------------- error -> HTTP status
# Starlette picks the handler by walking the exception's class hierarchy, so
# subclasses (e.g. ObjectMissing -> KubernetesError) use their parent's handler.

@app.exception_handler(NotFound)
async def not_found(request: Request, error: NotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(error)})


@app.exception_handler(Conflict)
async def conflict(request: Request, error: Conflict) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(error)})


@app.exception_handler(InvalidSpec)
async def invalid_spec(request: Request, error: InvalidSpec) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(error)})


@app.exception_handler(KubernetesError)
async def kubernetes_unavailable(request: Request, error: KubernetesError) -> JSONResponse:
    logger.warning("%s %s: %s", request.method, request.url.path, error)
    return JSONResponse(status_code=503, content={"detail": str(error)})


@app.exception_handler(SQLAlchemyError)
async def database_unavailable(request: Request, error: SQLAlchemyError) -> JSONResponse:
    # The client gets a generic message: database errors can contain host names
    # or SQL. The full traceback goes to the server log for the operator instead.
    # (hide_parameters=True in database.py keeps bound values out of it.)
    logger.error("%s %s: database error", request.method, request.url.path, exc_info=error)
    return JSONResponse(status_code=503, content={"detail": "Workload database unavailable"})


# ----------------------------------------------------------------------- routes

@app.post("/v1/workloads", status_code=202, response_model=WorkloadView,
          responses={409: {"description": "Idempotency key reused with a different payload"},
                     422: {"description": "Invalid workload input or policy denial"}})
def create_workload(
    # Body(discriminator="type"): read the JSON "type" field and validate against
    # only InferenceSpec or TrainingSpec. Also documented in OpenAPI.
    spec: Annotated[InferenceSpec | TrainingSpec, Body(discriminator="type")],
    # The client picks a key per logical request and reuses it on retries, so a
    # retried POST (e.g. after a network timeout) never creates a second workload.
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
    tasks: BackgroundTasks,
    service: Service,
) -> WorkloadView:
    """Store intent, answer 202 Accepted immediately, then submit to Kubernetes."""
    workload = service.create(spec, key)
    # Runs after the response is sent. Not durable: if the process stops first,
    # the row stays ACCEPTED and `python -m ai_platform_api.worker` picks it up.
    tasks.add_task(service.process, workload.id)
    return workload


@app.get("/v1/workloads", response_model=WorkloadPage)
def list_workloads(service: Service, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                   offset: Annotated[int, Query(ge=0)] = 0) -> WorkloadPage:
    # Ask for one extra row: if it exists, there is a next page.
    rows = service.list_workloads(limit + 1, offset)
    return WorkloadPage(items=rows[:limit], next_offset=offset + limit if len(rows) > limit else None)


@app.get("/v1/workloads/{workload_id}", response_model=WorkloadView,
         responses={404: {"description": "Workload not found"}})
def get_workload(workload_id: UUID, service: Service) -> WorkloadView:
    return service.get(workload_id)


@app.delete("/v1/workloads/{workload_id}", status_code=202, response_model=WorkloadView,
            responses={404: {"description": "Workload not found"}})
def cancel_workload(workload_id: UUID, tasks: BackgroundTasks, service: Service) -> WorkloadView:
    """Store cancellation intent, answer 202, then delete from Kubernetes."""
    workload = service.request_cancel(workload_id)
    tasks.add_task(service.process, workload.id)
    return workload


@app.get("/v1/workloads/{workload_id}/logs", response_model=LogPage,
         responses={404: {"description": "Workload not found"}})
def get_logs(workload_id: UUID, service: Service,
             limit: Annotated[int, Query(ge=1, le=100)] = 20,
             offset: Annotated[int, Query(ge=0, le=1000)] = 0) -> LogPage:
    # Paging is over a fresh tail read each time, not a durable log cursor.
    lines = service.logs(workload_id)
    end = offset + limit
    return LogPage(lines=lines[offset:end], next_offset=end if len(lines) > end else None)

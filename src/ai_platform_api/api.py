"""Local management API. Sync handlers keep blocking SDK/SQL work off the loop."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Annotated, cast
from uuid import UUID

from fastapi import BackgroundTasks, Body, Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from ai_platform_api.kubernetes_adapter import KubernetesError
from ai_platform_api.domain import InferenceSpec, TrainingSpec
from ai_platform_api.service import Conflict, InvalidSpec, NotFound, WorkloadService, WorkloadView


class WorkloadPage(BaseModel):
    items: list[WorkloadView]
    next_offset: int | None


class LogPage(BaseModel):
    lines: list[str]
    next_offset: int | None


def get_service(request: Request) -> WorkloadService:
    return cast(WorkloadService, request.app.state.service)


Service = Annotated[WorkloadService, Depends(get_service)]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    service = WorkloadService.from_env()
    app.state.service = service
    try:
        yield
    finally:
        service.close()


app = FastAPI(title="AI Platform workload API", version="0.1.0", lifespan=lifespan,
              responses={503: {"description": "Database or execution backend unavailable"}})


@app.exception_handler(NotFound)
async def missing(request: Request, error: NotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(error)})


@app.exception_handler(Conflict)
async def conflict(request: Request, error: Conflict) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(error)})


@app.exception_handler(InvalidSpec)
async def invalid(request: Request, error: InvalidSpec) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(error)})


@app.exception_handler(KubernetesError)
async def unavailable(request: Request, error: KubernetesError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(error)})


@app.exception_handler(SQLAlchemyError)
async def database_unavailable(request: Request, error: SQLAlchemyError) -> JSONResponse:
    # Database exceptions can include connection details; never return them.
    return JSONResponse(status_code=503, content={"detail": "Workload database unavailable"})


@app.post("/v1/workloads", status_code=202, response_model=WorkloadView,
          responses={409: {"description": "Idempotency key reused with a different payload"},
                     422: {"description": "Invalid workload input or policy denial"}})
def create_workload(
    spec: Annotated[InferenceSpec | TrainingSpec, Body(discriminator="type")],
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
    tasks: BackgroundTasks, service: Service,
) -> WorkloadView:
    workload = service.create(spec, key)
    tasks.add_task(service.process, workload.id)
    return workload


@app.get("/v1/workloads", response_model=WorkloadPage)
def list_workloads(service: Service, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                   offset: Annotated[int, Query(ge=0)] = 0) -> WorkloadPage:
    rows = service.list_workloads(limit + 1, offset)
    return WorkloadPage(items=rows[:limit], next_offset=offset + limit if len(rows) > limit else None)


@app.get("/v1/workloads/{workload_id}", response_model=WorkloadView,
         responses={404: {"description": "Workload not found"}})
def get_workload(workload_id: UUID, service: Service) -> WorkloadView:
    return service.get(workload_id)


@app.delete("/v1/workloads/{workload_id}", status_code=202, response_model=WorkloadView,
            responses={404: {"description": "Workload not found"}})
def cancel_workload(workload_id: UUID, tasks: BackgroundTasks, service: Service) -> WorkloadView:
    workload = service.request_cancel(workload_id)
    tasks.add_task(service.process, workload.id)
    return workload


@app.get("/v1/workloads/{workload_id}/logs", response_model=LogPage,
         responses={404: {"description": "Workload not found"}})
def get_logs(workload_id: UUID, service: Service,
             limit: Annotated[int, Query(ge=1, le=100)] = 20,
             offset: Annotated[int, Query(ge=0, le=1000)] = 0) -> LogPage:
    lines = service.logs(workload_id)
    end = offset + limit
    return LogPage(lines=lines[offset:end], next_offset=end if len(lines) > end else None)

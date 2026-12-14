"""Persist intent before external effects, using deterministic backend identity."""

import os
from uuid import UUID, uuid4

from dotenv import load_dotenv
from sqlalchemy import Engine, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ai_platform_api.database import create_database_engine
from ai_platform_api.kubernetes_adapter import KubernetesAdapter, KubernetesError, ObjectMissing
from ai_platform_api.models import WorkloadRow
from ai_platform_api.domain import Workload, WorkloadSpec, WorkloadState
from ai_platform_api.validation import WorkloadPolicy, validate_policy

TERMINAL = {WorkloadState.SUCCEEDED, WorkloadState.FAILED, WorkloadState.CANCELLED}


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class InvalidSpec(Exception):
    pass


class WorkloadView(Workload):
    cancel_requested: bool
    error: str | None


def view(row: WorkloadRow) -> WorkloadView:
    return WorkloadView.model_validate({
        "id": row.id, "spec": row.spec, "state": row.state,
        "cancel_requested": row.cancel_requested, "error": row.error,
    })


class WorkloadService:
    def __init__(self, engine: Engine, kubernetes: KubernetesAdapter,
                 policy: WorkloadPolicy, tenant: str = "local") -> None:
        if not tenant or len(tenant) > 128:
            raise ValueError("Local tenant must contain 1–128 characters")
        self.engine = engine
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.kubernetes = kubernetes
        self.policy = policy
        self.tenant = tenant  # Trusted local fixture, not authenticated identity.

    @classmethod
    def from_env(cls) -> "WorkloadService":
        load_dotenv(".env")
        policy = WorkloadPolicy(
            max_gpu=0,
            allowed_models=frozenset(model.strip() for model in os.environ["ALLOWED_MODELS"].split(",")),
            allowed_namespaces=frozenset({os.environ["WORKLOAD_NAMESPACE"]}),
            dataset_locations=((os.environ["DATASET_BUCKET"], os.environ["DATASET_PREFIX"]),),
        )
        engine = create_database_engine()
        kubernetes = KubernetesAdapter.from_env()
        return cls(engine, kubernetes, policy, os.getenv("LOCAL_TENANT", "local"))

    def _row(self, session: Session, workload_id: UUID) -> WorkloadRow:
        row = session.scalar(select(WorkloadRow).where(
            WorkloadRow.id == str(workload_id), WorkloadRow.tenant == self.tenant,
        ).with_for_update())
        if row is None:
            raise NotFound("Workload not found")
        return row

    def create(self, spec: WorkloadSpec, key: str) -> WorkloadView:
        try:
            validate_policy(spec, self.policy)
        except ValueError as error:
            raise InvalidSpec(str(error)) from error
        payload = spec.model_dump(mode="json")
        with self.sessions() as session:
            row = WorkloadRow(id=str(uuid4()), tenant=self.tenant, idempotency_key=key,
                              spec=payload, state=WorkloadState.ACCEPTED,
                              cancel_requested=False, error=None)
            session.add(row)
            try:
                session.commit()  # No backend operation can happen before this.
            except IntegrityError:
                session.rollback()
                existing = session.scalar(select(WorkloadRow).where(
                    WorkloadRow.tenant == self.tenant, WorkloadRow.idempotency_key == key,
                ))
                if existing is None:
                    raise
                if existing.spec != payload:
                    raise Conflict("Idempotency key was used with a different payload")
                row = existing
            return view(row)

    def _observe(self, row: WorkloadRow) -> None:
        try:
            row.state = self.kubernetes.state(view(row))
            row.error = None
        except ObjectMissing:
            row.state = WorkloadState.CANCELLED if row.cancel_requested else WorkloadState.FAILED
            row.error = None if row.cancel_requested else "Backend workload disappeared"
        except KubernetesError as error:
            row.error = str(error)[:256]

    def process(self, workload_id: UUID) -> None:
        # PostgreSQL serializes processing/cancellation of the same row. This
        # simple version holds the lock during a bounded backend call.
        with self.sessions.begin() as session:
            row = self._row(session, workload_id)
            if row.state in TERMINAL:
                return
            try:
                if row.cancel_requested:
                    self.kubernetes.cancel(view(row))
                elif row.state == WorkloadState.ACCEPTED:
                    self.kubernetes.ensure(view(row))
                self._observe(row)
            except KubernetesError as error:
                # Retain the accepted/cancel intent so a later pass can retry it.
                row.error = str(error)[:256]

    def get(self, workload_id: UUID) -> WorkloadView:
        with self.sessions.begin() as session:
            row = self._row(session, workload_id)
            if row.state != WorkloadState.ACCEPTED and row.state not in TERMINAL:
                self._observe(row)  # Reads backend state; never creates/deletes.
            return view(row)

    def list_workloads(self, limit: int, offset: int) -> list[WorkloadView]:
        with self.sessions() as session:
            rows = session.scalars(select(WorkloadRow).where(
                WorkloadRow.tenant == self.tenant,
            ).order_by(WorkloadRow.created_at, WorkloadRow.id).offset(offset).limit(limit))
            return [view(row) for row in rows]

    def request_cancel(self, workload_id: UUID) -> WorkloadView:
        with self.sessions.begin() as session:
            row = self._row(session, workload_id)
            if row.state not in TERMINAL:
                row.cancel_requested = True
            return view(row)

    def logs(self, workload_id: UUID) -> list[str]:
        with self.sessions() as session:
            workload = view(self._row(session, workload_id))
        if workload.state in (WorkloadState.ACCEPTED, WorkloadState.CANCELLED):
            return []
        return self.kubernetes.logs(workload)[-1000:]

    def recover(self) -> int:
        """One manual recovery pass; a continuously running controller is W04."""
        with self.sessions() as session:
            ids = session.scalars(select(WorkloadRow.id).where(
                WorkloadRow.tenant == self.tenant, WorkloadRow.state.not_in(TERMINAL),
                or_(WorkloadRow.state == WorkloadState.ACCEPTED, WorkloadRow.cancel_requested),
            ).order_by(WorkloadRow.created_at, WorkloadRow.id).limit(100)).all()
        for workload_id in ids:
            self.process(UUID(workload_id))
        return len(ids)

    def close(self) -> None:
        self.kubernetes.close()
        self.engine.dispose()

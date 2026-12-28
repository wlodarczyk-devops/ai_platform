"""The workload use cases: everything the platform *does*, independent of HTTP.

api.py (HTTP) and worker.py (command line) are thin entry points; both call this
class. A future queue consumer, CLI or continuous reconciler reuses the same rules.

The core rule: persist intent before any external effect
--------------------------------------------------------
1. create()          validate -> INSERT row (state ACCEPTED) -> COMMIT.
                     Nothing exists in Kubernetes yet. If the process dies right
                     after, the row survives and recover() finishes the work later.
2. process()         lock row -> create/delete in Kubernetes -> record observed
                     state -> COMMIT. Kubernetes names are deterministic, so running
                     process() twice for one row can never create two objects.
3. request_cancel()  only sets cancel_requested=True (intent). process() deletes the
                     object; the row becomes CANCELLED once Kubernetes reports it gone.

State flow as implemented
-------------------------
    ACCEPTED --ensure()--> QUEUED / STARTING / RUNNING / READY --observe--> SUCCEEDED / FAILED
        |                                   |
        +--------- cancel_requested --------+--> object deleted --> CANCELLED

Concurrency
-----------
``with_for_update()`` renders ``SELECT ... FOR UPDATE``. PostgreSQL then gives the
row to one transaction at a time: a background process() and a concurrent GET or
DELETE for the same workload queue up instead of interleaving. Known limitation:
the lock is held during the (5-second bounded) Kubernetes call. SQLite, used by
the tests, ignores FOR UPDATE, so tests do not prove the locking behaviour.

The two SQLAlchemy session patterns used below
----------------------------------------------
``with self.sessions() as session:``
    Read-only use. The session starts a transaction on first query; on exit it is
    closed, which rolls back anything uncommitted and returns the connection.
``with self.sessions.begin() as session:``
    Read-write use. COMMIT if the block finishes normally, ROLLBACK if an exception
    escapes, then close. One block = one atomic transaction.
"""

# logging.getLogger(__name__) gives this module the logger "ai_platform_api.service".
import logging

# UUID: type of workload IDs in the API. uuid4: generates new IDs.
from uuid import UUID, uuid4

# Self: return type for the alternative constructors from_settings()/from_env().
from typing import Self

# Engine: connection pool (database.py).  or_: SQL OR.  select: builds SELECT.
from sqlalchemy import Engine, or_, select

# The DBAPI driver's "unique constraint violated" error, wrapped by SQLAlchemy.
from sqlalchemy.exc import IntegrityError

# Session: one unit of work / transaction.
# sessionmaker: a factory that creates Sessions bound to our engine with fixed options.
from sqlalchemy.orm import Session, sessionmaker

from ai_platform_api.config import Settings
from ai_platform_api.database import create_database_engine
from ai_platform_api.domain import TERMINAL_STATES, Workload, WorkloadSpec, WorkloadState
from ai_platform_api.kubernetes_adapter import KubernetesAdapter, KubernetesError, ObjectMissing
from ai_platform_api.models import WorkloadRow
from ai_platform_api.validation import WorkloadPolicy, validate_policy

logger = logging.getLogger(__name__)

# workloads.error is VARCHAR(256); longer messages are truncated before saving.
ERROR_MAX_LENGTH = 256

# Maximum rows one recover() pass handles, so a backlog cannot run unbounded.
RECOVER_BATCH_SIZE = 100


# Application errors. api.py maps each one to an HTTP status code; the service
# itself knows nothing about HTTP.
class NotFound(Exception):
    """No workload with this ID exists for this tenant (HTTP 404)."""


class Conflict(Exception):
    """The idempotency key was already used with a different spec (HTTP 409)."""


class InvalidSpec(Exception):
    """The spec is well-formed but platform policy rejects it (HTTP 422)."""


class WorkloadView(Workload):
    """A workload with its cancellation flag and last backend error."""

    # (A Pydantic docstring becomes the public OpenAPI description, so internal
    # notes live in comments.) Subclassing Workload reuses its validation, so
    # every row read back from the database is re-validated on the way out.
    cancel_requested: bool
    error: str | None

    @classmethod
    def from_row(cls, row: WorkloadRow) -> Self:
        """The one place where storage shape becomes domain shape."""
        return cls.model_validate({
            "id": row.id, "spec": row.spec, "state": row.state,
            "cancel_requested": row.cancel_requested, "error": row.error,
        })


class WorkloadService:
    def __init__(self, engine: Engine, kubernetes: KubernetesAdapter,
                 policy: WorkloadPolicy, tenant: str = "local") -> None:
        if not tenant or len(tenant) > 128:
            raise ValueError("Local tenant must contain 1–128 characters")
        self.engine = engine
        # expire_on_commit=False: after COMMIT, keep loaded attribute values in
        # memory. Without it, reading row.state after commit would trigger a new
        # SELECT, which fails once the session is closed.
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.kubernetes = kubernetes
        self.policy = policy
        self.tenant = tenant  # Trusted local partition, not authenticated identity.

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        """Build the real PostgreSQL engine and Kubernetes client from settings."""
        return cls(
            create_database_engine(settings),
            KubernetesAdapter.from_settings(settings),
            settings.policy(),
            settings.tenant,
        )

    @classmethod
    def from_env(cls) -> Self:
        """Entry point used by api.py and worker.py: environment / .env -> service."""
        return cls.from_settings(Settings.from_env())

    # ------------------------------------------------------------------ use cases

    def create(self, spec: WorkloadSpec, key: str) -> WorkloadView:
        """Validate policy and store intent. Repeating the same key returns the same row."""
        try:
            validate_policy(spec, self.policy)
        except ValueError as error:
            raise InvalidSpec(str(error)) from error
        payload = spec.model_dump(mode="json")
        with self.sessions() as session:
            row = WorkloadRow(id=str(uuid4()), tenant=self.tenant, idempotency_key=key,
                              spec=payload, state=WorkloadState.ACCEPTED,
                              cancel_requested=False, error=None)
            session.add(row)  # Staged only; no SQL is sent yet.
            try:
                session.commit()  # INSERT + COMMIT. No backend call happens before this.
            except IntegrityError:
                # The (tenant, idempotency_key) unique constraint fired: this key
                # was used before, possibly by a concurrent request that just won.
                session.rollback()
                existing = session.scalar(select(WorkloadRow).where(
                    WorkloadRow.tenant == self.tenant, WorkloadRow.idempotency_key == key,
                ))
                if existing is None:
                    raise  # A different constraint failed; do not hide it.
                if existing.spec != payload:
                    raise Conflict("Idempotency key was used with a different payload")
                return WorkloadView.from_row(existing)
            logger.info("Workload %s accepted (%s)", row.id, spec.type)
            return WorkloadView.from_row(row)

    def process(self, workload_id: UUID) -> None:
        """Push one workload toward its intent: create it, or delete it if cancelled.

        Safe to call any number of times. Kubernetes failures are stored in
        ``error`` and leave the intent pending for the next call or recover().
        """
        with self.sessions.begin() as session:
            row = self._row(session, workload_id, lock=True)
            if row.state in TERMINAL_STATES:
                return
            workload = WorkloadView.from_row(row)
            try:
                if row.cancel_requested:
                    self.kubernetes.cancel(workload)
                elif row.state == WorkloadState.ACCEPTED:
                    self.kubernetes.ensure(workload)
            except KubernetesError as error:
                # Keep ACCEPTED / cancel_requested as they are, so the intent is retried.
                self._record_error(row, error)
                return
            self._observe(row)

    def get(self, workload_id: UUID) -> WorkloadView:
        """Return one workload, refreshing its state from Kubernetes while it is active."""
        with self.sessions.begin() as session:
            # Locked because _observe may write the refreshed state back.
            row = self._row(session, workload_id, lock=True)
            if row.state != WorkloadState.ACCEPTED and row.state not in TERMINAL_STATES:
                self._observe(row)  # Reads Kubernetes; never creates or deletes.
            return WorkloadView.from_row(row)

    def list_workloads(self, limit: int, offset: int) -> list[WorkloadView]:
        """Stored snapshots, oldest first. Does not contact Kubernetes."""
        with self.sessions() as session:
            rows = session.scalars(
                select(WorkloadRow)
                .where(WorkloadRow.tenant == self.tenant)
                # id breaks ties between rows created in the same instant, so
                # pages never skip or repeat a row.
                .order_by(WorkloadRow.created_at, WorkloadRow.id)
                .offset(offset)
                .limit(limit)
            )
            return [WorkloadView.from_row(row) for row in rows]

    def request_cancel(self, workload_id: UUID) -> WorkloadView:
        """Record cancellation intent. The deletion itself happens in process()."""
        with self.sessions.begin() as session:
            row = self._row(session, workload_id, lock=True)
            if row.state not in TERMINAL_STATES and not row.cancel_requested:
                row.cancel_requested = True
                logger.info("Workload %s cancellation requested", row.id)
            return WorkloadView.from_row(row)

    def logs(self, workload_id: UUID) -> list[str]:
        """Recent log lines from Kubernetes. Empty before submission or after cancel."""
        with self.sessions() as session:
            # No lock: this only reads, and the slow Kubernetes call below runs
            # after the session (and its connection) has been released.
            workload = WorkloadView.from_row(self._row(session, workload_id, lock=False))
        if workload.state in (WorkloadState.ACCEPTED, WorkloadState.CANCELLED):
            return []
        return self.kubernetes.logs(workload)

    def recover(self) -> int:
        """Retry pending submission/cancellation intent once. Returns rows processed.

        Picks rows still ACCEPTED (never submitted) or with cancel_requested set
        (deletion not confirmed). A continuously running reconciler is W04 work.
        """
        with self.sessions() as session:
            ids = session.scalars(
                select(WorkloadRow.id)
                .where(
                    WorkloadRow.tenant == self.tenant,
                    WorkloadRow.state.not_in(TERMINAL_STATES),
                    or_(WorkloadRow.state == WorkloadState.ACCEPTED, WorkloadRow.cancel_requested),
                )
                .order_by(WorkloadRow.created_at, WorkloadRow.id)
                .limit(RECOVER_BATCH_SIZE)
            ).all()
        # Each row is processed in its own transaction, so one failure does not
        # roll back the others.
        for workload_id in ids:
            self.process(UUID(workload_id))
        logger.info("Recovery pass processed %d workload(s)", len(ids))
        return len(ids)

    def close(self) -> None:
        """Close the Kubernetes connection pool and all pooled database connections."""
        self.kubernetes.close()
        self.engine.dispose()

    # --------------------------------------------------------------------- helpers

    def _row(self, session: Session, workload_id: UUID, *, lock: bool) -> WorkloadRow:
        """Load one row for this tenant, optionally locking it until the transaction ends."""
        query = select(WorkloadRow).where(
            WorkloadRow.id == str(workload_id),
            # Filtering by tenant means another tenant's ID looks exactly like a
            # missing one (404), so IDs cannot be probed across tenants.
            WorkloadRow.tenant == self.tenant,
        )
        if lock:
            query = query.with_for_update()
        row = session.scalar(query)
        if row is None:
            raise NotFound("Workload not found")
        return row

    def _observe(self, row: WorkloadRow) -> None:
        """Copy the observed Kubernetes state onto the row (committed by the caller)."""
        try:
            state = self.kubernetes.state(WorkloadView.from_row(row))
        except ObjectMissing:
            # The object is gone. Expected after cancellation; otherwise someone or
            # something deleted it outside the platform.
            row.state = WorkloadState.CANCELLED if row.cancel_requested else WorkloadState.FAILED
            row.error = None if row.cancel_requested else "Backend workload disappeared"
            logger.info("Workload %s is %s (backend object gone)", row.id, row.state)
            return
        except KubernetesError as error:
            self._record_error(row, error)  # State unknown right now; keep the old one.
            return
        if state != row.state:
            logger.info("Workload %s: %s -> %s", row.id, row.state, state)
        row.state = state
        row.error = None

    def _record_error(self, row: WorkloadRow, error: KubernetesError) -> None:
        row.error = str(error)[:ERROR_MAX_LENGTH]
        logger.warning("Workload %s: %s", row.id, row.error)

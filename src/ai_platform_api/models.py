"""Map the PostgreSQL ``workloads`` table to the Python class ``WorkloadRow``.

What an ORM mapping gives us
----------------------------
SQLAlchemy's ORM (Object Relational Mapper) makes each ``WorkloadRow`` instance
stand for one table row. Reading ``row.state`` reads a column; assigning
``row.state = "RUNNING"`` marks the object as changed, and the owning Session
emits ``UPDATE workloads SET state=... WHERE id=...`` when it commits. Queries are
written in Python, ``select(WorkloadRow).where(WorkloadRow.id == x)``, and
SQLAlchemy renders them as SQL for the connected database.

Who creates the table?
----------------------
The application never does. ``schema.sql`` at the repository root holds the
exact PostgreSQL DDL; run it once with psql. Tests instead call
``Base.metadata.create_all`` on a throw-away SQLite file. When a column changes,
update both this class and schema.sql together.

Why is this separate from domain.py?
------------------------------------
``WorkloadRow`` is the *storage shape*: flat columns, the spec as a JSON blob, and
bookkeeping such as ``cancel_requested`` and ``error``. ``domain.Workload`` is the
*business shape*: a validated, typed spec. service.py converts between them in
exactly one place, ``WorkloadView.from_row``.
"""

# datetime.now(UTC) gives a timezone-aware "now" for the created_at default.
from datetime import UTC, datetime

# Any: JSON values can be any mix of str/int/float/bool/None/list/dict.
from typing import Any

# Column types and table-level constructs:
#   JSON / Boolean / DateTime / String - SQL column types.
#   Index            - a secondary index declared alongside the table.
#   UniqueConstraint - a database-enforced uniqueness rule over several columns.
#   false / func     - SQL expressions for server-side defaults (FALSE, now()).
from sqlalchemy import JSON, Boolean, DateTime, Index, String, UniqueConstraint, false, func

# JSONB is PostgreSQL's binary JSON type (indexable, normalised). It exists only in
# the postgresql dialect module.
from sqlalchemy.dialects.postgresql import JSONB

# DeclarativeBase: base class that turns annotated subclasses into mapped tables.
# Mapped[T]: annotation that tells SQLAlchemy *and* mypy the attribute's type.
# mapped_column: per-column options (SQL type, primary key, defaults).
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Registry of mapped classes; ``Base.metadata`` holds their Table objects."""


class WorkloadRow(Base):
    __tablename__ = "workloads"
    __table_args__ = (
        # One idempotency key per tenant, enforced by the *database*. When two
        # identical POSTs race, only one INSERT can win; the other gets an
        # IntegrityError and service.create() returns the winner's row instead.
        # An application-level "SELECT then INSERT" check could not guarantee this.
        UniqueConstraint("tenant", "idempotency_key", name="uq_workload_key"),
        # Serves list and recover: WHERE tenant = ? ORDER BY created_at, id.
        Index("ix_workloads_tenant_created", "tenant", "created_at", "id"),
    )

    # Mapped[str] means NOT NULL; Mapped[str | None] means the column allows NULL.
    # The UUID is stored as 36-character text ("1b4e28ba-2fa1-11d2-883f-...").
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(128), server_default="local")
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    # The validated spec as JSON. with_variant() picks JSONB on PostgreSQL and
    # generic JSON elsewhere (SQLite in tests). On PostgreSQL SQLAlchemy then sends
    # the value as ``%(spec)s::JSONB``, matching the column type in schema.sql.
    spec: Mapped[dict[str, Any]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    # A WorkloadState value. Kept as plain text so adding a state needs no DDL.
    state: Mapped[str] = mapped_column(String(20))
    # Cancellation *intent*. It is set first; Kubernetes deletion happens later.
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(),
    )
    # The last backend error, shown to API clients; cleared after a successful call.
    error: Mapped[str | None] = mapped_column(String(256))
    # default= is filled in by SQLAlchemy on ORM inserts. server_default= becomes the
    # DDL DEFAULT, used when rows are inserted by other tools (psql, the lesson).
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), server_default=func.now(),
    )

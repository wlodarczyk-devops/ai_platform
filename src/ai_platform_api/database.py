"""Plain PostgreSQL operations against the team's existing workloads table."""

import os
from uuid import UUID

from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url

from ai_platform_api.domain import Workload, WorkloadState


def connect_database() -> Connection[DictRow]:
    """Open a connection only when called; credentials stay in local variables."""
    return Connection[DictRow].connect(
        os.environ["DATABASE_URL"],
        user=os.environ["DATABASE_USER"],
        password=os.environ["DATABASE_PASSWORD"],
        row_factory=dict_row,
        connect_timeout=5,
    )


def create_database_engine() -> Engine:
    """The API uses SQLAlchemy's pool with the same three connection settings.

    SQLAlchemy expects ordinary tuple rows, so it opens its own psycopg
    connections rather than reusing the dictionary-row teaching connection.
    Creating an engine does not open a connection or create any tables.
    """
    url = make_url(os.environ["DATABASE_URL"]).set(
        drivername="postgresql+psycopg",
        username=os.environ["DATABASE_USER"],
        password=os.environ["DATABASE_PASSWORD"],
    )
    return create_engine(
        url,
        connect_args={"connect_timeout": 5},
        pool_pre_ping=True,
        hide_parameters=True,
    )


def create_workload(connection: Connection[DictRow], workload: Workload) -> None:
    """Insert the model; the caller decides when to commit the transaction."""
    connection.execute(
        "INSERT INTO workloads (id, spec, state) VALUES (%s, %s, %s)",
        (str(workload.id), Jsonb(workload.spec.model_dump(mode="json")), workload.state.value),
    )


def get_workload(connection: Connection[DictRow], workload_id: UUID) -> Workload | None:
    row = connection.execute(
        "SELECT id, spec, state FROM workloads WHERE id = %s", (str(workload_id),),
    ).fetchone()
    return Workload.model_validate(row) if row is not None else None


def list_workloads(connection: Connection[DictRow], limit: int = 20) -> list[Workload]:
    rows = connection.execute(
        "SELECT id, spec, state FROM workloads ORDER BY id LIMIT %s", (limit,),
    ).fetchall()
    return [Workload.model_validate(row) for row in rows]


def update_workload_state(
    connection: Connection[DictRow], workload_id: UUID, state: WorkloadState,
) -> bool:
    result = connection.execute(
        "UPDATE workloads SET state = %s WHERE id = %s", (state.value, str(workload_id)),
    )
    return result.rowcount == 1


def delete_workload(connection: Connection[DictRow], workload_id: UUID) -> bool:
    result = connection.execute("DELETE FROM workloads WHERE id = %s", (str(workload_id),))
    return result.rowcount == 1

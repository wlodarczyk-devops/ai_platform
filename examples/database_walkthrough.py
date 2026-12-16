"""Lesson: the workloads table with raw SQL and psycopg 3, without SQLAlchemy.

The application itself uses SQLAlchemy (src/ai_platform_api/database.py + models.py).
This file shows what happens underneath: one connection, explicit SQL text,
parameters sent separately from that text, and one transaction you can see.

Run explicitly from the repository root, against a database where schema.sql
has been applied:

    .venv/bin/python examples/database_walkthrough.py

It inserts one demo row, reads, updates and lists rows, then deletes the demo row,
all inside one transaction, so nothing is left behind. Step-by-step notes are in
docs/database.md.
"""

# os.environ: the three connection values (also loaded from .env by load_dotenv).
import os
from uuid import UUID

# load_dotenv: copy .env entries into os.environ (existing variables win).
from dotenv import load_dotenv

# Connection: psycopg's connection class. Connection[DictRow] is the generic form
# "a connection whose rows are dicts", which makes type checkers agree with the
# row_factory argument below.
from psycopg import Connection

# dict_row: a row factory that turns each result row into {"column": value}.
# DictRow: the matching type (dict[str, Any]) used in the annotations.
from psycopg.rows import DictRow, dict_row

# Jsonb(obj) wraps a Python dict so psycopg sends it as PostgreSQL jsonb.
from psycopg.types.json import Jsonb

from ai_platform_api.domain import InferenceSpec, Workload, WorkloadState


def connect_database() -> Connection[DictRow]:
    """Open one connection now. Credentials stay out of the URL (see database.py)."""
    return Connection[DictRow].connect(
        os.environ["DATABASE_URL"],
        user=os.environ["DATABASE_USER"],
        password=os.environ["DATABASE_PASSWORD"],
        row_factory=dict_row,
        connect_timeout=5,  # Seconds allowed for connecting, not for queries.
    )


# Each function below takes the connection as an argument and never commits.
# The caller owns the transaction, so several calls form one atomic unit.
# %s placeholders: psycopg sends the SQL text and the values separately, so a
# value like "x'); DROP TABLE workloads; --" is stored as text, never executed.

def create_workload(connection: Connection[DictRow], workload: Workload) -> None:
    """INSERT; tenant/cancel_requested/created_at use their schema defaults."""
    connection.execute(
        "INSERT INTO workloads (id, spec, state) VALUES (%s, %s, %s)",
        (str(workload.id), Jsonb(workload.spec.model_dump(mode="json")), workload.state.value),
    )


def get_workload(connection: Connection[DictRow], workload_id: UUID) -> Workload | None:
    row = connection.execute(
        "SELECT id, spec, state FROM workloads WHERE id = %s", (str(workload_id),),
    ).fetchone()
    # The dict row has exactly the keys Workload expects, so Pydantic can rebuild it.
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
    return result.rowcount == 1  # rowcount = number of rows the statement changed.


def delete_workload(connection: Connection[DictRow], workload_id: UUID) -> bool:
    result = connection.execute("DELETE FROM workloads WHERE id = %s", (str(workload_id),))
    return result.rowcount == 1


def main() -> None:
    load_dotenv(".env")
    workload = Workload(spec=InferenceSpec(
        type="inference", name="database-demo", namespace="ml", model="demo-model",
    ))

    # `with connection:` COMMITs on normal exit, ROLLs BACK if an exception escapes,
    # then closes the connection. The first execute() starts the transaction.
    with connect_database() as connection:
        create_workload(connection, workload)
        print("Created:", get_workload(connection, workload.id))

        update_workload_state(connection, workload.id, WorkloadState.RUNNING)
        print("Updated:", get_workload(connection, workload.id))
        print("First 20 workloads:", list_workloads(connection))

        delete_workload(connection, workload.id)
        print("After deletion:", get_workload(connection, workload.id))


if __name__ == "__main__":
    main()

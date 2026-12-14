"""Check connection configuration and SQL parameters without a live database."""

from unittest.mock import MagicMock

import pytest
from psycopg.rows import dict_row
from sqlalchemy import event

from ai_platform_api.database import (
    connect_database, create_database_engine, create_workload, delete_workload, get_workload,
    list_workloads, update_workload_state,
)
from ai_platform_api.domain import InferenceSpec, Workload, WorkloadState


@pytest.fixture
def workload():
    return Workload(spec=InferenceSpec(
        type="inference", name="demo", namespace="ml", model="demo-model",
    ))


def test_connection_uses_separate_environment_credentials(monkeypatch):
    connect = MagicMock()
    monkeypatch.setattr("ai_platform_api.database.Connection.connect", connect)
    monkeypatch.setenv("DATABASE_URL", "postgresql://db.example/ai_platform?sslmode=require")
    monkeypatch.setenv("DATABASE_USER", "example-user")
    monkeypatch.setenv("DATABASE_PASSWORD", "password-with-@:/characters")
    assert connect_database() is connect.return_value
    connect.assert_called_once_with(
        "postgresql://db.example/ai_platform?sslmode=require",
        user="example-user", password="password-with-@:/characters",
        row_factory=dict_row, connect_timeout=5,
    )


def test_create_keeps_values_out_of_sql(workload):
    connection = MagicMock()
    # Quotes must be sent as data, not concatenated into executable SQL.
    workload = workload.model_copy(update={"spec": workload.spec.model_copy(
        update={"name": "demo'); DROP TABLE workloads; --"},
    )})
    create_workload(connection, workload)
    sql, parameters = connection.execute.call_args.args
    assert sql == "INSERT INTO workloads (id, spec, state) VALUES (%s, %s, %s)"
    assert workload.spec.name not in sql
    assert parameters[0] == str(workload.id)
    assert parameters[1].obj == workload.spec.model_dump(mode="json")
    assert parameters[2] == "ACCEPTED"
    connection.commit.assert_not_called()


def test_api_engine_passes_correct_driver_arguments_without_connecting(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://db.example/ai_platform?sslmode=require")
    monkeypatch.setenv("DATABASE_USER", "example-user")
    monkeypatch.setenv("DATABASE_PASSWORD", "password-with-@:/characters")
    engine = create_database_engine()
    captured = {}

    def intercept(dialect, record, args, kwargs):
        captured.update(kwargs)
        assert args == []  # No duplicate positional conninfo argument.
        raise RuntimeError("Stopped before driver connection")

    event.listen(engine, "do_connect", intercept)
    try:
        with pytest.raises(RuntimeError, match="Stopped before driver connection"):
            engine.connect()
    finally:
        engine.dispose()
    assert captured["host"] == "db.example"
    assert captured["dbname"] == "ai_platform"
    assert captured["user"] == "example-user"
    assert captured["password"] == "password-with-@:/characters"
    assert captured["sslmode"] == "require"
    assert captured["connect_timeout"] == 5
    assert "row_factory" not in captured  # SQLAlchemy expects ordinary tuple rows.


def test_get_rebuilds_typed_workload(workload):
    connection = MagicMock()
    connection.execute.return_value.fetchone.return_value = workload.model_dump(mode="json")
    assert get_workload(connection, workload.id) == workload
    connection.execute.assert_called_once_with(
        "SELECT id, spec, state FROM workloads WHERE id = %s", (str(workload.id),),
    )


def test_missing_workload_returns_none(workload):
    connection = MagicMock()
    connection.execute.return_value.fetchone.return_value = None
    assert get_workload(connection, workload.id) is None


def test_list_rebuilds_rows_and_applies_limit(workload):
    connection = MagicMock()
    connection.execute.return_value.fetchall.return_value = [workload.model_dump(mode="json")]
    assert list_workloads(connection, limit=5) == [workload]
    connection.execute.assert_called_once_with(
        "SELECT id, spec, state FROM workloads ORDER BY id LIMIT %s", (5,),
    )


@pytest.mark.parametrize("count,changed", [(1, True), (0, False)])
def test_update_reports_whether_a_record_exists(workload, count, changed):
    connection = MagicMock()
    connection.execute.return_value.rowcount = count
    assert update_workload_state(connection, workload.id, WorkloadState.RUNNING) is changed
    connection.execute.assert_called_once_with(
        "UPDATE workloads SET state = %s WHERE id = %s", ("RUNNING", str(workload.id)),
    )


@pytest.mark.parametrize("count,deleted", [(1, True), (0, False)])
def test_delete_targets_only_the_given_id(workload, count, deleted):
    connection = MagicMock()
    connection.execute.return_value.rowcount = count
    assert delete_workload(connection, workload.id) is deleted
    connection.execute.assert_called_once_with(
        "DELETE FROM workloads WHERE id = %s", (str(workload.id),),
    )

"""Exercise the HTTP contract with local SQL storage and mocked Kubernetes calls."""

from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event

from ai_platform_api.kubernetes_adapter import KubernetesAdapter, KubernetesError, ObjectMissing
from ai_platform_api.api import app
from ai_platform_api.models import Base, WorkloadRow
from ai_platform_api.domain import InferenceSpec, WorkloadState
from ai_platform_api.service import WorkloadService
from ai_platform_api.validation import WorkloadPolicy


@pytest.fixture
def policy():
    return WorkloadPolicy(0, frozenset({"demo-model"}), frozenset({"ml"}),
                          (("datasets", "public/demo/"),))


@pytest.fixture
def database(tmp_path):
    url = f"sqlite:///{tmp_path / 'workloads.db'}"
    # Only the test fixture creates tables; runtime assumes preconfigured SQL.
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    return url


@pytest.fixture
def resources():
    return {}


@pytest.fixture
def kubernetes(resources):
    # Test-only mock of the real Kubernetes client, never an application mode.
    kubernetes = MagicMock(spec=KubernetesAdapter)
    kubernetes.ensure.side_effect = lambda workload: resources.setdefault(workload.id, WorkloadState.RUNNING)
    kubernetes.cancel.side_effect = lambda workload: resources.pop(workload.id, None)

    def state(workload):
        if workload.id not in resources:
            raise ObjectMissing("Kubernetes workload not found")
        return resources[workload.id]

    kubernetes.state.side_effect = state
    kubernetes.logs.return_value = ["test log"]
    return kubernetes


@pytest.fixture
def service(database, kubernetes, policy):
    service = WorkloadService(create_engine(database), kubernetes, policy)
    yield service
    service.close()


@pytest.fixture
def api(service, monkeypatch):
    monkeypatch.setattr(WorkloadService, "from_env", lambda: service)
    with TestClient(app) as api:
        yield api


@pytest.fixture
def payload():
    return {"type": "inference", "name": "demo", "namespace": "ml", "model": "demo-model"}


def submit(api, payload, key="example-1"):
    return api.post("/v1/workloads", json=payload, headers={"Idempotency-Key": key})


def test_create_is_accepted_and_idempotent(api, payload, resources):
    first = submit(api, payload)
    assert first.status_code == 202
    assert first.json()["state"] == "ACCEPTED"
    repeated = submit(api, payload)
    assert repeated.status_code == 202
    assert repeated.json()["id"] == first.json()["id"]
    assert len(resources) == 1
    detail = api.get(f"/v1/workloads/{first.json()['id']}")
    assert detail.json()["state"] == "RUNNING"


def test_changed_payload_conflicts(api, payload):
    submit(api, payload)
    changed = submit(api, {**payload, "name": "different"})
    assert changed.status_code == 409


@pytest.mark.parametrize("change", [
    {"type": "unknown"}, {"resources": {"gpu": -1}}, {"resources": {"gpu": 1}},
    {"model": "denied"}, {"namespace": "other"}, {"allowed_models": ["anything"]},
])
def test_invalid_specs_are_rejected_before_backend(api, payload, resources, change):
    assert submit(api, {**payload, **change}).status_code == 422
    assert resources == {}
    assert api.get("/v1/workloads").json()["items"] == []


def test_training_validates_both_dataset_locations(api, resources):
    payload = {"type": "training", "name": "demo", "namespace": "ml", "model": "demo-model",
               "recipe": "demo", "dataset": {"uri": "s3://datasets/public/demo/v1/",
               "manifest_uri": "s3://datasets/public/demo/v1/manifest.json",
               "format": "parquet", "version": "v1"}}
    assert submit(api, payload).status_code == 202
    payload["dataset"]["manifest_uri"] = "s3://other/private/manifest.json"
    assert submit(api, payload, key="second").status_code == 422
    assert len(resources) == 1


def test_idempotency_header_is_required_and_bounded(api, payload):
    assert api.post("/v1/workloads", json=payload).status_code == 422
    assert submit(api, payload, "x" * 129).status_code == 422


def test_list_pagination_and_bounds(api, payload):
    ids = [submit(api, payload, str(i)).json()["id"] for i in range(3)]
    first = api.get("/v1/workloads?limit=2").json()
    second = api.get(f"/v1/workloads?limit=2&offset={first['next_offset']}").json()
    assert [row["id"] for row in first["items"] + second["items"]] == ids
    assert second["next_offset"] is None
    for query in ("limit=0", "limit=101", "offset=-1"):
        assert api.get(f"/v1/workloads?{query}").status_code == 422


def test_cancel_is_idempotent_and_leaves_other_workloads(api, payload, resources):
    first = submit(api, payload).json()["id"]
    other = submit(api, payload, "second").json()["id"]
    assert api.delete(f"/v1/workloads/{first}").status_code == 202
    assert api.delete(f"/v1/workloads/{first}").status_code == 202
    assert api.get(f"/v1/workloads/{first}").json()["state"] == "CANCELLED"
    assert api.get(f"/v1/workloads/{first}").json()["cancel_requested"] is True
    assert UUID(first) not in resources
    assert UUID(other) in resources
    assert api.get(f"/v1/workloads/{first}/logs").json() == {"lines": [], "next_offset": None}


@pytest.mark.parametrize("method,suffix", [("get", ""), ("delete", ""), ("get", "/logs")])
def test_missing_workload_returns_404(api, method, suffix):
    assert getattr(api, method)(f"/v1/workloads/{uuid4()}{suffix}").status_code == 404


def test_local_tenant_partition_is_not_client_controlled(database, policy, payload, kubernetes, monkeypatch):
    one = WorkloadService(create_engine(database), kubernetes, policy, "one")
    two = WorkloadService(create_engine(database), kubernetes, policy, "two")
    monkeypatch.setattr(WorkloadService, "from_env", lambda: one)
    with TestClient(app) as a:
        first = submit(a, payload).json()["id"]
    monkeypatch.setattr(WorkloadService, "from_env", lambda: two)
    with TestClient(app) as b:
        second = submit(b, payload).json()["id"]
        assert first != second
        assert b.get(f"/v1/workloads/{first}").status_code == 404
        assert b.delete(f"/v1/workloads/{first}").status_code == 404
        assert b.get(f"/v1/workloads/{first}/logs").status_code == 404
    # This proves SQL partitioning with configured fixtures, not authentication.


def test_logs_pagination_and_limit(api, payload, kubernetes, monkeypatch):
    workload_id = submit(api, payload).json()["id"]
    monkeypatch.setattr(kubernetes, "logs", lambda workload: [str(i) for i in range(25)])
    page = api.get(f"/v1/workloads/{workload_id}/logs?limit=20").json()
    assert page["lines"] == [str(i) for i in range(20)]
    assert page["next_offset"] == 20
    last = api.get(f"/v1/workloads/{workload_id}/logs?offset=20").json()
    assert last == {"lines": [str(i) for i in range(20, 25)], "next_offset": None}
    assert api.get(f"/v1/workloads/{workload_id}/logs?limit=101").status_code == 422
    assert api.get(f"/v1/workloads/{workload_id}/logs?offset=1001").status_code == 422


def test_intent_is_committed_before_backend(service, payload, monkeypatch):
    original = service.kubernetes.ensure

    def check_committed(workload):
        with service.sessions() as session:
            row = session.get(WorkloadRow, str(workload.id))
            assert row is not None and row.state == "ACCEPTED"
        original(workload)

    monkeypatch.setattr(service.kubernetes, "ensure", check_committed)
    workload = service.create(InferenceSpec.model_validate(payload), "committed")
    service.process(workload.id)


def test_creation_succeeds_before_failure_retry_creates_no_duplicate(service, payload, monkeypatch, resources):
    original = service.kubernetes.ensure
    attempts = 0

    def ambiguous_result(workload):
        nonlocal attempts
        attempts += 1
        original(workload)
        if attempts == 1:
            raise KubernetesError("Connection lost after creation")

    monkeypatch.setattr(service.kubernetes, "ensure", ambiguous_result)
    workload = service.create(InferenceSpec.model_validate(payload), "recover")
    service.process(workload.id)
    assert service.get(workload.id).state == WorkloadState.ACCEPTED
    assert service.get(workload.id).error == "Connection lost after creation"
    assert service.recover() == 1
    assert attempts == 2
    assert service.get(workload.id).state == WorkloadState.RUNNING
    assert service.get(workload.id).error is None
    assert len(resources) == 1


def test_cancel_before_submission_does_not_create(service, payload, resources):
    workload = service.create(InferenceSpec.model_validate(payload), "cancel-first")
    service.request_cancel(workload.id)
    service.process(workload.id)
    assert service.get(workload.id).state == WorkloadState.CANCELLED
    assert resources == {}


def test_backend_success_then_status_transaction_failure_recovers(service, payload, resources):
    workload = service.create(InferenceSpec.model_validate(payload), "db-failure")

    def fail_commit(session):
        raise RuntimeError("Injected crash before status commit")

    event.listen(service.sessions, "before_commit", fail_commit, once=True)
    with pytest.raises(RuntimeError, match="status commit"):
        service.process(workload.id)
    assert workload.id in resources  # External creation succeeded.
    assert service.get(workload.id).state == WorkloadState.ACCEPTED  # SQL rolled back.
    assert service.create(InferenceSpec.model_validate(payload), "db-failure").id == workload.id
    assert service.recover() == 1
    assert service.get(workload.id).state == WorkloadState.RUNNING
    assert len(resources) == 1


def test_restart_preserves_sql_intent(database, policy, payload, kubernetes, resources, monkeypatch):
    first = WorkloadService(create_engine(database), kubernetes, policy)
    workload = first.create(InferenceSpec.model_validate(payload), "restart")
    first.close()
    # New engine/service sees persisted intent and the same external client.
    second = WorkloadService(create_engine(database), kubernetes, policy)
    monkeypatch.setattr(WorkloadService, "from_env", lambda: second)
    with TestClient(app) as api:
        assert api.get(f"/v1/workloads/{workload.id}").json()["state"] == "ACCEPTED"
        assert submit(api, payload, "restart").json()["id"] == str(workload.id)
        assert len(resources) == 1


def test_openapi_contract(api):
    schema = api.get("/openapi.json").json()
    assert schema["paths"]["/v1/workloads"]["post"]["responses"]["202"]
    assert "409" in schema["paths"]["/v1/workloads"]["post"]["responses"]
    assert "503" in schema["paths"]["/v1/workloads"]["post"]["responses"]
    body = schema["paths"]["/v1/workloads"]["post"]["requestBody"]
    assert body["content"]["application/json"]["schema"]["discriminator"]["propertyName"] == "type"


def test_database_unavailable_returns_generic_error(policy, payload, kubernetes, monkeypatch):
    # Empty test database, deliberately missing the preconfigured table.
    service = WorkloadService(create_engine("sqlite://"), kubernetes, policy)
    monkeypatch.setattr(WorkloadService, "from_env", lambda: service)
    with TestClient(app) as api:
        response = submit(api, payload)
        assert response.status_code == 503
        assert response.json() == {"detail": "Workload database unavailable"}

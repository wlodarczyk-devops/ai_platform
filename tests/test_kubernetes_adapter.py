"""Generated SDK clients are mocked; no kubeconfig or cluster is accessed."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from kubernetes import client
from kubernetes.client.exceptions import ApiException
from urllib3.exceptions import HTTPError

from ai_platform_api.domain import DatasetRef, InferenceSpec, TrainingSpec, Workload, WorkloadState
from ai_platform_api.kubernetes_adapter import DIGEST, LABEL, KubernetesAdapter, KubernetesError, ObjectMissing, spec_digest, workload_name


@pytest.fixture(params=["training", "inference"])
def workload(request):
    common = {"name": "demo", "namespace": "ml", "model": "demo-model"}
    if request.param == "training":
        spec = TrainingSpec(type="training", recipe="demo", dataset=DatasetRef(
            uri="s3://datasets/public/demo/v1/", manifest_uri="s3://datasets/public/demo/v1/manifest.json",
            format="parquet", version="v1",
        ), **common)
    else:
        spec = InferenceSpec(type="inference", **common)
    return Workload(spec=spec)


@pytest.fixture
def backend(monkeypatch, workload):
    batch, apps, core = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(client, "BatchV1Api", lambda _: batch)
    monkeypatch.setattr(client, "AppsV1Api", lambda _: apps)
    monkeypatch.setattr(client, "CoreV1Api", lambda _: core)
    backend = KubernetesAdapter(MagicMock(), "trusted-image:test")
    metadata = SimpleNamespace(labels={LABEL: str(workload.id)}, annotations={DIGEST: spec_digest(workload)}, uid="uid-1")
    obj = SimpleNamespace(metadata=metadata, status=SimpleNamespace(
        ready_replicas=1, succeeded=0, failed=0, active=1,
    ))
    batch.read_namespaced_job.return_value = obj
    apps.read_namespaced_deployment.return_value = obj
    return backend


def methods(backend, workload):
    if workload.spec.type == "training":
        return backend.batch.create_namespaced_job, backend.batch.read_namespaced_job, backend.batch.delete_namespaced_job
    return backend.apps.create_namespaced_deployment, backend.apps.read_namespaced_deployment, backend.apps.delete_namespaced_deployment


def test_manifest_has_deterministic_identity_and_cpu_limits(backend, workload):
    backend.ensure(workload)
    create, _, _ = methods(backend, workload)
    args = create.call_args
    assert args.args[0] == "ml"
    body = args.args[1]
    assert body.metadata.name == workload_name(workload)
    assert body.metadata.labels == {LABEL: str(workload.id)}
    assert body.metadata.annotations[DIGEST] == spec_digest(workload)
    container = body.spec.template.spec.containers[0]
    assert container.image == "trusted-image:test"
    assert container.resources.limits == {"cpu": "100m", "memory": "32Mi"}
    assert args.kwargs["_request_timeout"] == 5


def test_already_created_object_is_verified_on_retry(backend, workload):
    create, read, _ = methods(backend, workload)
    create.side_effect = ApiException(status=409)
    backend.ensure(workload)
    read.assert_called_once_with(workload_name(workload), "ml", _request_timeout=5)


@pytest.mark.parametrize("wrong", ["label", "digest"])
def test_conflicting_object_is_not_adopted_or_deleted(backend, workload, wrong):
    create, read, delete = methods(backend, workload)
    metadata = read.return_value.metadata
    if wrong == "label":
        metadata.labels[LABEL] = "another-workload"
    else:
        metadata.annotations[DIGEST] = "different-spec"
    create.side_effect = ApiException(status=409)
    with pytest.raises(KubernetesError):
        backend.ensure(workload)
    with pytest.raises(KubernetesError):
        backend.cancel(workload)
    delete.assert_not_called()


def test_cancel_checks_uid_and_uses_foreground_deletion(backend, workload):
    _, _, delete = methods(backend, workload)
    backend.cancel(workload)
    args = delete.call_args
    assert args.args == (workload_name(workload), "ml")
    assert args.kwargs["body"].preconditions.uid == "uid-1"
    assert args.kwargs["body"].propagation_policy == "Foreground"


def test_cancel_missing_object_is_idempotent(backend, workload):
    _, read, delete = methods(backend, workload)
    read.side_effect = ApiException(status=404)
    backend.cancel(workload)
    delete.assert_not_called()
    with pytest.raises(ObjectMissing):
        backend.state(workload)


def test_new_object_without_controller_status_is_pending(backend, workload):
    _, read, _ = methods(backend, workload)
    read.return_value.status = None
    expected = WorkloadState.QUEUED if workload.spec.type == "training" else WorkloadState.STARTING
    assert backend.state(workload) == expected


@pytest.mark.parametrize("status,expected", [
    ({"succeeded": 1}, WorkloadState.SUCCEEDED),
    ({"failed": 1}, WorkloadState.FAILED),
    ({"active": 1}, WorkloadState.RUNNING),
    ({}, WorkloadState.QUEUED),
])
def test_job_state_mapping(status, expected, monkeypatch):
    monkeypatch.setattr(client, "BatchV1Api", lambda _: MagicMock())
    workload = Workload(spec=TrainingSpec(type="training", name="demo", namespace="ml", model="demo-model", recipe="demo",
        dataset=DatasetRef(uri="s3://datasets/public/demo/", manifest_uri="s3://datasets/public/demo/manifest.json", format="jsonl", version="v1")))
    backend = KubernetesAdapter(MagicMock(), "trusted-image:test")
    backend.batch.read_namespaced_job.return_value = SimpleNamespace(
        metadata=SimpleNamespace(labels={LABEL: str(workload.id)}, annotations={DIGEST: spec_digest(workload)}),
        status=SimpleNamespace(**{"succeeded": 0, "failed": 0, "active": 0, **status}),
    )
    assert backend.state(workload) == expected


def test_logs_are_scoped_and_bounded(backend, workload):
    other = client.V1Pod(metadata=client.V1ObjectMeta(name="unrelated", labels={LABEL: "other"}))
    owned = client.V1Pod(metadata=client.V1ObjectMeta(name="owned", labels={LABEL: str(workload.id)}))
    backend.core.list_namespaced_pod.return_value = SimpleNamespace(items=[other, owned])
    backend.core.read_namespaced_pod_log.return_value = "a\nb\n"
    assert backend.logs(workload) == ["a", "b"]
    backend.core.list_namespaced_pod.assert_called_once_with(
        "ml", label_selector=f"{LABEL}={workload.id}", limit=20, _request_timeout=5,
    )
    backend.core.read_namespaced_pod_log.assert_called_once_with(
        "owned", "ml", container="workload", tail_lines=1000, limit_bytes=65536, _request_timeout=5,
    )


@pytest.mark.parametrize("failure", [ApiException(status=503), HTTPError("connection failed")])
def test_backend_connection_errors_are_retryable_intent_failures(backend, workload, failure):
    create, _, _ = methods(backend, workload)
    create.side_effect = failure
    with pytest.raises(KubernetesError):
        backend.ensure(workload)


def test_explicit_connection_uses_isolated_configuration(monkeypatch):
    load = MagicMock()
    api_client = MagicMock()
    monkeypatch.setattr("ai_platform_api.kubernetes_adapter.config.load_kube_config", load)
    monkeypatch.setattr(client, "ApiClient", api_client)
    settings = SimpleNamespace(kubeconfig="/test/config", kube_context="test-context",
                               workload_image="trusted-image:test")
    backend = KubernetesAdapter.from_settings(settings)
    assert load.call_args.kwargs["config_file"] == "/test/config"
    assert load.call_args.kwargs["context"] == "test-context"
    assert load.call_args.kwargs["client_configuration"] is api_client.call_args.args[0]
    assert api_client.call_args.args[0].retries == 0
    assert backend.image == "trusted-image:test"
    backend.close()
    api_client.return_value.close.assert_called_once()

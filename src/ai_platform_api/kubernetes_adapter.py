"""Synchronous Kubernetes SDK client for the configured cluster.

CPU-only placeholder Jobs/Deployments exercise lifecycle operations. These
containers do not load models, perform training, or expose an inference service.
"""

import hashlib
import json
import os
from typing import Any

from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from urllib3.exceptions import HTTPError

from ai_platform_api.domain import Workload, WorkloadState

class KubernetesError(Exception):
    """Kubernetes operation failed; stored intent can be retried."""


class ObjectMissing(KubernetesError):
    pass


LABEL = "ai-platform/workload-id"
DIGEST = "ai-platform/spec-digest"


def workload_name(workload: Workload) -> str:
    return f"workload-{workload.id}"


def spec_digest(workload: Workload) -> str:
    encoded = json.dumps(workload.spec.model_dump(mode="json"), sort_keys=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


class KubernetesAdapter:
    def __init__(self, api_client: client.ApiClient, image: str) -> None:
        self.api_client = api_client
        self.batch = client.BatchV1Api(api_client)
        self.apps = client.AppsV1Api(api_client)
        self.core = client.CoreV1Api(api_client)
        self.image = image

    @classmethod
    def from_env(cls) -> "KubernetesAdapter":
        # A separate configuration object avoids changing global SDK settings.
        configuration = client.Configuration()
        config.load_kube_config(  # type: ignore[no-untyped-call]
            config_file=os.environ["KUBECONFIG"], context=os.environ["KUBE_CONTEXT"],
            client_configuration=configuration,
        )
        configuration.retries = 0
        return cls(client.ApiClient(configuration), os.environ["WORKLOAD_IMAGE"])

    def _read(self, workload: Workload) -> Any:
        read = self.batch.read_namespaced_job if workload.spec.type == "training" else self.apps.read_namespaced_deployment
        try:
            obj = read(workload_name(workload), workload.spec.namespace, _request_timeout=5)
        except ApiException as error:
            if error.status == 404:
                raise ObjectMissing("Kubernetes workload not found") from error
            raise KubernetesError("Kubernetes read failed") from error
        except HTTPError as error:
            raise KubernetesError("Kubernetes connection failed") from error
        if obj.metadata is None or (obj.metadata.labels or {}).get(LABEL) != str(workload.id):
            raise KubernetesError("Kubernetes object belongs to another workload")
        if (obj.metadata.annotations or {}).get(DIGEST) != spec_digest(workload):
            raise KubernetesError("Kubernetes object has a different specification")
        return obj

    def ensure(self, workload: Workload) -> None:
        if workload.spec.resources.gpu:
            raise KubernetesError("W03 placeholder workloads support CPU only")
        training = workload.spec.type == "training"
        labels = {LABEL: str(workload.id)}
        container = client.V1Container(
            name="workload", image=self.image,
            command=["sh", "-c", "echo W03-placeholder" if training else "echo W03-placeholder; sleep 3600"],
            resources=client.V1ResourceRequirements(
                requests={"cpu": "100m", "memory": "32Mi"},
                limits={"cpu": "100m", "memory": "32Mi"},
            ),
        )
        pod = client.V1PodTemplateSpec(
            metadata=client.V1ObjectMeta(labels=labels),
            spec=client.V1PodSpec(containers=[container], restart_policy="Never" if training else "Always"),
        )
        metadata = client.V1ObjectMeta(name=workload_name(workload), labels=labels,
                                       annotations={DIGEST: spec_digest(workload)})
        try:
            if training:
                job = client.V1Job(api_version="batch/v1", kind="Job", metadata=metadata,
                                   spec=client.V1JobSpec(template=pod, backoff_limit=0))
                self.batch.create_namespaced_job(workload.spec.namespace, job, _request_timeout=5)
            else:
                deployment = client.V1Deployment(
                    api_version="apps/v1", kind="Deployment", metadata=metadata,
                    spec=client.V1DeploymentSpec(replicas=1, template=pod,
                                                 selector=client.V1LabelSelector(match_labels=labels)),
                )
                self.apps.create_namespaced_deployment(workload.spec.namespace, deployment, _request_timeout=5)
        except ApiException as error:
            if error.status != 409:
                raise KubernetesError("Kubernetes create failed") from error
            # A previous attempt may already have created it. Verify ownership.
            self._read(workload)
        except HTTPError as error:
            raise KubernetesError("Kubernetes connection failed") from error

    def state(self, workload: Workload) -> WorkloadState:
        obj = self._read(workload)
        if workload.spec.type == "inference":
            return WorkloadState.READY if obj.status and obj.status.ready_replicas else WorkloadState.STARTING
        if obj.status is None:
            return WorkloadState.QUEUED
        if obj.status.succeeded:
            return WorkloadState.SUCCEEDED
        if obj.status.failed:
            return WorkloadState.FAILED
        return WorkloadState.RUNNING if obj.status.active else WorkloadState.QUEUED

    def cancel(self, workload: Workload) -> None:
        try:
            obj = self._read(workload)
        except ObjectMissing:
            return
        if not obj.metadata.uid:
            raise KubernetesError("Cannot delete a Kubernetes object without a UID")
        delete = self.batch.delete_namespaced_job if workload.spec.type == "training" else self.apps.delete_namespaced_deployment
        try:
            delete(workload_name(workload), workload.spec.namespace,
                   body=client.V1DeleteOptions(preconditions=client.V1Preconditions(uid=obj.metadata.uid),
                                               propagation_policy="Foreground"),
                   _request_timeout=5)
        except ApiException as error:
            if error.status != 404:
                raise KubernetesError("Kubernetes deletion failed") from error
        except HTTPError as error:
            raise KubernetesError("Kubernetes connection failed") from error

    def logs(self, workload: Workload) -> list[str]:
        self._read(workload)
        try:
            pods = self.core.list_namespaced_pod(
                workload.spec.namespace, label_selector=f"{LABEL}={workload.id}",
                limit=20, _request_timeout=5,
            )
            names = [pod.metadata.name for pod in pods.items
                     if pod.metadata and pod.metadata.name
                     and (pod.metadata.labels or {}).get(LABEL) == str(workload.id)]
            if not names:
                return []
            text = self.core.read_namespaced_pod_log(
                sorted(names)[0], workload.spec.namespace, container="workload",
                tail_lines=1000, limit_bytes=65536, _request_timeout=5,
            )
            return str(text).splitlines()[-1000:]
        except (ApiException, HTTPError) as error:
            raise KubernetesError("Kubernetes logs unavailable") from error

    def close(self) -> None:
        self.api_client.close()  # type: ignore[no-untyped-call]

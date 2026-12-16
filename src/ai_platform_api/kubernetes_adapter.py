"""Run workloads on the configured Kubernetes cluster with the official Python client.

What gets created
-----------------
    training  -> batch/v1 Job         runs one pod to completion (backoff_limit=0: no retries)
    inference -> apps/v1 Deployment   keeps one replica running until deleted

Both are CPU-only placeholders (``echo`` / ``sleep`` inside WORKLOAD_IMAGE). They
exercise the full lifecycle (create, observe, cancel, read logs) without loading a
model. Later weeks replace ``_job`` / ``_deployment`` with real training/serving
manifests (RayJob, vLLM...). The service layer above does not need to change.

How the Kubernetes Python client works
--------------------------------------
* ``config.load_kube_config`` reads a kubeconfig file (the one kubectl uses) and
  fills a ``client.Configuration``: API-server URL, CA certificate and credentials
  (a token, a client certificate, or an exec plugin such as ``aws eks get-token``).
* ``client.ApiClient(configuration)`` owns an HTTP connection pool (urllib3).
* ``BatchV1Api`` / ``AppsV1Api`` / ``CoreV1Api`` are generated wrappers, one per
  Kubernetes API group + version. Each method is one REST call, e.g.
  ``create_namespaced_job(ns, body)`` -> ``POST /apis/batch/v1/namespaces/{ns}/jobs``.
* ``V1Job``, ``V1Deployment``, ``V1Container``... are generated model classes. The
  client serialises them into the same JSON you would write as YAML for kubectl.
* Every call is **synchronous**: it blocks its thread until the API server
  answers. That is acceptable because FastAPI runs our sync handlers and
  background tasks on a worker-thread pool, never on the event loop.
* Failures come in two families, both translated by ``_call`` below:
    ``ApiException``                  the API server answered with an error status
                                      (403 forbidden, 404 not found, 409 conflict...)
    ``urllib3.exceptions.HTTPError``  no usable answer (DNS, refused, TLS, timeout)

Safety rules: why the name, label, annotation and UID checks exist
------------------------------------------------------------------
* Deterministic name ``workload-<uuid>``: retrying a create can never make a second
  object; Kubernetes answers 409 Conflict instead, and we adopt the existing one.
* Label ``ai-platform/workload-id`` + annotation ``ai-platform/spec-digest``:
  before adopting, reporting on or deleting an object with our name, we confirm
  that *this* workload created it with *this* spec. A same-named object made by
  someone else is never touched.
* Delete with a UID precondition: if the object was deleted and re-created between
  our read and our delete, the API server refuses (409) instead of deleting the
  newcomer.
"""

# hashlib.sha256 + json.dumps(sort_keys=True) -> a stable fingerprint of the spec.
# sort_keys makes {"a":1,"b":2} and {"b":2,"a":1} hash identically.
import hashlib
import json

# Callable types the "any SDK method" parameter of _call.
from collections.abc import Callable

# Any: the SDK returns either a V1Job or a V1Deployment from the same code path.
# Self: return type of the alternative constructor from_settings().
from typing import Any, Self

# client: generated API classes (BatchV1Api...) and models (V1Job...).
# config: helpers that load kubeconfig files or in-cluster service-account tokens.
from kubernetes import client, config

# Raised when the API server returns a non-2xx HTTP status.
from kubernetes.client.exceptions import ApiException

# Base class of urllib3's network errors: connection refused, DNS failure, TLS
# failure, read/connect timeout. The Kubernetes client is built on urllib3.
from urllib3.exceptions import HTTPError

from ai_platform_api.config import Settings
from ai_platform_api.domain import Workload, WorkloadState

# Label: identifies the owning workload. Labels are indexed by the API server and
# usable in selectors, which is how logs() finds this workload's pods.
LABEL = "ai-platform/workload-id"
# Annotation: spec fingerprint. Annotations hold arbitrary metadata and are not
# indexed, so they are fine for long values such as a 64-character hex digest.
DIGEST = "ai-platform/spec-digest"
# Container name inside the pod template; needed when reading logs.
CONTAINER = "workload"

# Upper bound on each API call (connect + read). Without it a hung API server could
# block a worker thread, and the database row lock it holds, indefinitely.
REQUEST_TIMEOUT_SECONDS = 5
# Log reads are bounded so one chatty pod cannot exhaust API memory.
LOG_TAIL_LINES = 1000
LOG_LIMIT_BYTES = 64 * 1024


class KubernetesError(Exception):
    """A Kubernetes operation failed. Stored intent stays pending and can be retried."""


class ObjectMissing(KubernetesError):
    """HTTP 404: the object (or its namespace) does not exist."""


class KubernetesConflict(KubernetesError):
    """HTTP 409: an object with this name already exists, or a precondition failed."""


def workload_name(workload: Workload) -> str:
    """Deterministic object name. Always 45 characters, within Kubernetes' 63 limit."""
    return f"workload-{workload.id}"


def spec_digest(workload: Workload) -> str:
    """SHA-256 of the canonical JSON spec, stored on the object as an annotation."""
    encoded = json.dumps(workload.spec.model_dump(mode="json"), sort_keys=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _call(action: str, method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call one SDK method with a timeout and translate its errors.

    Every Kubernetes request in this module goes through here, so the timeout and
    error handling are defined once. Callers catch the specific subclasses they
    can handle (ObjectMissing, KubernetesConflict) and let the rest propagate.
    """
    try:
        # _request_timeout is the SDK's per-request (connect + read) timeout.
        return method(*args, _request_timeout=REQUEST_TIMEOUT_SECONDS, **kwargs)
    except ApiException as error:
        message = f"Kubernetes {action} failed: HTTP {error.status} {error.reason or ''}".rstrip()
        if error.status == 404:
            raise ObjectMissing(message) from error
        if error.status == 409:
            raise KubernetesConflict(message) from error
        raise KubernetesError(message) from error
    except HTTPError as error:
        # `from error` keeps the original exception as __cause__ for tracebacks/logs,
        # while API clients only see our short, credential-free message.
        raise KubernetesError(f"Kubernetes {action} failed: API server unreachable") from error


class KubernetesAdapter:
    """The four operations the service needs: ensure, state, cancel, logs."""

    def __init__(self, api_client: client.ApiClient, image: str) -> None:
        # All three API wrappers share one ApiClient, so one connection pool.
        self.api_client = api_client
        self.batch = client.BatchV1Api(api_client)  # Jobs
        self.apps = client.AppsV1Api(api_client)  # Deployments
        self.core = client.CoreV1Api(api_client)  # Pods and pod logs
        self.image = image

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        """Connect to the cluster selected by KUBECONFIG + KUBE_CONTEXT."""
        # A private Configuration object. Without client_configuration=...,
        # load_kube_config would modify the SDK's process-wide default instead.
        configuration = client.Configuration()
        config.load_kube_config(  # type: ignore[no-untyped-call]
            config_file=settings.kubeconfig,
            context=settings.kube_context,
            client_configuration=configuration,
        )
        # Disable urllib3's hidden automatic retries. Our retry story is explicit:
        # failed intent stays in PostgreSQL and process()/recover() run it again.
        configuration.retries = 0
        return cls(client.ApiClient(configuration), settings.workload_image)

    # ------------------------------------------------------------------ operations

    def ensure(self, workload: Workload) -> None:
        """Create the Job/Deployment, or verify that our earlier attempt created it."""
        if workload.spec.resources.gpu:
            raise KubernetesError("Placeholder workloads support CPU only")
        namespace = workload.spec.namespace
        try:
            if workload.spec.type == "training":
                _call("create Job", self.batch.create_namespaced_job, namespace, self._job(workload))
            else:
                _call("create Deployment", self.apps.create_namespaced_deployment,
                      namespace, self._deployment(workload))
        except KubernetesConflict:
            # 409 on create: an object with our deterministic name exists. Usually a
            # previous attempt created it but crashed before recording success.
            # _read() adopts it only if label and spec digest prove it is ours.
            self._read(workload)

    def state(self, workload: Workload) -> WorkloadState:
        """Map the object's Kubernetes status onto a WorkloadState."""
        status = self._read(workload).status
        if workload.spec.type == "inference":
            # A Deployment is usable once one replica passes its readiness check.
            return WorkloadState.READY if status and status.ready_replicas else WorkloadState.STARTING
        # Job status fields are pod counts; None means the Job controller has not
        # reported on this Job yet.
        if status is None:
            return WorkloadState.QUEUED
        if status.succeeded:
            return WorkloadState.SUCCEEDED
        if status.failed:
            return WorkloadState.FAILED
        return WorkloadState.RUNNING if status.active else WorkloadState.QUEUED

    def cancel(self, workload: Workload) -> None:
        """Delete our object. Deleting something already gone counts as success."""
        try:
            obj = self._read(workload)
        except ObjectMissing:
            return
        if not obj.metadata.uid:
            raise KubernetesError("Cannot delete a Kubernetes object without a UID")
        if workload.spec.type == "training":
            action, delete = "delete Job", self.batch.delete_namespaced_job
        else:
            action, delete = "delete Deployment", self.apps.delete_namespaced_deployment
        options = client.V1DeleteOptions(
            # Delete only the exact object we just read (see module docstring).
            preconditions=client.V1Preconditions(uid=obj.metadata.uid),
            # Foreground: the object is removed only after the pods it owns are deleted, so
            # "object missing" really means nothing is still running.
            propagation_policy="Foreground",
        )
        try:
            _call(action, delete, workload_name(workload), workload.spec.namespace, body=options)
        except ObjectMissing:
            return

    def logs(self, workload: Workload) -> list[str]:
        """Return up to LOG_TAIL_LINES recent lines from one of this workload's pods."""
        self._read(workload)  # Ownership check before exposing any pod output.
        namespace = workload.spec.namespace
        pods = _call("list pods", self.core.list_namespaced_pod, namespace,
                     label_selector=f"{LABEL}={workload.id}", limit=20)
        # The selector already filters by label; re-checking guards against a
        # misbehaving API proxy returning pods we did not ask for.
        names = sorted(
            pod.metadata.name for pod in pods.items
            if pod.metadata and pod.metadata.name
            and (pod.metadata.labels or {}).get(LABEL) == str(workload.id)
        )
        if not names:
            return []  # Object exists but its pod has not been scheduled yet.
        # A Job has one pod (no retries); a Deployment may briefly have two during
        # a restart. Sorting makes the choice deterministic.
        text = _call("read logs", self.core.read_namespaced_pod_log, names[0], namespace,
                     container=CONTAINER, tail_lines=LOG_TAIL_LINES, limit_bytes=LOG_LIMIT_BYTES)
        return str(text).splitlines()[-LOG_TAIL_LINES:]

    def close(self) -> None:
        """Close the HTTP connection pool."""
        self.api_client.close()  # type: ignore[no-untyped-call]

    # --------------------------------------------------------------------- helpers

    def _read(self, workload: Workload) -> Any:
        """Read our Job/Deployment and verify it belongs to this workload + spec."""
        name, namespace = workload_name(workload), workload.spec.namespace
        if workload.spec.type == "training":
            obj = _call("read Job", self.batch.read_namespaced_job, name, namespace)
        else:
            obj = _call("read Deployment", self.apps.read_namespaced_deployment, name, namespace)
        if obj.metadata is None or (obj.metadata.labels or {}).get(LABEL) != str(workload.id):
            raise KubernetesError("Kubernetes object belongs to another workload")
        if (obj.metadata.annotations or {}).get(DIGEST) != spec_digest(workload):
            raise KubernetesError("Kubernetes object has a different specification")
        return obj

    def _metadata(self, workload: Workload) -> client.V1ObjectMeta:
        """Name + ownership label + spec digest, shared by Job and Deployment."""
        return client.V1ObjectMeta(
            name=workload_name(workload),
            labels={LABEL: str(workload.id)},
            annotations={DIGEST: spec_digest(workload)},
        )

    def _pod_template(self, workload: Workload, command: str, restart_policy: str) -> client.V1PodTemplateSpec:
        """The pod blueprint the Job/Deployment controller stamps out."""
        container = client.V1Container(
            name=CONTAINER,
            image=self.image,
            command=["sh", "-c", command],
            # requests: what the scheduler reserves on a node.
            # limits: hard ceiling. CPU is throttled; memory above it is OOM-killed.
            # Equal values give the pod the "Guaranteed" QoS class.
            resources=client.V1ResourceRequirements(
                requests={"cpu": "100m", "memory": "32Mi"},
                limits={"cpu": "100m", "memory": "32Mi"},
            ),
        )
        return client.V1PodTemplateSpec(
            # The label is copied onto every pod, so logs() can find them.
            metadata=client.V1ObjectMeta(labels={LABEL: str(workload.id)}),
            spec=client.V1PodSpec(containers=[container], restart_policy=restart_policy),
        )

    def _job(self, workload: Workload) -> client.V1Job:
        # restart_policy="Never" + backoff_limit=0: a failed pod marks the Job
        # failed immediately. Retrying is a platform decision, not a hidden one.
        template = self._pod_template(workload, "echo W03-placeholder", "Never")
        return client.V1Job(
            api_version="batch/v1", kind="Job", metadata=self._metadata(workload),
            spec=client.V1JobSpec(template=template, backoff_limit=0),
        )

    def _deployment(self, workload: Workload) -> client.V1Deployment:
        # Deployments require restart_policy="Always": they exist to keep pods up.
        template = self._pod_template(workload, "echo W03-placeholder; sleep 3600", "Always")
        return client.V1Deployment(
            api_version="apps/v1", kind="Deployment", metadata=self._metadata(workload),
            spec=client.V1DeploymentSpec(
                replicas=1,
                template=template,
                # The selector tells the Deployment which pods it owns; it must
                # match the template's labels.
                selector=client.V1LabelSelector(match_labels={LABEL: str(workload.id)}),
            ),
        )

"""Describe what a workload *is*, with no database, HTTP or Kubernetes code.

How Pydantic works here
-----------------------
Each class below subclasses ``pydantic.BaseModel``. The annotated attributes are
*fields*. When an instance is built, either ``InferenceSpec(name=...)`` or
``InferenceSpec.model_validate(json_dict)``, Pydantic's compiled core:

1. checks every field against its type and constraints (``Field(min_length=1)``),
2. converts compatible input where allowed (e.g. a UUID string -> ``uuid.UUID``),
3. runs custom ``@field_validator`` functions,
4. collects *all* problems and raises one ``ValidationError`` listing them.

FastAPI calls the same machinery for request bodies, which is why a bad POST
returns 422 with a per-field error list without any code of ours running.
``model_dump(mode="json")`` goes the other way: model -> JSON-safe dict, used to
store specs in PostgreSQL.

What this module deliberately does NOT decide
---------------------------------------------
Whether a *valid* request is *allowed* (which models, namespaces, buckets, GPUs)
is platform policy, checked in validation.py. Shape here, permission there.
"""

# StrEnum members are real strings: WorkloadState.RUNNING == "RUNNING" is True, so
# they can be written to a text column or JSON without conversion.
from enum import StrEnum

# Literal["a", "b"] restricts a field to exactly those values.
from typing import Literal

# urlsplit("s3://bucket/key") -> scheme="s3", netloc="bucket", path="/key".
from urllib.parse import urlsplit

# UUID is the type; uuid4() generates a random 122-bit identifier.
from uuid import UUID, uuid4

# BaseModel  - base class that provides validation and serialisation.
# ConfigDict - typed dictionary of model-wide options.
# Field      - per-field constraints and defaults.
# field_validator - decorator registering a custom check for named fields.
from pydantic import BaseModel, ConfigDict, Field, field_validator


class DomainModel(BaseModel):
    """Shared rules: reject unknown fields and prevent changes after validation."""

    # extra="forbid": an unexpected key such as "allowed_models" in a request is an
    #   error, not silently ignored. Clients cannot smuggle in policy fields.
    # frozen=True: instances are immutable (and hashable). Once validated, a spec
    #   cannot be modified into an invalid state later.
    model_config = ConfigDict(extra="forbid", frozen=True)


class ResourceRequest(DomainModel):
    """Requested GPU count; zero means this request does not need a GPU."""

    # strict=True rejects conversions such as "1" or True to the integer 1.
    gpu: int = Field(default=0, ge=0, strict=True)


class DatasetRef(DomainModel):
    """Point to dataset files and their manifest, rather than loading the data."""

    uri: str
    manifest_uri: str
    format: Literal["parquet", "csv", "jsonl"]
    # This is a version label, not a verified S3 object version or content hash.
    version: str = Field(min_length=1)

    # Pydantic runs this same check for both location fields during construction.
    @field_validator("uri", "manifest_uri")
    @classmethod
    def validate_s3_uri(cls, value: str) -> str:
        """Check URI shape only; bucket permissions are checked by policy."""
        # s3://datasets/public/demo/ -> netloc="datasets", path="/public/demo/"
        parts = urlsplit(value)
        if not value.startswith("s3://"):
            raise ValueError("dataset location must start with s3://")
        if not parts.netloc or not parts.path.strip("/"):
            raise ValueError("dataset location needs a bucket and key")
        if parts.query or parts.fragment:
            raise ValueError("dataset location cannot contain a query or fragment")
        if "@" in parts.netloc or ":" in parts.netloc:
            raise ValueError("dataset location cannot contain credentials or a port")
        if any(char.isspace() for char in value):
            raise ValueError("dataset location cannot contain whitespace")
        # A validator must return the value that Pydantic should store.
        return value


class InferenceSpec(DomainModel):
    """Request a model deployment for generation or classification."""

    # The discriminator: the literal value tells Pydantic/FastAPI which spec class
    # to build for an incoming JSON object (see Workload.spec below).
    type: Literal["inference"]
    name: str = Field(min_length=1)
    namespace: str = Field(min_length=1)
    model: str = Field(min_length=1)
    task: Literal["generation", "classification"] = "generation"
    # Construct a default ResourceRequest for each spec when resources is omitted.
    resources: ResourceRequest = Field(default_factory=ResourceRequest)


class TrainingSpec(DomainModel):
    """Request training using a named recipe and a versioned dataset reference."""

    type: Literal["training"]
    name: str = Field(min_length=1)
    namespace: str = Field(min_length=1)
    model: str = Field(min_length=1)
    recipe: str = Field(min_length=1)  # Identifies the training procedure to use.
    dataset: DatasetRef
    resources: ResourceRequest = Field(default_factory=ResourceRequest)


# A type alias: wherever WorkloadSpec appears, either spec type is accepted.
WorkloadSpec = InferenceSpec | TrainingSpec


class WorkloadState(StrEnum):
    """Lifecycle states. Kubernetes observations are mapped onto these names."""

    ACCEPTED = "ACCEPTED"  # Intent stored in PostgreSQL; nothing in Kubernetes yet.
    QUEUED = "QUEUED"  # Job object exists; no pod running yet.
    STARTING = "STARTING"  # Deployment exists; no replica ready yet.
    RUNNING = "RUNNING"  # Job has an active pod.
    READY = "READY"  # Deployment has at least one ready replica.
    SUCCEEDED = "SUCCEEDED"  # Job finished successfully.
    FAILED = "FAILED"  # Job failed, or the backend object disappeared unexpectedly.
    CANCELLED = "CANCELLED"  # Cancellation requested and the backend object is gone.


# States that never change again. The service skips them when processing, and
# recovery never selects them. frozenset: immutable, with fast `in` checks.
TERMINAL_STATES = frozenset({WorkloadState.SUCCEEDED, WorkloadState.FAILED, WorkloadState.CANCELLED})


class Workload(DomainModel):
    """Wrap requested intent with an identity and its recorded lifecycle state."""

    # Call uuid4 for each new record when an ID is not supplied.
    id: UUID = Field(default_factory=uuid4)
    # discriminator="type": read spec["type"] first, then validate against only
    # the matching class. Errors are clearer and parsing is faster than trying
    # each member of the union in turn.
    spec: WorkloadSpec = Field(discriminator="type")
    # This default labels a local record; constructing it does not submit a job.
    state: WorkloadState = WorkloadState.ACCEPTED

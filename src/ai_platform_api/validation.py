"""Decide whether a well-formed spec is *allowed* on this platform.

domain.py answers "is this a valid workload?" (shape and types). This module
answers "may this caller run it here?" using trusted platform configuration that
clients never supply: allowed models, namespaces, dataset buckets and GPU limits.

The function is *pure*: no I/O, no clock, no globals. The same spec and policy
always give the same answer, which makes it trivial to unit-test and safe to call
before anything is written to the database.
"""

# @dataclass(frozen=True) gives an immutable value object. It is a plain dataclass,
# not a Pydantic model: policy comes from our own configuration (config.py), not
# from untrusted input, so it needs no input validation.
from dataclasses import dataclass

# Re-parse the (already shape-validated) S3 URI to compare bucket and key prefix.
from urllib.parse import urlsplit

# TrainingSpec is needed for the isinstance() check: only training has datasets.
from ai_platform_api.domain import TrainingSpec, WorkloadSpec


@dataclass(frozen=True)
class WorkloadPolicy:
    """Trusted configuration, supplied by the platform rather than the client.

    frozen=True prevents field reassignment; frozensets and tuples keep the
    collections themselves fixed as well.
    """

    max_gpu: int
    allowed_models: frozenset[str]
    allowed_namespaces: frozenset[str]
    # Each pair is an exact bucket name and an allowed key prefix.
    dataset_locations: tuple[tuple[str, str], ...]


def validate_policy(spec: WorkloadSpec, policy: WorkloadPolicy) -> None:
    """Return normally when permitted; raise ValueError otherwise. No I/O."""
    # The domain model already checked that GPU count is a nonnegative integer.
    # This is the separate decision about how many this platform permits.
    if spec.resources.gpu > policy.max_gpu:
        raise ValueError("GPU request exceeds policy maximum")
    if spec.model not in policy.allowed_models:
        raise ValueError("model is not allowed")
    if spec.namespace not in policy.allowed_namespaces:
        raise ValueError("namespace is not allowed")
    if isinstance(spec, TrainingSpec):
        # Inference has no dataset. Training must allow BOTH the data and manifest.
        _validate_dataset_location(spec.dataset.uri, policy)
        _validate_dataset_location(spec.dataset.manifest_uri, policy)


def _validate_dataset_location(uri: str, policy: WorkloadPolicy) -> None:
    """Check a validated S3 URI against allowed bucket/prefix pairs."""
    # The leading slash belongs to URI syntax, not the S3 object key.
    parts = urlsplit(uri)
    key = parts.path.removeprefix("/")

    for bucket, prefix in policy.dataset_locations:
        if parts.netloc != bucket:
            continue

        # Match a key boundary: public/demo-evil must not match public/demo.
        # An empty prefix deliberately permits any key in the matched bucket.
        prefix = prefix.rstrip("/")
        if not prefix or key == prefix or key.startswith(prefix + "/"):
            return

    # No match, including an empty allowlist, means access is denied.
    raise ValueError("dataset URI is outside allowed buckets/prefixes")

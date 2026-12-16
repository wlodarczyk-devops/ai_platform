"""Read every runtime setting in one place, once, at startup.

Why a dedicated module?
-----------------------
Previously ``os.environ[...]`` lookups were spread over database.py,
kubernetes_adapter.py and service.py. A missing variable then failed with a bare
``KeyError: 'KUBE_CONTEXT'`` deep inside startup, and only the *first* missing
name was reported. Here all settings are read together, every missing name is
listed in one clear error, and the rest of the code receives a plain typed object
instead of reaching into the environment itself. Tests can build ``Settings(...)``
directly without touching environment variables at all.

Where values come from (highest priority first)
-----------------------------------------------
1. Variables already present in the process environment: exported in your shell,
   or set by a container runtime / Kubernetes ``env:`` / systemd / CI.
2. A ``.env`` file in the current working directory (local development).

``python-dotenv`` copies ``KEY=value`` lines from ``.env`` into ``os.environ``.
With its default ``override=False`` it never replaces a variable that is already
set, so a one-off ``WORKLOAD_NAMESPACE=test fastapi run`` beats the file.
"""

# logging is the standard library's logging framework. configure_logging() below
# attaches one console handler to the *root* logger; every module-level
# ``logging.getLogger(__name__)`` logger in this package forwards ("propagates")
# its records up to that root handler.
import logging

# os.environ is the process environment: a str -> str mapping that the operating
# system gives every process when it starts.
import os

# @dataclass writes __init__, __repr__ and __eq__ for us from the annotated
# fields. field(repr=False) excludes a single field from the generated __repr__.
from dataclasses import dataclass, field

# Self (PEP 673) means "an instance of whichever class this method was called on".
# It types alternative constructors like Settings.from_env() without repeating
# the class name as a string.
from typing import Self

# load_dotenv(path) parses a .env file and inserts its values into os.environ.
# A missing file is silently ignored, which is what we want in containers.
from dotenv import load_dotenv

# The platform policy is derived from settings, so Settings knows how to build it.
from ai_platform_api.validation import WorkloadPolicy


class ConfigError(Exception):
    """Startup cannot continue: required settings are missing."""


# Every variable the application cannot run without. Checking them all up front
# means one run of the app tells you everything that is missing, not one at a time.
REQUIRED = (
    "DATABASE_URL",
    "DATABASE_USER",
    "DATABASE_PASSWORD",
    "KUBECONFIG",
    "KUBE_CONTEXT",
    "WORKLOAD_IMAGE",
    "WORKLOAD_NAMESPACE",
    "ALLOWED_MODELS",
    "DATASET_BUCKET",
    "DATASET_PREFIX",
)


# frozen=True turns attribute assignment (settings.tenant = "x") into an error, so
# nothing can silently change configuration after startup.
@dataclass(frozen=True)
class Settings:
    # --- PostgreSQL --------------------------------------------------------
    # Host/port/database/TLS only, e.g. postgresql://host:5432/ai_platform?sslmode=require
    # Credentials are kept out of the URL (see database.py for why).
    database_url: str
    database_user: str
    # repr=False keeps the password out of repr(settings), and therefore out of
    # logs, tracebacks and debugger output that print this object.
    database_password: str = field(repr=False)

    # --- Kubernetes ----------------------------------------------------------
    # The same kubeconfig file kubectl uses: API-server address, CA certificate
    # and credentials. kube_context picks one cluster+user entry inside it.
    kubeconfig: str
    kube_context: str
    # Image for the placeholder containers. Server-side configuration on purpose:
    # API clients must never choose which image runs in the cluster.
    workload_image: str

    # --- Policy: what API clients are allowed to request ----------------------
    workload_namespace: str
    allowed_models: frozenset[str]
    dataset_bucket: str
    dataset_prefix: str

    # --- Tenant ------------------------------------------------------------------
    # Rows are partitioned by this value. It is a local fixture, NOT authentication:
    # every caller of this process acts as the same tenant.
    tenant: str = "local"

    @classmethod
    def from_env(cls, env_file: str = ".env") -> Self:
        """Load .env (if present), check required names, then build Settings."""
        load_dotenv(env_file)

        # `not os.environ.get(name)` treats an empty value the same as a missing one:
        # DATABASE_URL= (empty) is never a usable setting.
        missing = [name for name in REQUIRED if not os.environ.get(name)]
        if missing:
            raise ConfigError("Missing required settings: " + ", ".join(missing))

        env = os.environ
        return cls(
            database_url=env["DATABASE_URL"],
            database_user=env["DATABASE_USER"],
            database_password=env["DATABASE_PASSWORD"],
            kubeconfig=env["KUBECONFIG"],
            kube_context=env["KUBE_CONTEXT"],
            workload_image=env["WORKLOAD_IMAGE"],
            workload_namespace=env["WORKLOAD_NAMESPACE"],
            # "a, b,,c" -> {"a", "b", "c"}: trim spaces and drop empty entries.
            allowed_models=frozenset(
                name.strip() for name in env["ALLOWED_MODELS"].split(",") if name.strip()
            ),
            dataset_bucket=env["DATASET_BUCKET"],
            dataset_prefix=env["DATASET_PREFIX"],
            tenant=env.get("LOCAL_TENANT", "local"),
        )

    def policy(self) -> WorkloadPolicy:
        """Translate settings into the trusted policy checked on every create."""
        return WorkloadPolicy(
            # The current Kubernetes workloads are CPU-only placeholders, so the
            # platform permits no GPUs yet. Raise this when GPU manifests exist.
            max_gpu=0,
            allowed_models=self.allowed_models,
            allowed_namespaces=frozenset({self.workload_namespace}),
            dataset_locations=((self.dataset_bucket, self.dataset_prefix),),
        )


def configure_logging() -> None:
    """Print INFO and above from this package as ``time LEVEL logger: message``.

    basicConfig does nothing if the root logger already has handlers, so it is
    safe to call from both entry points (api.py lifespan and worker.py). Uvicorn
    configures only its own "uvicorn.*" loggers, so there is no duplicate output.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

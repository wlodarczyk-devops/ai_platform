"""One recovery pass from the command line: ``python -m ai_platform_api.worker``.

When is this needed?
--------------------
The API submits to Kubernetes in a background task *after* answering 202. If the
API process stops in between, or Kubernetes was unreachable, the row stays
ACCEPTED (or keeps cancel_requested=True). This command retries up to 100 such
rows once, using the same configuration and code path as the API, then exits.

``python -m package.module`` runs a module as a script. The
``if __name__ == "__main__"`` guard below means importing this module (e.g. from
tests) does not run it. A continuously running reconciler is planned for W04.
"""

from ai_platform_api.config import configure_logging
from ai_platform_api.service import WorkloadService


def main() -> None:
    configure_logging()
    service = WorkloadService.from_env()
    # try/finally: connections are closed even if recover() raises.
    try:
        print(f"Processed {service.recover()} pending workload intents")
    finally:
        service.close()


if __name__ == "__main__":
    main()

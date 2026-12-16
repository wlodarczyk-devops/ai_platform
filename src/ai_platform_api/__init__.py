"""AI Platform workload API.

Module map (read in this order to follow a request end to end)
---------------------------------------------------------------
    config.py              Reads every setting from the environment / .env, once.
    domain.py              Pydantic models: what a workload *is* (spec, state).
    validation.py          Platform policy: what a workload is *allowed* to be.
    models.py              SQLAlchemy mapping of the PostgreSQL ``workloads`` table.
    database.py            Builds the SQLAlchemy engine (connection pool).
    kubernetes_adapter.py  Creates, observes, deletes real Kubernetes Jobs/Deployments.
    service.py             Use cases: create, process, get, list, cancel, logs, recover.
    api.py                 FastAPI routes that call the service.
    worker.py              Command-line recovery pass that reuses the service.

Dependencies point one way only:
    api / worker -> service -> (database, models, kubernetes_adapter) -> config -> validation -> domain
Nothing imports api.py, so another entry point (a CLI, a queue consumer, a
reconciler loop) can reuse the service without touching HTTP code.
"""

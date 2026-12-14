"""Verify app lifetime and concrete configuration without external connections."""

from unittest.mock import MagicMock
from pathlib import Path

from fastapi_cli.cli import app as fastapi_cli
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from typer.testing import CliRunner

from ai_platform_api.api import app
from ai_platform_api.kubernetes_adapter import KubernetesAdapter
from ai_platform_api.service import WorkloadService


def test_lifespan_builds_service_and_closes_it(monkeypatch):
    service = MagicMock(spec=WorkloadService)
    build = MagicMock(return_value=service)
    monkeypatch.setattr(WorkloadService, "from_env", build)
    with TestClient(app) as api:
        build.assert_called_once_with()
        service.close.assert_not_called()
        assert api.get("/openapi.json").status_code == 200
    service.close.assert_called_once_with()


def test_fastapi_run_finds_project_entrypoint_without_starting_services(monkeypatch):
    server = MagicMock()
    monkeypatch.setattr("fastapi_cli.cli.uvicorn.run", server)
    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    result = CliRunner().invoke(fastapi_cli, ["run", "--host", "127.0.0.1", "--port", "8000"])
    assert result.exit_code == 0, result.output
    options = server.call_args.kwargs
    assert options["app"] == "ai_platform_api.api:app"
    assert options["host"] == "127.0.0.1" and options["port"] == 8000
    assert options["reload"] is False


def test_configuration_always_uses_kubernetes_and_plain_environment_values(monkeypatch):
    load = MagicMock()
    monkeypatch.setattr("ai_platform_api.service.load_dotenv", load)
    kubernetes = MagicMock(spec=KubernetesAdapter)
    connect = MagicMock(return_value=kubernetes)
    monkeypatch.setattr(KubernetesAdapter, "from_env", connect)
    monkeypatch.setattr("ai_platform_api.service.create_database_engine", lambda: create_engine("sqlite://"))
    for key, value in {
        "ALLOWED_MODELS": "first, second", "WORKLOAD_NAMESPACE": "ml",
        "DATASET_BUCKET": "datasets", "DATASET_PREFIX": "public/demo/",
    }.items():
        monkeypatch.setenv(key, value)

    def forbidden(*args, **kwargs):
        raise AssertionError("Configuration must not query SQL")

    monkeypatch.setattr(Engine, "connect", forbidden)
    service = WorkloadService.from_env()
    try:
        load.assert_called_once_with(".env")
        connect.assert_called_once_with()
        assert service.kubernetes is kubernetes
        assert service.policy.allowed_models == frozenset({"first", "second"})
        assert service.policy.allowed_namespaces == frozenset({"ml"})
        assert service.policy.dataset_locations == (("datasets", "public/demo/"),)
    finally:
        service.close()

"""Settings are read once from the environment, and failures name every missing value."""

from unittest.mock import MagicMock

import pytest
from sqlalchemy import event

from ai_platform_api.config import REQUIRED, ConfigError, Settings
from ai_platform_api.database import create_database_engine

ENVIRONMENT = {
    "DATABASE_URL": "postgresql://db.example/ai_platform?sslmode=require",
    "DATABASE_USER": "example-user",
    "DATABASE_PASSWORD": "password-with-@:/characters",
    "KUBECONFIG": "/test/kubeconfig",
    "KUBE_CONTEXT": "test-context",
    "WORKLOAD_IMAGE": "trusted-image:test",
    "WORKLOAD_NAMESPACE": "ml",
    "ALLOWED_MODELS": "first, second,,",
    "DATASET_BUCKET": "datasets",
    "DATASET_PREFIX": "public/demo/",
}


@pytest.fixture
def environment(monkeypatch):
    # Never read the developer's real .env during tests.
    monkeypatch.setattr("ai_platform_api.config.load_dotenv", MagicMock())
    for name in REQUIRED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("LOCAL_TENANT", raising=False)
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def test_settings_and_policy_come_from_plain_environment_values(environment):
    settings = Settings.from_env()
    assert settings.allowed_models == frozenset({"first", "second"})
    assert settings.tenant == "local"
    policy = settings.policy()
    assert policy.max_gpu == 0
    assert policy.allowed_namespaces == frozenset({"ml"})
    assert policy.dataset_locations == (("datasets", "public/demo/"),)


def test_all_missing_settings_are_reported_together(environment):
    environment.delenv("KUBE_CONTEXT")
    environment.setenv("DATABASE_USER", "")  # Empty counts as missing.
    with pytest.raises(ConfigError, match="DATABASE_USER, KUBE_CONTEXT"):
        Settings.from_env()


def test_password_is_hidden_from_repr(environment):
    assert "password-with" not in repr(Settings.from_env())


def test_dotenv_file_is_loaded(environment):
    from ai_platform_api import config
    Settings.from_env()
    config.load_dotenv.assert_called_once_with(".env")


def test_engine_passes_driver_arguments_without_connecting(environment):
    engine = create_database_engine(Settings.from_env())
    captured = {}

    def intercept(dialect, record, args, kwargs):
        captured.update(kwargs)
        assert args == []  # No duplicate positional conninfo argument.
        raise RuntimeError("Stopped before driver connection")

    event.listen(engine, "do_connect", intercept)
    try:
        with pytest.raises(RuntimeError, match="Stopped before driver connection"):
            engine.connect()
    finally:
        engine.dispose()
    assert captured["host"] == "db.example"
    assert captured["dbname"] == "ai_platform"
    assert captured["user"] == "example-user"
    assert captured["password"] == "password-with-@:/characters"
    assert captured["sslmode"] == "require"
    assert captured["connect_timeout"] == 5
    assert "row_factory" not in captured  # SQLAlchemy expects ordinary tuple rows.

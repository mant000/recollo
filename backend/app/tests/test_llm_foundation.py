from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.config import get_settings
from app.db import models  # noqa: F401
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.modules.llm.adapters import LLMCallResult
from app.modules.llm.adapters import LLMProviderError
from app.modules.ask import router as ask_router
from app.modules.llm import service as llm_service
from app.modules.tasks.models import Task
from app.modules.tasks.service import run_next_task
from app.modules.tokens.models import TokenUsage
from app.modules.llm.models import ModelConfig


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=str(tmp_path / "data"),
        session_secret="test-secret",
        max_file_size_mb=100,
        max_upload_count=20,
        total_storage_limit_gb=10,
    )


@pytest.fixture()
def client(db_session: Session, settings: Settings) -> Generator[TestClient, None, None]:
    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def init_admin(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/init",
        json={
            "email": "admin@example.com",
            "password": "admin-password",
            "display_name": "Admin",
        },
    )
    assert response.status_code == 200


def test_call_chat_completion_uses_settings_default_timeout(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, float] = {}

    class FakeAdapter:
        def chat(self, **kwargs):
            captured["timeout_seconds"] = kwargs["timeout_seconds"]
            return LLMCallResult(
                content="ok",
                provider="openai_compatible",
                model=kwargs["model"],
                latency_ms=1,
                prompt_tokens=5,
                completion_tokens=1,
                total_tokens=6,
                token_is_estimated=True,
            )

    monkeypatch.setattr(llm_service, "get_adapter", lambda provider: FakeAdapter())
    config = ModelConfig(
        provider="openai_compatible",
        name="Default Timeout",
        base_url="https://example.test/v1",
        model_name="timeout-model",
        is_active=True,
        is_local=False,
        price_config=None,
    )

    result = llm_service.call_chat_completion(
        config=config,
        messages=[{"role": "user", "content": "hello"}],
        settings=settings,
        max_tokens=8,
    )

    assert result.content == "ok"
    assert captured["timeout_seconds"] == settings.llm_default_timeout_seconds


def test_model_connection_success_records_token_usage(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)

    def fake_call_chat_completion(**kwargs):
        return LLMCallResult(
            content="ok",
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=42,
            prompt_tokens=7,
            completion_tokens=2,
            total_tokens=9,
            token_is_estimated=False,
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_call_chat_completion)
    created = client.post(
        "/api/v1/model-config",
        json={
            "provider": "openai_compatible",
            "name": "Test OpenAI Compatible",
            "base_url": "https://example.test/v1",
            "api_key": "secret-key",
            "model_name": "test-model",
            "context_window_tokens": 128000,
            "max_output_tokens": 4096,
            "is_active": True,
            "price_config": {"input_per_1k": "0.001", "output_per_1k": "0.002"},
        },
    )
    assert created.status_code == 200
    config = created.json()["config"]
    assert config["has_api_key"] is True
    assert config["context_window_tokens"] == 128000
    assert config["max_output_tokens"] == 4096
    assert "secret-key" not in str(config)

    tested = client.post(f"/api/v1/model-config/{config['id']}/test")
    assert tested.status_code == 200
    assert tested.json()["status"] == "succeeded"
    assert tested.json()["latency_ms"] == 42
    assert tested.json()["token_usage_id"]

    usage = db_session.scalar(select(TokenUsage))
    assert usage is not None
    assert usage.provider == "openai_compatible"
    assert usage.model == "test-model"
    assert usage.total_tokens == 9
    assert usage.success is True

    status = client.get("/api/v1/model-status")
    assert status.status_code == 200
    assert status.json()["available"] is True
    assert status.json()["latency_ms"] == 42
    assert status.json()["context_window_tokens"] == 128000

    usage_response = client.get("/api/v1/token-usage")
    assert usage_response.status_code == 200
    assert usage_response.json()["summary"]["total_tokens"] == 9


def test_failed_model_task_can_be_retried_by_worker(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)

    created = client.post(
        "/api/v1/model-config",
        json={
            "provider": "ollama",
            "name": "Local",
            "base_url": "http://localhost:11434",
            "model_name": "llama3",
            "is_active": True,
        },
    )
    assert created.status_code == 200
    config_id = created.json()["config"]["id"]

    def fail_call(**kwargs):
        raise LLMProviderError("provider_unreachable", "connection refused")

    monkeypatch.setattr(llm_service, "call_chat_completion", fail_call)
    failed = client.post(f"/api/v1/model-config/{config_id}/test")
    assert failed.status_code == 200
    assert failed.json()["status"] == "failed"
    task_id = failed.json()["task_id"]

    task = db_session.get(Task, task_id)
    assert task is not None
    assert task.status == "failed"
    assert task.error_code == "provider_unreachable"

    def success_call(**kwargs):
        return LLMCallResult(
            content="ok",
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=15,
            prompt_tokens=3,
            completion_tokens=1,
            total_tokens=4,
            token_is_estimated=True,
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", success_call)
    retried = client.post(f"/api/v1/tasks/{task_id}/retry")
    assert retried.status_code == 200

    run_next_task(db_session, settings=settings, worker_id="test-worker")
    db_session.commit()

    task = db_session.get(Task, task_id)
    assert task is not None
    assert task.status == "succeeded"
    assert task.retry_count == 1
    assert task.result["latency_ms"] == 15

    usage_items = db_session.scalars(select(TokenUsage).order_by(TokenUsage.created_at.asc())).all()
    assert len(usage_items) == 2
    assert usage_items[0].success is False
    assert usage_items[1].success is True


def test_default_prompt_configs_can_be_rendered(client: TestClient) -> None:
    init_admin(client)

    prompts = client.get("/api/v1/prompt-configs?prompt_type=question_understanding")
    assert prompts.status_code == 200
    items = prompts.json()["items"]
    assert len(items) == 1
    prompt_id = items[0]["id"]

    rendered = client.post(
        f"/api/v1/prompt-configs/{prompt_id}/test",
        json={"variables": {"query": "summarize the folder"}},
    )
    assert rendered.status_code == 200
    assert "summarize the folder" in rendered.json()["rendered_prompt"]


def test_admin_can_delete_model_config(client: TestClient) -> None:
    init_admin(client)
    created = client.post(
        "/api/v1/model-config",
        json={
            "provider": "doubao",
            "name": "Doubao",
            "base_url": "https://ark.cn-beijing.volces.com/api",
            "model_name": "doubao-seed-2-0-lite-260428",
            "is_active": True,
        },
    )
    assert created.status_code == 200
    config_id = created.json()["config"]["id"]

    deleted = client.delete(f"/api/v1/model-config/{config_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "id": config_id}

    configs = client.get("/api/v1/model-config")
    assert configs.status_code == 200
    assert configs.json()["configs"] == []


def test_raw_ask_calls_active_model_without_sources(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    created = client.post(
        "/api/v1/model-config",
        json={
            "provider": "openai_compatible",
            "name": "Raw",
            "base_url": "https://example.test/v1",
            "model_name": "raw-model",
            "is_active": True,
        },
    )
    assert created.status_code == 200

    def fake_call_chat_completion(**kwargs):
        assert kwargs["messages"][-1]["content"] == "hello"
        return LLMCallResult(
            content="raw hello",
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=25,
            prompt_tokens=5,
            completion_tokens=2,
            total_tokens=7,
            token_is_estimated=False,
        )

    monkeypatch.setattr(ask_router, "call_chat_completion", fake_call_chat_completion)

    response = client.post("/api/v1/ask/raw", json={"question": "hello"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"] == "raw hello"
    assert payload["status"] == "raw_model"
    assert payload["sources"] == []
    assert payload["source_markers"] == []
    assert payload["insufficient_evidence"] is True
    assert payload["assembled_context_summary"]["grounded_in_uploaded_files"] is False
    assert payload["token_usage"]["total_tokens"] == 7

    usage = db_session.scalar(select(TokenUsage).where(TokenUsage.mode == "raw_chat"))
    assert usage is not None
    assert usage.success is True
    assert usage.total_tokens == 7

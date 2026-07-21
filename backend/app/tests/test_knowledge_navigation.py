from collections.abc import Generator
import json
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
from app.modules.document_intelligence.runtime import wait_for_document_intelligence_idle
from app.modules.files.models import File
from app.modules.knowledge_navigation.models import RetrievalTrace
from app.modules.knowledge_navigation import service as navigation_service
from app.modules.llm.adapters import LLMCallResult
from app.modules.parsing.models import Chunk
from app.modules.tasks.service import run_next_task
from app.modules.tokens.models import TokenUsage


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


def create_active_model(client: TestClient) -> None:
    response = client.post(
        "/api/v1/model-config",
        json={
            "provider": "openai_compatible",
            "name": "Navigation",
            "base_url": "https://example.test/v1",
            "model_name": "navigation-model",
            "is_active": True,
        },
    )
    assert response.status_code == 200


def run_until_idle(db: Session, settings: Settings, *, limit: int = 10) -> None:
    for _ in range(limit):
        task = run_next_task(db, settings=settings, worker_id="test-worker")
        db.commit()
        if task is None:
            assert wait_for_document_intelligence_idle(timeout_seconds=10)
            db.expire_all()
            return
    raise AssertionError("Worker did not become idle.")


def test_search_returns_query_specific_attention_hints_and_trace_without_selected(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)
    uploaded_file_id: str | None = None

    def fake_call_chat_completion(**kwargs):
        system = kwargs["messages"][0]["content"].lower()
        if "文档理解卡" in system:
            return LLMCallResult(
                content=json.dumps(
                    {
                        "summary": "Alpha project pricing and renewal notes.",
                        "document_type": "note",
                        "topics": ["alpha", "pricing"],
                        "entities": [{"text": "Alpha", "type": "project"}],
                        "time_range": {},
                        "possible_questions": ["What does Alpha pricing say?"],
                        "high_value_sections": [{"chunk_index": 0, "label": "Alpha pricing", "reason": "Pricing terms."}],
                        "relationship_hints": [{"type": "same_topic", "hint": "Alpha commercial docs."}],
                        "authority_hint": "candidate",
                        "confidence": 0.74,
                    }
                ),
                provider=kwargs["config"].provider,
                model=kwargs["config"].model_name,
                latency_ms=8,
                prompt_tokens=10,
                completion_tokens=6,
                total_tokens=16,
                token_is_estimated=True,
            )
        if "问题理解" in system:
            return LLMCallResult(
                content=json.dumps(
                    {
                        "task_type": "ask",
                        "keywords": ["alpha", "pricing"],
                        "entities": [{"text": "Alpha", "type": "project"}],
                        "file_types": [],
                        "path_hints": [],
                        "output_goal": "answer",
                        "confidence": 0.83,
                    }
                ),
                provider=kwargs["config"].provider,
                model=kwargs["config"].model_name,
                latency_ms=7,
                prompt_tokens=9,
                completion_tokens=5,
                total_tokens=14,
                token_is_estimated=True,
            )
        if "知识导航" in system:
            assert uploaded_file_id is not None
            return LLMCallResult(
                content=json.dumps(
                    {
                        "hints": [
                            {
                                "file_id": uploaded_file_id,
                                "important_score": 0.93,
                                "confidence": 0.88,
                                "reason": "The model referenced a real file using file_id instead of hint_id.",
                                "selected": True,
                            },
                            {
                                "chunk_id": "not-a-real-chunk",
                                "important_score": 0.91,
                                "confidence": 0.8,
                                "reason": "This fictional chunk must not become a source.",
                                "selected": True,
                            },
                        ]
                    }
                ),
                provider=kwargs["config"].provider,
                model=kwargs["config"].model_name,
                latency_ms=11,
                prompt_tokens=12,
                completion_tokens=6,
                total_tokens=18,
                token_is_estimated=True,
            )
        raise AssertionError(f"Unexpected LLM call: {system}")

    monkeypatch.setattr(navigation_service.llm_service, "call_chat_completion", fake_call_chat_completion)

    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": "project/alpha/pricing.txt"},
        files=[("files", ("pricing.txt", b"Alpha pricing renewal is 120 USD per seat.", "text/plain"))],
    )
    assert upload.status_code == 200
    uploaded_file_id = upload.json()["files"][0]["id"]

    run_until_idle(db_session, settings)

    search = client.post(
        "/api/v1/search",
        json={"query": "What does Alpha pricing say?", "rerank": True, "include_trace": True},
    )
    assert search.status_code == 200
    payload = search.json()
    assert payload["trace_id"]
    assert payload["attention_hints"]
    assert "selected" not in json.dumps(payload)
    assert any(hint["target_type"] == "chunk" for hint in payload["attention_hints"])
    assert any(hint["source_ref"] and hint["source_ref"]["file_id"] == uploaded_file_id for hint in payload["attention_hints"])
    chunk_hint = next(hint for hint in payload["attention_hints"] if hint["target_type"] == "chunk")
    assert chunk_hint["source_ref"]["chunk_id"]
    assert chunk_hint["source_ref"]["ui_anchor"]["block_id"]

    trace_response = client.get(f"/api/v1/search/traces/{payload['trace_id']}")
    assert trace_response.status_code == 200
    trace_payload = trace_response.json()["trace"]
    assert trace_payload["rerank_result"]["status"] == "succeeded"
    assert trace_payload["scoring_details"]["unresolved_rerank_references"]
    assert "selected" not in json.dumps(trace_payload)

    trace = db_session.get(RetrievalTrace, payload["trace_id"])
    assert trace is not None
    assert trace.token_usage_id is not None
    assert db_session.scalar(select(TokenUsage).where(TokenUsage.mode == "navigation_rerank")) is not None


def test_search_falls_back_to_rule_signals_without_active_model(
    client: TestClient,
    db_session: Session,
    settings: Settings,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("root-note.txt", b"Roadmap budget mentions navigation quality.", "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]
    run_until_idle(db_session, settings)

    search = client.post(
        "/api/v1/search",
        json={"query": "navigation quality budget", "rerank": True, "include_trace": True},
    )
    assert search.status_code == 200
    payload = search.json()
    assert payload["attention_hints"]
    assert any(hint["target_type"] == "chunk" for hint in payload["attention_hints"])
    assert "selected" not in json.dumps(payload)

    trace = db_session.get(RetrievalTrace, payload["trace_id"])
    assert trace is not None
    assert trace.query_understanding["fallback_used"] is True
    assert trace.rerank_result["status"] == "skipped"
    assert trace.scoring_details["low_score_does_not_mean_exclusion"] is True

    file = db_session.get(File, file_id)
    chunk = db_session.scalar(select(Chunk).where(Chunk.file_id == file_id))
    assert file is not None
    assert chunk is not None
    assert any(hint["source_ref"] and hint["source_ref"].get("chunk_id") == chunk.id for hint in payload["attention_hints"])

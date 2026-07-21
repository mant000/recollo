from collections.abc import Generator
import json
from pathlib import Path
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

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
from app.modules.document_intelligence import service as intelligence_service
from app.modules.document_intelligence.models import DocumentIntelligenceCard
from app.modules.document_intelligence.models import FolderDocumentIntelligenceCard
from app.modules.document_intelligence.runtime import document_intelligence_concurrency_limit
from app.modules.document_intelligence.runtime import run_with_document_intelligence_model_limit
from app.modules.document_intelligence.runtime import wait_for_document_intelligence_idle
from app.modules.files.models import File
from app.modules.files.service import delete_file
from app.modules.llm.adapters import LLMCallResult
from app.modules.parsing.models import Chunk
from app.modules.tasks.models import Task
from app.modules.tasks.service import run_next_task
from app.modules.tasks.service import run_task_by_id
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


def create_active_model(client: TestClient) -> str:
    response = client.post(
        "/api/v1/model-config",
        json={
            "provider": "openai_compatible",
            "name": "Doc Intel",
            "base_url": "https://example.test/v1",
            "model_name": "doc-intel-model",
            "is_active": True,
            "price_config": {"input_per_1k": "0.001", "output_per_1k": "0.002"},
        },
    )
    assert response.status_code == 200
    return response.json()["config"]["id"]


def test_document_intelligence_concurrency_limit_uses_model_locality(settings: Settings) -> None:
    settings.document_intelligence_local_max_concurrency = 2
    settings.document_intelligence_cloud_max_concurrency = 5
    local_config = type("Config", (), {"is_local": True})()
    cloud_config = type("Config", (), {"is_local": False})()

    assert document_intelligence_concurrency_limit(config=local_config, settings=settings) == 2
    assert document_intelligence_concurrency_limit(config=cloud_config, settings=settings) == 5


def run_until_idle(db: Session, settings: Settings, *, limit: int = 10) -> None:
    for _ in range(limit):
        task = run_next_task(db, settings=settings, worker_id="test-worker")
        db.commit()
        if task is None:
            assert wait_for_document_intelligence_idle(timeout_seconds=10)
            db.expire_all()
            return
    raise AssertionError("Worker did not become idle.")


def test_parse_queues_document_intelligence_without_source_chunk_contract(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        combined_prompt = "\n".join(message["content"] for message in kwargs["messages"])
        assert "chunk_id" not in combined_prompt
        assert "source_chunks" not in combined_prompt
        return LLMCallResult(
            content=json.dumps(
                {
                    "card_markdown": "# 文档理解卡\n\n## 摘要\nA short project note with two useful sections.\n\n## 关键词\nRecollo, project\n\n## 建议重点阅读位置\nSee the cited source chunk.",
                }
            ),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=31,
            prompt_tokens=11,
            completion_tokens=7,
            total_tokens=18,
            token_is_estimated=False,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)

    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("notes.txt", b"hello recollo\n\nsecond paragraph", "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]

    run_until_idle(db_session, settings)

    file = db_session.get(File, file_id)
    assert file is not None
    assert file.file_status == "ready"
    assert file.convert_status == "succeeded"
    intelligence_task = db_session.scalar(
        select(Task).where(Task.file_id == file_id, Task.task_type == "document_intelligence")
    )
    assert intelligence_task is not None
    assert intelligence_task.status == "succeeded"
    assert intelligence_task.result["document_intelligence_mode"] == "batch_full_file"
    assert intelligence_task.result["filtered_chunk_count"] == 0

    card = db_session.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_id))
    assert card is not None
    assert card.status == "succeeded"
    assert "A short project note with two useful sections." in card.summary
    assert card.token_usage_id is not None
    assert card.high_value_sections == []
    chunk = db_session.scalar(select(Chunk).where(Chunk.file_id == file_id, Chunk.chunk_index == 0))
    assert chunk is not None

    usage = db_session.get(TokenUsage, card.token_usage_id)
    assert usage is not None
    assert usage.mode == "document_intelligence_reduce"
    assert usage.included_file_ids == [file_id]
    assert chunk.id in usage.included_chunk_ids

    debug = client.get(f"/api/v1/files/{file_id}/intelligence")
    assert debug.status_code == 200
    assert debug.json()["card"]["status"] == "succeeded"
    assert debug.json()["token_usage"]["mode"] == "document_intelligence_reduce"


def test_api_background_parse_task_continues_into_document_intelligence(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        return LLMCallResult(
            content=json.dumps(
                {
                    "summary": "A note that should become a knowledge card.",
                    "document_type": "note",
                    "topics": ["knowledge"],
                    "entities": [],
                    "time_range": {},
                    "possible_questions": [],
                    "high_value_sections": [{"chunk_index": 0, "label": "Opening", "reason": "The opening contains the note."}],
                    "relationship_hints": [],
                    "authority_hint": "candidate",
                    "confidence": 0.8,
                }
            ),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=15,
            prompt_tokens=6,
            completion_tokens=5,
            total_tokens=11,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)

    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("api-background.txt", b"knowledge-ready text", "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]
    parse_task_id = upload.json()["tasks"][0]["id"]

    run_task_by_id(parse_task_id, settings=settings, worker_id="test-api-upload", bind=db_session.get_bind())
    assert wait_for_document_intelligence_idle(timeout_seconds=10)
    db_session.expire_all()

    parse_task = db_session.get(Task, parse_task_id)
    assert parse_task is not None
    assert parse_task.status == "succeeded"
    intelligence_task = db_session.scalar(
        select(Task).where(Task.file_id == file_id, Task.task_type == "document_intelligence")
    )
    assert intelligence_task is not None
    assert intelligence_task.status == "succeeded"
    card = db_session.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_id))
    assert card is not None
    assert card.status == "succeeded"
    file = db_session.get(File, file_id)
    assert file is not None
    assert file.metadata_["intelligence_status"] == "succeeded"


def test_document_intelligence_model_calls_respect_cloud_concurrency_limit(settings: Settings) -> None:
    settings.document_intelligence_cloud_max_concurrency = 2
    lock = threading.Lock()
    active_calls = 0
    peak_calls = 0
    call_count = 0

    cloud_config = type("Config", (), {"is_local": False})()

    def fake_call() -> None:
        nonlocal active_calls, peak_calls, call_count
        with lock:
            active_calls += 1
            peak_calls = max(peak_calls, active_calls)
        time.sleep(0.12)
        with lock:
            active_calls -= 1
            call_count += 1
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [
            executor.submit(
                run_with_document_intelligence_model_limit,
                config=cloud_config,
                settings=settings,
                call=fake_call,
            )
            for _ in range(4)
        ]
        for future in futures:
            future.result()

    assert call_count == 4
    assert peak_calls == 2


def test_document_intelligence_refreshes_folder_level_card_after_files_succeed(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        return LLMCallResult(
            content=json.dumps(
                {
                    "card_markdown": "# Document Intelligence Card\n\n## Summary\nA navigation card.",
                    "document_type": "note",
                    "topics": ["navigation"],
                    "entities": [],
                    "time_range": {},
                    "possible_questions": [],
                    "high_value_sections": [],
                    "relationship_hints": [],
                    "authority_hint": "candidate",
                    "confidence": 0.7,
                }
            ),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=7,
            prompt_tokens=5,
            completion_tokens=4,
            total_tokens=9,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)

    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["cohort/a.txt", "cohort/b.txt"]},
        files=[
            ("files", ("a.txt", b"file a content", "text/plain")),
            ("files", ("b.txt", b"file b content", "text/plain")),
        ],
    )
    assert upload.status_code == 200
    folder_id = upload.json()["files"][0]["folder_id"]

    run_until_idle(db_session, settings, limit=20)

    folder_card = db_session.scalar(
        select(FolderDocumentIntelligenceCard).where(FolderDocumentIntelligenceCard.folder_node_id == folder_id)
    )
    assert folder_card is not None
    assert folder_card.status == "succeeded"
    assert folder_card.file_count == 2
    assert folder_card.manifest is not None
    assert folder_card.manifest["file_count"] == 2
    assert len(folder_card.manifest["files"]) == 2
    assert folder_card.source_file_ids and len(folder_card.source_file_ids) == 2
    assert "a.txt" in (folder_card.card_markdown or "")
    assert "b.txt" in (folder_card.card_markdown or "")


def test_document_intelligence_accepts_plain_markdown_without_source_chunks(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        return LLMCallResult(
            content="# Document Intelligence Card\n\n## Summary\nA plain Markdown card is enough for navigation.",
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=8,
            prompt_tokens=5,
            completion_tokens=4,
            total_tokens=9,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)

    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("plain-card.txt", b"plain markdown card content", "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]

    run_until_idle(db_session, settings)

    intelligence_task = db_session.scalar(
        select(Task).where(Task.file_id == file_id, Task.task_type == "document_intelligence")
    )
    assert intelligence_task is not None
    assert intelligence_task.status == "succeeded"
    assert intelligence_task.result["attention_anchor_count"] == 0
    assert intelligence_task.result["card_format"] == "markdown_card_optional_attention_anchors"
    card = db_session.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_id))
    assert card is not None
    assert card.status == "succeeded"
    assert "A plain Markdown card is enough" in card.summary
    assert card.high_value_sections == []


def test_document_intelligence_accepts_chinese_key_json_card(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        combined_prompt = "\n".join(message["content"] for message in kwargs["messages"])
        assert "chunk_id" not in combined_prompt
        assert "source_chunks" not in combined_prompt
        return LLMCallResult(
            content=json.dumps(
                {
                    "摘要": "这是一份学生自我成长报告分析。",
                    "关键事实": ["负性事件评分为2分", "人际关系评分为3分"],
                    "后续问答价值": "可用于后续对评分、排名和风险点进行跨文件比较。",
                },
                ensure_ascii=False,
            ),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=8,
            prompt_tokens=5,
            completion_tokens=4,
            total_tokens=9,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)

    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("kimi-card.txt", "学生报告内容".encode("utf-8"), "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]

    run_until_idle(db_session, settings)

    card = db_session.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_id))
    assert card is not None
    assert card.status == "succeeded"
    assert "## 摘要" in card.summary
    assert "负性事件评分为2分" in card.summary
    assert "后续对评分、排名和风险点" in card.summary
    assert card.high_value_sections == []


def test_document_intelligence_batch_result_accepts_chinese_keys() -> None:
    result = intelligence_service.parse_document_intelligence_batch_result(
        json.dumps(
            {
                "摘要": "本批次包含核心评分信息。",
                "关键事实": ["情绪调节方式评分4分"],
                "指标": ["人际关系评分3分"],
                "后续问题": ["可比较该学生与其他学生排名"],
            },
            ensure_ascii=False,
        ),
        batch_index=2,
    )

    assert result["batch_index"] == 2
    assert "本批次包含核心评分信息" in result["batch_summary"]
    assert result["facts"] == ["情绪调节方式评分4分"]
    assert result["metrics"] == ["人际关系评分3分"]
    assert result["possible_questions"] == ["可比较该学生与其他学生排名"]


def test_deleted_file_intelligence_task_is_canceled_and_legacy_queue_keeps_moving(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)
    monkeypatch.setattr("fastapi.background.BackgroundTasks.add_task", lambda self, func, *args, **kwargs: None)

    def fake_call_chat_completion(**kwargs):
        assert "chunk_id" not in kwargs["messages"][1]["content"]
        assert "source_chunks" not in kwargs["messages"][1]["content"]
        return LLMCallResult(
            content=json.dumps(
                {
                    "card_markdown": "# Document intelligence card\n\n## Summary\nLive file can still be processed.",
                }
            ),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=9,
            prompt_tokens=7,
            completion_tokens=5,
            total_tokens=12,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)

    upload = client.post(
        "/api/v1/files/upload",
        files=[
            ("files", ("deleted-before-card.txt", b"delete me after parse", "text/plain")),
            ("files", ("live-after-delete.txt", b"keep processing this file", "text/plain")),
        ],
    )
    assert upload.status_code == 200
    deleted_file_id = upload.json()["files"][0]["id"]
    live_file_id = upload.json()["files"][1]["id"]

    run_next_task(db_session, settings=settings, worker_id="test-worker")
    db_session.commit()

    deleted_task = db_session.scalar(
        select(Task).where(Task.file_id == deleted_file_id, Task.task_type == "document_intelligence")
    )
    assert deleted_task is not None
    assert deleted_task.status == "queued"
    deleted_file = db_session.get(File, deleted_file_id)
    assert deleted_file is not None

    delete_file(db_session, file=deleted_file, settings=settings)
    db_session.commit()

    db_session.refresh(deleted_task)
    assert deleted_task.status == "canceled"
    assert deleted_task.error_code == "file_deleted"

    deleted_task.status = "queued"
    deleted_task.progress = 0
    deleted_task.error_code = None
    deleted_task.error_message = None
    deleted_task.result = None
    deleted_task.locked_by = None
    deleted_task.locked_at = None
    deleted_task.started_at = None
    deleted_task.finished_at = None
    db_session.commit()

    run_until_idle(db_session, settings, limit=20)

    db_session.refresh(deleted_task)
    assert deleted_task.status == "canceled"
    assert deleted_task.error_code == "file_deleted"
    live_task = db_session.scalar(
        select(Task).where(Task.file_id == live_file_id, Task.task_type == "document_intelligence")
    )
    assert live_task is not None
    assert live_task.status == "succeeded"


def test_document_intelligence_ignores_invalid_optional_source_chunk_id(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        return LLMCallResult(
            content=json.dumps(
                {
                    "card_markdown": "# 文档理解卡\n\n## 摘要\nThe card body is readable, but the source id is invalid.",
                    "source_chunks": [{"chunk_id": "not-a-real-chunk-id", "reason": "Invalid source."}],
                }
            ),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=8,
            prompt_tokens=5,
            completion_tokens=4,
            total_tokens=9,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)

    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("bad-source.txt", b"source text", "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]

    run_until_idle(db_session, settings)

    intelligence_task = db_session.scalar(
        select(Task).where(Task.file_id == file_id, Task.task_type == "document_intelligence")
    )
    assert intelligence_task is not None
    assert intelligence_task.status == "succeeded"
    assert intelligence_task.error_code is None
    card = db_session.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_id))
    assert card is not None
    assert card.status == "succeeded"
    assert card.high_value_sections == []


def test_document_intelligence_failure_does_not_block_ready_and_can_retry(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("brief.md", b"# Brief\n\nimportant background", "text/markdown"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]

    run_until_idle(db_session, settings)

    file = db_session.get(File, file_id)
    assert file is not None
    assert file.file_status == "ready"
    failed_task = db_session.scalar(
        select(Task).where(Task.file_id == file_id, Task.task_type == "document_intelligence")
    )
    assert failed_task is not None
    assert failed_task.status == "failed"
    assert failed_task.error_code == "no_active_model_config"

    card = db_session.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_id))
    assert card is not None
    assert card.status == "failed"
    assert file.metadata_["intelligence_status"] == "failed"

    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        return LLMCallResult(
            content=json.dumps(
                {
                    "summary": "Markdown brief.",
                    "document_type": "brief",
                    "topics": ["brief"],
                    "entities": [],
                    "time_range": {},
                    "possible_questions": [],
                    "high_value_sections": [{"chunk_index": 0, "label": "Brief title", "reason": "The title frames the note."}],
                    "relationship_hints": [],
                    "authority_hint": "candidate",
                    "confidence": 0.6,
                }
            ),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=12,
            prompt_tokens=5,
            completion_tokens=4,
            total_tokens=9,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)
    retried = client.post(f"/api/v1/tasks/{failed_task.id}/retry")
    assert retried.status_code == 200

    run_until_idle(db_session, settings)

    db_session.refresh(failed_task)
    db_session.refresh(card)
    db_session.refresh(file)
    assert failed_task.status == "succeeded"
    assert failed_task.retry_count == 1
    assert card.status == "succeeded"
    assert file.file_status == "ready"
    assert file.metadata_["intelligence_status"] == "succeeded"


def test_document_intelligence_reads_long_file_in_batches_before_reducing_card(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)
    settings.document_intelligence_max_tokens_per_file = 40
    settings.document_intelligence_cloud_max_concurrency = 3
    lock = threading.Lock()
    batch_call_count = 0
    reduce_call_count = 0
    active_batch_calls = 0
    peak_batch_calls = 0

    def fake_call_chat_completion(**kwargs):
        nonlocal batch_call_count, reduce_call_count, active_batch_calls, peak_batch_calls
        combined_prompt = "\n".join(message["content"] for message in kwargs["messages"])
        assert "chunk_id" not in combined_prompt
        assert "source_chunks" not in combined_prompt
        system = kwargs["messages"][0]["content"]
        user_payload = json.loads(kwargs["messages"][1]["content"])
        if "batch_results" in user_payload:
            with lock:
                reduce_call_count += 1
                assert active_batch_calls == 0
            content = {
                "card_markdown": "Long Alpha document card synthesized from all batches.",
                "document_type": "long_note",
            }
        elif "batch_chunks" in user_payload:
            with lock:
                batch_call_count += 1
                active_batch_calls += 1
                peak_batch_calls = max(peak_batch_calls, active_batch_calls)
            batch_chunks = user_payload["batch_chunks"]
            assert all("_chunk_id" not in item for item in batch_chunks)
            time.sleep(0.08)
            with lock:
                active_batch_calls -= 1
            content = {"batch_markdown": f"Batch {user_payload['batch']['batch_index']} summary."}
        else:
            raise AssertionError(f"Unexpected LLM call: {system}")

        return LLMCallResult(
            content=json.dumps(content, ensure_ascii=False),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=10,
            prompt_tokens=100,
            completion_tokens=30,
            total_tokens=130,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)
    paragraphs = [
        f"Alpha long section {index}. " + ("risk signal " * 320)
        for index in range(8)
    ]
    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("long-alpha.txt", "\n\n".join(paragraphs).encode("utf-8"), "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]

    run_until_idle(db_session, settings, limit=20)

    chunks = list(db_session.scalars(select(Chunk).where(Chunk.file_id == file_id)).all())
    card = db_session.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_id))
    task = db_session.scalar(select(Task).where(Task.file_id == file_id, Task.task_type == "document_intelligence"))
    assert card is not None
    assert task is not None
    assert card.status == "succeeded"
    assert card.summary == "Long Alpha document card synthesized from all batches."
    assert task.result["document_intelligence_mode"] == "batch_full_file"
    assert task.result["coverage_policy"] == "all_file_chunks_read_in_token_safe_batches"
    assert task.result["batch_count"] >= 2
    assert batch_call_count >= 2
    assert peak_batch_calls >= 2
    assert reduce_call_count == 1
    modes = {
        usage.mode
        for usage in db_session.scalars(select(TokenUsage).where(TokenUsage.task_id == task.id)).all()
    }
    assert "document_intelligence_batch" in modes
    assert "document_intelligence_reduce" in modes


def test_bulk_rebuild_document_intelligence_queues_failed_and_missing_cards(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        files=[
            ("files", ("failed-a.txt", b"failed card content", "text/plain")),
            ("files", ("missing-b.txt", b"missing card content", "text/plain")),
        ],
    )
    assert upload.status_code == 200
    file_ids = [item["id"] for item in upload.json()["files"]]
    run_until_idle(db_session, settings, limit=10)

    missing_card = db_session.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_ids[1]))
    missing_task = db_session.scalar(
        select(Task).where(Task.file_id == file_ids[1], Task.task_type == "document_intelligence")
    )
    assert missing_card is not None
    assert missing_task is not None
    db_session.delete(missing_card)
    db_session.delete(missing_task)
    db_session.commit()

    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        return LLMCallResult(
            content=json.dumps(
                {
                    "summary": "Rebuilt card.",
                    "document_type": "note",
                    "topics": ["rebuild"],
                    "entities": [],
                    "time_range": {},
                    "possible_questions": [],
                    "high_value_sections": [{"chunk_index": 0, "label": "Opening", "reason": "Opening content."}],
                    "relationship_hints": [],
                    "authority_hint": "candidate",
                    "confidence": 0.7,
                },
                ensure_ascii=False,
            ),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=8,
            prompt_tokens=20,
            completion_tokens=10,
            total_tokens=30,
            token_is_estimated=True,
        )

    monkeypatch.setattr(intelligence_service.llm_service, "call_chat_completion", fake_call_chat_completion)
    response = client.post(
        "/api/v1/files/intelligence/rebuild",
        json={"include_failed": True, "include_missing": True},
    )
    assert response.status_code == 200
    assert response.json()["total"] == 2
    run_until_idle(db_session, settings, limit=10)

    cards = list(db_session.scalars(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id.in_(file_ids))).all())
    assert len(cards) == 2
    assert {card.status for card in cards} == {"succeeded"}

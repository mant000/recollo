from collections.abc import Generator
import json
import re
from pathlib import Path
from typing import Any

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
from app.modules.ask.service import parse_answer_sections
from app.modules.document_intelligence.runtime import wait_for_document_intelligence_idle
from app.modules.files.models import File
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMCallResult
from app.modules.parsing.models import Chunk
from app.modules.tasks.models import Task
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
        max_context_tokens=4000,
        max_output_tokens=900,
        max_tokens_per_file=1200,
        max_tokens_per_folder_scope=400,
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
        json={"email": "admin@example.com", "password": "admin-password", "display_name": "Admin"},
    )
    assert response.status_code == 200


def create_active_model(
    client: TestClient,
    *,
    context_window_tokens: int | None = None,
    max_input_tokens_per_request: int | None = None,
    max_output_tokens: int | None = None,
    provider: str = "openai_compatible",
    api_protocol: str = "chat_completions",
) -> None:
    payload: dict[str, Any] = {
        "provider": provider,
        "name": "Ask",
        "base_url": "https://ark.example.test/api/v3" if provider == "doubao" else "https://example.test/v1",
        "model_name": "ask-model",
        "api_protocol": api_protocol,
        "is_active": True,
    }
    if context_window_tokens is not None:
        payload["context_window_tokens"] = context_window_tokens
    if max_input_tokens_per_request is not None:
        payload["max_input_tokens_per_request"] = max_input_tokens_per_request
    if max_output_tokens is not None:
        payload["max_output_tokens"] = max_output_tokens
    response = client.post("/api/v1/model-config", json=payload)
    assert response.status_code == 200


def run_until_idle(db: Session, settings: Settings, *, limit: int = 30) -> None:
    for _ in range(limit):
        task = run_next_task(db, settings=settings, worker_id="test-worker")
        db.commit()
        if task is None:
            assert wait_for_document_intelligence_idle(timeout_seconds=10)
            db.expire_all()
            return
    raise AssertionError("Worker did not become idle.")


def build_card_navigation_selection(kwargs: dict[str, Any], *, select_all: bool = True) -> dict[str, Any]:
    payload = json.loads(kwargs["messages"][1]["content"])
    folder_document = payload.get("folder_document_intelligence") if isinstance(payload, dict) else ""
    file_ids = re.findall(r"文件ID：([A-Za-z0-9-]+)", folder_document if isinstance(folder_document, str) else "")
    selected = [
        {"file_id": file_id, "reason": "文档理解文件显示该文件可能包含问题相关事实"}
        for file_id in file_ids
    ]
    return {
        "selection_mode": "selected_files",
        "selected_files": selected,
        "selected_chunks": [],
        "needs_full_reading": False,
        "full_read_reason": None,
        "question_understanding": "根据文件夹文档理解文件选择需要精读的文件。",
        "coverage_reason": "选中文档卡指向的文件后，再读取这些文件的全部原文。",
    }


def raw_chunk_ids(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\[chunk:([^\s\]]+)", text)))


def install_fake_llm(
    monkeypatch: pytest.MonkeyPatch,
    *,
    final_payloads: list[dict[str, Any]] | None = None,
    call_modes: list[str] | None = None,
    navigation_response_id: str | None = None,
    navigation_payloads: list[dict[str, Any]] | None = None,
) -> None:
    def fake_call_chat_completion(**kwargs: Any) -> LLMCallResult:
        system = kwargs["messages"][0]["content"]
        payload = json.loads(kwargs["messages"][1]["content"])
        if call_modes is not None:
            call_modes.append("final" if payload.get("knowledge_source_mode") == "selected_files_full_raw_chunks" else "other")

        if isinstance(payload.get("batch_chunks"), list):
            content: Any = {"batch_markdown": "该批次已按原文顺序阅读并保留事实。"}
        elif isinstance(payload.get("batch_results"), list):
            content = {"card_markdown": "# 文档理解卡\n\n该文件包含可用于后续问答的事实、数据和关键章节。"}
        elif "folder_document_intelligence" in payload:
            if navigation_payloads is not None:
                navigation_payloads.append(payload)
            content = build_card_navigation_selection(kwargs)
        elif payload.get("knowledge_source_mode") == "selected_files_full_raw_chunks":
            if final_payloads is not None:
                final_payloads.append(payload)
            chunk_ids = raw_chunk_ids(payload.get("llm_context") or "")
            content = {
                "answer": "Alpha renewal budget is 120 USD per seat.",
                "chunk_ids": chunk_ids[:1],
            }
        elif "document" in payload and "file" in payload:
            content = {"card_markdown": "# 文档理解卡\n\n该文件包含后续问答所需的关键事实。"}
        elif "hints" in payload:
            content = {"hints": []}
        else:
            raise AssertionError(f"Unexpected model prompt: {system}")

        return LLMCallResult(
            content=json.dumps(content, ensure_ascii=False),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=5,
            prompt_tokens=80,
            completion_tokens=20,
            total_tokens=100,
            token_is_estimated=True,
            response_id=(navigation_response_id if "folder_document_intelligence" in payload else None),
            response_status="completed",
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_call_chat_completion)


def test_answer_parser_uses_answer_and_chunk_ids_without_intermediate_layers() -> None:
    chunk_id = "chunk-real-123"
    sections = parse_answer_sections(
        json.dumps(
            {
                "answer": "Xiao ranks second.",
                "chunk_ids": [chunk_id],
                "reading_notes": [{"knowledge_based": "不要进入回答链路"}],
                "candidate_evidence": [{"chunk_id": "fake-candidate"}],
            },
            ensure_ascii=False,
        )
    )
    assert sections["knowledge_based"] == "Xiao ranks second."
    assert sections["model_supplement"] is None
    assert sections["source_bindings"] == [{"chunk_id": chunk_id}]


def test_ask_returns_answer_and_system_bound_marker_without_verification_model(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)
    install_fake_llm(monkeypatch)

    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": "project/alpha/budget.txt"},
        files=[("files", ("budget.txt", b"Alpha renewal budget is 120 USD per seat.", "text/plain"))],
    )
    assert upload.status_code == 200
    run_until_idle(db_session, settings)

    response = client.post("/api/v1/ask", json={"question": "What is Alpha renewal budget?"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"] == "Alpha renewal budget is 120 USD per seat."
    assert payload["answer_sections"]["model_supplement"] is None
    assert len(payload["sources"]) == 1
    assert len(payload["source_markers"]) == 1
    assert payload["source_markers"][0]["marker_type"] == "chunk"
    assert payload["evidence_verification"]["source_binding_strategy"] == "model_declared_chunk_ids"

    ask_task = db_session.scalar(select(Task).where(Task.task_type == "ask"))
    assert ask_task is not None
    assert ask_task.status == "succeeded"
    stages = [stage["stage"] for stage in ask_task.result["stages"]]
    assert "final_answer_generation" in stages
    assert "source_marker_binding" in stages
    assert "evidence_verification" not in stages
    assert db_session.scalar(select(TokenUsage).where(TokenUsage.mode == "evidence_verification")) is None


def test_ask_sends_each_selected_raw_chunk_once_and_only_model_ids_make_markers(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client, context_window_tokens=128000, max_output_tokens=1200)
    final_payloads: list[dict[str, Any]] = []
    call_modes: list[str] = []
    install_fake_llm(monkeypatch, final_payloads=final_payloads, call_modes=call_modes)

    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["cohort/alpha.txt", "cohort/beta.txt", "cohort/gamma.txt"]},
        files=[
            ("files", ("alpha.txt", b"Alpha renewal budget is 120 USD per seat.", "text/plain")),
            ("files", ("beta.txt", b"Beta renewal budget is 90 USD per seat.", "text/plain")),
            ("files", ("gamma.txt", b"Gamma renewal budget is 60 USD per seat.", "text/plain")),
        ],
    )
    assert upload.status_code == 200
    run_until_idle(db_session, settings, limit=40)

    response = client.post("/api/v1/ask", json={"question": "What are the renewal budgets?"})
    assert response.status_code == 200
    assert len(final_payloads) == 1
    payload = final_payloads[0]
    context = payload["llm_context"]
    expected_ids = [
        chunk.id
        for chunk in db_session.scalars(select(Chunk).order_by(Chunk.chunk_index.asc())).all()
    ]
    sent_ids = raw_chunk_ids(context)
    assert set(sent_ids) == set(expected_ids)
    assert all(context.count(f"[chunk:{chunk_id}") == 1 for chunk_id in expected_ids)
    assert "## 绑定证据" not in context
    assert "source_ref" not in context
    assert "source_anchor" not in context
    assert payload["knowledge_source_mode"] == "selected_files_full_raw_chunks"
    assert payload["answer_contract"]["required_fields"] == ["answer", "chunk_ids"]
    assert call_modes.count("final") == 1

    response_payload = response.json()
    assert len(response_payload["source_markers"]) == 1
    assert response_payload["model_status"]["input_batch_policy"] == "single_model_call_full_selected_raw_chunks"


def test_ask_responses_chain_reads_ordered_chunks_once_then_answers(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(
        client,
        provider="doubao",
        api_protocol="responses",
        context_window_tokens=50000,
        max_input_tokens_per_request=1024,
        max_output_tokens=1200,
    )
    navigation_payloads: list[dict[str, Any]] = []
    install_fake_llm(
        monkeypatch,
        navigation_response_id="resp-navigation",
        navigation_payloads=navigation_payloads,
    )

    reading_calls: list[dict[str, Any]] = []
    final_calls: list[dict[str, Any]] = []
    seen_chunk_ids: list[str] = []

    def fake_call_response(**kwargs: Any) -> LLMCallResult:
        text = kwargs["input_items"][0]["content"][0]["text"]
        is_final = "你已经在同一个 Response 上下文中" in text
        if is_final:
            final_calls.append({"previous_response_id": kwargs.get("previous_response_id"), "text": text})
            content = json.dumps(
                {
                    "answer": "已基于全部选中文件原文完成回答。",
                    "chunk_ids": seen_chunk_ids[:1],
                },
                ensure_ascii=False,
            )
            response_id = "resp-final"
        else:
            chunk_ids = raw_chunk_ids(text)
            seen_chunk_ids.extend(chunk_ids)
            reading_calls.append(
                {
                    "previous_response_id": kwargs.get("previous_response_id"),
                    "text": text,
                    "chunk_ids": chunk_ids,
                }
            )
            content = f"已读取第 {len(reading_calls)} 批。"
            response_id = f"resp-batch-{len(reading_calls)}"
        return LLMCallResult(
            content=content,
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=5,
            prompt_tokens=100,
            completion_tokens=10,
            total_tokens=110,
            token_is_estimated=False,
            response_id=response_id,
            response_status="completed",
        )

    monkeypatch.setattr(llm_service, "call_response", fake_call_response)
    long_texts = [
        ("alpha.txt", ("Alpha fact sequence. " * 500).encode()),
        ("beta.txt", ("Beta fact sequence. " * 500).encode()),
        ("gamma.txt", ("Gamma fact sequence. " * 500).encode()),
    ]
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": [f"cohort/{name}" for name, _ in long_texts]},
        files=[("files", (name, content, "text/plain")) for name, content in long_texts],
    )
    assert upload.status_code == 200
    run_until_idle(db_session, settings, limit=50)

    response = client.post("/api/v1/ask", json={"question": "Compare every uploaded file."})
    assert response.status_code == 200
    assert len(navigation_payloads) == 1
    assert set(navigation_payloads[0]) == {"question", "folder_document_intelligence"}
    assert navigation_payloads[0]["folder_document_intelligence"]
    assert len(reading_calls) >= 2
    assert reading_calls[0]["previous_response_id"] == "resp-navigation"
    for index in range(1, len(reading_calls)):
        assert reading_calls[index]["previous_response_id"] == f"resp-batch-{index}"
    assert len(final_calls) == 1
    assert final_calls[0]["previous_response_id"] == f"resp-batch-{len(reading_calls)}"
    assert "file_id:" not in final_calls[0]["text"]
    assert "payload.llm_context" not in final_calls[0]["text"]
    assert "当前回答提示词" not in final_calls[0]["text"]
    assert "reading_ledger" not in final_calls[0]["text"]

    expected_chunks = list(db_session.scalars(select(Chunk)).all())
    expected_ids = {chunk.id for chunk in expected_chunks}
    assert set(seen_chunk_ids) == expected_ids
    assert len(seen_chunk_ids) == len(expected_ids)
    combined_reading_text = "\n".join(call["text"] for call in reading_calls)
    assert "[file:" in combined_reading_text
    assert "file_id:" not in combined_reading_text
    assert " index:" not in combined_reading_text
    assert " type:" not in combined_reading_text
    assert "source_ref" not in combined_reading_text
    assert "source_anchor" not in combined_reading_text
    assert "reading_notes" not in combined_reading_text

    chunk_by_id = {chunk.id: chunk for chunk in expected_chunks}
    for file_id in {chunk.file_id for chunk in expected_chunks}:
        indexes = [chunk_by_id[chunk_id].chunk_index for chunk_id in seen_chunk_ids if chunk_by_id[chunk_id].file_id == file_id]
        assert indexes == sorted(indexes)

    payload = response.json()
    assert payload["answer"] == "已基于全部选中文件原文完成回答。"
    assert len(payload["source_markers"]) == 1
    assert payload["model_status"]["api_protocol"] == "responses"
    assert payload["model_status"]["input_batch_policy"] == "previous_response_id_ordered_full_chunks_then_direct_answer"


def test_ask_does_not_expand_empty_navigation_selection_to_visible_files(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)
    final_payloads: list[dict[str, Any]] = []
    install_fake_llm(monkeypatch, final_payloads=final_payloads)

    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["cohort/alpha.txt", "cohort/beta.txt"]},
        files=[
            ("files", ("alpha.txt", b"Alpha fact.", "text/plain")),
            ("files", ("beta.txt", b"Beta fact.", "text/plain")),
        ],
    )
    assert upload.status_code == 200
    run_until_idle(db_session, settings)

    original_call_chat_completion = llm_service.call_chat_completion

    def fake_empty_navigation(**kwargs: Any) -> LLMCallResult:
        payload = json.loads(kwargs["messages"][1]["content"])
        if "folder_document_intelligence" in payload:
            content = json.dumps(
                {
                    "selection_mode": "selected_files",
                    "selected_file_ids": [],
                    "question_understanding": "导航模型没有选择原始文件。",
                    "coverage_reason": "测试空选择不能触发后端全量回退。",
                },
                ensure_ascii=False,
            )
            return LLMCallResult(
                content=content,
                provider=kwargs["config"].provider,
                model=kwargs["config"].model_name,
                latency_ms=5,
                prompt_tokens=80,
                completion_tokens=20,
                total_tokens=100,
                token_is_estimated=True,
                response_id=None,
                response_status="completed",
            )
        return original_call_chat_completion(**kwargs)

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_empty_navigation)

    response = client.post(
        "/api/v1/ask",
        json={
            "question": "Which fact is available?",
            "open_file_ids": [upload.json()["files"][0]["id"]],
        },
    )
    assert response.status_code == 200
    assert len(final_payloads) == 1
    assert raw_chunk_ids(final_payloads[0]["llm_context"]) == []
    assert final_payloads[0]["llm_context_summary"]["selected_file_count"] == 0


def test_ask_does_not_silently_crop_source_pack_when_model_window_is_too_small(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client, context_window_tokens=2048, max_output_tokens=700)
    final_payloads: list[dict[str, Any]] = []
    install_fake_llm(monkeypatch, final_payloads=final_payloads)

    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": "large/large.txt"},
        files=[("files", ("large.txt", ("large raw content " * 4000).encode(), "text/plain"))],
    )
    assert upload.status_code == 200
    run_until_idle(db_session, settings, limit=40)

    response = client.post("/api/v1/ask", json={"question": "What does the complete file say?"})
    assert response.status_code == 502
    assert "context window" in response.json()["detail"]
    assert final_payloads == []

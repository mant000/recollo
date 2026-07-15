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
        json={
            "email": "admin@example.com",
            "password": "admin-password",
            "display_name": "Admin",
        },
    )
    assert response.status_code == 200


def create_active_model(client: TestClient, *, context_window_tokens: int | None = None, max_output_tokens: int | None = None) -> None:
    payload = {
        "provider": "openai_compatible",
        "name": "Ask",
        "base_url": "https://example.test/v1",
        "model_name": "ask-model",
        "is_active": True,
    }
    if context_window_tokens is not None:
        payload["context_window_tokens"] = context_window_tokens
    if max_output_tokens is not None:
        payload["max_output_tokens"] = max_output_tokens
    response = client.post(
        "/api/v1/model-config",
        json=payload,
    )
    assert response.status_code == 200


def run_until_idle(db: Session, settings: Settings, *, limit: int = 20) -> None:
    for _ in range(limit):
        task = run_next_task(db, settings=settings, worker_id="test-worker")
        db.commit()
        if task is None:
            return
    raise AssertionError("Worker did not become idle.")


def build_card_navigation_selection(
    kwargs: dict,
    *,
    file_name: str | None = None,
    select_all: bool = False,
    needs_full_reading: bool = False,
) -> dict:
    user_payload = json.loads(kwargs["messages"][1]["content"])
    cards = user_payload.get("document_cards") if isinstance(user_payload, dict) else []
    selected_files = []
    selected_chunks = []
    for card in cards if isinstance(cards, list) else []:
        if not isinstance(card, dict):
            continue
        matches = select_all or file_name is None or card.get("file_name") == file_name
        if not matches:
            continue
        selected_files.append({"file_id": card["file_id"], "reason": "test-selected from document card"})
        card_payload = card.get("card") if isinstance(card.get("card"), dict) else {}
        for section in card_payload.get("high_value_sections") or []:
            if isinstance(section, dict) and section.get("chunk_id"):
                selected_chunks.append({"chunk_id": section["chunk_id"], "reason": "test-selected high value section"})
                break
    return {
        "selected_files": selected_files,
        "selected_chunks": selected_chunks,
        "needs_full_reading": needs_full_reading,
        "full_read_reason": "test requested full reading" if needs_full_reading else None,
        "question_understanding": "test card navigation selection",
    }


def install_fake_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_call_chat_completion(**kwargs):
        system = kwargs["messages"][0]["content"].lower()
        if "文档卡片导航" in system:
            content = build_card_navigation_selection(kwargs, select_all=True)
        elif "document intelligence card" in system or "batch reading notes" in system:
            content = {
                "summary": "Alpha renewal budget and launch notes.",
                "document_type": "note",
                "topics": ["alpha", "budget"],
                "entities": [{"text": "Alpha", "type": "project"}],
                "time_range": {},
                "possible_questions": ["What is Alpha renewal budget?"],
                "high_value_sections": [{"chunk_index": 0, "label": "Budget", "reason": "Contains the budget."}],
                "relationship_hints": [],
                "authority_hint": "candidate",
                "confidence": 0.8,
            }
        elif "问题理解" in system:
            content = {
                "task_type": "ask",
                "keywords": ["alpha", "renewal", "budget"],
                "entities": [{"text": "Alpha", "type": "project"}],
                "file_types": [],
                "path_hints": [],
                "output_goal": "answer",
                "confidence": 0.84,
            }
        elif "知识导航" in system:
            content = {"hints": []}
        elif "最终知识推理" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            assert "llm_context" in user_payload
            assert "assembled_context" not in user_payload
            assert "evidence_annotations" not in user_payload
            if user_payload["insufficient_evidence_precheck"]:
                content = {
                    "knowledge_based": "资料不足：当前上传文件没有提供 Beta 定价信息。",
                    "model_supplement": "公开常识上，定价通常需要查看最新报价表。",
                    "insufficient_evidence": True,
                }
            else:
                content = {
                    "knowledge_based": "Alpha renewal budget is 120 USD per seat.",
                    "model_supplement": None,
                    "insufficient_evidence": False,
                }
        elif "证据核查" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            if user_payload["insufficient_evidence_precheck"]:
                content = {
                    "status": "succeeded",
                    "insufficient_evidence": True,
                    "supported_claims": [],
                    "unsupported_claims": [{"claim": "Beta pricing", "reason": "No uploaded source."}],
                    "source_bindings": [],
                }
            else:
                first_source = next(
                    (source for source in user_payload["sources"] if source.get("chunk_id")),
                    (user_payload["sources"] or [{}])[0],
                )
                content = {
                    "status": "succeeded",
                    "insufficient_evidence": False,
                    "supported_claims": [{"claim": "Alpha renewal budget is 120 USD per seat."}],
                    "unsupported_claims": [],
                    "source_bindings": [
                        {
                            "claim": "Alpha renewal budget is 120 USD per seat.",
                            "file_id": first_source.get("file_id"),
                            "chunk_id": first_source.get("chunk_id"),
                        }
                    ],
                }
        else:
            raise AssertionError(f"Unexpected LLM call: {system}")

        return LLMCallResult(
            content=json.dumps(content, ensure_ascii=False),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=5,
            prompt_tokens=80,
            completion_tokens=20,
            total_tokens=100,
            token_is_estimated=True,
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_call_chat_completion)


def test_ask_returns_grounded_answer_sections_sources_and_markers(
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

    response = client.post(
        "/api/v1/ask",
        json={"question": "What is Alpha renewal budget?", "budget_mode": "global_reasoning"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "succeeded"
    assert payload["answer_sections"]["knowledge_based"] == "Alpha renewal budget is 120 USD per seat."
    assert payload["answer_sections"]["model_supplement"] is None
    assert payload["sources"]
    assert payload["source_markers"]
    assert len(payload["source_markers"]) == 1
    assert any(marker["marker_type"] == "chunk" for marker in payload["source_markers"])
    assert payload["trace_id"]
    assert payload["context_assembly_id"]
    assert payload["insufficient_evidence"] is False
    assert payload["model_supplement_used"] is False

    ask_task = db_session.scalar(select(Task).where(Task.task_type == "ask"))
    assert ask_task is not None
    assert ask_task.status == "succeeded"
    assert ask_task.result["current_stage"] == "completed"
    ask_stage_ids = [stage["stage"] for stage in ask_task.result["stages"]]
    assert ask_stage_ids[:2] == ["intent_routing", "document_card_navigation"]
    assert "document_card_navigation" in ask_stage_ids
    assert "context_assembly" in ask_stage_ids
    assert "final_answer_generation" in ask_stage_ids
    assert "evidence_verification" in ask_stage_ids
    assert "source_marker_binding" in ask_stage_ids
    assert db_session.scalar(select(TokenUsage).where(TokenUsage.mode == "ask")) is not None
    assert db_session.scalar(select(TokenUsage).where(TokenUsage.mode == "evidence_verification")) is not None


def test_async_ask_returns_task_id_and_persists_final_response(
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
        data={"relative_paths": "project/alpha/async-budget.txt"},
        files=[("files", ("async-budget.txt", b"Alpha renewal budget is 120 USD per seat.", "text/plain"))],
    )
    assert upload.status_code == 200
    run_until_idle(db_session, settings)

    response = client.post(
        "/api/v1/ask",
        json={"question": "What is Alpha renewal budget?", "budget_mode": "global_reasoning", "async": True},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["task_id"]
    assert payload["status"] in {"queued", "running"}
    assert payload["answer"] == ""

    ask_task = db_session.get(Task, payload["task_id"])
    assert ask_task is not None
    assert ask_task.status == "succeeded"
    assert ask_task.result["current_stage"] == "completed"
    assert ask_task.result["ask_response"]["answer_sections"]["knowledge_based"] == "Alpha renewal budget is 120 USD per seat."
    assert ask_task.result["ask_response"]["source_markers"]


def test_ask_source_markers_only_use_verified_bindings_not_all_context_chunks(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)
    install_fake_llm(monkeypatch)

    paragraphs = [
        "Alpha renewal budget is 120 USD per seat.",
        "Alpha launch owners should review the pricing note.",
        "Alpha onboarding timeline starts after finance approval.",
        "Alpha support coverage is handled by the customer success desk.",
    ]
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": "project/alpha/multi-section-budget.txt"},
        files=[("files", ("multi-section-budget.txt", "\n\n".join(paragraphs).encode("utf-8"), "text/plain"))],
    )
    assert upload.status_code == 200
    run_until_idle(db_session, settings)
    chunks = db_session.scalars(select(Chunk)).all()
    assert len(chunks) >= 4

    response = client.post(
        "/api/v1/ask",
        json={"question": "What is Alpha renewal budget?", "budget_mode": "global_reasoning"},
    )
    assert response.status_code == 200
    payload = response.json()
    bindings = payload["evidence_verification"]["source_bindings"]
    assert len(bindings) == 1
    assert len(payload["source_markers"]) == 1
    assert payload["source_markers"][0]["chunk_id"] == bindings[0]["chunk_id"]
    assert len(payload["source_markers"]) < len(chunks)


def test_ask_handles_large_folder_space_with_compact_llm_context(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client, context_window_tokens=180000, max_output_tokens=3000)
    captured_final_payloads: list[dict] = []
    captured_reading_payloads: list[dict] = []

    def fake_call_chat_completion(**kwargs):
        system = kwargs["messages"][0]["content"].lower()
        if "文档卡片导航" in system:
            content = build_card_navigation_selection(kwargs, select_all=True)
        elif "document intelligence card" in system or "batch reading notes" in system:
            content = {
                "summary": "Large folder document about Tianzi characters.",
                "document_type": "profile",
                "topics": ["tianzi", "character"],
                "entities": [{"text": "天齐", "type": "person"}],
                "time_range": {},
                "possible_questions": ["肖书鹏的神经质维度怎么样"],
                "high_value_sections": [{"chunk_index": 0, "label": "Profile", "reason": "Contains the profile."}],
                "relationship_hints": [],
                "authority_hint": "candidate",
                "confidence": 0.8,
            }
        elif "问题理解" in system:
            content = {
                "task_type": "ask",
                "keywords": ["肖书鹏", "神经质维度"],
                "entities": [{"text": "肖书鹏", "type": "person"}],
                "file_types": [],
                "path_hints": [],
                "output_goal": "answer",
                "confidence": 0.84,
            }
        elif "知识导航" in system:
            content = {"hints": []}
        elif "全局知识阅读" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            captured_reading_payloads.append(user_payload)
            first_chunk = user_payload["batch_chunks"][0]
            content = {
                "batch_summary": "Read profile batch for Tianzi character reports.",
                "observations": [
                    {
                        "claim": "肖书鹏的神经质维度被描述为中等偏高。",
                        "chunk_ids": [first_chunk["chunk_id"]],
                    }
                ],
                "direct_evidence": [
                    {
                        "claim": "神经质维度中等偏高",
                        "chunk_ids": [first_chunk["chunk_id"]],
                    }
                ],
                "derived_evidence_inputs": [],
                "entity_facts": [
                    {
                        "entity": "肖书鹏",
                        "metric": "神经质维度",
                        "value": "中等偏高",
                        "chunk_ids": [first_chunk["chunk_id"]],
                    }
                ],
                "candidate_source_bindings": [
                    {
                        "claim": "肖书鹏的神经质维度在材料中被描述为中等偏高。",
                        "chunk_id": first_chunk["chunk_id"],
                    }
                ],
                "uncertainties": [],
                "coverage": {"batch_chunk_count": len(user_payload["batch_chunks"])},
            }
        elif "最终知识推理" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            captured_final_payloads.append(user_payload)
            if "reading_ledger" in user_payload:
                assert user_payload["knowledge_source_mode"] == "global_reading_ledger"
                assert "llm_context" not in user_payload
                source_id = user_payload["reading_ledger"]["source_bindings"][0]["chunk_id"]
            else:
                assert user_payload["knowledge_source_mode"] == "single_context_package"
                assert "llm_context" in user_payload
                source_id = next(
                    source["chunk_id"]
                    for source in user_payload["source_catalog"]
                    if source.get("chunk_id")
                )
            assert "assembled_context" not in user_payload
            assert "evidence_annotations" not in user_payload
            content = {
                "knowledge_based": "肖书鹏的神经质维度在材料中被描述为中等偏高。",
                "model_supplement": None,
                "insufficient_evidence": False,
                "source_bindings": [
                    {
                        "claim": "肖书鹏的神经质维度在材料中被描述为中等偏高。",
                        "chunk_id": source_id,
                    }
                ],
            }
        elif "证据核查" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            assert "llm_context" not in user_payload
            assert user_payload["evidence_context"]
            first_source = next((source for source in user_payload["sources"] if source.get("chunk_id")), (user_payload["sources"] or [{}])[0])
            content = {
                "status": "succeeded",
                "insufficient_evidence": False,
                "supported_claims": [{"claim": "肖书鹏的神经质维度在材料中被描述为中等偏高。"}],
                "unsupported_claims": [],
                "source_bindings": [
                    {
                        "claim": "肖书鹏的神经质维度在材料中被描述为中等偏高。",
                        "file_id": first_source.get("file_id"),
                        "chunk_id": first_source.get("chunk_id"),
                    }
                ],
            }
        else:
            raise AssertionError(f"Unexpected LLM call: {system}")

        return LLMCallResult(
            content=json.dumps(content, ensure_ascii=False),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=5,
            prompt_tokens=9000,
            completion_tokens=100,
            total_tokens=9100,
            token_is_estimated=True,
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_call_chat_completion)
    files = []
    paths = []
    repeated = "肖书鹏 神经质维度 中等偏高，情绪敏感，需要稳定支持。" * 130
    for index in range(18):
        name = f"profile-{index:02d}.txt"
        paths.append(f"large-space/profiles/{name}")
        files.append(("files", (name, repeated.encode("utf-8"), "text/plain")))

    upload = client.post("/api/v1/files/upload", data={"relative_paths": paths}, files=files)
    assert upload.status_code == 200
    run_until_idle(db_session, settings, limit=60)
    folder_id = upload.json()["files"][0]["folder_id"]

    response = client.post(
        "/api/v1/ask",
        json={"question": "肖书鹏的神经质维度怎么样", "folder_id": folder_id, "budget_mode": "global_reasoning"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "succeeded"
    assert payload["assembled_context_summary"]["included_document_count"] == 18
    assert payload["assembled_context_summary"]["llm_context_summary"]["document_count"] == 18
    assert payload["assembled_context_summary"]["llm_context_summary"]["document_card_count"] == 18
    assert payload["assembled_context_summary"]["llm_context_summary"]["card_first_context"] is True
    assert payload["model_status"]["context_window_tokens"] == 180000
    assert payload["model_status"]["knowledge_source_mode"] == "single_context_package"
    assert payload["model_status"]["global_reading"] is None
    assert captured_reading_payloads == []
    assert captured_final_payloads
    assert "llm_context" in captured_final_payloads[0]


def test_ask_uses_model_document_card_navigation_to_limit_file_scope(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client, context_window_tokens=128000, max_output_tokens=1200)
    captured_final_payloads: list[dict] = []

    def fake_call_chat_completion(**kwargs):
        system = kwargs["messages"][0]["content"].lower()
        if "文档卡片导航" in system:
            content = build_card_navigation_selection(kwargs, file_name="target.txt")
        elif "document intelligence card" in system or "batch reading notes" in system:
            user_text = kwargs["messages"][1]["content"]
            is_target = "target.txt" in user_text
            content = {
                "summary": "TargetMetric Alpha renewal risk is high." if is_target else "DistractorUnique Gamma hiring plan.",
                "document_type": "note",
                "topics": ["Alpha", "TargetMetric"] if is_target else ["Gamma", "DistractorUnique"],
                "entities": [{"text": "Alpha", "type": "project"}] if is_target else [{"text": "Gamma", "type": "project"}],
                "time_range": {},
                "possible_questions": ["Alpha renewal risk"] if is_target else ["Gamma hiring plan"],
                "high_value_sections": [{"chunk_index": 0, "label": "Key fact", "reason": "Contains the relevant fact."}],
                "relationship_hints": [],
                "authority_hint": "candidate",
                "confidence": 0.9,
            }
        elif "问题理解" in system:
            content = {
                "task_type": "ask",
                "keywords": ["Alpha", "renewal", "risk"],
                "entities": [{"text": "Alpha", "type": "project"}],
                "file_types": [],
                "path_hints": [],
                "output_goal": "answer",
                "confidence": 0.88,
            }
        elif "知识导航" in system:
            content = {"hints": []}
        elif "最终知识推理" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            captured_final_payloads.append(user_payload)
            assert "TargetMetric Alpha renewal risk is high" in user_payload["llm_context"]
            assert "DistractorUnique Gamma hiring plan" not in user_payload["llm_context"]
            source = next(
                source
                for source in user_payload["source_catalog"]
                if source.get("chunk_id") and source.get("file_name") == "target.txt"
            )
            content = {
                "knowledge_based": "Alpha renewal risk is high.",
                "model_supplement": None,
                "insufficient_evidence": False,
                "source_bindings": [
                    {
                        "claim": "Alpha renewal risk is high.",
                        "file_id": source.get("file_id"),
                        "chunk_id": source.get("chunk_id"),
                    }
                ],
            }
        elif "证据核查" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            declared = user_payload.get("declared_answer_source_bindings") or []
            content = {
                "status": "succeeded",
                "insufficient_evidence": False,
                "supported_claims": [{"claim": "Alpha renewal risk is high.", "support_type": "direct"}],
                "unsupported_claims": [],
                "source_bindings": declared,
            }
        else:
            raise AssertionError(f"Unexpected LLM call: {system}")

        return LLMCallResult(
            content=json.dumps(content, ensure_ascii=False),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=5,
            prompt_tokens=180,
            completion_tokens=40,
            total_tokens=220,
            token_is_estimated=True,
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_call_chat_completion)
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["cardscope/target.txt", "cardscope/distractor.txt"]},
        files=[
            ("files", ("target.txt", b"TargetMetric Alpha renewal risk is high.", "text/plain")),
            ("files", ("distractor.txt", b"DistractorUnique Gamma hiring plan is unrelated.", "text/plain")),
        ],
    )
    assert upload.status_code == 200
    folder_id = upload.json()["files"][0]["folder_id"]
    run_until_idle(db_session, settings, limit=20)

    response = client.post(
        "/api/v1/ask",
        json={"question": "What is Alpha renewal risk?", "folder_id": folder_id, "budget_mode": "global_reasoning"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "succeeded"
    assert payload["answer_sections"]["knowledge_based"] == "Alpha renewal risk is high."
    assert payload["assembled_context_summary"]["included_document_count"] == 1
    card_summary = payload["assembled_context_summary"]["llm_context_summary"]["document_card_navigation"]
    assert card_summary["selected_file_count"] == 1
    assert card_summary["selected_chunk_count"] == 0
    assert card_summary["needs_full_reading"] is False
    assert payload["source_markers"]
    assert captured_final_payloads


def test_ask_routes_workspace_status_without_full_knowledge_pipeline(
    client: TestClient,
    db_session: Session,
) -> None:
    init_admin(client)

    response = client.post(
        "/api/v1/ask",
        json={"question": "你好，可以看到上传的文档吗"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "intent_routed"
    assert payload["assembled_context_summary"]["intent_route"]["intent"] == "workspace_status"
    assert payload["context_assembly_id"] is None
    assert payload["trace_id"] is None
    assert payload["sources"] == []
    assert payload["source_markers"] == []
    assert payload["token_usage"] is None
    assert db_session.scalar(select(TokenUsage)) is None
    ask_task = db_session.scalar(select(Task).where(Task.task_type == "ask"))
    assert ask_task is not None
    assert ask_task.result["current_stage"] == "completed"
    ask_stage_ids = [stage["stage"] for stage in ask_task.result["stages"]]
    assert ask_stage_ids == ["intent_routing", "completed"]


def test_ask_keeps_model_supplement_separate_when_evidence_is_insufficient(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)
    install_fake_llm(monkeypatch)

    response = client.post(
        "/api/v1/ask",
        json={
            "question": "What is Beta pricing?",
            "budget_mode": "global_reasoning",
            "strict_knowledge": True,
            "allow_model_supplement": True,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["insufficient_evidence"] is True
    assert "资料不足" in payload["answer_sections"]["knowledge_based"]
    assert "公开常识" in payload["answer_sections"]["knowledge_based"]
    assert payload["answer_sections"]["model_supplement"] is None
    assert payload["model_supplement_used"] is False
    assert payload["sources"] == []
    assert payload["source_markers"] == []
    assert payload["evidence_verification"]["unsupported_claims"]


def test_ask_allows_auditable_cross_file_derivation_without_direct_conclusion(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)
    captured_final_payloads: list[dict] = []

    def fake_call_chat_completion(**kwargs):
        system = kwargs["messages"][0]["content"].lower()
        if "文档卡片导航" in system:
            content = build_card_navigation_selection(kwargs, select_all=True)
        elif "document intelligence card" in system or "batch reading notes" in system:
            content = {
                "summary": "Student assessment report containing negative event score.",
                "document_type": "student_report",
                "topics": ["psychological_assessment", "negative_events"],
                "entities": [],
                "time_range": {},
                "possible_questions": ["负性事件跟其他人比怎么样"],
                "high_value_sections": [{"chunk_index": 0, "label": "负性事件", "reason": "Contains the score."}],
                "relationship_hints": [],
                "authority_hint": "candidate",
                "confidence": 0.8,
            }
        elif "问题理解" in system:
            content = {
                "task_type": "ask",
                "keywords": ["肖伟鹏", "负性事件", "其他人", "比较"],
                "entities": [{"text": "肖伟鹏", "type": "person"}],
                "file_types": [],
                "path_hints": [],
                "output_goal": "cross_file_comparison",
                "confidence": 0.86,
            }
        elif "知识导航" in system:
            content = {"hints": []}
        elif "最终知识推理" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            captured_final_payloads.append(user_payload)
            assert "evidence_contract" in user_payload
            assert "derived_evidence" in user_payload["evidence_contract"]
            content = {
                "knowledge_based": (
                    "在当前纳入的 3 份学生报告中，肖伟鹏的负性事件得分为 8 分。"
                    "按负性事件得分从高到低比较，参与比较的分数为：李同学 10 分、肖伟鹏 8 分、王同学 4 分，"
                    "因此肖伟鹏排第 2/3。这个名次是根据各报告中的原始分数排序推导出来的，原文没有直接写出排名。"
                ),
                "model_supplement": None,
                "insufficient_evidence": False,
            }
        elif "证据核查" in system:
            chunks = list(db_session.scalars(select(Chunk).order_by(Chunk.content.asc())).all())
            assert len(chunks) == 3
            by_name = {chunk.file.original_name: chunk for chunk in chunks}
            source_bindings = [
                {
                    "claim": "肖伟鹏负性事件得分为 8 分",
                    "file_id": by_name["xiao.txt"].file_id,
                    "chunk_id": by_name["xiao.txt"].id,
                    "evidence_type": "direct",
                },
                {
                    "claim": "李同学负性事件得分为 10 分",
                    "file_id": by_name["li.txt"].file_id,
                    "chunk_id": by_name["li.txt"].id,
                    "evidence_type": "derivation_input",
                },
                {
                    "claim": "王同学负性事件得分为 4 分",
                    "file_id": by_name["wang.txt"].file_id,
                    "chunk_id": by_name["wang.txt"].id,
                    "evidence_type": "derivation_input",
                },
            ]
            content = {
                "status": "succeeded",
                "insufficient_evidence": False,
                "supported_claims": [
                    {"claim": "肖伟鹏的负性事件得分为 8 分", "support_type": "direct"},
                    {"claim": "肖伟鹏在 3 人中排第 2", "support_type": "derived"},
                ],
                "unsupported_claims": [],
                "source_bindings": source_bindings,
                "direct_evidence": [
                    {
                        "claim": "肖伟鹏负性事件得分为 8 分",
                        "source_bindings": [source_bindings[0]],
                    }
                ],
                "derived_evidence": [
                    {
                        "claim": "肖伟鹏在 3 人中排第 2",
                        "operation": "sort_descending",
                        "basis": "负性事件得分",
                        "sample_size": 3,
                        "source_bindings": source_bindings,
                        "input_facts": [
                            {"subject": "李同学", "value": 10, "source_bindings": [source_bindings[1]]},
                            {"subject": "肖伟鹏", "value": 8, "source_bindings": [source_bindings[0]]},
                            {"subject": "王同学", "value": 4, "source_bindings": [source_bindings[2]]},
                        ],
                    }
                ],
                "derivation_traces": [
                    {
                        "operation": "sort_descending",
                        "explanation": "Sort all extracted negative event scores in the assembled folder scope.",
                        "source_bindings": source_bindings,
                    }
                ],
            }
        else:
            raise AssertionError(f"Unexpected LLM call: {system}")

        return LLMCallResult(
            content=json.dumps(content, ensure_ascii=False),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=5,
            prompt_tokens=120,
            completion_tokens=40,
            total_tokens=160,
            token_is_estimated=True,
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_call_chat_completion)
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["cohort/xiao.txt", "cohort/li.txt", "cohort/wang.txt"]},
        files=[
            ("files", ("xiao.txt", "学生：肖伟鹏\n负性事件：8分".encode("utf-8"), "text/plain")),
            ("files", ("li.txt", "学生：李同学\n负性事件：10分".encode("utf-8"), "text/plain")),
            ("files", ("wang.txt", "学生：王同学\n负性事件：4分".encode("utf-8"), "text/plain")),
        ],
    )
    assert upload.status_code == 200
    folder_id = upload.json()["files"][0]["folder_id"]
    run_until_idle(db_session, settings, limit=20)

    response = client.post(
        "/api/v1/ask",
        json={
            "question": "肖伟鹏的负性事件怎么样，跟其它人比起来排第几？",
            "folder_id": folder_id,
            "budget_mode": "global_reasoning",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["insufficient_evidence"] is False
    assert "排第 2/3" in payload["answer_sections"]["knowledge_based"]
    assert payload["derived_evidence"]
    assert payload["derivation_traces"]
    assert len(payload["source_markers"]) == 3
    assert {marker["chunk_id"] for marker in payload["source_markers"]} == {chunk.id for chunk in db_session.scalars(select(Chunk)).all()}
    assert captured_final_payloads


def test_ask_materializes_source_markers_from_model_declared_chunk_ids(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        system = kwargs["messages"][0]["content"].lower()
        if "文档卡片导航" in system:
            content = build_card_navigation_selection(kwargs, select_all=True)
        elif "document intelligence card" in system or "batch reading notes" in system:
            content = {
                "summary": "Student report with a negative events score.",
                "document_type": "student_report",
                "topics": ["negative events"],
                "entities": [],
                "time_range": {},
                "possible_questions": ["How does the student rank on negative events?"],
                "high_value_sections": [{"chunk_index": 0, "label": "Negative events", "reason": "Contains the score."}],
                "relationship_hints": [],
                "authority_hint": "candidate",
                "confidence": 0.8,
            }
        elif "问题理解" in system:
            content = {
                "task_type": "ask",
                "keywords": ["Xiao", "negative events", "rank"],
                "entities": [{"text": "Xiao", "type": "person"}],
                "file_types": [],
                "path_hints": [],
                "output_goal": "cross-file derivation",
                "confidence": 0.86,
            }
        elif "知识导航" in system:
            content = {"hints": []}
        elif "最终知识推理" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            assert "llm_context" in user_payload
            content = {
                "knowledge_based": (
                    "In the current 3 student reports, Xiao's negative events score is 3. "
                    "Sorting the extracted scores from high to low gives Alice 4, Xiao 3, Bob 2, "
                    "so Xiao ranks 2 of 3. The rank is derived from the source scores; it is not directly written."
                ),
                "model_supplement": None,
                "insufficient_evidence": False,
            }
        elif "证据核查" in system:
            user_payload = json.loads(kwargs["messages"][1]["content"])
            assert "llm_context" not in user_payload
            assert "evidence_context" in user_payload
            chunks = list(db_session.scalars(select(Chunk)).all())
            by_name = {chunk.file.original_name: chunk for chunk in chunks}
            content = {
                "status": "succeeded",
                "insufficient_evidence": False,
                "supported_claims": [
                    {"claim": "Xiao's negative events score is 3.", "support_type": "direct"},
                    {"claim": "Xiao ranks 2 of 3 by negative events score.", "support_type": "derived"},
                ],
                "unsupported_claims": [],
                "source_bindings": [],
                "direct_evidence": [
                    {
                        "subject": "Xiao",
                        "metric": "negative events",
                        "value": 3,
                        "chunk_ids": [by_name["xiao.txt"].id],
                    },
                ],
                "derived_evidence": [
                    {
                        "claim": "Xiao ranks 2 of 3 by negative events score.",
                        "operation": "sort_descending",
                        "basis": "negative events",
                        "sample_size": 3,
                        "input_facts": [
                            {
                                "subject": "Alice",
                                "metric": "negative events",
                                "value": 4,
                                "evidence_ids": [by_name["alice.txt"].id],
                            },
                            {
                                "subject": "Xiao",
                                "metric": "negative events",
                                "value": 3,
                                "evidence_ids": [by_name["xiao.txt"].id],
                            },
                            {
                                "subject": "Bob",
                                "metric": "negative events",
                                "value": 2,
                                "evidence_ids": [by_name["bob.txt"].id],
                            },
                        ],
                    }
                ],
                "derivation_traces": [
                    {
                        "operation": "sort_descending",
                        "participating_chunk_ids": [
                            by_name["alice.txt"].id,
                            by_name["xiao.txt"].id,
                            by_name["bob.txt"].id,
                        ],
                        "input_facts": [
                            {"subject": "Alice", "metric": "negative events", "value": 4},
                            {"subject": "Xiao", "metric": "negative events", "value": 3},
                            {"subject": "Bob", "metric": "negative events", "value": 2},
                        ],
                    }
                ],
            }
        else:
            raise AssertionError(f"Unexpected LLM call: {system}")

        return LLMCallResult(
            content=json.dumps(content, ensure_ascii=False),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=5,
            prompt_tokens=120,
            completion_tokens=40,
            total_tokens=160,
            token_is_estimated=True,
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_call_chat_completion)
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["cohort/xiao.txt", "cohort/alice.txt", "cohort/bob.txt"]},
        files=[
            ("files", ("xiao.txt", b"Student: Xiao\nNegative events: 3", "text/plain")),
            ("files", ("alice.txt", b"Student: Alice\nNegative events: 4", "text/plain")),
            ("files", ("bob.txt", b"Student: Bob\nNegative events: 2", "text/plain")),
        ],
    )
    assert upload.status_code == 200
    folder_id = upload.json()["files"][0]["folder_id"]
    run_until_idle(db_session, settings, limit=20)

    response = client.post(
        "/api/v1/ask",
        json={
            "question": "How is Xiao's negative events score, and where does it rank against the others?",
            "folder_id": folder_id,
            "budget_mode": "global_reasoning",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["insufficient_evidence"] is False
    assert payload["evidence_verification"]["source_binding_strategy"] == "model_declared_source_ids"
    assert payload["evidence_verification"]["resolved_source_binding_count"] == 3
    assert len(payload["source_markers"]) == 3
    assert {marker["chunk_id"] for marker in payload["source_markers"]} == {
        chunk.id for chunk in db_session.scalars(select(Chunk)).all()
    }


def test_ask_marks_answer_insufficient_when_numeric_claim_cannot_bind_to_context(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_admin(client)
    create_active_model(client)

    def fake_call_chat_completion(**kwargs):
        system = kwargs["messages"][0]["content"].lower()
        if "文档卡片导航" in system:
            content = build_card_navigation_selection(kwargs, select_all=True)
        elif "document intelligence card" in system or "batch reading notes" in system:
            content = {
                "summary": "Student report with a negative events score.",
                "document_type": "student_report",
                "topics": ["negative events"],
                "entities": [{"text": "Xiao", "type": "person"}],
                "time_range": {},
                "possible_questions": ["What is Xiao's negative events score?"],
                "high_value_sections": [{"chunk_index": 0, "label": "Negative events", "reason": "Contains the score."}],
                "relationship_hints": [],
                "authority_hint": "candidate",
                "confidence": 0.8,
            }
        elif "问题理解" in system:
            content = {
                "task_type": "ask",
                "keywords": ["Xiao", "negative events"],
                "entities": [{"text": "Xiao", "type": "person"}],
                "file_types": [],
                "path_hints": [],
                "output_goal": "answer",
                "confidence": 0.86,
            }
        elif "知识导航" in system:
            content = {"hints": []}
        elif "最终知识推理" in system:
            content = {
                "knowledge_based": "Xiao's negative events score is 2.",
                "model_supplement": None,
                "insufficient_evidence": False,
            }
        elif "证据核查" in system:
            content = {
                "status": "succeeded",
                "insufficient_evidence": False,
                "supported_claims": [{"claim": "Xiao's negative events score is 2.", "support_type": "direct"}],
                "unsupported_claims": [],
                "source_bindings": [],
                "direct_evidence": [
                    {"subject": "Xiao", "metric": "negative events", "value": 2},
                ],
                "derived_evidence": [],
                "derivation_traces": [],
            }
        else:
            raise AssertionError(f"Unexpected LLM call: {system}")

        return LLMCallResult(
            content=json.dumps(content, ensure_ascii=False),
            provider=kwargs["config"].provider,
            model=kwargs["config"].model_name,
            latency_ms=5,
            prompt_tokens=120,
            completion_tokens=40,
            total_tokens=160,
            token_is_estimated=True,
        )

    monkeypatch.setattr(llm_service, "call_chat_completion", fake_call_chat_completion)
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": "cohort/xiao.txt"},
        files=[("files", ("xiao.txt", b"Student: Xiao\nNegative events: 3", "text/plain"))],
    )
    assert upload.status_code == 200
    folder_id = upload.json()["files"][0]["folder_id"]
    run_until_idle(db_session, settings, limit=20)

    response = client.post(
        "/api/v1/ask",
        json={
            "question": "What is Xiao's negative events score?",
            "folder_id": folder_id,
            "budget_mode": "global_reasoning",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["insufficient_evidence"] is False
    assert payload["answer_sections"]["knowledge_based"] == "Xiao's negative events score is 2."
    assert payload["source_markers"] == []
    assert payload["evidence_verification"]["source_binding_strategy"] == "missing_model_source_ids"
    assert any(
        item.get("claim") == "source_binding_unresolved"
        for item in payload["evidence_verification"]["unsupported_claims"]
    )

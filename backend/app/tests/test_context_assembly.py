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
from app.modules.context_assembly.models import ContextAssembly
from app.modules.files.models import File
from app.modules.knowledge_navigation.models import RetrievalTrace
from app.modules.document_intelligence.runtime import wait_for_document_intelligence_idle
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
        max_output_tokens=800,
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


def run_until_idle(db: Session, settings: Settings, *, limit: int = 20) -> None:
    for _ in range(limit):
        task = run_next_task(db, settings=settings, worker_id="test-worker")
        db.commit()
        if task is None:
            assert wait_for_document_intelligence_idle(timeout_seconds=10)
            db.expire_all()
            return
    raise AssertionError("Worker did not become idle.")


def test_context_package_from_attention_hints_includes_scope_sources_and_trace(
    client: TestClient,
    db_session: Session,
    settings: Settings,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": "project/alpha/overview.txt"},
        files=[
            (
                "files",
                (
                    "overview.txt",
                    b"Alpha renewal budget is 120 USD per seat.\n\nAlpha launch owners should review the pricing note.",
                    "text/plain",
                ),
            )
        ],
    )
    assert upload.status_code == 200
    run_until_idle(db_session, settings)

    search = client.post(
        "/api/v1/search",
        json={"query": "Alpha renewal budget", "rerank": True, "include_trace": True},
    )
    assert search.status_code == 200
    search_payload = search.json()
    assert search_payload["attention_hints"]

    context = client.post(
        "/api/v1/context",
        json={
            "query": "Alpha renewal budget",
            "attention_hints": search_payload["attention_hints"],
            "trace_id": search_payload["trace_id"],
            "budget_mode": "global_reasoning",
        },
    )
    assert context.status_code == 200
    payload = context.json()
    assert payload["context_assembly_id"]
    assert payload["assembly_mode"] == "global_reasoning"
    assert payload["llm_context"]
    assert payload["llm_context_summary"]["document_count"] == 1
    assert payload["llm_context_summary"]["compression_policy"] == "folder_map_then_document_cards_then_key_evidence_not_top_k_rag"
    assert payload["included_folders"]
    assert payload["included_documents"]
    assert payload["evidence_annotations"]
    assert payload["sources"]
    assert payload["source_markers"] == []
    assert all("source_marker" not in item for item in payload["evidence_annotations"])
    assert payload["token_budget"]["mode"] == "global_reasoning"
    assert payload["token_estimate"]["assembled_context_tokens"] > 0
    assert "文档：" in payload["assembled_context"]
    assert "selected" not in str(payload)

    assembly = db_session.get(ContextAssembly, payload["context_assembly_id"])
    assert assembly is not None
    assert assembly.retrieval_trace_id == search_payload["trace_id"]
    usage = db_session.scalar(select(TokenUsage).where(TokenUsage.mode == "context_assembly"))
    assert usage is not None
    assert usage.included_file_ids

    trace = db_session.get(RetrievalTrace, search_payload["trace_id"])
    assert trace is not None
    assert trace.assembly_mode == "global_reasoning"
    assert trace.included_documents
    assert trace.context_budget["mode"] == "global_reasoning"


def test_balanced_context_records_filtered_content_when_budget_is_tight(
    client: TestClient,
    db_session: Session,
    settings: Settings,
) -> None:
    init_admin(client)
    paragraphs = [
        f"Alpha budget paragraph {index}. " + ("renewal pricing details " * 60)
        for index in range(12)
    ]
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": "project/alpha/long-budget.txt"},
        files=[("files", ("long-budget.txt", "\n\n".join(paragraphs).encode("utf-8"), "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]
    run_until_idle(db_session, settings)

    context = client.post(
        "/api/v1/context",
        json={
            "query": "Alpha budget",
            "attention_hints": [
                {
                    "hint_id": f"file:{file_id}",
                    "target_type": "file",
                    "attention_target": {"file_id": file_id},
                    "important_score": 0.8,
                    "confidence": 0.7,
                    "reason": "Test file-level hint.",
                }
            ],
            "budget_mode": "balanced",
            "max_context_tokens": 900,
            "max_files": 1,
        },
    )
    assert context.status_code == 200
    payload = context.json()
    assert payload["assembly_mode"] == "balanced"
    assert payload["filtered_content"]
    assert payload["filter_reasons"]
    assert any(item["reason_code"] in {"over_token_budget", "low_relevance_in_balanced_mode"} for item in payload["filter_reasons"])
    assert payload["included_documents"][0]["content_sections"]


def test_context_detects_version_and_authority_conflicts(
    client: TestClient,
    db_session: Session,
    settings: Settings,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["contracts/policy.txt", "contracts/policy-new.txt"]},
        files=[
            ("files", ("policy-v1.txt", b"Policy price is 100.", "text/plain")),
            ("files", ("policy-v2.txt", b"Policy price is 200.", "text/plain")),
        ],
    )
    assert upload.status_code == 200
    first_id = upload.json()["files"][0]["id"]
    second_id = upload.json()["files"][1]["id"]
    run_until_idle(db_session, settings)

    first_file = db_session.get(File, first_id)
    second_file = db_session.get(File, second_id)
    assert first_file is not None
    assert second_file is not None
    second_file.logical_file_id = first_file.logical_file_id
    first_file.is_current = False
    second_file.is_authoritative = True
    db_session.commit()

    context = client.post(
        "/api/v1/context",
        json={
            "query": "Policy price",
            "attention_hints": [
                {"hint_id": f"file:{first_id}", "target_type": "file", "attention_target": {"file_id": first_id}},
                {"hint_id": f"file:{second_id}", "target_type": "file", "attention_target": {"file_id": second_id}},
            ],
            "budget_mode": "global_reasoning",
        },
    )
    assert context.status_code == 200
    conflicts = context.json()["conflicting_sources"]
    conflict_types = {item["type"] for item in conflicts}
    assert "multiple_versions" in conflict_types
    assert "outdated_version" in conflict_types
    assert "authority_mixed" in conflict_types

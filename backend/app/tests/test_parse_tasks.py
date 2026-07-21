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
from app.modules.files.models import File
from app.modules.parsing.models import Chunk
from app.modules.parsing.models import FileDocument
from app.modules.tasks.models import Task
from app.modules.tasks.service import run_task
from app.modules.tasks.service import run_next_task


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


def test_upload_creates_parse_task_and_worker_writes_document_chunks(
    client: TestClient,
    db_session: Session,
    settings: Settings,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("notes.txt", b"hello recollo\n\nsecond paragraph", "text/plain"))],
    )
    assert upload.status_code == 200
    payload = upload.json()
    file_id = payload["files"][0]["id"]
    task_id = payload["tasks"][0]["id"]
    assert payload["files"][0]["file_status"] == "pending_convert"
    assert payload["tasks"][0]["status"] == "queued"

    task = db_session.get(Task, task_id)
    assert task is not None
    run_next_task(db_session, settings=settings, worker_id="test-worker")
    db_session.commit()

    file = db_session.get(File, file_id)
    assert file is not None
    assert file.file_status == "ready"
    assert file.convert_status == "succeeded"
    assert file.text_extractable is True

    document = db_session.scalar(select(FileDocument).where(FileDocument.file_id == file_id))
    assert document is not None
    assert document.parse_status == "succeeded"
    assert document.chunk_count == 2

    chunks = db_session.scalars(select(Chunk).where(Chunk.file_id == file_id).order_by(Chunk.chunk_index)).all()
    assert len(chunks) == 2
    assert chunks[0].line_start == 1
    assert "hello recollo" in chunks[0].search_text

    content = client.get(f"/api/v1/files/{file_id}/content")
    assert content.status_code == 200
    assert content.json()["document"]["chunk_count"] == 2

    chunk_response = client.get(f"/api/v1/files/{file_id}/chunks")
    assert chunk_response.status_code == 200
    assert chunk_response.json()["items"][0]["line_start"] == 1


def test_parse_task_marks_scanned_pdf_unextractable(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    tmp_path: Path,
) -> None:
    from pypdf import PdfWriter

    init_admin(client)
    pdf_path = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    with pdf_path.open("wb") as target:
        writer.write(target)

    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("blank.pdf", pdf_path.read_bytes(), "application/pdf"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]

    run_next_task(db_session, settings=settings, worker_id="test-worker")
    db_session.commit()

    file = db_session.get(File, file_id)
    assert file is not None
    assert file.file_status == "ready"
    assert file.convert_status == "skipped"
    assert file.text_extractable is False

    document = db_session.scalar(select(FileDocument).where(FileDocument.file_id == file_id))
    assert document is not None
    assert document.parse_status == "skipped"
    assert document.chunk_count == 0
    assert document.parse_warnings[0]["code"] == "scanned_or_empty_pdf"


def test_chunk_long_text_fields_do_not_have_btree_indexes() -> None:
    index_names = {index.name for index in Chunk.__table__.indexes}

    assert "ix_chunks_title_path" not in index_names
    assert "ix_chunks_content" not in index_names
    assert "ix_chunks_normalized_content" not in index_names
    assert "ix_chunks_search_text" not in index_names


def test_parse_flush_failure_marks_task_and_file_failed(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("failure.txt", b"content", "text/plain"))],
    )
    assert upload.status_code == 200
    file_id = upload.json()["files"][0]["id"]
    file = db_session.get(File, file_id)
    assert file is not None

    task = Task(
        task_type="parse",
        status="running",
        priority=100,
        file_id=file.id,
        user_id=file.uploaded_by,
        payload={"file_id": file.id},
        progress=5,
        retry_count=0,
        max_retries=3,
    )
    file.file_status = "converting"
    file.convert_status = "running"
    db_session.add(task)
    db_session.commit()

    def fail_during_flush(db: Session, *, file: File, settings: Settings) -> FileDocument:
        documents = [
            FileDocument(
                file_id=file.id,
                parser_name="test",
                parser_version="1",
                parse_status="succeeded",
                language="unknown",
            )
            for _ in range(2)
        ]
        db.add_all(documents)
        db.flush()
        return documents[0]

    monkeypatch.setattr("app.modules.tasks.service.parse_file", fail_during_flush)
    result = run_task(db_session, task=task, settings=settings)
    db_session.commit()
    db_session.expire_all()

    stored_task = db_session.get(Task, result.id)
    stored_file = db_session.get(File, file.id)
    assert stored_task is not None
    assert stored_task.status == "failed"
    assert stored_task.error_code == "parse_exception"
    assert stored_task.error_message
    assert len(stored_task.error_message) <= 4000
    assert stored_file is not None
    assert stored_file.file_status == "failed"
    assert stored_file.convert_status == "failed"

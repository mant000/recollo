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
from app.modules.folder_scope.models import FolderNode
from app.modules.folder_scope.models import FolderScopeBlock
from app.modules.parsing.models import Chunk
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


def test_upload_builds_folder_tree_scope_and_chunk_anchors(
    client: TestClient,
    db_session: Session,
    settings: Settings,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["project/notes.txt", "project/brief.md"]},
        files=[
            ("files", ("notes.txt", b"hello recollo\n\nsecond paragraph", "text/plain")),
            ("files", ("brief.md", b"# Brief\n\nfolder scope", "text/markdown")),
        ],
    )
    assert upload.status_code == 200
    files = upload.json()["files"]
    folder_id = files[0]["folder_id"]
    assert folder_id
    assert files[0]["folder_path"] == "project"
    assert files[0]["ui_anchor"]["kind"] == "file"

    tree = client.get("/api/v1/folders/tree")
    assert tree.status_code == 200
    tree_payload = tree.json()
    assert tree_payload["roots"]
    assert any(node["name"] == "project" for node in tree_payload["nodes"])
    assert any(node["id"] == folder_id for node in tree_payload["nodes"])

    folder_detail = client.get(f"/api/v1/folders/{folder_id}")
    assert folder_detail.status_code == 200
    assert len(folder_detail.json()["files"]) == 2
    assert folder_detail.json()["scope_block"]["file_type_summary"]["txt"] == 1
    assert folder_detail.json()["scope_block"]["file_type_summary"]["md"] == 1

    run_next_task(db_session, settings=settings, worker_id="test-worker")
    db_session.commit()

    chunk = db_session.scalar(select(Chunk).order_by(Chunk.chunk_index.asc()))
    assert chunk is not None
    assert chunk.ui_anchor is not None
    assert chunk.ui_anchor["kind"] == "locator_chunk"
    assert chunk.ui_anchor["folder_id"] == folder_id

    folder = db_session.get(FolderNode, folder_id)
    assert folder is not None
    assert folder.descendant_file_count == 2

    scope = db_session.scalar(select(FolderScopeBlock).where(FolderScopeBlock.folder_node_id == folder_id))
    assert scope is not None
    assert scope.parse_index_summary["parse_status"]["succeeded"] == 2
    assert "notes.txt" in scope.scope_text


def test_loose_file_uploads_stay_at_workspace_root(client: TestClient, db_session: Session) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        files=[
            ("files", ("loose.txt", b"loose root file", "text/plain")),
            ("files", ("brief.md", b"# loose brief", "text/markdown")),
        ],
    )
    assert upload.status_code == 200
    payload = upload.json()
    assert all(file["folder_id"] is None for file in payload["files"])
    assert all(file["folder_path"] is None for file in payload["files"])
    assert all(file["display_path"] == file["original_name"] for file in payload["files"])

    tree = client.get("/api/v1/folders/tree")
    assert tree.status_code == 200
    assert tree.json() == {"nodes": [], "roots": []}

    root_files = client.get("/api/v1/files?folder_id=__root__")
    assert root_files.status_code == 200
    assert root_files.json()["total"] == 2

    stored_files = db_session.scalars(select(File)).all()
    assert {file.original_name for file in stored_files} == {"loose.txt", "brief.md"}
    assert all(file.folder_node_id is None for file in stored_files)


def test_folder_upload_keeps_relative_path_and_ask_placeholder_uses_scope(
    client: TestClient,
) -> None:
    init_admin(client)
    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": "project/docs/notes.txt"},
        files=[("files", ("notes.txt", b"folder level context", "text/plain"))],
    )
    assert upload.status_code == 200
    file_payload = upload.json()["files"][0]
    folder_id = file_payload["folder_id"]
    assert folder_id
    assert file_payload["original_name"] == "notes.txt"
    assert file_payload["source_path"] == "uploaded://project/docs/notes.txt"
    assert file_payload["folder_path"].endswith("project/docs")

    detail = client.get(f"/api/v1/folders/{folder_id}")
    assert detail.status_code == 200
    assert detail.json()["folder"]["display_path"].endswith("project/docs")
    assert detail.json()["scope_block"]["file_type_summary"]["txt"] == 1

    ask = client.post(
        "/api/v1/ask",
        json={
            "question": "Summarize this folder.",
            "folder_id": folder_id,
            "open_file_ids": [file_payload["id"]],
        },
    )
    assert ask.status_code == 200
    ask_payload = ask.json()
    assert ask_payload["status"] == "succeeded"
    assert ask_payload["model_status"]["available"] is False
    assert ask_payload["context_assembly_id"]
    assert ask_payload["answer_sections"]["knowledge_based"]
    assert any(item["folder_id"] == folder_id for item in ask_payload["assembled_context_summary"]["knowledge_scope"]["folders"])


def test_delete_folder_removes_subtree_files_but_keeps_root_files(
    client: TestClient,
) -> None:
    init_admin(client)
    loose = client.post(
        "/api/v1/files/upload",
        files=[("files", ("loose.txt", b"root", "text/plain"))],
    )
    assert loose.status_code == 200

    upload = client.post(
        "/api/v1/files/upload",
        data={"relative_paths": ["project/docs/notes.txt", "project/readme.md"]},
        files=[
            ("files", ("notes.txt", b"nested", "text/plain")),
            ("files", ("readme.md", b"# project", "text/markdown")),
        ],
    )
    assert upload.status_code == 200

    tree = client.get("/api/v1/folders/tree")
    assert tree.status_code == 200
    project = next(node for node in tree.json()["nodes"] if node["name"] == "project")

    delete_response = client.delete(f"/api/v1/folders/{project['id']}")
    assert delete_response.status_code == 200
    assert delete_response.json()["deleted_files"] == 2
    assert delete_response.json()["deleted_folders"] == 2

    tree_after_delete = client.get("/api/v1/folders/tree")
    assert tree_after_delete.status_code == 200
    assert tree_after_delete.json() == {"nodes": [], "roots": []}

    root_files = client.get("/api/v1/files?folder_id=__root__")
    assert root_files.status_code == 200
    assert root_files.json()["total"] == 1
    assert root_files.json()["items"][0]["original_name"] == "loose.txt"

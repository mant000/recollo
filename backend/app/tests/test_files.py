from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import func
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
from app.modules.audit.models import AuditLog
from app.modules.files.models import File
from app.modules.system.storage import resolve_storage_key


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


def create_user(client: TestClient, email: str) -> str:
    response = client.post(
        "/api/v1/users",
        json={
            "email": email,
            "password": "user-password",
            "display_name": email.split("@")[0],
            "role": "user",
        },
    )
    assert response.status_code == 200
    return response.json()["user"]["id"]


def login(client: TestClient, email: str, password: str = "user-password") -> None:
    client.cookies.clear()
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200


def test_user_can_upload_list_download_and_delete_own_files(
    client: TestClient,
    db_session: Session,
    settings: Settings,
) -> None:
    assert settings.max_file_size_mb == 100
    assert settings.max_upload_count == 20
    init_admin(client)
    create_user(client, "user@example.com")
    login(client, "user@example.com")

    upload = client.post(
        "/api/v1/files/upload",
        files=[
            ("files", ("notes.txt", b"hello recollo", "text/plain")),
            ("files", ("brief.md", b"# brief", "text/markdown")),
        ],
    )

    assert upload.status_code == 200
    uploaded = upload.json()["files"]
    assert len(uploaded) == 2
    file_id = uploaded[0]["id"]
    stored = db_session.get(File, file_id)
    assert stored is not None
    assert resolve_storage_key(settings, stored.storage_key).exists()

    listing = client.get("/api/v1/files")
    assert listing.status_code == 200
    assert listing.json()["total"] == 2

    download = client.get(f"/api/v1/files/{file_id}/download")
    assert download.status_code == 200
    assert download.content == b"hello recollo"

    delete = client.delete(f"/api/v1/files/{file_id}")
    assert delete.status_code == 200
    assert delete.json() == {"deleted": True}
    assert client.get(f"/api/v1/files/{file_id}/download").status_code == 404

    audit_actions = db_session.scalars(select(AuditLog.action)).all()
    assert "file.upload" in audit_actions
    assert "file.download" in audit_actions
    assert "file.delete" in audit_actions


def test_admin_can_manage_all_files_and_users_are_scoped(client: TestClient) -> None:
    init_admin(client)
    create_user(client, "owner@example.com")
    create_user(client, "other@example.com")

    login(client, "owner@example.com")
    upload = client.post(
        "/api/v1/files/upload",
        files=[("files", ("owner.txt", b"owner file", "text/plain"))],
    )
    assert upload.status_code == 200
    owner_file_id = upload.json()["files"][0]["id"]

    login(client, "other@example.com")
    assert client.get("/api/v1/files").json()["total"] == 0
    assert client.get(f"/api/v1/files/{owner_file_id}/download").status_code == 404
    assert client.delete(f"/api/v1/files/{owner_file_id}").status_code == 404

    login(client, "admin@example.com", "admin-password")
    admin_list = client.get("/api/v1/files")
    assert admin_list.status_code == 200
    assert admin_list.json()["total"] == 1
    assert admin_list.json()["items"][0]["uploaded_by"]["email"] == "owner@example.com"
    assert client.get(f"/api/v1/files/{owner_file_id}/download").status_code == 200
    assert client.delete(f"/api/v1/files/{owner_file_id}").status_code == 200


def test_upload_limits_write_failed_audit(
    client: TestClient,
    db_session: Session,
    settings: Settings,
) -> None:
    settings.max_file_size_mb = 1
    init_admin(client)

    response = client.post(
        "/api/v1/files/upload",
        files=[("files", ("large.bin", b"x" * (1024 * 1024 + 1), "application/octet-stream"))],
    )

    assert response.status_code == 400
    assert "max size" in response.json()["detail"]
    assert db_session.scalar(select(func.count()).select_from(File)) == 0
    failed_upload = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "file.upload", AuditLog.success.is_(False))
    )
    assert failed_upload is not None

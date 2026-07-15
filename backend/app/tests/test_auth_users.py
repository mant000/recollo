from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import models  # noqa: F401
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.modules.audit.models import AuditLog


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
def client(db_session: Session) -> Generator[TestClient, None, None]:
    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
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


def test_init_login_user_management_and_audit(client: TestClient, db_session: Session) -> None:
    assert client.get("/api/v1/auth/init-status").json() == {"initialized": False}

    init_admin(client)
    assert client.get("/api/v1/auth/init-status").json() == {"initialized": True}
    assert client.get("/api/v1/auth/me").json()["user"]["role"] == "admin"

    duplicate_init = client.post(
        "/api/v1/auth/init",
        json={
            "email": "other@example.com",
            "password": "admin-password",
            "display_name": "Other",
        },
    )
    assert duplicate_init.status_code == 400

    created = client.post(
        "/api/v1/users",
        json={
            "email": "user@example.com",
            "password": "user-password",
            "display_name": "User",
            "role": "user",
        },
    )
    assert created.status_code == 200
    user_id = created.json()["user"]["id"]

    disabled = client.patch(f"/api/v1/users/{user_id}", json={"status": "disabled"})
    assert disabled.status_code == 200
    assert disabled.json()["user"]["status"] == "disabled"

    client.cookies.clear()
    assert client.get("/api/v1/users").status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "user@example.com", "password": "user-password"}).status_code == 401

    audit_count = db_session.scalar(select(func.count()).select_from(AuditLog))
    assert audit_count >= 4


def test_non_admin_cannot_manage_users(client: TestClient) -> None:
    init_admin(client)
    response = client.post(
        "/api/v1/users",
        json={
            "email": "member@example.com",
            "password": "member-password",
            "display_name": "Member",
            "role": "user",
        },
    )
    assert response.status_code == 200

    client.cookies.clear()
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "member@example.com", "password": "member-password"},
    )
    assert login.status_code == 200
    assert client.get("/api/v1/users").status_code == 403


def test_cannot_disable_last_active_admin(client: TestClient) -> None:
    init_admin(client)
    admin_id = client.get("/api/v1/auth/me").json()["user"]["id"]

    response = client.patch(f"/api/v1/users/{admin_id}", json={"status": "disabled"})
    assert response.status_code == 400
    assert "last active admin" in response.json()["detail"]

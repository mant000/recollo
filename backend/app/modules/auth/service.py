from datetime import datetime
from datetime import timedelta
from datetime import timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.auth.models import UserSession
from app.modules.auth.security import generate_session_token
from app.modules.auth.security import hash_session_token
from app.modules.auth.security import verify_password
from app.modules.users.models import User
from app.modules.users.service import UserServiceError
from app.modules.users.service import create_user
from app.modules.users.service import get_user_by_email
from app.modules.users.service import has_admin


class AuthServiceError(ValueError):
    pass


def is_initialized(db: Session) -> bool:
    return has_admin(db)


def initialize_admin(
    db: Session,
    *,
    email: str,
    password: str,
    display_name: str,
) -> User:
    if is_initialized(db):
        raise AuthServiceError("System is already initialized.")
    try:
        return create_user(
            db,
            email=email,
            password=password,
            display_name=display_name,
            role="admin",
            status="active",
        )
    except UserServiceError as exc:
        raise AuthServiceError(str(exc)) from exc


def authenticate_user(db: Session, *, email: str, password: str) -> User:
    user = get_user_by_email(db, email)
    if not user or not verify_password(password, user.password_hash):
        raise AuthServiceError("Invalid email or password.")
    if user.status != "active":
        raise AuthServiceError("User is disabled.")
    return user


def create_session(db: Session, *, user: User, settings: Settings) -> tuple[str, UserSession]:
    token = generate_session_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.session_ttl_days)
    session = UserSession(
        user_id=user.id,
        token_hash=hash_session_token(token, settings.session_secret),
        expires_at=expires_at,
    )
    db.add(session)
    db.flush()
    return token, session


def get_session_user(db: Session, *, token: str, settings: Settings) -> User | None:
    token_hash = hash_session_token(token, settings.session_secret)
    now = datetime.now(timezone.utc)
    session = db.scalar(
        select(UserSession).where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
    )
    if not session:
        return None

    user = db.get(User, session.user_id)
    if not user or user.status != "active":
        session.revoked_at = now
        db.flush()
        return None

    session.last_seen_at = now
    db.flush()
    return user


def revoke_session(db: Session, *, token: str, settings: Settings) -> bool:
    token_hash = hash_session_token(token, settings.session_secret)
    session = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash))
    if not session or session.revoked_at is not None:
        return False
    session.revoked_at = datetime.now(timezone.utc)
    db.flush()
    return True


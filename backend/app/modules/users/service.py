from sqlalchemy import Select
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.auth.security import hash_password
from app.modules.users.models import User

VALID_ROLES = {"admin", "user"}
VALID_STATUSES = {"active", "disabled"}


class UserServiceError(ValueError):
    pass


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_email(email: str) -> str:
    normalized = normalize_email(email)
    if "@" not in normalized or normalized.startswith("@") or normalized.endswith("@"):
        raise UserServiceError("Invalid email address.")
    return normalized


def validate_role(role: str) -> str:
    if role not in VALID_ROLES:
        raise UserServiceError("Role must be admin or user.")
    return role


def validate_status(status: str) -> str:
    if status not in VALID_STATUSES:
        raise UserServiceError("Status must be active or disabled.")
    return status


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == normalize_email(email)))


def get_user(db: Session, user_id: str) -> User | None:
    return db.get(User, user_id)


def has_admin(db: Session) -> bool:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin")) > 0


def count_active_admins(db: Session) -> int:
    return db.scalar(
        select(func.count()).select_from(User).where(User.role == "admin", User.status == "active")
    )


def create_user(
    db: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    role: str = "user",
    status: str = "active",
) -> User:
    normalized_email = validate_email(email)
    validate_role(role)
    validate_status(status)
    if get_user_by_email(db, normalized_email):
        raise UserServiceError("Email already exists.")

    user = User(
        email=normalized_email,
        display_name=display_name.strip(),
        password_hash=hash_password(password),
        role=role,
        status=status,
    )
    db.add(user)
    db.flush()
    return user


def list_users(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    role: str | None = None,
    status: str | None = None,
) -> tuple[list[User], int]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    filters = []
    if role:
        filters.append(User.role == validate_role(role))
    if status:
        filters.append(User.status == validate_status(status))

    query: Select[tuple[User]] = select(User)
    count_query = select(func.count()).select_from(User)
    if filters:
        query = query.where(*filters)
        count_query = count_query.where(*filters)

    total = db.scalar(count_query)
    items = db.scalars(
        query.order_by(User.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return list(items), total


def update_user(
    db: Session,
    *,
    user: User,
    display_name: str | None = None,
    role: str | None = None,
    status: str | None = None,
) -> User:
    next_role = validate_role(role) if role is not None else user.role
    next_status = validate_status(status) if status is not None else user.status

    if user.role == "admin" and user.status == "active" and (next_role != "admin" or next_status != "active"):
        if count_active_admins(db) <= 1:
            raise UserServiceError("Cannot disable or demote the last active admin.")

    if display_name is not None:
        user.display_name = display_name.strip()
    user.role = next_role
    user.status = next_status
    db.flush()
    return user


def reset_password(db: Session, *, user: User, new_password: str) -> None:
    user.password_hash = hash_password(new_password)
    db.flush()


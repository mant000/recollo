from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Query
from fastapi import Request
from fastapi import status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.modules.audit.service import write_audit_log
from app.modules.auth.dependencies import require_admin
from app.modules.users.models import User
from app.modules.users.schemas import PasswordReset
from app.modules.users.schemas import UserCreate
from app.modules.users.schemas import UserListResponse
from app.modules.users.schemas import UserRead
from app.modules.users.schemas import UserUpdate
from app.modules.users.service import UserServiceError
from app.modules.users.service import create_user
from app.modules.users.service import get_user
from app.modules.users.service import list_users
from app.modules.users.service import reset_password
from app.modules.users.service import update_user

router = APIRouter()


@router.get("", response_model=UserListResponse)
def get_users(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    role: str | None = None,
    status_: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> UserListResponse:
    try:
        items, total = list_users(db, page=page, page_size=page_size, role=role, status=status_)
    except UserServiceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return UserListResponse(items=items, total=total)


@router.post("", response_model=dict)
def post_user(
    payload: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> dict[str, UserRead]:
    try:
        user = create_user(
            db,
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
            role=payload.role,
        )
        write_audit_log(
            db,
            action="user.create",
            actor=current_user,
            target_type="user",
            target_id=user.id,
            request=request,
            metadata={"email": user.email, "role": user.role},
        )
        db.commit()
    except UserServiceError as exc:
        db.rollback()
        write_audit_log(
            db,
            action="user.create",
            actor=current_user,
            target_type="user",
            success=False,
            error_message=str(exc),
            request=request,
            metadata={"email": payload.email, "role": payload.role},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"user": UserRead.model_validate(user)}


@router.get("/{user_id}", response_model=dict)
def get_user_detail(
    user_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict[str, UserRead]:
    user = get_user(db, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    return {"user": UserRead.model_validate(user)}


@router.patch("/{user_id}", response_model=dict)
def patch_user(
    user_id: str,
    payload: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> dict[str, UserRead]:
    user = get_user(db, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    try:
        updated = update_user(
            db,
            user=user,
            display_name=payload.display_name,
            role=payload.role,
            status=payload.status,
        )
        write_audit_log(
            db,
            action="user.update",
            actor=current_user,
            target_type="user",
            target_id=updated.id,
            request=request,
            metadata={"role": updated.role, "status": updated.status},
        )
        db.commit()
    except UserServiceError as exc:
        db.rollback()
        write_audit_log(
            db,
            action="user.update",
            actor=current_user,
            target_type="user",
            target_id=user.id,
            success=False,
            error_message=str(exc),
            request=request,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"user": UserRead.model_validate(updated)}


@router.post("/{user_id}/reset-password", response_model=dict)
def post_reset_password(
    user_id: str,
    payload: PasswordReset,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> dict[str, bool]:
    user = get_user(db, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    reset_password(db, user=user, new_password=payload.new_password)
    write_audit_log(
        db,
        action="user.reset_password",
        actor=current_user,
        target_type="user",
        target_id=user.id,
        request=request,
    )
    db.commit()
    return {"updated": True}


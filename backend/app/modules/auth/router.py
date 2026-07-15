from datetime import datetime
from datetime import timezone

from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from fastapi import Response
from fastapi import status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.config import get_settings
from app.db.session import get_db
from app.modules.audit.service import write_audit_log
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.schemas import InitRequest
from app.modules.auth.schemas import InitResponse
from app.modules.auth.schemas import InitStatusResponse
from app.modules.auth.schemas import LoginRequest
from app.modules.auth.schemas import LoginResponse
from app.modules.auth.schemas import LogoutResponse
from app.modules.auth.schemas import MeResponse
from app.modules.auth.service import AuthServiceError
from app.modules.auth.service import authenticate_user
from app.modules.auth.service import create_session
from app.modules.auth.service import initialize_admin
from app.modules.auth.service import is_initialized
from app.modules.auth.service import revoke_session
from app.modules.users.models import User

router = APIRouter()


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_ttl_days * 24 * 60 * 60,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(key=settings.session_cookie_name, path="/")


@router.get("/init-status", response_model=InitStatusResponse)
def get_init_status(db: Session = Depends(get_db)) -> InitStatusResponse:
    return InitStatusResponse(initialized=is_initialized(db))


@router.post("/init", response_model=InitResponse)
def init_admin(
    payload: InitRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> InitResponse:
    try:
        user = initialize_admin(
            db,
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
        )
        token, _ = create_session(db, user=user, settings=settings)
        write_audit_log(
            db,
            action="auth.init",
            actor=user,
            target_type="user",
            target_id=user.id,
            request=request,
            metadata={"email": user.email},
        )
        db.commit()
    except AuthServiceError as exc:
        db.rollback()
        write_audit_log(
            db,
            action="auth.init",
            actor_type="system",
            success=False,
            error_message=str(exc),
            request=request,
            metadata={"email": payload.email},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    set_session_cookie(response, settings, token)
    return InitResponse(user=user, initialized=True)


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LoginResponse:
    try:
        user = authenticate_user(db, email=payload.email, password=payload.password)
        token, session = create_session(db, user=user, settings=settings)
        user.last_login_at = datetime.now(timezone.utc)
        write_audit_log(
            db,
            action="auth.login",
            actor=user,
            target_type="user",
            target_id=user.id,
            request=request,
        )
        db.commit()
    except AuthServiceError as exc:
        db.rollback()
        write_audit_log(
            db,
            action="auth.login",
            actor_type="user",
            success=False,
            error_message=str(exc),
            request=request,
            metadata={"email": payload.email},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    set_session_cookie(response, settings, token)
    return LoginResponse(user=user, expires_at=session.expires_at)


@router.post("/logout", response_model=LogoutResponse)
def logout(
    response: Response,
    request: Request,
    session_token: str | None = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
) -> LogoutResponse:
    token = request.cookies.get(settings.session_cookie_name) or session_token
    if token:
        revoke_session(db, token=token, settings=settings)
    write_audit_log(
        db,
        action="auth.logout",
        actor=current_user,
        target_type="user",
        target_id=current_user.id,
        request=request,
    )
    db.commit()
    clear_session_cookie(response, settings)
    return LogoutResponse(logged_out=True)


@router.get("/me", response_model=MeResponse)
def me(current_user: User = Depends(get_current_user)) -> MeResponse:
    return MeResponse(user=current_user)

from fastapi import Request
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditLog
from app.modules.users.models import User


def write_audit_log(
    db: Session,
    *,
    action: str,
    actor: User | None = None,
    actor_type: str = "user",
    target_type: str | None = None,
    target_id: str | None = None,
    success: bool = True,
    error_message: str | None = None,
    request: Request | None = None,
    metadata: dict | None = None,
) -> AuditLog:
    log = AuditLog(
        actor_user_id=actor.id if actor else None,
        actor_type=actor_type,
        action=action,
        target_type=target_type,
        target_id=target_id,
        success=success,
        error_message=error_message,
        ip_address=request.client.host if request and request.client else None,
        user_agent=request.headers.get("user-agent") if request else None,
        metadata_=metadata,
    )
    db.add(log)
    return log


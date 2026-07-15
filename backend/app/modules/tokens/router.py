from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Query
from fastapi import status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.schemas import TokenUsageListResponse
from app.modules.tokens.schemas import TokenUsageSummary
from app.modules.tokens.service import list_token_usage
from app.modules.users.models import User

router = APIRouter()


@router.get("", response_model=TokenUsageListResponse)
def get_token_usage(
    user_id: str | None = None,
    task_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TokenUsageListResponse:
    items, total, summary = list_token_usage(
        db,
        user=current_user,
        page=page,
        page_size=page_size,
        task_id=task_id,
        provider=provider,
        model=model,
        user_id=user_id,
    )
    return TokenUsageListResponse(
        items=[TokenUsageSummary.model_validate(item) for item in items],
        total=total,
        summary=summary,
    )


@router.get("/{usage_id}", response_model=dict)
def get_token_usage_detail(
    usage_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, TokenUsageSummary]:
    usage = db.get(TokenUsage, usage_id)
    if not usage or (current_user.role != "admin" and usage.user_id != current_user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Token usage not found.")
    return {"token_usage": TokenUsageSummary.model_validate(usage)}

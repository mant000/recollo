from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.tokens.models import TokenUsage
from app.modules.users.models import User


def estimate_cost(
    *,
    price_config: dict | None,
    prompt_tokens: int,
    context_tokens: int,
    completion_tokens: int,
) -> Decimal | None:
    if not price_config:
        return None
    input_price = price_config.get("input_per_1k") or price_config.get("prompt_per_1k") or 0
    output_price = price_config.get("output_per_1k") or price_config.get("completion_per_1k") or 0
    try:
        input_cost = Decimal(str(input_price)) * Decimal(prompt_tokens + context_tokens) / Decimal(1000)
        output_cost = Decimal(str(output_price)) * Decimal(completion_tokens) / Decimal(1000)
        return input_cost + output_cost
    except Exception:
        return None


def record_token_usage(
    db: Session,
    *,
    task_id: str | None,
    user_id: str | None,
    provider: str,
    model: str,
    mode: str,
    prompt_tokens: int = 0,
    context_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int | None = None,
    token_is_estimated: bool = True,
    latency_ms: int = 0,
    estimated_cost: Decimal | None = None,
    included_folder_ids: list | None = None,
    included_file_ids: list | None = None,
    included_chunk_ids: list | None = None,
    filtered_files: list | None = None,
    filtered_chunks: list | None = None,
    success: bool = True,
    error_code: str | None = None,
    error_message: str | None = None,
) -> TokenUsage:
    usage = TokenUsage(
        task_id=task_id,
        user_id=user_id,
        provider=provider,
        model=model,
        mode=mode,
        prompt_tokens=max(prompt_tokens, 0),
        context_tokens=max(context_tokens, 0),
        completion_tokens=max(completion_tokens, 0),
        total_tokens=max(total_tokens if total_tokens is not None else prompt_tokens + context_tokens + completion_tokens, 0),
        token_is_estimated=token_is_estimated,
        latency_ms=max(latency_ms, 0),
        estimated_cost=estimated_cost,
        included_folder_ids=included_folder_ids,
        included_file_ids=included_file_ids,
        included_chunk_ids=included_chunk_ids,
        filtered_files=filtered_files,
        filtered_chunks=filtered_chunks,
        success=success,
        error_code=error_code,
        error_message=error_message,
    )
    db.add(usage)
    db.flush()
    return usage


def list_token_usage(
    db: Session,
    *,
    user: User,
    page: int = 1,
    page_size: int = 20,
    task_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    user_id: str | None = None,
) -> tuple[list[TokenUsage], int, dict]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    filters = []
    if user.role != "admin":
        filters.append(TokenUsage.user_id == user.id)
    elif user_id:
        filters.append(TokenUsage.user_id == user_id)
    if task_id:
        filters.append(TokenUsage.task_id == task_id)
    if provider:
        filters.append(TokenUsage.provider == provider)
    if model:
        filters.append(TokenUsage.model == model)

    total = db.scalar(select(func.count()).select_from(TokenUsage).where(*filters))
    token_sum = db.scalar(select(func.coalesce(func.sum(TokenUsage.total_tokens), 0)).where(*filters))
    success_count = db.scalar(select(func.count()).select_from(TokenUsage).where(*filters, TokenUsage.success.is_(True)))
    items = db.scalars(
        select(TokenUsage)
        .where(*filters)
        .order_by(TokenUsage.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    summary = {
        "total_tokens": int(token_sum or 0),
        "success_count": int(success_count or 0),
        "failure_count": int(total or 0) - int(success_count or 0),
    }
    return list(items), int(total or 0), summary

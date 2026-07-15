from fastapi import APIRouter
from fastapi import BackgroundTasks
from fastapi import Depends
from fastapi import HTTPException
from fastapi import status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.config import get_settings
from app.db.session import get_db
from app.modules.ask.schemas import AnswerSections
from app.modules.ask.schemas import AskRequest
from app.modules.ask.schemas import AskResponse
from app.modules.ask.service import AskModelError
from app.modules.ask.service import AskServiceError
from app.modules.ask.service import build_async_ask_response
from app.modules.ask.service import create_async_ask_task
from app.modules.ask.service import run_ask_pipeline
from app.modules.auth.dependencies import get_current_user
from app.modules.llm.adapters import LLMProviderError
from app.modules.llm.service import call_chat_completion
from app.modules.llm.service import get_active_model_config
from app.modules.parsing.chunking import estimate_tokens
from app.modules.tokens.service import estimate_cost
from app.modules.tokens.service import record_token_usage
from app.modules.tasks.service import run_task_by_id
from app.modules.users.models import User

router = APIRouter()


@router.post("/raw", response_model=AskResponse)
def ask_raw_model(
    body: AskRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> AskResponse:
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Question is required.")
    config = get_active_model_config(db)
    if not config:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No active model config.")

    messages = [
        {
            "role": "system",
            "content": (
                "你是一个通用 AI 助手。这里是 Recollo（拾卷）的临时原始模型调试通道。"
                "除非用户明确提供上下文，否则不要声称你使用了上传文件、文件夹范围、检索结果或引用来源。"
            ),
        },
        {"role": "user", "content": question},
    ]
    mode = "raw_chat"
    try:
        result = call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=1024,
        )
        cost = estimate_cost(
            price_config=config.price_config,
            prompt_tokens=result.prompt_tokens,
            context_tokens=0,
            completion_tokens=result.completion_tokens,
        )
        usage = record_token_usage(
            db,
            task_id=None,
            user_id=current_user.id,
            provider=config.provider,
            model=config.model_name,
            mode=mode,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.total_tokens,
            token_is_estimated=result.token_is_estimated,
            latency_ms=result.latency_ms,
            estimated_cost=cost,
            success=True,
        )
        db.commit()
        return AskResponse(
            answer=result.content,
            status="raw_model",
            answer_sections=AnswerSections(knowledge_based=result.content, model_supplement=None),
            model_status={
                "available": True,
                "provider": config.provider,
                "model": config.model_name,
                "latency_ms": result.latency_ms,
            },
            assembled_context_summary={
                "mode": "raw_model",
                "grounded_in_uploaded_files": False,
                "temporary_module": True,
                "folder_id": body.folder_id,
                "open_file_ids": body.open_file_ids,
            },
            attention_hints=[],
            sources=[],
            source_markers=[],
            token_usage={
                "items": [
                    {
                        "id": usage.id,
                        "provider": usage.provider,
                        "model": usage.model,
                        "mode": usage.mode,
                        "total_tokens": usage.total_tokens,
                        "token_is_estimated": usage.token_is_estimated,
                        "latency_ms": usage.latency_ms,
                        "success": usage.success,
                    }
                ],
                "total_tokens": usage.total_tokens,
                "token_is_estimated": usage.token_is_estimated,
            },
            insufficient_evidence=True,
            model_supplement_used=False,
            conflicting_sources=[],
            context_assembly_id=None,
            evidence_verification={
                "status": "skipped",
                "reason": "raw_model_channel_is_not_grounded_in_uploaded_files",
            },
        )
    except LLMProviderError as exc:
        prompt_tokens = sum(estimate_tokens(message.get("content", "")) for message in messages)
        record_token_usage(
            db,
            task_id=None,
            user_id=current_user.id,
            provider=config.provider,
            model=config.model_name,
            mode=mode,
            prompt_tokens=prompt_tokens,
            completion_tokens=0,
            total_tokens=prompt_tokens,
            token_is_estimated=True,
            latency_ms=0,
            success=False,
            error_code=exc.code,
            error_message=exc.message,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=exc.message) from exc


@router.post("", response_model=AskResponse)
def ask_knowledge_base(
    body: AskRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> AskResponse:
    try:
        if body.async_:
            task = create_async_ask_task(db, request=body, user=current_user)
            response = build_async_ask_response(task)
            task_bind = db.get_bind()
            db.commit()
            background_tasks.add_task(run_task_by_id, task.id, settings=settings, worker_id="api-ask", bind=task_bind)
            return response
        response = run_ask_pipeline(db, request=body, user=current_user, settings=settings)
        db.commit()
        return response
    except AskServiceError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except AskModelError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

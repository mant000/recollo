from __future__ import annotations

from datetime import datetime
from datetime import timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.llm.adapters import LLMCallResult
from app.modules.llm.adapters import LLMProviderError
from app.modules.llm.adapters import get_adapter
from app.modules.llm.budget import build_prompt_budget
from app.modules.llm.budget import estimate_message_tokens
from app.modules.llm.models import ModelConfig
from app.modules.llm.schemas import ModelConfigCreate
from app.modules.llm.schemas import ModelConfigSummary
from app.modules.llm.schemas import ModelConfigUpdate
from app.modules.llm.schemas import SUPPORTED_PROVIDERS
from app.modules.llm.security import protect_secret
from app.modules.llm.security import reveal_secret
from app.modules.parsing.chunking import estimate_tokens
from app.modules.tasks.models import Task
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.service import estimate_cost
from app.modules.tokens.service import record_token_usage
from app.modules.users.models import User


class ModelConfigError(ValueError):
    pass


TEST_MESSAGES = [
    {"role": "system", "content": "你是 Recollo（拾卷）的模型连通性检查器。"},
    {"role": "user", "content": "请只回复：ok"},
]


def serialize_model_config(config: ModelConfig) -> ModelConfigSummary:
    return ModelConfigSummary(
        id=config.id,
        provider=config.provider,
        name=config.name,
        base_url=config.base_url,
        model_name=config.model_name,
        context_window_tokens=config.context_window_tokens,
        max_output_tokens=config.max_output_tokens,
        is_active=config.is_active,
        is_local=config.is_local,
        price_config=config.price_config,
        last_test_status=config.last_test_status,
        last_test_at=config.last_test_at,
        last_error=config.last_error,
        has_api_key=bool(config.api_key_encrypted),
        created_by=config.created_by,
        created_at=config.created_at,
        updated_at=config.updated_at,
    )


def default_base_url(provider: str) -> str:
    if provider == "ollama":
        return "http://localhost:11434"
    if provider == "doubao":
        return "https://ark.cn-beijing.volces.com/api/v3"
    return "https://api.openai.com/v1"


def validate_provider(provider: str) -> None:
    if provider not in SUPPORTED_PROVIDERS:
        raise ModelConfigError(f"Unsupported provider: {provider}")


def infer_is_local(provider: str, value: bool | None) -> bool:
    if value is not None:
        return value
    return provider == "ollama"


def list_model_configs(db: Session) -> tuple[ModelConfig | None, list[ModelConfig]]:
    configs = db.scalars(select(ModelConfig).order_by(ModelConfig.created_at.desc())).all()
    active = next((config for config in configs if config.is_active), None)
    return active, list(configs)


def get_active_model_config(db: Session) -> ModelConfig | None:
    return db.scalar(select(ModelConfig).where(ModelConfig.is_active.is_(True)).order_by(ModelConfig.updated_at.desc()).limit(1))


def create_model_config(
    db: Session,
    *,
    payload: ModelConfigCreate,
    user: User,
    settings: Settings,
) -> ModelConfig:
    validate_provider(payload.provider)
    if payload.is_active:
        deactivate_model_configs(db)
    config = ModelConfig(
        provider=payload.provider,
        name=payload.name.strip() or payload.model_name,
        base_url=(payload.base_url or default_base_url(payload.provider)).strip().rstrip("/"),
        api_key_encrypted=protect_secret(payload.api_key, secret=settings.session_secret),
        model_name=payload.model_name.strip(),
        context_window_tokens=payload.context_window_tokens,
        max_output_tokens=payload.max_output_tokens,
        is_active=payload.is_active,
        is_local=infer_is_local(payload.provider, payload.is_local),
        price_config=payload.price_config,
        last_test_status="unknown",
        created_by=user.id,
    )
    if not config.model_name:
        raise ModelConfigError("Model name is required.")
    db.add(config)
    db.flush()
    return config


def update_model_config(
    db: Session,
    *,
    config: ModelConfig,
    payload: ModelConfigUpdate,
    settings: Settings,
) -> ModelConfig:
    if payload.is_active is True:
        deactivate_model_configs(db, except_id=config.id)
    if payload.name is not None:
        config.name = payload.name.strip() or config.name
    if payload.base_url is not None:
        config.base_url = payload.base_url.strip().rstrip("/")
    if payload.api_key is not None:
        config.api_key_encrypted = protect_secret(payload.api_key or None, secret=settings.session_secret)
    if payload.model_name is not None:
        config.model_name = payload.model_name.strip()
    if payload.context_window_tokens is not None:
        config.context_window_tokens = payload.context_window_tokens
    if payload.max_output_tokens is not None:
        config.max_output_tokens = payload.max_output_tokens
    if payload.price_config is not None:
        config.price_config = payload.price_config
    if payload.is_active is not None:
        config.is_active = payload.is_active
    if payload.is_local is not None:
        config.is_local = payload.is_local
    if not config.model_name:
        raise ModelConfigError("Model name is required.")
    db.flush()
    return config


def delete_model_config(db: Session, *, config: ModelConfig) -> None:
    db.delete(config)
    db.flush()


def deactivate_model_configs(db: Session, *, except_id: str | None = None) -> None:
    configs = db.scalars(select(ModelConfig).where(ModelConfig.is_active.is_(True))).all()
    for item in configs:
        if item.id != except_id:
            item.is_active = False


def create_model_connection_test_task(db: Session, *, config: ModelConfig, user: User | None) -> Task:
    task = Task(
        task_type="model_connection_test",
        status="queued",
        priority=80,
        user_id=user.id if user else None,
        payload={"model_config_id": config.id, "mode": "model_connection_test"},
        result=None,
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    db.add(task)
    db.flush()
    return task


def call_chat_completion(
    *,
    config: ModelConfig,
    messages: list[dict[str, str]],
    settings: Settings,
    max_tokens: int = 64,
    timeout_seconds: float | None = None,
) -> LLMCallResult:
    budget = build_prompt_budget(config=config, settings=settings, requested_output_tokens=max_tokens)
    estimated_prompt_tokens = estimate_message_tokens(messages)
    if estimated_prompt_tokens + max_tokens > budget.model_context_window:
        raise LLMProviderError(
            "prompt_exceeds_context_window",
            (
                "Estimated prompt exceeds configured model context window "
                f"({estimated_prompt_tokens}+{max_tokens}>{budget.model_context_window})."
            ),
        )
    timeout = timeout_seconds or float((config.price_config or {}).get("timeout_seconds") or settings.llm_default_timeout_seconds)
    adapter = get_adapter(config.provider)
    api_key = reveal_secret(config.api_key_encrypted, secret=settings.session_secret)
    return adapter.chat(
        base_url=config.base_url,
        api_key=api_key,
        model=config.model_name,
        messages=messages,
        max_tokens=max_tokens,
        timeout_seconds=timeout,
    )


def run_model_connection_test(
    db: Session,
    *,
    task: Task,
    settings: Settings,
) -> Task:
    payload = task.payload or {}
    config_id = payload.get("model_config_id")
    if not config_id:
        raise ModelConfigError("model_connection_test requires model_config_id.")
    config = db.get(ModelConfig, config_id)
    if not config:
        raise ModelConfigError("Model config no longer exists.")

    messages = payload.get("messages") or TEST_MESSAGES
    mode = payload.get("mode") or "model_connection_test"
    try:
        result = call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=int(payload.get("max_tokens") or 16),
        )
        cost = estimate_cost(
            price_config=config.price_config,
            prompt_tokens=result.prompt_tokens,
            context_tokens=0,
            completion_tokens=result.completion_tokens,
        )
        usage = record_token_usage(
            db,
            task_id=task.id,
            user_id=task.user_id,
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
        config.last_test_status = "success"
        config.last_test_at = datetime.now(timezone.utc)
        config.last_error = None
        task.status = "succeeded"
        task.progress = 100
        task.result = {
            "model_config_id": config.id,
            "provider": config.provider,
            "model": config.model_name,
            "latency_ms": result.latency_ms,
            "token_usage_id": usage.id,
            "content_preview": result.content[:200],
        }
        task.error_code = None
        task.error_message = None
    except LLMProviderError as exc:
        usage = record_failed_model_call(db, task=task, config=config, mode=mode, error_code=exc.code, error_message=exc.message, messages=messages)
        config.last_test_status = "failed"
        config.last_test_at = datetime.now(timezone.utc)
        config.last_error = exc.message
        task.status = "failed"
        task.progress = 100
        task.result = {
            "model_config_id": config.id,
            "provider": config.provider,
            "model": config.model_name,
            "token_usage_id": usage.id,
        }
        task.error_code = exc.code
        task.error_message = exc.message
    except Exception as exc:
        usage = record_failed_model_call(
            db,
            task=task,
            config=config,
            mode=mode,
            error_code="model_test_failed",
            error_message=str(exc),
            messages=messages,
        )
        config.last_test_status = "failed"
        config.last_test_at = datetime.now(timezone.utc)
        config.last_error = str(exc)
        task.status = "failed"
        task.progress = 100
        task.result = {
            "model_config_id": config.id,
            "provider": config.provider,
            "model": config.model_name,
            "token_usage_id": usage.id,
        }
        task.error_code = "model_test_failed"
        task.error_message = str(exc)
    task.finished_at = datetime.now(timezone.utc)
    db.flush()
    return task


def record_failed_model_call(
    db: Session,
    *,
    task: Task,
    config: ModelConfig,
    mode: str,
    error_code: str,
    error_message: str,
    messages: list[dict[str, str]],
) -> TokenUsage:
    prompt_tokens = sum(estimate_tokens(message.get("content", "")) for message in messages)
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=task.user_id,
        provider=config.provider,
        model=config.model_name,
        mode=mode,
        prompt_tokens=prompt_tokens,
        completion_tokens=0,
        total_tokens=prompt_tokens,
        token_is_estimated=True,
        latency_ms=0,
        success=False,
        error_code=error_code,
        error_message=error_message,
    )

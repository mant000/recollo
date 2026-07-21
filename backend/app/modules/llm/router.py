from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.config import get_settings
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.dependencies import require_admin
from app.modules.llm.models import ModelConfig
from app.modules.llm.schemas import ModelConfigCreate
from app.modules.llm.schemas import ModelConfigDeleteResponse
from app.modules.llm.schemas import ModelConfigListResponse
from app.modules.llm.schemas import ModelConfigResponse
from app.modules.llm.schemas import ModelConfigUpdate
from app.modules.llm.schemas import ModelConnectionTestResponse
from app.modules.llm.schemas import ModelStatusResponse
from app.modules.llm.service import ModelConfigError
from app.modules.llm.service import create_model_config
from app.modules.llm.service import create_model_connection_test_task
from app.modules.llm.service import delete_model_config
from app.modules.llm.service import get_active_model_config
from app.modules.llm.service import list_model_configs
from app.modules.llm.service import run_model_connection_test
from app.modules.llm.service import serialize_model_config
from app.modules.llm.service import update_model_config
from app.modules.tasks.models import Task
from app.modules.users.models import User

router = APIRouter()


@router.get("/model-config", response_model=ModelConfigListResponse)
def get_model_config(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> ModelConfigListResponse:
    active, configs = list_model_configs(db)
    return ModelConfigListResponse(
        active_config=serialize_model_config(active) if active else None,
        configs=[serialize_model_config(config) for config in configs],
    )


@router.post("/model-config", response_model=ModelConfigResponse)
def post_model_config(
    payload: ModelConfigCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    settings: Settings = Depends(get_settings),
) -> ModelConfigResponse:
    try:
        config = create_model_config(db, payload=payload, user=current_user, settings=settings)
        db.commit()
    except ModelConfigError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ModelConfigResponse(config=serialize_model_config(config))


@router.patch("/model-config/{config_id}", response_model=ModelConfigResponse)
def patch_model_config(
    config_id: str,
    payload: ModelConfigUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    settings: Settings = Depends(get_settings),
) -> ModelConfigResponse:
    config = db.get(ModelConfig, config_id)
    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model config not found.")
    try:
        update_model_config(db, config=config, payload=payload, settings=settings)
        db.commit()
    except ModelConfigError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ModelConfigResponse(config=serialize_model_config(config))


@router.delete("/model-config/{config_id}", response_model=ModelConfigDeleteResponse)
def delete_model_config_route(
    config_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> ModelConfigDeleteResponse:
    config = db.get(ModelConfig, config_id)
    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model config not found.")
    delete_model_config(db, config=config)
    db.commit()
    return ModelConfigDeleteResponse(deleted=True, id=config_id)


@router.post("/model-config/{config_id}/test", response_model=ModelConnectionTestResponse)
def test_model_config(
    config_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    settings: Settings = Depends(get_settings),
) -> ModelConnectionTestResponse:
    config = db.get(ModelConfig, config_id)
    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model config not found.")
    task = create_model_connection_test_task(db, config=config, user=current_user)
    task.status = "running"
    task.progress = 5
    run_model_connection_test(db, task=task, settings=settings)
    db.commit()
    token_usage_id = (task.result or {}).get("token_usage_id")
    return ModelConnectionTestResponse(
        status=task.status,
        task_id=task.id,
        token_usage_id=token_usage_id,
        latency_ms=(task.result or {}).get("latency_ms"),
        error=task.error_message,
    )


@router.get("/model-status", response_model=ModelStatusResponse)
def get_model_status(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> ModelStatusResponse:
    config = get_active_model_config(db)
    if not config:
        return ModelStatusResponse(available=False, last_error="no_active_model_config")
    recent_tasks = (
        db.query(Task)
        .filter(Task.task_type == "model_connection_test")
        .order_by(Task.created_at.desc())
        .limit(20)
        .all()
    )
    latest_task = next((task for task in recent_tasks if (task.payload or {}).get("model_config_id") == config.id), None)
    latency_ms = None
    if latest_task and latest_task.result:
        latency_ms = latest_task.result.get("latency_ms")
    return ModelStatusResponse(
        provider=config.provider,
        model=config.model_name,
        available=config.last_test_status == "success",
        latency_ms=latency_ms,
        last_error=config.last_error,
        last_test_at=config.last_test_at,
        config_id=config.id,
        context_window_tokens=config.context_window_tokens,
        max_input_tokens_per_request=config.max_input_tokens_per_request,
        max_output_tokens=config.max_output_tokens,
    )

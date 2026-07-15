from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.modules.auth.dependencies import require_admin
from app.modules.prompts.schemas import PromptConfigCreate
from app.modules.prompts.schemas import PromptConfigListResponse
from app.modules.prompts.schemas import PromptConfigResponse
from app.modules.prompts.schemas import PromptConfigSummary
from app.modules.prompts.schemas import PromptConfigUpdate
from app.modules.prompts.schemas import PromptTestRequest
from app.modules.prompts.schemas import PromptTestResponse
from app.modules.prompts.service import PromptConfigError
from app.modules.prompts.service import create_prompt_config
from app.modules.prompts.service import get_prompt_config
from app.modules.prompts.service import list_prompt_configs
from app.modules.prompts.service import render_prompt
from app.modules.prompts.service import restore_default_prompt
from app.modules.prompts.service import update_prompt_config
from app.modules.users.models import User

router = APIRouter()


@router.get("", response_model=PromptConfigListResponse)
def get_prompt_configs(
    prompt_type: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> PromptConfigListResponse:
    prompts = list_prompt_configs(db, prompt_type=prompt_type)
    db.commit()
    return PromptConfigListResponse(items=[PromptConfigSummary.model_validate(prompt) for prompt in prompts])


@router.get("/{prompt_id}", response_model=PromptConfigResponse)
def get_prompt_config_detail(
    prompt_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> PromptConfigResponse:
    prompt = get_prompt_config(db, prompt_id=prompt_id)
    if not prompt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Prompt config not found.")
    db.commit()
    return PromptConfigResponse(prompt_config=PromptConfigSummary.model_validate(prompt))


@router.post("", response_model=PromptConfigResponse)
def post_prompt_config(
    payload: PromptConfigCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> PromptConfigResponse:
    try:
        prompt = create_prompt_config(db, payload=payload, user=current_user)
        db.commit()
    except PromptConfigError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PromptConfigResponse(prompt_config=PromptConfigSummary.model_validate(prompt))


@router.patch("/{prompt_id}", response_model=PromptConfigResponse)
def patch_prompt_config(
    prompt_id: str,
    payload: PromptConfigUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> PromptConfigResponse:
    prompt = get_prompt_config(db, prompt_id=prompt_id)
    if not prompt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Prompt config not found.")
    try:
        update_prompt_config(db, prompt=prompt, payload=payload)
        db.commit()
    except PromptConfigError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PromptConfigResponse(prompt_config=PromptConfigSummary.model_validate(prompt))


@router.post("/{prompt_id}/restore-default", response_model=PromptConfigResponse)
def post_restore_default_prompt(
    prompt_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> PromptConfigResponse:
    prompt = get_prompt_config(db, prompt_id=prompt_id)
    if not prompt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Prompt config not found.")
    try:
        restored = restore_default_prompt(db, prompt=prompt)
        db.commit()
    except PromptConfigError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PromptConfigResponse(prompt_config=PromptConfigSummary.model_validate(restored))


@router.post("/{prompt_id}/test", response_model=PromptTestResponse)
def post_prompt_test(
    prompt_id: str,
    payload: PromptTestRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> PromptTestResponse:
    prompt = get_prompt_config(db, prompt_id=prompt_id)
    if not prompt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Prompt config not found.")
    rendered = render_prompt(prompt.content, payload.variables, sample_input=payload.sample_input)
    db.commit()
    return PromptTestResponse(rendered_prompt=rendered)

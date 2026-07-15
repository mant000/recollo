from __future__ import annotations

import re

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.prompts.defaults import DEFAULT_PROMPTS
from app.modules.prompts.models import PromptConfig
from app.modules.prompts.schemas import PromptConfigCreate
from app.modules.prompts.schemas import PromptConfigUpdate
from app.modules.users.models import User


class PromptConfigError(ValueError):
    pass


def ensure_default_prompts(db: Session) -> None:
    default_prompts = list(db.scalars(select(PromptConfig).where(PromptConfig.is_default.is_(True))).all())
    existing_by_type = {prompt.prompt_type: prompt for prompt in default_prompts}
    for prompt in default_prompts:
        if prompt.prompt_type not in DEFAULT_PROMPTS and prompt.is_active:
            prompt.is_active = False
    for prompt_type, content in DEFAULT_PROMPTS.items():
        existing = existing_by_type.get(prompt_type)
        if existing:
            if existing.content != content:
                existing.content = content
                existing.name = f"Default {prompt_type}"
            continue
        max_version = int(
            db.scalar(
                select(func.coalesce(func.max(PromptConfig.version), 0)).where(PromptConfig.prompt_type == prompt_type)
            )
            or 0
        )
        is_active = not bool(
            db.scalar(
                select(PromptConfig.id)
                .where(PromptConfig.prompt_type == prompt_type, PromptConfig.is_active.is_(True))
                .limit(1)
            )
        )
        if max_version:
            version = max_version + 1
        else:
            version = 1
        if not is_active and prompt_type in existing_by_type:
            continue
        prompt = PromptConfig(
            prompt_type=prompt_type,
            name=f"Default {prompt_type}",
            version=version,
            content=content,
            variables_schema={},
            is_default=True,
            is_active=is_active,
        )
        db.add(prompt)
    db.flush()


def list_prompt_configs(db: Session, *, prompt_type: str | None = None) -> list[PromptConfig]:
    ensure_default_prompts(db)
    filters = []
    if prompt_type:
        filters.append(PromptConfig.prompt_type == prompt_type)
    return list(db.scalars(select(PromptConfig).where(*filters).order_by(PromptConfig.prompt_type.asc(), PromptConfig.version.desc())).all())


def get_prompt_config(db: Session, *, prompt_id: str) -> PromptConfig | None:
    ensure_default_prompts(db)
    return db.get(PromptConfig, prompt_id)


def get_active_prompt(db: Session, *, prompt_type: str) -> PromptConfig | None:
    ensure_default_prompts(db)
    return db.scalar(
        select(PromptConfig)
        .where(PromptConfig.prompt_type == prompt_type, PromptConfig.is_active.is_(True))
        .order_by(PromptConfig.version.desc())
        .limit(1)
    )


def create_prompt_config(db: Session, *, payload: PromptConfigCreate, user: User) -> PromptConfig:
    if not payload.prompt_type.strip():
        raise PromptConfigError("Prompt type is required.")
    version = int(
        db.scalar(
            select(func.coalesce(func.max(PromptConfig.version), 0)).where(PromptConfig.prompt_type == payload.prompt_type)
        )
        or 0
    ) + 1
    if payload.is_active:
        deactivate_prompts(db, prompt_type=payload.prompt_type)
    prompt = PromptConfig(
        prompt_type=payload.prompt_type,
        name=payload.name.strip() or f"{payload.prompt_type} v{version}",
        version=version,
        content=payload.content,
        variables_schema=payload.variables_schema,
        is_default=False,
        is_active=payload.is_active,
        created_by=user.id,
    )
    db.add(prompt)
    db.flush()
    return prompt


def update_prompt_config(db: Session, *, prompt: PromptConfig, payload: PromptConfigUpdate) -> PromptConfig:
    if prompt.is_default and payload.content is not None:
        raise PromptConfigError("Default prompts cannot be edited directly. Create a custom prompt or restore default.")
    if payload.is_active is True:
        deactivate_prompts(db, prompt_type=prompt.prompt_type, except_id=prompt.id)
    if payload.name is not None:
        prompt.name = payload.name.strip() or prompt.name
    if payload.content is not None:
        prompt.content = payload.content
    if payload.variables_schema is not None:
        prompt.variables_schema = payload.variables_schema
    if payload.is_active is not None:
        prompt.is_active = payload.is_active
    db.flush()
    return prompt


def restore_default_prompt(db: Session, *, prompt: PromptConfig) -> PromptConfig:
    default = db.scalar(
        select(PromptConfig)
        .where(PromptConfig.prompt_type == prompt.prompt_type, PromptConfig.is_default.is_(True))
        .order_by(PromptConfig.version.asc())
        .limit(1)
    )
    if not default:
        raise PromptConfigError("Default prompt not found.")
    deactivate_prompts(db, prompt_type=prompt.prompt_type, except_id=default.id)
    default.is_active = True
    db.flush()
    return default


def deactivate_prompts(db: Session, *, prompt_type: str, except_id: str | None = None) -> None:
    prompts = db.scalars(select(PromptConfig).where(PromptConfig.prompt_type == prompt_type, PromptConfig.is_active.is_(True))).all()
    for item in prompts:
        if item.id != except_id:
            item.is_active = False


def render_prompt(content: str, variables: dict | None = None, *, sample_input: str | None = None) -> str:
    values = {str(key): str(value) for key, value in (variables or {}).items()}
    if sample_input is not None:
        values.setdefault("input", sample_input)
        values.setdefault("sample_input", sample_input)

    def replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        return values.get(key, match.group(0))

    return re.sub(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}", replace, content)

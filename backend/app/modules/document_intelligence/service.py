from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.folder_scope.models import FolderNode
from app.modules.document_intelligence.models import DocumentIntelligenceCard
from app.modules.files.models import File
from app.modules.folder_scope.models import FolderScopeBlock
from app.modules.folder_scope.service import user_can_access_folder
from app.modules.folder_scope.service import visible_files_for_folder_subtree
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMProviderError
from app.modules.llm.budget import build_prompt_budget
from app.modules.parsing.chunking import estimate_tokens
from app.modules.parsing.models import Chunk
from app.modules.parsing.models import FileDocument
from app.modules.prompts.parsing import parse_model_object
from app.modules.prompts.service import get_active_prompt
from app.modules.tasks.models import Task
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.service import estimate_cost
from app.modules.tokens.service import record_token_usage
from app.modules.users.models import User


class DocumentIntelligenceError(ValueError):
    pass


DOCUMENT_INTELLIGENCE_BATCH_MODE = "document_intelligence_batch"
DOCUMENT_INTELLIGENCE_REDUCE_MODE = "document_intelligence_reduce"
DOCUMENT_CARD_OUTPUT_CONTRACT = """
输出必须是一个可解析对象，只允许一个根对象，不要输出前言、解释或额外文本。
根对象必须包含且只需重点保证以下字段：
{
  "card_markdown": "# 文档理解卡\\n\\n## 摘要\\n...\\n\\n## 关键词\\n...\\n\\n## 关键事实与指标\\n...\\n\\n## 后续问答价值\\n...\\n\\n## 建议重点阅读位置\\n...",
  "source_chunks": [
    {
      "chunk_id": "必须原样复制输入中的真实 chunk_id",
      "reason": "说明该 chunk 为什么支撑这张理解卡"
    }
  ]
}
严格要求：
1. card_markdown 使用中文 Markdown，作为给后续模型阅读的文档理解卡正文。
2. source_chunks 至少包含 1 个对象。
3. source_chunks[].chunk_id 必须原样复制输入中的 chunk_id，不要使用 chunk_index 代替，不要编造 chunk_id。
4. 如果多个 chunk 都支撑理解卡，应全部列入 source_chunks。
5. 其它分析内容全部写进 card_markdown，不要为了拆字段而牺牲可读性。
"""

DOCUMENT_CARD_OUTPUT_CONTRACT = """
Document Intelligence Card output contract:

Preferred output is one parsable object:
{
  "card_markdown": "# Document Intelligence Card\\n\\n## Summary\\n...\\n\\n## Key points\\n...\\n\\n## Ask value\\n..."
}

Only card_markdown is required. Plain Markdown is also acceptable and will be stored as card_markdown.
This stage only writes the document understanding card. Keep all analysis in card_markdown.
"""


def get_card_for_file(db: Session, *, file_id: str) -> DocumentIntelligenceCard | None:
    return db.scalar(select(DocumentIntelligenceCard).where(DocumentIntelligenceCard.file_id == file_id))


def get_latest_intelligence_task_for_file(db: Session, *, file_id: str) -> Task | None:
    return db.scalar(
        select(Task)
        .where(Task.file_id == file_id, Task.task_type == "document_intelligence")
        .order_by(Task.created_at.desc())
        .limit(1)
    )


def create_document_intelligence_task(db: Session, *, file: File, user: User | None, force: bool = False) -> Task:
    document = db.scalar(select(FileDocument).where(FileDocument.file_id == file.id))
    if not document:
        raise DocumentIntelligenceError("File has no parsed document.")
    if not force:
        existing = get_latest_intelligence_task_for_file(db, file_id=file.id)
        if existing and existing.status in {"queued", "running"}:
            return existing

    task = Task(
        task_type="document_intelligence",
        status="queued",
        priority=140,
        file_id=file.id,
        user_id=user.id if user else file.uploaded_by,
        payload={"file_id": file.id, "file_document_id": document.id, "force": force},
        result=None,
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    db.add(task)
    db.flush()

    card = upsert_pending_card(db, file=file, document=document, task=task)
    set_file_intelligence_status(file, card.status)
    db.flush()
    return task


def create_bulk_document_intelligence_tasks(
    db: Session,
    *,
    user: User,
    folder_id: str | None = None,
    include_failed: bool = True,
    include_missing: bool = True,
    limit: int = 200,
) -> list[Task]:
    files = candidate_files_for_intelligence_rebuild(db, user=user, folder_id=folder_id)
    tasks: list[Task] = []
    for file in files:
        if len(tasks) >= limit:
            break
        card = get_card_for_file(db, file_id=file.id)
        if card and card.status == "succeeded":
            continue
        if card and card.status != "failed" and not include_missing:
            continue
        if card and card.status == "failed" and not include_failed:
            continue
        if not card and not include_missing:
            continue
        try:
            tasks.append(create_document_intelligence_task(db, file=file, user=user, force=True))
        except DocumentIntelligenceError:
            continue
    return tasks


def candidate_files_for_intelligence_rebuild(db: Session, *, user: User, folder_id: str | None) -> list[File]:
    if folder_id:
        folder = db.get(FolderNode, folder_id)
        if not folder or not user_can_access_folder(db, folder=folder, user=user):
            raise DocumentIntelligenceError("Folder not found.")
        files = visible_files_for_folder_subtree(db, folder=folder, user=user)
    else:
        filters = [File.deleted_at.is_(None), File.file_status != "deleted"]
        if user.role != "admin":
            filters.append(File.uploaded_by == user.id)
        files = list(db.scalars(select(File).where(*filters).order_by(File.uploaded_at.desc())).all())
    return [
        file
        for file in files
        if file.text_extractable
        and file.document
        and file.document.parse_status == "succeeded"
        and file.document.chunk_count > 0
    ]


def upsert_pending_card(db: Session, *, file: File, document: FileDocument, task: Task) -> DocumentIntelligenceCard:
    card = get_card_for_file(db, file_id=file.id)
    folder_scope_block_id = get_folder_scope_block_id(db, file=file)
    if not card:
        card = DocumentIntelligenceCard(
            file_id=file.id,
            file_document_id=document.id,
            folder_scope_block_id=folder_scope_block_id,
            task_id=task.id,
            status="pending",
        )
        db.add(card)
    else:
        card.file_document_id = document.id
        card.folder_scope_block_id = folder_scope_block_id
        card.task_id = task.id
        card.status = "pending"
        card.summary = None
        card.document_type = None
        card.topics = None
        card.entities = None
        card.time_range = None
        card.possible_questions = None
        card.high_value_sections = None
        card.relationship_hints = None
        card.authority_hint = None
        card.confidence = None
        card.prompt_version = None
        card.token_usage_id = None
        card.error_message = None
    db.flush()
    return card


def mark_task_terminal_without_card(
    db: Session,
    *,
    task: Task,
    file: File | None,
    status: str,
    code: str,
    message: str,
) -> Task:
    task.status = status
    task.progress = 100
    task.result = {"status": status, "reason": message}
    task.error_code = code
    task.error_message = message
    if status == "failed" and file and file.deleted_at is None and file.file_status != "deleted":
        set_file_intelligence_status(file, "failed", error=message)
    db.flush()
    return task


def render_document_card_prompt(*, file: File, context: dict[str, Any], prompt_content: str) -> str:
    style_guidance = strip_document_card_source_instructions(prompt_content)
    parts = [
        f"File name: {file.original_name}",
        "Task: write a reusable Document Intelligence Card for later question answering.",
        "Focus on purpose, key facts, entities, timelines, metrics, risks, decisions, and possible future Ask value.",
        "The card is navigation memory. It is not a final answer to any user question.",
    ]
    if style_guidance:
        parts.append(f"Style guidance:\n{style_guidance}")
    parts.append(f"Document content:\n{context['document_json']}")
    return "\n\n".join(parts)


def strip_document_card_source_instructions(prompt_content: str) -> str:
    blocked_terms = (
        "chunk_id",
        "chunk_index",
        "source_chunks",
        "attention_anchors",
        "candidate_anchors",
    )
    text = prompt_content or ""
    if any(term in text.lower() for term in blocked_terms):
        return ""
    kept: list[str] = []
    for line in text.splitlines():
        kept.append(line)
    return "\n".join(kept).strip()


def run_document_intelligence_task(db: Session, *, task: Task, settings: Settings) -> Task:
    file = task.file
    if not file:
        return mark_task_terminal_without_card(
            db,
            task=task,
            file=None,
            status="failed",
            code="file_missing",
            message="document_intelligence requires file.",
        )
    if file.deleted_at is not None or file.file_status == "deleted":
        return mark_task_terminal_without_card(
            db,
            task=task,
            file=file,
            status="canceled",
            code="file_deleted",
            message="File was deleted before document intelligence could run.",
        )
    document = db.scalar(select(FileDocument).where(FileDocument.file_id == file.id))
    if not document:
        return mark_task_terminal_without_card(
            db,
            task=task,
            file=file,
            status="failed",
            code="missing_parsed_document",
            message="File has no parsed document.",
        )

    card = get_card_for_file(db, file_id=file.id) or upsert_pending_card(db, file=file, document=document, task=task)
    card.status = "running"
    card.task_id = task.id
    set_file_intelligence_status(file, "running")
    db.flush()

    if document.parse_status == "failed":
        return mark_skipped(db, task=task, card=card, file=file, reason="Parsed document failed.")
    if not file.text_extractable or document.chunk_count <= 0:
        return mark_skipped(db, task=task, card=card, file=file, reason="No extractable text for document intelligence.")

    config = llm_service.get_active_model_config(db)
    if not config:
        return mark_failed(db, task=task, card=card, file=file, code="no_active_model_config", message="No active model config.")

    prompt = get_active_prompt(db, prompt_type="document_intelligence")
    prompt_version = prompt.version if prompt else 1
    context = build_document_intelligence_context(db, file=file, document=document, settings=settings)
    if context["filtered_chunks"]:
        return run_batched_document_intelligence_task(
            db,
            task=task,
            card=card,
            file=file,
            document=document,
            config=config,
            prompt_content=strip_document_card_source_instructions(prompt.content if prompt else ""),
            prompt_version=prompt_version,
            context=context,
            settings=settings,
        )
    prompt_text = render_document_card_prompt(
        file=file,
        context=context,
        prompt_content=prompt.content if prompt else "",
    )
    prompt_text = f"{prompt_text}\n\n{DOCUMENT_CARD_OUTPUT_CONTRACT}"
    messages = [
        {
            "role": "system",
            "content": (
                "你正在为 Recollo（拾卷）生成后台文档理解卡。请遵循用户提示词，输出可解析的结构化对象；"
                "允许使用严格 JSON，也允许使用类似 { key:\"value\" } 的字段块。"
                "文档理解卡用于知识导航、上下文组织和跨文件理解，不是最终答案，也不是最终证据。"
                "important_sections 中任何定位项都应尽量引用输入中真实存在的 chunk_id 或 chunk_index。"
            ),
        },
        {"role": "user", "content": prompt_text},
    ]
    messages[0]["content"] = (
        "You generate background Document Intelligence Cards for Recollo. "
        "This is long-term navigation memory for later Ask flows, not a final answer. "
        "Return plain Markdown or one parsable object with card_markdown."
    )

    try:
        result = llm_service.call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=settings.document_intelligence_max_output_tokens,
        )
    except LLMProviderError as exc:
        usage = record_failed_llm_call(db, task=task, config=config, messages=messages, code=exc.code, message=exc.message)
        card.token_usage_id = usage.id
        card.model_config_id = config.id
        return mark_failed(db, task=task, card=card, file=file, code=exc.code, message=exc.message)
    except Exception as exc:
        usage = record_failed_llm_call(db, task=task, config=config, messages=messages, code="document_intelligence_failed", message=str(exc))
        card.token_usage_id = usage.id
        card.model_config_id = config.id
        return mark_failed(db, task=task, card=card, file=file, code="document_intelligence_failed", message=str(exc))

    cost = estimate_cost(
        price_config=config.price_config,
        prompt_tokens=result.prompt_tokens,
        context_tokens=context["context_tokens"],
        completion_tokens=result.completion_tokens,
    )
    usage = record_token_usage(
        db,
        task_id=task.id,
        user_id=task.user_id,
        provider=config.provider,
        model=config.model_name,
        mode="document_intelligence",
        prompt_tokens=result.prompt_tokens,
        context_tokens=context["context_tokens"],
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
        token_is_estimated=result.token_is_estimated,
        latency_ms=result.latency_ms,
        estimated_cost=cost,
        included_folder_ids=context["included_folder_ids"],
        included_file_ids=[file.id],
        included_chunk_ids=context["candidate_chunk_ids"],
        filtered_chunks=context["filtered_chunks"],
        success=True,
    )

    try:
        payload = parse_document_card_payload(result.content)
        anchors = document_card_attention_anchors(
            payload,
            candidate_chunks=context["candidate_chunks"],
            file=file,
            document=document,
        )
    except Exception as exc:
        card.model_config_id = config.id
        card.prompt_version = prompt_version
        card.token_usage_id = usage.id
        return mark_failed(db, task=task, card=card, file=file, code="invalid_model_output", message=str(exc))

    return finalize_document_intelligence_card(
        db,
        task=task,
        card=card,
        file=file,
        payload=payload,
        anchors=anchors,
        config_id=config.id,
        prompt_version=prompt_version,
        usage=usage,
        filtered_chunk_count=len(context["filtered_chunks"]),
        mode="single_pass",
    )


def finalize_document_intelligence_card(
    db: Session,
    *,
    task: Task,
    card: DocumentIntelligenceCard,
    file: File,
    payload: dict[str, Any],
    anchors: list[dict[str, Any]],
    config_id: str,
    prompt_version: int,
    usage: TokenUsage,
    filtered_chunk_count: int,
    mode: str,
    batch_count: int = 1,
) -> Task:
    card.model_config_id = config_id
    card.status = "succeeded"
    card.summary = extract_card_markdown(payload)[:50000]
    card.document_type = coerce_text(payload.get("document_type"))[:100] if payload.get("document_type") else None
    card.topics = normalize_topics(payload)
    card.entities = payload.get("entities")
    card.time_range = normalize_time_range(payload)
    card.possible_questions = payload.get("possible_questions") if isinstance(payload.get("possible_questions"), list) else None
    card.high_value_sections = anchors
    card.relationship_hints = payload.get("relationships") or payload.get("relationship_hints")
    card.authority_hint = normalize_authority_hint(payload.get("authority_hint"))
    card.confidence = normalize_confidence(payload.get("confidence"))
    card.prompt_version = prompt_version
    card.token_usage_id = usage.id
    card.error_message = None

    task.status = "succeeded"
    task.progress = 100
    task.result = {
        "card_id": card.id,
        "status": card.status,
        "token_usage_id": usage.id,
        "attention_anchor_count": len(anchors),
        "card_format": "markdown_card_optional_attention_anchors",
        "filtered_chunk_count": filtered_chunk_count,
        "policy": "document_intelligence_attention_candidates_not_final_facts",
        "document_intelligence_mode": mode,
        "batch_count": batch_count,
    }
    task.error_code = None
    task.error_message = None
    set_file_intelligence_status(file, "succeeded")
    db.flush()
    return task


def run_batched_document_intelligence_task(
    db: Session,
    *,
    task: Task,
    card: DocumentIntelligenceCard,
    file: File,
    document: FileDocument,
    config,
    prompt_content: str,
    prompt_version: int,
    context: dict[str, Any],
    settings: Settings,
) -> Task:
    chunks = list(context["all_chunks"])
    prompt_budget = build_prompt_budget(
        config=config,
        settings=settings,
        requested_output_tokens=settings.document_intelligence_max_output_tokens,
    )
    batch_prompt_budget = document_intelligence_batch_budget(settings=settings, prompt_budget=prompt_budget)
    chunk_payloads = build_document_intelligence_chunk_payloads(
        chunks=chunks,
        max_chunk_tokens=max(batch_prompt_budget // 2, 800),
    )
    batches = build_document_intelligence_batches(chunk_payloads=chunk_payloads, target_tokens=batch_prompt_budget)
    batch_results: list[dict[str, Any]] = []
    batch_usage_ids: list[str] = []
    try:
        for index, batch in enumerate(batches):
            messages = build_document_intelligence_batch_messages(
                file=file,
                document=document,
                document_payload=context["document_payload"],
                batch=batch,
                batch_index=index + 1,
                batch_count=len(batches),
            )
            result = llm_service.call_chat_completion(
                config=config,
                messages=messages,
                settings=settings,
                max_tokens=min(settings.document_intelligence_max_output_tokens, 1000),
            )
            usage = record_document_intelligence_usage(
                db,
                task=task,
                config=config,
                messages=messages,
                result=result,
                mode=DOCUMENT_INTELLIGENCE_BATCH_MODE,
                context_tokens=sum(int(item.get("token_count_estimate") or 0) for item in batch),
                included_file_ids=[file.id],
                included_chunk_ids=unique_texts(item.get("_chunk_id") for item in batch),
            )
            batch_usage_ids.append(usage.id)
            batch_results.append(parse_document_intelligence_batch_result(result.content, batch_index=index + 1))
    except LLMProviderError as exc:
        usage = record_failed_llm_call(db, task=task, config=config, messages=messages, code=exc.code, message=exc.message)
        card.token_usage_id = usage.id
        card.model_config_id = config.id
        return mark_failed(db, task=task, card=card, file=file, code=exc.code, message=exc.message)
    except Exception as exc:
        usage = record_failed_llm_call(db, task=task, config=config, messages=messages if "messages" in locals() else [], code="document_intelligence_failed", message=str(exc))
        card.token_usage_id = usage.id
        card.model_config_id = config.id
        return mark_failed(db, task=task, card=card, file=file, code="document_intelligence_failed", message=str(exc))

    reduce_payload = build_document_intelligence_reduce_payload(
        file=file,
        document=document,
        document_payload=context["document_payload"],
        prompt_content=prompt_content,
        batch_results=batch_results,
        batch_count=len(batches),
        chunk_count=len(chunks),
    )
    reduce_messages = build_document_intelligence_reduce_messages(reduce_payload)
    try:
        reduce_result = llm_service.call_chat_completion(
            config=config,
            messages=reduce_messages,
            settings=settings,
            max_tokens=settings.document_intelligence_max_output_tokens,
        )
    except LLMProviderError as exc:
        usage = record_failed_llm_call(db, task=task, config=config, messages=reduce_messages, code=exc.code, message=exc.message)
        card.token_usage_id = usage.id
        card.model_config_id = config.id
        return mark_failed(db, task=task, card=card, file=file, code=exc.code, message=exc.message)

    reduce_usage = record_document_intelligence_usage(
        db,
        task=task,
        config=config,
        messages=reduce_messages,
        result=reduce_result,
        mode=DOCUMENT_INTELLIGENCE_REDUCE_MODE,
        context_tokens=estimate_tokens(json.dumps(batch_results, ensure_ascii=False)),
        included_file_ids=[file.id],
        included_chunk_ids=[chunk.id for chunk in chunks],
    )
    try:
        payload = parse_document_card_payload(reduce_result.content)
        anchors = document_card_attention_anchors(
            payload,
            candidate_chunks={chunk.chunk_index: chunk for chunk in chunks},
            file=file,
            document=document,
        )
    except Exception as exc:
        card.model_config_id = config.id
        card.prompt_version = prompt_version
        card.token_usage_id = reduce_usage.id
        return mark_failed(db, task=task, card=card, file=file, code="invalid_model_output", message=str(exc))

    task = finalize_document_intelligence_card(
        db,
        task=task,
        card=card,
        file=file,
        payload=payload,
        anchors=anchors,
        config_id=config.id,
        prompt_version=prompt_version,
        usage=reduce_usage,
        filtered_chunk_count=0,
        mode="batch_full_file",
        batch_count=len(batches),
    )
    task.result = {
        **(task.result or {}),
        "batch_usage_ids": batch_usage_ids,
        "coverage_policy": "all_file_chunks_read_in_token_safe_batches",
        "transport_segment_count": len(chunk_payloads),
    }
    db.flush()
    return task


def document_intelligence_batch_budget(*, settings: Settings, prompt_budget) -> int:
    configured_safe = int(settings.document_intelligence_max_tokens_per_file or 6000)
    provider_safe = int(prompt_budget.available_prompt_tokens)
    app_safe = int(settings.max_context_tokens or provider_safe)
    return max(min(configured_safe, provider_safe, app_safe), 2048)


def build_document_intelligence_chunk_payloads(*, chunks: list[Chunk], max_chunk_tokens: int) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for chunk in chunks:
        segments = split_text_for_document_intelligence(chunk.content, max_chunk_tokens=max_chunk_tokens)
        for index, segment in enumerate(segments):
            payloads.append(
                {
                    "_chunk_id": chunk.id,
                    "block_index": chunk.chunk_index + 1,
                    "chunk_type": chunk.chunk_type,
                    "title_path": chunk.title_path,
                    "page_start": chunk.page_start,
                    "line_start": chunk.line_start,
                    "line_end": chunk.line_end,
                    "sheet_name": chunk.sheet_name,
                    "row_start": chunk.row_start,
                    "row_end": chunk.row_end,
                    "slide_no": chunk.slide_no,
                    "segment_index": index + 1,
                    "segment_count": len(segments),
                    "content": segment,
                    "token_count_estimate": estimate_tokens(segment),
                }
            )
    return payloads


def prompt_batch_payloads(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for item in batch:
        sanitized.append({key: value for key, value in item.items() if not key.startswith("_")})
    return sanitized


def split_text_for_document_intelligence(text: str, *, max_chunk_tokens: int) -> list[str]:
    if estimate_tokens(text) <= max_chunk_tokens:
        return [text]
    segments: list[str] = []
    start = 0
    max_chars = max(max_chunk_tokens, 200)
    while start < len(text):
        end = min(start + max_chars, len(text))
        segment = text[start:end]
        while segment and estimate_tokens(segment) > max_chunk_tokens:
            end = start + max((end - start) // 2, 1)
            segment = text[start:end]
        if not segment:
            break
        segments.append(segment)
        start = end
    return segments or [text]


def build_document_intelligence_batches(*, chunk_payloads: list[dict[str, Any]], target_tokens: int) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    used = 0
    for payload in chunk_payloads:
        tokens = int(payload.get("token_count_estimate") or estimate_tokens(payload.get("content") or "")) + 140
        if current and used + tokens > target_tokens:
            batches.append(current)
            current = []
            used = 0
        current.append(payload)
        used += tokens
    if current:
        batches.append(current)
    return batches


def build_document_intelligence_batch_messages(
    *,
    file: File,
    document: FileDocument,
    document_payload: dict[str, Any],
    batch: list[dict[str, Any]],
    batch_index: int,
    batch_count: int,
) -> list[dict[str, str]]:
    payload = {
        "file": document_payload["file"],
        "document": {
            "id": document.id,
            "title": document.title,
            "parse_status": document.parse_status,
            "chunk_count": document.chunk_count,
            "token_count_estimate": document.token_count_estimate,
        },
        "batch": {
            "batch_index": batch_index,
            "batch_count": batch_count,
            "segment_count": len(batch),
        },
        "batch_chunks": prompt_batch_payloads(batch),
        "strict_output_instructions": (
            "输出一个可解析对象，包含 batch_markdown 和 source_chunks。"
            "source_chunks[].chunk_id 必须原样复制 batch_chunks 中的真实 chunk_id，不要编造。"
        ),
        "output_contract": {
            "batch_markdown": "本批次的中文 Markdown 阅读笔记，保留重要事实、指标、事件、对象、关键词和疑点。",
            "source_chunks": [{"chunk_id": "<必须原样复制 batch_chunks 中的真实 chunk_id>", "reason": "该 chunk 支撑本批次阅读笔记"}],
        },
    }
    payload["strict_output_instructions"] = (
        "Output one parsable object. Only batch_markdown is required. "
        "Write reading notes for this batch only."
    )
    payload["output_contract"] = {
        "batch_markdown": "Chinese Markdown reading notes for this batch. Keep important facts, indicators, entities, and reasons.",
    }
    return [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的文档理解卡分批阅读模型。你正在阅读单个文件的一部分原文。"
                "不要回答用户问题，不要生成最终文档卡；只提取本批次对长期知识导航有价值的信息。"
                "必须完整阅读 batch_chunks 中的内容，并只引用其中真实存在的 chunk_id/chunk_index。"
                "请输出可解析 JSON。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    messages[0]["content"] = (
        "You generate batch reading notes for a background Document Intelligence Card. "
        "Read the provided content blocks and return plain Markdown or one parsable object with batch_markdown."
    )
    return messages


def parse_document_intelligence_batch_result(content: str, *, batch_index: int) -> dict[str, Any]:
    try:
        payload = parse_model_json(content)
    except Exception:
        payload = {"batch_summary": content.strip()}
    return {
        "batch_index": batch_index,
        "batch_summary": coerce_text(payload.get("batch_markdown") or payload.get("batch_summary") or payload.get("summary")),
        "keywords": ensure_list(payload.get("keywords")),
        "entities": ensure_list(payload.get("entities")),
        "concepts": ensure_list(payload.get("concepts")),
        "facts": ensure_list(payload.get("facts")),
        "metrics": ensure_list(payload.get("metrics")),
        "events": ensure_list(payload.get("events")),
        "time_information": payload.get("time_information") if isinstance(payload.get("time_information"), dict) else {},
        "important_sections": ensure_list(payload.get("source_chunks") or payload.get("important_sections") or payload.get("high_value_sections")),
        "relationships": ensure_list(payload.get("relationships") or payload.get("relationship_hints")),
        "possible_questions": ensure_list(payload.get("possible_questions")),
        "uncertainties": ensure_list(payload.get("uncertainties")),
    }


def build_document_intelligence_reduce_payload(
    *,
    file: File,
    document: FileDocument,
    document_payload: dict[str, Any],
    prompt_content: str,
    batch_results: list[dict[str, Any]],
    batch_count: int,
    chunk_count: int,
) -> dict[str, Any]:
    payload = {
        "file": document_payload["file"],
        "document": {
            "id": document.id,
            "title": document.title,
            "parse_status": document.parse_status,
            "chunk_count": chunk_count,
            "token_count_estimate": document.token_count_estimate,
            "version": {
                "file_uploaded_at": file.uploaded_at.isoformat() if file.uploaded_at else None,
                "file_modified_at": file.modified_at.isoformat() if file.modified_at else None,
            },
        },
        "coverage": {
            "policy": "all_file_chunks_read_in_token_safe_batches",
            "batch_count": batch_count,
            "chunk_count": chunk_count,
        },
        "active_document_card_prompt": prompt_content,
        "strict_output_instructions": DOCUMENT_CARD_OUTPUT_CONTRACT,
        "batch_results": batch_results,
        "output_contract": {
            "card_markdown": "中文 Markdown 文档理解卡。内容包含摘要、关键词、关键事实与指标、后续问答价值、建议重点阅读位置。",
            "source_chunks": [{"chunk_id": "<必须原样复制 batch_results 或原始 chunk 中的真实 chunk_id>", "reason": "该 chunk 支撑理解卡"}],
        },
    }
    payload["strict_output_instructions"] = (
        "Output one parsable object. Only card_markdown is required. "
        "Write the combined reading notes only."
    )
    payload["output_contract"] = {
        "card_markdown": "Chinese Markdown document intelligence card. Keep summaries, key facts, questions, and reading guidance.",
    }
    return payload


def build_document_intelligence_reduce_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的文档理解卡合成模型。你会收到同一文件所有批次的阅读结果。"
                "请把这些批次合成为一张长期可导航的 Document Intelligence Card。"
                "这张卡用于后续 Ask 阶段判断应该精读哪些文件或 chunk，不是最终用户答案。"
                "important_sections 必须引用真实 chunk_id 或 chunk_index，禁止编造来源编号。"
                "请输出可解析 JSON。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    messages[0]["content"] = (
        "You synthesize multiple batch reading notes into one background Document Intelligence Card. "
        "Return plain Markdown or one parsable object with card_markdown."
    )
    return messages


def record_document_intelligence_usage(
    db: Session,
    *,
    task: Task,
    config,
    messages: list[dict[str, str]],
    result,
    mode: str,
    context_tokens: int,
    included_file_ids: list[str],
    included_chunk_ids: list[str],
) -> TokenUsage:
    cost = estimate_cost(
        price_config=config.price_config,
        prompt_tokens=result.prompt_tokens,
        context_tokens=context_tokens,
        completion_tokens=result.completion_tokens,
    )
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=task.user_id,
        provider=config.provider,
        model=config.model_name,
        mode=mode,
        prompt_tokens=result.prompt_tokens,
        context_tokens=context_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
        token_is_estimated=result.token_is_estimated,
        latency_ms=result.latency_ms,
        estimated_cost=cost,
        included_file_ids=included_file_ids,
        included_chunk_ids=included_chunk_ids,
        success=True,
    )


def build_document_intelligence_context(db: Session, *, file: File, document: FileDocument, settings: Settings) -> dict[str, Any]:
    chunks = db.scalars(select(Chunk).where(Chunk.file_document_id == document.id).order_by(Chunk.chunk_index.asc())).all()
    max_tokens = settings.document_intelligence_max_tokens_per_file
    max_chunks = settings.document_intelligence_max_candidate_chunks
    candidate_chunks: list[Chunk] = []
    filtered_chunks: list[dict[str, Any]] = []
    used_tokens = 0
    for chunk in chunks:
        chunk_tokens = chunk.token_count_estimate or estimate_tokens(chunk.content)
        if len(candidate_chunks) >= max_chunks or (candidate_chunks and used_tokens + chunk_tokens > max_tokens):
            filtered_chunks.append(
                {
                    "chunk_id": chunk.id,
                    "chunk_index": chunk.chunk_index,
                    "reason": "document_intelligence_budget",
                    "token_count_estimate": chunk_tokens,
                }
            )
            continue
        candidate_chunks.append(chunk)
        used_tokens += chunk_tokens

    folder_scope = get_folder_scope_block(db, file=file)
    content_blocks = [document_card_content_block(chunk=chunk) for chunk in candidate_chunks]
    document_payload = {
        "policy": "文档理解卡仅作为后台知识导航输入，不是最终证据，也不是上下文硬边界。",
        "file": {
            "id": file.id,
            "name": file.original_name,
            "display_path": file.display_path,
            "extension": file.extension,
            "source_type": file.source_type,
            "source_path": file.source_path,
            "is_authoritative": file.is_authoritative,
        },
        "document": {
            "id": document.id,
            "title": document.title,
            "parse_status": document.parse_status,
            "language": document.language,
            "page_count": document.page_count,
            "sheet_count": document.sheet_count,
            "slide_count": document.slide_count,
            "row_count": document.row_count,
            "chunk_count": document.chunk_count,
            "token_count_estimate": document.token_count_estimate,
            "preview": document.extracted_text_preview,
            "outline": document.outline,
        },
        "folder_scope": {
            "id": folder_scope.id if folder_scope else None,
            "scope_path": folder_scope.scope_path if folder_scope else None,
            "scope_name": folder_scope.scope_name if folder_scope else None,
            "scope_text": (folder_scope.scope_text[:2000] if folder_scope and folder_scope.scope_text else None),
        },
        "content_blocks": content_blocks,
        "filtered_blocks": [
            {
                "block_index": item["chunk_index"] + 1,
                "reason": item["reason"],
                "token_count_estimate": item["token_count_estimate"],
            }
            for item in filtered_chunks[:50]
        ],
    }
    return {
        "document_json": json.dumps(document_payload, ensure_ascii=False),
        "document_payload": document_payload,
        "all_chunks": list(chunks),
        "candidate_anchors": content_blocks,
        "candidate_chunk_ids": [chunk.id for chunk in candidate_chunks],
        "candidate_chunks": {chunk.chunk_index: chunk for chunk in candidate_chunks},
        "filtered_chunks": filtered_chunks,
        "context_tokens": used_tokens,
        "included_folder_ids": [folder_scope.id] if folder_scope else None,
    }


def document_card_content_block(*, chunk: Chunk) -> dict[str, Any]:
    return {
        "block_index": chunk.chunk_index + 1,
        "block_type": chunk.chunk_type,
        "title_path": chunk.title_path,
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "line_start": chunk.line_start,
        "line_end": chunk.line_end,
        "sheet_name": chunk.sheet_name,
        "row_start": chunk.row_start,
        "row_end": chunk.row_end,
        "column_start": chunk.column_start,
        "column_end": chunk.column_end,
        "slide_no": chunk.slide_no,
        "content": chunk.content[:2000],
    }


def chunk_anchor(*, file: File, chunk: Chunk, include_content: bool = False) -> dict[str, Any]:
    anchor = {
        "file_id": file.id,
        "file_name": file.original_name,
        "chunk_id": chunk.id,
        "chunk_index": chunk.chunk_index,
        "chunk_type": chunk.chunk_type,
        "title_path": chunk.title_path,
        "source_location": source_location(file=file, chunk=chunk),
        "ui_anchor": chunk.ui_anchor,
    }
    if include_content:
        anchor["content"] = chunk.content[:2000]
    else:
        anchor["excerpt"] = chunk.content[:500]
    return anchor


def source_location(*, file: File, chunk: Chunk) -> dict[str, Any]:
    return {
        "file_id": file.id,
        "file_name": file.original_name,
        "file_document_id": chunk.file_document_id,
        "chunk_id": chunk.id,
        "chunk_index": chunk.chunk_index,
        "source_type": file.source_type,
        "source_path": file.source_path,
        "display_path": file.display_path,
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "line_start": chunk.line_start,
        "line_end": chunk.line_end,
        "sheet_name": chunk.sheet_name,
        "row_start": chunk.row_start,
        "row_end": chunk.row_end,
        "column_start": chunk.column_start,
        "column_end": chunk.column_end,
        "slide_no": chunk.slide_no,
        "char_start": chunk.char_start,
        "char_end": chunk.char_end,
        "modified_at": file.modified_at.isoformat() if file.modified_at else None,
        "is_authoritative": file.is_authoritative,
    }


def parse_document_card_payload(content: str) -> dict[str, Any]:
    try:
        payload = parse_model_json(content)
    except Exception:
        payload = {"card_markdown": content.strip()}
    return normalize_document_card_payload(payload)


def normalize_document_card_payload(payload: dict[str, Any]) -> dict[str, Any]:
    card_markdown = extract_card_markdown(payload)
    if not card_markdown:
        raise DocumentIntelligenceError("Document intelligence card must include non-empty card_markdown.")
    source_chunks = first_list_value(
        payload,
        "source_chunks",
        "important_sections",
        "high_value_sections",
        "attention_anchors",
    )
    return {**payload, "card_markdown": card_markdown, "source_chunks": normalize_source_chunk_items(source_chunks)}


def extract_card_markdown(payload: dict[str, Any]) -> str:
    for key in ("card_markdown", "card_text", "markdown", "document_card", "summary"):
        value = coerce_text(payload.get(key)).strip()
        if value:
            return value
    return ""


def first_list_value(payload: dict[str, Any], *keys: str) -> list[Any]:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list) and value:
            return value
    return []


def normalize_source_chunk_items(raw_items: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in raw_items:
        if isinstance(item, str):
            normalized.append({"chunk_id": item})
        elif isinstance(item, dict):
            chunk_ids = item.get("chunk_ids")
            if isinstance(chunk_ids, list):
                for chunk_id in chunk_ids:
                    if isinstance(chunk_id, str):
                        normalized.append({**item, "chunk_id": chunk_id})
                continue
            normalized.append(item)
    return normalized


def document_card_attention_anchors(
    payload: dict[str, Any],
    *,
    candidate_chunks: dict[int, Chunk],
    file: File,
    document: FileDocument,
) -> list[dict[str, Any]]:
    anchors = validate_attention_anchors(
        normalize_source_chunk_items(
            first_list_value(payload, "source_chunks", "important_sections", "high_value_sections", "attention_anchors")
        ),
        candidate_chunks=candidate_chunks,
        file=file,
        document=document,
    )
    return anchors


def validate_document_card_source_chunks(raw_sources: Any, *, candidate_chunks: dict[int, Chunk], file: File, document: FileDocument) -> list[dict[str, Any]]:
    return document_card_attention_anchors(
        {"source_chunks": raw_sources if isinstance(raw_sources, list) else []},
        candidate_chunks=candidate_chunks,
        file=file,
        document=document,
    )


def validate_attention_anchors(raw_anchors: Any, *, candidate_chunks: dict[int, Chunk], file: File, document: FileDocument) -> list[dict[str, Any]]:
    if not isinstance(raw_anchors, list):
        return []
    chunk_by_id = {chunk.id: chunk for chunk in candidate_chunks.values()}
    anchors: list[dict[str, Any]] = []
    for item in raw_anchors:
        if not isinstance(item, dict):
            continue
        chunk = None
        chunk_id = item.get("chunk_id")
        if isinstance(chunk_id, str):
            chunk = chunk_by_id.get(chunk_id)
        if chunk is None:
            chunk_index = item.get("chunk_index")
            if isinstance(chunk_index, int):
                chunk = candidate_chunks.get(chunk_index)
        if not chunk:
            continue
        anchors.append(
            {
                "kind": "background_attention_anchor",
                "not_final_evidence": True,
                "file_id": file.id,
                "file_document_id": document.id,
                "chunk_id": chunk.id,
                "chunk_index": chunk.chunk_index,
                "label": coerce_text(item.get("label"))[:160] if item.get("label") else None,
                "reason": coerce_text(item.get("reason"))[:1000] if item.get("reason") else None,
                "anchor_type": coerce_text(item.get("anchor_type"))[:80] if item.get("anchor_type") else None,
                "importance": normalize_float(item.get("importance")),
                "source_location": source_location(file=file, chunk=chunk),
                "ui_anchor": chunk.ui_anchor,
                "excerpt": chunk.content[:500],
            }
        )
    return anchors


def normalize_topics(payload: dict[str, Any]) -> list | dict | None:
    merged: dict[str, Any] = {}
    for key in ("topics", "keywords", "concepts", "facts", "metrics", "events"):
        value = payload.get(key)
        if isinstance(value, (list, dict)):
            merged[key] = value
    purpose = coerce_text(payload.get("purpose"))
    if purpose:
        merged["purpose"] = purpose
    return merged or None


def normalize_time_range(payload: dict[str, Any]) -> dict | None:
    time_range = payload.get("time_range") if isinstance(payload.get("time_range"), dict) else {}
    version = payload.get("version") if isinstance(payload.get("version"), dict) else None
    time_information = payload.get("time_information") if isinstance(payload.get("time_information"), dict) else None
    if time_information:
        time_range = {**time_range, "time_information": time_information}
    if version:
        return {**time_range, "version": version}
    return time_range or None


def ensure_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def unique_texts(values) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = coerce_text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def parse_model_json(content: str) -> dict[str, Any]:
    data = parse_model_object(content)
    if not isinstance(data, dict):
        raise DocumentIntelligenceError("Model output must be a JSON object.")
    return data


def record_failed_llm_call(
    db: Session,
    *,
    task: Task,
    config,
    messages: list[dict[str, str]],
    code: str,
    message: str,
) -> TokenUsage:
    prompt_tokens = sum(estimate_tokens(item.get("content", "")) for item in messages)
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=task.user_id,
        provider=config.provider,
        model=config.model_name,
        mode="document_intelligence",
        prompt_tokens=prompt_tokens,
        completion_tokens=0,
        total_tokens=prompt_tokens,
        token_is_estimated=True,
        latency_ms=0,
        success=False,
        error_code=code,
        error_message=message,
    )


def mark_skipped(db: Session, *, task: Task, card: DocumentIntelligenceCard, file: File, reason: str) -> Task:
    card.status = "skipped"
    card.error_message = reason
    card.summary = reason
    task.status = "succeeded"
    task.progress = 100
    task.result = {"card_id": card.id, "status": card.status, "reason": reason}
    task.error_code = None
    task.error_message = None
    set_file_intelligence_status(file, "skipped")
    db.flush()
    return task


def mark_failed(db: Session, *, task: Task, card: DocumentIntelligenceCard, file: File, code: str, message: str) -> Task:
    card.status = "failed"
    card.error_message = message
    task.status = "failed"
    task.progress = 100
    task.result = {"card_id": card.id, "status": card.status}
    task.error_code = code
    task.error_message = message
    set_file_intelligence_status(file, "failed", error=message)
    db.flush()
    return task


def set_file_intelligence_status(file: File, status: str, *, error: str | None = None) -> None:
    metadata = {**(file.metadata_ or {})}
    metadata["intelligence_status"] = status
    if error:
        metadata["intelligence_error"] = error
    elif status in {"pending", "running", "succeeded", "skipped"}:
        metadata.pop("intelligence_error", None)
    file.metadata_ = metadata


def get_folder_scope_block(db: Session, *, file: File) -> FolderScopeBlock | None:
    if not file.folder_node_id:
        return None
    return db.scalar(select(FolderScopeBlock).where(FolderScopeBlock.folder_node_id == file.folder_node_id))


def get_folder_scope_block_id(db: Session, *, file: File) -> str | None:
    block = get_folder_scope_block(db, file=file)
    return block.id if block else None


def normalize_confidence(value: Any) -> Decimal | None:
    normalized = normalize_float(value)
    if normalized is None:
        return None
    return Decimal(str(normalized)).quantize(Decimal("0.0001"))


def normalize_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return min(max(number, 0.0), 1.0)


def normalize_authority_hint(value: Any) -> str:
    text = coerce_text(value).lower().strip()
    allowed = {"authoritative", "candidate", "outdated", "conflicting", "unknown"}
    return text if text in allowed else "unknown"


def coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()

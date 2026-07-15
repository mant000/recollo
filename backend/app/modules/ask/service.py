from __future__ import annotations

import json
import re
import time
from datetime import datetime
from datetime import timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.context_assembly.models import ContextAssembly
from app.modules.context_assembly.schemas import ContextAssemblyResponse
from app.modules.document_intelligence.models import DocumentIntelligenceCard
from app.modules.files.models import File
from app.modules.files.service import get_file_for_user
from app.modules.folder_scope.models import FolderNode
from app.modules.folder_scope.service import user_can_access_folder
from app.modules.global_reading.service import GlobalReadingResult
from app.modules.global_reading.service import merge_reading_sources_into_context
from app.modules.global_reading.service import run_global_reading
from app.modules.global_reading.service import should_use_global_reading
from app.modules.intent_router.schemas import IntentRoute
from app.modules.intent_router.service import route_intent
from app.modules.context_assembly.service import rebuild_llm_context_for_budget
from app.modules.knowledge_navigation.models import RetrievalTrace
from app.modules.knowledge_navigation.service import chunk_marker
from app.modules.knowledge_navigation.service import file_marker
from app.modules.knowledge_navigation.service import list_visible_files
from app.modules.knowledge_navigation.service import normalize_text
from app.modules.knowledge_navigation.service import parse_model_json
from app.modules.knowledge_navigation.service import query_terms
from app.modules.knowledge_navigation.service import source_ref_for_chunk
from app.modules.knowledge_navigation.service import source_ref_for_file
from app.modules.context_assembly.service import document_summary
from app.modules.context_assembly.service import aggregate_filter_reasons
from app.modules.context_assembly.service import filter_item
from app.modules.context_assembly.service import format_card_value
from app.modules.context_assembly.service import iso_datetime
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMProviderError
from app.modules.llm.budget import build_prompt_budget
from app.modules.llm.budget import estimate_json_tokens
from app.modules.llm.budget import estimate_message_tokens
from app.modules.llm.budget import estimate_text_tokens
from app.modules.llm.budget import get_model_max_output_tokens
from app.modules.llm.budget import is_context_limit_error
from app.modules.parsing.models import Chunk
from app.modules.prompts.service import get_active_prompt
from app.modules.prompts.service import render_prompt
from app.modules.tasks.models import Task
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.service import estimate_cost
from app.modules.tokens.service import record_token_usage
from app.modules.users.models import User

from .schemas import AnswerSections
from .schemas import AskRequest
from .schemas import AskResponse


class AskServiceError(ValueError):
    pass


class AskModelError(RuntimeError):
    pass


def run_ask_pipeline(
    db: Session,
    *,
    request: AskRequest,
    user: User,
    settings: Settings,
    task: Task | None = None,
) -> AskResponse:
    question = request.question.strip()
    if not question:
        raise AskServiceError("Question is required.")
    if request.async_ and task is None:
        raise AskServiceError("Async Ask must be started as a background task.")
    request = request.model_copy(update={"async_": False})

    pipeline_started_at = time.monotonic()
    try:
        filters = build_filters(db, request=request, user=user)
        intent_route = route_intent(question)
        if task is None:
            task = create_ask_task(db, request=request, user=user, filters=filters)
        else:
            current_payload = task.payload if isinstance(task.payload, dict) else {}
            task.payload = {
                **current_payload,
                **request.model_dump(by_alias=True),
                "async": bool(current_payload.get("async")),
                "filters": filters,
            }
        task.payload = {**(task.payload or {}), "intent_route": intent_route.model_dump()}
        record_ask_stage(
            db,
            task=task,
            stage="intent_routing",
            label="问题入口检查",
            progress=15,
            details={
                "intent": intent_route.intent,
                "should_use_knowledge_pipeline": intent_route.should_use_knowledge_pipeline,
                "confidence": intent_route.confidence,
            },
        )
        if not intent_route.should_use_knowledge_pipeline:
            response = build_intent_routed_response(
                db,
                question=question,
                request=request,
                user=user,
                filters=filters,
                task=task,
                intent_route=intent_route,
            )
            finish_intent_routed_task(db, task=task, response=response, intent_route=intent_route)
            return response

        record_ask_stage(
            db,
            task=task,
            stage="document_card_navigation",
            label="文档卡片导航",
            progress=25,
            details={
                "policy": "model_selects_files_from_document_cards_then_backend_reads_selected_files",
                "budget_mode": request.budget_mode,
                "folder_id": request.folder_id,
            },
        )
        card_navigation = run_document_card_navigation(
            db,
            question=question,
            filters=filters,
            user=user,
            settings=settings,
            task=task,
            pipeline_started_at=pipeline_started_at,
        )
        record_ask_stage(
            db,
            task=task,
            stage="document_card_navigation",
            label="文档卡片导航",
            progress=35,
            details=card_navigation["summary"],
        )
        context = build_selected_file_source_pack(
            db,
            question=question,
            request=request,
            filters=filters,
            selected_file_ids=card_navigation["selected_file_ids"],
            card_navigation=card_navigation,
            user=user,
            settings=settings,
        )
        bind_context_to_task(db, context=context, task=task)
        record_ask_stage(
            db,
            task=task,
            stage="context_assembly",
            label="读取选中文件原文",
            progress=50,
            details={
                "trace_id": context.trace_id,
                "source_pack_mode": context.llm_context_summary.get("source_pack_mode"),
                "selected_file_count": len(card_navigation["selected_file_ids"]),
                "included_document_count": len(context.included_documents),
                "included_chunk_count": len(context.evidence_annotations),
            },
        )
        record_ask_stage(
            db,
            task=task,
            stage="llm_context_budgeting",
            label="检查上下文长度",
            progress=58,
            details={
                "context_assembly_id": context.context_assembly_id,
                "included_document_count": len(context.included_documents),
                "evidence_annotation_count": len(context.evidence_annotations),
                "llm_context_summary": context.llm_context_summary,
            },
        )

        model_config = llm_service.get_active_model_config(db)
        reading_result: GlobalReadingResult | None = None
        if should_use_global_reading(context=context, settings=settings, config=model_config):
            record_ask_stage(
                db,
                task=task,
                stage="global_knowledge_reading",
                label="分批阅读知识库",
                progress=63,
                details={
                    "reason": "Context exceeds safe single-call prompt budget or broad folder scope requires multi-pass reading.",
                    "llm_context_summary": context.llm_context_summary,
                },
            )
            reading_result = run_global_reading(
                db,
                question=question,
                context=context,
                user=user,
                settings=settings,
                task=task,
                pipeline_started_at=pipeline_started_at,
            )
            merge_reading_sources_into_context(context, reading_result)
            context.llm_context_summary = {
                **(context.llm_context_summary or {}),
                "global_reading": reading_result.summary,
            }

        record_ask_stage(
            db,
            task=task,
            stage="final_answer_generation",
            label="生成回答",
            progress=68,
            details={"strict_knowledge": request.strict_knowledge, "allow_model_supplement": request.allow_model_supplement},
        )
        sections, final_usage, model_status = generate_final_answer(
            db,
            question=question,
            request=request,
            context=context,
            reading_result=reading_result,
            user=user,
            settings=settings,
            task=task,
            pipeline_started_at=pipeline_started_at,
        )
        record_ask_stage(
            db,
            task=task,
            stage="evidence_verification",
            label="核验证据与推导",
            progress=84,
            details={
                "model_available": bool(model_status.get("available")),
                "estimated_message_tokens": model_status.get("estimated_message_tokens"),
                "context_window_tokens": model_status.get("context_window_tokens"),
            },
        )
        verification, verification_usage = verify_answer_evidence(
            db,
            question=question,
            request=request,
            context=context,
            sections=sections,
            user=user,
            settings=settings,
            task=task,
            pipeline_started_at=pipeline_started_at,
        )
        sections, insufficient_evidence, model_supplement_used = apply_verification_policy(
            sections=sections,
            verification=verification,
            context=context,
            allow_model_supplement=request.allow_model_supplement,
        )
        record_ask_stage(
            db,
            task=task,
            stage="source_marker_binding",
            label="绑定来源标记",
            progress=92,
            details={
                "verified_binding_count": len(verification.get("source_bindings") or []),
                "insufficient_evidence": insufficient_evidence,
            },
        )
        answer = render_answer(sections)
        reading_usages = reading_result.token_usages if reading_result else []
        token_usage = aggregate_token_usage(context.token_usage, card_navigation.get("token_usage"), *reading_usages, final_usage, verification_usage)
        verified_sources, verified_markers = build_verified_sources_and_markers(
            db,
            context=context,
            verification=verification,
        )

        sources = verified_sources if request.return_sources else []
        source_markers = verified_markers if request.return_sources else []
        response = AskResponse(
            task_id=task.id,
            answer=answer,
            status="succeeded",
            answer_sections=AnswerSections(**sections),
            model_status=model_status,
            assembled_context_summary=build_context_summary(context, model_supplement_used=model_supplement_used),
            attention_hints=context.attention_hints if request.return_attention_hints else [],
            sources=sources,
            source_markers=source_markers,
            token_usage=token_usage,
            insufficient_evidence=insufficient_evidence,
            model_supplement_used=model_supplement_used,
            conflicting_sources=context.conflicting_sources,
            direct_evidence=verification.get("direct_evidence") if isinstance(verification.get("direct_evidence"), list) else [],
            derived_evidence=verification.get("derived_evidence") if isinstance(verification.get("derived_evidence"), list) else [],
            derivation_traces=verification.get("derivation_traces") if isinstance(verification.get("derivation_traces"), list) else [],
            trace_id=context.trace_id,
            context_assembly_id=context.context_assembly_id,
            evidence_verification=verification,
        )
        finish_ask_task(
            db,
            task=task,
            response=response,
            context=context,
            final_usage=final_usage,
            verification_usage=verification_usage,
        )
        return response
    except Exception as exc:
        if task is not None:
            fail_ask_task(db, task=task, error=exc)
        raise


def build_filters(db: Session, *, request: AskRequest, user: User) -> dict[str, Any]:
    filters = dict(request.filters or {})
    if request.folder_id:
        folder = db.get(FolderNode, request.folder_id)
        if not folder or not user_can_access_folder(db, folder=folder, user=user):
            raise AskServiceError("Folder not found.")
        filters["folder_id"] = request.folder_id
    return filters


def create_ask_task(
    db: Session,
    *,
    request: AskRequest,
    user: User,
    filters: dict[str, Any],
    status: str = "running",
    progress: int = 10,
) -> Task:
    now = datetime.now(timezone.utc)
    task = Task(
        task_type="ask",
        status=status,
        priority=70,
        user_id=user.id,
        payload={**request.model_dump(by_alias=True), "filters": filters},
        result=None,
        progress=progress,
        retry_count=0,
        max_retries=0,
        started_at=now if status == "running" else None,
    )
    db.add(task)
    db.flush()
    return task


def create_async_ask_task(db: Session, *, request: AskRequest, user: User) -> Task:
    question = request.question.strip()
    if not question:
        raise AskServiceError("Question is required.")
    async_request = request.model_copy(update={"async_": True})
    filters = build_filters(db, request=async_request, user=user)
    task = create_ask_task(db, request=async_request, user=user, filters=filters, status="queued", progress=0)
    record_ask_stage(
        db,
        task=task,
        stage="queued",
        label="已创建回答任务",
        progress=0,
        details={"folder_id": request.folder_id, "open_file_count": len(request.open_file_ids)},
    )
    return task


def build_async_ask_response(task: Task) -> AskResponse:
    return AskResponse(
        task_id=task.id,
        answer="",
        status=task.status,
        answer_sections=AnswerSections(knowledge_based="", model_supplement=None),
        model_status={"async": True, "available": None},
        assembled_context_summary={"mode": "async_task", "task_status": task.status},
        attention_hints=[],
        sources=[],
        source_markers=[],
        token_usage=None,
        insufficient_evidence=False,
        model_supplement_used=False,
        conflicting_sources=[],
        direct_evidence=[],
        derived_evidence=[],
        derivation_traces=[],
        trace_id=None,
        context_assembly_id=None,
        evidence_verification=None,
    )


def record_ask_stage(
    db: Session,
    *,
    task: Task,
    stage: str,
    label: str,
    progress: int,
    details: dict[str, Any] | None = None,
) -> None:
    task.progress = max(int(task.progress or 0), progress)
    task.result = {
        **(task.result if isinstance(task.result, dict) else {}),
        **build_ask_stage_snapshot(task=task, stage=stage, label=label, progress=task.progress, details=details),
    }
    db.flush()
    if is_async_ask_task(task):
        db.commit()


def is_async_ask_task(task: Task) -> bool:
    payload = task.payload if isinstance(task.payload, dict) else {}
    return bool(payload.get("async"))


def build_ask_stage_snapshot(
    *,
    task: Task,
    stage: str,
    label: str,
    progress: int,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    current = task.result if isinstance(task.result, dict) else {}
    stages = [item for item in current.get("stages", []) if isinstance(item, dict)]
    timestamp = datetime.now(timezone.utc).isoformat()
    entry = {
        "stage": stage,
        "label": label,
        "progress": progress,
        "updated_at": timestamp,
        "details": details or {},
    }
    if stages and stages[-1].get("stage") == stage:
        stages[-1] = entry
    else:
        stages.append(entry)
    return {
        "current_stage": stage,
        "stage_label": label,
        "stage_updated_at": timestamp,
        "stages": stages,
    }


def build_intent_routed_response(
    db: Session,
    *,
    question: str,
    request: AskRequest,
    user: User,
    filters: dict[str, Any],
    task: Task,
    intent_route: IntentRoute,
) -> AskResponse:
    visible_files = list_visible_files(db, user=user, filters=filters)
    ready_count = sum(1 for file in visible_files if file.file_status == "ready" or file.index_status == "succeeded")
    if intent_route.intent == "workspace_status":
        if visible_files:
            answer = f"可以。我能看到当前知识库中 {len(visible_files)} 个可访问文件，其中 {ready_count} 个已处理完成，可用于基于文件的问答。"
        else:
            answer = "当前还没有可访问的上传文档。上传并处理完成后，我就可以基于文件回答。"
    else:
        answer = "你好，我在。你可以上传文档后直接提问，我会基于文件内容回答。"

    return AskResponse(
        task_id=task.id,
        answer=answer,
        status="intent_routed",
        answer_sections=AnswerSections(knowledge_based=answer, model_supplement=None),
        model_status={
            "available": False,
            "reason": "intent_router_short_circuit",
        },
        assembled_context_summary={
            "mode": "intent_routed",
            "intent_route": intent_route.model_dump(),
            "visible_file_count": len(visible_files),
            "ready_file_count": ready_count,
            "grounded_in_uploaded_files": False,
            "question": question,
            "folder_id": request.folder_id,
            "open_file_ids": request.open_file_ids,
        },
        attention_hints=[],
        sources=[],
        source_markers=[],
        token_usage=None,
        insufficient_evidence=False,
        model_supplement_used=False,
        conflicting_sources=[],
        trace_id=None,
        context_assembly_id=None,
        evidence_verification={
            "status": "skipped",
            "reason": "intent_router_short_circuit",
            "source_bindings": [],
        },
    )


def finish_intent_routed_task(db: Session, *, task: Task, response: AskResponse, intent_route: IntentRoute) -> None:
    stage_snapshot = build_ask_stage_snapshot(
        task=task,
        stage="completed",
        label="完成",
        progress=100,
        details={"status": response.status, "intent": intent_route.intent},
    )
    task.status = "succeeded"
    task.progress = 100
    task.finished_at = datetime.now(timezone.utc)
    task.result = {
        "ask_response": response.model_dump(),
        "intent_route": intent_route.model_dump(),
        "answer_sections": response.answer_sections.model_dump(),
        "source_markers": [],
        "context_assembly_id": None,
        "trace_id": None,
        **stage_snapshot,
    }
    task.error_code = None
    task.error_message = None
    db.flush()
    if is_async_ask_task(task):
        db.commit()


def run_document_card_navigation(
    db: Session,
    *,
    question: str,
    filters: dict[str, Any],
    user: User,
    settings: Settings,
    task: Task,
    pipeline_started_at: float,
) -> dict[str, Any]:
    visible_files = list_visible_files(db, user=user, filters=filters)
    cards = load_document_cards(db, files=visible_files)
    manifest = build_document_card_manifest(files=visible_files, cards=cards)
    base_result = {
        "attention_hints": [],
        "selected_file_ids": [],
        "selected_chunk_ids": [],
        "needs_full_reading": False,
        "token_usage": None,
        "summary": {
            "status": "skipped",
            "reason": "no_document_cards",
            "visible_file_count": len(visible_files),
            "document_card_count": len(cards),
        },
    }
    if not manifest:
        return base_result

    config = llm_service.get_active_model_config(db)
    if not config:
        return {
            **base_result,
            "summary": {**base_result["summary"], "reason": "no_active_model_config", "document_card_count": len(cards)},
        }

    payload = {
        "question": question,
        "scope_policy": (
            "请先阅读文档理解卡，而不是要求系统全文扫描。你只需要判断应该精读哪些文件。"
            "只有用户明确要求全量审计/逐份全文，或文档卡片无法支持定位时，才声明 needs_full_reading=true。"
        ),
        "document_cards": manifest,
        "output_contract": {
            "selected_files": [{"file_id": "<真实 file_id>", "reason": "为什么需要精读该文件"}],
            "needs_full_reading": False,
            "full_read_reason": None,
            "question_understanding": "一句话说明问题语义和要找的证据类型",
        },
    }
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的文档卡片导航模型。你的任务不是回答用户问题，"
                "而是基于文件夹内的文档理解卡、摘要、关键词、实体、版本时间和高价值位置，"
                "选择后续需要精读的文件 file_id。"
                "不要编造 id；只能使用 payload.document_cards 中出现的 file_id。"
                "优先选择少量高价值文件，让系统按你的选择打开原文 chunks。"
                "如果需要跨文件比较、排序或归纳，应选择参与比较范围内的相关文件。"
                "除非问题明确要求全量阅读，或文档卡片明显不足以定位，否则不要请求全量阅读。"
                "请输出可解析的 JSON 对象。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    try:
        result = llm_service.call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=min(get_model_max_output_tokens(config, settings), 900),
            timeout_seconds=remaining_ask_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
        )
    except LLMProviderError as exc:
        usage = record_document_card_navigation_usage(
            db,
            task=task,
            user=user,
            config=config,
            messages=messages,
            success=False,
            code=exc.code,
            message=exc.message,
        )
        return {
            **base_result,
            "token_usage": usage,
            "summary": {
                "status": "failed",
                "reason": exc.code,
                "message": exc.message,
                "visible_file_count": len(visible_files),
                "document_card_count": len(cards),
            },
        }

    usage = record_document_card_navigation_usage(
        db,
        task=task,
        user=user,
        config=config,
        messages=messages,
        result=result,
        success=True,
    )
    try:
        selection = parse_model_json(result.content)
    except Exception as exc:
        return {
            **base_result,
            "token_usage": usage,
            "summary": {
                "status": "invalid_output",
                "reason": str(exc),
                "visible_file_count": len(visible_files),
                "document_card_count": len(cards),
            },
        }

    hints, selected_file_ids, selected_chunk_ids = build_card_navigation_hints(
        db,
        user=user,
        files=visible_files,
        selection=selection,
    )
    needs_full_reading = bool(
        selection.get("needs_full_reading")
        or selection.get("need_full_reading")
        or selection.get("requires_full_reading")
        or selection.get("full_read_required")
    )
    return {
        "attention_hints": hints,
        "selected_file_ids": selected_file_ids,
        "selected_chunk_ids": [],
        "needs_full_reading": needs_full_reading,
        "token_usage": usage,
        "summary": {
            "status": "succeeded",
            "visible_file_count": len(visible_files),
            "document_card_count": len(cards),
            "selected_file_count": len(selected_file_ids),
            "selected_chunk_count": 0,
            "needs_full_reading": needs_full_reading,
            "full_read_reason": selection.get("full_read_reason") or selection.get("reason"),
            "question_understanding": selection.get("question_understanding") or selection.get("question_meaning"),
        },
    }


def load_document_cards(db: Session, *, files: list[File]) -> dict[str, DocumentIntelligenceCard]:
    file_ids = [file.id for file in files]
    if not file_ids:
        return {}
    cards = db.scalars(
        select(DocumentIntelligenceCard)
        .where(DocumentIntelligenceCard.file_id.in_(file_ids), DocumentIntelligenceCard.status == "succeeded")
        .order_by(DocumentIntelligenceCard.confidence.desc().nullslast())
    ).all()
    return {card.file_id: card for card in cards}


def build_document_card_manifest(*, files: list[File], cards: dict[str, DocumentIntelligenceCard]) -> list[dict[str, Any]]:
    manifest: list[dict[str, Any]] = []
    for file in files[:120]:
        card = cards.get(file.id)
        if not card:
            continue
        manifest.append(
            {
                "file_id": file.id,
                "file_name": file.original_name,
                "folder_id": file.folder_node_id,
                "folder_path": file.folder_node.display_path if file.folder_node else None,
                "uploaded_at": file.uploaded_at.isoformat() if file.uploaded_at else None,
                "modified_at": (file.modified_at or file.uploaded_at).isoformat() if (file.modified_at or file.uploaded_at) else None,
                "is_current": file.is_current,
                "is_authoritative": file.is_authoritative,
                "card": {
                    "summary": coerce_text(card.summary)[:1800],
                    "document_type": card.document_type,
                    "topics": card.topics,
                    "entities": card.entities,
                    "time_range": card.time_range,
                    "possible_questions": compact_list(card.possible_questions, limit=12),
                    "high_value_sections": compact_card_sections(card.high_value_sections),
                    "relationship_hints": compact_list(card.relationship_hints, limit=12) if isinstance(card.relationship_hints, list) else card.relationship_hints,
                    "authority_hint": card.authority_hint,
                    "confidence": float(card.confidence) if card.confidence is not None else None,
                    "card_updated_at": card.updated_at.isoformat() if card.updated_at else None,
                },
            }
        )
    return manifest


def compact_card_sections(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for item in value[:16]:
        if not isinstance(item, dict):
            continue
        result.append(
            {
                "label": item.get("label"),
                "reason": item.get("reason"),
                "anchor_type": item.get("anchor_type"),
                "importance": item.get("importance"),
                "excerpt": coerce_text(item.get("excerpt"))[:320],
            }
        )
    return result


def build_card_navigation_hints(
    db: Session,
    *,
    user: User,
    files: list[File],
    selection: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    visible_files = {file.id: file for file in files}
    selected_file_ids = selected_ids_from_model(selection, "selected_files", "file_id")
    selected_file_ids.extend(selected_ids_from_model(selection, "selected_file_ids", "file_id"))
    selected_file_ids.extend(selected_ids_from_model(selection, "file_ids", "file_id"))

    hints: list[dict[str, Any]] = []
    accepted_files: list[str] = []
    for file_id in unique_strings(selected_file_ids)[:60]:
        file = visible_files.get(file_id) or get_file_for_user(db, file_id=file_id, user=user)
        if not file or file.id not in visible_files:
            continue
        accepted_files.append(file.id)
        hints.append(
            {
                "hint_id": f"card-nav-file:{file.id}",
                "target_type": "file",
                "attention_target": {
                    "file_id": file.id,
                    "file_name": file.original_name,
                    "folder_id": file.folder_node_id,
                    "folder_path": file.folder_node.display_path if file.folder_node else None,
                },
                "important_score": 0.96,
                "confidence": 0.86,
                "reason": "模型基于文档理解卡选择精读该文件。",
                "source_ref": source_ref_for_file(file),
                "source_marker": file_marker(file, reason="模型卡片导航选择的文件"),
                "signal_scores": {"model_card_navigation": 0.96},
                "origin": "model_document_card_navigation",
            }
        )
    return hints, unique_strings(accepted_files), []


def selected_ids_from_model(selection: dict[str, Any], key: str, id_key: str) -> list[str]:
    value = selection.get(key)
    if not isinstance(value, list):
        return []
    ids: list[str] = []
    for item in value:
        if isinstance(item, str):
            ids.append(item)
        elif isinstance(item, dict):
            ids.append(coerce_text(item.get(id_key) or item.get("id")))
    return [item for item in ids if item]


def unique_strings(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = coerce_text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def record_document_card_navigation_usage(
    db: Session,
    *,
    task: Task,
    user: User,
    config,
    messages: list[dict[str, str]],
    result=None,
    success: bool,
    code: str | None = None,
    message: str | None = None,
) -> TokenUsage:
    if result is None:
        prompt_tokens = estimate_message_tokens(messages)
        completion_tokens = 0
        total_tokens = prompt_tokens
        latency_ms = 0
        token_is_estimated = True
    else:
        prompt_tokens = result.prompt_tokens
        completion_tokens = result.completion_tokens
        total_tokens = result.total_tokens
        latency_ms = result.latency_ms
        token_is_estimated = result.token_is_estimated
    cost = estimate_cost(
        price_config=config.price_config,
        prompt_tokens=prompt_tokens,
        context_tokens=0,
        completion_tokens=completion_tokens,
    )
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode="document_card_navigation",
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        token_is_estimated=token_is_estimated,
        latency_ms=latency_ms,
        estimated_cost=cost,
        success=success,
        error_code=code,
        error_message=message,
    )


def build_open_file_hints(db: Session, *, user: User, file_ids: list[str]) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = []
    seen: set[str] = set()
    for file_id in file_ids:
        if file_id in seen:
            continue
        seen.add(file_id)
        file = get_file_for_user(db, file_id=file_id, user=user)
        if not file:
            continue
        hints.append(
            {
                "hint_id": f"open-file:{file.id}",
                "target_type": "file",
                "attention_target": {
                    "file_id": file.id,
                    "file_name": file.original_name,
                    "folder_id": file.folder_node_id,
                    "folder_path": file.folder_node.display_path if file.folder_node else None,
                },
                "important_score": 0.92,
                "confidence": 0.78,
                "reason": "用户当前在工作区打开了该文件。",
                "source_ref": source_ref_for_file(file),
                "source_marker": file_marker(file, reason="打开文件注意力提示"),
                "signal_scores": {"open_file": 0.92},
                "origin": "workspace_open_file",
            }
        )
    return hints


def merge_attention_hints(hints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen_keys: set[tuple[str | None, str | None, str | None, str | None]] = set()
    for hint in hints:
        target = hint.get("attention_target") if isinstance(hint.get("attention_target"), dict) else {}
        source = hint.get("source_ref") if isinstance(hint.get("source_ref"), dict) else {}
        key = (
            hint.get("target_type"),
            target.get("folder_id") or source.get("folder_id"),
            target.get("file_id") or source.get("file_id"),
            target.get("chunk_id") or source.get("chunk_id"),
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        merged.append(hint)
    return merged


def build_selected_file_source_pack(
    db: Session,
    *,
    question: str,
    request: AskRequest,
    filters: dict[str, Any],
    selected_file_ids: list[str],
    card_navigation: dict[str, Any],
    user: User,
    settings: Settings,
) -> ContextAssemblyResponse:
    model_config = llm_service.get_active_model_config(db)
    prompt_budget = build_prompt_budget(
        config=model_config,
        settings=settings,
        requested_context_tokens=int(settings.max_context_tokens or 0) or None,
    )
    selected_files = select_source_pack_files(
        db,
        user=user,
        filters=filters,
        selected_file_ids=selected_file_ids,
        open_file_ids=request.open_file_ids,
        budget_mode=request.budget_mode,
        settings=settings,
    )
    if not selected_files:
        selected_files = list_visible_files(db, user=user, filters=filters)[: max(int(settings.context_global_max_files), 1)]

    trace = create_source_pack_trace(
        db,
        user=user,
        query=question,
        filters=filters,
        request=request,
        card_navigation=card_navigation,
        selected_files=selected_files,
    )
    included_documents, evidence_annotations, filtered_content, selected_chunks, included_folders = build_source_pack_documents(
        db,
        question=question,
        files=selected_files,
        settings=settings,
    )
    sources = dedupe_response_sources([source_ref_for_chunk(file=chunk.file, chunk=chunk) for chunk in selected_chunks])
    llm_context = render_source_pack_context(
        question=question,
        card_navigation=card_navigation,
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
    )
    llm_context_summary = {
        "source_pack_mode": "document_card_selected_files",
        "selected_file_count": len(selected_files),
        "document_count": len(included_documents),
        "document_card_count": sum(1 for document in included_documents if document.get("document_intelligence_card")),
        "evidence_anchor_count": len(evidence_annotations),
        "card_first_context": True,
        "model_requested_full_reading": bool(card_navigation.get("needs_full_reading")),
        "selected_file_ids": [file.id for file in selected_files],
        "document_card_navigation": card_navigation.get("summary"),
        "compression_policy": "document_cards_then_selected_file_chunks",
        "estimated_tokens": estimate_text_tokens(llm_context),
        "compression_level": 0,
    }
    token_estimate = {
        "assembled_context_tokens": estimate_text_tokens(llm_context),
        "included_folder_tokens": sum(int(folder.get("token_count_estimate") or 0) for folder in included_folders),
        "included_document_tokens": sum(int(document.get("token_count_estimate") or 0) for document in included_documents),
        "evidence_annotation_tokens": sum(int(annotation.get("token_count_estimate") or 0) for annotation in evidence_annotations),
        "filtered_item_count": len(filtered_content),
        "token_is_estimated": True,
    }
    usage = record_token_usage(
        db,
        task_id=None,
        user_id=user.id,
        provider=model_config.provider if model_config else "local_estimator",
        model=model_config.model_name if model_config else "source-pack",
        mode="source_pack",
        context_tokens=int(token_estimate["assembled_context_tokens"]),
        total_tokens=int(token_estimate["assembled_context_tokens"]),
        token_is_estimated=True,
        latency_ms=0,
        included_folder_ids=ids_from_items(included_folders, "folder_id"),
        included_file_ids=ids_from_items(included_documents, "file_id"),
        included_chunk_ids=[chunk.id for chunk in selected_chunks] or None,
        filtered_files=[item for item in filtered_content if item.get("content_type") == "file"] or None,
        filtered_chunks=[item for item in filtered_content if item.get("content_type") == "chunk"] or None,
        success=True,
    )
    assembly = ContextAssembly(
        retrieval_trace_id=trace.id if trace else None,
        user_id=user.id,
        query=question,
        attention_hints=[],
        included_folders=included_folders,
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        sources=sources,
        source_markers=[],
        token_budget={
            "mode": request.budget_mode,
            "max_context_tokens": prompt_budget.model_context_window,
            "max_output_tokens": prompt_budget.max_output_tokens,
            "available_context_tokens": prompt_budget.available_prompt_tokens,
            "model_context_window": prompt_budget.model_context_window,
            "safety_margin_tokens": prompt_budget.safety_margin_tokens,
            "requested_context_tokens": prompt_budget.requested_context_tokens,
            "max_tokens_per_file": settings.max_tokens_per_file,
        },
        token_estimate=token_estimate,
        included_content_ref=None,
        filtered_content=filtered_content,
        filter_reasons=aggregate_filter_reasons(filtered_content),
        conflicting_sources=[],
        insufficient_evidence=not included_documents or not evidence_annotations,
        allow_model_supplement=request.allow_model_supplement,
        model_supplement_used=False,
        assembly_mode=request.budget_mode or "global_reasoning",
    )
    db.add(assembly)
    db.flush()
    llm_context_summary["context_assembly_id"] = assembly.id
    llm_context_summary["trace_id"] = trace.id if trace else None
    update_source_pack_trace(
        trace=trace,
        assembly=assembly,
        selected_files=selected_files,
        selected_chunks=selected_chunks,
        filtered_content=filtered_content,
        token_estimate=token_estimate,
        usage_id=usage.id,
    )
    return ContextAssemblyResponse(
        context_assembly_id=assembly.id,
        query=question,
        assembled_context=llm_context,
        context_text=llm_context,
        llm_context=llm_context,
        llm_context_summary=llm_context_summary,
        knowledge_scope={
            "assembly_mode": request.budget_mode or "global_reasoning",
            "folder_count": len(included_folders),
            "document_count": len(included_documents),
            "source_count": len(sources),
            "folders": [],
            "documents": [{"file_id": document["file_id"], "file_name": document["file_name"]} for document in included_documents],
        },
        attention_hints=[],
        included_folders=included_folders,
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        chunks=evidence_annotations,
        sources=sources,
        source_markers=[],
        retrieved_files=[document_summary(document) for document in included_documents],
        filtered_content=filtered_content,
        filtered_files=[item for item in filtered_content if item.get("content_type") == "file"],
        filter_reasons=aggregate_filter_reasons(filtered_content),
        conflicting_sources=[],
        insufficient_evidence=assembly.insufficient_evidence,
        token_estimate=token_estimate,
        token_budget=assembly.token_budget,
        assembly_mode=assembly.assembly_mode,
        included_content_ref=assembly.included_content_ref,
        trace_id=trace.id if trace else None,
        token_usage=token_usage_summary(usage),
    )


def bind_context_to_task(db: Session, *, context: ContextAssemblyResponse, task: Task) -> None:
    assembly = db.get(ContextAssembly, context.context_assembly_id)
    if assembly:
        assembly.task_id = task.id
    if context.trace_id:
        trace = db.get(RetrievalTrace, context.trace_id)
        if trace:
            trace.task_id = task.id
            trace.mode = "ask"
    task.progress = 55
    db.flush()


def select_source_pack_files(
    db: Session,
    *,
    user: User,
    filters: dict[str, Any],
    selected_file_ids: list[str],
    open_file_ids: list[str],
    budget_mode: str,
    settings: Settings,
) -> list[File]:
    visible_files = {file.id: file for file in list_visible_files(db, user=user, filters=filters)}
    ordered_ids = unique_strings([*open_file_ids, *selected_file_ids])
    selected: list[File] = []
    seen: set[str] = set()
    for file_id in ordered_ids:
        if file_id in seen:
            continue
        seen.add(file_id)
        file = visible_files.get(file_id) or get_file_for_user(db, file_id=file_id, user=user)
        if not file:
            continue
        selected.append(file)
    if selected:
        max_files = int(settings.context_global_max_files if budget_mode == "global_reasoning" else settings.context_balanced_max_files)
        return selected[: max(max_files, 1)]
    visible = list(visible_files.values())
    if not visible:
        return []
    max_files = int(settings.context_global_max_files if budget_mode == "global_reasoning" else settings.context_balanced_max_files)
    return visible[: max(max_files, 1)]


def folder_anchor(folder: FolderNode) -> dict[str, Any]:
    return (folder.metadata_ or {}).get("ui_anchor") or {
        "kind": "folder",
        "folder_id": folder.id,
        "tree_node_id": f"folder-{folder.id}",
        "path": folder.display_path,
    }


def get_document_intelligence_card(db: Session, *, file_id: str) -> DocumentIntelligenceCard | None:
    return db.scalar(
        select(DocumentIntelligenceCard).where(
            DocumentIntelligenceCard.file_id == file_id,
            DocumentIntelligenceCard.status == "succeeded",
        )
    )


def serialize_document_card_for_source_pack(card: DocumentIntelligenceCard | None, *, file: File) -> dict[str, Any] | None:
    if not card or card.status != "succeeded":
        return None
    return {
        "card_id": card.id,
        "summary": coerce_text(card.summary)[:1800],
        "document_type": card.document_type,
        "topics": card.topics,
        "entities": card.entities,
        "time_range": card.time_range,
        "possible_questions": compact_list(card.possible_questions, limit=12),
        "high_value_sections": compact_card_sections(card.high_value_sections),
        "relationship_hints": compact_list(card.relationship_hints, limit=12) if isinstance(card.relationship_hints, list) else card.relationship_hints,
        "authority_hint": card.authority_hint,
        "confidence": float(card.confidence) if card.confidence is not None else None,
        "version": {
            "file_uploaded_at": iso_datetime(file.uploaded_at),
            "file_modified_at": iso_datetime(file.modified_at or file.uploaded_at),
            "card_created_at": iso_datetime(card.created_at),
            "card_updated_at": iso_datetime(card.updated_at),
        },
    }


def render_source_pack_context(
    *,
    question: str,
    card_navigation: dict[str, Any],
    included_documents: list[dict[str, Any]],
    evidence_annotations: list[dict[str, Any]],
) -> str:
    lines = [
        "# Recollo 源包",
        f"用户问题：{question}",
        "这一段不是让模型重新做导航，而是把文档卡选中的文件原文直接提供给模型。",
        "回答时只需要使用下面的原文 chunk 和其稳定 chunk_id 生成答案与来源绑定。",
        "不要在回答正文中展示 chunk_id；chunk_id 只用于 source_bindings / citations / 小红点绑定。",
        f"文档卡导航摘要：{card_navigation.get('summary')}",
        "",
        "## 文档卡选择结果",
    ]
    for document in included_documents:
        lines.append(f"### 文档：{document.get('file_name')} ({document.get('file_id')})")
        lines.append(f"路径：{document.get('folder_path') or document.get('file_name')}")
        lines.append(f"标题：{document.get('title') or ''}")
        card = document.get("document_intelligence_card") if isinstance(document.get("document_intelligence_card"), dict) else None
        if card:
            lines.append("文档理解卡：")
            lines.append(f"- 摘要：{card.get('summary') or ''}")
            lines.append(f"- 类型：{card.get('document_type') or ''} | 置信度：{card.get('confidence')}")
            lines.append(f"- 主题：{format_card_value(card.get('topics'))}")
            lines.append(f"- 实体：{format_card_value(card.get('entities'))}")
        for section in document.get("content_sections") or []:
            lines.append(f"\n[chunk:{section.get('chunk_id')} file_id:{document.get('file_id')} index:{section.get('chunk_index')} title:{section.get('title_path') or ''}]")
            lines.append(section.get("content") or "")
    lines.append("")
    lines.append("## 绑定证据")
    for annotation in evidence_annotations[:80]:
        lines.append(
            f"- file={annotation.get('file_name')} chunk_id={annotation.get('chunk_id')} index={annotation.get('chunk_index')} "
            f"reason={annotation.get('reason')}"
        )
        lines.append(f"  摘录：{annotation.get('excerpt') or ''}")
    return "\n".join(lines).strip()


def build_source_pack_documents(
    db: Session,
    *,
    question: str,
    files: list[File],
    settings: Settings,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[Chunk], list[dict[str, Any]]]:
    included_documents: list[dict[str, Any]] = []
    evidence_annotations: list[dict[str, Any]] = []
    filtered_content: list[dict[str, Any]] = []
    selected_chunks: list[Chunk] = []
    included_folders: list[dict[str, Any]] = []
    seen_folder_ids: set[str] = set()
    remaining_budget = int(settings.max_context_tokens or settings.default_model_context_window_tokens)
    remaining_budget = max(remaining_budget - 1200, 1024)

    for file in files:
        if file.folder_node and file.folder_node.id not in seen_folder_ids:
            seen_folder_ids.add(file.folder_node.id)
            included_folders.append(
                {
                    "folder_id": file.folder_node.id,
                    "folder_scope_block_id": file.folder_node.scope_block.id if file.folder_node.scope_block else None,
                    "folder_path": file.folder_node.display_path,
                    "scope_name": file.folder_node.scope_block.scope_name if file.folder_node.scope_block else file.folder_node.display_path,
                    "scope_path": file.folder_node.scope_block.scope_path if file.folder_node.scope_block else file.folder_node.display_path,
                    "scope_text": trim_text_to_tokens(file.folder_node.scope_block.scope_text or "", int(settings.max_tokens_per_folder_scope)) if file.folder_node.scope_block else file.folder_node.display_path,
                    "file_type_summary": file.folder_node.scope_block.file_type_summary if file.folder_node.scope_block else {},
                    "timeline_summary": file.folder_node.scope_block.timeline_summary if file.folder_node.scope_block else {},
                    "authority_summary": file.folder_node.scope_block.authority_summary if file.folder_node.scope_block else {},
                    "parse_index_summary": file.folder_node.scope_block.parse_index_summary if file.folder_node.scope_block else {},
                    "token_count_estimate": estimate_text_tokens(file.folder_node.display_path),
                    "source_anchor": folder_anchor(file.folder_node),
                }
            )

        document = file.document
        if not document:
            filtered_content.append(filter_item("file", file.id, "missing_document", "File has no parsed document.", file=file))
            continue
        card = get_document_intelligence_card(db, file_id=file.id)
        chunks = list(
            db.scalars(
                select(Chunk)
                .where(Chunk.file_id == file.id, Chunk.quality != "empty")
                .order_by(Chunk.chunk_index.asc())
            ).all()
        )
        if not chunks:
            filtered_content.append(filter_item("file", file.id, "empty_or_unextractable_content", "File has no usable chunks.", file=file))
        file_budget = min(int(settings.max_tokens_per_file), max(remaining_budget, 0))
        chosen, chunk_filtered = select_chunks_for_source_pack(
            chunks=chunks,
            question=question,
            file_budget=file_budget,
        )
        filtered_content.extend(chunk_filtered)
        chunk_tokens = sum(section["token_count_estimate"] for section in chosen)
        remaining_budget = max(remaining_budget - chunk_tokens, 0)
        selected_chunk_models = [section.pop("chunk") for section in chosen]
        selected_chunks.extend(selected_chunk_models)
        included_documents.append(
            {
                "file_id": file.id,
                "file_name": file.original_name,
                "folder_id": file.folder_node_id,
                "folder_path": file.folder_node.display_path if file.folder_node else None,
                "file_document_id": document.id,
                "title": document.title,
                "extension": file.extension,
                "is_authoritative": file.is_authoritative,
                "is_current": file.is_current,
                "modified_at": iso_datetime(file.modified_at or file.uploaded_at),
                "parse_status": document.parse_status,
                "document_token_estimate": document.token_count_estimate,
                "document_preview": trim_text_to_tokens(document.extracted_text_preview or "", 600),
                "document_intelligence_card": serialize_document_card_for_source_pack(card, file=file),
                "included_chunk_ids": [chunk.id for chunk in selected_chunk_models],
                "content_sections": chosen,
                "source_ref": source_ref_for_file(file),
                "inclusion_reason": "文档卡选择的文件被直接读入源包。",
                "token_count_estimate": chunk_tokens,
            }
        )
        for chunk in selected_chunk_models:
            evidence_annotations.append(
                {
                    "chunk_id": chunk.id,
                    "file_id": chunk.file_id,
                    "file_name": chunk.file.original_name,
                    "file_document_id": chunk.file_document_id,
                    "chunk_index": chunk.chunk_index,
                    "title_path": chunk.title_path,
                    "excerpt": chunk.content[:500],
                    "source_ref": source_ref_for_chunk(file=chunk.file, chunk=chunk),
                    "source_anchor": chunk.ui_anchor or {},
                    "reason": "Selected by document-card-driven source pack.",
                    "token_count_estimate": max(chunk.token_count_estimate, estimate_text_tokens(chunk.content[:500])),
                }
            )

    if not selected_chunks:
        filtered_content.append(
            filter_item("file", None, "no_selected_chunks", "No readable chunks were included in the selected-file source pack.")
        )
    return included_documents, evidence_annotations, filtered_content, selected_chunks, included_folders


def select_chunks_for_source_pack(
    *,
    chunks: list[Chunk],
    question: str,
    file_budget: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if file_budget <= 0:
        return [], [filter_item("chunk", chunk.id, "over_token_budget", "No document token budget remained.") for chunk in chunks[:20]]

    if not chunks:
        return [], []

    scored: list[tuple[float, int, Chunk]] = []
    terms = query_terms(question)
    question_norm = normalize_text(question)
    score_query = any(token in question_norm for token in ("评分", "得分", "多少分", "几分", "score", "rating"))
    for index, chunk in enumerate(chunks):
        score = score_source_pack_chunk(chunk=chunk, question_terms=terms, question_norm=question_norm, score_query=score_query)
        scored.append((score, index, chunk))

    if sum(max(chunk.token_count_estimate, estimate_text_tokens(chunk.content)) for chunk in chunks) <= file_budget:
        candidate_chunks = chunks
    else:
        ordered_indices: list[int] = []
        seen: set[int] = set()
        for score, index, _chunk in sorted(scored, key=lambda item: (item[0], -item[1]), reverse=True):
            for neighbor in (index - 1, index, index + 1):
                if neighbor < 0 or neighbor >= len(chunks) or neighbor in seen:
                    continue
                seen.add(neighbor)
                ordered_indices.append(neighbor)
        for index in range(len(chunks)):
            if index not in seen:
                ordered_indices.append(index)
        candidate_chunks = [chunks[index] for index in ordered_indices]

    selected: list[dict[str, Any]] = []
    filtered: list[dict[str, Any]] = []
    used = 0
    for chunk in candidate_chunks:
        raw_tokens = max(chunk.token_count_estimate, estimate_text_tokens(chunk.content))
        remaining = file_budget - used
        if remaining <= 0:
            filtered.append(filter_item("chunk", chunk.id, "over_token_budget", "Chunk exceeded the per-file token budget."))
            continue
        content = chunk.content
        truncated = False
        if raw_tokens > remaining:
            if not selected and remaining >= 64:
                content = trim_text_to_tokens(content, remaining)
                raw_tokens = estimate_text_tokens(content)
                truncated = True
                filtered.append(filter_item("chunk", chunk.id, "truncated_to_fit_budget", "Chunk was truncated to fit token budget."))
            else:
                filtered.append(filter_item("chunk", chunk.id, "over_token_budget", "Chunk exceeded the per-file token budget."))
                continue
        used += raw_tokens
        selected.append(
            {
                "chunk": chunk,
                "chunk_id": chunk.id,
                "chunk_index": chunk.chunk_index,
                "chunk_type": chunk.chunk_type,
                "title_path": chunk.title_path,
                "content": content,
                "token_count_estimate": raw_tokens,
                "source_ref": source_ref_for_chunk(file=chunk.file, chunk=chunk),
                "source_anchor": chunk.ui_anchor or {},
                "truncated": truncated,
            }
        )

    selected_ids = {section["chunk_id"] for section in selected}
    for chunk in chunks:
        if chunk.id not in selected_ids:
            filtered.append(filter_item("chunk", chunk.id, "not_in_source_pack", "Chunk was left out of the selected-file source pack."))
    return selected, filtered[:80]


def score_source_pack_chunk(*, chunk: Chunk, question_terms: list[str], question_norm: str, score_query: bool) -> float:
    haystack = normalize_text(" ".join(filter(None, [chunk.title_path, chunk.search_text, chunk.content, chunk.file.original_name, chunk.file.display_path])))
    score = 0.0
    for term in question_terms[:40]:
        if len(term) < 2:
            continue
        if term in haystack:
            score += 1.0 if len(term) >= 3 else 0.45
    if chunk.chunk_type == "table":
        score += 0.8
    if score_query and re.search(r"(评分|得分).{0,12}\d+\s*分", chunk.content):
        score += 4.0
    if score_query and re.search(r"\d+\s*分", chunk.content):
        score += 1.5
    if any(flag in question_norm for flag in ("负性事件", "negative events")) and "负性事件" in chunk.content:
        score += 2.0
    if chunk.title_path and any(term in normalize_text(chunk.title_path) for term in question_terms):
        score += 0.7
    return score


def create_source_pack_trace(
    db: Session,
    *,
    user: User,
    query: str,
    filters: dict[str, Any],
    request: AskRequest,
    card_navigation: dict[str, Any],
    selected_files: list[File],
) -> RetrievalTrace:
    selected_cards = {file.id: get_document_intelligence_card(db, file_id=file.id) for file in selected_files}
    trace = RetrievalTrace(
        user_id=user.id,
        query=query,
        normalized_query=normalize_text(query),
        mode="ask",
        filters=filters,
        query_understanding={
            "task_type": "ask",
            "selection_policy": "document_card_selected_files_only",
            "selected_file_ids": [file.id for file in selected_files],
            "open_file_ids": request.open_file_ids,
            "document_card_navigation": card_navigation.get("summary"),
        },
        folder_scope_refs=[{"folder_id": file.folder_node_id, "folder_path": file.folder_node.display_path if file.folder_node else None} for file in selected_files if file.folder_node_id],
        document_intelligence_refs=[
            {
                "card_id": card.id if card else None,
                "file_id": file.id,
                "status": file.document.parse_status if file.document else None,
                "confidence": float(card.confidence) if card and card.confidence is not None else None,
                "high_value_section_count": len(card.high_value_sections or []) if card else 0,
                "policy": "document_intelligence_is_navigation_input_not_fact_source",
            }
            for file, card in ((file, selected_cards.get(file.id)) for file in selected_files)
        ],
        attention_hints=[],
        folder_scope_scores=[],
        document_index_scores=[{"file_id": file.id, "file_name": file.original_name} for file in selected_files],
        evidence_annotations=[],
        relationship_hints=[],
        initial_candidates=[],
        scoring_details={
            "policy": "ask_uses_document_cards_then_selected_file_source_pack",
            "open_file_ids": request.open_file_ids,
            "selected_file_count": len(selected_files),
            "needs_full_reading": bool(card_navigation.get("needs_full_reading")),
        },
        rerank_model=None,
        rerank_result=None,
        included_documents=[],
        included_folders=[],
        highlighted_chunks=[],
        source_markers=[],
        filtered_files=[],
        filtered_chunks=[],
        conflicting_sources=[],
        insufficient_evidence=False,
        allow_model_supplement=request.allow_model_supplement,
        model_supplement_used=False,
        assembly_mode=request.budget_mode,
        context_budget={},
        token_usage_id=None,
    )
    db.add(trace)
    db.flush()
    return trace


def update_source_pack_trace(
    *,
    trace: RetrievalTrace | None,
    assembly: ContextAssembly,
    selected_files: list[File],
    selected_chunks: list[Chunk],
    filtered_content: list[dict[str, Any]],
    token_estimate: dict[str, Any],
    usage_id: str,
) -> None:
    if not trace:
        return
    trace.included_folders = assembly.included_folders
    trace.included_documents = assembly.included_documents
    trace.highlighted_chunks = assembly.evidence_annotations
    trace.source_markers = []
    trace.filtered_files = [item for item in filtered_content if item.get("content_type") == "file"]
    trace.filtered_chunks = [item for item in filtered_content if item.get("content_type") == "chunk"]
    trace.conflicting_sources = assembly.conflicting_sources
    trace.insufficient_evidence = assembly.insufficient_evidence
    trace.assembly_mode = assembly.assembly_mode
    trace.context_budget = assembly.token_budget
    trace.token_usage_id = usage_id
    trace.scoring_details = {
        **(trace.scoring_details or {}),
        "selected_file_count": len(selected_files),
        "selected_chunk_count": len(selected_chunks),
        "assembled_context_tokens": token_estimate.get("assembled_context_tokens"),
    }


def build_final_answer_messages(
    *,
    question: str,
    request: AskRequest,
    context: ContextAssemblyResponse,
    llm_context: str,
    llm_context_summary: dict[str, Any],
    prompt_text: str,
    reading_result: GlobalReadingResult | None = None,
    retry_reason: str | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    reading_payload = build_reading_answer_payload(reading_result)
    payload = {
        "question": question,
        "task_prompt": request.task_prompt,
        "strict_knowledge": request.strict_knowledge,
        "allow_model_supplement": request.allow_model_supplement,
        "insufficient_evidence_precheck": context.insufficient_evidence,
        "conflicting_sources": context.conflicting_sources[:8],
        "source_catalog": compact_source_catalog(context.sources),
        "llm_context_summary": llm_context_summary,
        "knowledge_source_mode": "global_reading_ledger" if reading_payload else "single_context_package",
        "evidence_contract": {
            "direct_evidence": "direct_evidence 指上传文件 chunk 直接陈述的事实。",
            "derived_evidence": (
                "derived_evidence 指由多个上传文件事实经过比较、排序、排名、计算或归纳得到的结论。"
                "只要输入事实全部来自 llm_context 或 reading_ledger，且回答正文说明推导依据、样本范围和限制，"
                "就允许输出推导结论。"
            ),
            "source_grounding": (
                "请在自然回答中尽量基于提供的知识来源作答。来源绑定只用于生成前端小红点；"
                "不要因为某个补充说明无法绑定来源而拒绝回答，也不要把来源分类展示成生硬的分区。"
            ),
            "source_marker_policy": (
                "source_markers 只绑定参与直接事实或间接推导的原始 chunks，包括推导输入；"
                "不要为推导结论本身虚构 marker。"
            ),
        },
        "prompt_instructions": prompt_text,
    }
    if reading_payload:
        payload["reading_ledger"] = reading_payload
    else:
        payload["llm_context"] = llm_context
    if retry_reason:
        payload["retry_reason"] = retry_reason
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的最终知识推理模型。请遵循用户提示词，基于 payload 中提供的知识来源回答。"
                "如果可以，请返回可解析的结构化对象；如果直接输出自然语言，后端会把它作为 knowledge_based。"
                "knowledge_based 只能使用 payload 中提供的知识来源：当 knowledge_source_mode 为 "
                "single_context_package 时使用 llm_context；当其为 global_reading_ledger 时使用 reading_ledger。"
                "你可以回答开放式总结、报告、比较、排名、趋势、归纳和分析问题，也可以基于上传文件事实进行"
                "比较、排序、计算或综合推导；但所有输入事实必须来自提供的知识来源。"
                "回答正文应说明事实、推理、样本范围、缺失项目和限制条件。"
                "除非确实没有任何可用知识，否则不要只输出“资料不足”。"
                "如果输出结构化来源，请优先使用 source_bindings/direct_evidence/derived_evidence/"
                "derivation_traces 绑定准确、稳定的 chunk_id。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    meta = {
        "estimated_message_tokens": estimate_message_tokens(messages),
        "llm_context_tokens": estimate_text_tokens(llm_context),
        "knowledge_context_tokens": estimate_json_tokens(reading_payload) if reading_payload else estimate_text_tokens(llm_context),
        "payload_tokens": estimate_json_tokens({key: value for key, value in payload.items() if key != "llm_context"}),
        "llm_context_summary": llm_context_summary,
        "knowledge_source_mode": payload["knowledge_source_mode"],
    }
    return messages, meta


def build_reading_answer_payload(reading_result: GlobalReadingResult | None) -> dict[str, Any] | None:
    if not reading_result or not reading_result.enabled or reading_result.status != "succeeded":
        return None
    ledger = reading_result.ledger
    return {
        "summary": ledger.get("summary"),
        "batch_summaries": ledger.get("batch_summaries"),
        "observations": compact_list(ledger.get("observations"), limit=160),
        "direct_evidence": compact_list(ledger.get("direct_evidence"), limit=160),
        "derived_evidence_inputs": compact_list(ledger.get("derived_evidence_inputs"), limit=160),
        "entity_facts": compact_list(ledger.get("entity_facts"), limit=220),
        "source_bindings": compact_list(ledger.get("source_bindings"), limit=220),
        "uncertainties": compact_list(ledger.get("uncertainties"), limit=80),
        "source_catalog": compact_source_catalog(reading_result.source_refs, limit=240),
    }


def compact_list(value: Any, *, limit: int) -> list[Any]:
    return value[:limit] if isinstance(value, list) else []


def compact_source_catalog(sources: list[dict[str, Any]], *, limit: int = 120) -> list[dict[str, Any]]:
    compact: list[dict[str, Any]] = []
    for source in sources[:limit]:
        if not isinstance(source, dict):
            continue
        compact.append(
            {
                "file_id": source.get("file_id"),
                "file_name": source.get("file_name"),
                "chunk_id": source.get("chunk_id"),
                "chunk_index": source.get("chunk_index"),
                "page": source.get("page"),
                "line_start": source.get("line_start"),
                "line_end": source.get("line_end"),
                "sheet": source.get("sheet"),
                "slide": source.get("slide"),
            }
        )
    return compact


def compact_evidence_annotations(annotations: list[dict[str, Any]], *, limit: int = 80) -> list[dict[str, Any]]:
    compact: list[dict[str, Any]] = []
    for annotation in annotations[:limit]:
        if not isinstance(annotation, dict):
            continue
        compact.append(
            {
                "file_id": annotation.get("file_id"),
                "file_name": annotation.get("file_name"),
                "chunk_id": annotation.get("chunk_id"),
                "chunk_index": annotation.get("chunk_index"),
                "title_path": annotation.get("title_path"),
                "excerpt": coerce_text(annotation.get("excerpt"))[:700],
                "reason": annotation.get("reason"),
            }
        )
    return compact


def build_verification_context(
    db: Session,
    *,
    context: ContextAssemblyResponse,
    sections: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    declared = collect_verified_source_bindings(sections)
    declared = sanitize_source_bindings(declared, context=context)
    chunk_ids = unique_texts(binding.get("chunk_id") for binding in declared if isinstance(binding, dict))
    target_tokens = max(min(int(settings.max_context_tokens or 32000) // 2, 16000), 1024)
    evidence_context: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    used = 0
    for chunk_id in chunk_ids:
        chunk = db.get(Chunk, chunk_id)
        if not chunk:
            continue
        content = chunk.content
        token_count = estimate_text_tokens(content)
        if evidence_context and used + token_count > target_tokens:
            break
        if token_count > target_tokens and not evidence_context:
            content = trim_text_to_tokens(content, target_tokens)
            token_count = estimate_text_tokens(content)
        source = source_ref_for_chunk(file=chunk.file, chunk=chunk)
        sources.append(source)
        evidence_context.append(
            {
                "chunk_id": chunk.id,
                "file_id": chunk.file_id,
                "file_name": chunk.file.original_name,
                "chunk_index": chunk.chunk_index,
                "title_path": chunk.title_path,
                "label": f"[chunk:{chunk.id} file_id:{chunk.file_id} index:{chunk.chunk_index}]",
                "content": content,
                "token_count_estimate": token_count,
                "source_ref": source,
            }
        )
        used += token_count
    fallback_annotations = compact_evidence_annotations(context.evidence_annotations, limit=40) if not evidence_context else []
    if not sources:
        sources = compact_source_catalog(context.sources, limit=120)
    return {
        "declared_source_bindings": declared,
        "evidence_context": evidence_context,
        "fallback_evidence_annotations": fallback_annotations,
        "sources": compact_source_catalog(sources, limit=160),
        "summary": {
            "mode": "declared_evidence_chunks" if evidence_context else "fallback_compact_annotations",
            "declared_binding_count": len(declared),
            "evidence_chunk_count": len(evidence_context),
            "estimated_tokens": used,
            "target_tokens": target_tokens,
        },
    }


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


def trim_text_to_tokens(text: str, max_tokens: int) -> str:
    if estimate_text_tokens(text) <= max_tokens:
        return text
    snippet = text[: max(max_tokens, 1)]
    while snippet and estimate_text_tokens(snippet) > max_tokens:
        snippet = snippet[: max(len(snippet) // 2, 1)]
    return snippet


def remaining_ask_timeout_seconds(*, settings: Settings, pipeline_started_at: float) -> float:
    total_timeout = float(settings.ask_pipeline_timeout_seconds or settings.llm_default_timeout_seconds)
    elapsed = time.monotonic() - pipeline_started_at
    return max(total_timeout - elapsed, 1.0)


def generate_final_answer(
    db: Session,
    *,
    question: str,
    request: AskRequest,
    context: ContextAssemblyResponse,
    reading_result: GlobalReadingResult | None,
    user: User,
    settings: Settings,
    task: Task,
    pipeline_started_at: float,
) -> tuple[dict[str, str | None], TokenUsage | None, dict[str, Any]]:
    config = llm_service.get_active_model_config(db)
    if not config:
        message = insufficient_message() if context.insufficient_evidence else "模型未配置：已装配文件上下文，但无法调用模型生成回答。"
        return (
            {
                "knowledge_based": message,
                "model_supplement": None,
            },
            None,
            {"available": False, "reason": "no_active_model_config"},
        )

    prompt = get_active_prompt(db, prompt_type="answer_generation")
    prompt_text = render_prompt(
        prompt.content if prompt else "",
        {
            "query": question,
            "context": "[The compact LLM context is provided in payload.llm_context.]",
        },
    )
    max_output_tokens = get_model_max_output_tokens(config, settings)
    prompt_budget = build_prompt_budget(config=config, settings=settings, requested_output_tokens=max_output_tokens)
    effective_prompt_window = min(prompt_budget.model_context_window, int(settings.max_context_tokens or prompt_budget.model_context_window))
    llm_context = context.llm_context
    llm_context_summary = dict(context.llm_context_summary or {})
    messages, prompt_meta = build_final_answer_messages(
        question=question,
        request=request,
        context=context,
        llm_context=llm_context,
        llm_context_summary=llm_context_summary,
        prompt_text=prompt_text,
        reading_result=reading_result,
    )
    if prompt_meta["estimated_message_tokens"] + max_output_tokens > effective_prompt_window:
        target = max(effective_prompt_window - max_output_tokens - prompt_meta["payload_tokens"] - 800, 1024)
        llm_context, llm_context_summary = rebuild_llm_context_for_budget(context, target_tokens=target)
        messages, prompt_meta = build_final_answer_messages(
            question=question,
            request=request,
            context=context,
            llm_context=llm_context,
            llm_context_summary=llm_context_summary,
            prompt_text=prompt_text,
            reading_result=reading_result,
            retry_reason="preflight_prompt_budget_compression",
        )
    try:
        result = llm_service.call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=max_output_tokens,
            timeout_seconds=remaining_ask_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
        )
    except LLMProviderError as exc:
        if is_context_limit_error(exc.message):
            emergency_target = max((effective_prompt_window - max_output_tokens) // 2, 1024)
            llm_context, llm_context_summary = rebuild_llm_context_for_budget(context, target_tokens=emergency_target)
            messages, prompt_meta = build_final_answer_messages(
                question=question,
                request=request,
                context=context,
                llm_context=llm_context,
                llm_context_summary=llm_context_summary,
                prompt_text=prompt_text,
                reading_result=reading_result,
                retry_reason="provider_context_limit_retry",
            )
            try:
                result = llm_service.call_chat_completion(
                    config=config,
                    messages=messages,
                    settings=settings,
                    max_tokens=max_output_tokens,
                    timeout_seconds=remaining_ask_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
                )
            except LLMProviderError as retry_exc:
                record_failed_ask_llm_call(
                    db,
                    user=user,
                    task=task,
                    config=config,
                    messages=messages,
                    context=context,
                    mode="ask",
                    code=retry_exc.code,
                    message=retry_exc.message,
                )
                raise AskModelError(retry_exc.message) from retry_exc
        else:
            record_failed_ask_llm_call(
                db,
                user=user,
                task=task,
                config=config,
                messages=messages,
                context=context,
                mode="ask",
                code=exc.code,
                message=exc.message,
            )
            raise AskModelError(exc.message) from exc
    usage = record_successful_ask_llm_call(
        db,
        user=user,
        task=task,
        config=config,
        result=result,
        context=context,
        mode="ask",
        prompt_context_tokens=prompt_meta["knowledge_context_tokens"],
    )
    sections = parse_answer_sections(result.content)
    return (
        sections,
        usage,
        {
            "available": True,
            "provider": config.provider,
            "model": config.model_name,
            "latency_ms": result.latency_ms,
            "context_window_tokens": prompt_budget.model_context_window,
            "effective_prompt_window_tokens": effective_prompt_window,
            "max_output_tokens": max_output_tokens,
            "estimated_message_tokens": prompt_meta["estimated_message_tokens"],
            "llm_context_summary": prompt_meta["llm_context_summary"],
            "knowledge_source_mode": prompt_meta["knowledge_source_mode"],
            "global_reading": reading_result.summary if reading_result else None,
        },
    )


def verify_answer_evidence(
    db: Session,
    *,
    question: str,
    request: AskRequest,
    context: ContextAssemblyResponse,
    sections: dict[str, str | None],
    user: User,
    settings: Settings,
    task: Task,
    pipeline_started_at: float,
) -> tuple[dict[str, Any], TokenUsage | None]:
    config = llm_service.get_active_model_config(db)
    if not config:
        return (
            {
                "status": "skipped",
                "reason": "no_active_model_config",
                "insufficient_evidence": context.insufficient_evidence,
                "supported_claims": [],
                "unsupported_claims": [],
                "source_bindings": [],
                "direct_evidence": [],
                "derived_evidence": [],
                "derivation_traces": [],
            },
            None,
        )

    prompt = get_active_prompt(db, prompt_type="evidence_verification")
    prompt_text = render_prompt(
        prompt.content if prompt else "",
        {
            "answer": sections.get("knowledge_based") or "",
            "sources": "[Declared evidence chunks and compact source catalog are provided in payload.]",
        },
    )
    verification_context = build_verification_context(
        db,
        context=context,
        sections=sections,
        settings=settings,
    )
    payload = {
        "question": question,
        "knowledge_based": sections.get("knowledge_based"),
        "model_supplement": sections.get("model_supplement"),
        "strict_knowledge": request.strict_knowledge,
        "sources": verification_context["sources"],
        "declared_answer_source_bindings": verification_context["declared_source_bindings"],
        "evidence_context": verification_context["evidence_context"],
        "evidence_context_summary": verification_context["summary"],
        "fallback_evidence_annotations": verification_context["fallback_evidence_annotations"],
        "llm_context_summary": context.llm_context_summary,
        "insufficient_evidence_precheck": context.insufficient_evidence,
        "evidence_contract": {
            "direct_evidence": (
                "当一个 claim 被一个或多个上传文件 chunk 直接陈述时，它属于 direct_evidence。"
            ),
            "derived_evidence": (
                "当一个 claim 是由上传文件事实经过比较、排名、排序、计算或综合归纳得到时，它属于 "
                "derived_evidence。原始 chunk 不需要逐字陈述推导结论，但每个输入事实都必须引用 "
                "evidence_context 中可见的参与 chunk_id。"
            ),
            "source_bindings": (
                "请使用 evidence_context 标签中显示的稳定 chunk_id，例如 [chunk:<chunk_id> ...]。"
                "必须绑定所有直接或间接参与回答和推导的 chunk。后端只校验并物化这些 id，"
                "不会替模型做语义证据判断。禁止编造来源 id，也不要返回无关上下文 chunk。"
            ),
            "model_supplement": "不得把 model_supplement 当作上传文件证据核查或引用。",
        },
        "prompt_config": prompt_text,
    }
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的证据核查步骤。请遵循用户提示词，输出可解析的结构化对象；"
                "允许使用严格 JSON，也允许使用类似 { claims:[...] } 的字段块。"
                "只核查 knowledge_based 部分，不核查 model_supplement。直接事实必须能被上传文件 chunk 明确陈述。"
                "推导事实可以来自上传文件事实之间的比较、排名、排序、计算或综合归纳；原始 chunk 不需要逐字"
                "写出推导结论。对于 derived_evidence，必须列出 input_facts，并引用 evidence_context 中准确的"
                "稳定 chunk_id。"
                "source_bindings、direct_evidence、derived_evidence、derivation_traces 可以使用 source_bindings、"
                "chunk_ids、evidence_ids 或 participating_chunk_ids，但 id 必须与 evidence_context 或 sources "
                "中可见的 chunk_id 完全一致。"
                "请包含每个直接或间接参与回答和推导的 chunk；不要只引用最终结论句。"
                "如果某个 claim 无法绑定到可见来源 id，请标记为 unsupported 或设置 insufficient_evidence=true。"
                "禁止编造 id，禁止返回所有无关来源，禁止把 model_supplement 当作文件证据。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    try:
        max_output_tokens = min(get_model_max_output_tokens(config, settings), 900)
        result = llm_service.call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=max_output_tokens,
            timeout_seconds=remaining_ask_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
        )
    except LLMProviderError as exc:
        usage = record_failed_ask_llm_call(
            db,
            user=user,
            task=task,
            config=config,
            messages=messages,
            context=context,
            mode="evidence_verification",
            code=exc.code,
            message=exc.message,
        )
        return (
            {
                "status": "failed",
                "error": {"code": exc.code, "message": exc.message},
                "insufficient_evidence": context.insufficient_evidence,
                "supported_claims": [],
                "unsupported_claims": [],
                "source_bindings": [],
                "direct_evidence": [],
                "derived_evidence": [],
                "derivation_traces": [],
            },
            usage,
        )

    usage = record_successful_ask_llm_call(
        db,
        user=user,
        task=task,
        config=config,
        result=result,
        context=context,
        mode="evidence_verification",
    )
    verification = parse_verification(result.content)
    verification["source_bindings"] = sanitize_source_bindings(verification.get("source_bindings"), context=context)
    sanitize_verification_evidence(verification, context=context)
    resolve_verification_source_bindings(verification, context=context)
    enforce_source_binding_requirement(
        verification,
        context=context,
        knowledge=sections.get("knowledge_based"),
    )
    return verification, usage


def parse_answer_sections(content: str) -> dict[str, str | None]:
    try:
        payload = parse_model_json(content)
    except Exception:
        return {"knowledge_based": content.strip() or insufficient_message(), "model_supplement": None}
    knowledge = coerce_text(payload.get("knowledge_based") or payload.get("answer") or payload.get("content"))
    supplement = coerce_text(payload.get("model_supplement") or payload.get("general_supplement"))
    result: dict[str, Any] = {
        "knowledge_based": knowledge or insufficient_message(),
        "model_supplement": supplement or None,
    }
    for key in ("source_bindings", "direct_evidence", "derived_evidence", "derivation_traces"):
        if isinstance(payload.get(key), list):
            result[key] = payload[key]
    if "insufficient_evidence" in payload:
        result["answer_declared_insufficient_evidence"] = bool(payload.get("insufficient_evidence"))
    return result


def parse_verification(content: str) -> dict[str, Any]:
    try:
        payload = parse_model_json(content)
    except Exception:
        return {
            "status": "invalid_output",
            "insufficient_evidence": True,
            "supported_claims": [],
            "unsupported_claims": [{"claim": "verification_output_unparseable", "reason": "证据核查模型没有返回合法 JSON。"}],
            "source_bindings": [],
            "direct_evidence": [],
            "derived_evidence": [],
            "derivation_traces": [],
        }
    return {
        "status": coerce_text(payload.get("status") or "succeeded") or "succeeded",
        "insufficient_evidence": bool(payload.get("insufficient_evidence") or payload.get("unsupported")),
        "supported_claims": normalize_supported_claims(payload),
        "unsupported_claims": normalize_unsupported_claims(payload),
        "source_bindings": normalize_verification_bindings(payload),
        "direct_evidence": normalize_typed_claims(payload, claim_type="direct"),
        "derived_evidence": normalize_typed_claims(payload, claim_type="derived"),
        "derivation_traces": payload.get("derivation_traces") if isinstance(payload.get("derivation_traces"), list) else [],
    }


def normalize_supported_claims(payload: dict[str, Any]) -> list[Any]:
    supported = payload.get("supported_claims") if isinstance(payload.get("supported_claims"), list) else []
    claims = payload.get("claims") if isinstance(payload.get("claims"), list) else []
    return supported or [
        claim
        for claim in claims
        if isinstance(claim, dict) and coerce_text(claim.get("type")) not in {"unsupported", "model_knowledge"}
    ]


def normalize_unsupported_claims(payload: dict[str, Any]) -> list[Any]:
    unsupported = payload.get("unsupported_claims") if isinstance(payload.get("unsupported_claims"), list) else []
    extra = payload.get("unsupported") if isinstance(payload.get("unsupported"), list) else []
    return unsupported or extra


def normalize_typed_claims(payload: dict[str, Any], *, claim_type: str) -> list[Any]:
    existing_key = "direct_evidence" if claim_type == "direct" else "derived_evidence"
    existing = payload.get(existing_key)
    if isinstance(existing, list) and existing:
        return existing
    claims = payload.get("claims") if isinstance(payload.get("claims"), list) else []
    result: list[Any] = []
    for claim in claims:
        if not isinstance(claim, dict) or coerce_text(claim.get("type")) != claim_type:
            continue
        result.append(
            {
                "claim": claim.get("claim"),
                "type": claim_type,
                "source_bindings": evidence_to_bindings(claim.get("evidence")),
                "input_facts": claim.get("input_facts") if isinstance(claim.get("input_facts"), list) else [],
            }
        )
    return result


def normalize_verification_bindings(payload: dict[str, Any]) -> list[Any]:
    bindings = payload.get("source_bindings") if isinstance(payload.get("source_bindings"), list) else []
    if bindings:
        return bindings
    result: list[Any] = []
    claims = payload.get("claims") if isinstance(payload.get("claims"), list) else []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        for binding in evidence_to_bindings(claim.get("evidence")):
            if isinstance(binding, dict):
                result.append({"claim": claim.get("claim"), **binding})
            else:
                result.append(binding)
    return result


def evidence_to_bindings(evidence: Any) -> list[Any]:
    if not isinstance(evidence, list):
        return []
    bindings: list[Any] = []
    for item in evidence:
        if isinstance(item, str):
            bindings.append({"chunk_id": item})
        elif isinstance(item, dict):
            if item.get("chunk_id") or item.get("file_id") or item.get("source_ref"):
                bindings.append(item)
            elif isinstance(item.get("source_chunks"), list):
                bindings.extend({"chunk_id": chunk_id} for chunk_id in item["source_chunks"] if isinstance(chunk_id, str))
    return bindings


def sanitize_source_bindings(value: Any, *, context: ContextAssemblyResponse) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    allowed_file_ids = collect_context_file_ids(context)
    allowed_chunk_ids = collect_context_chunk_ids(context)
    source_file_by_chunk = source_file_map_by_chunk(context)
    sanitized: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, str):
            item = {"chunk_id": normalize_declared_source_id(item)}
        if not isinstance(item, dict):
            continue
        file_id, chunk_id = binding_ids(item)
        declared_id = normalize_declared_source_id(
            item.get("source_id") or item.get("evidence_id") or item.get("locator_id") or item.get("id")
        )
        if not chunk_id and declared_id in allowed_chunk_ids:
            chunk_id = declared_id
        if not file_id and declared_id in allowed_file_ids:
            file_id = declared_id
        if not file_id and chunk_id:
            file_id = source_file_by_chunk.get(chunk_id)
        if not file_id and not chunk_id:
            continue
        if file_id and file_id not in allowed_file_ids:
            continue
        if chunk_id and chunk_id not in allowed_chunk_ids:
            continue
        sanitized.append({**item, "file_id": file_id, "chunk_id": chunk_id})
    return sanitized


def sanitize_verification_evidence(verification: dict[str, Any], *, context: ContextAssemblyResponse) -> None:
    for key in ("direct_evidence", "derived_evidence", "derivation_traces"):
        value = verification.get(key)
        if not isinstance(value, list):
            verification[key] = []
            continue
        verification[key] = [sanitize_evidence_item(item, context=context) for item in value if isinstance(item, dict)]


def sanitize_evidence_item(item: dict[str, Any], *, context: ContextAssemblyResponse) -> dict[str, Any]:
    sanitized = dict(item)
    for key in (
        "source_bindings",
        "source_refs",
        "evidence_bindings",
        "input_bindings",
        "participating_source_bindings",
        "participating_sources",
    ):
        if key in sanitized:
            sanitized[key] = sanitize_source_bindings(sanitized.get(key), context=context)

    input_facts = sanitized.get("input_facts")
    if isinstance(input_facts, list):
        sanitized["input_facts"] = [
            sanitize_evidence_item(fact, context=context) if isinstance(fact, dict) else fact
            for fact in input_facts
        ]

    steps = sanitized.get("steps")
    if isinstance(steps, list):
        sanitized["steps"] = [
            sanitize_evidence_item(step, context=context) if isinstance(step, dict) else step
            for step in steps
        ]

    source_ref = sanitized.get("source_ref")
    if isinstance(source_ref, dict):
        bindings = sanitize_source_bindings([{"source_ref": source_ref}], context=context)
        sanitized["source_ref"] = bindings[0].get("source_ref", source_ref) if bindings else None

    return sanitized


def resolve_verification_source_bindings(
    verification: dict[str, Any],
    *,
    context: ContextAssemblyResponse,
) -> None:
    declared_bindings = collect_verified_source_bindings(verification)
    sanitized = sanitize_source_bindings(declared_bindings, context=context)
    verification["source_bindings"] = sanitized
    verification["source_binding_strategy"] = "model_declared_source_ids" if sanitized else "missing_model_source_ids"
    verification["discarded_source_binding_count"] = max(len(declared_bindings) - len(sanitized), 0)
    verification["resolved_source_binding_count"] = len(sanitized)


def enforce_source_binding_requirement(
    verification: dict[str, Any],
    *,
    context: ContextAssemblyResponse,
    knowledge: str | None,
) -> None:
    if context.insufficient_evidence or verification.get("insufficient_evidence"):
        return
    if verification.get("source_bindings"):
        return
    if not context_has_resolvable_chunks(context):
        return
    knowledge_text = coerce_text(knowledge)
    if not knowledge_text or looks_like_insufficient_answer(knowledge_text):
        return
    unsupported = verification.get("unsupported_claims") if isinstance(verification.get("unsupported_claims"), list) else []
    verification["unsupported_claims"] = [
        *unsupported,
        {
            "claim": "source_binding_unresolved",
            "reason": (
                "Evidence verification did not declare valid source chunk ids from the provided context, so source "
                "markers cannot be materialized without the system making semantic evidence decisions."
            ),
        },
    ]
    verification["insufficient_evidence"] = True


def context_has_resolvable_chunks(context: ContextAssemblyResponse) -> bool:
    for document in context.included_documents:
        if not isinstance(document, dict):
            continue
        for section in document.get("content_sections") or []:
            if isinstance(section, dict) and section.get("chunk_id") and coerce_text(section.get("content")):
                return True
    return False


def looks_like_insufficient_answer(text: str) -> bool:
    lowered = text.lower()
    return (
        "insufficient" in lowered
        or "not enough" in lowered
        or "资料不足" in text
        or "证据不足" in text
        or "璧勬枡涓嶈冻" in text
        or "璇佹嵁涓嶈冻" in text
    )


def build_verified_sources_and_markers(
    db: Session,
    *,
    context: ContextAssemblyResponse,
    verification: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    bindings = sanitize_source_bindings(collect_verified_source_bindings(verification), context=context)
    context_sources = [source for source in context.sources if isinstance(source, dict)]
    source_by_chunk = {source.get("chunk_id"): source for source in context_sources if source.get("chunk_id")}
    file_sources = {source.get("file_id"): source for source in context_sources if source.get("file_id") and not source.get("chunk_id")}
    any_source_by_file: dict[str, dict[str, Any]] = {}
    for source in context_sources:
        file_id = source.get("file_id")
        if file_id:
            any_source_by_file.setdefault(file_id, source)

    sources: list[dict[str, Any]] = []
    markers: list[dict[str, Any]] = []
    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        file_id, chunk_id = binding_ids(binding)
        reason = source_marker_reason(binding)
        if chunk_id:
            chunk = db.get(Chunk, chunk_id)
            if not chunk:
                continue
            if file_id and chunk.file_id != file_id:
                continue
            sources.append(source_by_chunk.get(chunk.id) or source_ref_for_chunk(file=chunk.file, chunk=chunk))
            markers.append(chunk_marker(file=chunk.file, chunk=chunk, reason=reason))
            continue
        if file_id:
            file = db.get(File, file_id)
            if not file:
                continue
            sources.append(file_sources.get(file.id) or any_source_by_file.get(file.id) or source_ref_for_file(file))
            markers.append(file_marker(file, reason=reason))

    return dedupe_response_sources(sources), dedupe_response_markers(markers)


def collect_verified_source_bindings(verification: dict[str, Any]) -> list[dict[str, Any]]:
    bindings: list[dict[str, Any]] = []
    root_bindings = verification.get("source_bindings") if isinstance(verification.get("source_bindings"), list) else []
    bindings.extend(item for item in root_bindings if isinstance(item, dict))
    bindings.extend({"chunk_id": item} for item in root_bindings if isinstance(item, str))
    for key in ("direct_evidence", "derived_evidence", "derivation_traces"):
        value = verification.get(key)
        if isinstance(value, list):
            collect_bindings_from_items(value, bindings)
    return dedupe_bindings(bindings)


def collect_bindings_from_items(items: list[Any], bindings: list[dict[str, Any]]) -> None:
    for item in items:
        if not isinstance(item, dict):
            continue
        for key in (
            "source_bindings",
            "source_refs",
            "evidence_bindings",
            "input_bindings",
            "participating_source_bindings",
            "participating_sources",
        ):
            value = item.get(key)
            if isinstance(value, list):
                bindings.extend(binding for binding in value if isinstance(binding, dict))
                bindings.extend({"chunk_id": source_id} for source_id in value if isinstance(source_id, str))
        for key in ("chunk_ids", "evidence_ids", "participating_chunk_ids", "source_ids"):
            value = item.get(key)
            if isinstance(value, list):
                bindings.extend({"chunk_id": source_id} for source_id in value if isinstance(source_id, str))
            elif isinstance(value, str):
                bindings.append({"chunk_id": value})
        source_ref = item.get("source_ref")
        if isinstance(source_ref, dict):
            bindings.append({"source_ref": source_ref})
        for key in ("chunk_id", "evidence_id", "source_id", "participating_chunk_id"):
            value = item.get(key)
            if isinstance(value, str):
                bindings.append({"chunk_id": value})
        for nested_key in ("input_facts", "steps"):
            nested = item.get(nested_key)
            if isinstance(nested, list):
                collect_bindings_from_items(nested, bindings)


def dedupe_bindings(bindings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str | None, str | None, str]] = set()
    for binding in bindings:
        file_id, chunk_id = binding_ids(binding)
        key = (file_id, chunk_id, coerce_text(binding.get("claim")))
        if key in seen:
            continue
        seen.add(key)
        result.append(binding)
    return result


def binding_ids(binding: dict[str, Any]) -> tuple[str | None, str | None]:
    source_ref = binding.get("source_ref") if isinstance(binding.get("source_ref"), dict) else {}
    file_id = normalize_declared_source_id(binding.get("file_id") or source_ref.get("file_id"))
    chunk_id = normalize_declared_source_id(binding.get("chunk_id") or source_ref.get("chunk_id"))
    return (file_id or None, chunk_id or None)


def normalize_declared_source_id(value: Any) -> str:
    text = coerce_text(value)
    if not text:
        return ""
    if text.startswith("chunk:"):
        return text.split("chunk:", 1)[1].split()[0].strip("[](),;")
    if text.startswith("[chunk:"):
        return text.split("[chunk:", 1)[1].split()[0].strip("[](),;")
    if text.startswith("file:"):
        return text.split("file:", 1)[1].split()[0].strip("[](),;")
    return text.strip("[](),;")


def collect_context_file_ids(context: ContextAssemblyResponse) -> set[str]:
    ids: set[str] = set()
    for source in context.sources:
        if isinstance(source, dict) and isinstance(source.get("file_id"), str):
            ids.add(source["file_id"])
    for document in context.included_documents:
        if isinstance(document, dict) and isinstance(document.get("file_id"), str):
            ids.add(document["file_id"])
    for annotation in context.evidence_annotations:
        if isinstance(annotation, dict) and isinstance(annotation.get("file_id"), str):
            ids.add(annotation["file_id"])
    return ids


def collect_context_chunk_ids(context: ContextAssemblyResponse) -> set[str]:
    ids: set[str] = set()
    for source in context.sources:
        if isinstance(source, dict) and isinstance(source.get("chunk_id"), str):
            ids.add(source["chunk_id"])
    for annotation in context.evidence_annotations:
        if isinstance(annotation, dict) and isinstance(annotation.get("chunk_id"), str):
            ids.add(annotation["chunk_id"])
    for document in context.included_documents:
        if not isinstance(document, dict):
            continue
        for chunk_id in document.get("included_chunk_ids") or []:
            if isinstance(chunk_id, str):
                ids.add(chunk_id)
        for section in document.get("content_sections") or []:
            if isinstance(section, dict) and isinstance(section.get("chunk_id"), str):
                ids.add(section["chunk_id"])
    return ids


def source_file_map_by_chunk(context: ContextAssemblyResponse) -> dict[str, str]:
    result: dict[str, str] = {}
    for source in context.sources:
        if isinstance(source, dict) and isinstance(source.get("chunk_id"), str) and isinstance(source.get("file_id"), str):
            result[source["chunk_id"]] = source["file_id"]
    for annotation in context.evidence_annotations:
        if isinstance(annotation, dict) and isinstance(annotation.get("chunk_id"), str) and isinstance(annotation.get("file_id"), str):
            result.setdefault(annotation["chunk_id"], annotation["file_id"])
    for document in context.included_documents:
        if not isinstance(document, dict) or not isinstance(document.get("file_id"), str):
            continue
        for chunk_id in document.get("included_chunk_ids") or []:
            if isinstance(chunk_id, str):
                result.setdefault(chunk_id, document["file_id"])
        for section in document.get("content_sections") or []:
            if isinstance(section, dict) and isinstance(section.get("chunk_id"), str):
                result.setdefault(section["chunk_id"], document["file_id"])
    return result


def source_marker_reason(binding: dict[str, Any]) -> str:
    claim = coerce_text(binding.get("claim"))
    evidence_type = coerce_text(binding.get("evidence_type") or binding.get("role"))
    if claim:
        if evidence_type:
            return f"已核验证据来源（{evidence_type}）：{claim[:120]}"
        return f"已核验回答来源：{claim[:120]}"
    return "已核验回答来源"


def dedupe_response_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str | None, str | None]] = set()
    for source in sources:
        key = (source.get("file_id"), source.get("chunk_id"))
        if key in seen:
            continue
        seen.add(key)
        result.append(source)
    return result


def dedupe_response_markers(markers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for marker in markers:
        marker_id = marker.get("id")
        if not isinstance(marker_id, str) or marker_id in seen:
            continue
        seen.add(marker_id)
        result.append(marker)
    return result


def apply_verification_policy(
    *,
    sections: dict[str, str | None],
    verification: dict[str, Any],
    context: ContextAssemblyResponse,
    allow_model_supplement: bool,
) -> tuple[dict[str, str | None], bool, bool]:
    knowledge = coerce_text(sections.get("knowledge_based"))
    supplement = coerce_text(sections.get("model_supplement"))
    if supplement:
        knowledge = f"{knowledge}\n\n{supplement}".strip() if knowledge else supplement
    if not knowledge:
        knowledge = insufficient_message()

    declared_insufficient = bool(sections.get("answer_declared_insufficient_evidence"))
    verification_bindings = verification.get("source_bindings") if isinstance(verification.get("source_bindings"), list) else []
    direct_evidence = verification.get("direct_evidence") if isinstance(verification.get("direct_evidence"), list) else []
    derived_evidence = verification.get("derived_evidence") if isinstance(verification.get("derived_evidence"), list) else []
    has_bound_evidence = bool(verification_bindings or direct_evidence or derived_evidence)
    answer_is_only_insufficient = is_insufficient_only_answer(knowledge)
    insufficient = bool(answer_is_only_insufficient or (declared_insufficient and not has_bound_evidence))
    return {"knowledge_based": knowledge, "model_supplement": None}, insufficient, False


def record_successful_ask_llm_call(
    db: Session,
    *,
    user: User,
    task: Task,
    config,
    result,
    context: ContextAssemblyResponse,
    mode: str,
    prompt_context_tokens: int | None = None,
) -> TokenUsage:
    context_tokens = int(prompt_context_tokens if prompt_context_tokens is not None else estimate_text_tokens(context.llm_context))
    prompt_tokens = max(result.prompt_tokens - context_tokens, 0)
    cost = estimate_cost(
        price_config=config.price_config,
        prompt_tokens=prompt_tokens,
        context_tokens=context_tokens,
        completion_tokens=result.completion_tokens,
    )
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode=mode,
        prompt_tokens=prompt_tokens,
        context_tokens=context_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
        token_is_estimated=result.token_is_estimated,
        latency_ms=result.latency_ms,
        estimated_cost=cost,
        included_folder_ids=ids_from_items(context.included_folders, "folder_id"),
        included_file_ids=ids_from_items(context.included_documents, "file_id"),
        included_chunk_ids=ids_from_items(context.evidence_annotations, "chunk_id"),
        filtered_files=context.filtered_files or None,
        filtered_chunks=[item for item in context.filtered_content if item.get("content_type") == "chunk"] or None,
        success=True,
    )


def record_failed_ask_llm_call(
    db: Session,
    *,
    user: User,
    task: Task,
    config,
    messages: list[dict[str, str]],
    context: ContextAssemblyResponse,
    mode: str,
    code: str,
    message: str,
) -> TokenUsage:
    prompt_tokens = estimate_message_tokens(messages)
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode=mode,
        prompt_tokens=prompt_tokens,
        completion_tokens=0,
        total_tokens=prompt_tokens,
        token_is_estimated=True,
        latency_ms=0,
        included_folder_ids=ids_from_items(context.included_folders, "folder_id"),
        included_file_ids=ids_from_items(context.included_documents, "file_id"),
        included_chunk_ids=ids_from_items(context.evidence_annotations, "chunk_id"),
        success=False,
        error_code=code,
        error_message=message,
    )


def finish_ask_task(
    db: Session,
    *,
    task: Task,
    response: AskResponse,
    context: ContextAssemblyResponse,
    final_usage: TokenUsage | None,
    verification_usage: TokenUsage | None,
) -> None:
    stage_snapshot = build_ask_stage_snapshot(
        task=task,
        stage="completed",
        label="完成",
        progress=100,
        details={
            "status": response.status,
            "source_marker_count": len(response.source_markers),
            "insufficient_evidence": response.insufficient_evidence,
        },
    )
    task.status = "succeeded"
    task.progress = 100
    task.finished_at = datetime.now(timezone.utc)
    task.result = {
        "ask_response": response.model_dump(),
        "answer_sections": response.answer_sections.model_dump(),
        "context_assembly_id": context.context_assembly_id,
        "trace_id": context.trace_id,
        "insufficient_evidence": response.insufficient_evidence,
        "model_supplement_used": response.model_supplement_used,
        "final_token_usage_id": final_usage.id if final_usage else None,
        "verification_token_usage_id": verification_usage.id if verification_usage else None,
        **stage_snapshot,
    }
    task.error_code = None
    task.error_message = None
    update_trace_after_ask(
        db,
        trace_id=context.trace_id,
        response=response,
        final_usage=final_usage,
        verification_usage=verification_usage,
    )
    assembly = db.get(ContextAssembly, context.context_assembly_id)
    if assembly:
        assembly.model_supplement_used = response.model_supplement_used
        assembly.insufficient_evidence = response.insufficient_evidence
    db.flush()
    if is_async_ask_task(task):
        db.commit()


def fail_ask_task(db: Session, *, task: Task, error: Exception) -> None:
    stage_snapshot = build_ask_stage_snapshot(
        task=task,
        stage="failed",
        label="失败",
        progress=100,
        details={"error": str(error)},
    )
    task.status = "failed"
    task.progress = 100
    task.finished_at = datetime.now(timezone.utc)
    task.result = {
        **(task.result if isinstance(task.result, dict) else {}),
        **stage_snapshot,
    }
    task.error_code = "ask_failed"
    task.error_message = str(error)
    db.flush()
    if is_async_ask_task(task):
        db.commit()


def update_trace_after_ask(
    db: Session,
    *,
    trace_id: str | None,
    response: AskResponse,
    final_usage: TokenUsage | None,
    verification_usage: TokenUsage | None,
) -> None:
    if not trace_id:
        return
    trace = db.get(RetrievalTrace, trace_id)
    if not trace:
        return
    trace.mode = "ask"
    trace.insufficient_evidence = response.insufficient_evidence
    trace.model_supplement_used = response.model_supplement_used
    trace.source_markers = response.source_markers
    trace.conflicting_sources = response.conflicting_sources
    trace.token_usage_id = (verification_usage or final_usage).id if (verification_usage or final_usage) else trace.token_usage_id
    scoring = trace.scoring_details if isinstance(trace.scoring_details, dict) else {}
    scoring["ask_pipeline"] = {
        "status": response.status,
        "context_assembly_id": response.context_assembly_id,
        "evidence_verification": response.evidence_verification,
        "final_token_usage_id": final_usage.id if final_usage else None,
        "verification_token_usage_id": verification_usage.id if verification_usage else None,
        "model_supplement_policy": "separate_section_not_from_uploaded_files",
    }
    trace.scoring_details = scoring


def build_context_summary(context: ContextAssemblyResponse, *, model_supplement_used: bool) -> dict[str, Any]:
    return {
        "context_assembly_id": context.context_assembly_id,
        "assembly_mode": context.assembly_mode,
        "knowledge_scope": context.knowledge_scope,
        "included_document_count": len(context.included_documents),
        "evidence_annotation_count": len(context.evidence_annotations),
        "source_count": len(context.sources),
        "filtered_content_count": len(context.filtered_content),
        "filter_reasons": context.filter_reasons,
        "conflicting_source_count": len(context.conflicting_sources),
        "insufficient_evidence_precheck": context.insufficient_evidence,
        "model_supplement_used": model_supplement_used,
        "token_budget": context.token_budget,
        "token_estimate": context.token_estimate,
        "llm_context_summary": context.llm_context_summary,
        "included_content_ref": context.included_content_ref,
    }


def aggregate_token_usage(*items: dict | TokenUsage | None) -> dict[str, Any] | None:
    summaries: list[dict[str, Any]] = []
    for item in items:
        if not item:
            continue
        if isinstance(item, dict):
            summaries.append(item)
        else:
            summaries.append(token_usage_summary(item))
    if not summaries:
        return None
    return {
        "items": summaries,
        "total_tokens": sum(int(item.get("total_tokens") or 0) for item in summaries),
        "token_is_estimated": any(bool(item.get("token_is_estimated")) for item in summaries),
    }


def token_usage_summary(usage: TokenUsage) -> dict[str, Any]:
    return {
        "id": usage.id,
        "provider": usage.provider,
        "model": usage.model,
        "mode": usage.mode,
        "prompt_tokens": usage.prompt_tokens,
        "context_tokens": usage.context_tokens,
        "completion_tokens": usage.completion_tokens,
        "total_tokens": usage.total_tokens,
        "token_is_estimated": usage.token_is_estimated,
        "latency_ms": usage.latency_ms,
        "success": usage.success,
        "error_code": usage.error_code,
    }


def render_answer(sections: dict[str, str | None]) -> str:
    answer = coerce_text(sections.get("knowledge_based"))
    supplement = coerce_text(sections.get("model_supplement"))
    if supplement:
        return f"{answer}\n\n{supplement}".strip()
    return answer


def insufficient_message() -> str:
    return "资料不足：当前上传文件中的证据不足以可靠回答该问题。"


def ensure_insufficient_language(text: str) -> str:
    lower = text.lower()
    if "资料不足" in text or "证据不足" in text or "insufficient" in lower or "not enough" in lower:
        return text
    return f"{insufficient_message()}\n\n{text}".strip()


def is_insufficient_only_answer(text: str) -> bool:
    value = text.strip()
    if not value:
        return True
    lower = value.lower()
    insufficient_markers = ("资料不足", "证据不足", "insufficient evidence", "not enough evidence")
    if not any(marker in lower or marker in value for marker in insufficient_markers):
        return False
    return len(value) <= max(len(insufficient_message()) + 40, 90)


def ensure_model_supplement_label(text: str) -> str:
    if "不来自已上传文件" in text or "not from uploaded files" in text.lower():
        return text
    return f"以下内容不来自已上传文件，仅为模型通用知识补充：{text}"


def ids_from_items(items: list[dict], key: str) -> list[str] | None:
    ids: list[str] = []
    for item in items:
        value = item.get(key) if isinstance(item, dict) else None
        if isinstance(value, str) and value not in ids:
            ids.append(value)
    return ids or None


def coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()

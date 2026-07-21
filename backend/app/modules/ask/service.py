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
from app.modules.document_intelligence.models import FolderDocumentIntelligenceCard
from app.modules.files.models import File
from app.modules.files.service import get_file_for_user
from app.modules.folder_scope.models import FolderNode
from app.modules.folder_scope.service import user_can_access_folder
from app.modules.intent_router.service import route_intent
from app.modules.knowledge_navigation.models import RetrievalTrace
from app.modules.knowledge_navigation.service import chunk_marker
from app.modules.knowledge_navigation.service import file_marker
from app.modules.knowledge_navigation.service import list_visible_files
from app.modules.knowledge_navigation.service import normalize_text
from app.modules.knowledge_navigation.service import parse_model_json
from app.modules.knowledge_navigation.service import source_ref_for_chunk
from app.modules.knowledge_navigation.service import source_ref_for_file
from app.modules.context_assembly.service import document_summary
from app.modules.context_assembly.service import aggregate_filter_reasons
from app.modules.context_assembly.service import filter_item
from app.modules.context_assembly.service import format_card_value
from app.modules.context_assembly.service import iso_datetime
from app.modules.document_intelligence.service import build_folder_document_intelligence_artifact
from app.modules.document_intelligence.service import refresh_folder_document_intelligence_card
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMProviderError
from app.modules.llm.budget import build_prompt_budget
from app.modules.llm.budget import estimate_json_tokens
from app.modules.llm.budget import estimate_message_tokens
from app.modules.llm.budget import estimate_text_tokens
from app.modules.llm.budget import get_model_max_input_tokens
from app.modules.llm.budget import get_model_max_output_tokens
from app.modules.llm.budget import is_context_limit_error
from app.modules.llm.debug import append_task_debug_artifacts
from app.modules.llm.debug import write_llm_debug_artifact
from app.modules.parsing.models import Chunk
from app.modules.prompts.service import get_active_prompt
from app.modules.prompts.service import render_prompt
from app.modules.tasks.models import Task
from app.modules.tasks.schemas import TaskSummary as TaskSummarySchema
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.service import estimate_cost
from app.modules.tokens.service import record_token_usage
from app.modules.users.models import User

from .schemas import AnswerSections
from .schemas import AskRequest
from .schemas import AskResponse

INLINE_CHUNK_ID_PATTERN = re.compile(
    r"(?P<full>(?:<|\[|\()?\s*(?:chunk_id|chunk)\s*[:=]\s*(?P<chunk_id>[A-Za-z0-9][A-Za-z0-9_-]{2,})\s*(?:>|\]|\))?)",
    re.IGNORECASE,
)


class AskServiceError(ValueError):
    pass


class AskModelError(RuntimeError):
    pass


def serialize_task_summary(task: Task) -> dict[str, Any]:
    return TaskSummarySchema.model_validate(task).model_dump(mode="json")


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
        record_ask_stage(
            db,
            task=task,
            stage="document_card_navigation",
            label="文件夹理解导航",
            progress=25,
            details={
                "policy": "model_reads_folder_document_then_selects_files",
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
            label="文件夹理解导航",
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
        append_task_debug_artifacts(
            db,
            task,
            write_llm_debug_artifact(
                settings,
                task_id=task.id,
                stage="source_pack",
                direction="assembled",
                payload={
                    "question": question,
                    "llm_context": context.llm_context,
                    "llm_context_summary": context.llm_context_summary,
                    "included_documents": context.included_documents,
                    "evidence_annotations": context.evidence_annotations,
                    "sources": context.sources,
                    "filtered_content": context.filtered_content,
                },
            ),
        )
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
        record_ask_stage(
            db,
            task=task,
            stage="answer_material_preparation",
            label="准备完整原文材料",
            progress=63,
            details={
                "policy": "document_card_selected_files_full_chunks_in_document_order",
                "selected_file_count": len(context.included_documents),
                "selected_chunk_count": len(context.evidence_annotations),
                "model_context_window": getattr(model_config, "context_window_tokens", None) if model_config else None,
            },
        )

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
            card_navigation=card_navigation,
            user=user,
            settings=settings,
            task=task,
            pipeline_started_at=pipeline_started_at,
        )
        verification, insufficient_evidence = build_direct_answer_evidence(
            sections=sections,
            context=context,
        )
        model_supplement_used = False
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
        token_usage = aggregate_token_usage(context.token_usage, card_navigation.get("token_usage"), final_usage)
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
            direct_evidence=[],
            derived_evidence=[],
            derivation_traces=[],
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
            verification_usage=None,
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
    commit: bool = False,
) -> None:
    task.progress = max(int(task.progress or 0), progress)
    task.result = {
        **(task.result if isinstance(task.result, dict) else {}),
        **build_ask_stage_snapshot(task=task, stage=stage, label=label, progress=task.progress, details=details),
    }
    db.flush()
    if commit or is_async_ask_task(task):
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
    folder_scope = db.get(FolderNode, filters["folder_id"]) if filters.get("folder_id") else None
    folder_document_intelligence = build_folder_document_intelligence_for_navigation(
        db,
        folder=folder_scope,
        visible_files=visible_files,
        cards=cards,
        user=user,
    )
    base_result = {
        "attention_hints": [],
        "selected_file_ids": [],
        "selected_chunk_ids": [],
        "needs_full_reading": False,
        "selection_mode": "none",
        "folder_document_intelligence": folder_document_intelligence,
        "response_id": None,
        "response_total_tokens": 0,
        "token_usage": None,
        "summary": {
            "status": "skipped",
            "reason": "no_visible_files" if not visible_files else "no_document_cards",
            "visible_file_count": len(visible_files),
            "document_card_count": len(cards),
            "folder_document_file_count": folder_document_intelligence.get("file_count") if folder_document_intelligence else 0,
        },
    }
    if not visible_files:
        return base_result

    config = llm_service.get_active_model_config(db)
    if not config:
        return {
            **base_result,
            "summary": {
                **base_result["summary"],
                "reason": "no_active_model_config",
                "document_card_count": len(cards),
                "folder_document_file_count": folder_document_intelligence.get("file_count") if folder_document_intelligence else 0,
            },
        }

    payload = {
        "question": question,
        "folder_document_intelligence": coerce_text(folder_document_intelligence.get("card_markdown")),
    }
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的文件夹文档理解导航模型。"
                "你只需要阅读用户问题和 folder_document_intelligence 这一个文件夹级文档理解文件，"
                "不要要求或假设已经看过任何原始文件。"
                "根据问题自行判断后续需要精读哪些文件，可以选择一个或多个文件。"
                "如果需要读取全部文件，请把文档理解文件中全部真实 file_id 放入 selected_file_ids。"
                "不要因为文件数量多而缩小范围，也不要让固定问题类型或系统规则代替你的判断。"
                "请只输出一个可解析的 JSON 对象，格式为："
                "{\"selection_mode\":\"selected_files\","
                "\"selected_file_ids\":[\"文档理解文件中真实存在的 file_id\"],"
                "\"question_understanding\":\"问题理解\",\"coverage_reason\":\"选择范围理由\"}。"
                "不要编造 file_id。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    append_task_debug_artifacts(
        db,
        task,
        write_llm_debug_artifact(
            settings,
            task_id=task.id,
            stage="document_card_navigation",
            direction="request",
            payload={
                "provider": config.provider,
                "model": config.model_name,
                "messages": messages,
            },
        ),
    )
    try:
        result = llm_service.call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=None,
            timeout_seconds=remaining_ask_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
        )
    except LLMProviderError as exc:
        append_task_debug_artifacts(
            db,
            task,
            write_llm_debug_artifact(
                settings,
                task_id=task.id,
                stage="document_card_navigation",
                direction="error",
                payload={
                    "provider": config.provider,
                    "model": config.model_name,
                    "error_code": exc.code,
                    "error_message": exc.message,
                },
            ),
        )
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
        raise AskModelError(f"文件夹文档理解导航失败：{exc.message}") from exc

    append_task_debug_artifacts(
        db,
        task,
        write_llm_debug_artifact(
            settings,
            task_id=task.id,
            stage="document_card_navigation",
            direction="response",
                payload={
                    "provider": config.provider,
                    "model": config.model_name,
                    "response_id": result.response_id,
                    "response_status": result.response_status,
                    "content": result.content,
                    "latency_ms": result.latency_ms,
                    "prompt_tokens": result.prompt_tokens,
                    "completion_tokens": result.completion_tokens,
                    "total_tokens": result.total_tokens,
                },
        ),
    )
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
        if config.api_protocol != "responses" or not result.response_id:
            raise AskModelError(f"文件夹文档理解导航没有返回可解析的文件选择结果：{exc}") from exc
        repair_input = response_input_text(
            "上一轮导航输出没有形成可解析 JSON。请不要重新解释问题，只输出一个 JSON 对象，"
            "根据用户问题自行选择需要精读的文件，严格使用文件夹文档理解文件中已有的 file_id。格式："
            "{\"selection_mode\":\"selected_files\",\"selected_file_ids\":[\"真实file_id\"],"
            "\"question_understanding\":\"...\",\"coverage_reason\":\"...\"}。"
        )
        try:
            repair_result = llm_service.call_response(
                config=config,
                input_items=repair_input,
                previous_response_id=result.response_id,
                settings=settings,
                max_tokens=None,
                timeout_seconds=remaining_ask_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
            )
            append_task_debug_artifacts(
                db,
                task,
                write_llm_debug_artifact(
                    settings,
                    task_id=task.id,
                    stage="document_card_navigation_repair",
                    direction="response",
                    payload={
                        "provider": config.provider,
                        "model": config.model_name,
                        "previous_response_id": result.response_id,
                        "response_id": repair_result.response_id,
                        "response_status": repair_result.response_status,
                        "content": repair_result.content,
                        "prompt_tokens": repair_result.prompt_tokens,
                        "completion_tokens": repair_result.completion_tokens,
                        "total_tokens": repair_result.total_tokens,
                    },
                ),
            )
            selection = parse_model_json(repair_result.content)
            result = repair_result
            usage = record_document_card_navigation_usage(
                db,
                task=task,
                user=user,
                config=config,
                result=repair_result,
                success=True,
            )
        except Exception as repair_exc:
            raise AskModelError(f"文件夹文档理解导航重试后仍未返回可解析的文件选择结果：{repair_exc}") from repair_exc

    selection_mode = normalize_navigation_selection_mode(
        selection.get("selection_mode")
        or selection.get("scope_mode")
        or selection.get("reading_scope")
        or selection.get("mode")
    )
    needs_full_reading = bool(
        selection.get("needs_full_reading")
        or selection.get("need_full_reading")
        or selection.get("requires_full_reading")
        or selection.get("full_read_required")
        or selection_mode == "whole_folder"
    )
    selection_for_hints = selection
    if needs_full_reading:
        selected_file_ids = [file.id for file in visible_files]
        selection_for_hints = {
            **selection,
            "selected_files": [{"file_id": file_id, "reason": "模型选择 whole_folder"} for file_id in selected_file_ids],
        }
    hints, selected_file_ids, selected_chunk_ids = build_card_navigation_hints(
        db,
        user=user,
        files=visible_files,
        selection=selection_for_hints,
    )
    return {
        "attention_hints": hints,
        "selected_file_ids": selected_file_ids,
        "selected_chunk_ids": [],
        "needs_full_reading": needs_full_reading,
        "selection_mode": selection_mode,
        "folder_document_intelligence": folder_document_intelligence,
        "response_id": result.response_id,
        "response_total_tokens": result.total_tokens,
        "token_usage": usage,
        "summary": {
            "status": "succeeded",
            "visible_file_count": len(visible_files),
            "document_card_count": len(cards),
            "folder_document_file_count": folder_document_intelligence.get("file_count") if folder_document_intelligence else 0,
            "folder_document_card_count": folder_document_intelligence.get("card_count") if folder_document_intelligence else 0,
            "folder_document_version_hash": folder_document_intelligence.get("version_hash") if folder_document_intelligence else None,
            "selected_file_count": len(selected_file_ids),
            "selected_chunk_count": 0,
            "needs_full_reading": needs_full_reading,
            "selection_mode": selection_mode,
            "full_read_reason": selection.get("full_read_reason") or selection.get("reason"),
            "question_understanding": selection.get("question_understanding") or selection.get("question_meaning"),
            "coverage_reason": selection.get("coverage_reason") or selection.get("coverage") or selection.get("reason"),
        },
    }


def build_folder_document_intelligence_for_navigation(
    db: Session,
    *,
    folder: FolderNode | None,
    visible_files: list[File],
    cards: dict[str, DocumentIntelligenceCard],
    user: User,
) -> dict[str, Any]:
    if folder:
        card = refresh_folder_document_intelligence_card(db, folder=folder, user=user)
        if card:
            return serialize_folder_document_intelligence_card(card, folder=folder)
    artifact = build_folder_document_intelligence_artifact(folder=folder, files=visible_files, cards=cards)
    return artifact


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


def serialize_folder_document_intelligence_card(
    card: FolderDocumentIntelligenceCard,
    *,
    folder: FolderNode | None = None,
) -> dict[str, Any]:
    manifest = card.manifest if isinstance(card.manifest, dict) else {}
    if not manifest and isinstance(card.manifest, list):
        manifest = {"files": card.manifest}
    return {
        "card_id": card.id,
        "folder_id": card.folder_node_id,
        "folder_name": folder.name if folder else manifest.get("folder_name"),
        "folder_path": folder.display_path if folder else manifest.get("folder_path"),
        "status": card.status,
        "card_markdown": coerce_text(card.card_markdown),
        "manifest": manifest,
        "file_count": card.file_count,
        "card_count": manifest.get("card_count") if isinstance(manifest, dict) else None,
        "source_file_ids": card.source_file_ids or [],
        "source_card_ids": card.source_card_ids or [],
        "version_hash": card.version_hash,
        "error_message": card.error_message,
        "updated_at": card.updated_at.isoformat() if card.updated_at else None,
        "created_at": card.created_at.isoformat() if card.created_at else None,
    }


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


def normalize_navigation_selection_mode(value: Any) -> str:
    text = coerce_text(value).lower().replace("-", "_").replace(" ", "_")
    if not text:
        return "selected_files"
    aliases = {
        "all": "whole_folder",
        "all_files": "whole_folder",
        "all_visible_files": "whole_folder",
        "entire": "whole_folder",
        "entire_folder": "whole_folder",
        "full": "whole_folder",
        "full_folder": "whole_folder",
        "folder": "whole_folder",
        "whole": "whole_folder",
        "whole_folder": "whole_folder",
        "selected": "selected_files",
        "selected_file": "selected_files",
        "selected_files": "selected_files",
    }
    return aliases.get(text, text)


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
    source_file_ids = selected_file_ids
    if not model_config:
        source_file_ids = unique_strings([*selected_file_ids, *request.open_file_ids])
    prompt_budget = build_prompt_budget(
        config=model_config,
        settings=settings,
        requested_context_tokens=int(settings.max_context_tokens or 0) or None,
    )
    selection_mode = normalize_navigation_selection_mode(card_navigation.get("selection_mode"))
    full_reading_requested = bool(card_navigation.get("needs_full_reading") or selection_mode == "whole_folder")
    selected_files = select_source_pack_files(
        db,
        user=user,
        filters=filters,
        selected_file_ids=source_file_ids,
        budget_mode=request.budget_mode,
        settings=settings,
        full_reading_requested=full_reading_requested,
    )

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
    )
    llm_context_summary = {
        "source_pack_mode": "folder_document_full_reading" if full_reading_requested else "folder_document_selected_files",
        "selected_file_count": len(selected_files),
        "document_count": len(included_documents),
        "document_card_count": sum(1 for document in included_documents if document.get("document_intelligence_card")),
        "evidence_anchor_count": len(evidence_annotations),
        "card_first_context": True,
        "model_requested_full_reading": full_reading_requested,
        "selected_file_ids": [file.id for file in selected_files],
        "folder_document_intelligence": {
            "card_id": (card_navigation.get("folder_document_intelligence") or {}).get("card_id"),
            "folder_id": (card_navigation.get("folder_document_intelligence") or {}).get("folder_id"),
            "file_count": (card_navigation.get("folder_document_intelligence") or {}).get("file_count"),
            "card_count": (card_navigation.get("folder_document_intelligence") or {}).get("card_count"),
            "version_hash": (card_navigation.get("folder_document_intelligence") or {}).get("version_hash"),
        },
        "document_card_navigation": card_navigation.get("summary"),
        "compression_policy": "folder_document_then_selected_file_full_chunks",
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
        "selected_file_chunk_policy": "all_chunks_no_system_scoring",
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
            "folders": [
                {
                    "folder_id": folder.get("folder_id"),
                    "folder_path": folder.get("folder_path"),
                    "scope_name": folder.get("scope_name"),
                }
                for folder in included_folders
            ],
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
    budget_mode: str,
    settings: Settings,
    full_reading_requested: bool = False,
) -> list[File]:
    visible_files = {file.id: file for file in list_visible_files(db, user=user, filters=filters)}
    if full_reading_requested:
        return list(visible_files.values())
    ordered_ids = unique_strings(selected_file_ids)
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
    return selected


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
) -> str:
    folder_document = card_navigation.get("folder_document_intelligence") if isinstance(card_navigation.get("folder_document_intelligence"), dict) else {}
    lines = [
        "# Recollo 源包",
        f"用户问题：{question}",
        "这一段不是让模型重新做导航，而是把文档卡选中的文件原文直接提供给模型。",
        "回答时只需要使用下面的原文 chunk 和其稳定 chunk_id 生成 answer 与 chunk_ids。",
        "不要在回答正文中展示 chunk_id；chunk_id 只用于后端来源绑定和前端小红点。",
        f"文档卡导航摘要：{card_navigation.get('summary')}",
        "",
        "## 文件夹文档理解文件",
        f"文件夹：{folder_document.get('folder_path') or ''}",
        f"文件数：{folder_document.get('file_count') or 0} | 卡片数：{folder_document.get('card_count') or 0}",
        f"版本：{folder_document.get('version_hash') or ''}",
        trim_text_to_tokens(coerce_text(folder_document.get("card_markdown")), 5000),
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
            continue

        chunk_sections = [build_source_pack_chunk_section(chunk=chunk) for chunk in chunks]
        chunk_tokens = sum(section["token_count_estimate"] for section in chunk_sections)
        selected_chunks.extend(chunks)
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
                "included_chunk_ids": [chunk.id for chunk in chunks],
                "content_sections": chunk_sections,
                "source_ref": source_ref_for_file(file),
                "inclusion_reason": "文档卡选择的文件被直接完整读入源包。",
                "token_count_estimate": chunk_tokens,
            }
        )
        for chunk in chunks:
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


def build_source_pack_chunk_section(*, chunk: Chunk) -> dict[str, Any]:
    content = chunk.content or ""
    token_count_estimate = max(chunk.token_count_estimate, estimate_text_tokens(content))
    return {
        "chunk_id": chunk.id,
        "chunk_index": chunk.chunk_index,
        "chunk_type": chunk.chunk_type,
        "title_path": chunk.title_path,
        "content": content,
        "token_count_estimate": token_count_estimate,
        "source_ref": source_ref_for_chunk(file=chunk.file, chunk=chunk),
        "source_anchor": chunk.ui_anchor or {},
        "truncated": False,
    }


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
            "selection_policy": "folder_document_then_selected_file_full_chunks",
            "selected_file_ids": [file.id for file in selected_files],
            "open_file_ids": request.open_file_ids,
            "document_card_navigation": card_navigation.get("summary"),
            "folder_document_intelligence": {
                "folder_id": (card_navigation.get("folder_document_intelligence") or {}).get("folder_id"),
                "file_count": (card_navigation.get("folder_document_intelligence") or {}).get("file_count"),
                "card_count": (card_navigation.get("folder_document_intelligence") or {}).get("card_count"),
                "version_hash": (card_navigation.get("folder_document_intelligence") or {}).get("version_hash"),
            },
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
            "policy": "ask_uses_folder_document_then_selected_file_full_chunks",
            "open_file_ids": request.open_file_ids,
            "selected_file_count": len(selected_files),
            "needs_full_reading": bool(card_navigation.get("needs_full_reading")),
            "selection_mode": normalize_navigation_selection_mode(card_navigation.get("selection_mode")),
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
    retry_reason: str | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    answer_contract = {
        "preferred_output": "JSON",
        "required_fields": ["answer", "chunk_ids"],
        "accepted_compatibility_fields": ["knowledge_based"],
        "rules": [
            "answer 只写最终给用户看的回答正文，不要把 chunk_id 写进正文。",
            "chunk_ids 只填写回答实际使用的、输入原文中可见的真实 chunk_id。",
            "不要输出 reading_notes、candidate_evidence、cited_evidence、source_ref、source_anchor 或任何中间阅读材料。",
            "不要输出每个文件的摘要，不要输出分批阅读结果；你已经读完提供的全部选中文件原文，现在直接回答问题。",
            "如果原文没有足够证据，answer 必须明确说明资料不足，chunk_ids 只填写实际使用的证据。",
        ],
    }
    payload = {
        "question": question,
        "task_prompt": request.task_prompt,
        "strict_knowledge": request.strict_knowledge,
        "insufficient_evidence_precheck": context.insufficient_evidence,
        "conflicting_sources": context.conflicting_sources[:8],
        "llm_context_summary": llm_context_summary,
        "knowledge_source_mode": "selected_files_full_raw_chunks",
        "answer_contract": answer_contract,
        "prompt_instructions": prompt_text,
        "llm_context": llm_context,
    }
    if retry_reason:
        payload["retry_reason"] = retry_reason
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的最终回答模型。用户问题、文件夹级文档理解文件以及文档卡选中的文件原文，"
                "都在用户消息 payload 中。现在请完整阅读 payload.llm_context 中提供的全部原文，按 chunk 在每个文件内的顺序理解内容，"
                "然后直接回答用户问题。不要重新选择文件，不要系统打分、裁剪或猜测原文没有的事实。"
                "你接下来只输出一个 JSON 对象，格式为 {\"answer\":\"最终回答正文\",\"chunk_ids\":[\"真实chunk_id\"]}。"
                "answer 是唯一的用户可见正文；chunk_ids 只用于后端绑定来源和前端小红点，绝不能出现在 answer 正文中。"
                "不要输出 reading_notes、candidate_evidence、cited_evidence、source_bindings、source_ref、source_anchor、"
                "分批摘要或任何中间阅读结果。chunk_ids 必须从 payload.llm_context 中的真实 [chunk:...] 标签原样复制。"
                "如果资料不足，明确回答资料不足，不要用常识补造具体事实。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    meta = {
        "estimated_message_tokens": estimate_message_tokens(messages),
        "llm_context_tokens": estimate_text_tokens(llm_context),
        "knowledge_context_tokens": estimate_text_tokens(llm_context),
        "payload_tokens": estimate_json_tokens({key: value for key, value in payload.items() if key != "llm_context"}),
        "llm_context_summary": llm_context_summary,
        "knowledge_source_mode": payload["knowledge_source_mode"],
        "input_batch_count": 1,
        "input_batch_policy": "single_model_call_full_selected_raw_chunks",
    }
    return messages, meta


def compact_list(value: Any, *, limit: int) -> list[Any]:
    return value[:limit] if isinstance(value, list) else []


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


def response_input_text(text: str) -> list[dict[str, Any]]:
    return [{"role": "user", "content": [{"type": "input_text", "text": text}]}]


def response_reading_batch_budget(*, config, settings: Settings) -> int:
    ack_tokens = max(int(settings.ask_response_reading_ack_max_output_tokens), 1)
    budget = build_prompt_budget(config=config, settings=settings, requested_output_tokens=ack_tokens)
    configured = max(int(settings.ask_response_reading_batch_tokens), 2048)
    single_request_limit = get_model_max_input_tokens(config, settings, fallback=configured)
    return max(min(configured, single_request_limit or configured, budget.available_prompt_tokens), 1024)


def split_response_source_text(text: str, *, max_tokens: int) -> list[str]:
    if estimate_text_tokens(text) <= max_tokens:
        return [text]
    segments: list[str] = []
    start = 0
    while start < len(text):
        low = start + 1
        high = min(len(text), start + max(max_tokens * 4, 1))
        best = low
        while low <= high:
            middle = (low + high) // 2
            if estimate_text_tokens(text[start:middle]) <= max_tokens:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        segment = text[start:best]
        if not segment:
            segment = text[start : start + 1]
            best = start + 1
        segments.append(segment)
        start = best
    return segments


def build_response_reading_batches(
    *,
    documents: list[dict[str, Any]],
    target_tokens: int,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    max_segment_tokens = max(target_tokens - 600, 512)
    for document_index, document in enumerate(documents, start=1):
        sections = sorted(
            [section for section in (document.get("content_sections") or []) if isinstance(section, dict)],
            key=lambda section: int(section.get("chunk_index") or 0),
        )
        for section_index, section in enumerate(sections):
            content = coerce_text(section.get("content"))
            if not content:
                continue
            segments = split_response_source_text(content, max_tokens=max_segment_tokens)
            for segment_index, segment in enumerate(segments, start=1):
                entry = {
                    "document_index": document_index,
                    "file_id": document.get("file_id"),
                    "file_name": document.get("file_name"),
                    "folder_path": document.get("folder_path"),
                    "chunk_id": section.get("chunk_id"),
                    "chunk_index": section.get("chunk_index"),
                    "chunk_type": section.get("chunk_type"),
                    "title_path": section.get("title_path"),
                    "segment_index": segment_index,
                    "segment_count": len(segments),
                    "is_document_start": section_index == 0 and segment_index == 1,
                    "content": segment,
                }
                entry["rendered"] = render_response_source_entry(entry)
                entry["token_count_estimate"] = estimate_text_tokens(entry["rendered"])
                entries.append(entry)

    batches: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    current_tokens = 0
    for entry in entries:
        entry_tokens = int(entry.get("token_count_estimate") or 0)
        if current and current_tokens + entry_tokens > target_tokens:
            batches.append(build_response_reading_batch(current))
            current = []
            current_tokens = 0
        current.append(entry)
        current_tokens += entry_tokens
    if current:
        batches.append(build_response_reading_batch(current))
    for index, batch in enumerate(batches, start=1):
        batch["batch_index"] = index
        batch["batch_count"] = len(batches)
        batch["text"] = render_response_reading_batch(batch)
        batch["token_count_estimate"] = estimate_text_tokens(batch["text"])
    return batches


def render_response_source_entry(entry: dict[str, Any]) -> str:
    lines = []
    if entry.get("is_document_start"):
        lines.append(f"[file:{entry.get('file_name') or '未命名文件'}]")
    if int(entry.get("segment_index") or 1) == 1:
        lines.append(f"[chunk:{entry.get('chunk_id')}]")
    else:
        lines.append("[chunk_continuation]")
    lines.append(str(entry.get("content") or ""))
    return "\n".join(lines)


def build_response_reading_batch(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "entries": entries,
        "file_ids": unique_strings([coerce_text(entry.get("file_id")) for entry in entries]),
        "chunk_ids": unique_strings([coerce_text(entry.get("chunk_id")) for entry in entries]),
    }


def render_response_reading_batch(batch: dict[str, Any]) -> str:
    batch_index = int(batch.get("batch_index") or 1)
    batch_count = int(batch.get("batch_count") or 1)
    body = "\n\n".join(str(entry.get("rendered") or "") for entry in batch.get("entries") or [])
    return (
        f"这是你已选择文件的原文阅读批次 {batch_index}/{batch_count}。\n"
        "请按文件和 chunk 的出现顺序完整阅读并保留上下文；不要回答用户问题，也不要生成任何中间阅读结果。\n"
        f"本批阅读完成后只回复：已读取第 {batch_index} 批。\n\n"
        f"{body}"
    ).strip()


def build_response_final_input(*, question: str, request: AskRequest) -> str:
    return (
        "你已经在同一个 Response 上下文中按原始顺序完整读取了用户选择的全部文件原文。"
        "现在只根据这些原文回答用户问题。不要重新选择文件，不要用摘要替代原文，"
        "也不要补造原文没有的事实或数字。\n"
        f"用户问题：{question}\n"
        f"用户附加任务要求：{request.task_prompt or '无'}\n"
        "请自行判断回答需要的证据，并在 chunk_ids 中列出所有直接支撑回答结论的 chunk。"
        "必须只输出一个可解析的 JSON 对象："
        '{"answer":"最终回答正文","chunk_ids":["完整chunk_id"]}。'
        "answer 只写给用户看的正文，不得出现 chunk_id。"
        "chunk_ids 必须逐字复制此前原文中真实出现的 [chunk:完整ID] 标记，不能截断、改写或编造，"
        "并按回答中事实出现的顺序列出。不要输出任何中间阅读结果。"
        "如果原文证据不足，answer 必须明确说明资料不足，不要编造。"
    )


def record_response_ask_usage(
    db: Session,
    *,
    user: User,
    task: Task,
    config,
    result,
    context: ContextAssemblyResponse,
    mode: str,
    included_file_ids: list[str] | None = None,
    included_chunk_ids: list[str] | None = None,
) -> TokenUsage:
    cost = estimate_cost(
        price_config=config.price_config,
        prompt_tokens=result.prompt_tokens,
        context_tokens=0,
        completion_tokens=result.completion_tokens,
    )
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode=mode,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
        token_is_estimated=result.token_is_estimated,
        latency_ms=result.latency_ms,
        estimated_cost=cost,
        included_folder_ids=ids_from_items(context.included_folders, "folder_id"),
        included_file_ids=included_file_ids or ids_from_items(context.included_documents, "file_id"),
        included_chunk_ids=included_chunk_ids or ids_from_items(context.evidence_annotations, "chunk_id"),
        success=True,
    )


def generate_response_chain_answer(
    db: Session,
    *,
    question: str,
    request: AskRequest,
    context: ContextAssemblyResponse,
    card_navigation: dict[str, Any],
    user: User,
    settings: Settings,
    task: Task,
    pipeline_started_at: float,
    max_output_tokens: int,
    prompt_budget,
) -> tuple[dict[str, str | None], TokenUsage | None, dict[str, Any]]:
    config = llm_service.get_active_model_config(db)
    if not config:
        raise AskModelError("模型配置在回答过程中不可用。")
    batch_budget = response_reading_batch_budget(config=config, settings=settings)
    batches = build_response_reading_batches(documents=context.included_documents, target_tokens=batch_budget)
    if not batches:
        return (
            {"knowledge_based": insufficient_message(), "model_supplement": None, "source_bindings": []},
            None,
            {
                "available": True,
                "provider": config.provider,
                "model": config.model_name,
                "api_protocol": config.api_protocol,
                "reason": "no_readable_source_batches",
                "input_batch_count": 0,
            },
        )

    previous_response_id = coerce_text(card_navigation.get("response_id")) or None
    if not previous_response_id:
        raise AskModelError("文件夹文档理解导航没有返回可续接的 response_id，无法在同一上下文中读取选中文件原文。")

    final_input = build_response_final_input(question=question, request=request)
    ack_tokens = max(int(settings.ask_response_reading_ack_max_output_tokens), 1)
    estimated_chain_tokens = int(card_navigation.get("response_total_tokens") or 0)
    estimated_chain_tokens += sum(int(batch.get("token_count_estimate") or 0) + ack_tokens for batch in batches)
    estimated_chain_tokens += estimate_text_tokens(final_input)
    if estimated_chain_tokens > prompt_budget.available_prompt_tokens:
        raise AskModelError(
            "选中文件的完整原文在分批续接后仍超过当前模型上下文窗口；Responses API 没有裁剪或摘要原文。"
            "请把模型配置中的 context window 调整为服务商为该模型提供的真实值，或让模型重新选择更合适的文件范围。"
        )

    reading_usages: list[TokenUsage] = []
    for batch in batches:
        batch_index = int(batch["batch_index"])
        input_items = response_input_text(batch["text"])
        record_ask_stage(
            db,
            task=task,
            stage="response_batch_reading",
            label=f"分批阅读选中文件 {batch_index}/{len(batches)}",
            progress=min(68 + int(20 * batch_index / max(len(batches), 1)), 88),
            details={
                "batch_index": batch_index,
                "batch_count": len(batches),
                "file_count": len(batch.get("file_ids") or []),
                "chunk_count": len(batch.get("chunk_ids") or []),
                "token_count_estimate": batch.get("token_count_estimate"),
                "policy": "responses_previous_response_id_ordered_full_chunks",
            },
        )
        append_task_debug_artifacts(
            db,
            task,
            write_llm_debug_artifact(
                settings,
                task_id=task.id,
                stage=f"response_reading_batch_{batch_index}",
                direction="request",
                payload={
                    "provider": config.provider,
                    "model": config.model_name,
                    "previous_response_id": previous_response_id,
                    "batch_index": batch_index,
                    "batch_count": len(batches),
                    "file_ids": batch.get("file_ids"),
                    "chunk_ids": batch.get("chunk_ids"),
                    "input": input_items,
                },
            ),
        )
        try:
            result = llm_service.call_response(
                config=config,
                input_items=input_items,
                previous_response_id=previous_response_id,
                settings=settings,
                max_tokens=ack_tokens,
                timeout_seconds=remaining_ask_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
            )
        except LLMProviderError as exc:
            record_failed_ask_llm_call(
                db,
                user=user,
                task=task,
                config=config,
                messages=[{"role": "user", "content": batch["text"]}],
                context=context,
                mode="ask_response_reading_batch",
                code=exc.code,
                message=exc.message,
            )
            if is_context_limit_error(exc.message):
                raise AskModelError(
                    f"模型在读取第 {batch_index}/{len(batches)} 批完整原文时拒绝了上下文；系统没有裁剪或摘要原文。"
                    "请核对该模型的真实 context window。"
                ) from exc
            raise AskModelError(exc.message) from exc
        if not result.response_id:
            raise AskModelError(f"模型读取第 {batch_index}/{len(batches)} 批后没有返回可续接的 response_id。")
        previous_response_id = result.response_id
        reading_usages.append(
            record_response_ask_usage(
                db,
                user=user,
                task=task,
                config=config,
                result=result,
                context=context,
                mode="ask_response_reading_batch",
                included_file_ids=batch.get("file_ids"),
                included_chunk_ids=batch.get("chunk_ids"),
            )
        )
        append_task_debug_artifacts(
            db,
            task,
            write_llm_debug_artifact(
                settings,
                task_id=task.id,
                stage=f"response_reading_batch_{batch_index}",
                direction="response",
                payload={
                    "provider": config.provider,
                    "model": config.model_name,
                    "response_id": result.response_id,
                    "response_status": result.response_status,
                    "content": result.content,
                    "latency_ms": result.latency_ms,
                    "prompt_tokens": result.prompt_tokens,
                    "completion_tokens": result.completion_tokens,
                    "total_tokens": result.total_tokens,
                },
            ),
        )

    final_input_items = response_input_text(final_input)
    append_task_debug_artifacts(
        db,
        task,
        write_llm_debug_artifact(
            settings,
            task_id=task.id,
            stage="final_answer_response",
            direction="request",
            payload={
                "provider": config.provider,
                "model": config.model_name,
                "previous_response_id": previous_response_id,
                "input": final_input_items,
                "batch_count": len(batches),
            },
        ),
    )
    try:
        result = llm_service.call_response(
            config=config,
            input_items=final_input_items,
            previous_response_id=previous_response_id,
            settings=settings,
            max_tokens=max_output_tokens,
            timeout_seconds=remaining_ask_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
        )
    except LLMProviderError as exc:
        record_failed_ask_llm_call(
            db,
            user=user,
            task=task,
            config=config,
            messages=[{"role": "user", "content": final_input}],
            context=context,
            mode="ask",
            code=exc.code,
            message=exc.message,
        )
        if is_context_limit_error(exc.message):
            raise AskModelError(
                "模型在完整读取全部批次后生成最终回答时超过上下文窗口；系统没有裁剪、摘要或替换原文。"
                "请核对该模型的真实 context window。"
            ) from exc
        raise AskModelError(exc.message) from exc
    if result.response_status == "incomplete":
        raise AskModelError("最终回答因模型输出上限而未完成，请提高 Max output tokens 后重试。")
    if not result.content.strip():
        raise AskModelError("模型完成分批阅读后没有返回最终回答正文。")
    append_task_debug_artifacts(
        db,
        task,
        write_llm_debug_artifact(
            settings,
            task_id=task.id,
            stage="final_answer_response",
            direction="response",
            payload={
                "provider": config.provider,
                "model": config.model_name,
                "response_id": result.response_id,
                "response_status": result.response_status,
                "content": result.content,
                "latency_ms": result.latency_ms,
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "total_tokens": result.total_tokens,
            },
        ),
    )
    usage = record_response_ask_usage(
        db,
        user=user,
        task=task,
        config=config,
        result=result,
        context=context,
        mode="ask",
    )
    sections = parse_answer_sections(result.content)
    return (
        sections,
        usage,
        {
            "available": True,
            "provider": config.provider,
            "model": config.model_name,
            "api_protocol": config.api_protocol,
            "latency_ms": sum(item.latency_ms for item in reading_usages) + result.latency_ms,
            "context_window_tokens": prompt_budget.model_context_window,
            "effective_prompt_window_tokens": prompt_budget.available_prompt_tokens,
            "max_output_tokens": max_output_tokens,
            "estimated_chain_tokens": estimated_chain_tokens,
            "knowledge_source_mode": "selected_files_full_raw_chunks_response_chain",
            "input_batch_count": len(batches),
            "input_batch_policy": "previous_response_id_ordered_full_chunks_then_direct_answer",
            "reading_token_usage_ids": [item.id for item in reading_usages],
        },
    )


def generate_final_answer(
    db: Session,
    *,
    question: str,
    request: AskRequest,
    context: ContextAssemblyResponse,
    card_navigation: dict[str, Any],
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

    max_output_tokens = get_model_max_output_tokens(config, settings)
    prompt_budget = build_prompt_budget(config=config, settings=settings, requested_output_tokens=max_output_tokens)
    if config.api_protocol == "responses":
        return generate_response_chain_answer(
            db,
            question=question,
            request=request,
            context=context,
            card_navigation=card_navigation,
            user=user,
            settings=settings,
            task=task,
            pipeline_started_at=pipeline_started_at,
            max_output_tokens=max_output_tokens,
            prompt_budget=prompt_budget,
        )
    prompt = get_active_prompt(db, prompt_type="answer_generation")
    prompt_text = render_prompt(
        prompt.content if prompt else "",
        {
            "query": question,
            "context": "[完整选中文件原文已在此前同一 Response 上下文中按顺序发送完毕，不要重新注入或摘要替代。]",
        },
    )
    effective_prompt_window = prompt_budget.model_context_window
    llm_context = context.llm_context
    llm_context_summary = dict(context.llm_context_summary or {})
    messages, prompt_meta = build_final_answer_messages(
        question=question,
        request=request,
        context=context,
        llm_context=llm_context,
        llm_context_summary=llm_context_summary,
        prompt_text=prompt_text,
    )
    if prompt_meta["estimated_message_tokens"] + max_output_tokens > effective_prompt_window:
        raise AskModelError(
            "选中文件的完整原文超过当前模型上下文窗口；系统没有裁剪或改写原文，请提高后端模型 context window，"
            "或减少文档卡选中的文件后重试。"
        )
    append_task_debug_artifacts(
        db,
        task,
        write_llm_debug_artifact(
            settings,
            task_id=task.id,
            stage="final_answer",
            direction="request",
            payload={
                "provider": config.provider,
                "model": config.model_name,
                "max_tokens": max_output_tokens,
                "prompt_meta": prompt_meta,
                "messages": messages,
            },
        ),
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
        append_task_debug_artifacts(
            db,
            task,
            write_llm_debug_artifact(
                settings,
                task_id=task.id,
                stage="final_answer",
                direction="error",
                payload={
                    "provider": config.provider,
                    "model": config.model_name,
                    "error_code": exc.code,
                    "error_message": exc.message,
                    "policy": "no_retry_with_cropped_or_summarized_source_pack",
                },
            ),
        )
        if is_context_limit_error(exc.message):
            raise AskModelError(
                "模型拒绝了完整选中文件原文：当前模型上下文窗口不足。系统没有裁剪原文，也没有用中间摘要替代原文，"
                "请提高后端模型 context window，或减少文档卡选中的文件后重试。"
            ) from exc
        raise AskModelError(exc.message) from exc
    append_task_debug_artifacts(
        db,
        task,
        write_llm_debug_artifact(
            settings,
            task_id=task.id,
            stage="final_answer",
            direction="response",
            payload={
                "provider": config.provider,
                "model": config.model_name,
                "content": result.content,
                "latency_ms": result.latency_ms,
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "total_tokens": result.total_tokens,
                "prompt_meta": prompt_meta,
            },
        ),
    )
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
            "input_batch_count": prompt_meta["input_batch_count"],
            "input_batch_policy": prompt_meta["input_batch_policy"],
        },
    )


def build_direct_answer_evidence(
    *,
    sections: dict[str, Any],
    context: ContextAssemblyResponse,
) -> tuple[dict[str, Any], bool]:
    """Resolve model-declared chunk ids without running a second evidence model."""
    declared = collect_verified_source_bindings(
        {
            "source_bindings": sections.get("source_bindings") or [],
        }
    )
    resolved = sanitize_source_bindings(declared, context=context)
    resolved = dedupe_bindings(resolved)
    knowledge = coerce_text(sections.get("knowledge_based"))
    answer_is_insufficient = is_insufficient_only_answer(knowledge)
    insufficient = bool(answer_is_insufficient or (context.insufficient_evidence and not resolved))
    if context_has_resolvable_chunks(context) and knowledge and not answer_is_insufficient and not resolved:
        insufficient = True
    verification = {
        "status": "succeeded",
        "insufficient_evidence": insufficient,
        "supported_claims": [],
        "unsupported_claims": (
            [{"claim": "source_binding_unresolved", "reason": "模型没有返回可解析的真实 chunk_id。"}]
            if knowledge and not answer_is_insufficient and not resolved and context_has_resolvable_chunks(context)
            else []
        ),
        "source_bindings": resolved,
        "source_binding_strategy": "model_declared_chunk_ids" if resolved else "missing_model_source_ids",
        "discarded_source_binding_count": max(len(declared) - len(resolved), 0),
        "resolved_source_binding_count": len(resolved),
        "direct_evidence": [],
        "derived_evidence": [],
        "derivation_traces": [],
    }
    return verification, insufficient


def parse_answer_sections(content: str) -> dict[str, Any]:
    try:
        payload = parse_model_json(content)
    except Exception:
        knowledge, inline_bindings = strip_inline_chunk_ids(content.strip() or insufficient_message())
        return {
            "knowledge_based": knowledge or insufficient_message(),
            "model_supplement": None,
            "source_bindings": inline_bindings,
        }
    knowledge = coerce_text(payload.get("knowledge_based") or payload.get("answer") or payload.get("content"))
    knowledge, inline_bindings = strip_inline_chunk_ids(knowledge or "")
    chunk_id_bindings = [
        {"chunk_id": chunk_id}
        for chunk_id in (payload.get("chunk_ids") if isinstance(payload.get("chunk_ids"), list) else [])
        if isinstance(chunk_id, str) and chunk_id.strip()
    ]
    result: dict[str, Any] = {
        "knowledge_based": knowledge or insufficient_message(),
        "model_supplement": None,
        "source_bindings": dedupe_bindings([*chunk_id_bindings, *collect_answer_source_bindings(payload), *inline_bindings]),
    }
    for key in ("direct_evidence", "derived_evidence", "derivation_traces"):
        if isinstance(payload.get(key), list):
            result[key] = payload[key]
    if "insufficient_evidence" in payload:
        result["answer_declared_insufficient_evidence"] = bool(payload.get("insufficient_evidence"))
    return result


def strip_inline_chunk_ids(text: str) -> tuple[str, list[dict[str, Any]]]:
    if not text:
        return "", []
    bindings: list[dict[str, Any]] = []

    def replace(match: re.Match[str]) -> str:
        chunk_id = normalize_declared_source_id(match.group("chunk_id"))
        if chunk_id:
            bindings.append({"chunk_id": chunk_id})
        return ""

    cleaned = INLINE_CHUNK_ID_PATTERN.sub(replace, text)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n[ \t]+", "\n", cleaned)
    cleaned = re.sub(r"\s+([,，。；;：:、.!?！？)\]}>])", r"\1", cleaned)
    cleaned = re.sub(r"([(<\[\{])\s+", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip(), dedupe_bindings(bindings)


def collect_answer_source_bindings(payload: dict[str, Any]) -> list[dict[str, Any]]:
    bindings: list[dict[str, Any]] = []

    def add_item(value: Any, *, claim: str | None = None) -> None:
        if isinstance(value, str):
            bindings.append({"chunk_id": value, **({"claim": claim} if claim else {})})
            return
        if not isinstance(value, dict):
            return
        local_claim = coerce_text(value.get("claim") or value.get("answer") or value.get("text") or claim)
        direct_id = value.get("chunk_id") or value.get("evidence_id") or value.get("source_id") or value.get("participating_chunk_id")
        if isinstance(direct_id, str):
            binding = dict(value)
            binding["chunk_id"] = direct_id
            if local_claim:
                binding["claim"] = local_claim
            bindings.append(binding)
        for key in ("chunk_ids", "evidence_chunk_ids", "evidence_ids", "source_ids", "participating_chunk_ids"):
            nested_ids = value.get(key)
            if isinstance(nested_ids, list):
                for nested_id in nested_ids:
                    if isinstance(nested_id, str):
                        bindings.append({"chunk_id": nested_id, **({"claim": local_claim} if local_claim else {})})
            elif isinstance(nested_ids, str):
                bindings.append({"chunk_id": nested_ids, **({"claim": local_claim} if local_claim else {})})
        source_ref = value.get("source_ref")
        if isinstance(source_ref, dict):
            binding = {"source_ref": source_ref}
            if local_claim:
                binding["claim"] = local_claim
            bindings.append(binding)
        for nested_key in (
            "source_bindings",
            "citations",
            "references",
            "source_refs",
            "evidence",
            "direct_evidence",
            "derived_evidence",
            "input_facts",
            "steps",
        ):
            nested = value.get(nested_key)
            if isinstance(nested, list):
                for nested_item in nested:
                    add_item(nested_item, claim=local_claim)
            elif isinstance(nested, dict) or isinstance(nested, str):
                add_item(nested, claim=local_claim)

    for key in (
        "source_bindings",
        "citations",
        "references",
        "source_refs",
        "evidence",
        "direct_evidence",
        "derived_evidence",
    ):
        value = payload.get(key)
        if isinstance(value, list):
            for item in value:
                add_item(item)
        elif isinstance(value, dict) or isinstance(value, str):
            add_item(value)
    return dedupe_bindings(bindings)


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


def context_has_resolvable_chunks(context: ContextAssemblyResponse) -> bool:
    for document in context.included_documents:
        if not isinstance(document, dict):
            continue
        for section in document.get("content_sections") or []:
            if isinstance(section, dict) and section.get("chunk_id") and coerce_text(section.get("content")):
                return True
    return False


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
        for key in ("chunk_ids", "evidence_chunk_ids", "evidence_ids", "participating_chunk_ids", "source_ids"):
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
    current_result = task.result if isinstance(task.result, dict) else {}
    debug_artifacts = current_result.get("debug_artifacts") if isinstance(current_result.get("debug_artifacts"), list) else []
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
        "debug_artifacts": debug_artifacts,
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
        "model_supplement_policy": "disabled_in_answer_contract",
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

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.context_assembly.schemas import ContextAssemblyResponse
from app.modules.knowledge_navigation.service import parse_model_json
from app.modules.knowledge_navigation.service import source_ref_for_chunk
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMProviderError
from app.modules.llm.budget import build_prompt_budget
from app.modules.llm.budget import estimate_message_tokens
from app.modules.llm.budget import estimate_text_tokens
from app.modules.llm.budget import get_model_max_output_tokens
from app.modules.llm.budget import is_context_limit_error
from app.modules.parsing.models import Chunk
from app.modules.tasks.models import Task
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.service import estimate_cost
from app.modules.tokens.service import record_token_usage
from app.modules.users.models import User


@dataclass
class GlobalReadingResult:
    status: str
    enabled: bool
    summary: dict[str, Any]
    ledger: dict[str, Any]
    source_refs: list[dict[str, Any]]
    token_usages: list[TokenUsage]


def should_use_global_reading(
    *,
    context: ContextAssemblyResponse,
    settings: Settings,
    config: Any | None,
) -> bool:
    if context.assembly_mode != "global_reasoning" or not config:
        return False
    summary = context.llm_context_summary or {}
    estimated_tokens = int(summary.get("estimated_tokens") or estimate_text_tokens(context.llm_context))
    document_count = int(summary.get("document_count") or len(context.included_documents))
    card_count = int(summary.get("document_card_count") or 0)
    card_coverage = card_count / max(document_count, 1)
    safe_single_prompt = max(int(settings.max_context_tokens or 0), 1024)
    if bool(summary.get("model_requested_full_reading")):
        return True
    if question_requires_exhaustive_reading(context.query):
        return estimated_tokens > int(safe_single_prompt * 0.72) or document_count > int(settings.context_balanced_max_files)
    if card_count and card_coverage >= 0.6 and not bool(summary.get("emergency_trimmed")):
        return False
    if document_count > int(settings.context_balanced_max_files) and card_coverage < 0.5:
        return True
    return (
        estimated_tokens > int(safe_single_prompt * 0.9)
        or bool(summary.get("emergency_trimmed"))
    )


def question_requires_exhaustive_reading(query: str) -> bool:
    normalized = (query or "").strip().lower()
    exhaustive_terms = (
        "全文",
        "全部原文",
        "所有原文",
        "逐字",
        "逐段",
        "逐份",
        "全量",
        "完整阅读",
        "审计",
        "逐个文件",
        "every file",
        "all files",
        "full text",
        "exhaustive",
        "audit",
    )
    return any(term in normalized for term in exhaustive_terms)


def run_global_reading(
    db: Session,
    *,
    question: str,
    context: ContextAssemblyResponse,
    user: User,
    settings: Settings,
    task: Task,
    pipeline_started_at: float,
) -> GlobalReadingResult:
    config = llm_service.get_active_model_config(db)
    if not config:
        return skipped_result("no_active_model_config")

    chunks = load_scope_chunks(db, context=context)
    if not chunks:
        return skipped_result("no_readable_chunks")

    max_output_tokens = min(get_model_max_output_tokens(config, settings), 1200)
    prompt_budget = build_prompt_budget(config=config, settings=settings, requested_output_tokens=max_output_tokens)
    batch_prompt_budget = reading_batch_prompt_budget(settings=settings, prompt_budget=prompt_budget)
    chunk_payloads = build_chunk_payloads(chunks=chunks, max_chunk_tokens=max(batch_prompt_budget // 2, 800))
    batches = build_batches(chunk_payloads=chunk_payloads, target_tokens=batch_prompt_budget)
    scope_manifest = build_scope_manifest(chunks=chunks)

    batch_results: list[dict[str, Any]] = []
    token_usages: list[TokenUsage] = []
    for index, batch in enumerate(batches):
        record_global_reading_progress(
            db,
            task=task,
            batch_index=index + 1,
            batch_count=len(batches),
            chunk_count=len(chunks),
            transport_segment_count=len(chunk_payloads),
        )
        payload = {
            "question": question,
            "batch_index": index + 1,
            "batch_count": len(batches),
            "scope_summary": {
                "file_count": len(scope_manifest["files"]),
                "chunk_count": len(chunks),
                "transport_segment_count": len(chunk_payloads),
            },
            "scope_manifest": scope_manifest,
            "batch_chunks": batch,
            "instructions": {
                "goal": "请把本批次所有原始 chunk 作为完整知识库阅读过程的一部分认真阅读。",
                "source_id_rule": "任何可能支持最终回答的事实都必须引用准确的 chunk_id；segment_index 只表示传输分段，不是来源编号。",
                "do_not_answer_final": "本步骤不要生成面向用户的最终答案，只输出结构化阅读账本。",
            },
        }
        messages = build_reading_messages(payload)
        try:
            result = llm_service.call_chat_completion(
                config=config,
                messages=messages,
                settings=settings,
                max_tokens=max_output_tokens,
                timeout_seconds=remaining_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
            )
        except LLMProviderError as exc:
            if is_context_limit_error(exc.message):
                raise
            raise
        usage = record_global_reading_usage(
            db,
            config=config,
            task=task,
            user=user,
            result=result,
            messages=messages,
        )
        token_usages.append(usage)
        batch_results.append(parse_reading_batch_result(result.content, batch_index=index + 1))

    ledger = build_reading_ledger(
        question=question,
        chunks=chunks,
        scope_manifest=scope_manifest,
        batches=batch_results,
        batch_count=len(batches),
    )
    return GlobalReadingResult(
        status="succeeded",
        enabled=True,
        summary=ledger["summary"],
        ledger=ledger,
        source_refs=source_refs_for_chunks(chunks),
        token_usages=token_usages,
    )


def record_global_reading_progress(
    db: Session,
    *,
    task: Task,
    batch_index: int,
    batch_count: int,
    chunk_count: int,
    transport_segment_count: int,
) -> None:
    current = task.result if isinstance(task.result, dict) else {}
    stages = [item for item in current.get("stages", []) if isinstance(item, dict)]
    progress = min(67, 63 + int((batch_index / max(batch_count, 1)) * 4))
    timestamp = datetime.now(timezone.utc).isoformat()
    entry = {
        "stage": "global_knowledge_reading",
        "label": "分批阅读知识库",
        "progress": progress,
        "updated_at": timestamp,
        "details": {
            "batch_index": batch_index,
            "batch_count": batch_count,
            "chunk_count": chunk_count,
            "transport_segment_count": transport_segment_count,
        },
    }
    if stages and stages[-1].get("stage") == "global_knowledge_reading":
        stages[-1] = entry
    else:
        stages.append(entry)
    task.progress = max(int(task.progress or 0), progress)
    task.result = {
        **current,
        "current_stage": "global_knowledge_reading",
        "stage_label": "分批阅读知识库",
        "stage_updated_at": timestamp,
        "stages": stages,
    }
    db.flush()
    payload = task.payload if isinstance(task.payload, dict) else {}
    if payload.get("async"):
        db.commit()


def skipped_result(reason: str) -> GlobalReadingResult:
    summary = {"status": "skipped", "reason": reason}
    return GlobalReadingResult(
        status="skipped",
        enabled=False,
        summary=summary,
        ledger={"summary": summary, "observations": [], "source_bindings": []},
        source_refs=[],
        token_usages=[],
    )


def load_scope_chunks(db: Session, *, context: ContextAssemblyResponse) -> list[Chunk]:
    file_ids = [
        document.get("file_id")
        for document in context.included_documents
        if isinstance(document, dict) and isinstance(document.get("file_id"), str)
    ]
    if not file_ids:
        return []
    return list(
        db.scalars(
            select(Chunk)
            .where(Chunk.file_id.in_(file_ids), Chunk.quality != "empty")
            .order_by(Chunk.file_id.asc(), Chunk.chunk_index.asc())
        ).all()
    )


def reading_batch_prompt_budget(*, settings: Settings, prompt_budget) -> int:
    configured_safe = int(settings.max_context_tokens or 32000)
    provider_safe = int(prompt_budget.available_prompt_tokens)
    return max(min(configured_safe, provider_safe, 24000), 2048)


def build_chunk_payloads(*, chunks: list[Chunk], max_chunk_tokens: int) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for chunk in chunks:
        segments = split_text_for_transport(chunk.content, max_chunk_tokens=max_chunk_tokens)
        for index, segment in enumerate(segments):
            payloads.append(
                {
                    "chunk_id": chunk.id,
                    "file_id": chunk.file_id,
                    "file_name": chunk.file.original_name,
                    "folder_path": chunk.file.folder_node.display_path if chunk.file.folder_node else None,
                    "chunk_index": chunk.chunk_index,
                    "title_path": chunk.title_path,
                    "chunk_type": chunk.chunk_type,
                    "page_start": chunk.page_start,
                    "line_start": chunk.line_start,
                    "line_end": chunk.line_end,
                    "segment_index": index + 1,
                    "segment_count": len(segments),
                    "content": segment,
                    "token_count_estimate": estimate_text_tokens(segment),
                }
            )
    return payloads


def split_text_for_transport(text: str, *, max_chunk_tokens: int) -> list[str]:
    if estimate_text_tokens(text) <= max_chunk_tokens:
        return [text]
    segments: list[str] = []
    start = 0
    # CJK-heavy text is roughly one token per character in the local estimator.
    max_chars = max(max_chunk_tokens, 200)
    while start < len(text):
        end = min(start + max_chars, len(text))
        segment = text[start:end]
        while segment and estimate_text_tokens(segment) > max_chunk_tokens:
            end = start + max((end - start) // 2, 1)
            segment = text[start:end]
        if not segment:
            break
        segments.append(segment)
        start = end
    return segments or [text]


def build_batches(*, chunk_payloads: list[dict[str, Any]], target_tokens: int) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    used = 0
    for payload in chunk_payloads:
        tokens = int(payload.get("token_count_estimate") or estimate_text_tokens(payload.get("content"))) + 120
        if current and used + tokens > target_tokens:
            batches.append(current)
            current = []
            used = 0
        current.append(payload)
        used += tokens
    if current:
        batches.append(current)
    return batches


def build_scope_manifest(*, chunks: list[Chunk]) -> dict[str, Any]:
    files: dict[str, dict[str, Any]] = {}
    for chunk in chunks:
        file_entry = files.setdefault(
            chunk.file_id,
            {
                "file_id": chunk.file_id,
                "file_name": chunk.file.original_name,
                "folder_path": chunk.file.folder_node.display_path if chunk.file.folder_node else None,
                "chunk_ids": [],
            },
        )
        file_entry["chunk_ids"].append(chunk.id)
    return {"files": list(files.values())}


def build_reading_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的全局知识阅读步骤。请围绕用户问题阅读本批次原始 chunks，"
                "并只返回 JSON。根对象字段必须包含 batch_summary、observations、direct_evidence、"
                "derived_evidence_inputs、entity_facts、candidate_source_bindings、uncertainties、coverage。"
                "direct_evidence 记录原文直接陈述的事实；derived_evidence_inputs 记录后续比较、排序、"
                "计算或归纳可能需要的输入事实；entity_facts 记录实体、指标、值、单位、时间和来源。"
                "凡是可能参与最终回答或推导的事实，都必须使用 batch_chunks 中真实存在的 chunk_id；"
                "禁止编造 id。不要生成最终用户答案。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


def parse_reading_batch_result(content: str, *, batch_index: int) -> dict[str, Any]:
    try:
        payload = parse_model_json(content)
    except Exception:
        payload = {"batch_summary": content.strip(), "observations": [], "candidate_source_bindings": []}
    result = {
        "batch_index": batch_index,
        "batch_summary": coerce_text(payload.get("batch_summary") or payload.get("summary")),
        "observations": ensure_list(payload.get("observations")),
        "direct_evidence": ensure_list(payload.get("direct_evidence")),
        "derived_evidence_inputs": ensure_list(payload.get("derived_evidence_inputs")),
        "entity_facts": ensure_list(payload.get("entity_facts")),
        "candidate_source_bindings": ensure_list(payload.get("candidate_source_bindings") or payload.get("source_bindings")),
        "uncertainties": ensure_list(payload.get("uncertainties")),
        "coverage": payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {},
    }
    return result


def build_reading_ledger(
    *,
    question: str,
    chunks: list[Chunk],
    scope_manifest: dict[str, Any],
    batches: list[dict[str, Any]],
    batch_count: int,
) -> dict[str, Any]:
    observations = flatten_batch_key(batches, "observations")
    direct_evidence = flatten_batch_key(batches, "direct_evidence")
    derived_inputs = flatten_batch_key(batches, "derived_evidence_inputs")
    entity_facts = flatten_batch_key(batches, "entity_facts")
    candidate_bindings = flatten_batch_key(batches, "candidate_source_bindings")
    uncertainties = flatten_batch_key(batches, "uncertainties")
    summary = {
        "status": "succeeded",
        "question": question,
        "file_count": len(scope_manifest["files"]),
        "chunk_count": len(chunks),
        "batch_count": batch_count,
        "observation_count": len(observations),
        "candidate_source_binding_count": len(candidate_bindings),
        "coverage_policy": "all_scope_chunks_read_in_token_safe_batches",
    }
    return {
        "summary": summary,
        "scope_manifest": scope_manifest,
        "batch_summaries": [
            {
                "batch_index": batch.get("batch_index"),
                "summary": batch.get("batch_summary"),
                "coverage": batch.get("coverage"),
            }
            for batch in batches
        ],
        "observations": observations,
        "direct_evidence": direct_evidence,
        "derived_evidence_inputs": derived_inputs,
        "entity_facts": entity_facts,
        "source_bindings": candidate_bindings,
        "uncertainties": uncertainties,
    }


def flatten_batch_key(batches: list[dict[str, Any]], key: str) -> list[Any]:
    values: list[Any] = []
    for batch in batches:
        value = batch.get(key)
        if isinstance(value, list):
            values.extend(value)
    return values


def source_refs_for_chunks(chunks: list[Chunk]) -> list[dict[str, Any]]:
    return [source_ref_for_chunk(file=chunk.file, chunk=chunk) for chunk in chunks]


def merge_reading_sources_into_context(context: ContextAssemblyResponse, result: GlobalReadingResult) -> None:
    if not result.source_refs:
        return
    context.sources = dedupe_sources([*context.sources, *result.source_refs])
    known_annotations = {
        annotation.get("chunk_id")
        for annotation in context.evidence_annotations
        if isinstance(annotation, dict) and annotation.get("chunk_id")
    }
    for source in result.source_refs:
        chunk_id = source.get("chunk_id")
        if not chunk_id or chunk_id in known_annotations:
            continue
        context.evidence_annotations.append(
            {
                "chunk_id": chunk_id,
                "file_id": source.get("file_id"),
                "file_name": source.get("file_name"),
                "file_document_id": source.get("file_document_id"),
                "chunk_index": source.get("chunk_index"),
                "title_path": None,
                "excerpt": source.get("excerpt"),
                "source_ref": source,
                "source_anchor": source.get("ui_anchor") or {},
                "reason": "Included by Global Knowledge Reading coverage.",
                "token_count_estimate": estimate_text_tokens(source.get("excerpt")),
            }
        )
        known_annotations.add(chunk_id)


def dedupe_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str | None, str | None]] = set()
    for source in sources:
        if not isinstance(source, dict):
            continue
        key = (source.get("file_id"), source.get("chunk_id"))
        if key in seen:
            continue
        seen.add(key)
        result.append(source)
    return result


def record_global_reading_usage(
    db: Session,
    *,
    config,
    task: Task,
    user: User,
    result,
    messages: list[dict[str, str]],
) -> TokenUsage:
    prompt_tokens = result.prompt_tokens or estimate_message_tokens(messages)
    cost = estimate_cost(
        price_config=config.price_config,
        prompt_tokens=prompt_tokens,
        context_tokens=0,
        completion_tokens=result.completion_tokens,
    )
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode="global_reading",
        prompt_tokens=prompt_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens or prompt_tokens + result.completion_tokens,
        token_is_estimated=result.token_is_estimated,
        latency_ms=result.latency_ms,
        estimated_cost=cost,
        success=True,
    )


def remaining_timeout_seconds(*, settings: Settings, pipeline_started_at: float) -> float:
    total_timeout = float(settings.ask_pipeline_timeout_seconds or settings.llm_default_timeout_seconds)
    elapsed = time.monotonic() - pipeline_started_at
    return max(total_timeout - elapsed, 1.0)


def ensure_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()

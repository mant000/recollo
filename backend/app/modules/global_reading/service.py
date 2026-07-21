from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import as_completed
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone
from types import SimpleNamespace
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
from app.modules.llm.debug import append_task_debug_artifacts
from app.modules.llm.debug import write_llm_debug_artifact
from app.modules.parsing.models import Chunk
from app.modules.tasks.models import Task
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.service import estimate_cost
from app.modules.tokens.service import record_token_usage
from app.modules.users.models import User


_model_call_lock = threading.Lock()
_model_call_semaphores: dict[tuple[str, int], threading.BoundedSemaphore] = {}


@dataclass
class GlobalReadingResult:
    status: str
    enabled: bool
    summary: dict[str, Any]
    materials: dict[str, Any]
    source_refs: list[dict[str, Any]]
    token_usages: list[TokenUsage]

    @property
    def ledger(self) -> dict[str, Any]:
        return self.materials


def should_use_global_reading(
    *,
    context: ContextAssemblyResponse,
    settings: Settings,
    config: Any | None,
) -> bool:
    if not config:
        return False
    return any(isinstance(document, dict) and document.get("content_sections") for document in context.included_documents)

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
                "goal": "\u8bf7\u628a\u672c\u6279\u6b21\u6240\u6709\u539f\u59cb chunk \u4f5c\u4e3a\u5b8c\u6574\u77e5\u8bc6\u5e93\u9605\u8bfb\u8fc7\u7a0b\u7684\u4e00\u90e8\u5206\uff0c\u8ba4\u771f\u9605\u8bfb\u3002",
                "source_id_rule": "\u4efb\u4f55\u53ef\u80fd\u652f\u6301\u6700\u7ec8\u56de\u7b54\u7684\u4e8b\u5b9e\u90fd\u5fc5\u987b\u5f15\u7528\u51c6\u786e\u7684 chunk_id\uff1b segment_index \u53ea\u8868\u793a\u4f20\u8f93\u5206\u6bb5\uff0c\u4e0d\u662f\u6765\u6e90\u7f16\u53f7\u3002",
                "do_not_answer_final": "\u672c\u6b65\u9aa4\u4e0d\u8981\u751f\u6210\u9762\u5411\u7528\u6237\u7684\u6700\u7ec8\u7b54\u6848\uff0c\u53ea\u8f93\u51fa\u7ed3\u6784\u5316\u9605\u8bfb\u8d26\u672c\u3002",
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
        materials=ledger,
        source_refs=source_refs_for_chunks(chunks),
        token_usages=token_usages,
    )


def build_query_focused_reading_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "\u4f60\u662f Recollo\uff08\u62fe\u5377\uff09\u7684\u95ee\u9898\u805a\u7126\u6587\u4ef6\u9605\u8bfb\u6b65\u9aa4\u3002"
                "\u8bf7\u9605\u8bfb\u5f53\u524d\u9009\u4e2d\u6587\u4ef6\u7684 token-safe \u6279\u6b21\uff0c\u5e76\u4e14\u53ea\u8fd4\u56de JSON\u3002"
                "JSON \u5fc5\u987b\u5305\u542b knowledge_based \u548c source_bindings\u3002"
                "knowledge_based \u662f\u8fd9\u4e00\u6279\u6b21\u539f\u6587\u80fd\u591f\u652f\u6301\u7684\u7528\u6237\u53ef\u89c1\u6b63\u6587\uff0c"
                "\u4e0d\u8981\u5305\u542b chunk_id\u3001citations \u6216\u6765\u6e90\u7f16\u53f7\u3002"
                "source_bindings \u662f\u6241\u5e73\u6570\u7ec4\uff0c\u5143\u7d20\u53ef\u4ee5\u662f {claim, chunk_id} \u6216 {claim, chunk_ids}\uff1b"
                "chunk_id \u5fc5\u987b\u4ece batch_chunks \u4e2d\u539f\u6837\u590d\u5236\u3002"
                "\u5982\u679c\u5f53\u524d\u6279\u6b21\u6ca1\u6709\u76f8\u5173\u8bc1\u636e\uff0c\u8bf7\u8fd4\u56de knowledge_based \u4e3a\u7a7a\u5b57\u7b26\u4e32\u3001source_bindings \u4e3a\u7a7a\u6570\u7ec4\u3002"
                "\u4e0d\u8981\u8f93\u51fa reading_notes\u3001candidate_evidence\u3001cited_evidence \u6216\u4efb\u4f55\u5185\u90e8\u7b14\u8bb0\u5c42\u3002"
                "\u5982\u679c\u6587\u4ef6\u88ab\u62c6\u6210\u591a\u4e2a\u6279\u6b21\uff0c\u8fd9\u4e9b\u6279\u6b21\u5df2\u7ecf\u6309\u6587\u4ef6\u539f\u6587\u987a\u5e8f\u7ed9\u51fa\u3002"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]

def build_query_focused_reading_chunk_payloads(*, document: dict[str, Any], sections: list[dict[str, Any]], max_chunk_tokens: int) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for section in sections:
        content = coerce_text(section.get("content") or "")
        segments = split_text_for_transport(content, max_chunk_tokens=max_chunk_tokens)
        for index, segment in enumerate(segments):
            payloads.append(
                {
                    "chunk_id": section.get("chunk_id"),
                    "chunk_index": section.get("chunk_index"),
                    "title_path": section.get("title_path"),
                    "chunk_type": section.get("chunk_type"),
                    "segment_index": index + 1,
                    "segment_count": len(segments),
                    "content": segment,
                    "truncated": bool(section.get("truncated")),
                }
            )
    return payloads


def prompt_batch_payloads(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for item in batch:
        sanitized.append({key: value for key, value in item.items() if not key.startswith("_")})
    return sanitized


def run_query_focused_reading_call(
    *,
    config: Any,
    settings: Settings,
    spec: dict[str, Any],
    max_tokens: int,
    task_id: str | None,
    pipeline_started_at: float,
):
    metadata = {
        "provider": config.provider,
        "model": config.model_name,
        "batch_index": spec.get("batch_index"),
        "batch_count": spec.get("batch_count"),
        "file_id": spec.get("file_id"),
        "file_name": spec.get("file_name"),
        "file_batch_index": spec.get("file_batch_index"),
        "file_batch_count": spec.get("file_batch_count"),
        "chunk_ids": spec.get("chunk_ids"),
    }
    debug_artifacts: list[dict[str, Any] | None] = [
        write_llm_debug_artifact(
            settings,
            task_id=task_id,
            stage="query_focused_reading",
            direction=f"batch_{spec.get('batch_index')}_request",
            payload={
                **metadata,
                "max_tokens": max_tokens,
                "messages": spec["messages"],
            },
        )
    ]
    try:
        result = run_with_query_focused_reading_model_limit(
            config=config,
            settings=settings,
            call=lambda: llm_service.call_chat_completion(
                config=config,
                messages=spec["messages"],
                settings=settings,
                max_tokens=max_tokens,
                timeout_seconds=remaining_timeout_seconds(settings=settings, pipeline_started_at=pipeline_started_at),
            ),
        )
    except Exception as exc:
        debug_artifacts.append(
            write_llm_debug_artifact(
                settings,
                task_id=task_id,
                stage="query_focused_reading",
                direction=f"batch_{spec.get('batch_index')}_error",
                payload={
                    **metadata,
                    "error_type": type(exc).__name__,
                    "error_message": getattr(exc, "message", str(exc)),
                    "error_code": getattr(exc, "code", None),
                },
            )
        )
        raise
    debug_artifacts.append(
        write_llm_debug_artifact(
            settings,
            task_id=task_id,
            stage="query_focused_reading",
            direction=f"batch_{spec.get('batch_index')}_response",
            payload={
                **metadata,
                "content": result.content,
                "latency_ms": result.latency_ms,
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "total_tokens": result.total_tokens,
            },
        )
    )
    return {"result": result, "debug_artifacts": debug_artifacts}


def parse_query_focused_reading_result(content: str, *, batch_index: int, spec: dict[str, Any]) -> dict[str, Any]:
    try:
        payload = parse_model_json(content)
    except Exception:
        payload = {"knowledge_based": content.strip(), "source_bindings": []}
    coverage = spec.get("coverage") if isinstance(spec.get("coverage"), dict) else {}
    payload_coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    knowledge = query_reading_answer_text(payload)
    source_bindings = collect_query_reading_source_bindings(payload, default_claim=knowledge)
    result = {
        "batch_index": batch_index,
        "file_id": spec.get("file_id"),
        "file_name": spec.get("file_name"),
        "file_batch_index": spec.get("file_batch_index"),
        "file_batch_count": spec.get("file_batch_count"),
        "chunk_ids": list(spec.get("chunk_ids") or []),
        "knowledge_based": knowledge,
        "batch_summary": knowledge,
        "source_bindings": source_bindings,
        "candidate_source_bindings": source_bindings,
        "observations": [],
        "direct_evidence": [],
        "derived_evidence_inputs": [],
        "entity_facts": [],
        "uncertainties": ensure_list(payload.get("uncertainties")),
        "coverage": {**coverage, **payload_coverage},
    }
    return result


def query_reading_answer_text(payload: dict[str, Any]) -> str:
    text = coerce_text(
        payload.get("knowledge_based")
        or payload.get("answer")
        or payload.get("content")
        or payload.get("batch_answer")
        or payload.get("batch_summary")
        or payload.get("file_summary")
        or payload.get("summary")
    )
    if text:
        return text
    notes = payload.get("reading_notes")
    if not isinstance(notes, list):
        return ""
    pieces: list[str] = []
    for note in notes:
        if not isinstance(note, dict):
            continue
        piece = coerce_text(note.get("extracted_content") or note.get("content") or note.get("note") or note.get("summary"))
        if piece:
            pieces.append(piece)
    return "\n".join(pieces)


def collect_query_reading_source_bindings(payload: dict[str, Any], *, default_claim: str | None = None) -> list[dict[str, Any]]:
    bindings: list[dict[str, Any]] = []

    def add_binding(item: Any, *, claim: str | None = None) -> None:
        effective_claim = coerce_text(claim or default_claim)
        if isinstance(item, str):
            bindings.append({"chunk_id": item, **({"claim": effective_claim} if effective_claim else {})})
            return
        if not isinstance(item, dict):
            return
        local_claim = coerce_text(item.get("claim") or item.get("target_item") or item.get("answer_span") or effective_claim)
        direct_id = item.get("chunk_id") or item.get("evidence_id") or item.get("source_id") or item.get("participating_chunk_id")
        if isinstance(direct_id, str):
            bindings.append({**item, "chunk_id": direct_id, **({"claim": local_claim} if local_claim else {})})
        for key in ("chunk_ids", "evidence_chunk_ids", "evidence_ids", "source_ids", "participating_chunk_ids"):
            value = item.get(key)
            ids = value if isinstance(value, list) else [value] if isinstance(value, str) else []
            for chunk_id in ids:
                if isinstance(chunk_id, str):
                    bindings.append({"chunk_id": chunk_id, **({"claim": local_claim} if local_claim else {})})
        source_ref = item.get("source_ref")
        if isinstance(source_ref, dict):
            bindings.append({"source_ref": source_ref, **({"claim": local_claim} if local_claim else {})})
        for nested_key in (
            "source_bindings",
            "citations",
            "references",
            "source_refs",
            "evidence",
            "direct_evidence",
            "derived_evidence",
            "candidate_evidence",
            "cited_evidence",
            "reading_notes",
            "input_facts",
            "steps",
        ):
            nested = item.get(nested_key)
            if isinstance(nested, list):
                for nested_item in nested:
                    add_binding(nested_item, claim=local_claim)
            elif isinstance(nested, dict) or isinstance(nested, str):
                add_binding(nested, claim=local_claim)

    for key in (
        "source_bindings",
        "citations",
        "references",
        "source_refs",
        "evidence",
        "direct_evidence",
        "derived_evidence",
        "candidate_source_bindings",
        "candidate_evidence",
        "cited_evidence",
        "reading_notes",
    ):
        value = payload.get(key)
        if isinstance(value, list):
            for item in value:
                add_binding(item)
        elif isinstance(value, dict) or isinstance(value, str):
            add_binding(value)
    return dedupe_query_reading_bindings(bindings)


def dedupe_query_reading_bindings(bindings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for binding in bindings:
        source_ref = binding.get("source_ref") if isinstance(binding.get("source_ref"), dict) else {}
        file_id = coerce_text(binding.get("file_id") or source_ref.get("file_id"))
        chunk_id = coerce_text(binding.get("chunk_id") or source_ref.get("chunk_id"))
        claim = coerce_text(binding.get("claim"))
        if not file_id and not chunk_id:
            continue
        key = (file_id, chunk_id, claim)
        if key in seen:
            continue
        seen.add(key)
        result.append(binding)
    return result


def build_query_focused_reading_materials(
    *,
    question: str,
    documents: list[dict[str, Any]],
    batches: list[dict[str, Any]],
    batch_count: int,
    file_failures: list[dict[str, Any]],
) -> dict[str, Any]:
    batch_answers = [
        coerce_text(batch.get("knowledge_based") or batch.get("batch_summary"))
        for batch in batches
        if coerce_text(batch.get("knowledge_based") or batch.get("batch_summary"))
    ]
    source_bindings = flatten_batch_key(batches, "source_bindings")
    uncertainties = flatten_batch_key(batches, "uncertainties")
    successful_file_ids = {batch.get("file_id") for batch in batches if isinstance(batch.get("file_id"), str)}
    failed_file_ids = {failure.get("file_id") for failure in file_failures if isinstance(failure.get("file_id"), str)}
    total_chunk_ids = unique_strings(
        [
            section.get("chunk_id")
            for document in documents
            for section in (document.get("content_sections") or [])
            if isinstance(section, dict) and isinstance(section.get("chunk_id"), str)
        ]
    )
    covered_chunk_ids = unique_strings(flatten_batch_key(batches, "chunk_ids"))
    batches_by_file: dict[str, list[dict[str, Any]]] = {}
    for batch in batches:
        file_id = batch.get("file_id")
        if isinstance(file_id, str):
            batches_by_file.setdefault(file_id, []).append(batch)
    flat_batch_summaries: list[dict[str, Any]] = []
    file_packages: list[dict[str, Any]] = []
    for document in documents:
        file_id = document.get("file_id")
        if not isinstance(file_id, str):
            continue
        file_batches = sorted(
            batches_by_file.get(file_id, []),
            key=lambda batch: (
                int(batch.get("file_batch_index") or 0),
                int(batch.get("batch_index") or 0),
            ),
        )
        file_chunk_ids = unique_strings(
            [
                chunk_id
                for batch in file_batches
                for chunk_id in (batch.get("chunk_ids") or [])
                if isinstance(chunk_id, str)
            ]
        )
        flat_batch_summaries.extend(
            [
                {
                    "batch_index": batch.get("batch_index"),
                    "file_id": batch.get("file_id"),
                    "file_name": batch.get("file_name"),
                    "file_batch_index": batch.get("file_batch_index"),
                    "file_batch_count": batch.get("file_batch_count"),
                    "knowledge_based": batch.get("knowledge_based") or batch.get("batch_summary"),
                    "chunk_ids": batch.get("chunk_ids") or [],
                    "source_bindings": batch.get("source_bindings") or batch.get("candidate_source_bindings") or [],
                    "coverage": batch.get("coverage"),
                }
                for batch in file_batches
            ]
        )
        failure = next((item for item in file_failures if item.get("file_id") == file_id), None)
        status = "succeeded"
        if file_id in failed_file_ids and file_id in successful_file_ids:
            status = "partial"
        elif file_id in failed_file_ids:
            status = "failed"
        file_packages.append(
            {
                "file_id": file_id,
                "file_name": document.get("file_name"),
                "folder_path": document.get("folder_path"),
                "title": document.get("title"),
                "status": status,
                "chunk_count": len(file_chunk_ids),
                "chunk_ids": file_chunk_ids,
                "batch_count": len(file_batches),
                "batches": file_batches,
                "error_code": failure.get("error_code") if isinstance(failure, dict) else None,
                "error_message": failure.get("error_message") if isinstance(failure, dict) else None,
            }
        )
    summary = {
        "status": "succeeded",
        "question": question,
        "file_count": len(documents),
        "successful_file_count": len(successful_file_ids),
        "failed_file_count": len(failed_file_ids),
        "partial_file_count": len(successful_file_ids & failed_file_ids),
        "batch_count": batch_count,
        "successful_batch_count": len(batches),
        "failed_batch_count": len(file_failures),
        "chunk_count": len(total_chunk_ids),
        "covered_chunk_count": len(covered_chunk_ids),
        "omitted_chunk_count": max(len(total_chunk_ids) - len(covered_chunk_ids), 0),
        "answer_batch_count": len(batch_answers),
        "source_binding_count": len(source_bindings),
        "coverage_policy": "model_selected_files_all_chunks_batched_no_system_scoring",
    }
    return {
        "summary": summary,
        "files": file_packages,
        "batch_summaries": flat_batch_summaries,
        "batch_answers": batch_answers,
        "source_bindings": source_bindings,
        "uncertainties": uncertainties,
        "file_failures": file_failures,
    }


def build_query_focused_reading_ledger(
    *,
    question: str,
    documents: list[dict[str, Any]],
    batches: list[dict[str, Any]],
    batch_count: int,
    file_failures: list[dict[str, Any]],
) -> dict[str, Any]:
    return build_query_focused_reading_materials(
        question=question,
        documents=documents,
        batches=batches,
        batch_count=batch_count,
        file_failures=file_failures,
    )


def source_refs_for_reading_batches(db: Session, *, documents: list[dict[str, Any]], batches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    allowed_file_ids = {document.get("file_id") for document in documents if isinstance(document.get("file_id"), str)}
    source_refs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for batch in batches:
        batch_chunk_ids = batch.get("chunk_ids") if isinstance(batch.get("chunk_ids"), list) else collect_chunk_ids(batch)
        for chunk_id in unique_strings([item for item in batch_chunk_ids if isinstance(item, str)]):
            if chunk_id in seen:
                continue
            chunk = db.get(Chunk, chunk_id)
            if not chunk or chunk.file_id not in allowed_file_ids:
                continue
            seen.add(chunk_id)
            source_refs.append(source_ref_for_chunk(file=chunk.file, chunk=chunk))
    return source_refs


def collect_chunk_ids(value: Any) -> list[str]:
    ids: list[str] = []

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            for key in ("chunk_id", "evidence_id", "source_id", "participating_chunk_id"):
                value = item.get(key)
                if isinstance(value, str):
                    ids.append(value)
            for key in ("chunk_ids", "evidence_ids", "source_ids", "participating_chunk_ids"):
                value = item.get(key)
                if isinstance(value, list):
                    ids.extend([item for item in value if isinstance(item, str)])
                elif isinstance(value, str):
                    ids.append(value)
            for nested_key in ("source_bindings", "source_refs", "direct_evidence", "derived_evidence", "derivation_traces", "input_facts", "steps"):
                visit(item.get(nested_key))
        elif isinstance(item, list):
            for nested in item:
                visit(nested)

    visit(value)
    return ids


def unique_strings(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str) or not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def record_failed_global_reading_usage(
    db: Session,
    *,
    config,
    task: Task,
    user: User,
    messages: list[dict[str, str]],
    spec: dict[str, Any] | None = None,
    error_code: str,
    error_message: str,
) -> TokenUsage:
    prompt_tokens = estimate_message_tokens(messages)
    return record_token_usage(
        db,
        task_id=task.id,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode="global_reading",
        prompt_tokens=prompt_tokens,
        completion_tokens=0,
        total_tokens=prompt_tokens,
        token_is_estimated=True,
        latency_ms=0,
        estimated_cost=0,
        included_file_ids=[spec["file_id"]] if isinstance(spec, dict) and spec.get("file_id") else None,
        included_chunk_ids=spec.get("chunk_ids") if isinstance(spec, dict) and spec.get("chunk_ids") else None,
        success=False,
        error_code=error_code,
        error_message=error_message,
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
        materials={"summary": summary, "observations": [], "source_bindings": []},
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


def query_focused_reading_batch_budget(*, settings: Settings, prompt_budget) -> int:
    configured_safe = int(settings.max_context_tokens or 32000)
    provider_safe = int(prompt_budget.available_prompt_tokens)
    return max(min(configured_safe, provider_safe, 24000), 2048)


def reading_batch_prompt_budget(*, settings: Settings, prompt_budget) -> int:
    return query_focused_reading_batch_budget(settings=settings, prompt_budget=prompt_budget)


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
    spec: dict[str, Any] | None = None,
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
        included_file_ids=[spec["file_id"]] if isinstance(spec, dict) and spec.get("file_id") else None,
        included_chunk_ids=spec.get("chunk_ids") if isinstance(spec, dict) and spec.get("chunk_ids") else None,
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

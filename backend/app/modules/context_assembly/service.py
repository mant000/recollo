from __future__ import annotations

from collections import Counter
from collections import defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.files.models import File
from app.modules.files.service import get_file_for_user
from app.modules.folder_scope.models import FolderNode
from app.modules.folder_scope.models import FolderScopeBlock
from app.modules.folder_scope.service import user_can_access_folder
from app.modules.folder_scope.service import visible_files_for_folder_subtree
from app.modules.document_intelligence.models import DocumentIntelligenceCard
from app.modules.knowledge_navigation.models import RetrievalTrace
from app.modules.knowledge_navigation.schemas import SearchRequest
from app.modules.knowledge_navigation.service import list_visible_files
from app.modules.knowledge_navigation.service import normalize_text
from app.modules.knowledge_navigation.service import run_knowledge_navigation
from app.modules.knowledge_navigation.service import source_ref_for_chunk
from app.modules.knowledge_navigation.service import source_ref_for_file
from app.modules.llm.budget import build_prompt_budget
from app.modules.llm.budget import estimate_text_tokens
from app.modules.llm.service import get_active_model_config
from app.modules.parsing.models import Chunk
from app.modules.tokens.service import record_token_usage
from app.modules.users.models import User

from .models import ContextAssembly
from .schemas import ContextAssemblyResponse
from .schemas import ContextRequest


VALID_ASSEMBLY_MODES = {"global_reasoning", "balanced", "efficient"}


class ContextAssemblyError(ValueError):
    pass


def assemble_context_package(
    db: Session,
    *,
    request: ContextRequest,
    user: User,
    settings: Settings,
) -> ContextAssemblyResponse:
    query = request.query.strip()
    if not query:
        raise ContextAssemblyError("Query is required.")
    mode = normalize_assembly_mode(request.budget_mode)
    model_config = get_active_model_config(db)
    token_budget = build_token_budget(request=request, settings=settings, mode=mode, model_config=model_config)

    trace = load_or_create_trace(db, request=request, user=user, query=query)
    attention_hints = list(request.attention_hints or [])
    if not attention_hints:
        navigation = run_knowledge_navigation(
            db,
            request=SearchRequest(
                query=query,
                filters=request.filters,
                limit=token_budget["attention_hint_limit"],
                rerank=True,
                include_trace=True,
            ),
            user=user,
            settings=settings,
        )
        attention_hints = navigation.attention_hints
        trace = db.get(RetrievalTrace, navigation.trace_id) if navigation.trace_id else trace

    card_scope_file_ids = model_card_navigation_file_ids(attention_hints)
    resolved = resolve_attention_hints(db, user=user, hints=attention_hints)
    filtered_content: list[dict[str, Any]] = list(resolved["filtered_content"])
    included_folders = build_included_folders(
        folders=resolved["folders"].values(),
        token_budget=token_budget,
        filtered_content=filtered_content,
        compact_scope=bool(card_scope_file_ids),
    )
    included_files, extra_filtered = select_included_files(
        db,
        user=user,
        resolved=resolved,
        request=request,
        mode=mode,
        token_budget=token_budget,
    )
    filtered_content.extend(extra_filtered)
    included_documents, selected_chunks, document_filtered = build_included_documents(
        db,
        files=included_files,
        hinted_chunks=resolved["chunks"],
        mode=mode,
        token_budget=token_budget,
    )
    filtered_content.extend(document_filtered)

    evidence_annotations = build_evidence_annotations(selected_chunks=selected_chunks, hinted_chunks=resolved["chunks"])
    sources = dedupe_sources(
        [document["source_ref"] for document in included_documents if document.get("source_ref")]
        + [annotation["source_ref"] for annotation in evidence_annotations if annotation.get("source_ref")]
    )
    source_markers: list[dict[str, Any]] = []
    conflicting_sources = detect_context_conflicts(included_files)
    insufficient_evidence = predict_insufficient_evidence(
        included_documents=included_documents,
        selected_chunks=selected_chunks,
        conflicting_sources=conflicting_sources,
        strict_knowledge=request.strict_knowledge,
    )
    knowledge_scope = build_knowledge_scope(
        folders=included_folders,
        documents=included_documents,
        sources=sources,
        mode=mode,
    )
    assembled_context = render_assembled_context(
        query=query,
        mode=mode,
        token_budget=token_budget,
        attention_hints=attention_hints,
        included_folders=included_folders,
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        filtered_content=filtered_content,
        conflicting_sources=conflicting_sources,
        insufficient_evidence=insufficient_evidence,
    )
    token_estimate = build_token_estimate(
        assembled_context=assembled_context,
        included_folders=included_folders,
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        filtered_content=filtered_content,
    )
    llm_context, llm_context_summary = build_llm_context(
        query=query,
        mode=mode,
        token_budget=token_budget,
        included_folders=included_folders,
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        conflicting_sources=conflicting_sources,
        insufficient_evidence=insufficient_evidence,
    )
    token_estimate["llm_context_tokens"] = llm_context_summary["estimated_tokens"]
    token_estimate["llm_compression_level"] = llm_context_summary["compression_level"]
    filter_reasons = aggregate_filter_reasons(filtered_content)

    usage = record_context_token_usage(
        db,
        user=user,
        settings=settings,
        token_estimate=token_estimate,
        included_folders=included_folders,
        included_documents=included_documents,
        selected_chunks=selected_chunks,
        filtered_content=filtered_content,
    )
    assembly = ContextAssembly(
        retrieval_trace_id=trace.id if trace else None,
        user_id=user.id,
        query=query,
        attention_hints=attention_hints,
        included_folders=strip_folder_internal(included_folders),
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        sources=sources,
        source_markers=source_markers,
        token_budget=token_budget,
        token_estimate=token_estimate,
        included_content_ref=None,
        filtered_content=filtered_content,
        filter_reasons=filter_reasons,
        conflicting_sources=conflicting_sources,
        insufficient_evidence=insufficient_evidence,
        allow_model_supplement=request.allow_model_supplement,
        model_supplement_used=False,
        assembly_mode=mode,
    )
    db.add(assembly)
    db.flush()
    assembly.included_content_ref = write_context_snapshot(
        settings=settings,
        assembly_id=assembly.id,
        assembled_context=assembled_context,
    )
    update_trace_with_context(
        trace=trace,
        included_folders=strip_folder_internal(included_folders),
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        source_markers=source_markers,
        filtered_content=filtered_content,
        conflicting_sources=conflicting_sources,
        insufficient_evidence=insufficient_evidence,
        token_budget=token_budget,
        usage_id=usage.id,
        mode=mode,
    )
    db.flush()

    return ContextAssemblyResponse(
        context_assembly_id=assembly.id,
        query=query,
        assembled_context=assembled_context,
        context_text=assembled_context,
        llm_context=llm_context,
        llm_context_summary=llm_context_summary,
        knowledge_scope=knowledge_scope,
        attention_hints=attention_hints,
        included_folders=strip_folder_internal(included_folders),
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        chunks=evidence_annotations,
        sources=sources,
        source_markers=source_markers,
        retrieved_files=[document_summary(document) for document in included_documents],
        filtered_content=filtered_content,
        filtered_files=[item for item in filtered_content if item.get("content_type") == "file"],
        filter_reasons=filter_reasons,
        conflicting_sources=conflicting_sources,
        insufficient_evidence=insufficient_evidence,
        token_estimate=token_estimate,
        token_budget=token_budget,
        assembly_mode=mode,
        included_content_ref=assembly.included_content_ref,
        trace_id=trace.id if trace and request.include_trace else None,
        token_usage=token_usage_summary(usage),
    )


def normalize_assembly_mode(value: str | None) -> str:
    mode = (value or "global_reasoning").strip().lower()
    if mode == "global":
        mode = "global_reasoning"
    if mode not in VALID_ASSEMBLY_MODES:
        raise ContextAssemblyError(f"Unsupported budget_mode: {value}")
    return mode


def build_token_budget(*, request: ContextRequest, settings: Settings, mode: str, model_config=None) -> dict[str, Any]:
    prompt_budget = build_prompt_budget(
        config=model_config,
        settings=settings,
        requested_context_tokens=request.max_context_tokens,
    )
    total = int(prompt_budget.model_context_window)
    output = int(prompt_budget.max_output_tokens)
    max_files = request.max_files or (settings.context_balanced_max_files if mode == "balanced" else settings.context_global_max_files)
    if mode == "efficient":
        max_files = min(max_files, settings.context_balanced_max_files)
    return {
        "mode": mode,
        "max_context_tokens": total,
        "max_output_tokens": output,
        "available_context_tokens": prompt_budget.available_prompt_tokens,
        "model_context_window": prompt_budget.model_context_window,
        "safety_margin_tokens": prompt_budget.safety_margin_tokens,
        "requested_context_tokens": request.max_context_tokens,
        "max_tokens_per_file": settings.max_tokens_per_file,
        "max_tokens_per_folder_scope": settings.max_tokens_per_folder_scope,
        "max_files": max_files,
        "attention_hint_limit": 20,
    }


def load_or_create_trace(db: Session, *, request: ContextRequest, user: User, query: str) -> RetrievalTrace | None:
    if request.trace_id:
        trace = db.get(RetrievalTrace, request.trace_id)
        if not trace or (user.role != "admin" and trace.user_id != user.id):
            raise ContextAssemblyError("Trace not found.")
        return trace
    if not request.include_trace:
        return None
    trace = RetrievalTrace(
        user_id=user.id,
        query=query,
        normalized_query=normalize_text(query),
        mode="context",
        filters=request.filters,
        attention_hints=request.attention_hints,
        scoring_details={
            "policy": "context_assembly_revalidates_attention_hints_before_inclusion",
            "attention_hints_are_not_hard_boundaries": True,
        },
        insufficient_evidence=False,
        allow_model_supplement=request.allow_model_supplement,
        model_supplement_used=False,
    )
    db.add(trace)
    db.flush()
    return trace


def resolve_attention_hints(db: Session, *, user: User, hints: list[dict]) -> dict[str, Any]:
    folders: dict[str, FolderNode] = {}
    files: dict[str, File] = {}
    chunks: dict[str, Chunk] = {}
    filtered_content: list[dict[str, Any]] = []
    for hint in hints:
        if not isinstance(hint, dict):
            filtered_content.append(filter_item("hint", None, "invalid_attention_hint", "Attention hint is not an object."))
            continue
        target = hint.get("attention_target") if isinstance(hint.get("attention_target"), dict) else {}
        source = hint.get("source_ref") if isinstance(hint.get("source_ref"), dict) else {}
        found = False

        folder_id = target.get("folder_id") or source.get("folder_id")
        if isinstance(folder_id, str):
            folder = db.get(FolderNode, folder_id)
            if folder and user_can_access_folder(db, folder=folder, user=user):
                folders[folder.id] = folder
                found = True

        file_id = target.get("file_id") or source.get("file_id")
        if isinstance(file_id, str):
            file = get_file_for_user(db, file_id=file_id, user=user)
            if file:
                files[file.id] = file
                if file.folder_node:
                    folders[file.folder_node.id] = file.folder_node
                found = True

        chunk_id = target.get("chunk_id") or source.get("chunk_id")
        if isinstance(chunk_id, str):
            chunk = db.get(Chunk, chunk_id)
            if chunk:
                file = get_file_for_user(db, file_id=chunk.file_id, user=user)
                if file:
                    chunks[chunk.id] = chunk
                    files[file.id] = file
                    if file.folder_node:
                        folders[file.folder_node.id] = file.folder_node
                    found = True

        if not found:
            filtered_content.append(
                filter_item(
                    "hint",
                    hint.get("hint_id"),
                    "invalid_or_inaccessible_hint_source",
                    "Attention hint did not resolve to an accessible folder, file, or chunk.",
                    hint=hint,
                )
            )
    return {"folders": folders, "files": files, "chunks": chunks, "filtered_content": filtered_content}


def build_included_folders(
    *,
    folders,
    token_budget: dict[str, Any],
    filtered_content: list[dict[str, Any]],
    compact_scope: bool = False,
) -> list[dict[str, Any]]:
    included: list[dict[str, Any]] = []
    for folder in sorted(folders, key=lambda item: item.display_path):
        block = folder.scope_block
        if not block:
            filtered_content.append(filter_item("folder", folder.id, "missing_folder_scope", "Folder has no scope block."))
            continue
        if compact_scope:
            content = "模型文档卡片导航已选择具体文件或 chunk；该文件夹仅作为路径范围保留，不展开完整文件夹正文。"
        else:
            content = trim_to_tokens(block.scope_text or "", token_budget["max_tokens_per_folder_scope"])
        token_count = estimate_text_tokens(content)
        included.append(
            {
                "folder": folder,
                "folder_id": folder.id,
                "folder_scope_block_id": block.id,
                "folder_path": folder.display_path,
                "scope_name": block.scope_name,
                "scope_path": block.scope_path,
                "scope_text": content,
                "file_type_summary": block.file_type_summary or {},
                "timeline_summary": block.timeline_summary or {},
                "authority_summary": block.authority_summary or {},
                "parse_index_summary": block.parse_index_summary or {},
                "token_count_estimate": token_count,
                "source_anchor": folder_anchor(folder),
            }
        )
    return included


def folder_anchor(folder: FolderNode) -> dict[str, Any]:
    return (folder.metadata_ or {}).get("ui_anchor") or {
        "kind": "folder",
        "folder_id": folder.id,
        "tree_node_id": f"folder-{folder.id}",
        "path": folder.display_path,
    }


def select_included_files(
    db: Session,
    *,
    user: User,
    resolved: dict[str, Any],
    request: ContextRequest,
    mode: str,
    token_budget: dict[str, Any],
) -> tuple[list[File], list[dict[str, Any]]]:
    card_scope_file_ids = model_card_navigation_file_ids(request.attention_hints)
    files: dict[str, File] = {}
    if card_scope_file_ids:
        for file_id in card_scope_file_ids:
            file = get_file_for_user(db, file_id=file_id, user=user)
            if file:
                files[file.id] = file
    else:
        files = dict(resolved["files"])
    filtered: list[dict[str, Any]] = []
    if not card_scope_file_ids:
        for folder in resolved["folders"].values():
            folder_files = visible_files_for_folder_subtree(db, folder=folder, user=user)
            for file in folder_files:
                files.setdefault(file.id, file)
        if mode == "global_reasoning":
            for file in list_visible_files(db, user=user, filters=request.filters):
                files.setdefault(file.id, file)
        elif not files:
            for file in list_visible_files(db, user=user, filters=request.filters):
                files.setdefault(file.id, file)

    ordered = sorted(
        files.values(),
        key=lambda file: (
            file.id in resolved["files"],
            bool(file.is_authoritative),
            bool(file.is_current),
            file.modified_at or file.uploaded_at,
        ),
        reverse=True,
    )
    max_files = int(token_budget["max_files"])
    included = ordered[:max_files]
    for file in ordered[max_files:]:
        reason = "max_files_limit" if mode == "global_reasoning" else "low_relevance_in_balanced_mode"
        filtered.append(filter_item("file", file.id, reason, "File was outside the assembly file budget.", file=file))
    return included, filtered


def model_card_navigation_file_ids(hints: list[dict]) -> set[str]:
    selected: set[str] = set()
    for hint in hints:
        if not isinstance(hint, dict) or hint.get("origin") != "model_document_card_navigation":
            continue
        target = hint.get("attention_target") if isinstance(hint.get("attention_target"), dict) else {}
        source = hint.get("source_ref") if isinstance(hint.get("source_ref"), dict) else {}
        file_id = target.get("file_id") or source.get("file_id")
        if isinstance(file_id, str):
            selected.add(file_id)
    return selected


def build_included_documents(
    db: Session,
    *,
    files: list[File],
    hinted_chunks: dict[str, Chunk],
    mode: str,
    token_budget: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[Chunk], list[dict[str, Any]]]:
    included_documents: list[dict[str, Any]] = []
    selected_chunks: list[Chunk] = []
    filtered: list[dict[str, Any]] = []
    available_total = int(token_budget["available_context_tokens"])

    for file in files:
        document = file.document
        if not document:
            filtered.append(filter_item("file", file.id, "missing_document", "File has no parsed document.", file=file))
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
            filtered.append(filter_item("file", file.id, "empty_or_unextractable_content", "File has no usable chunks.", file=file))
        file_hint_chunks = {chunk.id: chunk for chunk in hinted_chunks.values() if chunk.file_id == file.id}
        card_anchor_ids = collect_card_anchor_ids(card)
        chosen, chunk_filtered = select_chunks_for_document(
            chunks=chunks,
            hinted_chunks=file_hint_chunks,
            card_anchor_ids=card_anchor_ids,
            has_document_card=bool(card and card.status == "succeeded"),
            mode=mode,
            file_budget=min(int(token_budget["max_tokens_per_file"]), max(available_total, 0)),
        )
        filtered.extend(chunk_filtered)
        chunk_tokens = sum(section["token_count_estimate"] for section in chosen)
        available_total = max(available_total - chunk_tokens, 0)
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
                "document_preview": trim_to_tokens(document.extracted_text_preview or "", 600),
                "document_intelligence_card": serialize_document_card(card, file=file),
                "included_chunk_ids": [chunk.id for chunk in selected_chunk_models],
                "content_sections": chosen,
                "source_ref": source_ref_for_file(file),
                "inclusion_reason": "文档通过文件夹、文件或 chunk 注意力线索扩展纳入。",
                "token_count_estimate": chunk_tokens,
            }
        )
    return included_documents, dedupe_chunks(selected_chunks), filtered


def select_chunks_for_document(
    *,
    chunks: list[Chunk],
    hinted_chunks: dict[str, Chunk],
    card_anchor_ids: set[str],
    has_document_card: bool,
    mode: str,
    file_budget: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if file_budget <= 0:
        return [], [filter_item("chunk", chunk.id, "over_token_budget", "No document token budget remained.") for chunk in chunks[:20]]
    window = 1 if mode in {"global_reasoning", "balanced"} else 0
    priority_ids: set[str] = set()
    index_by_chunk = {chunk.id: index for index, chunk in enumerate(chunks)}
    for chunk_id in hinted_chunks:
        index = index_by_chunk.get(chunk_id)
        if index is None:
            continue
        start = max(index - window, 0)
        end = min(index + window + 1, len(chunks))
        priority_ids.update(chunk.id for chunk in chunks[start:end])
    for chunk_id in card_anchor_ids:
        index = index_by_chunk.get(chunk_id)
        if index is None:
            continue
        start = max(index - window, 0)
        end = min(index + window + 1, len(chunks))
        priority_ids.update(chunk.id for chunk in chunks[start:end])

    candidate_ids: list[str] = []
    for chunk in chunks:
        if chunk.id in priority_ids:
            candidate_ids.append(chunk.id)
    if mode == "global_reasoning":
        if has_document_card:
            preview_count = 2 if not priority_ids else 0
            candidate_ids.extend(chunk.id for chunk in chunks[:preview_count] if chunk.id not in priority_ids)
        else:
            candidate_ids.extend(chunk.id for chunk in chunks if chunk.id not in priority_ids)
    elif mode == "balanced":
        candidate_ids.extend(chunk.id for chunk in chunks[:5] if chunk.id not in priority_ids)
    else:
        candidate_ids = candidate_ids[: max(len(hinted_chunks), 1)]

    seen: set[str] = set()
    candidates = []
    by_id = {chunk.id: chunk for chunk in chunks}
    for chunk_id in candidate_ids:
        if chunk_id in seen or chunk_id not in by_id:
            continue
        seen.add(chunk_id)
        candidates.append(by_id[chunk_id])

    selected: list[dict[str, Any]] = []
    filtered: list[dict[str, Any]] = []
    used = 0
    for chunk in candidates:
        raw_tokens = max(chunk.token_count_estimate, estimate_text_tokens(chunk.content))
        remaining = file_budget - used
        if remaining <= 0:
            filtered.append(filter_item("chunk", chunk.id, "over_token_budget", "Chunk exceeded the per-file token budget."))
            continue
        content = chunk.content
        truncated = False
        if raw_tokens > remaining:
            if not selected and remaining >= 16:
                content = trim_to_tokens(content, remaining)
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
                "ui_anchor": chunk.ui_anchor,
                "truncated": truncated,
            }
        )

    selected_ids = {section["chunk_id"] for section in selected}
    for chunk in chunks:
        if chunk.id not in selected_ids and chunk.id not in seen:
            reason = "not_needed_after_document_range_expansion" if mode == "global_reasoning" else "low_relevance_in_balanced_mode"
            filtered.append(filter_item("chunk", chunk.id, reason, "Chunk remained outside the assembled document range."))
    return selected, filtered[:80]


def get_document_intelligence_card(db: Session, *, file_id: str) -> DocumentIntelligenceCard | None:
    return db.scalar(
        select(DocumentIntelligenceCard).where(
            DocumentIntelligenceCard.file_id == file_id,
            DocumentIntelligenceCard.status == "succeeded",
        )
    )


def collect_card_anchor_ids(card: DocumentIntelligenceCard | None) -> set[str]:
    if not card or not isinstance(card.high_value_sections, list):
        return set()
    result: set[str] = set()
    for item in card.high_value_sections:
        if not isinstance(item, dict):
            continue
        chunk_id = item.get("chunk_id")
        if isinstance(chunk_id, str):
            result.add(chunk_id)
    return result


def serialize_document_card(card: DocumentIntelligenceCard | None, *, file: File) -> dict[str, Any] | None:
    if not card or card.status != "succeeded":
        return None
    return {
        "card_id": card.id,
        "summary": card.summary,
        "document_type": card.document_type,
        "topics": card.topics,
        "entities": card.entities,
        "time_range": card.time_range,
        "possible_questions": card.possible_questions,
        "high_value_sections": card.high_value_sections,
        "relationship_hints": card.relationship_hints,
        "authority_hint": card.authority_hint,
        "confidence": float(card.confidence) if card.confidence is not None else None,
        "version": {
            "file_uploaded_at": iso_datetime(file.uploaded_at),
            "file_modified_at": iso_datetime(file.modified_at or file.uploaded_at),
            "card_created_at": iso_datetime(card.created_at),
            "card_updated_at": iso_datetime(card.updated_at),
        },
    }


def build_evidence_annotations(*, selected_chunks: list[Chunk], hinted_chunks: dict[str, Chunk]) -> list[dict[str, Any]]:
    annotations: list[dict[str, Any]] = []
    hinted_ids = set(hinted_chunks)
    for chunk in selected_chunks:
        if chunk.id not in hinted_ids and len(annotations) >= max(len(hinted_ids), 1):
            continue
        annotations.append(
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
                "reason": "由知识导航标记为高价值线索。" if chunk.id in hinted_ids else "作为文档上下文纳入。",
                "token_count_estimate": max(chunk.token_count_estimate, estimate_text_tokens(chunk.content[:500])),
            }
        )
    return annotations


def detect_context_conflicts(files: list[File]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    by_logical: dict[str, list[File]] = defaultdict(list)
    for file in files:
        by_logical[file.logical_file_id].append(file)
    for logical_id, group in by_logical.items():
        file_ids = [file.id for file in group]
        if len(group) > 1:
            conflicts.append(
                {
                    "type": "multiple_versions",
                    "logical_file_id": logical_id,
                    "file_ids": file_ids,
                    "reason": "同一逻辑文件的多个版本被纳入上下文。",
                }
            )
        outdated = [file.id for file in group if not file.is_current]
        if outdated:
            conflicts.append(
                {
                    "type": "outdated_version",
                    "logical_file_id": logical_id,
                    "file_ids": outdated,
                    "reason": "一个或多个纳入文件不是当前版本。",
                }
            )
    by_folder: dict[str | None, list[File]] = defaultdict(list)
    for file in files:
        by_folder[file.folder_node_id].append(file)
    for folder_id, group in by_folder.items():
        if any(file.is_authoritative for file in group) and any(not file.is_authoritative for file in group):
            conflicts.append(
                {
                    "type": "authority_mixed",
                    "folder_id": folder_id,
                    "file_ids": [file.id for file in group],
                    "reason": "同一上下文范围中同时包含权威文件和非权威文件。",
                }
            )
    return conflicts


def predict_insufficient_evidence(
    *,
    included_documents: list[dict[str, Any]],
    selected_chunks: list[Chunk],
    conflicting_sources: list[dict[str, Any]],
    strict_knowledge: bool,
) -> bool:
    if not included_documents:
        return True
    if not any(document.get("content_sections") for document in included_documents):
        return True
    if strict_knowledge and not selected_chunks:
        return True
    if strict_knowledge and conflicting_sources and not any(document.get("is_authoritative") and document.get("is_current") for document in included_documents):
        return True
    return False


def render_assembled_context(
    *,
    query: str,
    mode: str,
    token_budget: dict[str, Any],
    attention_hints: list[dict],
    included_folders: list[dict],
    included_documents: list[dict],
    evidence_annotations: list[dict],
    filtered_content: list[dict],
    conflicting_sources: list[dict],
    insufficient_evidence: bool,
) -> str:
    lines = [
        "# Recollo 上下文包",
        f"用户问题：{query}",
        f"上下文组织模式：{mode}",
        f"证据不足预判：{insufficient_evidence}",
        f"Token 预算：{token_budget}",
        "",
        "## 注意力线索",
    ]
    for hint in attention_hints[:20]:
        lines.append(
            f"- {hint.get('target_type')} {hint.get('hint_id')}: score={hint.get('important_score')} "
            f"confidence={hint.get('confidence')} reason={hint.get('reason')}"
        )
    lines.append("")
    lines.append("## 纳入的文件夹范围")
    for folder in included_folders:
        lines.append(f"### 文件夹：{folder['folder_path']}")
        lines.append(folder.get("scope_text") or "")
    lines.append("")
    lines.append("## 纳入的文档")
    for document in included_documents:
        lines.append(f"### 文档：{document['file_name']} ({document['file_id']})")
        lines.append(f"路径：{document.get('folder_path') or document['file_name']}")
        lines.append(f"标题：{document.get('title') or ''}")
        for section in document.get("content_sections") or []:
            lines.append(f"\n[chunk:{section['chunk_id']} index:{section['chunk_index']} title:{section.get('title_path') or ''}]")
            lines.append(section.get("content") or "")
    lines.append("")
    lines.append("## 证据定位标注")
    for annotation in evidence_annotations:
        source = annotation.get("source_ref") or {}
        lines.append(
            f"- {annotation['file_name']} chunk {annotation['chunk_index']} "
            f"page={source.get('page')} line={source.get('line_start')} sheet={source.get('sheet')} "
            f"reason={annotation.get('reason')}"
        )
        lines.append(f"  摘录：{annotation.get('excerpt') or ''}")
    lines.append("")
    lines.append("## 被过滤的内容")
    for item in filtered_content[:80]:
        lines.append(f"- {item.get('content_type')} {item.get('id')}: {item.get('reason_code')} - {item.get('reason')}")
    lines.append("")
    lines.append("## 冲突来源")
    for conflict in conflicting_sources:
        lines.append(f"- {conflict}")
    return "\n".join(lines).strip()


def build_llm_context(
    *,
    query: str,
    mode: str,
    token_budget: dict[str, Any],
    included_folders: list[dict],
    included_documents: list[dict],
    evidence_annotations: list[dict],
    conflicting_sources: list[dict],
    insufficient_evidence: bool,
) -> tuple[str, dict[str, Any]]:
    target_tokens = max(int(token_budget["available_context_tokens"] * 0.86), 1024)
    attempts: list[tuple[int, str]] = []
    for level in range(4):
        text = render_llm_context(
            query=query,
            mode=mode,
            token_budget=token_budget,
            included_folders=included_folders,
            included_documents=included_documents,
            evidence_annotations=evidence_annotations,
            conflicting_sources=conflicting_sources,
            insufficient_evidence=insufficient_evidence,
            compression_level=level,
        )
        tokens = estimate_text_tokens(text)
        attempts.append((level, f"{tokens}/{target_tokens}"))
        if tokens <= target_tokens:
            return text, llm_context_summary(
                text=text,
                target_tokens=target_tokens,
                compression_level=level,
                included_folders=included_folders,
                included_documents=included_documents,
                evidence_annotations=evidence_annotations,
                attempts=attempts,
                emergency_trimmed=False,
            )

    text = trim_to_tokens(text, target_tokens)
    return text, llm_context_summary(
        text=text,
        target_tokens=target_tokens,
        compression_level=3,
        included_folders=included_folders,
        included_documents=included_documents,
        evidence_annotations=evidence_annotations,
        attempts=attempts,
        emergency_trimmed=True,
    )


def rebuild_llm_context_for_budget(context: ContextAssemblyResponse, *, target_tokens: int) -> tuple[str, dict[str, Any]]:
    attempts: list[tuple[int, str]] = []
    for level in range(4):
        text = render_llm_context(
            query=context.query,
            mode=context.assembly_mode,
            token_budget=context.token_budget,
            included_folders=context.included_folders,
            included_documents=context.included_documents,
            evidence_annotations=context.evidence_annotations,
            conflicting_sources=context.conflicting_sources,
            insufficient_evidence=context.insufficient_evidence,
            compression_level=level,
        )
        tokens = estimate_text_tokens(text)
        attempts.append((level, f"{tokens}/{target_tokens}"))
        if tokens <= target_tokens:
            return text, llm_context_summary(
                text=text,
                target_tokens=target_tokens,
                compression_level=level,
                included_folders=context.included_folders,
                included_documents=context.included_documents,
                evidence_annotations=context.evidence_annotations,
                attempts=attempts,
                emergency_trimmed=False,
            )
    text = trim_to_tokens(text, target_tokens)
    return text, llm_context_summary(
        text=text,
        target_tokens=target_tokens,
        compression_level=3,
        included_folders=context.included_folders,
        included_documents=context.included_documents,
        evidence_annotations=context.evidence_annotations,
        attempts=attempts,
        emergency_trimmed=True,
    )


def render_llm_context(
    *,
    query: str,
    mode: str,
    token_budget: dict[str, Any],
    included_folders: list[dict],
    included_documents: list[dict],
    evidence_annotations: list[dict],
    conflicting_sources: list[dict],
    insufficient_evidence: bool,
    compression_level: int,
) -> str:
    level_label = {
        0: "full_folder_space_with_document_sections",
        1: "trimmed_document_sections",
        2: "document_summaries_with_key_evidence",
        3: "folder_map_and_document_cards",
    }.get(compression_level, "folder_map_and_document_cards")
    lines = [
        "# Recollo 模型上下文",
        f"用户问题：{query}",
        f"上下文组织模式：{mode}",
        f"提示词上下文模式：{level_label}",
        f"模型上下文窗口：{token_budget.get('model_context_window') or token_budget.get('max_context_tokens')}",
        f"可用输入 token：{token_budget.get('available_context_tokens')}",
        f"证据不足预判：{insufficient_evidence}",
        "稳定来源编号：绑定证据时必须精确引用 [chunk:<chunk_id> ...] 标签中的 chunk_id。",
        "",
        "## 文件夹知识地图",
    ]
    folder_limit = [900, 420, 260, 140][min(compression_level, 3)]
    for folder in included_folders:
        lines.append(f"### 文件夹：{folder.get('folder_path')}")
        scope_text = trim_to_tokens(folder.get("scope_text") or "", folder_limit)
        lines.append(scope_text or "（无文件夹范围文本）")

    lines.append("")
    lines.append("## 文档卡片")
    preview_limit = [650, 420, 320, 160][min(compression_level, 3)]
    for document in included_documents:
        lines.append(f"### 文档：{document.get('file_name')} ({document.get('file_id')})")
        lines.append(f"路径：{document.get('folder_path') or document.get('file_name')}")
        lines.append(f"标题：{document.get('title') or ''}")
        lines.append(f"解析状态：{document.get('parse_status')} | 权威={document.get('is_authoritative')} | 当前版本={document.get('is_current')}")
        card = document.get("document_intelligence_card") if isinstance(document.get("document_intelligence_card"), dict) else None
        if card:
            version = card.get("version") if isinstance(card.get("version"), dict) else {}
            lines.append("文档理解卡：")
            lines.append(f"- 摘要：{trim_to_tokens(coerce_text(card.get('summary')), 1200)}")
            lines.append(f"- 类型：{card.get('document_type') or ''} | 置信度：{card.get('confidence')}")
            lines.append(f"- 关键词/主题：{format_card_value(card.get('topics'))}")
            lines.append(f"- 实体：{format_card_value(card.get('entities'))}")
            lines.append(f"- 时间信息：{format_card_value(card.get('time_range'))}")
            lines.append(
                f"- 版本：uploaded_at={version.get('file_uploaded_at')} | modified_at={version.get('file_modified_at')} | "
                f"card_updated_at={version.get('card_updated_at')}"
            )
            high_value = card.get("high_value_sections") if isinstance(card.get("high_value_sections"), list) else []
            if high_value:
                lines.append(f"- 高价值位置：{format_card_value(high_value[:8])}")
        lines.append(f"已纳入的稳定 chunk_ids：{', '.join(document.get('included_chunk_ids') or []) or '无'}")
        preview = trim_to_tokens(document.get("document_preview") or "", preview_limit)
        if preview:
            lines.append("摘要/预览：")
            lines.append(preview)
        if compression_level <= 1:
            section_limit = 1800 if compression_level == 0 else 700
            for section in document.get("content_sections") or []:
                lines.append(
                    f"\n[chunk:{section.get('chunk_id')} file_id:{document.get('file_id')} index:{section.get('chunk_index')} "
                    f"title:{section.get('title_path') or ''}]"
                )
                lines.append(trim_to_tokens(section.get("content") or "", section_limit))

    lines.append("")
    lines.append("## 关键证据锚点")
    excerpt_limit = [360, 260, 220, 120][min(compression_level, 3)]
    for annotation in evidence_annotations[:40]:
        source = annotation.get("source_ref") or {}
        lines.append(
            f"- file={annotation.get('file_name')} file_id={annotation.get('file_id')} "
            f"chunk_id={annotation.get('chunk_id')} index={annotation.get('chunk_index')} "
            f"page={source.get('page')} line={source.get('line_start')} reason={annotation.get('reason')}"
        )
        excerpt = trim_to_tokens(annotation.get("excerpt") or "", excerpt_limit)
        if excerpt:
            lines.append(f"  摘录：{excerpt}")

    if conflicting_sources:
        lines.append("")
        lines.append("## 来源冲突")
        for conflict in conflicting_sources[:10]:
            lines.append(f"- {conflict}")
    return "\n".join(lines).strip()


def llm_context_summary(
    *,
    text: str,
    target_tokens: int,
    compression_level: int,
    included_folders: list[dict],
    included_documents: list[dict],
    evidence_annotations: list[dict],
    attempts: list[tuple[int, str]],
    emergency_trimmed: bool,
) -> dict[str, Any]:
    return {
        "target_tokens": target_tokens,
        "estimated_tokens": estimate_text_tokens(text),
        "compression_level": compression_level,
        "compression_policy": "folder_map_then_document_cards_then_key_evidence_not_top_k_rag",
        "folder_count": len(included_folders),
        "document_count": len(included_documents),
        "document_card_count": sum(1 for document in included_documents if document.get("document_intelligence_card")),
        "card_first_context": True,
        "evidence_anchor_count": len(evidence_annotations),
        "attempts": [{"level": level, "tokens": tokens} for level, tokens in attempts],
        "emergency_trimmed": emergency_trimmed,
    }


def format_card_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value[:1000]
    try:
        import json

        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))[:1000]
    except Exception:
        return str(value)[:1000]


def coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def build_token_estimate(
    *,
    assembled_context: str,
    included_folders: list[dict],
    included_documents: list[dict],
    evidence_annotations: list[dict],
    filtered_content: list[dict],
) -> dict[str, Any]:
    folder_tokens = sum(int(folder.get("token_count_estimate") or 0) for folder in included_folders)
    document_tokens = sum(int(document.get("token_count_estimate") or 0) for document in included_documents)
    evidence_tokens = sum(int(annotation.get("token_count_estimate") or 0) for annotation in evidence_annotations)
    return {
        "assembled_context_tokens": estimate_text_tokens(assembled_context),
        "included_folder_tokens": folder_tokens,
        "included_document_tokens": document_tokens,
        "evidence_annotation_tokens": evidence_tokens,
        "filtered_item_count": len(filtered_content),
        "token_is_estimated": True,
    }


def record_context_token_usage(
    db: Session,
    *,
    user: User,
    settings: Settings,
    token_estimate: dict[str, Any],
    included_folders: list[dict],
    included_documents: list[dict],
    selected_chunks: list[Chunk],
    filtered_content: list[dict],
):
    config = get_active_model_config(db)
    provider = config.provider if config else "local_estimator"
    model = config.model_name if config else "token-estimator"
    return record_token_usage(
        db,
        task_id=None,
        user_id=user.id,
        provider=provider,
        model=model,
        mode="context_assembly",
        context_tokens=int(token_estimate["assembled_context_tokens"]),
        total_tokens=int(token_estimate["assembled_context_tokens"]),
        token_is_estimated=True,
        latency_ms=0,
        included_folder_ids=[folder["folder_id"] for folder in included_folders] or None,
        included_file_ids=[document["file_id"] for document in included_documents] or None,
        included_chunk_ids=[chunk.id for chunk in selected_chunks] or None,
        filtered_files=[item for item in filtered_content if item.get("content_type") == "file"] or None,
        filtered_chunks=[item for item in filtered_content if item.get("content_type") == "chunk"] or None,
        success=True,
    )


def update_trace_with_context(
    *,
    trace: RetrievalTrace | None,
    included_folders: list[dict],
    included_documents: list[dict],
    evidence_annotations: list[dict],
    source_markers: list[dict],
    filtered_content: list[dict],
    conflicting_sources: list[dict],
    insufficient_evidence: bool,
    token_budget: dict,
    usage_id: str,
    mode: str,
) -> None:
    if not trace:
        return
    trace.included_folders = included_folders
    trace.included_documents = included_documents
    trace.highlighted_chunks = evidence_annotations
    trace.source_markers = source_markers
    trace.filtered_files = [item for item in filtered_content if item.get("content_type") == "file"]
    trace.filtered_chunks = [item for item in filtered_content if item.get("content_type") == "chunk"]
    trace.conflicting_sources = conflicting_sources
    trace.insufficient_evidence = insufficient_evidence
    trace.assembly_mode = mode
    trace.context_budget = token_budget
    trace.token_usage_id = usage_id


def build_knowledge_scope(*, folders: list[dict], documents: list[dict], sources: list[dict], mode: str) -> dict[str, Any]:
    return {
        "assembly_mode": mode,
        "folder_count": len(folders),
        "document_count": len(documents),
        "source_count": len(sources),
        "folders": [{"folder_id": item["folder_id"], "folder_path": item["folder_path"]} for item in folders],
        "documents": [{"file_id": item["file_id"], "file_name": item["file_name"]} for item in documents],
    }


def aggregate_filter_reasons(filtered_content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts = Counter(item.get("reason_code") or "unknown" for item in filtered_content)
    return [{"reason_code": reason, "count": count} for reason, count in sorted(counts.items())]


def filter_item(
    content_type: str,
    item_id: str | None,
    reason_code: str,
    reason: str,
    *,
    file: File | None = None,
    hint: dict | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "content_type": content_type,
        "id": item_id,
        "reason_code": reason_code,
        "reason": reason,
    }
    if file:
        item.update({"file_id": file.id, "file_name": file.original_name, "folder_id": file.folder_node_id})
    if hint:
        item["hint_id"] = hint.get("hint_id")
    return item


def trim_to_tokens(text: str, max_tokens: int) -> str:
    if max_tokens <= 0:
        return ""
    if estimate_text_tokens(text) <= max_tokens:
        return text
    max_chars = min(len(text), max(max_tokens * 2, 1))
    snippet = text[:max_chars].rstrip()
    while snippet and estimate_text_tokens(snippet) > max_tokens:
        max_chars = max(int(max_chars * 0.72), 1)
        next_snippet = text[:max_chars].rstrip()
        if next_snippet == snippet:
            break
        snippet = next_snippet
    return f"{snippet}..."


def dedupe_sources(sources: list[dict]) -> list[dict]:
    result: list[dict] = []
    seen: set[tuple] = set()
    for source in sources:
        if not isinstance(source, dict):
            continue
        key = (source.get("file_id"), source.get("chunk_id"))
        if key in seen:
            continue
        seen.add(key)
        result.append(source)
    return result


def dedupe_markers(markers: list[dict]) -> list[dict]:
    result: list[dict] = []
    seen: set[str] = set()
    for marker in markers:
        marker_id = marker.get("id") if isinstance(marker, dict) else None
        if not marker_id or marker_id in seen:
            continue
        seen.add(marker_id)
        result.append(marker)
    return result


def dedupe_chunks(chunks: list[Chunk]) -> list[Chunk]:
    result: list[Chunk] = []
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.id in seen:
            continue
        seen.add(chunk.id)
        result.append(chunk)
    return result


def strip_folder_internal(folders: list[dict]) -> list[dict]:
    return [{key: value for key, value in folder.items() if key != "folder"} for folder in folders]


def document_summary(document: dict[str, Any]) -> dict[str, Any]:
    return {
        "file_id": document.get("file_id"),
        "file_name": document.get("file_name"),
        "folder_id": document.get("folder_id"),
        "folder_path": document.get("folder_path"),
        "token_count_estimate": document.get("token_count_estimate"),
        "included_chunk_count": len(document.get("included_chunk_ids") or []),
    }


def token_usage_summary(usage) -> dict[str, Any]:
    return {
        "id": usage.id,
        "provider": usage.provider,
        "model": usage.model,
        "mode": usage.mode,
        "total_tokens": usage.total_tokens,
        "context_tokens": usage.context_tokens,
        "token_is_estimated": usage.token_is_estimated,
        "latency_ms": usage.latency_ms,
        "success": usage.success,
    }


def write_context_snapshot(*, settings: Settings, assembly_id: str, assembled_context: str) -> str:
    directory = Path(settings.data_dir) / "context_assemblies"
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{assembly_id}.md"
    (directory / filename).write_text(assembled_context, encoding="utf-8")
    return f"context_assemblies/{filename}"


def iso_datetime(value) -> str | None:
    return value.isoformat() if value else None

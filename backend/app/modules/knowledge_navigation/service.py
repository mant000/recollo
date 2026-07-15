from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from sqlalchemy import and_
from sqlalchemy import or_
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.document_intelligence.models import DocumentIntelligenceCard
from app.modules.files.models import File
from app.modules.folder_scope.models import FolderNode
from app.modules.folder_scope.models import FolderScopeBlock
from app.modules.folder_scope.service import accessible_folder_ids
from app.modules.folder_scope.service import descendant_folder_ids
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMProviderError
from app.modules.parsing.chunking import estimate_tokens
from app.modules.parsing.chunking import normalize_text
from app.modules.parsing.models import Chunk
from app.modules.parsing.models import FileDocument
from app.modules.prompts.parsing import parse_model_object
from app.modules.prompts.service import get_active_prompt
from app.modules.prompts.service import render_prompt
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.service import estimate_cost
from app.modules.tokens.service import record_token_usage
from app.modules.users.models import User

from .models import RetrievalTrace
from .schemas import SearchRequest
from .schemas import SearchResponse

CJK_RE = re.compile(r"[\u3400-\u9fff]+")
WORD_RE = re.compile(r"[\w.-]+", re.UNICODE)
STOPWORDS = {
    "the",
    "and",
    "or",
    "for",
    "with",
    "about",
    "what",
    "where",
    "which",
    "who",
    "when",
    "how",
    "this",
    "that",
    "these",
    "those",
    "please",
    "tell",
    "show",
    "give",
}


class KnowledgeNavigationError(ValueError):
    pass


def run_knowledge_navigation(
    db: Session,
    *,
    request: SearchRequest,
    user: User,
    settings: Settings,
) -> SearchResponse:
    query = request.query.strip()
    if not query:
        raise KnowledgeNavigationError("Query is required.")

    normalized_query = normalize_text(query)
    query_understanding, query_usage = understand_query(db, query=query, settings=settings, user=user)
    visible_files = list_visible_files(db, user=user, filters=request.filters)
    visible_file_ids = {file.id for file in visible_files}
    visible_folders = list_visible_folders(db, user=user, filters=request.filters)
    visible_folder_ids = {folder.id for folder in visible_folders}

    cards = list_document_intelligence_cards(
        db,
        file_ids=visible_file_ids,
        enabled=request.use_document_intelligence,
    )
    card_by_file = {card.file_id: card for card in cards}
    card_anchor_chunk_ids = collect_card_anchor_chunk_ids(cards)

    folder_hints = score_folder_scopes(
        folders=visible_folders,
        query_understanding=query_understanding,
        enabled=request.use_folder_scope,
    )
    file_hints = score_documents(
        files=visible_files,
        cards=card_by_file,
        query_understanding=query_understanding,
    )
    chunk_hints = score_evidence_chunks(
        db,
        file_ids=visible_file_ids,
        card_anchor_chunk_ids=card_anchor_chunk_ids,
        query_understanding=query_understanding,
        settings=settings,
    )
    relationship_hints = build_relationship_hints(
        files=visible_files,
        cards=card_by_file,
        file_hints=file_hints,
        query_understanding=query_understanding,
    )

    initial_candidates = merge_candidates(
        folder_hints=folder_hints,
        file_hints=file_hints,
        chunk_hints=chunk_hints,
        relationship_hints=relationship_hints,
        limit=max(request.limit * 4, 40),
    )
    if not initial_candidates and visible_files:
        initial_candidates = build_broad_fallback_hints(visible_files=visible_files, visible_folders=visible_folders)

    rerank_result: dict[str, Any] | None = None
    rerank_usage: TokenUsage | None = None
    final_hints = initial_candidates
    unresolved_refs: list[dict[str, Any]] = []
    late_discovered: list[dict[str, Any]] = []
    if request.rerank:
        rerank_result, rerank_usage, final_hints, unresolved_refs, late_discovered = rerank_attention_hints(
            db,
            query=query,
            candidates=initial_candidates,
            visible_files=visible_files,
            visible_folders=visible_folders,
            settings=settings,
            user=user,
        )

    final_hints = sort_hints(final_hints)[: request.limit]
    final_hints = [strip_internal_hint_fields(hint) for hint in final_hints]
    source_markers = source_markers_for_hints(final_hints)
    insufficient_evidence = not any(float(hint.get("important_score") or 0) >= 0.35 for hint in final_hints)
    conflicting_sources = detect_conflicting_sources(final_hints)
    token_usage = usage_summary(rerank_usage or query_usage)
    trace = persist_trace(
        db,
        user=user,
        request=request,
        normalized_query=normalized_query,
        query_understanding=query_understanding,
        folder_hints=folder_hints,
        file_hints=file_hints,
        chunk_hints=chunk_hints,
        relationship_hints=relationship_hints,
        initial_candidates=initial_candidates,
        final_hints=final_hints,
        source_markers=source_markers,
        cards=cards,
        rerank_result=rerank_result,
        rerank_usage=rerank_usage,
        fallback_usage=query_usage,
        unresolved_refs=unresolved_refs,
        late_discovered=late_discovered,
        insufficient_evidence=insufficient_evidence,
        conflicting_sources=conflicting_sources,
    )
    db.flush()

    return SearchResponse(
        attention_hints=final_hints,
        source_markers=source_markers,
        results=[result_summary(hint) for hint in final_hints],
        retrieved_folders=[hint for hint in final_hints if hint.get("target_type") == "folder"],
        retrieved_files=[hint for hint in final_hints if hint.get("target_type") == "file"],
        trace_id=trace.id if request.include_trace else None,
        token_usage=token_usage,
        insufficient_evidence=insufficient_evidence,
        conflicting_sources=conflicting_sources,
    )


def understand_query(db: Session, *, query: str, settings: Settings, user: User) -> tuple[dict[str, Any], TokenUsage | None]:
    fallback = fallback_query_understanding(query)
    config = llm_service.get_active_model_config(db)
    if not config:
        fallback["llm_status"] = "not_configured"
        fallback["fallback_used"] = True
        return fallback, None

    prompt = get_active_prompt(db, prompt_type="question_understanding")
    prompt_text = render_prompt(
        prompt.content if prompt else "",
        {
            "query": query,
            "fallback_terms": json.dumps(fallback["search_terms"], ensure_ascii=False),
        },
    )
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）知识导航中的问题理解步骤。请遵循用户提示词，输出可解析的结构化对象；"
                "允许使用严格 JSON，也允许使用类似 { key:\"value\" } 的字段块。"
                "不要回答用户问题，不要决定最终选中文件，也不要机械分类。"
            ),
        },
        {"role": "user", "content": prompt_text},
    ]
    try:
        result = llm_service.call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=600,
        )
    except LLMProviderError as exc:
        usage = record_failed_navigation_call(
            db,
            user=user,
            config=config,
            messages=messages,
            mode="query_understanding",
            code=exc.code,
            message=exc.message,
        )
        fallback["llm_status"] = "failed"
        fallback["fallback_used"] = True
        fallback["error"] = {"code": exc.code, "message": exc.message}
        return fallback, usage
    except Exception as exc:
        usage = record_failed_navigation_call(
            db,
            user=user,
            config=config,
            messages=messages,
            mode="query_understanding",
            code="query_understanding_failed",
            message=str(exc),
        )
        fallback["llm_status"] = "failed"
        fallback["fallback_used"] = True
        fallback["error"] = {"code": "query_understanding_failed", "message": str(exc)}
        return fallback, usage

    cost = estimate_cost(
        price_config=config.price_config,
        prompt_tokens=result.prompt_tokens,
        context_tokens=0,
        completion_tokens=result.completion_tokens,
    )
    usage = record_token_usage(
        db,
        task_id=None,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode="query_understanding",
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
        token_is_estimated=result.token_is_estimated,
        latency_ms=result.latency_ms,
        estimated_cost=cost,
        success=True,
    )
    try:
        payload = parse_model_json(result.content)
    except Exception:
        fallback["llm_status"] = "invalid_output"
        fallback["fallback_used"] = True
        fallback["token_usage_id"] = usage.id
        return fallback, usage

    merged = {
        **fallback,
        **sanitize_query_understanding(payload),
        "llm_status": "succeeded",
        "fallback_used": False,
        "token_usage_id": usage.id,
    }
    merged["search_terms"] = unique_terms([*extract_model_terms(payload), *fallback["search_terms"]])[:40]
    return merged, usage


def fallback_query_understanding(query: str) -> dict[str, Any]:
    normalized = normalize_text(query)
    terms = query_terms(query)
    file_types = sorted({term.lstrip(".") for term in terms if term.lstrip(".") in {"pdf", "docx", "xlsx", "pptx", "md", "txt", "csv", "json", "yaml", "yml", "py", "ts", "tsx", "js"}})
    return {
        "raw_query": query,
        "normalized_query": normalized,
        "task_type": "ask",
        "entities": [],
        "time_range": None,
        "file_types": file_types,
        "path_hints": [term for term in terms if "/" in term or "\\" in term],
        "search_terms": terms,
        "confidence": 0.35,
        "llm_status": "fallback_only",
        "fallback_used": True,
    }


def query_terms(query: str) -> list[str]:
    normalized = normalize_text(query)
    terms: list[str] = []
    for item in WORD_RE.findall(normalized):
        clean = item.strip("._-")
        if len(clean) >= 2 and clean not in STOPWORDS:
            terms.append(clean)
    for cjk in CJK_RE.findall(query):
        terms.append(cjk)
        if len(cjk) > 2:
            terms.extend(cjk[index : index + 2] for index in range(0, len(cjk) - 1))
            terms.extend(cjk[index : index + 3] for index in range(0, max(len(cjk) - 2, 0)))
    if normalized and len(normalized) <= 80:
        terms.append(normalized)
    return unique_terms(terms)[:80]


def sanitize_query_understanding(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_type": coerce_text(payload.get("task_type") or payload.get("intent") or "ask")[:40],
        "semantic_summary": payload.get("semantic_summary") or payload.get("question_meaning"),
        "question_focus": payload.get("question_focus"),
        "entities": payload.get("entities") if isinstance(payload.get("entities"), list) else [],
        "concepts": payload.get("concepts") if isinstance(payload.get("concepts"), list) else [],
        "metrics": payload.get("metrics") if isinstance(payload.get("metrics"), list) else [],
        "constraints": payload.get("constraints") if isinstance(payload.get("constraints"), list) else [],
        "reasoning_type": payload.get("reasoning_type"),
        "time_range": payload.get("time_range") if isinstance(payload.get("time_range"), dict) else None,
        "file_types": payload.get("file_types") if isinstance(payload.get("file_types"), list) else [],
        "path_hints": payload.get("path_hints") if isinstance(payload.get("path_hints"), list) else [],
        "matched_keywords": payload.get("matched_keywords") if isinstance(payload.get("matched_keywords"), list) else [],
        "keywords": payload.get("keywords") if isinstance(payload.get("keywords"), list) else [],
        "output_goal": payload.get("output_goal") or payload.get("question_meaning"),
        "confidence": clamp_float(payload.get("confidence"), default=0.5),
    }


def extract_model_terms(payload: dict[str, Any]) -> list[str]:
    terms: list[str] = []
    for key in (
        "matched_keywords",
        "keywords",
        "search_terms",
        "concepts",
        "metrics",
        "constraints",
        "file_types",
        "path_hints",
    ):
        value = payload.get(key)
        if isinstance(value, list):
            terms.extend(coerce_text(item) for item in value)
        elif isinstance(value, str):
            terms.append(value)
    for key in ("semantic_summary", "question_meaning", "question_focus", "reasoning_type", "output_goal"):
        value = payload.get(key)
        if isinstance(value, str):
            terms.append(value)
    entities = payload.get("entities")
    if isinstance(entities, list):
        for item in entities:
            if isinstance(item, dict):
                terms.append(coerce_text(item.get("text") or item.get("name") or item.get("value")))
            else:
                terms.append(coerce_text(item))
    return query_terms(" ".join(term for term in terms if term))


def list_visible_files(db: Session, *, user: User, filters: dict) -> list[File]:
    clauses = [File.deleted_at.is_(None), File.file_status != "deleted"]
    if user.role != "admin":
        clauses.append(File.uploaded_by == user.id)
    extension = filters.get("extension") or filters.get("file_type")
    if extension:
        extensions = extension if isinstance(extension, list) else [extension]
        clauses.append(File.extension.in_([coerce_text(item).lower().lstrip(".") for item in extensions]))
    if filters.get("authoritative") is not None:
        clauses.append(File.is_authoritative.is_(bool(filters.get("authoritative"))))
    folder_id = filters.get("folder_id")
    if folder_id == "__root__":
        clauses.append(File.folder_node_id.is_(None))
    elif folder_id:
        folder = db.get(FolderNode, folder_id)
        if not folder:
            return []
        clauses.append(File.folder_node_id.in_(descendant_folder_ids(db, folder=folder, include_self=True)))
    return list(db.scalars(select(File).where(*clauses).order_by(File.uploaded_at.desc())).all())


def list_visible_folders(db: Session, *, user: User, filters: dict) -> list[FolderNode]:
    allowed = accessible_folder_ids(db, user=user)
    if not allowed:
        return []
    folder_id = filters.get("folder_id")
    if folder_id and folder_id != "__root__":
        folder = db.get(FolderNode, folder_id)
        if not folder or folder.id not in allowed:
            return []
        allowed = allowed.intersection(descendant_folder_ids(db, folder=folder, include_self=True))
    return list(db.scalars(select(FolderNode).where(FolderNode.id.in_(allowed)).order_by(FolderNode.display_path.asc())).all())


def list_document_intelligence_cards(db: Session, *, file_ids: set[str], enabled: bool) -> list[DocumentIntelligenceCard]:
    if not enabled or not file_ids:
        return []
    return list(
        db.scalars(
            select(DocumentIntelligenceCard)
            .where(DocumentIntelligenceCard.file_id.in_(file_ids), DocumentIntelligenceCard.status == "succeeded")
            .order_by(DocumentIntelligenceCard.confidence.desc().nullslast())
        ).all()
    )


def collect_card_anchor_chunk_ids(cards: Iterable[DocumentIntelligenceCard]) -> set[str]:
    ids: set[str] = set()
    for card in cards:
        for anchor in card.high_value_sections or []:
            if isinstance(anchor, dict) and isinstance(anchor.get("chunk_id"), str):
                ids.add(anchor["chunk_id"])
    return ids


def score_folder_scopes(
    *,
    folders: list[FolderNode],
    query_understanding: dict[str, Any],
    enabled: bool,
) -> list[dict[str, Any]]:
    if not enabled:
        return []
    terms = query_understanding.get("search_terms") or []
    hints: list[dict[str, Any]] = []
    for folder in folders:
        block = folder.scope_block
        if not block:
            continue
        score, reasons, signal_scores = score_text_fields(
            {
                "folder_name": folder.name,
                "folder_path": folder.display_path,
                "scope_text": block.scope_text,
            },
            terms=terms,
            weights={"folder_name": 0.36, "folder_path": 0.32, "scope_text": 0.22},
        )
        if block.authority_summary and block.authority_summary.get("authoritative_count"):
            score += 0.04
            reasons.append("该文件夹包含被标记为权威的文件。")
            signal_scores["authority_summary"] = 0.04
        if score <= 0:
            continue
        hints.append(
            {
                "hint_id": f"folder:{folder.id}",
                "target_type": "folder",
                "attention_target": {
                    "folder_id": folder.id,
                    "folder_path": folder.display_path,
                    "folder_scope_block_id": block.id,
                },
                "important_score": clamp_score(score),
                "confidence": confidence_from_score(score, base=0.45),
                "reason": "；".join(reasons) or "文件夹范围文本与问题存在弱相关。",
                "source_ref": None,
                "source_marker": folder_marker(folder, reason="文件夹范围注意力提示"),
                "signal_scores": signal_scores,
                "origin": "folder_scope_scoring",
                "_sort_time": iso_datetime(block.latest_modified_at or folder.latest_modified_at),
            }
        )
    return sort_hints(hints)


def score_documents(
    *,
    files: list[File],
    cards: dict[str, DocumentIntelligenceCard],
    query_understanding: dict[str, Any],
) -> list[dict[str, Any]]:
    terms = query_understanding.get("search_terms") or []
    hints: list[dict[str, Any]] = []
    for file in files:
        document = file.document
        card = cards.get(file.id)
        card_text = card_search_text(card)
        score, reasons, signal_scores = score_text_fields(
            {
                "file_name": file.original_name,
                "file_path": file.display_path,
                "source_path": file.source_path,
                "document_title": document.title if document else None,
                "document_preview": document.extracted_text_preview if document else None,
                "document_intelligence": card_text,
            },
            terms=terms,
            weights={
                "file_name": 0.34,
                "file_path": 0.28,
                "source_path": 0.14,
                "document_title": 0.25,
                "document_preview": 0.16,
                "document_intelligence": 0.22,
            },
        )
        requested_types = {coerce_text(item).lower().lstrip(".") for item in query_understanding.get("file_types") or []}
        if file.extension in requested_types:
            score += 0.18
            reasons.append(f"文件扩展名匹配问题中的文件类型要求：{file.extension}。")
            signal_scores["file_type"] = 0.18
        if file.is_authoritative:
            score += 0.08
            reasons.append("该文件被标记为权威来源。")
            signal_scores["authority"] = 0.08
        if not file.is_current:
            score -= 0.08
            reasons.append("该文件不是当前版本，降低优先级但仍保留。")
            signal_scores["outdated_version"] = -0.08
        if card and score > 0:
            signal_scores["document_intelligence_card"] = signal_scores.get("document_intelligence", 0)
        if score <= 0:
            continue
        hints.append(file_hint(file=file, score=score, reasons=reasons, signal_scores=signal_scores, origin="document_index_scoring"))
    return sort_hints(hints)


def score_evidence_chunks(
    db: Session,
    *,
    file_ids: set[str],
    card_anchor_chunk_ids: set[str],
    query_understanding: dict[str, Any],
    settings: Settings,
) -> list[dict[str, Any]]:
    if not file_ids:
        return []
    terms = query_understanding.get("search_terms") or []
    scan_limit = max(settings.navigation_max_scan_chunks, 1)
    base_clauses = [Chunk.file_id.in_(file_ids), Chunk.quality != "empty"]
    chunks = indexed_chunk_candidates(db, base_clauses=base_clauses, terms=terms, limit=scan_limit)
    hints: list[dict[str, Any]] = []
    for chunk in chunks:
        file = chunk.file
        score, reasons, signal_scores = score_text_fields(
            {
                "chunk_search_text": chunk.search_text,
                "title_path": chunk.title_path,
                "content": chunk.content,
                "source_location": location_text(chunk),
            },
            terms=terms,
            weights={"chunk_search_text": 0.34, "title_path": 0.28, "content": 0.26, "source_location": 0.08},
        )
        if chunk.id in card_anchor_chunk_ids:
            score += 0.12 if score > 0 else 0.04
            reasons.append("文档理解卡将该 chunk 标记为后台高价值注意力锚点。")
            signal_scores["document_intelligence_anchor"] = 0.12 if score > 0 else 0.04
        if score <= 0:
            continue
        hints.append(chunk_hint(file=file, chunk=chunk, score=score, reasons=reasons, signal_scores=signal_scores, origin="evidence_annotation_scoring"))
    return sort_hints(hints)


def indexed_chunk_candidates(db: Session, *, base_clauses: list[Any], terms: list[str], limit: int) -> list[Chunk]:
    searchable_terms = [term for term in terms if len(term) >= 2][:24]
    chunks: list[Chunk] = []
    if searchable_terms:
        like_clauses = []
        for term in searchable_terms:
            pattern = f"%{escape_like(term)}%"
            like_clauses.extend(
                [
                    Chunk.search_text.ilike(pattern, escape="\\"),
                    Chunk.title_path.ilike(pattern, escape="\\"),
                    Chunk.content.ilike(pattern, escape="\\"),
                ]
            )
        chunks = list(
            db.scalars(
                select(Chunk)
                .where(*base_clauses, or_(*like_clauses))
                .order_by(Chunk.created_at.desc())
                .limit(limit)
            ).all()
        )
    if len(chunks) >= limit:
        return chunks
    seen_ids = {chunk.id for chunk in chunks}
    refill_clauses = list(base_clauses)
    if seen_ids:
        refill_clauses.append(Chunk.id.notin_(seen_ids))
    chunks.extend(
        db.scalars(
            select(Chunk)
            .where(*refill_clauses)
            .order_by(Chunk.created_at.desc())
            .limit(limit - len(chunks))
        ).all()
    )
    return chunks


def build_relationship_hints(
    *,
    files: list[File],
    cards: dict[str, DocumentIntelligenceCard],
    file_hints: list[dict[str, Any]],
    query_understanding: dict[str, Any],
) -> list[dict[str, Any]]:
    hinted_file_ids = {hint["attention_target"].get("file_id") for hint in file_hints[:20]}
    by_folder: dict[str, list[File]] = defaultdict(list)
    for file in files:
        if file.folder_node_id:
            by_folder[file.folder_node_id].append(file)

    hints: list[dict[str, Any]] = []
    for file in files:
        card = cards.get(file.id)
        reasons: list[str] = []
        related: list[dict[str, Any]] = []
        if file.id in hinted_file_ids and file.folder_node_id and len(by_folder[file.folder_node_id]) > 1:
            related.append(
                {
                    "type": "same_folder",
                    "folder_id": file.folder_node_id,
                    "file_ids": [item.id for item in by_folder[file.folder_node_id] if item.id != file.id][:8],
                }
            )
            reasons.append("同一文件夹中的其他文件可能提供周边语义或比较范围。")
        if card and card.relationship_hints:
            related.append({"type": "document_intelligence_relationships", "hints": card.relationship_hints})
            reasons.append("文档理解卡包含与其他文件、实体或主题相关的关系线索。")
        if not related:
            continue
        hints.append(
            {
                "hint_id": f"relationship:{file.id}",
                "target_type": "relationship",
                "attention_target": {"file_id": file.id, "relationships": related},
                "important_score": 0.28,
                "confidence": 0.42,
                "reason": "；".join(reasons),
                "source_ref": source_ref_for_file(file),
                "source_marker": file_marker(file, reason="关系线索注意力提示"),
                "signal_scores": {"relationship_hint": 0.28},
                "origin": "relationship_hint",
            }
        )
    return hints


def rerank_attention_hints(
    db: Session,
    *,
    query: str,
    candidates: list[dict[str, Any]],
    visible_files: list[File],
    visible_folders: list[FolderNode],
    settings: Settings,
    user: User,
) -> tuple[dict[str, Any] | None, TokenUsage | None, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    config = llm_service.get_active_model_config(db)
    if not config or not candidates:
        return {"status": "skipped", "reason": "no_active_model_or_candidates"}, None, candidates, [], []

    rerank_limit = max(settings.navigation_rerank_candidate_limit, 1)
    rerank_candidates = [compact_hint_for_model(hint) for hint in sort_hints(candidates)[:rerank_limit]]
    prompt = get_active_prompt(db, prompt_type="knowledge_navigation")
    prompt_text = render_prompt(
        prompt.content if prompt else "",
        {
            "query": query,
            "hints": json.dumps(rerank_candidates, ensure_ascii=False),
        },
    )
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Recollo（拾卷）的知识导航步骤。请遵循用户提示词，输出可解析的结构化对象；"
                "允许使用严格 JSON，也允许使用类似 { attention:[...] } 的字段块。"
                "候选 hints 只是导航方向，不是最终证据，也不是上下文硬边界。"
                "不要生成最终答案，不要编造来源。"
            ),
        },
        {"role": "user", "content": prompt_text},
    ]
    try:
        result = llm_service.call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=max(settings.navigation_rerank_max_output_tokens, 1),
        )
    except LLMProviderError as exc:
        usage = record_failed_navigation_call(
            db,
            user=user,
            config=config,
            messages=messages,
            mode="navigation_rerank",
            code=exc.code,
            message=exc.message,
            included_hints=candidates,
        )
        return {"status": "failed", "error": {"code": exc.code, "message": exc.message}}, usage, candidates, [], []
    except Exception as exc:
        usage = record_failed_navigation_call(
            db,
            user=user,
            config=config,
            messages=messages,
            mode="navigation_rerank",
            code="navigation_rerank_failed",
            message=str(exc),
            included_hints=candidates,
        )
        return {"status": "failed", "error": {"code": "navigation_rerank_failed", "message": str(exc)}}, usage, candidates, [], []

    cost = estimate_cost(
        price_config=config.price_config,
        prompt_tokens=result.prompt_tokens,
        context_tokens=sum(estimate_tokens(json.dumps(item, ensure_ascii=False)) for item in rerank_candidates),
        completion_tokens=result.completion_tokens,
    )
    usage = record_token_usage(
        db,
        task_id=None,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode="navigation_rerank",
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
        token_is_estimated=result.token_is_estimated,
        latency_ms=result.latency_ms,
        estimated_cost=cost,
        included_folder_ids=ids_from_hints(candidates, "folder_id"),
        included_file_ids=ids_from_hints(candidates, "file_id"),
        included_chunk_ids=ids_from_hints(candidates, "chunk_id"),
        success=True,
    )
    try:
        payload = scrub_selected(parse_model_json(result.content))
    except Exception as exc:
        return {"status": "invalid_output", "message": str(exc), "token_usage_id": usage.id}, usage, candidates, [], []

    resolved_hints, unresolved, late_discovered = resolve_rerank_payload(
        db,
        payload=payload,
        candidates=candidates,
        visible_files=visible_files,
        visible_folders=visible_folders,
    )
    return {
        "status": "succeeded",
        "model": config.model_name,
        "token_usage_id": usage.id,
        "resolved_count": len(resolved_hints),
        "unresolved_references": unresolved,
        "late_discovered_hints": [hint.get("hint_id") for hint in late_discovered],
    }, usage, resolved_hints, unresolved, late_discovered


def resolve_rerank_payload(
    db: Session,
    *,
    payload: dict[str, Any],
    candidates: list[dict[str, Any]],
    visible_files: list[File],
    visible_folders: list[FolderNode],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    candidate_map = {hint["hint_id"]: hint for hint in candidates}
    alias_map = build_candidate_alias_map(candidates)
    file_map = {file.id: file for file in visible_files}
    folder_map = {folder.id: folder for folder in visible_folders}
    by_file_name: dict[str, list[File]] = defaultdict(list)
    for file in visible_files:
        by_file_name[normalize_text(file.original_name)].append(file)
        by_file_name[normalize_text(file.display_path)].append(file)

    raw_items = payload.get("attention") or payload.get("hints") or payload.get("reranked_hints") or payload.get("results") or []
    if isinstance(raw_items, dict):
        raw_items = list(raw_items.values())
    if not isinstance(raw_items, list):
        raw_items = []

    resolved: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    late_discovered: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        clean_item = scrub_selected(item)
        hint = resolve_rerank_item(
            db,
            item=clean_item,
            candidate_map=candidate_map,
            alias_map=alias_map,
            file_map=file_map,
            folder_map=folder_map,
            by_file_name=by_file_name,
        )
        if not hint:
            unresolved.append({"reference": clean_item, "reason": "unresolved_rerank_reference"})
            continue
        if hint["hint_id"] not in candidate_map:
            late_discovered.append(hint)
        hint = {**hint}
        hint["important_score"] = clamp_float(clean_item.get("important_score") or clean_item.get("score"), default=hint.get("important_score", 0.2))
        hint["confidence"] = clamp_float(clean_item.get("confidence"), default=hint.get("confidence", 0.45))
        if clean_item.get("reason"):
            hint["reason"] = coerce_text(clean_item.get("reason"))[:1200]
        if clean_item.get("role"):
            signal_scores = dict(hint.get("signal_scores") or {})
            signal_scores["model_role"] = 0.0
            hint["signal_scores"] = signal_scores
            hint["model_navigation_role"] = coerce_text(clean_item.get("role"))[:80]
        hint["origin"] = f"{hint.get('origin', 'candidate')}+navigation_rerank"
        if hint["hint_id"] in used_ids:
            continue
        resolved.append(hint)
        used_ids.add(hint["hint_id"])

    for hint in candidates:
        if hint["hint_id"] not in used_ids:
            resolved.append(hint)
            used_ids.add(hint["hint_id"])
    return sort_hints(resolved), unresolved, late_discovered


def resolve_rerank_item(
    db: Session,
    *,
    item: dict[str, Any],
    candidate_map: dict[str, dict[str, Any]],
    alias_map: dict[str, dict[str, Any]],
    file_map: dict[str, File],
    folder_map: dict[str, FolderNode],
    by_file_name: dict[str, list[File]],
) -> dict[str, Any] | None:
    target = item.get("target")
    if isinstance(target, dict):
        item = {**target, **item}
    elif isinstance(target, str):
        item = {**item, "reference_id": target, "name": target}

    for key in ("hint_id", "id", "target_id", "reference_id"):
        value = coerce_text(item.get(key))
        if value and value in candidate_map:
            return candidate_map[value]
        if value and value in alias_map:
            return alias_map[value]
    chunk_id = coerce_text(item.get("chunk_id"))
    if chunk_id:
        if f"chunk:{chunk_id}" in alias_map:
            return alias_map[f"chunk:{chunk_id}"]
        chunk = db.get(Chunk, chunk_id)
        if chunk and chunk.file_id in file_map:
            return chunk_hint(file=file_map[chunk.file_id], chunk=chunk, score=0.24, reasons=["模型重排引用了初始候选之外的真实 chunk。"], signal_scores={"late_discovered": 0.24}, origin="late_discovered_hint")
    file_id = coerce_text(item.get("file_id"))
    if file_id:
        if f"file:{file_id}" in alias_map:
            return alias_map[f"file:{file_id}"]
        file = file_map.get(file_id)
        if file:
            return file_hint(file=file, score=0.22, reasons=["模型重排引用了初始候选之外的真实文件。"], signal_scores={"late_discovered": 0.22}, origin="late_discovered_hint")
    folder_id = coerce_text(item.get("folder_id"))
    if folder_id:
        if f"folder:{folder_id}" in alias_map:
            return alias_map[f"folder:{folder_id}"]
        folder = folder_map.get(folder_id)
        if folder:
            return folder_late_hint(folder)
    file_document_id = coerce_text(item.get("file_document_id"))
    chunk_index = item.get("chunk_index")
    if file_document_id and isinstance(chunk_index, int):
        alias = f"file_document:{file_document_id}:chunk_index:{chunk_index}"
        if alias in alias_map:
            return alias_map[alias]
        chunk = db.scalar(select(Chunk).where(Chunk.file_document_id == file_document_id, Chunk.chunk_index == chunk_index))
        if chunk and chunk.file_id in file_map:
            return chunk_hint(file=file_map[chunk.file_id], chunk=chunk, score=0.24, reasons=["模型重排引用了真实 file_document/chunk_index 组合。"], signal_scores={"late_discovered": 0.24}, origin="late_discovered_hint")
    block_id = coerce_text(item.get("block_id") or (item.get("ui_anchor") or {}).get("block_id") if isinstance(item.get("ui_anchor"), dict) else "")
    if block_id and f"block:{block_id}" in alias_map:
        return alias_map[f"block:{block_id}"]
    file_name = normalize_text(coerce_text(item.get("file_name") or item.get("name") or item.get("path")))
    if file_name and len(by_file_name.get(file_name, [])) == 1:
        file = by_file_name[file_name][0]
        return file_hint(file=file, score=0.2, reasons=["模型重排引用了可唯一匹配的真实文件名或路径。"], signal_scores={"late_discovered_name": 0.2}, origin="late_discovered_hint")
    return None


def build_candidate_alias_map(candidates: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    alias_map: dict[str, dict[str, Any]] = {}
    for hint in candidates:
        target = hint.get("attention_target") or {}
        source = hint.get("source_ref") or {}
        aliases = {hint.get("hint_id"), target.get("file_id"), target.get("folder_id"), target.get("chunk_id"), source.get("file_id"), source.get("chunk_id")}
        for alias in aliases:
            if alias:
                alias_map[str(alias)] = hint
        if target.get("file_id"):
            alias_map[f"file:{target['file_id']}"] = hint
        if target.get("folder_id"):
            alias_map[f"folder:{target['folder_id']}"] = hint
        if target.get("chunk_id"):
            alias_map[f"chunk:{target['chunk_id']}"] = hint
        if source.get("file_document_id") and source.get("chunk_index") is not None:
            alias_map[f"file_document:{source['file_document_id']}:chunk_index:{source['chunk_index']}"] = hint
        ui_anchor = hint.get("ui_anchor") or (hint.get("source_marker") or {}).get("position")
        if isinstance(ui_anchor, dict) and ui_anchor.get("block_id"):
            alias_map[f"block:{ui_anchor['block_id']}"] = hint
    return alias_map


def merge_candidates(
    *,
    folder_hints: list[dict[str, Any]],
    file_hints: list[dict[str, Any]],
    chunk_hints: list[dict[str, Any]],
    relationship_hints: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    merged = [
        *sort_hints(folder_hints)[: max(8, limit // 5)],
        *sort_hints(file_hints)[: max(14, limit // 3)],
        *sort_hints(chunk_hints)[: max(20, limit // 2)],
        *sort_hints(relationship_hints)[:8],
    ]
    by_id: dict[str, dict[str, Any]] = {}
    for hint in merged:
        by_id[hint["hint_id"]] = hint
    return sort_hints(list(by_id.values()))[:limit]


def build_broad_fallback_hints(*, visible_files: list[File], visible_folders: list[FolderNode]) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = []
    for folder in visible_folders[:5]:
        hints.append(folder_late_hint(folder, score=0.06, reason="未发现直接问题信号；作为低置信度的宽范围文件夹上下文保留。"))
    for file in visible_files[:10]:
        hints.append(
            file_hint(
                file=file,
                score=0.05,
                reasons=["未发现直接问题信号；作为低置信度的宽范围文件上下文保留。"],
                signal_scores={"broad_recall": 0.05},
                origin="broad_recall_fallback",
            )
        )
    return hints


def file_hint(*, file: File, score: float, reasons: list[str], signal_scores: dict[str, float], origin: str) -> dict[str, Any]:
    return {
        "hint_id": f"file:{file.id}",
        "target_type": "file",
        "attention_target": {
            "file_id": file.id,
            "file_name": file.original_name,
            "folder_id": file.folder_node_id,
            "folder_path": file.folder_node.display_path if file.folder_node else None,
        },
        "important_score": clamp_score(score),
        "confidence": confidence_from_score(score, base=0.42),
        "reason": "；".join(reasons) or "文件元数据与问题存在弱相关。",
        "source_ref": source_ref_for_file(file),
        "source_marker": file_marker(file, reason="文件注意力提示"),
        "signal_scores": signal_scores,
        "origin": origin,
        "_sort_time": iso_datetime(file.modified_at or file.uploaded_at),
    }


def chunk_hint(*, file: File, chunk: Chunk, score: float, reasons: list[str], signal_scores: dict[str, float], origin: str) -> dict[str, Any]:
    return {
        "hint_id": f"chunk:{chunk.id}",
        "target_type": "chunk",
        "attention_target": {
            "file_id": file.id,
            "file_name": file.original_name,
            "folder_id": file.folder_node_id,
            "chunk_id": chunk.id,
            "chunk_index": chunk.chunk_index,
            "title_path": chunk.title_path,
            "excerpt": chunk.content[:500],
        },
        "important_score": clamp_score(score),
        "confidence": confidence_from_score(score, base=0.5),
        "reason": "；".join(reasons) or "chunk 正文与问题存在弱相关。",
        "source_ref": source_ref_for_chunk(file=file, chunk=chunk),
        "source_marker": chunk_marker(file=file, chunk=chunk, reason="chunk 注意力提示"),
        "signal_scores": signal_scores,
        "origin": origin,
        "ui_anchor": chunk.ui_anchor,
        "_sort_time": iso_datetime(file.modified_at or file.uploaded_at),
    }


def folder_late_hint(folder: FolderNode, *, score: float = 0.2, reason: str = "模型重排引用了初始候选之外的真实文件夹。") -> dict[str, Any]:
    block = folder.scope_block
    return {
        "hint_id": f"folder:{folder.id}",
        "target_type": "folder",
        "attention_target": {
            "folder_id": folder.id,
            "folder_path": folder.display_path,
            "folder_scope_block_id": block.id if block else None,
        },
        "important_score": clamp_score(score),
        "confidence": confidence_from_score(score, base=0.36),
        "reason": reason,
        "source_ref": None,
        "source_marker": folder_marker(folder, reason="文件夹注意力提示"),
        "signal_scores": {"late_discovered": score},
        "origin": "late_discovered_hint",
        "_sort_time": iso_datetime(folder.latest_modified_at),
    }


def score_text_fields(fields: dict[str, str | None], *, terms: list[str], weights: dict[str, float]) -> tuple[float, list[str], dict[str, float]]:
    score = 0.0
    reasons: list[str] = []
    signal_scores: dict[str, float] = {}
    for name, text in fields.items():
        if not text:
            continue
        field_score, matched = text_match_score(str(text), terms)
        if field_score <= 0:
            continue
        contribution = field_score * weights.get(name, 0.1)
        score += contribution
        signal_scores[name] = round(contribution, 4)
        reasons.append(f"{name} 命中 {', '.join(matched[:5])}。")
    return score, reasons, signal_scores


def text_match_score(text: str, terms: list[str]) -> tuple[float, list[str]]:
    normalized = normalize_text(text)
    if not normalized:
        return 0.0, []
    matched: list[str] = []
    score = 0.0
    for term in terms:
        clean = normalize_text(term)
        if len(clean) < 2:
            continue
        if clean == normalized:
            score += 1.0
            matched.append(term)
        elif clean in normalized:
            score += 0.55 if len(clean) >= 4 else 0.32
            matched.append(term)
        elif any(part and part in normalized for part in clean.split()):
            score += 0.16
            matched.append(term)
    return min(score, 1.0), unique_terms(matched)


def source_ref_for_file(file: File) -> dict[str, Any]:
    return {
        "file_id": file.id,
        "file_name": file.original_name,
        "folder_id": file.folder_node_id,
        "folder_path": file.folder_node.display_path if file.folder_node else None,
        "chunk_id": None,
        "source_type": file.source_type,
        "source_path": file.source_path,
        "page": None,
        "line_start": None,
        "line_end": None,
        "sheet": None,
        "slide": None,
        "excerpt": "",
        "modified_at": iso_datetime(file.modified_at or file.uploaded_at),
        "is_authoritative": file.is_authoritative,
        "ui_anchor": file.ui_anchor,
    }


def source_ref_for_chunk(*, file: File, chunk: Chunk) -> dict[str, Any]:
    return {
        "file_id": file.id,
        "file_name": file.original_name,
        "folder_id": file.folder_node_id,
        "folder_path": file.folder_node.display_path if file.folder_node else None,
        "file_document_id": chunk.file_document_id,
        "chunk_id": chunk.id,
        "chunk_index": chunk.chunk_index,
        "source_type": file.source_type,
        "source_path": file.source_path,
        "page": chunk.page_start,
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "line_start": chunk.line_start,
        "line_end": chunk.line_end,
        "sheet": chunk.sheet_name,
        "sheet_name": chunk.sheet_name,
        "row_start": chunk.row_start,
        "row_end": chunk.row_end,
        "column_start": chunk.column_start,
        "column_end": chunk.column_end,
        "slide": chunk.slide_no,
        "slide_no": chunk.slide_no,
        "char_start": chunk.char_start,
        "char_end": chunk.char_end,
        "excerpt": chunk.content[:500],
        "modified_at": iso_datetime(file.modified_at or file.uploaded_at),
        "is_authoritative": file.is_authoritative,
        "ui_anchor": chunk.ui_anchor,
    }


def folder_marker(folder: FolderNode, *, reason: str) -> dict[str, Any]:
    anchor = (folder.metadata_ or {}).get("ui_anchor") or {
        "kind": "folder",
        "folder_id": folder.id,
        "tree_node_id": f"folder-{folder.id}",
        "path": folder.display_path,
    }
    return {
        "id": f"marker-folder-{folder.id}",
        "marker_type": "folder",
        "folder_id": folder.id,
        "file_id": None,
        "chunk_id": None,
        "source_ref": None,
        "severity": "important",
        "position": anchor,
        "label": reason,
    }


def file_marker(file: File, *, reason: str) -> dict[str, Any]:
    return {
        "id": f"marker-file-{file.id}",
        "marker_type": "file",
        "folder_id": file.folder_node_id,
        "file_id": file.id,
        "chunk_id": None,
        "source_ref": source_ref_for_file(file),
        "severity": "important",
        "position": file.ui_anchor or {},
        "label": reason,
    }


def chunk_marker(*, file: File, chunk: Chunk, reason: str) -> dict[str, Any]:
    return {
        "id": f"marker-chunk-{chunk.id}",
        "marker_type": "chunk",
        "folder_id": file.folder_node_id,
        "file_id": file.id,
        "chunk_id": chunk.id,
        "source_ref": source_ref_for_chunk(file=file, chunk=chunk),
        "severity": "important",
        "position": chunk.ui_anchor or {},
        "label": reason,
    }


def persist_trace(
    db: Session,
    *,
    user: User,
    request: SearchRequest,
    normalized_query: str,
    query_understanding: dict[str, Any],
    folder_hints: list[dict[str, Any]],
    file_hints: list[dict[str, Any]],
    chunk_hints: list[dict[str, Any]],
    relationship_hints: list[dict[str, Any]],
    initial_candidates: list[dict[str, Any]],
    final_hints: list[dict[str, Any]],
    source_markers: list[dict[str, Any]],
    cards: list[DocumentIntelligenceCard],
    rerank_result: dict[str, Any] | None,
    rerank_usage: TokenUsage | None,
    fallback_usage: TokenUsage | None,
    unresolved_refs: list[dict[str, Any]],
    late_discovered: list[dict[str, Any]],
    insufficient_evidence: bool,
    conflicting_sources: list[dict[str, Any]],
) -> RetrievalTrace:
    trace = RetrievalTrace(
        user_id=user.id,
        query=request.query,
        normalized_query=normalized_query,
        mode="search",
        filters=request.filters,
        query_understanding=query_understanding,
        folder_scope_refs=[hint.get("attention_target") for hint in folder_hints],
        document_intelligence_refs=[
            {
                "card_id": card.id,
                "file_id": card.file_id,
                "status": card.status,
                "confidence": float(card.confidence) if card.confidence is not None else None,
                "high_value_section_count": len(card.high_value_sections or []),
                "policy": "document_intelligence_is_navigation_input_not_fact_source",
            }
            for card in cards
        ],
        attention_hints=final_hints,
        folder_scope_scores=strip_private_fields(folder_hints),
        document_index_scores=strip_private_fields(file_hints),
        evidence_annotations=strip_private_fields(chunk_hints),
        relationship_hints=strip_private_fields(relationship_hints),
        initial_candidates=strip_private_fields(initial_candidates),
        scoring_details={
            "policy": "attention_hints_are_navigation_prompts_not_context_boundaries",
            "low_score_does_not_mean_exclusion": True,
            "rule_scoring_is_foundation_and_fallback": True,
            "unresolved_rerank_references": unresolved_refs,
            "late_discovered_hint_ids": [hint.get("hint_id") for hint in late_discovered],
        },
        rerank_model=rerank_result.get("model") if isinstance(rerank_result, dict) else None,
        rerank_result=rerank_result,
        highlighted_chunks=[hint.get("attention_target") for hint in final_hints if hint.get("target_type") == "chunk"],
        source_markers=source_markers,
        conflicting_sources=conflicting_sources,
        insufficient_evidence=insufficient_evidence,
        allow_model_supplement=True,
        model_supplement_used=False,
        token_usage_id=(rerank_usage or fallback_usage).id if (rerank_usage or fallback_usage) else None,
    )
    db.add(trace)
    db.flush()
    return trace


def compact_hint_for_model(hint: dict[str, Any]) -> dict[str, Any]:
    target = hint.get("attention_target") or {}
    source = hint.get("source_ref") or {}
    return {
        "hint_id": hint.get("hint_id"),
        "target_type": hint.get("target_type"),
        "file_id": target.get("file_id") or source.get("file_id"),
        "folder_id": target.get("folder_id") or source.get("folder_id"),
        "chunk_id": target.get("chunk_id") or source.get("chunk_id"),
        "file_name": target.get("file_name") or source.get("file_name"),
        "folder_path": target.get("folder_path") or source.get("folder_path"),
        "title_path": target.get("title_path"),
        "excerpt": target.get("excerpt") or source.get("excerpt"),
        "important_score": hint.get("important_score"),
        "confidence": hint.get("confidence"),
        "reason": hint.get("reason"),
        "signal_scores": hint.get("signal_scores"),
    }


def source_markers_for_hints(hints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    seen: set[str] = set()
    for hint in hints:
        marker = hint.get("source_marker")
        if not marker or marker.get("id") in seen:
            continue
        markers.append(marker)
        seen.add(marker["id"])
    return markers


def detect_conflicting_sources(hints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_logical: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for hint in hints:
        source = hint.get("source_ref") or {}
        file_id = source.get("file_id")
        if not file_id:
            continue
        target = hint.get("attention_target") or {}
        logical = target.get("logical_file_id")
        if logical:
            by_logical[logical].append(hint)
    conflicts: list[dict[str, Any]] = []
    for logical_id, group in by_logical.items():
        file_ids = {hint.get("source_ref", {}).get("file_id") for hint in group}
        if len(file_ids) > 1:
            conflicts.append({"type": "multiple_versions", "logical_file_id": logical_id, "file_ids": sorted(file_ids)})
    return conflicts


def result_summary(hint: dict[str, Any]) -> dict[str, Any]:
    return {
        "hint_id": hint.get("hint_id"),
        "target_type": hint.get("target_type"),
        "attention_target": hint.get("attention_target"),
        "important_score": hint.get("important_score"),
        "confidence": hint.get("confidence"),
        "reason": hint.get("reason"),
        "source_ref": hint.get("source_ref"),
    }


def parse_model_json(content: str) -> dict[str, Any]:
    data = parse_model_object(content)
    if not isinstance(data, dict):
        raise KnowledgeNavigationError("Model output must be a JSON object.")
    return data


def record_failed_navigation_call(
    db: Session,
    *,
    user: User,
    config,
    messages: list[dict[str, str]],
    mode: str,
    code: str,
    message: str,
    included_hints: list[dict[str, Any]] | None = None,
) -> TokenUsage:
    prompt_tokens = sum(estimate_tokens(item.get("content", "")) for item in messages)
    return record_token_usage(
        db,
        task_id=None,
        user_id=user.id,
        provider=config.provider,
        model=config.model_name,
        mode=mode,
        prompt_tokens=prompt_tokens,
        completion_tokens=0,
        total_tokens=prompt_tokens,
        token_is_estimated=True,
        latency_ms=0,
        included_folder_ids=ids_from_hints(included_hints or [], "folder_id"),
        included_file_ids=ids_from_hints(included_hints or [], "file_id"),
        included_chunk_ids=ids_from_hints(included_hints or [], "chunk_id"),
        success=False,
        error_code=code,
        error_message=message,
    )


def ids_from_hints(hints: list[dict[str, Any]], key: str) -> list[str] | None:
    ids: list[str] = []
    for hint in hints:
        target = hint.get("attention_target") or {}
        source = hint.get("source_ref") or {}
        value = target.get(key) or source.get(key)
        if value and value not in ids:
            ids.append(value)
    return ids or None


def usage_summary(usage: TokenUsage | None) -> dict | None:
    if not usage:
        return None
    return {
        "id": usage.id,
        "provider": usage.provider,
        "model": usage.model,
        "mode": usage.mode,
        "total_tokens": usage.total_tokens,
        "token_is_estimated": usage.token_is_estimated,
        "latency_ms": usage.latency_ms,
        "success": usage.success,
        "error_code": usage.error_code,
    }


def sort_hints(hints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        hints,
        key=lambda hint: (
            float(hint.get("important_score") or 0),
            float(hint.get("confidence") or 0),
            coerce_text(hint.get("_sort_time")),
        ),
        reverse=True,
    )


def strip_internal_hint_fields(hint: dict[str, Any]) -> dict[str, Any]:
    clean = {key: value for key, value in hint.items() if not key.startswith("_")}
    return scrub_selected(clean)


def strip_private_fields(hints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [strip_internal_hint_fields(hint) for hint in hints]


def scrub_selected(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: scrub_selected(item) for key, item in value.items() if key not in {"selected", "is_selected"}}
    if isinstance(value, list):
        return [scrub_selected(item) for item in value]
    return value


def card_search_text(card: DocumentIntelligenceCard | None) -> str:
    if not card:
        return ""
    return "\n".join(
        [
            card.summary or "",
            card.document_type or "",
            json.dumps(card.topics or [], ensure_ascii=False),
            json.dumps(card.entities or [], ensure_ascii=False),
            json.dumps(card.time_range or {}, ensure_ascii=False),
            json.dumps(card.possible_questions or [], ensure_ascii=False),
            json.dumps(card.high_value_sections or [], ensure_ascii=False),
            json.dumps(card.relationship_hints or [], ensure_ascii=False),
        ]
    )


def location_text(chunk: Chunk) -> str:
    parts = [
        f"page {chunk.page_start}" if chunk.page_start else "",
        f"line {chunk.line_start}" if chunk.line_start else "",
        f"sheet {chunk.sheet_name}" if chunk.sheet_name else "",
        f"row {chunk.row_start}" if chunk.row_start else "",
        f"slide {chunk.slide_no}" if chunk.slide_no else "",
    ]
    return " ".join(part for part in parts if part)


def unique_terms(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        clean = coerce_text(item)
        if not clean:
            continue
        key = normalize_text(clean)
        if key and key not in seen:
            seen.add(key)
            result.append(clean)
    return result


def clamp_score(value: float) -> float:
    return round(min(max(float(value), 0.0), 1.0), 4)


def clamp_float(value: Any, *, default: float) -> float:
    try:
        return clamp_score(float(value))
    except (TypeError, ValueError):
        return clamp_score(default)


def confidence_from_score(score: float, *, base: float) -> float:
    return clamp_score(base + min(max(score, 0), 1) * 0.45)


def coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def iso_datetime(value) -> str | None:
    return value.isoformat() if value else None

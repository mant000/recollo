from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import as_completed
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.document_intelligence.models import DocumentIntelligenceCard
from app.modules.document_intelligence.models import FolderDocumentIntelligenceCard
from app.modules.document_intelligence import runtime as intelligence_runtime
from app.modules.files.models import File
from app.modules.folder_scope.models import FolderNode
from app.modules.folder_scope.models import FolderScopeBlock
from app.modules.folder_scope.service import user_can_access_folder
from app.modules.folder_scope.service import visible_files_for_folder_subtree
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMProviderError
from app.modules.llm.budget import build_prompt_budget
from app.modules.parsing.chunking import estimate_tokens
from app.modules.parsing.models import Chunk
from app.modules.parsing.models import FileDocument
from app.modules.context_assembly.service import format_card_value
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
Document Intelligence Card output contract:

Preferred output is plain Chinese Markdown. JSON is optional; if you use JSON,
put the whole card body in:
{
  "card_markdown": "# Document Intelligence Card\\n\\n## Summary\\n...\\n\\n## Key points\\n...\\n\\n## Ask value\\n..."
}

Useful sections: summary, key facts and metrics, entities, timeline, risks,
possible future questions, and suggested reading areas.
This stage only writes reusable document navigation memory. Do not create final
answer evidence bindings here.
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


def load_document_cards_for_files(db: Session, *, files: list[File]) -> dict[str, DocumentIntelligenceCard]:
    file_ids = [file.id for file in files]
    if not file_ids:
        return {}
    cards = db.scalars(
        select(DocumentIntelligenceCard)
        .where(DocumentIntelligenceCard.file_id.in_(file_ids), DocumentIntelligenceCard.status == "succeeded")
        .order_by(DocumentIntelligenceCard.confidence.desc().nullslast())
    ).all()
    return {card.file_id: card for card in cards}


def get_folder_document_intelligence_card(
    db: Session,
    *,
    folder_node_id: str,
    succeeded_only: bool = True,
) -> FolderDocumentIntelligenceCard | None:
    filters = [FolderDocumentIntelligenceCard.folder_node_id == folder_node_id]
    if succeeded_only:
        filters.append(FolderDocumentIntelligenceCard.status == "succeeded")
    return db.scalar(
        select(FolderDocumentIntelligenceCard)
        .where(*filters)
        .order_by(FolderDocumentIntelligenceCard.updated_at.desc())
        .limit(1)
    )


def refresh_folder_document_intelligence_cards_for_file(
    db: Session,
    *,
    file: File,
    user: User | None,
) -> list[FolderDocumentIntelligenceCard]:
    if not file.folder_node_id:
        return []
    actor = user or db.get(User, file.uploaded_by)
    if not actor:
        return []

    folder = db.get(FolderNode, file.folder_node_id)
    if not folder:
        return []

    current: FolderNode | None = folder
    bind = db.get_bind()
    if intelligence_runtime.database_requires_serial_task_execution(bind):
        while current:
            refresh_folder_document_intelligence_card(db, folder=current, user=actor)
            current = db.get(FolderNode, current.parent_id) if current.parent_id else None
        return []
    while current:
        intelligence_runtime.enqueue_folder_document_intelligence_refresh(
            folder_node_id=current.id,
            user_id=actor.id,
            bind=bind,
        )
        current = db.get(FolderNode, current.parent_id) if current.parent_id else None
    return []


def refresh_folder_document_intelligence_card(
    db: Session,
    *,
    folder: FolderNode,
    user: User,
) -> FolderDocumentIntelligenceCard | None:
    files = visible_files_for_folder_subtree(db, folder=folder, user=user)
    if not files:
        existing = get_folder_document_intelligence_card(db, folder_node_id=folder.id, succeeded_only=False)
        if not existing:
            return None
        artifact = build_folder_document_intelligence_artifact(folder=folder, files=[], cards={})
        existing.status = "skipped"
        existing.card_markdown = artifact["card_markdown"]
        existing.manifest = artifact["manifest"]
        existing.file_count = 0
        existing.source_file_ids = []
        existing.source_card_ids = []
        existing.version_hash = artifact["version_hash"]
        existing.error_message = "Folder has no visible files."
        db.flush()
        return existing

    cards = load_document_cards_for_files(db, files=files)
    artifact = build_folder_document_intelligence_artifact(folder=folder, files=files, cards=cards)
    card = get_folder_document_intelligence_card(db, folder_node_id=folder.id, succeeded_only=False)
    if not card:
        card = FolderDocumentIntelligenceCard(folder_node_id=folder.id, status="pending")
        db.add(card)
    card.folder_scope_block_id = get_folder_scope_block_id_for_folder(db, folder=folder)
    card.status = "succeeded"
    card.card_markdown = artifact["card_markdown"]
    card.manifest = artifact["manifest"]
    card.file_count = artifact["file_count"]
    card.source_file_ids = artifact["source_file_ids"]
    card.source_card_ids = artifact["source_card_ids"]
    card.version_hash = artifact["version_hash"]
    card.error_message = None
    db.flush()
    return card


def build_folder_document_intelligence_artifact(
    *,
    folder: FolderNode | None,
    files: list[File],
    cards: dict[str, DocumentIntelligenceCard],
) -> dict[str, Any]:
    ordered_files = sorted(
        files,
        key=lambda file: (
            coerce_text(file.display_path).lower(),
            coerce_text(file.original_name).lower(),
            file.id,
        ),
    )
    entries = [build_folder_document_intelligence_file_entry(file=file, card=cards.get(file.id)) for file in ordered_files]
    status_counts = Counter(entry["card_status"] or entry["file_status"] or "unknown" for entry in entries)
    manifest = {
        "folder_id": folder.id if folder else None,
        "folder_name": folder.name if folder else "workspace",
        "folder_path": folder.display_path if folder else "workspace",
        "file_count": len(entries),
        "card_count": sum(1 for entry in entries if entry["card_status"] == "succeeded"),
        "status_counts": dict(status_counts),
        "files": entries,
    }
    card_markdown = render_folder_document_intelligence_markdown(folder=folder, manifest=manifest)
    version_hash = hashlib.sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    source_file_ids = [entry["file_id"] for entry in entries]
    source_card_ids = [entry["card_id"] for entry in entries if entry.get("card_id")]
    return {
        "folder_id": manifest["folder_id"],
        "folder_name": manifest["folder_name"],
        "folder_path": manifest["folder_path"],
        "file_count": manifest["file_count"],
        "card_count": manifest["card_count"],
        "status_counts": manifest["status_counts"],
        "files": manifest["files"],
        "manifest": manifest,
        "card_markdown": card_markdown,
        "version_hash": version_hash,
        "source_file_ids": source_file_ids,
        "source_card_ids": source_card_ids,
    }


def render_folder_document_intelligence_markdown(*, folder: FolderNode | None, manifest: dict[str, Any]) -> str:
    lines = [
        "# 文件夹文档理解文件",
        "",
        "## 范围",
        f"- 文件夹：{manifest.get('folder_path') or 'workspace'}",
        f"- 文件数：{manifest.get('file_count') or 0}",
        f"- 已生成卡片数：{manifest.get('card_count') or 0}",
        f"- 状态分布：{json.dumps(manifest.get('status_counts') or {}, ensure_ascii=False)}",
    ]
    if folder and folder.scope_block:
        lines.append(f"- 目录说明：{folder.scope_block.scope_name}")
    lines.extend(["", "## 文件卡片"])
    files = manifest.get("files") if isinstance(manifest.get("files"), list) else []
    if not files:
        lines.append("- 当前范围内没有可用文件。")
        return "\n".join(lines).strip()

    for index, entry in enumerate(files, start=1):
        lines.append("")
        lines.append(f"### {index}. {entry.get('file_name') or entry.get('file_id')}")
        lines.append(f"- 文件ID：{entry.get('file_id') or ''}")
        lines.append(f"- 路径：{entry.get('display_path') or entry.get('folder_path') or ''}")
        lines.append(f"- 状态：{entry.get('card_status') or entry.get('file_status') or 'unknown'}")
        lines.append(f"- 摘要：{entry.get('summary') or ''}")
        if entry.get("document_type"):
            lines.append(f"- 类型：{entry.get('document_type')}")
        if entry.get("topics"):
            lines.append(f"- 主题：{format_card_value(entry.get('topics'))}")
        if entry.get("entities"):
            lines.append(f"- 实体：{format_card_value(entry.get('entities'))}")
        if entry.get("time_range"):
            lines.append(f"- 时间范围：{format_card_value(entry.get('time_range'))}")
        if entry.get("possible_questions"):
            lines.append(f"- 可继续追问：{format_card_value(entry.get('possible_questions'))}")
        if entry.get("relationship_hints"):
            lines.append(f"- 关系提示：{format_card_value(entry.get('relationship_hints'))}")
        if entry.get("authority_hint"):
            lines.append(f"- 可信度提示：{entry.get('authority_hint')}")
        if entry.get("confidence") is not None:
            lines.append(f"- 置信度：{entry.get('confidence')}")
    return "\n".join(lines).strip()


def build_folder_document_intelligence_file_entry(
    *,
    file: File,
    card: DocumentIntelligenceCard | None,
) -> dict[str, Any]:
    document = file.document
    return {
        "file_id": file.id,
        "file_name": file.original_name,
        "display_path": file.display_path,
        "folder_id": file.folder_node_id,
        "folder_path": file.folder_node.display_path if file.folder_node else None,
        "file_status": file.file_status,
        "parse_status": document.parse_status if document else None,
        "card_id": card.id if card else None,
        "card_status": card.status if card else None,
        "summary": coerce_text(card.summary)[:1800] if card and card.summary else None,
        "document_type": card.document_type if card else None,
        "topics": card.topics if card else None,
        "entities": card.entities if card else None,
        "time_range": card.time_range if card else None,
        "possible_questions": compact_entries(card.possible_questions, limit=8) if card and card.possible_questions else [],
        "relationship_hints": compact_entries(card.relationship_hints, limit=8) if card and isinstance(card.relationship_hints, list) else card.relationship_hints if card else None,
        "authority_hint": card.authority_hint if card else None,
        "confidence": float(card.confidence) if card and card.confidence is not None else None,
        "updated_at": card.updated_at.isoformat() if card and card.updated_at else None,
        "modified_at": (file.modified_at or file.uploaded_at).isoformat() if (file.modified_at or file.uploaded_at) else None,
    }


def compact_entries(value: Any, *, limit: int) -> list[Any]:
    if not isinstance(value, list):
        return []
    compacted: list[Any] = []
    for item in value[:limit]:
        if isinstance(item, (str, int, float, bool)) or item is None:
            compacted.append(item)
        elif isinstance(item, dict):
            compacted.append(
                {
                    key: item[key]
                    for key in ("label", "reason", "topic", "text", "name", "value", "claim")
                    if item.get(key) is not None
                }
            )
        else:
            compacted.append(coerce_text(item))
    return compacted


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


def call_document_intelligence_completion(
    *,
    config,
    messages: list[dict[str, str]],
    settings: Settings,
    max_tokens: int,
):
    return intelligence_runtime.run_with_document_intelligence_model_limit(
        config=config,
        settings=settings,
        call=lambda: llm_service.call_chat_completion(
            config=config,
            messages=messages,
            settings=settings,
            max_tokens=max_tokens,
        ),
    )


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
    refresh_folder_document_intelligence_cards_for_file(
        db,
        file=file,
        user=db.get(User, task.user_id) if task.user_id else None,
    )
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
    batch_specs: list[dict[str, Any]] = []
    for index, batch in enumerate(batches):
        batch_specs.append(
            {
                "batch_index": index + 1,
                "batch_count": len(batches),
                "batch": batch,
                "messages": build_document_intelligence_batch_messages(
                    file=file,
                    document=document,
                    document_payload=context["document_payload"],
                    batch=batch,
                    batch_index=index + 1,
                    batch_count=len(batches),
                ),
            }
        )

    batch_runs: list[dict[str, Any]] = []
    batch_failure: tuple[dict[str, Any], Exception] | None = None

    def execute_batch(spec: dict[str, Any]) -> dict[str, Any]:
        result = call_document_intelligence_completion(
            config=config,
            messages=spec["messages"],
            settings=settings,
            max_tokens=min(settings.document_intelligence_max_output_tokens, 1000),
        )
        return {
            "spec": spec,
            "result": result,
            "parsed": parse_document_intelligence_batch_result(result.content, batch_index=spec["batch_index"]),
        }

    batch_concurrency = max(1, min(len(batch_specs), intelligence_runtime.document_intelligence_concurrency_limit(config=config, settings=settings)))
    try:
        with ThreadPoolExecutor(max_workers=batch_concurrency, thread_name_prefix="recollo-di-batch") as executor:
            future_map = {executor.submit(execute_batch, spec): spec for spec in batch_specs}
            for future in as_completed(future_map):
                spec = future_map[future]
                try:
                    batch_runs.append(future.result())
                except LLMProviderError as exc:
                    batch_failure = (spec, exc)
                    break
                except Exception as exc:
                    batch_failure = (spec, exc)
                    break
    except Exception as exc:
        usage = record_failed_llm_call(
            db,
            task=task,
            config=config,
            messages=batch_specs[0]["messages"] if batch_specs else [],
            code="document_intelligence_failed",
            message=str(exc),
        )
        card.token_usage_id = usage.id
        card.model_config_id = config.id
        return mark_failed(db, task=task, card=card, file=file, code="document_intelligence_failed", message=str(exc))

    batch_results: list[dict[str, Any]] = []
    batch_usage_ids: list[str] = []
    for run in sorted(batch_runs, key=lambda item: item["parsed"]["batch_index"]):
        spec = run["spec"]
        result = run["result"]
        parsed = run["parsed"]
        usage = record_document_intelligence_usage(
            db,
            task=task,
            config=config,
            messages=spec["messages"],
            result=result,
            mode=DOCUMENT_INTELLIGENCE_BATCH_MODE,
            context_tokens=sum(int(item.get("token_count_estimate") or 0) for item in spec["batch"]),
            included_file_ids=[file.id],
            included_chunk_ids=unique_texts(item.get("_chunk_id") for item in spec["batch"]),
        )
        batch_usage_ids.append(usage.id)
        batch_results.append(parsed)

    if batch_failure:
        failed_spec, exc = batch_failure
        if isinstance(exc, LLMProviderError):
            code = exc.code
            message = exc.message
        else:
            code = "document_intelligence_failed"
            message = str(exc)
        usage = record_failed_llm_call(
            db,
            task=task,
            config=config,
            messages=failed_spec["messages"],
            code=code,
            message=message,
        )
        card.token_usage_id = usage.id
        card.model_config_id = config.id
        return mark_failed(db, task=task, card=card, file=file, code=code, message=message)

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
        reduce_result = call_document_intelligence_completion(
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
            "请输出纯 Markdown 批次阅读记录，或输出包含 batch_markdown 字段的 JSON。"
            "只保留后续生成文档理解卡有用的信息。"
        ),
        "output_contract": {
            "batch_markdown": "本批次的中文 Markdown 阅读记录，保留重要事实、指标、实体和判断依据。",
        },
    }
    return [
        {
            "role": "system",
            "content": (
                "你正在为后台文档理解卡生成分批阅读记录。请阅读提供的原文内容块，"
                "输出纯 Markdown，或输出包含 batch_markdown 的可解析对象。"
                "内容块已经按文档原始顺序排列，阅读和记录时必须保持该顺序。"
                "不要回答任何用户问题，只保留后续导航和问答有用的事实。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


def parse_document_intelligence_batch_result(content: str, *, batch_index: int) -> dict[str, Any]:
    try:
        payload = parse_model_json(content)
    except Exception:
        payload = {"batch_summary": content.strip()}
    return {
        "batch_index": batch_index,
        "batch_summary": extract_batch_markdown(payload),
        "keywords": ensure_list(first_payload_value(payload, "keywords", "关键词")),
        "entities": ensure_list(first_payload_value(payload, "entities", "实体", "对象", "人物")),
        "concepts": ensure_list(first_payload_value(payload, "concepts", "概念", "主题", "topics")),
        "facts": ensure_list(first_payload_value(payload, "facts", "关键事实", "事实", "重点事实")),
        "metrics": ensure_list(first_payload_value(payload, "metrics", "指标", "评分", "量化信息")),
        "events": ensure_list(first_payload_value(payload, "events", "事件", "关键事件")),
        "time_information": first_dict_value(payload, "time_information", "time_range", "时间信息", "时间范围"),
        "important_sections": ensure_list(payload.get("source_chunks") or payload.get("important_sections") or payload.get("high_value_sections")),
        "relationships": ensure_list(first_payload_value(payload, "relationships", "relationship_hints", "关联", "关系提示")),
        "possible_questions": ensure_list(first_payload_value(payload, "possible_questions", "可回答问题", "后续问题", "后续问答价值")),
        "uncertainties": ensure_list(first_payload_value(payload, "uncertainties", "limitations", "不确定性", "资料限制")),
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
    return {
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
            "card_markdown": "中文 Markdown 文档理解卡，保留摘要、关键事实、可追问问题和后续阅读指引。",
        },
    }


def build_document_intelligence_reduce_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "你正在把同一文件的分批阅读记录合并为一张可复用的后台文档理解卡。"
                "请输出纯 Markdown，或输出包含 card_markdown 的可解析对象。"
                "这张卡片用于后续导航和问答选文，不是给用户当前问题的最终回答。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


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
    candidate_chunks = list(chunks)
    filtered_chunks: list[dict[str, Any]] = []
    used_tokens = sum(chunk.token_count_estimate or estimate_tokens(chunk.content) for chunk in candidate_chunks)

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
    for key in (
        "card_markdown",
        "card_text",
        "markdown",
        "document_card",
        "document_intelligence_card",
        "文档理解卡",
        "理解卡",
        "卡片正文",
        "正文",
    ):
        value = render_markdown_value(payload.get(key)).strip()
        if value:
            return value
    structured = render_structured_document_card(payload)
    if structured:
        return structured
    for key in ("summary", "摘要", "概述", "总结", "主要内容", "内容"):
        value = render_markdown_value(payload.get(key)).strip()
        if value:
            return value
    return ""


def extract_batch_markdown(payload: dict[str, Any]) -> str:
    for key in ("batch_markdown", "batch_summary", "summary", "阅读笔记", "批次阅读笔记", "摘要", "正文", "内容"):
        value = render_markdown_value(payload.get(key)).strip()
        if value:
            return value
    return render_structured_document_card(payload, title="Batch Reading Notes")


def render_structured_document_card(payload: dict[str, Any], *, title: str = "Document Intelligence Card") -> str:
    sections: list[tuple[str, Any]] = []
    used_keys: set[str] = set()
    section_specs = [
        ("摘要", ("摘要", "summary", "overview", "document_summary", "主要内容", "内容摘要")),
        ("主题与关键词", ("关键词", "keywords", "主题", "topics", "概念", "concepts")),
        ("对象与实体", ("实体", "entities", "对象", "人物", "participants")),
        ("关键事实与指标", ("关键事实", "事实", "重点事实", "facts", "指标", "metrics", "评分", "scores", "量化信息")),
        ("时间信息", ("时间信息", "时间范围", "time_information", "time_range", "timeline")),
        ("风险与限制", ("风险", "risks", "限制", "limitations", "资料限制", "不确定性", "uncertainties")),
        ("后续问答价值", ("后续问答价值", "ask_value", "possible_questions", "可回答问题", "后续问题")),
        ("建议重点阅读位置", ("建议重点阅读位置", "重点阅读", "reading_guide", "important_sections", "high_value_sections")),
        ("关系提示", ("关系提示", "relationships", "relationship_hints", "关联")),
    ]
    for heading, keys in section_specs:
        value, key = first_payload_value_with_key(payload, *keys)
        rendered = render_markdown_value(value).strip()
        if rendered:
            sections.append((heading, rendered))
            if key:
                used_keys.add(key)

    ignored_keys = {
        "card_markdown",
        "card_text",
        "markdown",
        "document_card",
        "document_intelligence_card",
        "文档理解卡",
        "理解卡",
        "卡片正文",
        "正文",
        "内容",
        "source_chunks",
        "attention_anchors",
        "authority_hint",
        "confidence",
        "document_type",
    }
    for key, value in payload.items():
        if key in used_keys or key in ignored_keys:
            continue
        rendered = render_markdown_value(value).strip()
        if rendered:
            sections.append((key, rendered))

    if not sections:
        return ""
    lines = [f"# {title}"]
    for heading, rendered in sections:
        lines.extend(["", f"## {heading}", rendered])
    return "\n".join(lines).strip()


def render_markdown_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        lines: list[str] = []
        for item in value:
            rendered = render_markdown_value(item)
            if rendered:
                lines.append(f"- {rendered}")
        return "\n".join(lines).strip()
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            rendered = render_markdown_value(item)
            if rendered:
                lines.append(f"- {key}: {rendered}")
        return "\n".join(lines).strip()
    return coerce_text(value)


def first_payload_value(payload: dict[str, Any], *keys: str) -> Any:
    value, _ = first_payload_value_with_key(payload, *keys)
    return value


def first_payload_value_with_key(payload: dict[str, Any], *keys: str) -> tuple[Any, str]:
    for key in keys:
        if key in payload and payload.get(key) not in (None, "", [], {}):
            return payload.get(key), key
    return None, ""


def first_dict_value(payload: dict[str, Any], *keys: str) -> dict[str, Any]:
    value = first_payload_value(payload, *keys)
    return value if isinstance(value, dict) else {}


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
    refresh_folder_document_intelligence_cards_for_file(
        db,
        file=file,
        user=db.get(User, task.user_id) if task.user_id else None,
    )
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
    refresh_folder_document_intelligence_cards_for_file(
        db,
        file=file,
        user=db.get(User, task.user_id) if task.user_id else None,
    )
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


def get_folder_scope_block_id_for_folder(db: Session, *, folder: FolderNode) -> str | None:
    block = db.scalar(select(FolderScopeBlock).where(FolderScopeBlock.folder_node_id == folder.id))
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

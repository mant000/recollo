from __future__ import annotations

from collections import Counter
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.files.models import File
from app.modules.files.service import FileServiceError
from app.modules.files.service import delete_file
from app.modules.folder_scope.models import FolderNode
from app.modules.folder_scope.models import FolderScopeBlock
from app.modules.parsing.chunking import estimate_tokens
from app.modules.parsing.models import FileDocument
from app.modules.users.models import User


class FolderScopeError(ValueError):
    pass


def folder_anchor(folder: FolderNode) -> dict:
    return {
        "kind": "folder",
        "folder_id": folder.id,
        "tree_node_id": f"folder-{folder.id}",
        "path": folder.display_path,
    }


def file_anchor(file: File) -> dict:
    return {
        "kind": "file",
        "file_id": file.id,
        "folder_id": file.folder_node_id,
        "tree_node_id": f"file-{file.id}",
        "path": file.display_path,
    }


def normalize_path_parts(parts: list[str]) -> list[str]:
    normalized: list[str] = []
    for part in parts:
        clean = part.replace("\\", "/").strip().strip("/")
        if clean and clean not in {".", ".."}:
            normalized.append(clean[:500])
    return normalized


def uploaded_folder_parts(file: File) -> list[str]:
    relative_path = (file.metadata_ or {}).get("relative_path")
    if isinstance(relative_path, str) and "/" in relative_path:
        return relative_path.split("/")[:-1]
    return []


def ensure_folder_path(db: Session, *, data_source_id: str, parts: list[str]) -> FolderNode:
    normalized = normalize_path_parts(parts)
    if not normalized:
        raise FolderScopeError("Folder path cannot be empty.")

    parent: FolderNode | None = None
    path_parts: list[str] = []
    for index, name in enumerate(normalized):
        path_parts.append(name)
        path = "/".join(path_parts)
        folder = db.scalar(
            select(FolderNode).where(
                FolderNode.data_source_id == data_source_id,
                FolderNode.path == path,
            )
        )
        if not folder:
            folder = FolderNode(
                data_source_id=data_source_id,
                parent_id=parent.id if parent else None,
                path=path,
                display_path=path,
                name=name,
                depth=index,
                file_count=0,
                descendant_file_count=0,
                total_size_bytes=0,
                parse_status_summary={},
                index_status_summary={},
                metadata_={"source": "uploaded_relative_path"},
            )
            db.add(folder)
            db.flush()
        parent = folder

    if parent is None:
        raise FolderScopeError("Folder path cannot be empty.")
    return parent


def ensure_file_folder(db: Session, *, file: File) -> FolderNode | None:
    parts = uploaded_folder_parts(file)
    if not parts:
        file.folder_node_id = None
        file.display_path = file.original_name
        file.ui_anchor = file_anchor(file)
        db.flush()
        return None

    folder = ensure_folder_path(db, data_source_id=file.data_source_id, parts=parts)
    file.folder_node_id = folder.id
    file.display_path = f"{folder.display_path}/{file.original_name}"
    file.ui_anchor = file_anchor(file)
    db.flush()
    refresh_scope_for_ancestors(db, folder=folder)
    return folder


def ensure_folder_assignments_for_existing_files(db: Session, *, user: User) -> None:
    filters = [File.deleted_at.is_(None), File.file_status != "deleted", File.folder_node_id.is_(None)]
    if user.role != "admin":
        filters.append(File.uploaded_by == user.id)
    files = db.scalars(select(File).where(*filters)).all()
    for file in files:
        ensure_file_folder(db, file=file)
    if files:
        db.flush()


def user_can_access_folder(db: Session, *, folder: FolderNode, user: User) -> bool:
    if user.role == "admin":
        return True
    folder_ids = descendant_folder_ids(db, folder=folder, include_self=True)
    return bool(
        db.scalar(
            select(func.count())
            .select_from(File)
            .where(
                File.folder_node_id.in_(folder_ids),
                File.deleted_at.is_(None),
                File.file_status != "deleted",
                File.uploaded_by == user.id,
            )
        )
    )


def accessible_folder_ids(db: Session, *, user: User) -> set[str]:
    if user.role == "admin":
        return set(db.scalars(select(FolderNode.id)).all())

    direct_ids = set(
        db.scalars(
            select(File.folder_node_id).where(
                File.folder_node_id.is_not(None),
                File.deleted_at.is_(None),
                File.file_status != "deleted",
                File.uploaded_by == user.id,
            )
        ).all()
    )
    direct_ids.discard(None)
    if not direct_ids:
        return set()

    folders = {folder.id: folder for folder in db.scalars(select(FolderNode)).all()}
    allowed = set(direct_ids)
    stack = list(direct_ids)
    while stack:
        folder_id = stack.pop()
        folder = folders.get(folder_id)
        if folder and folder.parent_id and folder.parent_id not in allowed:
            allowed.add(folder.parent_id)
            stack.append(folder.parent_id)
    return allowed


def list_accessible_tree(db: Session, *, user: User) -> tuple[list[FolderNode], list[str]]:
    allowed_ids = accessible_folder_ids(db, user=user)
    if not allowed_ids:
        return [], []
    folders = db.scalars(
        select(FolderNode)
        .where(FolderNode.id.in_(allowed_ids))
        .order_by(FolderNode.depth.asc(), FolderNode.display_path.asc())
    ).all()
    roots = [folder.id for folder in folders if not folder.parent_id or folder.parent_id not in allowed_ids]
    return list(folders), roots


def direct_files_for_folder(db: Session, *, folder: FolderNode, user: User) -> list[File]:
    filters = [
        File.folder_node_id == folder.id,
        File.deleted_at.is_(None),
        File.file_status != "deleted",
    ]
    if user.role != "admin":
        filters.append(File.uploaded_by == user.id)
    return list(db.scalars(select(File).where(*filters).order_by(File.uploaded_at.desc())).all())


def visible_files_for_folder_subtree(db: Session, *, folder: FolderNode, user: User) -> list[File]:
    folder_ids = descendant_folder_ids(db, folder=folder, include_self=True)
    filters = [
        File.folder_node_id.in_(folder_ids),
        File.deleted_at.is_(None),
        File.file_status != "deleted",
    ]
    if user.role != "admin":
        filters.append(File.uploaded_by == user.id)
    return list(db.scalars(select(File).where(*filters).order_by(File.uploaded_at.desc())).all())


def direct_children_for_folder(db: Session, *, folder: FolderNode, user: User) -> list[FolderNode]:
    children = list(
        db.scalars(
            select(FolderNode)
            .where(FolderNode.parent_id == folder.id)
            .order_by(FolderNode.name.asc())
        ).all()
    )
    if user.role == "admin":
        return children
    allowed = accessible_folder_ids(db, user=user)
    return [child for child in children if child.id in allowed]


def descendant_folder_ids(db: Session, *, folder: FolderNode, include_self: bool = True) -> list[str]:
    folders = db.scalars(select(FolderNode)).all()
    children_by_parent: dict[str | None, list[FolderNode]] = {}
    for node in folders:
        children_by_parent.setdefault(node.parent_id, []).append(node)

    ids: list[str] = [folder.id] if include_self else []
    stack = list(children_by_parent.get(folder.id, []))
    while stack:
        current = stack.pop()
        ids.append(current.id)
        stack.extend(children_by_parent.get(current.id, []))
    return ids


def prune_empty_folders(db: Session, *, candidate_ids: list[str]) -> int:
    deleted_count = 0
    folders = db.scalars(select(FolderNode).where(FolderNode.id.in_(candidate_ids or [""]))).all()
    for folder in sorted(folders, key=lambda item: item.depth, reverse=True):
        direct_file_count = db.scalar(
            select(func.count())
            .select_from(File)
            .where(
                File.folder_node_id == folder.id,
                File.deleted_at.is_(None),
                File.file_status != "deleted",
            )
        )
        child_count = db.scalar(select(func.count()).select_from(FolderNode).where(FolderNode.parent_id == folder.id))
        if int(direct_file_count or 0) == 0 and int(child_count or 0) == 0:
            db.delete(folder)
            db.flush()
            deleted_count += 1
    db.flush()
    return deleted_count


def delete_folder_contents(
    db: Session,
    *,
    folder: FolderNode,
    user: User,
    settings: Settings,
) -> dict[str, int]:
    folder_ids = descendant_folder_ids(db, folder=folder, include_self=True)
    files = visible_files_for_folder_subtree(db, folder=folder, user=user)
    deleted_files = 0
    for file in files:
        try:
            delete_file(db, file=file, settings=settings)
            deleted_files += 1
        except FileServiceError:
            raise
    deleted_folders = prune_empty_folders(db, candidate_ids=folder_ids)
    return {"deleted_files": deleted_files, "deleted_folders": deleted_folders}


def subtree_files(db: Session, *, folder: FolderNode) -> list[File]:
    folder_ids = descendant_folder_ids(db, folder=folder, include_self=True)
    return list(
        db.scalars(
            select(File)
            .where(
                File.folder_node_id.in_(folder_ids),
                File.deleted_at.is_(None),
                File.file_status != "deleted",
            )
            .order_by(File.uploaded_at.desc())
        ).all()
    )


def refresh_scope_for_ancestors(db: Session, *, folder: FolderNode) -> None:
    current: FolderNode | None = folder
    while current:
        refresh_folder_scope(db, folder=current)
        current = db.get(FolderNode, current.parent_id) if current.parent_id else None


def refresh_folder_scope(db: Session, *, folder: FolderNode, recursive: bool = False) -> FolderScopeBlock:
    if recursive:
        for child in db.scalars(select(FolderNode).where(FolderNode.parent_id == folder.id)).all():
            refresh_folder_scope(db, folder=child, recursive=True)

    direct_files = list(
        db.scalars(
            select(File)
            .where(
                File.folder_node_id == folder.id,
                File.deleted_at.is_(None),
                File.file_status != "deleted",
            )
            .order_by(File.original_name.asc())
        ).all()
    )
    child_folders = list(
        db.scalars(select(FolderNode).where(FolderNode.parent_id == folder.id).order_by(FolderNode.name.asc())).all()
    )
    all_files = subtree_files(db, folder=folder)

    type_summary = Counter((file.extension or "no_extension") for file in all_files)
    parse_summary = Counter(file.convert_status for file in all_files)
    file_status_summary = Counter(file.file_status for file in all_files)
    index_summary = Counter(file.index_status for file in all_files)
    total_size = sum(file.size_bytes for file in all_files)
    latest = max((file.modified_at or file.uploaded_at for file in all_files), default=None)
    authoritative_count = sum(1 for file in all_files if file.is_authoritative)
    current_count = sum(1 for file in all_files if file.is_current)

    timeline = [
        {
            "file_id": file.id,
            "name": file.original_name,
            "uploaded_at": file.uploaded_at.isoformat() if file.uploaded_at else None,
            "modified_at": file.modified_at.isoformat() if file.modified_at else None,
            "status": file.file_status,
        }
        for file in all_files[:20]
    ]

    doc_by_file = {
        document.file_id: document
        for document in db.scalars(
            select(FileDocument).where(FileDocument.file_id.in_([file.id for file in all_files] or [""]))
        ).all()
    }
    scope_text = build_scope_text(
        folder=folder,
        children=child_folders,
        files=direct_files,
        documents=doc_by_file,
        type_summary=dict(type_summary),
        status_summary=dict(file_status_summary),
    )
    source_anchor = folder_anchor(folder)

    block = db.scalar(select(FolderScopeBlock).where(FolderScopeBlock.folder_node_id == folder.id))
    if not block:
        block = FolderScopeBlock(
            folder_node_id=folder.id,
            data_source_id=folder.data_source_id,
            scope_path=folder.path,
            scope_name=folder.name,
            scope_text="",
            token_count_estimate=0,
        )
        db.add(block)

    block.data_source_id = folder.data_source_id
    block.scope_path = folder.path
    block.scope_name = folder.name
    block.direct_file_ids = [file.id for file in direct_files]
    block.child_folder_ids = [child.id for child in child_folders]
    block.file_type_summary = dict(type_summary)
    block.timeline_summary = {"latest": timeline, "file_count": len(all_files)}
    block.latest_modified_at = latest
    block.authority_summary = {
        "authoritative_count": authoritative_count,
        "current_count": current_count,
        "outdated_count": max(len(all_files) - current_count, 0),
    }
    block.parse_index_summary = {
        "file_status": dict(file_status_summary),
        "parse_status": dict(parse_summary),
        "index_status": dict(index_summary),
    }
    block.scope_text = scope_text
    block.source_anchor = source_anchor
    block.token_count_estimate = estimate_tokens(scope_text)
    block.metadata_ = {"policy": "folder_scope_navigation_not_vector"}

    folder.file_count = len(direct_files)
    folder.descendant_file_count = len(all_files)
    folder.total_size_bytes = total_size
    folder.latest_modified_at = latest
    folder.parse_status_summary = dict(parse_summary)
    folder.index_status_summary = dict(index_summary)
    folder.metadata_ = {
        **(folder.metadata_ or {}),
        "ui_anchor": source_anchor,
        "scope_policy": "folder_scope_block_not_document_chunk",
    }
    db.flush()
    return block


def build_scope_text(
    *,
    folder: FolderNode,
    children: list[FolderNode],
    files: list[File],
    documents: dict[str, FileDocument],
    type_summary: dict,
    status_summary: dict,
) -> str:
    lines = [
        f"Folder: {folder.display_path}",
        f"Children: {', '.join(child.name for child in children) or 'none'}",
        f"File types: {type_summary}",
        f"File statuses: {status_summary}",
        "Files:",
    ]
    for file in files:
        document = documents.get(file.id)
        title = document.title if document and document.title else ""
        preview = document.extracted_text_preview if document and document.extracted_text_preview else ""
        lines.append(f"- {file.original_name} ({file.extension or 'no extension'}, {file.file_status}) {title} {preview}")
    return "\n".join(lines).strip()

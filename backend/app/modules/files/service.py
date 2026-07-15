from datetime import datetime
from datetime import timezone
from hashlib import sha256
from pathlib import Path
from shutil import move
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import Select
from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import or_
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.files.models import DataSource
from app.modules.files.models import File
from app.modules.parsing.models import FileDocument
from app.modules.system.storage import ensure_storage_dirs
from app.modules.system.storage import get_originals_dir
from app.modules.system.storage import get_temp_dir
from app.modules.system.storage import resolve_storage_key
from app.modules.users.models import User

CHUNK_SIZE = 1024 * 1024
HOSTED_UPLOAD_SOURCE_NAME = "Hosted Uploads"
ROOT_FOLDER_FILTER = "__root__"
VISIBLE_FILE_STATUSES = {"stored", "failed"}


class FileServiceError(ValueError):
    pass


def sanitize_filename(filename: str | None) -> str:
    name = Path(filename or "").name.strip()
    if not name or name in {".", ".."}:
        raise FileServiceError("File name is required.")
    if len(name) > 500:
        raise FileServiceError("File name is too long.")
    return name


def sanitize_relative_path(path: str | None) -> str | None:
    if not path:
        return None
    clean = path.replace("\\", "/").strip().strip("/")
    parts = [part.strip() for part in clean.split("/") if part.strip()]
    if not parts:
        return None
    if any(part in {".", ".."} for part in parts):
        raise FileServiceError("Relative path contains unsafe segments.")
    if len(parts) > 20:
        raise FileServiceError("Relative path is too deep.")
    safe_parts = [Path(part).name[:500] for part in parts]
    return "/".join(part for part in safe_parts if part)


def get_extension(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    if len(suffix) > 30:
        raise FileServiceError("File extension is too long.")
    return suffix


def max_file_size_bytes(settings: Settings) -> int:
    return settings.max_file_size_mb * 1024 * 1024


def total_storage_limit_bytes(settings: Settings) -> int:
    return settings.total_storage_limit_gb * 1024 * 1024 * 1024


def get_hosted_upload_source(db: Session, *, user: User, settings: Settings) -> DataSource:
    source = db.scalar(
        select(DataSource).where(
            DataSource.source_type == "hosted_upload",
            DataSource.status == "active",
        )
    )
    if source:
        return source

    source = DataSource(
        name=HOSTED_UPLOAD_SOURCE_NAME,
        source_type="hosted_upload",
        root_path=str(get_originals_dir(settings)),
        display_path="Hosted uploads",
        status="active",
        allowed_extensions=None,
        created_by=user.id,
    )
    db.add(source)
    db.flush()
    return source


def current_storage_bytes(db: Session) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(File.size_bytes), 0)).where(
            File.deleted_at.is_(None),
            File.file_status != "deleted",
        )
    )
    return int(total or 0)


def can_access_file(user: User, file: File) -> bool:
    return user.role == "admin" or file.uploaded_by == user.id


def get_file_for_user(db: Session, *, file_id: str, user: User, include_deleted: bool = False) -> File | None:
    file = db.get(File, file_id)
    if not file:
        return None
    if not include_deleted and (file.deleted_at is not None or file.file_status == "deleted"):
        return None
    if not can_access_file(user, file):
        return None
    return file


def list_files(
    db: Session,
    *,
    user: User,
    page: int = 1,
    page_size: int = 20,
    q: str | None = None,
    status: str | None = None,
    extension: str | None = None,
    folder_id: str | None = None,
    sort: str | None = None,
) -> tuple[list[File], int]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    filters = [File.deleted_at.is_(None), File.file_status != "deleted"]
    if user.role != "admin":
        filters.append(File.uploaded_by == user.id)
    if q:
        term = f"%{q.strip()}%"
        filters.append(or_(File.original_name.ilike(term), File.display_path.ilike(term)))
    if status:
        filters.append(File.file_status == status)
    if extension:
        filters.append(File.extension == extension.lower().lstrip("."))
    if folder_id == ROOT_FOLDER_FILTER:
        filters.append(File.folder_node_id.is_(None))
    elif folder_id:
        from app.modules.folder_scope.models import FolderNode
        from app.modules.folder_scope.service import descendant_folder_ids

        folder = db.get(FolderNode, folder_id)
        if not folder:
            return [], 0
        filters.append(File.folder_node_id.in_(descendant_folder_ids(db, folder=folder, include_self=True)))

    query: Select[tuple[File]] = select(File).where(*filters)
    count_query = select(func.count()).select_from(File).where(*filters)
    if sort == "name":
        query = query.order_by(File.original_name.asc())
    elif sort == "size":
        query = query.order_by(File.size_bytes.desc())
    else:
        query = query.order_by(File.uploaded_at.desc())

    total = db.scalar(count_query)
    items = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
    return list(items), int(total or 0)


def write_upload_to_temp(upload: UploadFile, *, settings: Settings) -> tuple[Path, int, str]:
    ensure_storage_dirs(settings)
    temp_path = get_temp_dir(settings) / f"{uuid4()}.upload"
    digest = sha256()
    size = 0
    try:
        with temp_path.open("wb") as target:
            while True:
                chunk = upload.file.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                digest.update(chunk)
                target.write(chunk)
                if size > max_file_size_bytes(settings):
                    raise FileServiceError(f"File exceeds max size of {settings.max_file_size_mb} MB.")
        if size == 0:
            raise FileServiceError("Empty files are not allowed.")
        return temp_path, size, digest.hexdigest()
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise


def storage_key_for(file_id: str, extension: str, *, now: datetime) -> str:
    suffix = f".{extension}" if extension else ""
    return f"originals/{now:%Y}/{now:%m}/{file_id}/1/original{suffix}"


def create_files_from_uploads(
    db: Session,
    *,
    uploads: list[UploadFile],
    user: User,
    settings: Settings,
    relative_paths: list[str] | None = None,
) -> list[File]:
    if not uploads:
        raise FileServiceError("At least one file is required.")
    if len(uploads) > settings.max_upload_count:
        raise FileServiceError(f"At most {settings.max_upload_count} files can be uploaded at once.")
    if relative_paths is not None and len(relative_paths) not in {0, len(uploads)}:
        raise FileServiceError("Relative path count must match uploaded file count.")

    source = get_hosted_upload_source(db, user=user, settings=settings)
    usage = current_storage_bytes(db)
    created_files: list[File] = []
    created_paths: list[Path] = []
    temp_paths: list[Path] = []
    now = datetime.now(timezone.utc)

    try:
        for index, upload in enumerate(uploads):
            relative_path = sanitize_relative_path(relative_paths[index] if relative_paths else None)
            original_name = sanitize_filename(relative_path or upload.filename)
            extension = get_extension(original_name)
            temp_path, size, content_hash = write_upload_to_temp(upload, settings=settings)
            temp_paths.append(temp_path)
            if usage + size > total_storage_limit_bytes(settings):
                raise FileServiceError(f"Total storage limit of {settings.total_storage_limit_gb} GB would be exceeded.")

            file_id = str(uuid4())
            storage_key = storage_key_for(file_id, extension, now=now)
            final_path = resolve_storage_key(settings, storage_key)
            final_path.parent.mkdir(parents=True, exist_ok=True)
            move(str(temp_path), str(final_path))
            created_paths.append(final_path)

            file = File(
                id=file_id,
                logical_file_id=str(uuid4()),
                version_no=1,
                data_source_id=source.id,
                source_type="uploaded",
                original_name=original_name,
                source_path=f"uploaded://{relative_path or original_name}",
                display_path=original_name,
                storage_key=storage_key,
                mime_type=upload.content_type,
                extension=extension,
                size_bytes=size,
                content_hash=content_hash,
                modified_at=None,
                uploaded_at=now,
                uploaded_by=user.id,
                is_current=True,
                is_authoritative=False,
                text_extractable=False,
                file_status="stored",
                convert_status="skipped",
                index_status="skipped",
                metadata_={
                    "sprint": 2,
                    "original_content_type": upload.content_type,
                    "relative_path": relative_path,
                },
            )
            db.add(file)
            db.flush()
            created_files.append(file)
            usage += size
    except Exception:
        for path in temp_paths + created_paths:
            if path.exists():
                path.unlink()
        raise

    return created_files


def get_download_path(settings: Settings, file: File) -> Path:
    path = resolve_storage_key(settings, file.storage_key)
    if not path.exists() or not path.is_file():
        raise FileServiceError("Stored file is missing.")
    return path


def delete_file(db: Session, *, file: File, settings: Settings) -> None:
    path = resolve_storage_key(settings, file.storage_key)
    try:
        if path.exists():
            path.unlink()
        document = db.scalar(select(FileDocument).where(FileDocument.file_id == file.id))
        if document and document.extracted_text_path:
            extracted_path = resolve_storage_key(settings, document.extracted_text_path)
            if extracted_path.exists():
                extracted_path.unlink()
    except OSError as exc:
        raise FileServiceError("Stored file could not be deleted.") from exc
    from app.modules.tasks.service import cancel_file_tasks

    cancel_file_tasks(db, file=file)
    db.execute(delete(FileDocument).where(FileDocument.file_id == file.id))
    file.folder_node_id = None
    file.file_status = "deleted"
    file.convert_status = "skipped"
    file.index_status = "deleted"
    file.deleted_at = datetime.now(timezone.utc)
    db.flush()

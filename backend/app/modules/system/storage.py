from pathlib import Path

from app.core.config import Settings


def get_data_dir(settings: Settings) -> Path:
    return Path(settings.data_dir).expanduser().resolve()


def get_originals_dir(settings: Settings) -> Path:
    return get_data_dir(settings) / "originals"


def get_temp_dir(settings: Settings) -> Path:
    return get_data_dir(settings) / "temp"


def get_extracted_dir(settings: Settings) -> Path:
    return get_data_dir(settings) / "extracted"


def ensure_storage_dirs(settings: Settings) -> None:
    get_originals_dir(settings).mkdir(parents=True, exist_ok=True)
    get_extracted_dir(settings).mkdir(parents=True, exist_ok=True)
    get_temp_dir(settings).mkdir(parents=True, exist_ok=True)


def resolve_storage_key(settings: Settings, storage_key: str) -> Path:
    data_dir = get_data_dir(settings)
    path = (data_dir / storage_key).resolve()
    if data_dir != path and data_dir not in path.parents:
        raise ValueError("Storage key resolves outside data directory.")
    return path

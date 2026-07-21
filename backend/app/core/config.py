from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_prefix="RECOLLO_",
        extra="ignore",
    )

    app_name: str = "Recollo"
    environment: str = "development"
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"
    database_url: str = "postgresql+psycopg://recollo:recollo@localhost:5432/recollo?connect_timeout=5"
    data_dir: str = "../data"
    cors_origins: str = Field(default="http://localhost:5173")
    session_cookie_name: str = "recollo_session"
    session_secret: str = "change-me-in-production"
    session_ttl_days: int = 7
    session_cookie_secure: bool = False
    session_cookie_samesite: str = "lax"
    max_file_size_mb: int = 100
    max_upload_count: int = 30
    total_storage_limit_gb: int = 10
    document_intelligence_max_tokens_per_file: int = 6000
    document_intelligence_max_candidate_chunks: int = 80
    document_intelligence_max_output_tokens: int = 3000
    document_intelligence_local_max_concurrency: int = 1
    document_intelligence_cloud_max_concurrency: int = 4
    ask_query_focused_reading_local_max_concurrency: int = 1
    ask_query_focused_reading_cloud_max_concurrency: int = 4
    ask_response_reading_batch_tokens: int = 24000
    ask_response_reading_ack_max_output_tokens: int = 256
    parse_chunk_insert_batch_size: int = 100
    task_worker_enabled: bool = True
    task_worker_poll_interval_seconds: float = 0.5
    task_worker_error_backoff_seconds: float = 5.0
    debug_llm_io_enabled: bool = False
    debug_llm_io_dir: str | None = None
    navigation_max_scan_chunks: int = 1000
    navigation_rerank_candidate_limit: int = 80
    navigation_rerank_max_output_tokens: int = 1400
    llm_default_timeout_seconds: float = 30000.0
    ask_pipeline_timeout_seconds: float = 30000.0
    default_model_context_window_tokens: int = 128000
    max_context_tokens: int = 32000
    max_output_tokens: int = 4000
    max_tokens_per_file: int = 8000
    max_tokens_per_folder_scope: int = 1200
    context_global_max_files: int = 20
    context_balanced_max_files: int = 8
    video_subtitle_max_frames: int = 12
    video_subtitle_frame_interval_seconds: int = 4
    video_audio_whisper_model: str | None = None
    video_audio_whisper_language: str = "auto"
    video_audio_whisper_device: str = "auto"
    video_audio_whisper_compute_type: str = "default"


@lru_cache
def get_settings() -> Settings:
    return Settings()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import get_settings
from app.core.config import Settings
from app.core.logging import configure_logging
from app.modules.document_intelligence.runtime import shutdown_document_intelligence_runtime
from app.workers.service import TaskWorker


def create_app(*, settings: Settings | None = None, enable_task_worker: bool = False) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(title=settings.app_name)
    task_worker = TaskWorker(settings=settings) if enable_task_worker and settings.task_worker_enabled else None
    app.state.task_worker = task_worker
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix=settings.api_v1_prefix)

    @app.on_event("startup")
    def start_task_worker() -> None:
        if task_worker:
            task_worker.start()

    @app.on_event("shutdown")
    def shutdown_runtime() -> None:
        if task_worker:
            task_worker.stop(wait=True)
        shutdown_document_intelligence_runtime(wait=True)

    return app


app = create_app(settings=get_settings(), enable_task_worker=True)

from fastapi import APIRouter

from app.modules.ask.router import router as ask_router
from app.modules.auth.router import router as auth_router
from app.modules.context_assembly.router import router as context_assembly_router
from app.modules.document_intelligence.router import router as document_intelligence_router
from app.modules.files.router import router as files_router
from app.modules.folder_scope.router import router as folder_scope_router
from app.modules.llm.router import router as llm_router
from app.modules.prompts.router import router as prompts_router
from app.modules.retrieval.router import router as retrieval_router
from app.modules.tasks.router import router as tasks_router
from app.modules.tokens.router import router as tokens_router
from app.modules.users.router import router as users_router
from app.api.v1.status import router as status_router

api_router = APIRouter()
api_router.include_router(ask_router, prefix="/ask", tags=["ask"])
api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
api_router.include_router(context_assembly_router, prefix="/context", tags=["context"])
api_router.include_router(files_router, prefix="/files", tags=["files"])
api_router.include_router(document_intelligence_router, prefix="/files", tags=["document-intelligence"])
api_router.include_router(folder_scope_router, prefix="/folders", tags=["folders"])
api_router.include_router(llm_router, tags=["llm"])
api_router.include_router(prompts_router, prefix="/prompt-configs", tags=["prompts"])
api_router.include_router(retrieval_router, prefix="/search", tags=["search"])
api_router.include_router(status_router, prefix="/status", tags=["status"])
api_router.include_router(tasks_router, prefix="/tasks", tags=["tasks"])
api_router.include_router(tokens_router, prefix="/token-usage", tags=["tokens"])
api_router.include_router(users_router, prefix="/users", tags=["users"])

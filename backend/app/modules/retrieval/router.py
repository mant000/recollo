from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.config import get_settings
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.knowledge_navigation.models import RetrievalTrace
from app.modules.knowledge_navigation.schemas import RetrievalTraceResponse
from app.modules.knowledge_navigation.schemas import RetrievalTraceSummary
from app.modules.knowledge_navigation.schemas import SearchRequest
from app.modules.knowledge_navigation.schemas import SearchResponse
from app.modules.knowledge_navigation.service import KnowledgeNavigationError
from app.modules.knowledge_navigation.service import run_knowledge_navigation
from app.modules.users.models import User

router = APIRouter()


@router.post("", response_model=SearchResponse)
def search_knowledge(
    body: SearchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> SearchResponse:
    try:
        response = run_knowledge_navigation(db, request=body, user=current_user, settings=settings)
        db.commit()
        return response
    except KnowledgeNavigationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/traces/{trace_id}", response_model=RetrievalTraceResponse)
def get_retrieval_trace(
    trace_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RetrievalTraceResponse:
    trace = db.get(RetrievalTrace, trace_id)
    if not trace:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trace not found.")
    if current_user.role != "admin" and trace.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trace not found.")
    return RetrievalTraceResponse(trace=RetrievalTraceSummary.model_validate(trace))

from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.config import get_settings
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.context_assembly.schemas import ContextAssemblyResponse
from app.modules.context_assembly.schemas import ContextRequest
from app.modules.context_assembly.service import ContextAssemblyError
from app.modules.context_assembly.service import assemble_context_package
from app.modules.users.models import User

router = APIRouter()


@router.post("", response_model=ContextAssemblyResponse)
def create_context_package(
    body: ContextRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ContextAssemblyResponse:
    try:
        response = assemble_context_package(db, request=body, user=current_user, settings=settings)
        db.commit()
        return response
    except ContextAssemblyError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


"""Public recipe master/detail and household-scoped saved meal context."""

from contextlib import contextmanager
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.auth import CurrentUser, get_current_user
from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from database import get_db
from schemas.recipe_detail import RecipeDetailResponse
from schemas.recipe_search import RecipeId
from services.recipe_detail_public import RecipeDetailPublicService

router = APIRouter(prefix="/v1/recipes", tags=["recipes"])
logger = logging.getLogger(__name__)


def _safe_failure():
    # A handled ApiException prevents raw DB exceptions reaching Uvicorn.
    logger.error("Recipe detail read failed")
    return ApiException(500, "INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE)


def get_recipe_detail_db():
    """Dedicated read-only snapshot, including a sanitized Session-close boundary.

    Context and masters span multiple SELECTs. A single PostgreSQL snapshot
    avoids mixing versions if another request updates/deletes a proposal.
    The fresh request Session is not shared with writes or #138's generation.
    Function scope closes it BEFORE sending the response, so close failures can
    still become a handled 500 (rather than a response-started ASGI exception).
    """
    try:
        with contextmanager(get_db)() as db:
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            yield db
    except ApiException:
        raise
    except Exception:
        raise _safe_failure() from None


def get_recipe_detail_service(db: Session = Depends(get_recipe_detail_db, scope="function")) -> RecipeDetailPublicService:
    return RecipeDetailPublicService(db)


@router.get("/{recipe_id}", response_model=RecipeDetailResponse, responses={
    401: {"description": "UNAUTHORIZED"},
    404: {"description": "RESOURCE_NOT_FOUND / ACCOUNT_NOT_INITIALIZED"},
    409: {"description": "SUGGESTION_EXPIRED"},
    422: {"description": "VALIDATION_ERROR"},
    500: {"description": "INTERNAL_SERVER_ERROR"}, 503: {"description": "AUTH_SERVICE_UNAVAILABLE"},
})
def get_recipe_detail(
    recipe_id: Annotated[RecipeId, Path()],
    suggestion_id: Annotated[RecipeId | None, Query()] = None,
    user: CurrentUser = Depends(get_current_user),
    service: RecipeDetailPublicService = Depends(get_recipe_detail_service, scope="function"),
) -> RecipeDetailResponse:
    try:
        return RecipeDetailResponse.model_validate(service.get_public(
            recipe_id, user_uid=user.uid, suggestion_id=suggestion_id,
        ))
    except ApiException:
        raise
    except Exception:
        raise _safe_failure() from None

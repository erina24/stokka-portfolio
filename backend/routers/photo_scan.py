"""Photo endpoint, using the agreed backend-root import convention."""

import asyncio
import logging
from collections.abc import Callable
from typing import Literal, TypeVar

import psycopg
from anyio import CancelScope
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as MultipartFile
from starlette.exceptions import HTTPException

from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from database import SessionLocal
from schemas.photo_scan import StockScanResponse
from services.photo_scan_access import require_scan_household
from services.photo_scan_ai import read_stock_photos_with_gemma
from services.photo_scan_categories import load_scan_categories
from services.photo_scan_errors import (
    GemmaAnswerFormatError, OpenRouterResponseError, OpenRouterUnavailableError,
    PhotoScanError,
)
from services.photo_scan_image import (
    MAX_PHOTO_BYTES,
    PhotoImageError,
    PhotoTooLargeError,
    UnsupportedPhotoFormatError,
    prepare_scan_image,
)
from services.photo_scan_parser import parse_gemma_scan_answer
from services.usage_service import complete, release, reserve

logger = logging.getLogger(__name__)


UsageResult = TypeVar("UsageResult")


def _photo_usage(action: Callable[..., UsageResult], household_id: int, *args: int) -> UsageResult:
    # Each call owns its DB session. The AI wait holds neither a session nor a lock.
    try:
        with SessionLocal() as db:
            return action(db, household_id, "photo", *args)
    except ApiException:
        raise
    except Exception:
        raise ApiException(500, "INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE) from None


def _release_photo_reservation(household_id: int, reservation_id: int) -> None:
    try:
        _photo_usage(release, household_id, reservation_id)
    except Exception:
        # An unreleased reservation expires under the shared service policy.
        logger.error("写真読み取り: 予約枠の解放に失敗しました")


class PhotoScanRoute(APIRoute):
    """Keep scan validation errors consistent without replacing others' handlers."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validate(request):
            try:
                return await handler(request)
            except RequestValidationError as error:
                # Never return Pydantic's raw input, filenames or uploaded bytes.
                details = [
                    {"field": str(item["loc"][-1]), "message": "写真の入力を確認してください"}
                    for item in error.errors()
                ]
                raise PhotoScanError(
                    422, "VALIDATION_ERROR", "入力内容を確認してください", details,
                ) from None

            except HTTPException as error:
                if error.status_code != 400:
                    raise
                raise PhotoScanError(422, "VALIDATION_ERROR", "写真の入力を確認してください") from None

        return validate


router = APIRouter(route_class=PhotoScanRoute)


@router.post("/v1/stocks/scan", response_model=StockScanResponse)
async def scan_stock(
    request: Request,
    front_image: UploadFile = File(...),
    back_image: UploadFile | None = File(None),
    household_id: int = Depends(require_scan_household),
    rotate_back: bool = Form(False),
    front_rotation: Literal["0", "90", "180", "270"] = Form("0"),
    back_rotation: Literal["0", "90", "180", "270"] | None = Form(None),
):
    form = await request.form()
    uploads = [key for key, value in form.multi_items() if isinstance(value, MultipartFile)]
    if sorted(uploads) not in (["front_image"], ["back_image", "front_image"]):
        raise PhotoScanError(422, "VALIDATION_ERROR", "写真は1枚または2枚を指定してください")
    images = []
    for field, image, rotation in (
        ("front_image", front_image, int(front_rotation)),
        ("back_image", back_image, int(back_rotation) if back_rotation is not None else 90 * rotate_back),
    ):
        if image is None:
            continue
        try:
            data = await image.read(MAX_PHOTO_BYTES + 1)
            images.append(await asyncio.to_thread(
                prepare_scan_image, data, rotation,
            ))
        except PhotoImageError as error:
            status, code = {
                PhotoTooLargeError: (413, "PAYLOAD_TOO_LARGE"),
                UnsupportedPhotoFormatError: (415, "UNSUPPORTED_MEDIA_TYPE"),
            }.get(type(error), (422, "VALIDATION_ERROR"))
            raise PhotoScanError(
                status, code, str(error), [{"field": field, "message": str(error)}],
            ) from None

    try:
        categories = await asyncio.to_thread(load_scan_categories)
    except (psycopg.Error, KeyError):
        logger.error("写真読み取り: 分類マスターを取得できません")
        categories = []
    if not categories:
        raise PhotoScanError(503, "SCAN_CATEGORIES_UNAVAILABLE", "食材分類を取得できませんでした")

    reservation_id = await run_in_threadpool(_photo_usage, reserve, household_id)
    completed = False
    try:
        answer = await asyncio.to_thread(read_stock_photos_with_gemma, images, categories)
        result = parse_gemma_scan_answer(answer, categories)
        if result.status == "needs_review" and result.candidate is not None:
            await run_in_threadpool(_photo_usage, complete, household_id, reservation_id)
            completed = True
        return result
    except OpenRouterUnavailableError:
        raise PhotoScanError(
            503, "OPENROUTER_UNAVAILABLE", "写真読み取りAIに接続できませんでした",
        ) from None
    except OpenRouterResponseError:
        raise PhotoScanError(
            502, "OPENROUTER_ERROR", "写真読み取りAIから正常な応答を取得できませんでした",
        ) from None
    except GemmaAnswerFormatError as error:
        logger.error("写真読み取り: stage=%s", error.stage)
        raise PhotoScanError(
            502, "INVALID_AI_RESPONSE", "写真読み取りAIの回答形式が不正です",
        ) from None
    finally:
        if not completed:
            with CancelScope(shield=True):
                await run_in_threadpool(_release_photo_reservation, household_id, reservation_id)

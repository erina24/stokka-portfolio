"""Photo scan contract tests; no real photos, credentials or AI requests."""

import asyncio
import base64
import json
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from fastapi.testclient import TestClient
from PIL import Image
from pillow_heif import from_pillow

from main import app
from services.photo_scan_access import require_scan_household
from services.photo_scan_ai import (
    OpenRouterResponseError, OpenRouterUnavailableError, read_stock_photos_with_gemma,
)
from services.photo_scan_parser import parse_gemma_scan_answer
from services.photo_scan_errors import GemmaAnswerEmptyError
from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE


CATEGORIES = [("fish", "魚", "canned_fish", "魚の缶詰")]


def photo_bytes(kind="JPEG", orientation=1, color="red"):
    with Image.new("RGB", (64, 40), color) as image, BytesIO() as output:
        image.paste("blue", (0, 0, 32, 20))
        exif = Image.Exif()
        exif[274] = orientation
        if kind == "HEIF":
            from_pillow(image).save(output, exif=exif.tobytes())
        else:
            image.save(output, kind, exif=exif)
        return output.getvalue()


def photo_signature(data):
    with Image.open(BytesIO(data)) as image:
        pixel = image.getpixel((8, 8))
        return image.format, image.size, image.getexif().get(274, 1), pixel[2] > pixel[0]


def multi_image_bytes(kind, orientation=1):
    with (
        Image.new("RGB", (64, 40), "red") as primary,
        Image.new("RGB", (64, 40), "green") as extra,
        BytesIO() as output,
    ):
        primary.paste("blue", (0, 0, 32, 20))
        exif = Image.Exif()
        exif[274] = orientation
        primary.save(output, kind, save_all=True, append_images=[extra], exif=exif)
        return output.getvalue()


def answer(**changes):
    candidate = {
        "name": "テストの魚缶", "category_major_code": "fish",
        "category_minor_code": "canned_fish", "quantity_type": "count",
        "quantity": 1, "unit_code": "can", "expires_on": "2027-02",
        "expiry_precision": "month", "expiry_type": "best_before",
        **changes,
    }
    observations = {
        "product_name_text": candidate["name"],
        "expiry_label_text": {"best_before": "賞味期限", "use_by": "消費期限"}.get(
            candidate["expiry_type"]
        ),
    }
    return json.dumps({"status": "needs_review", "candidate": candidate,
                       "observations": observations,
                       "review_fields": ["expires_on", "expiry_precision"]})


class PhotoScanTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.front_jpeg = photo_bytes()
        self.back_jpeg = photo_bytes(color="green")
        self.categories = patch("routers.photo_scan.load_scan_categories", return_value=CATEGORIES)
        self.ai = patch("routers.photo_scan.read_stock_photos_with_gemma", return_value=answer())
        self.load = self.categories.start()
        self.read = self.ai.start()
        self.addCleanup(self.categories.stop)
        self.addCleanup(self.ai.stop)
        self.addCleanup(app.dependency_overrides.clear)
        self.usage_session = MagicMock()
        session_factory = patch("routers.photo_scan.SessionLocal", self.usage_session, create=True)
        session_factory.start()
        self.addCleanup(session_factory.stop)
        for action in ("reserve", "complete", "release"):
            patcher = patch(f"routers.photo_scan.{action}", create=True)
            setattr(self, action, patcher.start())
            self.addCleanup(patcher.stop)
        self.reserve.return_value = 42


    def authorize(self):
        # This override exists only in tests; the shipped app denies access.
        app.dependency_overrides[require_scan_household] = lambda: "test-household"

    def scan(self, **kwargs):
        return self.client.post("/v1/stocks/scan", files={
            "front_image": ("front.jpg", self.front_jpeg, "image/jpeg"),
            "back_image": ("back.jpg", self.back_jpeg, "image/jpeg"),
        }, **kwargs)

    def test_verified_user_can_scan_using_registered_household(self):
        """認証した人の家庭をDBで確認してから、写真を読み取る。"""

        # 本物のDBには接続しない。
        session = Mock()
        session.scalar.return_value = 123
        factory = self.enterContext(patch("services.photo_scan_access.SessionLocal"))
        factory.return_value.__enter__.return_value = session

        # トークンの検証結果だけをモックにする。
        with patch(
            "core.auth.verify_token",
            return_value={"uid": "test-firebase-user"},
        ) as verify:
            response = self.scan(
                headers={
                    "Authorization": "Bearer test-token",
                    "X-Household-ID": "another-household",
                },
            )

        self.assertEqual(response.status_code, 200)
        verify.assert_called_once_with("test-token")
        session.scalar.assert_called_once()
        factory.return_value.__exit__.assert_called_once()
        self.assertEqual(self.reserve.call_args.args[1], 123)

        # 画面から届いた家庭IDではなく、認証したUIDで検索する。
        query = session.scalar.call_args.args[0]
        self.assertIn("test-firebase-user", query.compile().params.values())
        self.read.assert_called_once()

    def test_usage_is_reserved_before_model_and_completed_after_valid_candidate(self):
        self.authorize()
        with patch("routers.photo_scan.read_stock_photos_with_gemma") as read:
            def read_after_reservation(images, _categories):
                self.assertEqual(len(images), 2)
                self.reserve.assert_called_once()
                self.usage_session.return_value.__exit__.assert_called_once()
                self.complete.assert_not_called()
                return answer()

            read.side_effect = read_after_reservation
            self.assertEqual(self.scan().status_code, 200)
            self.assertEqual(read.call_count, 1)
        db = self.usage_session.return_value.__enter__.return_value
        self.reserve.assert_called_once_with(db, "test-household", "photo")
        self.complete.assert_called_once_with(db, "test-household", "photo", 42)
        self.release.assert_not_called()

    def test_denied_reservations_never_invoke_model(self):
        self.authorize()
        for code in ("PHOTO_LIMIT_EXCEEDED", "PHOTO_SLOT_BUSY"):
            with self.subTest(code=code):
                self.reserve.side_effect = ApiException(429, code, "利用枠を確認してください")
                response = self.scan()
                self.assertEqual(response.status_code, 429)
                self.assertEqual(response.json()["error"]["code"], code)
        self.assertEqual(self.read.call_count, 0)
        self.complete.assert_not_called()
        self.release.assert_not_called()

    def test_expired_reservation_never_returns_candidate(self):
        self.authorize()
        self.complete.side_effect = ApiException(409, "PHOTO_RESERVATION_EXPIRED", "期限切れ")
        response = self.scan()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "PHOTO_RESERVATION_EXPIRED")
        self.assertNotIn("candidate", response.json())
        self.release.assert_called_once()

    def test_release_failure_preserves_original_error_and_uses_fixed_log(self):
        self.authorize()
        self.read.side_effect = OpenRouterUnavailableError("private")
        self.release.side_effect = RuntimeError("private SQL")
        with patch("routers.photo_scan.logger.disabled", False), self.assertLogs("routers.photo_scan") as logs:
            response = self.scan()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "OPENROUTER_UNAVAILABLE")
        self.assertNotIn("private", "\n".join(logs.output))
        self.complete.assert_not_called()

    def test_cancelled_model_work_attempts_to_release_without_completing(self):
        from starlette.datastructures import FormData, UploadFile

        from routers.photo_scan import scan_stock

        self.read.side_effect = asyncio.CancelledError
        upload = UploadFile(BytesIO(self.front_jpeg), filename="test.jpg")
        request = Mock(form=AsyncMock(return_value=FormData({"front_image": upload})))
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(scan_stock(request, upload, None, 123, False, "0", None))
        self.release.assert_called_once()
        self.complete.assert_not_called()

    def test_missing_token_is_401_before_db_or_ai(self):
        response = self.scan()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
        self.load.assert_not_called()
        self.read.assert_not_called()

    def test_invalid_token_is_401_before_db_or_ai(self):

        session = Mock()
        factory = self.enterContext(patch("services.photo_scan_access.SessionLocal"))
        factory.return_value.__enter__.return_value = session
        with patch("core.auth.verify_token", side_effect=ValueError("private token data")):
            response = self.scan(headers={
                "Authorization": "Bearer invalid-token",
                "X-Household-ID": "someone-else",
            })

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
        self.assertNotIn("private token data", response.text)
        session.scalar.assert_not_called()
        self.load.assert_not_called()
        self.read.assert_not_called()

    def test_firebase_unavailable_uses_common_auth_error(self):
        from firebase_admin import auth as firebase_auth

        session = Mock()
        factory = self.enterContext(patch("services.photo_scan_access.SessionLocal"))
        factory.return_value.__enter__.return_value = session
        with patch(
            "core.auth.verify_token",
            side_effect=firebase_auth.CertificateFetchError("private certificate details", None),
        ):
            response = self.scan(headers={"Authorization": "Bearer test-token"})

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "AUTH_SERVICE_UNAVAILABLE")
        self.assertEqual(response.json()["error"]["details"], [])
        self.assertNotIn("private certificate details", response.text)
        session.scalar.assert_not_called()
        self.load.assert_not_called()
        self.read.assert_not_called()

    def test_user_without_registered_household_gets_account_not_initialized(self):

        session = Mock()
        session.scalar.return_value = None
        factory = self.enterContext(patch("services.photo_scan_access.SessionLocal"))
        factory.return_value.__enter__.return_value = session
        with patch("core.auth.verify_token", return_value={"uid": "unregistered-user"}):
            response = self.scan(headers={"Authorization": "Bearer test-token"})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
        self.assertEqual(response.json()["error"]["details"], [])
        self.load.assert_not_called()
        self.read.assert_not_called()

    def test_household_database_failure_returns_sanitized_internal_error(self):
        from sqlalchemy.exc import SQLAlchemyError

        session = Mock()
        session.scalar.side_effect = SQLAlchemyError("private database details")
        factory = self.enterContext(patch("services.photo_scan_access.SessionLocal"))
        factory.return_value.__enter__.return_value = session
        with patch("core.auth.verify_token", return_value={"uid": "test-user"}):
            client = TestClient(app, raise_server_exceptions=False)
            response = client.post("/v1/stocks/scan", files={
                "front_image": ("front.jpg", self.front_jpeg, "image/jpeg"),
            }, headers={"Authorization": "Bearer test-token"})

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {
            "error": {
                "code": "INTERNAL_SERVER_ERROR",
                "message": INTERNAL_SERVER_ERROR_MESSAGE,
                "details": [],
            },
        })
        self.assertNotIn("private database details", response.text)
        self.load.assert_not_called()
        self.read.assert_not_called()

    def test_missing_front_uses_common_validation_error(self):
        self.authorize()
        response = self.client.post("/v1/stocks/scan", files={
            "back_image": ("back.jpg", b"back", "image/jpeg"),
        })
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.assertEqual(response.json()["error"]["details"][0]["field"], "front_image")
        self.read.assert_not_called()

    def test_one_front_photo_is_sufficient(self):
        self.authorize()
        response = self.client.post("/v1/stocks/scan", files={
            "front_image": ("front.jpg", self.front_jpeg, "image/jpeg"),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.read.call_args.args[0]), 1)

    def test_two_photos_return_candidate_with_confirmed_month(self):
        self.authorize()
        response = self.scan()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["candidate"]["expires_on"], "2027-02")
        self.assertEqual(response.json()["review_fields"], [])
        self.read.assert_called_once_with(
            [(self.front_jpeg, "image/jpeg"), (self.back_jpeg, "image/jpeg")],
            CATEGORIES,
        )

    def test_heif_orientation_is_applied_once_then_user_rotation_applies_to_back(self):
        self.authorize()
        photo = photo_bytes("HEIF", orientation=6)
        for rotate in (False, True):
            with self.subTest(rotate=rotate):
                response = self.client.post("/v1/stocks/scan", files={
                    "front_image": ("front.heic", photo, "application/octet-stream"),
                    "back_image": ("back.heif", photo, "image/heif"),
                }, data={"rotate_back": str(rotate).lower()})
                self.assertEqual(response.status_code, 200)
                front, back = self.read.call_args.args[0]
                self.assertEqual(front[1], "image/jpeg")
                self.assertEqual(back[1], "image/jpeg")
                self.assertEqual(photo_signature(front[0]), ("JPEG", (40, 64), 1, False))
                expected_size = (64, 40) if rotate else (40, 64)
                self.assertEqual(photo_signature(back[0]), ("JPEG", expected_size, 1, False))
                if not rotate:
                    self.assertEqual(front, back)

    def test_jpeg_orientation_and_manual_rotation_compose(self):
        self.authorize()
        jpeg = photo_bytes(orientation=8)
        response = self.client.post("/v1/stocks/scan", files={
            "front_image": ("front.jpg", jpeg, "image/jpeg"),
            "back_image": ("back.jpg", jpeg, "image/jpeg"),
        }, data={"rotate_back": "true"})
        self.assertEqual(response.status_code, 200)
        front, back = self.read.call_args.args[0]
        self.assertEqual(photo_signature(front[0]), ("JPEG", (40, 64), 1, False))
        self.assertEqual(photo_signature(back[0]), ("JPEG", (64, 40), 1, True))

    def test_mpo_uses_only_primary_image_with_orientation_and_rotation(self):
        self.authorize()
        mpo = multi_image_bytes("MPO", orientation=8)
        response = self.client.post("/v1/stocks/scan", files={
            "front_image": ("photo.jpg", mpo, "image/jpeg"),
            "back_image": ("photo.jpg", mpo, "application/octet-stream"),
        }, data={"back_rotation": "90"})
        self.assertEqual(response.status_code, 200)
        front, back = self.read.call_args.args[0]
        self.assertEqual(front[1], "image/jpeg")
        self.assertEqual(back[1], "image/jpeg")
        self.assertEqual(photo_signature(front[0]), ("JPEG", (40, 64), 1, False))
        self.assertEqual(photo_signature(back[0]), ("JPEG", (64, 40), 1, True))
        for data, _ in (front, back):
            with Image.open(BytesIO(data)) as image:
                self.assertEqual(getattr(image, "n_frames", 1), 1)
                red, green, blue = image.getpixel((image.width - 8, image.height - 8))
                self.assertGreater(red, max(green, blue))

    def test_animated_second_image_is_rejected_before_model(self):
        self.authorize()
        self.front_jpeg = multi_image_bytes("MPO")
        for kind in ("GIF", "WEBP", "PNG"):
            with self.subTest(kind=kind):
                self.back_jpeg = multi_image_bytes(kind)
                response = self.scan()
                self.assertEqual(response.status_code, 422)
                detail = response.json()["error"]["details"][0]
                self.assertEqual(detail["field"], "back_image")
                self.assertIn("動く画像", detail["message"])
                self.read.assert_not_called()

    def test_corrupt_mpo_primary_is_rejected_before_model(self):
        self.authorize()
        mpo = multi_image_bytes("MPO")
        self.back_jpeg = mpo[:mpo.index(b"\xff\xd9") - 32]
        response = self.scan()
        self.assertEqual(response.status_code, 422)
        detail = response.json()["error"]["details"][0]
        self.assertEqual(detail["field"], "back_image")
        self.assertIn("写真を開けませんでした", detail["message"])
        self.read.assert_not_called()

    def test_mpo_obeys_byte_and_pixel_limits(self):
        self.authorize()
        mpo = multi_image_bytes("MPO")
        with patch("services.photo_scan_image.MAX_PHOTO_BYTES", len(mpo) - 1):
            self.front_jpeg = mpo
            self.assertEqual(self.scan().status_code, 413)
        with patch("services.photo_scan_image.MAX_PHOTO_PIXELS", 64 * 40 - 1):
            response = self.scan()
            self.assertEqual(response.status_code, 422)
            self.assertIn("解像度", response.json()["error"]["details"][0]["message"])
        self.read.assert_not_called()

    def test_mixed_jpeg_and_heif_use_actual_mime_without_manual_rotation(self):
        self.authorize()
        response = self.client.post("/v1/stocks/scan", files={
            "front_image": ("front.jpg", self.front_jpeg, "application/octet-stream"),
            "back_image": ("back.heic", photo_bytes("HEIF"), "image/heic"),
        })
        self.assertEqual(response.status_code, 200)
        front, back = self.read.call_args.args[0]
        self.assertEqual(front, (self.front_jpeg, "image/jpeg"))
        self.assertEqual(back[1], "image/jpeg")
        self.assertEqual(photo_signature(back[0]), ("JPEG", (64, 40), 1, True))

    def test_manual_rotation_can_apply_to_either_photo(self):
        self.authorize()
        response = self.client.post("/v1/stocks/scan", files={
            "front_image": ("first.jpg", self.front_jpeg, "image/jpeg"),
            "back_image": ("second.jpg", self.back_jpeg, "image/jpeg"),
        }, data={"front_rotation": "90", "back_rotation": "180"})
        self.assertEqual(response.status_code, 200)
        front, back = self.read.call_args.args[0]
        self.assertEqual(photo_signature(front[0]), ("JPEG", (40, 64), 1, False))
        self.assertEqual(photo_signature(back[0])[:3], ("JPEG", (64, 40), 1))
        with Image.open(BytesIO(back[0])) as image:
            red, green, blue = image.getpixel((8, 8))
            self.assertGreater(green, max(red, blue))
            red, green, blue = image.getpixel((56, 32))
            self.assertGreater(blue, max(red, green))

    def test_corrupt_back_photo_aborts_before_ai(self):
        self.authorize()
        response = self.client.post("/v1/stocks/scan", files={
            "front_image": ("front.jpg", self.front_jpeg, "image/jpeg"),
            "back_image": ("broken.jpg", b"\xff\xd8\xff\xe0", "image/jpeg"),
        }, data={"rotate_back": "true"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["details"][0]["field"], "back_image")
        self.reserve.assert_not_called()
        self.read.assert_not_called()

    def test_oversize_photo_is_413_and_exact_limit_is_accepted(self):
        self.authorize()
        limit = 20 * 1024 * 1024
        exact = self.front_jpeg.ljust(limit, b"\0")
        response = self.client.post("/v1/stocks/scan", files={"front_image": ("image.jpg", exact)})
        self.assertEqual(response.status_code, 200)
        self.read.assert_called_once()
        self.read.reset_mock()
        response = self.client.post("/v1/stocks/scan", files={
            "front_image": ("image.jpg", exact), "back_image": ("private.jpg", exact + b"x"),
        })
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["error"]["details"][0]["field"], "back_image")
        self.assertNotIn("private.jpg", response.text)
        self.read.assert_not_called()

    def test_unsupported_image_bytes_are_415_despite_jpeg_mime(self):
        self.authorize()
        response = self.client.post("/v1/stocks/scan", files={
            "front_image": ("private.jpg", photo_bytes("BMP"), "image/jpeg"),
        })
        self.assertEqual(response.status_code, 415)
        self.assertEqual(response.json()["error"]["details"][0]["field"], "front_image")
        self.assertNotIn("private.jpg", response.text)
        self.read.assert_not_called()

    def test_empty_or_extra_second_photo_is_422_before_model(self):
        self.authorize()
        for photos in (
            {"front_image": ("front.jpg", self.front_jpeg), "back_image": ("empty.jpg", b"")},
            {"front_image": ("front.jpg", self.front_jpeg), "extra_image": ("extra.jpg", self.back_jpeg)},
        ):
            with self.subTest(fields=list(photos)):
                response = self.client.post("/v1/stocks/scan", files=photos)
                self.assertEqual(response.status_code, 422)
                self.read.assert_not_called()

    def test_unreadable_is_not_upstream_failure(self):
        self.authorize()
        self.read.return_value = json.dumps({"status": "unreadable", "candidate": None,
                                             "review_fields": []})
        response = self.scan()
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["candidate"])
        self.release.assert_called_once()
        self.complete.assert_not_called()

    def test_master_unavailable_prevents_ai_request(self):
        self.authorize()
        self.load.return_value = []
        response = self.scan()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "SCAN_CATEGORIES_UNAVAILABLE")
        self.read.assert_not_called()

    def test_database_failure_returns_sanitized_503(self):
        import psycopg
        self.authorize()
        self.load.side_effect = psycopg.OperationalError("private connection string")
        response = self.scan()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)
        self.read.assert_not_called()

    def test_upstream_errors_use_common_envelope_without_private_data(self):
        self.authorize()
        cases = [
            (OpenRouterUnavailableError("secret"), 503, "OPENROUTER_UNAVAILABLE"),
            (OpenRouterResponseError("secret"), 502, "OPENROUTER_ERROR"),
        ]
        for error, status, code in cases:
            with self.subTest(code=code):
                self.read.side_effect = error
                response = self.scan()
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["error"]["code"], code)
                self.assertEqual(response.json()["error"]["details"], [])
                self.assertNotIn("secret", response.text)

    def test_invalid_ai_reply_logs_only_the_failed_stage(self):
        self.authorize()
        # Earlier Alembic migrations can leave this logger disabled.
        for text, error, stage in (
            ("private text", None, "answer_json"),
            ("[]", None, "answer_validation"),
            (None, GemmaAnswerEmptyError("private text"), "answer_empty"),
        ):
            with (
                self.subTest(stage=stage),
                patch("routers.photo_scan.logger.disabled", False),
            ):
                self.read.return_value = text
                self.read.side_effect = error
                with self.assertLogs("routers.photo_scan", "ERROR") as logs:
                    response = self.scan()
                self.assertEqual(response.status_code, 502)
                self.assertEqual(response.json()["error"], {
                    "code": "INVALID_AI_RESPONSE",
                    "message": "写真読み取りAIの回答形式が不正です",
                    "details": [],
                })
                self.assertEqual(logs.output, [f"ERROR:routers.photo_scan:写真読み取り: stage={stage}"])

    def test_incomplete_provider_reply_is_rejected_even_with_valid_candidate(self):
        self.authorize()
        provider = {
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [{"content": [{"type": "output_text", "text": answer()}]}],
        }
        with (
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "test-only"}),
            patch("services.photo_scan_ai.urllib.request.urlopen") as request,
            patch("routers.photo_scan.logger.disabled", False),
            self.assertLogs("routers.photo_scan", "ERROR") as logs,
        ):
            request.return_value.__enter__.return_value = BytesIO(json.dumps(provider).encode())
            self.read.side_effect = read_stock_photos_with_gemma
            response = self.scan()
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error"], {
            "code": "INVALID_AI_RESPONSE",
            "message": "写真読み取りAIの回答形式が不正です",
            "details": [],
        })
        self.assertEqual(logs.output, ["ERROR:routers.photo_scan:写真読み取り: stage=answer_incomplete"])


class PhotoScanTransportTests(unittest.TestCase):
    def test_each_original_is_followed_by_its_orientation_reference_in_one_call(self):
        originals = [(photo_bytes(), "image/jpeg"), (photo_bytes(color="green"), "image/jpeg")]
        provider = {"output": [{"content": [{"type": "output_text", "text": answer()}]}]}
        with (
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "test-only"}),
            patch("services.photo_scan_ai.urllib.request.urlopen") as request,
        ):
            request.return_value.__enter__.return_value = BytesIO(json.dumps(provider).encode())
            read_stock_photos_with_gemma(originals, CATEGORIES)

        request.assert_called_once()
        content = json.loads(request.call_args.args[0].data)["input"][0]["content"]
        parts = [part for part in content if part["type"] == "input_image"]
        self.assertEqual(len(parts), 4)
        for i, (original, _) in enumerate(originals):
            data = [base64.b64decode(part["image_url"].split(",", 1)[1])
                    for part in parts[i * 2:i * 2 + 2]]
            self.assertEqual(data[0], original)
            self.assertEqual(photo_signature(data[1])[:2], ("JPEG", (2048, 2048)))
            # The asymmetric blue patch must move to the expected corner in each tile.
            with Image.open(BytesIO(data[1])) as grid:
                for xy in [(488, 500), (1548, 488), (536, 1548), (1524, 1560)]:
                    red, _, blue = grid.getpixel(xy)
                    self.assertGreater(blue, red)


class PhotoScanParserTests(unittest.TestCase):
    def test_normal_unknown_and_wrong_parent_classification(self):
        masters = CATEGORIES + [("meat", "肉", "canned_meat", "肉の缶詰")]
        for major, minor, expected_major, expected_minor in [
            ("fish", "canned_fish", "fish", "canned_fish"),
            ("unknown", "outside", None, None),
            ("meat", "canned_fish", "meat", None),
        ]:
            with self.subTest(major=major, minor=minor):
                result = parse_gemma_scan_answer(answer(
                    category_major_code=major, category_minor_code=minor,
                ), masters)
                self.assertEqual(result.candidate.category_major_code, expected_major)
                self.assertEqual(result.candidate.category_minor_code, expected_minor)
                if expected_minor is None:
                    self.assertIn("category_minor_code", result.review_fields)

    def test_printed_name_and_linked_expiry_label_take_precedence(self):
        raw = json.loads(answer(name="豆の水煮 スパイス味", expiry_type=None))
        raw["observations"] = {
            "product_name_text": "豆の水煮",
            "expiry_label_text": "賞味期限",
        }
        result = parse_gemma_scan_answer(json.dumps(raw), CATEGORIES)
        self.assertEqual(result.candidate.name, "豆の水煮")
        self.assertEqual(result.candidate.expiry_type, "best_before")
        self.assertEqual(result.candidate.expires_on, "2027-02")
        self.assertNotIn("observations", result.model_dump())

    def test_inferred_name_and_ambiguous_expiry_type_require_review(self):
        raw = json.loads(answer(name="推測した味", expiry_type="best_before"))
        raw["observations"] = {"product_name_text": None, "expiry_label_text": "EXP"}
        result = parse_gemma_scan_answer(json.dumps(raw), CATEGORIES)
        self.assertIsNone(result.candidate.name)
        self.assertIsNone(result.candidate.expiry_type)
        self.assertIn("name", result.review_fields)
        self.assertIn("expiry_type", result.review_fields)

    def test_use_by_label_is_distinct_from_best_before(self):
        raw = json.loads(answer())
        raw["observations"]["expiry_label_text"] = "Use By"
        result = parse_gemma_scan_answer(json.dumps(raw), CATEGORIES)
        self.assertEqual(result.candidate.expiry_type, "use_by")
        self.assertNotIn("expiry_type", result.review_fields)

    def test_missing_observations_do_not_promote_guessed_fields(self):
        raw = json.loads(answer())
        del raw["observations"]
        result = parse_gemma_scan_answer(json.dumps(raw), CATEGORIES)
        self.assertIsNone(result.candidate.name)
        self.assertIsNone(result.candidate.expiry_type)
        self.assertIn("name", result.review_fields)
        self.assertIn("expiry_type", result.review_fields)

    def test_manufacturing_date_is_not_used_as_expiry(self):
        raw = json.loads(answer())
        raw["observations"] = {"product_name_text": "豆の水煮", "expiry_label_text": "製造日"}
        result = parse_gemma_scan_answer(json.dumps(raw), CATEGORIES)
        self.assertIsNone(result.candidate.expires_on)
        self.assertIsNone(result.candidate.expiry_precision)
        self.assertIsNone(result.candidate.expiry_type)
        for field in ("expires_on", "expiry_precision", "expiry_type"):
            self.assertIn(field, result.review_fields)

    def test_day_candidates_preserve_digits_and_require_review(self):
        for expiry in ("2022-06-01", "2022-06-10"):
            with self.subTest(expiry=expiry):
                raw = json.loads(answer(expires_on=expiry, expiry_precision="day"))
                raw["review_fields"] = []
                result = parse_gemma_scan_answer(json.dumps(raw), CATEGORIES)
                self.assertEqual(result.candidate.expires_on, expiry)
                self.assertEqual(result.candidate.expiry_precision, "day")
                self.assertEqual(result.candidate.expiry_type, "best_before")
                self.assertIn("expires_on", result.review_fields)

    def test_missing_expiry_requires_both_date_and_precision_review(self):
        raw = json.loads(answer(expires_on=None, expiry_precision=None))
        raw["review_fields"] = []
        result = parse_gemma_scan_answer(json.dumps(raw), CATEGORIES)
        self.assertIsNone(result.candidate.expires_on)
        self.assertIsNone(result.candidate.expiry_precision)
        self.assertEqual(result.review_fields, ["expires_on", "expiry_precision"])

    def test_invalid_or_conflicting_expiry_stays_under_review(self):
        for expiry, precision in [("2027-13", "month"), ("2027-02", "day"),
                                  ("2027-02-30", "day"), ("不明", "month")]:
            with self.subTest(expiry=expiry, precision=precision):
                result = parse_gemma_scan_answer(answer(
                    expires_on=expiry, expiry_precision=precision,
                ), CATEGORIES)
                self.assertIsNone(result.candidate.expires_on)
                self.assertIn("expires_on", result.review_fields)
                self.assertIn("expiry_precision", result.review_fields)

    def test_bulk_count_conflict_is_not_silently_accepted(self):
        result = parse_gemma_scan_answer(answer(quantity_type="bulk", quantity=2), CATEGORIES)
        self.assertIsNone(result.candidate.quantity_type)
        for field in ("quantity_type", "quantity", "unit_code"):
            self.assertIn(field, result.review_fields)


if __name__ == "__main__":
    unittest.main()

"""Backend-only, short-lived HMAC delegation; never send this key to Mastra.

Tokens are credentials, not encryption. Only HTTP headers may carry them.
No algorithm negotiation, unverified claims or client-provided household IDs.
"""

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import time
from uuid import UUID, uuid4


class ContextError(ValueError):
    def __init__(self):
        super().__init__("Invalid meal context")


@dataclass(frozen=True)
class MealContext:
    uid: str
    household_id: int
    mode: str
    request_id: str
    issued_at: int
    expires_at: int


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _decode(value: str) -> bytes:
    raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    if _encode(raw) != value:
        raise ContextError()
    return raw


def _key(key: str) -> bytes:
    if not isinstance(key, str) or not key.strip():
        raise ContextError()
    return key.encode()


def issue_context(*, uid: str, household_id: int, mode: str, key: str,
                  ttl_seconds: int, now: int | None = None) -> str:
    now = int(time.time()) if now is None else now
    if (not isinstance(uid, str) or not uid or type(household_id) is not int
            or not 0 < household_id <= 9223372036854775807
            or mode not in ("normal", "no_fire", "no_cooking_water")
            or type(ttl_seconds) is not int or not 0 < ttl_seconds <= 240):
        raise ContextError()
    data = {"aud": "recipe-search", "uid": uid, "household_id": str(household_id), "mode": mode,
            "request_id": str(uuid4()), "iat": now, "exp": now + ttl_seconds}
    payload = _encode(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode())
    signature = _encode(hmac.digest(_key(key), ("v1." + payload).encode(), hashlib.sha256))
    return f"v1.{payload}.{signature}"


def verify_context(token: str, *, key: str, now: int | None = None) -> MealContext:
    try:
        now = int(time.time()) if now is None else now
        if not isinstance(token, str) or len(token) > 4096:
            raise ContextError()
        version, payload, signature = token.split(".")
        if version != "v1" or not hmac.compare_digest(
            _decode(signature), hmac.digest(_key(key), (version + "." + payload).encode(), hashlib.sha256)
        ):
            raise ContextError()
        data = json.loads(_decode(payload))
        if set(data) != {"aud", "uid", "household_id", "mode", "request_id", "iat", "exp"}:
            raise ContextError()
        if (data["aud"] != "recipe-search" or not isinstance(data["uid"], str) or not data["uid"]
                or not isinstance(data["household_id"], str) or not data["household_id"].isascii()
                or not data["household_id"].isdigit() or not 0 < int(data["household_id"]) <= 9223372036854775807
                or data["mode"] not in ("normal", "no_fire", "no_cooking_water")
                or type(data["iat"]) is not int or type(data["exp"]) is not int
                or not data["iat"] <= now < data["exp"] or not 0 < data["exp"] - data["iat"] <= 240
                or str(UUID(data["request_id"])) != data["request_id"]):
            raise ContextError()
        return MealContext(data["uid"], int(data["household_id"]), data["mode"], data["request_id"],
                           data["iat"], data["exp"])
    except (ValueError, TypeError, KeyError, OverflowError):
        raise ContextError() from None

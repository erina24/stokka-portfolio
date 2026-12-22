"""FastAPI-side JSON HTTP transport for the internal Mastra service (#20).

Only JSON transport is defined here: no recipe queries, Agent prompts, public
response schema, household authorization or quota handling. Trusted callers
supply the endpoint, timeout/size policy and any agreed authentication headers;
configuration/auth policy lives in meal_agent.py, not in this transport.
Never copy browser headers wholesale or accept the endpoint from a public body.

post_json is synchronous and has a socket timeout only; post_json_async adds
an absolute exchange deadline and propagates cancellation to the HTTP connection.
No redirects, environment proxies, retries, payload logging or result caches.
Decimal amounts and bigint IDs must use agreed string representations; this
transport does not repair responses or validate their business meaning.
"""

import asyncio
import json
import math
import re
import sys
from http.client import HTTPException
from threading import TIMEOUT_MAX
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from core.meal_deadline import MealDeadline


class MastraRequestError(ValueError):
    """Local configuration or non-JSON input; not a public HTTP error contract."""


class MastraConnectionError(RuntimeError):
    """The internal HTTP exchange failed; contains no request/response details."""


class MastraTimeoutError(MastraConnectionError):
    pass


# Only these fixed causes refine an upstream 502. Unknown/provider exceptions
# remain service failures; never retain an arbitrary code or response message.
_OUTPUT_ERROR_CODES = frozenset({'PROPOSAL_TEXT_MISSING', 'TOOL_NOT_EXECUTED', 'SEARCH_RESPONSE_INVALID'})
_TIMEOUT_ERROR_CODES = frozenset({'GENERATION_TIMEOUT', 'SEARCH_TIMEOUT'})
_MAX_ERROR_BYTES = 4096


class MastraHttpError(MastraConnectionError):
    def __init__(self, status_code: int, *, error_code: str | None = None):
        self.status_code = status_code
        self.error_code = (error_code if type(error_code) is str
                           and error_code in _OUTPUT_ERROR_CODES | _TIMEOUT_ERROR_CODES else None)
        super().__init__(f"Internal AI service returned HTTP {status_code}")


class MastraResponseError(RuntimeError):
    """Invalid JSON transport response; distinct from successful empty data."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _check_json_value(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON keys must be strings")
            _check_json_value(child)
    elif isinstance(value, list):
        for child in value:
            _check_json_value(child)
    elif type(value) is float:
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
    elif value is not None and type(value) not in (str, bool, int):
        raise ValueError("Value is not JSON data")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


class MastraHttpClient:
    def __init__(self, endpoint: str, *, timeout_seconds: float, max_response_bytes: int) -> None:
        try:
            if not isinstance(endpoint, str) or any(ord(c) <= 32 or ord(c) == 127 for c in endpoint):
                raise ValueError
            url = urlsplit(endpoint)
            if (url.scheme not in ("http", "https") or not url.hostname or url.port == 0
                    or url.username is not None or url.password is not None or url.query or url.fragment):
                raise ValueError
            # Platform safety bounds, not production timeout/body-size policy.
            # Reject overflow before urllib can allocate a socket or read buffer.
            if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                    or not 0 < timeout_seconds <= TIMEOUT_MAX or type(max_response_bytes) is not int
                    or not 0 < max_response_bytes < sys.maxsize):
                raise ValueError
        except (ValueError, OverflowError):
            raise MastraRequestError("Invalid internal HTTP client configuration") from None
        self._endpoint = endpoint
        self._timeout = timeout_seconds
        self._max_response_bytes = max_response_bytes

    def post_json(self, payload: dict[str, object], *, headers: dict[str, str] | None = None) -> dict[str, object]:
        """Send once and return an object, even if it contains empty result lists.

        Headers are per-call server context, never part of the model payload.
        HTTP status codes are upstream diagnostics, not public API status codes.
        The caller still needs domain-schema and actual Tool-execution checks.
        """
        request = self._prepare(payload, headers)

        try:
            # Do not send service credentials through machine-wide proxy settings
            # or an upstream redirect. No retries: a generation may be chargeable.
            opener = build_opener(ProxyHandler({}), _NoRedirect())
            with opener.open(request, timeout=self._timeout) as response:
                content_type = response.headers.get_content_type()
                if content_type != "application/json" and not (
                    content_type.startswith("application/") and content_type.endswith("+json")
                ):
                    raise MastraResponseError("Internal AI service did not return JSON")
                length_header = response.headers.get("Content-Length")
                expected_length = None
                if length_header is not None:
                    if not isinstance(length_header, str) or not re.fullmatch(r"[0-9]+", length_header.strip()):
                        raise MastraResponseError("Internal AI service returned invalid content length")
                    try:
                        expected_length = int(length_header)
                    except ValueError:
                        raise MastraResponseError("Internal AI service returned invalid content length") from None
                    if expected_length > self._max_response_bytes:
                        raise MastraResponseError("Internal AI response exceeded configured size")
                raw = response.read(self._max_response_bytes + 1)
                if expected_length is not None and len(raw) < expected_length:
                    raise MastraConnectionError("Internal AI service response was incomplete")
        except HTTPError as error:
            status = error.code
            error.close()
            raise MastraHttpError(status) from None
        except TimeoutError:
            raise MastraTimeoutError("Internal AI service timed out") from None
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise MastraTimeoutError("Internal AI service timed out") from None
            raise MastraConnectionError("Internal AI service connection failed") from None
        except (OSError, HTTPException):
            raise MastraConnectionError("Internal AI service connection failed") from None
        except (ValueError, UnicodeError, OverflowError):
            raise MastraRequestError("Invalid internal HTTP request") from None

        if len(raw) > self._max_response_bytes:
            raise MastraResponseError("Internal AI response exceeded configured size")
        try:
            result = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
            if not isinstance(result, dict):
                raise ValueError
            _check_json_value(result)
        except (ValueError, UnicodeError, RecursionError):
            raise MastraResponseError("Internal AI service returned invalid JSON object") from None
        return result

    def _prepare(self, payload, headers):
        try:
            if not isinstance(payload, dict) or (headers is not None and not isinstance(headers, dict)):
                raise ValueError
            _check_json_value(payload)
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            request_headers = {"Content-Type": "application/json", "Accept": "application/json"}
            seen_headers = set()
            for key, value in (headers or {}).items():
                if (not isinstance(key, str) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key)
                        or not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value)
                        or key.lower() in seen_headers
                        or key.lower() in {"host", "content-length", "transfer-encoding", "connection",
                                           "content-type", "accept"}):
                    raise ValueError
                value.encode("latin-1")
                seen_headers.add(key.lower())
                request_headers[key] = value
            return Request(self._endpoint, data=encoded, headers=request_headers, method="POST")
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise MastraRequestError("Invalid internal JSON request") from None

    async def post_json_async(self, payload: dict[str, object], *,
                              headers: dict[str, str] | None = None,
                              deadline: MealDeadline | None = None) -> dict[str, object]:
        """Cancellable HTTP with a wall-clock budget, including streamed reads.

        Uses the existing request validation. asyncio cancellation closes the
        response/connection; no detached background socket worker is created.
        Caller owns the larger preparation/validation/persistence deadline.
        """
        import httpx2 as httpx

        exchange = deadline.child(self._timeout) if deadline is not None else MealDeadline(self._timeout)
        try:
            exchange.check()
            request = self._prepare(payload, headers)
            exchange.check()
            async with asyncio.timeout(exchange.remaining()):
                async with httpx.AsyncClient(trust_env=False, follow_redirects=False,
                                             timeout=exchange.remaining()) as client:
                    async with client.stream("POST", self._endpoint, content=request.data,
                                             headers=dict(request.header_items())) as response:
                        if not 200 <= response.status_code < 300:
                            code = await self._read_error_code(response, exchange)
                            exchange.check()
                            raise MastraHttpError(response.status_code, error_code=code)
                        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
                        length = response.headers.get("content-length")
                        if not re.fullmatch(r"application/(?:json|[^\s/]+\+json)", kind):
                            raise MastraResponseError("Internal AI service did not return JSON")
                        if length is not None and (not re.fullmatch(r"[0-9]+", length)
                                or int(length) > self._max_response_bytes):
                            raise MastraResponseError("Invalid internal AI response length")
                        raw = bytearray()
                        async for chunk in response.aiter_bytes():
                            raw.extend(chunk)
                            if len(raw) > self._max_response_bytes:
                                raise MastraResponseError("Internal AI response exceeded configured size")
                        if length is not None and len(raw) != int(length):
                            raise MastraResponseError("Internal AI response was incomplete")
        except (TimeoutError, httpx.TimeoutException):
            raise MastraTimeoutError("Internal AI service timed out") from None
        except httpx.HTTPError:
            raise MastraConnectionError("Internal AI service connection failed") from None
        try:
            exchange.check()
            result = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
            if not isinstance(result, dict):
                raise ValueError
            _check_json_value(result)
            exchange.check()
            return result
        except TimeoutError:
            raise MastraTimeoutError("Internal AI service timed out") from None
        except (ValueError, UnicodeError, RecursionError):
            raise MastraResponseError("Internal AI service returned invalid JSON object") from None

    async def _read_error_code(self, response, deadline):
        """Read only a small upstream-502 JSON envelope under the same deadline.

        504 needs no body to establish a timeout. Other statuses and invalid or
        oversized envelopes supply no evidence for an output-invalid diagnosis.
        No response, body, message, provider exception or arbitrary code escapes.
        """
        if response.status_code != 502:
            return None
        kind = response.headers.get('content-type', '').split(';')[0].strip().lower()
        if not re.fullmatch(r'application/(?:json|[^\s/]+\+json)', kind):
            return None
        cap = min(_MAX_ERROR_BYTES, self._max_response_bytes)
        length = response.headers.get('content-length')
        if length is not None and (not re.fullmatch(r'[0-9]{1,10}', length) or int(length) > cap):
            return None
        raw = bytearray()
        code = None
        try:
            async for chunk in response.aiter_bytes(chunk_size=cap + 1):
                deadline.check()
                raw.extend(chunk)
                if len(raw) > cap:
                    return None
            if length is not None and len(raw) != int(length):
                return None
            deadline.check()
            try:
                envelope = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
                error = envelope.get('error') if type(envelope) is dict else None
                candidate = error.get('code') if type(error) is dict else None
                if type(candidate) is str and candidate in _OUTPUT_ERROR_CODES | _TIMEOUT_ERROR_CODES:
                    code = candidate
            except (ValueError, UnicodeError, RecursionError):
                pass
            # Decoding is synchronous: do not adopt metadata after expiry/cancel.
            deadline.check()
            return code
        finally:
            raw.clear()

"""Internal JSON transport tests; no real Mastra, Firebase, DB or external AI.

The HTTP peer is a loopback stub bound to an OS-assigned port. Credentials below
are synthetic test markers. Business payloads, public API errors and service
authentication policy are deliberately outside this transport's contract.
"""

import json
import os
import socket
import threading
import traceback
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.error import URLError

from services.mastra_client import (
    MastraConnectionError,
    MastraHttpClient,
    MastraHttpError,
    MastraRequestError,
    MastraResponseError,
    MastraTimeoutError,
)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.requests.append((self.command, self.path, dict(self.headers), body))
        self.send_response(self.server.reply_status)
        self.send_header("Content-Type", self.server.reply_type)
        if self.server.reply_length is not None:
            self.send_header("Content-Length", str(self.server.reply_length))
        if 300 <= self.server.reply_status < 400:
            self.send_header("Location", "/redirect-target")
        self.end_headers()
        self.wfile.write(self.server.reply_body)

    def do_GET(self):
        self.server.requests.append((self.command, self.path, dict(self.headers), b""))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")


class MastraHttpClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.endpoint = f"http://127.0.0.1:{cls.server.server_port}/test-peer"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.server.requests = []
        self.server.reply_status = 200
        self.server.reply_type = "application/json; charset=utf-8"
        self.server.reply_length = None
        self.server.reply_body = b"{}"
        self.client = MastraHttpClient(self.endpoint, timeout_seconds=1, max_response_bytes=4096)

    def test_post_round_trips_ids_null_unicode_and_decimal_strings(self):
        body = {"recipe_id": "9223372036854775807", "amount": "0.3333333333333333333333333333",
                "optional": None, "reason": "期限が近い", "items": []}
        self.server.reply_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        original = json.loads(json.dumps(body))
        self.assertEqual(self.client.post_json(body), body)
        self.assertEqual(body, original)
        method, path, headers, sent = self.server.requests[0]
        self.assertEqual((method, path), ("POST", "/test-peer"))
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(sent), body)
        self.assertEqual(len(self.server.requests), 1)

    def test_empty_result_object_is_not_a_transport_error(self):
        self.server.reply_body = b'{"candidate_ids": [], "recipes": []}'
        self.assertEqual(self.client.post_json({}), {"candidate_ids": [], "recipes": []})

    def test_json_suffix_media_type_is_accepted(self):
        self.server.reply_type = "application/vnd.test+json"
        self.assertEqual(self.client.post_json({}), {})

    def test_environment_proxy_is_not_used_for_internal_credentials(self):
        proxy = f"http://127.0.0.1:{self.server.server_port}"
        with mock.patch.dict(os.environ, {"http_proxy": proxy, "HTTP_PROXY": proxy,
                                         "no_proxy": "", "NO_PROXY": ""}):
            self.assertEqual(self.client.post_json({}, headers={"X-Test": "synthetic-marker"}), {})
        self.assertEqual(len(self.server.requests), 1)
        # A proxy request would contain the absolute URL instead of this path.
        self.assertEqual(self.server.requests[0][1], "/test-peer")

    def test_request_headers_are_separate_from_payload_and_do_not_carry_to_next_call(self):
        headers = {"X-Test-Service-Credential": "synthetic-test-marker"}
        self.client.post_json({"request": "first"}, headers=headers)
        self.client.post_json({"request": "second"})
        first, second = self.server.requests
        self.assertEqual(first[2]["X-Test-Service-Credential"], "synthetic-test-marker")
        self.assertNotIn("X-Test-Service-Credential", second[2])
        self.assertNotIn(b"synthetic-test-marker", first[3])
        self.assertEqual(headers, {"X-Test-Service-Credential": "synthetic-test-marker"})

    def test_http_failures_do_not_return_empty_data_or_retry(self):
        for status in (401, 403, 404, 422, 429, 500, 503):
            with self.subTest(status=status):
                self.server.requests = []
                self.server.reply_status = status
                self.server.reply_body = b'{"private": "synthetic-upstream-detail"}'
                with self.assertRaises(MastraHttpError) as caught:
                    self.client.post_json({})
                self.assertEqual(caught.exception.status_code, status)
                self.assertNotIn("synthetic-upstream-detail", str(caught.exception))
                self.assertEqual(len(self.server.requests), 1)

    def test_redirect_is_not_followed_with_credentials(self):
        self.server.reply_status = 303
        with self.assertRaises(MastraHttpError) as caught:
            self.client.post_json({}, headers={"X-Test-Service-Credential": "synthetic-test-marker"})
        self.assertEqual(caught.exception.status_code, 303)
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(self.server.requests[0][1], "/test-peer")

    def test_timeout_is_distinct_and_does_not_retry_or_expose_request_data(self):
        for error in (socket.timeout("synthetic-private-detail"),
                      URLError(socket.timeout("synthetic-private-detail"))):
            with self.subTest(error_type=type(error).__name__), mock.patch(
                "services.mastra_client.build_opener"
            ) as build:
                build.return_value.open.side_effect = error
                with self.assertRaises(MastraTimeoutError) as caught:
                    self.client.post_json({"private": "synthetic-payload-marker"})
                build.return_value.open.assert_called_once()
                self.assertEqual(build.return_value.open.call_args.kwargs["timeout"], 1)
                rendered = "".join(traceback.format_exception(caught.exception))
                self.assertNotIn("synthetic-private-detail", rendered)
                self.assertNotIn("synthetic-payload-marker", rendered)

    def test_connection_errors_are_sanitized_without_fallback_or_retry(self):
        for error in (URLError("synthetic-private-url"), ConnectionResetError("synthetic-private-url")):
            with self.subTest(error_type=type(error).__name__), mock.patch(
                "services.mastra_client.build_opener"
            ) as build:
                build.return_value.open.side_effect = error
                with self.assertRaises(MastraConnectionError) as caught:
                    self.client.post_json({})
                build.return_value.open.assert_called_once()
                self.assertNotIn("synthetic-private-url", "".join(traceback.format_exception(caught.exception)))

    def test_socket_timeout_while_reading_response_is_classified(self):
        with mock.patch("services.mastra_client.build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.headers.get_content_type.return_value = "application/json"
            response.headers.get.return_value = None
            response.read.side_effect = socket.timeout("synthetic-read-detail")
            with self.assertRaises(MastraTimeoutError):
                self.client.post_json({})
            build.return_value.open.assert_called_once()

    def test_json_must_be_an_object_and_is_not_repaired(self):
        for raw in (b"[]", b"null", b"1", b'"text"', b"{broken", b"```json\n{}\n```", b"", b"\xff"):
            with self.subTest(raw=raw):
                self.server.reply_body = raw
                with self.assertRaises(MastraResponseError):
                    self.client.post_json({})

    def test_non_finite_or_duplicate_json_values_are_rejected(self):
        for raw in (b'{"amount": NaN}', b'{"amount": Infinity}', b'{"amount": -Infinity}', b'{"amount": 1e999}',
                    b'{"recipe_id":"1","recipe_id":"2"}', b'{"item":{"id":"1","id":"2"}}'):
            with self.subTest(raw=raw):
                self.server.reply_body = raw
                with self.assertRaises(MastraResponseError):
                    self.client.post_json({})

    def test_response_size_limit_includes_exact_boundary(self):
        self.server.reply_body = b'{"value":"ok"}'
        limit = len(self.server.reply_body)
        exact = MastraHttpClient(self.endpoint, timeout_seconds=1, max_response_bytes=limit)
        smaller = MastraHttpClient(self.endpoint, timeout_seconds=1, max_response_bytes=limit - 1)
        for declared_length in (None, limit):
            with self.subTest(declared_length=declared_length):
                self.server.reply_length = declared_length
                self.assertEqual(exact.post_json({}), {"value": "ok"})
                with self.assertRaises(MastraResponseError):
                    smaller.post_json({})

    def test_truncated_body_is_not_accepted_as_a_valid_empty_result(self):
        self.server.reply_body = b"{}"
        self.server.reply_length = 100
        with self.assertRaises(MastraConnectionError):
            self.client.post_json({})
        self.assertEqual(len(self.server.requests), 1)

    def test_invalid_content_length_is_a_response_error(self):
        for length in ("invalid", "-1"):
            with self.subTest(length=length):
                self.server.reply_length = length
                with self.assertRaises(MastraResponseError) as caught:
                    self.client.post_json({})
                self.assertEqual(str(caught.exception), "Internal AI service returned invalid content length")

    def test_platform_overflow_is_rejected_before_opening_a_connection(self):
        for timeout, limit in ((1e308, 4096), (1, 10**100)):
            with self.subTest(timeout=timeout, limit=limit):
                with self.assertRaises(MastraRequestError) as caught:
                    MastraHttpClient(self.endpoint, timeout_seconds=timeout, max_response_bytes=limit)
                self.assertEqual(str(caught.exception), "Invalid internal HTTP client configuration")
        self.assertEqual(self.server.requests, [])

    def test_non_json_content_type_is_rejected(self):
        self.server.reply_type = "text/html"
        with self.assertRaises(MastraResponseError):
            self.client.post_json({})

    def test_invalid_payload_does_not_send_an_http_request(self):
        cyclic = {}
        cyclic["self"] = cyclic
        for body in (None, [], "{}", {"amount": float("nan")}, {"amount": float("inf")},
                     {"value": object()}, {1: "not-a-string-key"}, {"nested": {1: "bad-key"}}, cyclic):
            with self.subTest(body_type=type(body).__name__):
                with self.assertRaises(MastraRequestError):
                    self.client.post_json(body)
        self.assertEqual(self.server.requests, [])

    def test_invalid_headers_do_not_send_or_expose_values(self):
        for headers in ({"X-Test": "synthetic-marker\r\ninjected: value"},
                        {"X-Test\nInjected": "value"}, {"Content-Length": "999"},
                        {"Host": "synthetic-private-host"}, {"X-Test": 1}, ["synthetic-invalid-header"]):
            with self.subTest(header_names=list(headers)):
                with self.assertRaises(MastraRequestError) as caught:
                    self.client.post_json({}, headers=headers)
                self.assertNotIn("synthetic-", str(caught.exception))
        self.assertEqual(self.server.requests, [])

    def test_control_characters_and_case_duplicate_headers_are_rejected(self):
        for headers in ({"X-Test": "synthetic-marker\x00"}, {"X-Test": "synthetic-marker\x7f"},
                        {"Authorization": "synthetic-first", "authorization": "synthetic-second"}):
            with self.subTest(header_names=list(headers)):
                with self.assertRaises(MastraRequestError) as caught:
                    self.client.post_json({}, headers=headers)
                self.assertNotIn("synthetic-", "".join(traceback.format_exception(caught.exception)))
        self.assertEqual(self.server.requests, [])

    def test_invalid_configuration_is_rejected_without_exposing_url(self):
        for endpoint in ("", "not-a-url", "file:///tmp/data", "ftp://internal/path",
                         "http://user:synthetic-password@internal/path", "http://internal/path?token=synthetic-secret",
                         "http://internal/path#fragment", "http://internal/\nprivate", None):
            with self.subTest(endpoint_type=type(endpoint).__name__):
                with self.assertRaises(MastraRequestError) as caught:
                    MastraHttpClient(endpoint, timeout_seconds=1, max_response_bytes=100)
                self.assertNotIn("synthetic-", str(caught.exception))
        for timeout in (None, True, 0, -1, float("nan"), float("inf"), "1"):
            with self.subTest(timeout=timeout), self.assertRaises(MastraRequestError):
                MastraHttpClient(self.endpoint, timeout_seconds=timeout, max_response_bytes=100)
        for limit in (None, True, 0, -1, 1.5):
            with self.subTest(limit=limit), self.assertRaises(MastraRequestError):
                MastraHttpClient(self.endpoint, timeout_seconds=1, max_response_bytes=limit)


if __name__ == "__main__":
    unittest.main()

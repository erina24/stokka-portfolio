"""Real loopback HTTP errors: bounded diagnostics, never provider response bodies."""

import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import unittest
from unittest import mock

from core.meal_deadline import MealDeadline, MealWorkCancelled
from services.mastra_client import MastraConnectionError, MastraHttpClient, MastraHttpError, MastraTimeoutError


@contextmanager
def error_peer(status=502, *, body=None, content_type='application/json', length=True, delay=0, hook=None):
    if body is None:
        body = json.dumps({'error': {'code': 'PROPOSAL_TEXT_MISSING', 'message': 'SYNTHETIC_PRIVATE'}}).encode()
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            calls.append(dict(self.headers))
            if hook:
                hook(self.headers)
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            if length is not False:
                self.send_header('Content-Length', str(len(body) if length is True else length))
            self.end_headers()
            time.sleep(delay)
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/internal/v1/meal-proposals', calls
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


class MastraHttpErrorTests(unittest.IsolatedAsyncioTestCase):
    async def exchange(self, **kwargs):
        with error_peer(**kwargs) as (url, calls):
            with self.assertRaises(MastraHttpError) as caught:
                await MastraHttpClient(url, timeout_seconds=2, max_response_bytes=8192).post_json_async({})
            self.assertEqual(len(calls), 1)
        error = caught.exception
        self.assertNotIn('SYNTHETIC_PRIVATE', str(error))
        self.assertNotIn('SYNTHETIC_PRIVATE', repr(vars(error)))
        return error

    async def test_only_fixed_code_is_retained_from_real_http_error(self):
        error = await self.exchange()
        self.assertEqual(error.status_code, 502)
        self.assertEqual(error.error_code, 'PROPOSAL_TEXT_MISSING')
        self.assertEqual(set(vars(error)), {'status_code', 'error_code'})

    async def test_unknown_malformed_and_ambiguous_error_bodies_are_not_output_evidence(self):
        for body in (
            b'{"error":{"code":"SYNTHETIC_PRIVATE"}}', b'not json', b'\xff', b'[]',
            b'{"error":[]}', b'{"error":{"code":2}}',
            b'{"error":{"code":"PROPOSAL_TEXT_MISSING","code":"GENERATION_TIMEOUT"}}',
            b'{"error":{"code":"PROPOSAL_TEXT_MISSING"},"error":{}}',
        ):
            with self.subTest(body_type=len(body)):
                self.assertIsNone((await self.exchange(body=body)).error_code)

    async def test_size_limit_applies_with_and_without_content_length(self):
        body = b'{"error":{"code":"PROPOSAL_TEXT_MISSING"},"padding":"' + b'x' * 5000 + b'"}'
        for length in (True, False):
            with self.subTest(length=length):
                self.assertIsNone((await self.exchange(body=body, length=length)).error_code)

    async def test_invalid_or_truncated_http_framing_remains_a_connection_failure(self):
        # httpx rejects malformed framing before the application sees an envelope.
        for length in ('invalid', '99999999999999999999999999999999999999999999', 100):
            with self.subTest(length=length), error_peer(body=b'{}', length=length) as (url, calls):
                with self.assertRaises(MastraConnectionError) as caught:
                    await MastraHttpClient(url, timeout_seconds=2, max_response_bytes=8192).post_json_async({})
                self.assertNotIsInstance(caught.exception, MastraTimeoutError)
                self.assertEqual(len(calls), 1)
                self.assertNotIn('SYNTHETIC_PRIVATE', repr(vars(caught.exception)))

    async def test_configured_smaller_body_limit_is_respected(self):
        with error_peer() as (url, _calls):
            with self.assertRaises(MastraHttpError) as caught:
                await MastraHttpClient(url, timeout_seconds=2, max_response_bytes=10).post_json_async({})
            self.assertIsNone(caught.exception.error_code)

    async def test_other_http_status_and_non_json_body_cannot_supply_a_code(self):
        for options in ({'status': 503}, {'status': 401}, {'status': 302}, {'content_type': 'text/plain'}):
            with self.subTest(options=options):
                self.assertIsNone((await self.exchange(**options)).error_code)

    async def test_slow_error_body_obeys_shared_deadline(self):
        with error_peer(delay=0.3) as (url, _calls):
            start = time.monotonic()
            with self.assertRaises(MastraTimeoutError):
                await MastraHttpClient(url, timeout_seconds=2, max_response_bytes=8192).post_json_async(
                    {}, deadline=MealDeadline(0.1))
            self.assertLess(time.monotonic() - start, 0.25)

    async def test_http_504_does_not_wait_for_error_body(self):
        with error_peer(status=504, delay=0.3) as (url, _calls):
            with self.assertRaises(MastraHttpError) as caught:
                await MastraHttpClient(url, timeout_seconds=2, max_response_bytes=8192).post_json_async(
                    {}, deadline=MealDeadline(0.1))
            self.assertEqual(caught.exception.status_code, 504)

    async def test_deadline_checked_after_decoding_error_body(self):
        clock = [0.0]
        deadline = MealDeadline(2, clock=lambda: clock[0])
        original = json.loads
        def decode(*args, **kwargs):
            value = original(*args, **kwargs)
            clock[0] = 3
            return value
        with error_peer() as (url, _calls), mock.patch('services.mastra_client.json.loads', side_effect=decode):
            with self.assertRaises(MastraTimeoutError):
                await MastraHttpClient(url, timeout_seconds=2, max_response_bytes=8192).post_json_async(
                    {}, deadline=deadline)

    async def test_cancellation_during_error_read_is_not_converted_to_invalid_output(self):
        with error_peer(delay=0.3) as (url, calls):
            task = asyncio.create_task(MastraHttpClient(url, timeout_seconds=2, max_response_bytes=8192)
                                       .post_json_async({}))
            for _ in range(100):
                if calls:
                    break
                await asyncio.sleep(0.005)
            self.assertEqual(len(calls), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_cooperative_cancellation_after_decode_is_preserved(self):
        deadline = MealDeadline(2)
        original = json.loads
        def decode(*args, **kwargs):
            value = original(*args, **kwargs)
            deadline.cancel()
            return value
        with error_peer() as (url, _calls), mock.patch('services.mastra_client.json.loads', side_effect=decode):
            with self.assertRaises(MealWorkCancelled):
                await MastraHttpClient(url, timeout_seconds=2, max_response_bytes=8192).post_json_async(
                    {}, deadline=deadline)

"""LOG_ENV and real HTTP logging with synthetic values; no DB or AI calls."""

import errno
import http.client
import io
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from core.errors import register_error_handlers
from core.logging_config import (QuietStreamHandler, SafeAccessFormatter, SafeApplicationFormatter,
                                 SafeDependencyFormatter, SafeServerFormatter, build_log_config, resolve_log_env)


PRIVATE = 'SYNTHETIC_PRIVATE_TOKEN_AND_HOUSEHOLD'
http_app = FastAPI()
register_error_handlers(http_app)
app_logger = logging.getLogger('services.logging_fixture')
DIAGNOSTIC = json.dumps({'event': 'meal_suggestion_502', 'stage': 'domain_validation',
                         'internal_code': 'ALTERNATIVE_RECIPIENT_MISMATCH',
                         'request_id': '00000000-0000-4000-8000-000000000001',
                         'reservation': 'released', 'plan_saved': False})


@http_app.get('/ready')
def ready():
    return {'status': 'ok'}


@http_app.get('/stop')
def stop():
    http_app.state.server.should_exit = True
    return {'status': 'stopping'}


@http_app.get('/emit')
def emit():
    app_logger.debug('APPLICATION_DEBUG_EVENT')
    app_logger.info('APPLICATION_INFO_EVENT')
    app_logger.warning('APPLICATION_WARN_EVENT')
    app_logger.error('APPLICATION_ERROR_EVENT')
    app_logger.warning(DIAGNOSTIC)
    logging.getLogger('httpx').debug(PRIVATE)
    logging.getLogger('sqlalchemy.engine').info(PRIVATE)
    logging.getLogger('external').warning(PRIVATE)
    try:
        raise ValueError(PRIVATE)
    except ValueError:
        app_logger.error('APPLICATION_EXCEPTION_EVENT', exc_info=True, stack_info=True)
    return {'status': 'ok'}


@http_app.get('/boom/{private_path}')
def boom(private_path: str):
    raise OperationalError('SELECT ' + PRIVATE, {'parameter': private_path}, RuntimeError(PRIVATE))


class LoggingConfigurationTests(unittest.TestCase):
    def test_known_modes_and_invalid_values_have_safe_defaults(self):
        for value, expected in ((None, ('production', False)), ('', ('production', False)),
                                ('development', ('development', False)), ('production', ('production', False)),
                                ('bad-' + PRIVATE, ('production', True)), (17, ('production', True))):
            with self.subTest(expected=expected):
                self.assertEqual(resolve_log_env(value), expected)
                config = build_log_config(value)
                self.assertFalse(config['disable_existing_loggers'])
                level = 'DEBUG' if expected[0] == 'development' else 'INFO'
                self.assertEqual(config['loggers']['services']['level'], level)
                self.assertEqual(config['handlers']['application']['level'], level)
                self.assertEqual(config['handlers']['dependency']['level'], 'WARNING')
                self.assertNotIn(PRIVATE, repr(config))

    def test_access_formatter_never_reads_private_path_or_unknown_method(self):
        formatter = SafeAccessFormatter()
        record = logging.LogRecord('uvicorn.access', logging.INFO, '', 0, '%s %s %s %s %s',
                                   (PRIVATE, PRIVATE, '/' + PRIVATE, PRIVATE, 200), None)
        text = formatter.format(record)
        self.assertIn('status=200', text)
        self.assertIn('method=UNKNOWN', text)
        self.assertNotIn(PRIVATE, text)

    def test_application_json_survives_and_cached_traceback_is_not_reused(self):
        formatter = SafeApplicationFormatter('%(message)s')
        record = logging.LogRecord('services.synthetic', logging.WARNING, '', 0, DIAGNOSTIC, (), None)
        record.exc_text = PRIVATE
        record.stack_info = PRIVATE
        self.assertEqual(formatter.format(record), DIAGNOSTIC)
        self.assertEqual(record.exc_text, PRIVATE, 'formatting must not mutate a shared record')

    def test_server_and_dependency_errors_keep_type_and_errno_without_raw_message(self):
        error = OSError(errno.EADDRINUSE, PRIVATE)
        server = logging.LogRecord('uvicorn.error', logging.ERROR, '', 0, error, (), None)
        dependency = logging.LogRecord('sqlalchemy.pool', logging.WARNING, '', 0, 'Failed %s', (error,), None)
        for formatter, record, level in (
            (SafeServerFormatter(), server, 'ERROR'),
            (SafeDependencyFormatter(), dependency, 'WARNING'),
        ):
            with self.subTest(level=level):
                output = formatter.format(record)
                self.assertIn(level, output)
                self.assertIn('exception_type=OSError', output)
                self.assertIn('errno=EADDRINUSE', output)
                self.assertNotIn(PRIVATE, output)

    def test_known_server_warnings_survive_without_permitting_free_text(self):
        formatter = SafeServerFormatter()
        for message in ('Invalid HTTP request received.', 'Maximum concurrency limit exceeded.',
                        'Application startup failed. Exiting.', 'Application shutdown failed. Exiting.',
                        'ASGI callable returned without starting response.',
                        'ASGI callable returned without completing response.'):
            with self.subTest(message=message):
                record = logging.LogRecord('uvicorn.error', logging.WARNING, '', 0, message, (), None)
                self.assertIn(message, formatter.format(record))
                record.msg = message + PRIVATE
                self.assertNotIn(PRIVATE, formatter.format(record))
                record.msg, record.args = message, (PRIVATE,)
                self.assertNotIn(PRIVATE, formatter.format(record))

    def test_logging_sink_failure_does_not_raise_or_dump_the_record(self):
        stream = mock.Mock()
        stream.write.side_effect = OSError(PRIVATE)
        handler = QuietStreamHandler(stream)
        handler.setFormatter(SafeApplicationFormatter('%(message)s'))
        record = logging.LogRecord('services.synthetic', logging.ERROR, '', 0, PRIVATE, (), None)
        errors = io.StringIO()
        with mock.patch('sys.stderr', errors):
            handler.handle(record)
        self.assertEqual(errors.getvalue(), '')

    def test_real_uvicorn_bind_failure_keeps_safe_errno_diagnostics(self):
        script = """
import os
import uvicorn
from core.logging_config import configure_logging
configure_logging()
uvicorn.run('tests.test_logging_config:http_app', host='127.0.0.1',
            port=int(os.environ['LOG_TEST_PORT']), log_config=None)
"""
        for mode in ('development', 'production'):
            with self.subTest(mode=mode), socket.socket() as occupied:
                occupied.bind(('127.0.0.1', 0))
                occupied.listen(1)
                env = {**os.environ, 'LOG_ENV': mode, 'LOG_TEST_PORT': str(occupied.getsockname()[1])}
                result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).parents[1],
                                        env=env, capture_output=True, text=True, timeout=15)
            output = result.stdout + result.stderr
            # The numeric startup-failure exit varies by Uvicorn version.
            self.assertGreater(result.returncode, 0, output)
            self.assertIn('ERROR', output)
            self.assertIn('exception_type=OSError', output)
            self.assertIn('errno=EADDRINUSE', output)
            self.assertNotIn(PRIVATE, output)

    def test_runtime_entry_keeps_server_contract_and_custom_logging(self):
        script = """
from unittest import mock
import run_server
with mock.patch('run_server.uvicorn.run') as run:
    run_server.main()
    run.assert_called_once_with('main:app', host='0.0.0.0', port=8000, log_config=None)
"""
        result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).parents[1],
                                env={**os.environ, 'LOG_ENV': 'production'}, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class RealUvicornLogEnvironmentTests(unittest.TestCase):
    def test_both_modes_defaults_and_invalid_values_keep_safe_diagnostics(self):
        for value in ('development', 'production', None, '', PRIVATE):
            with self.subTest(mode=value if value != PRIVATE else 'invalid'):
                output, responses = self.run_http(value)
                self.assertEqual([status for status, _ in responses], [200, 500])
                self.assertEqual(responses[1][1]['error']['code'], 'INTERNAL_SERVER_ERROR')
                self.assertEqual('APPLICATION_DEBUG_EVENT' in output, value == 'development')
                self.assertEqual('Application debug logging enabled' in output, value == 'development')
                for marker in ('APPLICATION_INFO_EVENT', 'APPLICATION_WARN_EVENT', 'APPLICATION_ERROR_EVENT',
                               'APPLICATION_EXCEPTION_EVENT', 'HTTP request method=GET status=500', DIAGNOSTIC):
                    self.assertIn(marker, output)
                self.assertEqual('Invalid LOG_ENV; using production logging' in output, value == PRIVATE)
                self.assertIn('OperationalError', output)
                self.assertNotIn(PRIVATE, output + json.dumps(responses))
                self.assertNotIn('Traceback (most recent call last)', output)

    def run_http(self, value):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        env = {**os.environ, 'LOG_TEST_PORT': str(port)}
        env.pop('LOG_ENV', None)
        if value is not None:
            env['LOG_ENV'] = value
        script = """
import os
import uvicorn
from core.logging_config import configure_logging
configure_logging()
from tests.test_logging_config import http_app
server = uvicorn.Server(uvicorn.Config(http_app, host='127.0.0.1',
                       port=int(os.environ['LOG_TEST_PORT']), log_config=None))
http_app.state.server = server
server.run()
"""
        process = subprocess.Popen([sys.executable, '-c', script], cwd=Path(__file__).parents[1],
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        responses = []
        try:
            limit = time.monotonic() + 15
            while time.monotonic() < limit:
                if process.poll() is not None:
                    self.fail('HTTP fixture stopped before startup: ' + process.communicate()[0])
                try:
                    self.request(port, '/ready')
                    break
                except (OSError, http.client.HTTPException):
                    time.sleep(0.02)
            else:
                self.fail('HTTP fixture did not start')
            for path in ('/emit?token=' + PRIVATE, '/boom/' + PRIVATE + '?secret=' + PRIVATE):
                responses.append(self.request(port, path))
        finally:
            # Newer Uvicorn re-raises captured SIGTERM after graceful shutdown.
            # Stop this test-only fixture explicitly; retain a strict exit check.
            try:
                self.request(port, '/stop')
            except (OSError, http.client.HTTPException):
                process.terminate()
            try:
                output, _ = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                output, _ = process.communicate()
        self.assertEqual(process.returncode, 0, output)
        return output, responses

    @staticmethod
    def request(port, path):
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
        try:
            connection.request('GET', path, headers={'Authorization': 'Bearer ' + PRIVATE, 'Cookie': PRIVATE})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

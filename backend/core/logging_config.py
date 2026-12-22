"""Application log levels and bounded server/dependency logs, without payloads."""

from copy import copy
import errno
import logging
from logging.config import dictConfig
import os
import re


def resolve_log_env(value: str | None) -> tuple[str, bool]:
    if value is None or value == '':
        return 'production', False
    if value in ('development', 'production'):
        return value, False
    # Do not echo a malformed value: it may itself contain a secret.
    return 'production', True


def _exception_type(info) -> str:
    if isinstance(info, tuple) and len(info) == 3 and isinstance(info[1], BaseException):
        name = type(info[1]).__name__
        if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}', name):
            return name
    return 'unknown'


def _record_exception_fields(record) -> str:
    error = None
    if isinstance(record.exc_info, tuple) and len(record.exc_info) == 3:
        error = record.exc_info[1]
    if not isinstance(error, BaseException):
        candidates = (record.msg, *record.args) if isinstance(record.args, tuple) else (record.msg,)
        error = next((value for value in candidates if isinstance(value, BaseException)), None)
    fields = 'exception_type=' + _exception_type((type(error), error, None))
    # errno is a bounded OS code. Never stringify an exception or its arguments.
    code = error.errno if isinstance(error, OSError) else None
    if type(code) is int and code in errno.errorcode:
        fields += ' errno=' + errno.errorcode[code]
    return fields


class QuietStreamHandler(logging.StreamHandler):
    def handleError(self, record):
        # logging's default fallback prints the original record/arguments to
        # stderr. A failed sink must neither disclose them nor stop the API.
        pass


class SafeApplicationFormatter(logging.Formatter):
    def format(self, record):
        safe = copy(record)
        safe.exc_text = None  # Never reuse a traceback cached by another handler.
        safe.stack_info = None
        return super().format(safe)

    def formatException(self, info):
        return 'exception_type=' + _exception_type(info)


class SafeServerFormatter(SafeApplicationFormatter):
    _FIXED_MESSAGES = frozenset({
        'Invalid HTTP request received.',
        'Maximum concurrency limit exceeded.',
        'Application startup failed. Exiting.',
        'Application shutdown failed. Exiting.',
        'ASGI callable returned without starting response.',
        'ASGI callable returned without completing response.',
    })

    def format(self, record):
        if record.levelno >= logging.WARNING or record.exc_info or record.exc_text or record.stack_info:
            message = (record.msg if type(record.msg) is str and record.msg in self._FIXED_MESSAGES
                       and not record.args else 'ASGI server failure')
            return f'{logging.getLevelName(record.levelno)}: {message} {_record_exception_fields(record)}'
        return super().format(record)


class SafeAccessFormatter(logging.Formatter):
    def format(self, record):
        # Uvicorn supplies client, method, raw path/query, protocol, status.
        # Neither raw URLs nor client addresses are needed for this boundary.
        method, status = 'UNKNOWN', 'unknown'
        if isinstance(record.args, tuple) and len(record.args) == 5:
            candidate, code = record.args[1], record.args[4]
            if candidate in ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'TRACE', 'CONNECT'):
                method = candidate
            if type(code) is int and 100 <= code <= 599:
                status = str(code)
        return f'HTTP request method={method} status={status}'


class SafeDependencyFormatter(logging.Formatter):
    def format(self, record):
        source = record.name.split('.')[0]
        if source not in ('sqlalchemy', 'httpx', 'httpcore', 'asyncio'):
            source = 'dependency'
        return f'{logging.getLevelName(record.levelno)}: Dependency log source={source} {_record_exception_fields(record)}'


def build_log_config(log_env: str | None) -> dict:
    environment, _ = resolve_log_env(log_env)
    level = 'DEBUG' if environment == 'development' else 'INFO'
    handler = {'()': QuietStreamHandler, 'stream': 'ext://sys.stderr'}
    app_logger = {'handlers': ['application'], 'level': level, 'propagate': False}
    return {
        'version': 1,
        'disable_existing_loggers': False,
        'formatters': {
            'application': {'()': SafeApplicationFormatter, 'fmt': '%(message)s'},
            'server': {'()': SafeServerFormatter, 'fmt': '%(message)s'},
            'access': {'()': SafeAccessFormatter},
            'dependency': {'()': SafeDependencyFormatter},
        },
        'handlers': {
            'application': {**handler, 'formatter': 'application', 'level': level},
            'server': {**handler, 'formatter': 'server', 'level': 'INFO'},
            'access': {**handler, 'stream': 'ext://sys.stdout', 'formatter': 'access', 'level': 'INFO'},
            'dependency': {**handler, 'formatter': 'dependency', 'level': 'WARNING'},
        },
        'root': {'handlers': ['dependency'], 'level': 'WARNING'},
        'loggers': {
            **{name: dict(app_logger) for name in ('core', 'routers', 'services')},
            'uvicorn': {'handlers': ['server'], 'level': 'INFO', 'propagate': False},
            'uvicorn.error': {'handlers': ['server'], 'level': 'INFO', 'propagate': False},
            'uvicorn.access': {'handlers': ['access'], 'level': 'INFO', 'propagate': False},
        },
    }


def configure_logging() -> None:
    value = os.getenv('LOG_ENV')
    _, invalid = resolve_log_env(value)
    dictConfig(build_log_config(value))
    logger = logging.getLogger(__name__)
    if invalid:
        logger.warning('Invalid LOG_ENV; using production logging')
    logger.debug('Application debug logging enabled')

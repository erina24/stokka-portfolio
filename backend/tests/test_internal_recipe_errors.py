"""Real Uvicorn logging with synthetic DB faults; never use developer data."""

from contextlib import contextmanager
import http.client
import importlib
import io
import json
import logging
import os
from pathlib import Path
import socket
import threading
import time
import unittest
from unittest import mock

import psycopg
from sqlalchemy.exc import OperationalError
import uvicorn

from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from core.meal_context import ContextError, issue_context, verify_context
from core.meal_deadline import MealWorkCancelled
from schemas.recipe_search import RecipeSearchResult


PRIVATE = "synthetic-private-household-parameter"
STATEMENT = "SELECT synthetic_private_column WHERE synthetic_uid = %(uid)s"


def db_error():
    return OperationalError(STATEMENT, {"uid": PRIVATE}, psycopg.OperationalError("synthetic-driver-detail"))


class InternalRecipeErrorTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {
            "DATABASE_URL": os.getenv("TEST_DATABASE_URL") or "postgresql://unused@localhost/unused",
            "REDIS_URL": "redis://unused/0", "MEAL_AGENT_ENABLED": "1",
            "MEAL_CONTEXT_SIGNING_KEY": "synthetic-signing-key",
        })
        env.start()
        self.addCleanup(env.stop)
        self.app = importlib.import_module("main").app
        from routers import internal_recipes
        self.route = internal_recipes
        self.registry = internal_recipes.registry
        token = issue_context(uid="synthetic-uid", household_id=7, mode="normal",
                              key="synthetic-signing-key", ttl_seconds=220)
        self.token = token
        self.context = verify_context(token, key="synthetic-signing-key")
        self.registry.open(self.context)
        self.addCleanup(self.registry.close, self.context)
        self.logs = io.StringIO()

    @staticmethod
    def restore_logger(logger, original):
        logger.handlers, logger.level, logger.propagate, logger.disabled = original

    @contextmanager
    def server(self):
        handler = logging.StreamHandler(self.logs)
        handler.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
        original_loggers = []
        # Keep Uvicorn's error/access logs enabled, including exception tracebacks.
        # Earlier migration tests may disable existing loggers via fileConfig.
        for name in ("", "uvicorn.error", "uvicorn.access", "routers.internal_recipes", "core.errors"):
            logger = logging.getLogger(name)
            original = (logger.handlers[:], logger.level, logger.propagate, logger.disabled)
            original_loggers.append((logger, original))
            logger.handlers = [handler]
            logger.setLevel(logging.INFO)
            logger.propagate = False
            logger.disabled = False
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        server = uvicorn.Server(uvicorn.Config(self.app, log_config=None, log_level="info", access_log=True))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            until = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < until:
                time.sleep(0.01)
            self.assertTrue(server.started)
            yield sock.getsockname()[1]
        finally:
            server.should_exit = True
            thread.join(5)
            sock.close()
            for logger, original in reversed(original_loggers):
                self.restore_logger(logger, original)
            self.assertFalse(thread.is_alive())

    def request(self, port):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("POST", "/internal/v1/recipes/search", body="{}", headers={
                "Authorization": "Bearer " + self.token, "Content-Type": "application/json",
            })
            response = connection.getresponse()
            return response.status, response.read().decode()
        finally:
            connection.close()

    def test_db_faults_and_session_exit_do_not_reach_uvicorn_traceback(self):
        errors = (db_error, lambda: psycopg.IntegrityError(PRIVATE), lambda: RuntimeError(PRIVATE))
        for phase in ("create", "enter", "query", "exit", "query_and_exit"):
            for make_error in errors:
                with self.subTest(phase=phase, error=make_error().__class__.__name__):
                    self.registry.open(self.context)
                    cleanup = []
                    error = make_error()

                    @contextmanager
                    def session():
                        if phase == "enter":
                            raise error
                        try:
                            yield mock.sentinel.session
                        finally:
                            cleanup.extend(["rollback", "close"])
                            if phase == "exit":
                                raise error
                            if phase == "query_and_exit":
                                raise db_error()

                    def factory():
                        if phase == "create":
                            raise error
                        return session()

                    def search(*args):
                        if phase in ("query", "query_and_exit"):
                            raise error
                        result = RecipeSearchResult(candidate_ids=[], recipes=[], alternative_relations=[])
                        self.registry.record(self.context, result)
                        return result

                    self.logs.seek(0)
                    self.logs.truncate()
                    with mock.patch.object(self.route, "SessionLocal", factory), \
                            mock.patch.object(self.route, "scoped_search", search), self.server() as port:
                        status, body = self.request(port)
                    self.assertEqual(status, 500)
                    self.assertEqual(json.loads(body), {"error": {
                        "code": "INTERNAL_SERVER_ERROR", "message": INTERNAL_SERVER_ERROR_MESSAGE, "details": [],
                    }})
                    recorded = self.logs.getvalue()
                    # Positive controls: logging is running, not disabled to hide the fault.
                    self.assertIn("Application startup complete", recorded)
                    self.assertIn('POST /internal/v1/recipes/search HTTP/1.1" 500', recorded)
                    self.assertIn("Internal recipe search failed", recorded)
                    for secret in (PRIVATE, STATEMENT, "synthetic-driver-detail", "synthetic-uid",
                                   "synthetic-signing-key", self.token, "Traceback"):
                        self.assertNotIn(secret, body + recorded)
                    self.assertTrue(self.registry.snapshot(self.context)["failed"])
                    self.assertEqual(cleanup, ["rollback", "close"] if phase in ("query", "exit", "query_and_exit") else [])

    def test_known_status_errors_keep_their_meaning_and_release_session(self):
        for error in (ContextError(), TimeoutError(), MealWorkCancelled(),
                      ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")):
            with self.subTest(error=type(error).__name__):
                released = []

                @contextmanager
                def session():
                    try:
                        yield mock.sentinel.session
                    finally:
                        released.append(True)

                with mock.patch.object(self.route, "SessionLocal", session), \
                        mock.patch.object(self.route, "scoped_search", side_effect=error), \
                        self.assertRaises(type(error)) as caught:
                    self.route.run_search(self.context, self.registry.deadline(self.context).child(10))
                self.assertIs(caught.exception, error)
                self.assertEqual(released, [True])

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable TEST_DATABASE_URL")
    def test_real_driver_failures_rollback_and_return_connection_without_leaking(self):
        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine, event, text
        from sqlalchemy.engine import make_url
        from sqlalchemy.orm import Session

        command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
        engine = create_engine(make_url(os.environ["TEST_DATABASE_URL"]).set(drivername="postgresql+psycopg"))
        self.addCleanup(engine.dispose)
        for raw_driver in (False, True):
            with self.subTest(raw_driver=raw_driver):
                self.registry.open(self.context)
                cleanup = []

                def rolled_back(*args):
                    cleanup.append("rollback")

                def checked_in(*args):
                    cleanup.append("checkin")

                def search(db, *args):
                    if raw_driver:
                        with db.connection().connection.driver_connection.cursor() as cursor:
                            cursor.execute("SELECT %s::integer", (PRIVATE,))
                    else:
                        db.execute(text("SELECT CAST(:private_parameter AS integer)"), {"private_parameter": PRIVATE})

                event.listen(engine, "rollback", rolled_back)
                event.listen(engine, "checkin", checked_in)
                try:
                    with mock.patch.object(self.route, "SessionLocal", lambda: Session(engine)), \
                            mock.patch.object(self.route, "scoped_search", search), self.server() as port:
                        status, body = self.request(port)
                    self.assertEqual(status, 500)
                    self.assertTrue(self.registry.snapshot(self.context)["failed"])
                    self.assertIn("rollback", cleanup)
                    self.assertIn("checkin", cleanup)
                    self.assertNotIn(PRIVATE, body + self.logs.getvalue())
                    self.assertNotIn("Traceback", self.logs.getvalue())
                    with engine.connect() as connection:
                        self.assertEqual(connection.scalar(text("SELECT 1")), 1)
                finally:
                    event.remove(engine, "rollback", rolled_back)
                    event.remove(engine, "checkin", checked_in)

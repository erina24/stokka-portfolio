"""Monotonic request budget, cooperative cancellation and meal-only SQL guard.

Already-running driver/network calls cannot be preempted here. Subsequent
application SQL and result adoption must pass the shared budget checks.
"""

from contextlib import contextmanager
import math
from threading import Event
import time

from sqlalchemy import event
from sqlalchemy.exc import DBAPIError


class MealWorkCancelled(RuntimeError):
    def __init__(self):
        super().__init__("Meal work cancelled")


class MealDeadline:
    def __init__(self, seconds: float, *, parent=None, clock=time.monotonic):
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("Invalid meal deadline")
        self._clock = parent._clock if parent is not None else clock
        self.ends_at = self._clock() + seconds
        if parent is not None:
            self.ends_at = min(self.ends_at, parent.ends_at)
        self._parent = parent
        self._cancelled = Event()

    def check(self):
        if self._clock() >= self.ends_at:
            raise TimeoutError("Meal deadline exceeded")
        if self._cancelled.is_set():
            raise MealWorkCancelled()
        if self._parent is not None:
            self._parent.check()

    def remaining(self) -> float:
        self.check()
        remaining = self.ends_at - self._clock()
        if remaining <= 0:
            raise TimeoutError("Meal deadline exceeded")
        return remaining

    def child(self, seconds: float):
        self.check()
        return MealDeadline(seconds, parent=self)

    def cancel(self):
        self._cancelled.set()


@contextmanager
def guard_meal_sql(db, deadline: MealDeadline):
    """Guard only this caller-owned Session's connection, never the shared Engine.

    Each SQL gets min(remaining budget, 10 seconds), transaction-local. The
    configuration statement is followed by another check before application SQL.
    Cleanup/rollback is still allowed after cancellation to return the connection.
    """
    deadline.check()
    connection = db.connection()
    deadline.check()

    def before(_connection, cursor, _statement, _parameters, _context, _many):
        milliseconds = math.floor(min(10, deadline.remaining()) * 1000)
        if milliseconds < 1:
            raise TimeoutError("Meal SQL deadline exceeded")
        # Direct cursor use avoids recursion through before_cursor_execute.
        cursor.execute("SELECT set_config('statement_timeout', %s, true)", (f"{milliseconds}ms",))
        deadline.check()

    def after(*_args):
        deadline.check()

    event.listen(connection, "before_cursor_execute", before)
    event.listen(connection, "after_cursor_execute", after)
    try:
        yield
        deadline.check()
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "57014":
            raise TimeoutError("Meal SQL deadline exceeded") from None
        raise
    finally:
        event.remove(connection, "before_cursor_execute", before)
        event.remove(connection, "after_cursor_execute", after)
